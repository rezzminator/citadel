"""The local HTTP server: the page, the audio connection, the events socket and /api/*.

- Engine: what one running Citadel holds: journal, ledger, fleet, adapter, quota, settings, the page token, the lanes, the open call.
- app_make: the FastAPI app over an Engine; every /api/* route checks the page token.
- serve: the engine in the foreground on 127.0.0.1 (`citadel serve`), logging redacted to /tmp/citadel/engine.log.
- log_line: a log line with the key and the page token hidden.
- carry_on_mark, carry_on_take: how the next engine goes on where this one ended.
- settings_load: the adapter, model and voice in use.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hmac
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

import citadel
from citadel import adapter as adapters
from citadel import ear, key, voice, window
from citadel.app import head as build_commit
from citadel.journal import Journal
from citadel.keeper import engine_file, lock, log_file, port, state_dir
from citadel.lanes import LaneError, Lanes
from citadel.memory import SECTIONS
from citadel.quota import Quota

PAGE = Path(__file__).parent.parent / "page"
ASK_SECONDS = 180
CHAT_CACHE_SECONDS = 5
CARRY_ON = "carry-on"  # the mark an ended engine leaves in the state directory: its page key
SAMPLE = "Good evening, my friend. I am {voice}, and the citadel is listening."
NOT_BUILT = """<!doctype html><title>Citadel</title>
<body style="font-family: sans-serif; padding: 2em">
<h1>Citadel</h1><p>The view is not built.</p>
<p>Build it with <code>bun install &amp;&amp; bun run build</code> in <code>page/</code>, or run <code>citadel up</code>.</p>
</body>"""


def carry_on_mark(state: Path, page_key: str) -> None:
    _write_private(state / CARRY_ON, page_key)


def carry_on_take(state: Path) -> str | None:
    """The page key of the engine that ended ("" when `citadel restart` found none), or None after `citadel stop`; the
    mark is used once. An engine killed outright left no mark, but its engine.json. With the key the first call carries
    on the last one, and the open page, its key still good, reloads itself."""
    mark = state / CARRY_ON
    try:
        page_key = mark.read_text(encoding="utf-8").strip()
        mark.unlink()
        return page_key
    except FileNotFoundError:
        pass
    try:
        return json.loads(engine_file(state).read_text(encoding="utf-8"))["key"]
    except (FileNotFoundError, ValueError, KeyError):
        return None


def settings_load(state: Path) -> dict[str, str]:
    """settings.json's adapter, model and voice, else CITADEL_ADAPTER, CITADEL_MODEL and CITADEL_VOICE,
    else the defaults; a model or voice the adapter does not offer gives way to the adapter's default.
    Raises ValueError for an adapter that is not registered."""
    try:
        stored = json.loads((state / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    name = stored.get("adapter") or os.environ.get("CITADEL_ADAPTER") or adapters.DEFAULT
    found = adapters.load(name)
    model = stored.get("model") or os.environ.get("CITADEL_MODEL") or found.model
    voice_name = stored.get("voice") or os.environ.get("CITADEL_VOICE") or found.voice
    if not found.model_of(model):
        logger.warning(f"{found.label} offers no model {model!r}; using {found.model}")
        model = found.model
    if voice_name not in {v.id for v in found.voices}:
        logger.warning(f"{found.label} offers no voice {voice_name!r}; using {found.voice}")
        voice_name = found.voice
    return {"adapter": name, "model": model, "voice": voice_name}


def _write_private(path: Path, text: str) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(text)
    os.replace(tmp, path)


def _write_private_bytes(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(data)
    os.replace(tmp, path)


class Engine:
    def __init__(self, state: Path, port: int, token: str | None = None, chats: Any = None, fleet: Any = None, ledger: Any = None, links: Any = None):
        """`chats`, `fleet`, `ledger` and `links` are built from piece B's modules unless a test hands its own."""
        from citadel import chats as chat_door
        from citadel.fleet import Fleet
        from citadel.ledger import Ledger
        from citadel.links import Links
        from citadel.memories import Memories
        from citadel.memory import Memory

        self.state, self.port = state, port
        self.state.mkdir(parents=True, exist_ok=True)
        self.settings = settings_load(state)
        self.adapter = adapters.load(self.settings["adapter"])
        self.key = key.load(state, self.adapter)
        self.journal = Journal(state / "journal")
        self.quota = Quota(self.journal, self.adapter, self.settings["model"])
        self.ledger = ledger or Ledger(self.journal, state / "ledger.json")
        self.memory = Memory(self.journal, state / "memory")
        self.memories = Memories(self.journal, state / "memories")
        self.lanes = Lanes(state / "lanes.json", self.journal, self._memory_count)
        self.watchers: dict[str, str] = {}  # chat → the lane that watched it; shortcut: not kept across restarts, a restart sends answers to the focused lane
        self.chats = chats or chat_door
        self.fleet = fleet or Fleet(self.chats, self.journal, self.ledger)
        self.links = links or Links(self.chats, self.fleet, self.journal)
        mark = carry_on_take(state)
        self.token = token or mark or secrets.token_urlsafe(24)
        self.carry_on = mark is not None
        self.pages = 0  # pages connected now
        self.pointed: str | None = None
        self.call: voice.Call | None = None
        self.asleep: voice.Call | None = None  # the page's audio line while muted: only the ear hears it
        self.word = ear.word()
        self.spotter: ear.Spotter | None = None  # there once its model is
        self.word_fault: str | None = None  # why the wake word is not listened for
        self._opening = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._fleet_task: asyncio.Task | None = None
        self._links_task: asyncio.Task | None = None
        self._chat_cache: dict[str, tuple[float, dict]] = {}
        self._samples: dict[tuple[str, str], asyncio.Lock] = {}

    async def start(self) -> None:
        self.journal.append("engine.start", version=citadel.__version__, pid=os.getpid(), port=self.port)
        dead = self.ledger.state.get("call")
        if dead:  # the engine before this one died with a call open: it ended then
            self.journal.append("call.end", call=dead, reason="engine died")
        _write_private(engine_file(self.state), json.dumps({"pid": os.getpid(), "port": self.port, "key": self.token, "commit": build_commit(Path(citadel.__file__).parents[1])}))
        self._unsubscribe = self.journal.subscribe(self._on_event)
        self._fleet_task = asyncio.ensure_future(self.fleet.run())
        self._links_task = asyncio.ensure_future(self.links.run())
        if self.word:
            self._spawn(self._spotter_load())

    async def stop(self, reason: str) -> None:
        for call in (self.call, self.asleep):
            if call:
                await call.close("engine stop")
        for task in (self._fleet_task, self._links_task):
            if task:
                task.cancel()
                with contextlib.suppress(BaseException):
                    await task
        self._unsubscribe()
        self.quota.close()
        self.journal.append("engine.stop", reason=reason)
        carry_on_mark(self.state, self.token)  # whatever ended it, the next one goes on from here; `citadel stop` removes it
        with contextlib.suppress(FileNotFoundError):
            engine_file(self.state).unlink()

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _spotter_load(self) -> None:
        try:
            self.spotter = await asyncio.to_thread(lambda: ear.Spotter(ear.model_get(self.state), self.word))
        except Exception as error:  # muting still works: the button wakes the call
            self.word_fault = str(error) or type(error).__name__
            logger.exception("the wake word cannot be listened for")
            self.journal.append("error", where="engine", text=f"Saying {self.word} cannot unmute, only the button: {self.word_fault}")

    def _on_event(self, event: dict[str, Any]) -> None:
        kind = event["kind"]
        if kind == "point":
            self.pointed = event["chat"]
        elif kind == "chat.renamed":
            old, now = event["chat"], event["now"]
            if self.pointed == old:
                self.pointed = now
            if old in self.watchers:
                self.watchers[now] = self.watchers.pop(old)
        elif kind == "watch" and event["on"]:
            self.watchers[event["chat"]] = self.call.lane if self.call else self.lanes.focused
        elif kind == "chat.answered" and event["watched"]:
            lane = self.watchers.get(event["chat"], self.lanes.focused)
            self._news(lane, f"{event['chat'].partition(':')[2]} answered: {event['head']}")
        elif kind == "chat.told":
            self._news(self.lanes.focused, f"{event['sender']} says: {event['text']}")

    # -- lanes ----------------------------------------------------------------------------------------

    def _memory_count(self, lane: str) -> int:
        frontier = self.memory.view(lane)
        return sum(len(frontier[section]) for section in SECTIONS)

    def _news(self, lane: str, text: str) -> None:
        """News for a lane: told to the open call when it is on that lane and not silenced, else kept in the lane's waiting list."""
        if self.call and not self.call.closed and self.call.lane == lane and not self.call.quiet:
            self._spawn(self.call.tell(text))
        else:
            self.lanes.wait(lane, text)

    async def _focus(self, lane: str) -> None:
        """Under _opening: `lane` focused, the open call taken to it. KeyError: no such lane."""
        if self.lanes.focus(lane) and self.call and not self.call.closed:
            await self.call.move(lane)

    async def lane_focus(self, lane: str) -> None:
        async with self._opening:
            await self._focus(lane)

    async def lane_add(self, name: str) -> dict[str, Any]:
        """A new lane, focused at once. LaneError: a bad name."""
        async with self._opening:
            made = self.lanes.add(name)
            if self.call and not self.call.closed:
                await self.call.move(made["id"])
            return made

    async def lane_close(self, lane: str) -> None:
        """The lane leaves the tabs (its calls stay in the journal). KeyError, LaneError: refused."""
        async with self._opening:
            focused = self.lanes.close(lane)
            if self.call and not self.call.closed and self.call.lane != focused:
                await self.call.move(focused)

    async def lane_reset(self, lane: str) -> None:
        """The lane's conversation started over: its memory, waiting news and session dropped (its calls stay in the
        journal), and the open call on it goes on as a new, empty one. KeyError: no such lane."""
        async with self._opening:
            self.lanes.get(lane)
            self.lanes.take(lane)
            if self.asleep:
                self.asleep.forget(lane)
            if self.call and not self.call.closed:
                self.call.forget(lane)
                if self.call.lane == lane:
                    self.call.end("reset")
            self.memory.reset(lane)
            self.lanes.handle_drop(lane)
            self.carry_on = False
            if self.call and not self.call.closed and self.call.lane == lane:
                await self.call.begin()

    async def mute(self, muted: bool) -> None:
        """Muted: the open call ends (reason `muted`), its lane keeping its handle; the page's line stays open for the
        wake word. Unmuted: a call starts on that line; without one, the page's next offer opens it."""
        await self._mute(muted, by_word=False)

    def word_heard(self) -> None:
        self._spawn(self._mute(False, by_word=True))

    async def _mute(self, muted: bool, by_word: bool) -> None:
        async with self._opening:
            self.lanes.mute(muted)
            call = self.call
            if muted and call and not call.closed:
                if call.mode == "audio":
                    self.call, self.asleep = None, call
                    await call.sleep()
                    self._meter()
                else:
                    await call.close("muted")
            elif not muted and self.asleep:
                if call:
                    await call.close("replaced")
                self.call, self.asleep = self.asleep, None
                await self.call.wake(self.lanes.focused, by_word)

    def on_call_closed(self, call: voice.Call) -> None:
        if self.asleep is call:
            self.asleep = None
        if self.call is call:
            self.call = None
            self._meter()

    def _meter(self) -> None:
        """With no call open the limit meter follows the settings; an open call keeps its own model."""
        if not self.call:
            if (self.quota.adapter, self.quota.model) != (self.adapter, self.settings["model"]):
                self.quota.use(self.adapter, self.settings["model"])

    async def text_call(self, lane: str | None = None) -> voice.Call:
        """The open call taken to `lane` (default the focused lane; a lane given is focused), or a new text call there.
        KeyError: no such lane."""
        async with self._opening:
            lane = lane or self.lanes.focused
            await self._focus(lane)
            if not self.call or self.call.closed:
                self.call = await voice.Call.open_text(self, lane)
            return self.call

    async def audio_call(self, connection: Any) -> None:
        async with self._opening:
            if self.asleep:
                await self.asleep.close("replaced")
            if self.lanes.muted:
                self.asleep = await voice.Call.open_audio(self, connection, self.lanes.focused, asleep=True)
                return
            if self.call:
                await self.call.close("replaced")
            self.call = await voice.Call.open_audio(self, connection, self.lanes.focused)

    async def apply(self, name: str | None, model: str | None, voice_name: str | None) -> str | None:
        """New settings, saved; on the open call at once where its adapter can, else from the next call,
        which the returned sentence says (None when it all applied now). Another adapter loads its key first."""
        later = None
        if name and name != self.adapter.name:
            found = adapters.load(name)
            self.key = key.load(self.state, found)  # KeyMissing: nothing changed
            self.adapter = found
            model, voice_name = model or found.model, voice_name or found.voice
            self.settings["adapter"] = name
            later = f"{found.label} answers from the next call" if self.call else None
        elif self.call and self.call.adapter is not self.adapter and (model or voice_name):
            later = f"{self.adapter.label} answers from the next call"  # the open call runs on the adapter it opened with
        elif self.call and (model or voice_name):
            try:
                await self.call.apply(model, voice_name)
            except adapters.NextCall as told:
                later = str(told)
            except Exception as failed:  # the open session would not take it: the saved settings hold from the next call
                said = key.redact(str(failed)) or type(failed).__name__
                logger.warning(f"call {self.call.id}: the open call did not take model {model!r} voice {voice_name!r}: {said}")
                later = f"the open call could not change ({said}); it applies from the next call"
        self.settings.update({k: v for k, v in (("model", model), ("voice", voice_name)) if v})
        if self.asleep:  # its line is built for the settings before: the page opens another
            await self.asleep.close("settings")
        _write_private(self.state / "settings.json", json.dumps(self.settings))
        # an open call keeps spending its own model's limit until it ends
        self.quota.use(self.adapter, self.call.model if self.call and self.call.adapter is self.adapter else self.settings["model"])
        return later

    async def sample(self, voice_name: str) -> Path:
        """The WAV of `voice_name` speaking SAMPLE, generated once and kept for good."""
        adapter, api_key, model = self.adapter, self.key, self.settings["model"]  # taken together: a settings change may land while the lock waits
        path = self.state / "voices" / adapter.name / f"{voice_name}.wav"
        async with self._samples.setdefault((adapter.name, voice_name), asyncio.Lock()):
            if not path.exists():
                # a sample's few tokens are not journaled, so the limit meter does not count them
                data = await adapter.sample(key=api_key, model=model, voice=voice_name, text=SAMPLE.format(voice=voice_name))
                path.parent.mkdir(parents=True, exist_ok=True)
                _write_private_bytes(path, data)
        return path

    def settings_view(self) -> dict[str, Any]:
        """The settings the page shows: the adapter in use, its models and voices, the registered adapters."""
        return {**self.adapter.settings(), "adapters": adapters.names(), **self.settings}

    async def chat(self, chat_id: str) -> dict[str, Any]:
        cached = self._chat_cache.get(chat_id)
        if cached and time.monotonic() - cached[0] < CHAT_CACHE_SECONDS:
            return cached[1]
        status, last = await asyncio.gather(self.chats.status(chat_id), self.chats.last(chat_id))
        found = {
            "row": self.fleet.rows().get(chat_id),
            "status": status,
            "last": last,
            "storyline": self.ledger.state["storylines"].get(chat_id),
        }
        self._chat_cache[chat_id] = (time.monotonic(), found)
        return found

    def call_view(self) -> dict[str, Any] | None:
        call = self.call
        if not call:
            return None
        return {
            "call": call.id,
            "lane": call.lane,
            "mode": call.mode,
            "adapter": call.adapter.name,
            "model": call.model,
            "voice": call.voice,
            "context": call.context,
            "trigger": call.trigger,
            "window": call.window,
            "quiet": call.quiet,
            "unspoken": round(time.time() - call.spoke, 1),
        }


