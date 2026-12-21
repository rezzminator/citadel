"""The local HTTP server: the page, the audio connection, the events socket and /api/*.

- Engine: what one running Citadel holds: journal, ledger, fleet, adapter, quota, settings, the page token, the open call.
- app_make: the FastAPI app over an Engine; every /api/* route checks the page token.
- serve: the engine in the foreground on 127.0.0.1 (`citadel serve`), logging redacted to engine.log.
- log_line: a log line with the key and the page token hidden.
- state_dir, engine_file, settings_load: where the state lives and what a running engine wrote.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

import citadel
from citadel import adapter as adapters
from citadel import key, voice
from citadel.journal import Journal
from citadel.quota import Quota

PAGE = Path(__file__).parent.parent / "page"
ASK_SECONDS = 180
CHAT_CACHE_SECONDS = 5
CARRY_ON = "carry-on"  # the mark `citadel restart` leaves in the state directory
SAMPLE = "Good evening, my friend. I am {voice}, and the citadel is listening."
NOT_BUILT = """<!doctype html><title>Citadel</title>
<body style="font-family: sans-serif; padding: 2em">
<h1>Citadel</h1><p>The view is not built.</p>
<p>Build it with <code>bun install &amp;&amp; bun run build</code> in <code>page/</code>, or run <code>citadel up</code>.</p>
</body>"""


def state_dir() -> Path:
    base = os.environ.get("CITADEL_STATE") or Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state") / "citadel"
    return Path(base).expanduser()


def engine_file(state: Path) -> Path:
    return state / "engine.json"


def carry_on_take(state: Path) -> bool:
    """Whether `citadel restart` asked this engine's first call to carry on the last call; the mark is used once."""
    mark = state / CARRY_ON
    try:
        mark.unlink()
        return True
    except FileNotFoundError:
        return False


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
    def __init__(self, state: Path, port: int, token: str | None = None, chats: Any = None, fleet: Any = None, ledger: Any = None):
        """`chats`, `fleet` and `ledger` are built from piece B's modules unless a test hands its own."""
        from citadel import chats as chat_door
        from citadel.fleet import Fleet
        from citadel.ledger import Ledger

        self.state, self.port = state, port
        self.state.mkdir(parents=True, exist_ok=True)
        self.settings = settings_load(state)
        self.adapter = adapters.load(self.settings["adapter"])
        self.key = key.load(state, self.adapter)
        self.journal = Journal(state / "journal")
        self.quota = Quota(self.journal, self.adapter, self.settings["model"])
        self.ledger = ledger or Ledger(self.journal, state / "ledger.json")
        self.chats = chats or chat_door
        self.fleet = fleet or Fleet(self.chats, self.journal, self.ledger)
        self.token = token or secrets.token_urlsafe(24)
        self.carry_on = carry_on_take(state)
        self.pointed: str | None = None
        self.call: voice.Call | None = None
        self._opening = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._fleet_task: asyncio.Task | None = None
        self._chat_cache: dict[str, tuple[float, dict]] = {}
        self._samples: dict[tuple[str, str], asyncio.Lock] = {}

    async def start(self) -> None:
        self.journal.append("engine.start", version=citadel.__version__, pid=os.getpid(), port=self.port)
        dead = self.ledger.state.get("call")
        if dead:  # the engine before this one died with a call open: it ended then
            self.journal.append("call.end", call=dead, reason="engine died")
        _write_private(engine_file(self.state), json.dumps({"pid": os.getpid(), "port": self.port, "key": self.token}))
        self._unsubscribe = self.journal.subscribe(self._on_event)
        self._fleet_task = asyncio.ensure_future(self.fleet.run())

    async def stop(self, reason: str) -> None:
        if self.call:
            await self.call.close("engine stop")
        if self._fleet_task:
            self._fleet_task.cancel()
            with contextlib.suppress(BaseException):
                await self._fleet_task
        self._unsubscribe()
        self.quota.close()
        self.journal.append("engine.stop", reason=reason)
        with contextlib.suppress(FileNotFoundError):
            engine_file(self.state).unlink()

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_event(self, event: dict[str, Any]) -> None:
        kind = event["kind"]
        if kind == "point":
            self.pointed = event["chat"]
        elif kind == "chat.answered" and event["watched"] and self.call:
            self._spawn(self.call.tell(f"{event['chat'].partition(':')[2]} answered: {event['head']}"))
        elif kind == "chat.told" and self.call:
            self._spawn(self.call.tell(f"{event['sender']} says: {event['text']}"))

    def on_call_closed(self, call: voice.Call) -> None:
        if self.call is call:
            self.call = None
            if (self.quota.adapter, self.quota.model) != (self.adapter, self.settings["model"]):
                self.quota.use(self.adapter, self.settings["model"])  # the call kept its model; the meter now follows the settings

    async def text_call(self) -> voice.Call:
        """The open call, or a new text call."""
        async with self._opening:
            if not self.call or self.call.closed:
                self.call = await voice.Call.open_text(self)
            return self.call

    async def audio_call(self, connection: Any) -> None:
        async with self._opening:
            if self.call:
                await self.call.close("replaced")
            self.call = await voice.Call.open_audio(self, connection)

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
            "mode": call.mode,
            "adapter": call.adapter.name,
            "model": call.model,
            "voice": call.voice,
            "context": call.context,
            "trigger": call.trigger,
            "window": call.window,
        }


def app_make(engine: Engine) -> FastAPI:
    @contextlib.asynccontextmanager
    async def life(app: FastAPI):
        await engine.start()
        try:
            yield
        finally:
            with contextlib.suppress(Exception):
                await webrtc.close()
            await engine.stop("stop")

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
    async def events(socket: WebSocket, since: int = 0, k: str | None = None) -> None:
        if not token_ok(k):
            await socket.close(code=1008)  # before accept: the handshake is answered 403
            return
        await socket.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict] = asyncio.Queue()
        stop = engine.journal.subscribe(lambda event: loop.call_soon_threadsafe(queue.put_nowait, event))
        try:
            now = engine.journal.last_seq
            await socket.send_json({"hello": {"seq": now, "version": citadel.__version__}})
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

    @app.get("/api/state", dependencies=api)
    async def state() -> dict[str, Any]:
        return {
            "engine": {"version": citadel.__version__, "pid": os.getpid(), "port": engine.port},
            "call": engine.call_view(),
            "fleet": {"rows": list(engine.fleet.rows().values()), "failures": engine.fleet.failures()},
            "ledger": engine.ledger.state,
            "settings": engine.settings_view(),
            "quota": engine.quota.view(time.time()),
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
        text = text_of(await body(request))
        call = await engine.text_call()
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
        call = engine.call
        if not call:
            return {"call": None}
        await call.close("hangup")
        return {"call": call.id}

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


def serve() -> None:
    import uvicorn

    state = state_dir()
    state.mkdir(parents=True, exist_ok=True)
    log_setup(state / "engine.log")
    port = int(os.environ.get("CITADEL_PORT", "4711"))
    try:
        engine = Engine(state, port)
        config = uvicorn.Config(app_make(engine), host="127.0.0.1", port=port, log_config=None, timeout_graceful_shutdown=3)
        uvicorn.Server(config).run()
    except Exception:
        logger.exception("the engine failed")
        raise
