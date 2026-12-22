"""Where the engine's state lives and what it leaves there, for the engine and for every command beside it.

Only the standard library at import: `citadel tell` runs beside each chat and is polled, and the keeper must start
whatever else in the package is broken.

- state_dir, log_file, engine_file, pfm_db: the paths; settings_load: the adapter, model and voice in force.
- map_always: whether CITADEL_MAP asks for the fleet map each time; quiet_seconds: how long without a word makes a chat quiet.
- carry_on_mark, carry_on_take: how the next engine goes on where this one ended.
- write_private: a file replaced whole, mode 0600.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

PAGE = Path(__file__).parent.parent / "page"
CARRY_ON = "carry-on"  # the mark an ended engine leaves in the state directory: its page key


def state_dir() -> Path:
    base = os.environ.get("CITADEL_STATE") or Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state") / "citadel"
    return Path(base).expanduser()


def log_file() -> Path:
    """engine.log lives in /tmp/citadel (CITADEL_LOG_DIR overrides), so it is found at once when a call breaks."""
    return Path(os.environ.get("CITADEL_LOG_DIR") or "/tmp/citadel") / "engine.log"


def engine_file(state: Path) -> Path:
    return state / "engine.json"


def pfm_db() -> Path:
    """pfm's message ledger: CITADEL_PFM_DB, else pfm's state folder."""
    path = os.environ.get("CITADEL_PFM_DB")
    if path:
        return Path(path)
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(state) / "pfm" / "pfm.db"


def map_always() -> bool:
    """CITADEL_MAP=always: the open session is given the fleet map each time, changed or not."""
    return os.environ.get("CITADEL_MAP", "").strip() == "always"


def quiet_seconds() -> int:
    """CITADEL_QUIET_SECONDS: a chat working this long without a word has gone quiet."""
    return int(os.environ.get("CITADEL_QUIET_SECONDS", "").strip() or 900)


def carry_on_mark(state: Path, page_key: str) -> None:
    write_private(state / CARRY_ON, page_key)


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
    from loguru import logger

    from citadel import adapter as adapters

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


def write_private(path: Path, text: str) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(text)
    os.replace(tmp, path)