def app_make(engine: Engine) -> FastAPI:
    @contextlib.asynccontextmanager
    async def life(app: FastAPI):
        await engine.start()
        try:
            yield
        finally:
            await engine.stop("stop")  # first, so the call ends as the engine's stop, not as the page hanging up
            with contextlib.suppress(Exception):
                await webrtc.close()

    from pipecat.transports.smallwebrtc.request_handler import (
        SmallWebRTCPatchRequest,
        SmallWebRTCRequest,
        SmallWebRTCRequestHandler,
    )

    webrtc = SmallWebRTCRequestHandler()
    app = FastAPI(lifespan=life)

    def token_ok(given: str | None) -> bool:
        return bool(given) and hmac.compare_digest(given.encode(), engine.token.encode())

    def guard(request: Request) -> None:
        if not token_ok(request.headers.get("x-citadel-key")):
            raise HTTPException(403, "the page token is missing or wrong")

    api = [Depends(guard)]

    async def body(request: Request) -> dict[str, Any]:
        try:
            found = await request.json()
        except ValueError:
            raise HTTPException(400, "the body is not JSON") from None
        if not isinstance(found, dict):
            raise HTTPException(400, "the body is not a JSON object")
        return found

    def text_of(found: dict[str, Any]) -> str:
        text = found.get("text")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(400, "text is missing")
        return text.strip()

    @app.post("/api/offer", dependencies=api)
    async def offer(request: Request) -> Any:
        found = await body(request)
        return await webrtc.handle_web_request(
            request=SmallWebRTCRequest.from_dict(found), webrtc_connection_callback=engine.audio_call
        )

    @app.patch("/api/offer", dependencies=api)
    async def candidates(request: Request) -> Any:
        found = await body(request)
        from pipecat.transports.smallwebrtc.request_handler import IceCandidate

        patch = SmallWebRTCPatchRequest(
            pc_id=found.get("pc_id") or found.get("pcId"),
            candidates=[IceCandidate(**c) for c in found.get("candidates", [])],
        )
        await webrtc.handle_patch_request(patch)
        return {"status": "success"}

    @app.websocket("/api/events")
    async def events(socket: WebSocket, since: int = 0, k: str | None = None, page: int = 0) -> None:
        if not token_ok(k):
            await socket.close(code=1008)  # before accept: the handshake is answered 403
            return
        await socket.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict] = asyncio.Queue()
        stop = engine.journal.subscribe(lambda event: loop.call_soon_threadsafe(queue.put_nowait, event))
        engine.pages += bool(page)
        try:
            now = engine.journal.last_seq
            await socket.send_json({"hello": {"seq": now, "version": citadel.__version__, "pid": os.getpid()}})
            for event in engine.journal.read(since=since, until=now):
                await socket.send_json(event)
            while True:
                event = await queue.get()
                if event["seq"] > now:
                    await socket.send_json(event)
        except WebSocketDisconnect:
            pass
        finally:
            stop()
            engine.pages -= bool(page)

    def memories_view() -> dict[str, Any]:
        kept, broken = engine.memories.all()
        return {"kept": [one.view() for one in kept], "broken": [{"file": file, "why": why} for file, why in broken]}

    @app.get("/api/memories", dependencies=api)
    async def memories() -> dict[str, Any]:
        return memories_view()

    @app.get("/api/memory", dependencies=api)
    async def memory(name: str) -> dict[str, Any]:
        found = engine.memories.get(name)
        if not found:
            raise HTTPException(404, f"no memory is called {name!r}")
        return {**found.view(), "text": found.text}

    @app.delete("/api/memory", dependencies=api)
    async def memory_forget(name: str) -> dict[str, Any]:
        if not engine.memories.get(name):  # exactly this one: forget itself takes the nearest name
            raise HTTPException(404, f"no memory is called {name!r}")
        engine.memories.forget(name, by="page")
        return memories_view()

    @app.get("/api/state", dependencies=api)
    async def state() -> dict[str, Any]:
        return {
            "engine": {"version": citadel.__version__, "pid": os.getpid(), "port": engine.port, "pages": engine.pages},
            "call": engine.call_view(),
            "fleet": {"rows": list(engine.fleet.rows().values()), "failures": engine.fleet.failures(), "links": engine.links.view()},
            "ledger": engine.ledger.state,
            "frontier": engine.memory.all(),
            "memories": memories_view(),
            "lanes": engine.lanes.view(),
            "settings": engine.settings_view(),
            "quota": engine.quota.view(time.time()),
            "wake": {"word": engine.word, "fault": engine.word_fault},
            "seq": engine.journal.last_seq,
        }

    @app.get("/api/calls", dependencies=api)
    async def calls() -> list[dict[str, Any]]:
        return engine.journal.calls()

    @app.get("/api/calls/{call}", dependencies=api)
    async def one_call(call: str) -> PlainTextResponse:
        lines = [json.dumps(event, ensure_ascii=False) for event in engine.journal.call(call)]
        return PlainTextResponse("".join(line + "\n" for line in lines), media_type="application/x-ndjson")

    @app.get("/api/chat", dependencies=api)
    async def chat(id: str) -> dict[str, Any]:  # noqa: A002 - the route's query name
        try:
            return await engine.chat(id)
        except Exception as error:
            raise HTTPException(502, f"the chat layer failed: {key.redact(str(error))}") from None

    @app.post("/api/say", dependencies=api)
    async def say(request: Request) -> dict[str, Any]:
        text = text_of(await body(request))
        call = await engine.text_call()
        await call.say(text)
        return {"call": call.id}

    @app.post("/api/ask", dependencies=api)
    async def ask(request: Request) -> dict[str, Any]:
        found = await body(request)
        text, lane = text_of(found), found.get("lane")
        if lane is not None and not isinstance(lane, str):
            raise HTTPException(400, "lane must be a lane id")
        try:
            call = await engine.text_call(lane)
        except KeyError:
            raise HTTPException(404, f"no lane {lane!r}") from None
        reply = voice.Reply(engine.journal, call.id)
        await call.say(text)
        try:
            return await reply.wait(ASK_SECONDS)
        except TimeoutError:
            raise HTTPException(504, f"the voice did not finish within {ASK_SECONDS} seconds: {reply.answer()['spoken']}") from None

    @app.post("/api/tell", dependencies=api)
    async def tell(request: Request) -> dict[str, Any]:
        found = await body(request)
        event = engine.journal.append("chat.told", sender=str(found.get("sender") or "shell"), text=text_of(found))
        return {"seq": event["seq"], "told": engine.call is not None}

    @app.post("/api/point", dependencies=api)
    async def point(request: Request) -> dict[str, Any]:
        chat_id = (await body(request)).get("chat")
        if chat_id is not None and not isinstance(chat_id, str):
            raise HTTPException(400, "chat must be a chat id or null")
        return {"seq": engine.journal.append("point", chat=chat_id)["seq"]}

    @app.post("/api/watch", dependencies=api)
    async def watch(request: Request) -> dict[str, Any]:
        found = await body(request)
        if not isinstance(found.get("chat"), str) or not isinstance(found.get("on"), bool):
            raise HTTPException(400, "chat (a chat id) and on (true or false) are required")
        return {"seq": engine.journal.append("watch", chat=found["chat"], on=found["on"], by="page")["seq"]}

    async def lane_change(change: Any) -> dict[str, Any]:
        """Runs a lane change; a refused one answers 404 (no such lane) or 400 (why), else the lanes."""
        try:
            await change
        except KeyError:
            raise HTTPException(404, "no such lane") from None
        except LaneError as error:
            raise HTTPException(400, str(error)) from None
        return engine.lanes.view()

    def lane_of(found: dict[str, Any], field: str) -> Any:
        value = found.get(field)
        if not isinstance(value, str):
            raise HTTPException(400, f"{field} must be text")
        return value

    async def renamed(lane: str, name: str) -> None:
        engine.lanes.rename(lane, name)

    @app.get("/api/lanes", dependencies=api)
    async def lanes() -> dict[str, Any]:
        return engine.lanes.view()

    @app.post("/api/lanes", dependencies=api)
    async def lane_add(request: Request) -> dict[str, Any]:
        return await lane_change(engine.lane_add(lane_of(await body(request), "name")))

    @app.patch("/api/lanes/{lane}", dependencies=api)
    async def lane_rename(lane: str, request: Request) -> dict[str, Any]:
        return await lane_change(renamed(lane, lane_of(await body(request), "name")))

    @app.delete("/api/lanes/{lane}", dependencies=api)
    async def lane_close(lane: str) -> dict[str, Any]:
        return await lane_change(engine.lane_close(lane))

    @app.post("/api/lanes/{lane}/reset", dependencies=api)
    async def lane_reset(lane: str) -> dict[str, Any]:
        return await lane_change(engine.lane_reset(lane))

    @app.post("/api/focus", dependencies=api)
    async def focus(request: Request) -> dict[str, Any]:
        return await lane_change(engine.lane_focus(lane_of(await body(request), "lane")))

    @app.post("/api/mute", dependencies=api)
    async def mute(request: Request) -> dict[str, Any]:
        muted = (await body(request)).get("muted")
        if not isinstance(muted, bool):
            raise HTTPException(400, "muted must be true or false")
        return await lane_change(engine.mute(muted))

    @app.post("/api/window", dependencies=api)
    async def window_bounds(request: Request) -> dict[str, Any]:
        try:
            return window.save(engine.state, await body(request))
        except ValueError as error:
            raise HTTPException(400, str(error)) from None

    @app.post("/api/anchor", dependencies=api)
    async def anchor() -> dict[str, Any]:
        if not engine.call:
            raise HTTPException(409, "no call is open")
        await engine.call.anchor("manual")
        return {"call": engine.call.id}

    @app.post("/api/settings", dependencies=api)
    async def settings(request: Request) -> dict[str, Any]:
        found = await body(request)
        name, model, voice_name = found.get("adapter"), found.get("model"), found.get("voice")
        if name is not None and name not in adapters.names():
            raise HTTPException(400, f"adapter must be one of {adapters.names()}")
        try:
            target = adapters.load(name) if name else engine.adapter
        except ValueError as failed:  # registered, but its entry point does not load
            raise HTTPException(400, str(failed)) from None
        models, voices = [m.id for m in target.models], [v.id for v in target.voices]
        if model is not None and model not in models:
            raise HTTPException(400, f"model must be one of {models}")
        if voice_name is not None and voice_name not in voices:
            raise HTTPException(400, f"voice must be one of {voices}")
        try:
            later = await engine.apply(name, model, voice_name)
        except key.KeyMissing as missing:
            raise HTTPException(400, str(missing)) from None
        return {**engine.settings, "later": later}

    @app.get("/api/voice", dependencies=api)
    async def voice_sample(voice_name: str = Query(alias="voice")) -> FileResponse:
        adapter = engine.adapter
        voices = [v.id for v in adapter.voices]
        if voice_name not in voices:
            raise HTTPException(400, f"voice must be one of {voices}")
        try:
            path = await engine.sample(voice_name)
        except NotImplementedError as error:
            raise HTTPException(501, str(error)) from None
        except Exception as error:
            said = key.redact(str(error) or type(error).__name__)  # a timeout carries no message
            raise HTTPException(502, (voice.quota_said(adapter) if adapter.refusal(said) else "") + said) from None
        return FileResponse(path, media_type="audio/wav")

    @app.post("/api/hangup", dependencies=api)
    async def hangup() -> dict[str, Any]:
        """Hanging up is muting: the call ends and stays ended across a page reload and a restart."""
        call = engine.call
        await engine.mute(True)
        return {"call": call.id if call else None}

    if (PAGE / "dist").is_dir():
        app.mount("/", StaticFiles(directory=PAGE / "dist", html=True), name="page")
    else:

        @app.get("/")
        async def not_built() -> HTMLResponse:
            return HTMLResponse(NOT_BUILT)

    return app


