"""The local HTTP server: the page, the audio connection, the events socket and /api/*.

- Engine: what one running Citadel holds: journal, ledger, fleet, settings, the page token, the open call.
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

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

import citadel
from citadel import key, voice
from citadel.journal import Journal

PAGE = Path(__file__).parent.parent / "page"
ASK_SECONDS = 180
CHAT_CACHE_SECONDS = 5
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


def settings_load(state: Path) -> dict[str, str]:
    """settings.json's model and voice, else CITADEL_MODEL and CITADEL_VOICE, else the defaults."""
    try:
        stored = json.loads((state / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    return {
        "model": stored.get("model") or os.environ.get("CITADEL_MODEL") or voice.MODEL,
        "voice": stored.get("voice") or os.environ.get("CITADEL_VOICE") or voice.VOICE,
    }


def _write_private(path: Path, text: str) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(text)
    os.replace(tmp, path)


class Engine:
    def __init__(self, state: Path, port: int, token: str | None = None, chats: Any = None, fleet: Any = None, ledger: Any = None):
        """`chats`, `fleet` and `ledger` are built from piece B's modules unless a test hands its own."""
        from citadel import chats as chat_door
        from citadel.fleet import Fleet
        from citadel.ledger import Ledger

        self.state, self.port = state, port
        self.state.mkdir(parents=True, exist_ok=True)
        self.key = key.load(state)
        self.journal = Journal(state / "journal")
        self.ledger = ledger or Ledger(self.journal, state / "ledger.json")
        self.chats = chats or chat_door
        self.fleet = fleet or Fleet(self.chats, self.journal, self.ledger)
        self.settings = settings_load(state)
        self.token = token or secrets.token_urlsafe(24)
        self.pointed: str | None = None
        self.call: voice.Call | None = None
        self._opening = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._fleet_task: asyncio.Task | None = None
        self._chat_cache: dict[str, tuple[float, dict]] = {}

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

    async def apply(self, model: str | None, voice_name: str | None) -> None:
        if self.call:
            await self.call.apply(model, voice_name)
        self.settings.update({k: v for k, v in (("model", model), ("voice", voice_name)) if v})
        _write_private(self.state / "settings.json", json.dumps(self.settings))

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
        return {"call": call.id, "mode": call.mode, "model": call.model, "voice": call.voice, "window": call.window}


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
            "settings": {**engine.settings, "models": voice.MODELS, "voices": voice.VOICES},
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
        model, voice_name = found.get("model"), found.get("voice")
        if model is not None and model not in voice.MODELS:
            raise HTTPException(400, f"model must be one of {voice.MODELS}")
        if voice_name is not None and voice_name not in voice.VOICES:
            raise HTTPException(400, f"voice must be one of {voice.VOICES}")
        await engine.apply(model, voice_name)
        return engine.settings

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