class _ToLoguru(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        logger.opt(exception=record.exc_info).log(record.levelname if record.levelname in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO", record.getMessage())


def log_line(text: str) -> str:
    """A log line with the API key and the page token (the socket's `k=` query) hidden."""
    return re.sub(r"([?&]k=)[^&\s\"']+", r"\1[token]", key.redact(text))


def log_setup(path: Path) -> None:
    """Every log line, Pipecat's, uvicorn's and Citadel's, goes through log_line into engine.log (mode 0600)."""
    file = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8", buffering=1)
    os.chmod(path, 0o600)
    logger.remove()
    logger.add(lambda message: file.write(log_line(str(message))), level=os.environ.get("CITADEL_LOG_LEVEL", "INFO"))
    logging.basicConfig(handlers=[_ToLoguru()], level=logging.INFO, force=True)


def port_bind(number: int) -> socket.socket:
    """The engine's port, taken before anything is written, so an engine that cannot have it leaves no trace."""
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", number))
    except OSError as error:
        sock.close()
        if error.errno != errno.EADDRINUSE:
            raise
        try:
            told = subprocess.run(["lsof", "-nP", f"-iTCP:{number}", "-sTCP:LISTEN", "-Fpc"], capture_output=True, text=True).stdout
        except FileNotFoundError:
            told = ""
        pid, name = re.search(r"^p(\d+)", told, re.M), re.search(r"^c(.+)", told, re.M)
        who = f"{name[1]} (pid {pid[1]})" if pid and name else "another program"
        raise RuntimeError(f"port {number} is taken by {who}: quit that program") from None
    return sock


def serve() -> None:
    import uvicorn

    state = state_dir()
    state.mkdir(parents=True, exist_ok=True)
    log_file().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    log_setup(log_file())
    held = lock(state / "engine.lock")
    if not held:
        raise RuntimeError(f"another engine already runs on {state}")
    try:
        sock = port_bind(port())
        engine = Engine(state, port())
        config = uvicorn.Config(app_make(engine), log_config=None, timeout_graceful_shutdown=1)
        uvicorn.Server(config).run(sockets=[sock])
    except Exception:
        logger.exception("the engine failed")
        raise
