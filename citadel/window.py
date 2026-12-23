"""Where the page's window sits, so the next start opens it there.

- save, load: `{state}/window.json`, written by `POST /api/window` and by the restart's System Events read
- placement: the saved bounds when their display is still there, else None (the default placement)
- live_read, place_set: the real window through macOS System Events
- browser_args: the Brave flags that place a new window (honoured only when Brave is not yet running)
- profile_pick: the Brave profile the window should open in, for the microphone permission Brave keeps per profile
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MIN_SIDE = 100  # a window smaller than this was never a page window
PLACE_SECONDS = 5
BRAVE = Path.home() / "Library/Application Support/BraveSoftware/Brave-Browser"
EMBARGO_SECONDS = 7 * 24 * 3600  # how long Chromium refuses without asking after ignored or dismissed prompts
_CHROME_EPOCH = 11_644_473_600  # seconds from 1601, where Chromium's times start, to 1970

# `a reference to` keeps the search itself: a plain `set w to` keeps the window's name of that moment, and the title
# changes while a call opens.

_LIVE = """tell application "System Events"
    repeat with proc in (every process whose name starts with "Brave")
        if exists (first window of proc whose name starts with "Citadel") then
            set w to a reference to (first window of proc whose name starts with "Citadel")
            set p to position of w
            set s to size of w
            set f to value of attribute "AXFullScreen" of w
            return (item 1 of p as text) & "," & (item 2 of p as text) & "," & (item 1 of s as text) & "," & (item 2 of s as text) & "," & (f as text)
        end if
    end repeat
    return ""
end tell"""

_PLACE = """tell application "System Events"
    repeat with proc in (every process whose name starts with "Brave")
        if exists (first window of proc whose name starts with "Citadel") then
            set w to a reference to (first window of proc whose name starts with "Citadel")
            set position of w to {%(x)d, %(y)d}
            set size of w to {%(w)d, %(h)d}
            set value of attribute "AXFullScreen" of w to %(fullscreen)s
            return "set"
        end if
    end repeat
    return ""
end tell"""

# NSScreen frames have a bottom-left origin; System Events positions are top-left from the primary display's top.
_DISPLAYS = """ObjC.import('AppKit');
const screens = $.NSScreen.screens; const top = screens.objectAtIndex(0).frame;
const out = [];
for (let i = 0; i < screens.count; i++) { const f = screens.objectAtIndex(i).frame;
  out.push([f.origin.x, top.size.height - (f.origin.y + f.size.height), f.size.width, f.size.height].map(Math.round)); }
JSON.stringify(out);"""


def window_file(state: Path) -> Path:
    return state / "window.json"


def bounds_check(found: Any) -> dict[str, Any]:
    """The bounds {x, y, w, h, fullscreen} from a body, or ValueError saying which field is wrong."""
    if not isinstance(found, dict):
        raise ValueError("the bounds are not a JSON object")
    for field in ("x", "y", "w", "h"):
        if type(found.get(field)) not in (int, float):
            raise ValueError(f"{field} is missing or not a number")
    if not isinstance(found.get("fullscreen"), bool):
        raise ValueError("fullscreen is missing or not true/false")
    if found["w"] < MIN_SIDE or found["h"] < MIN_SIDE:
        raise ValueError(f"w and h must be at least {MIN_SIDE}")
    return {"x": round(found["x"]), "y": round(found["y"]), "w": round(found["w"]), "h": round(found["h"]), "fullscreen": found["fullscreen"]}


def save(state: Path, found: Any) -> dict[str, Any]:
    bounds = bounds_check(found)
    window_file(state).write_text(json.dumps(bounds), encoding="utf-8")
    return bounds


def load(state: Path) -> dict[str, Any] | None:
    """The saved bounds, or None when none were saved or the file is damaged."""
    try:
        return bounds_check(json.loads(window_file(state).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def placement(saved: dict[str, Any] | None, displays: list[list[int]]) -> dict[str, Any] | None:
    """The saved bounds when the window's centre lies on a display that is still there, else None (default placement)."""
    if not saved:
        return None
    cx, cy = saved["x"] + saved["w"] / 2, saved["y"] + saved["h"] / 2
    for x, y, w, h in displays:
        if x <= cx < x + w and y <= cy < y + h:
            return saved
    return None


def displays() -> list[list[int]]:
    """Each display as [x, y, w, h] in System Events coordinates; [] when they cannot be read."""
    if sys.platform != "darwin":
        return []
    done = subprocess.run(["osascript", "-l", "JavaScript", "-e", _DISPLAYS], capture_output=True, text=True)
    try:
        return json.loads(done.stdout)
    except ValueError:
        print(f"the displays could not be read ({done.stderr.strip()}); the window opens at the default place", file=sys.stderr)
        return []


def live_read() -> dict[str, Any] | None:
    """The open page window's real bounds through System Events, None when none is open or System Events refuses (said on stderr)."""
    if sys.platform != "darwin":
        return None
    done = subprocess.run(["osascript", "-e", _LIVE], capture_output=True, text=True)
    if done.returncode != 0:
        print(f"the window's place could not be read ({done.stderr.strip()}); the last saved one is used", file=sys.stderr)
        return None
    parts = done.stdout.strip().split(",")
    if len(parts) != 5:
        return None
    try:
        return bounds_check({"x": int(parts[0]), "y": int(parts[1]), "w": int(parts[2]), "h": int(parts[3]), "fullscreen": parts[4] == "true"})
    except ValueError:
        return None


def profile_pick(url: str, root: Path | None = None, now: float | None = None) -> str | None:
    """The profile directory to open `url` in: the most recently used one that allows its microphone for good; with none,
    the most recently used one that will still ask, only when the last used one refuses without asking. None: leave
    Brave its own choice, also when its files cannot be read (said on stderr). Brave's files are only read."""
    root = root or BRAVE
    now = time.time() if now is None else now
    origin = "{0.scheme}://{0.netloc},*".format(urlsplit(url))
    try:
        state = json.loads((root / "Local State").read_text(encoding="utf-8"))["profile"]
        last, cache = state.get("last_used"), state["info_cache"]
        recent = sorted(cache, key=lambda name: (name == last, cache[name].get("active_time", 0)), reverse=True)
        allowed, refusing = [], set()
        for name in recent:
            held = json.loads((root / name / "Preferences").read_text(encoding="utf-8"))["profile"]
            found = held.get("content_settings", {}).get("exceptions", {})
            usual = held.get("default_content_setting_values", {}).get("media_stream_mic")  # his choice for every site
            setting = found.get("media_stream_mic", {}).get(origin, {}).get("setting", usual)
            blocked = found.get("permission_autoblocking_data", {}).get(origin, {}).get("setting", {}).get("AudioCapture", {})
            since = max(blocked.get("ignore_embargo_days", 0), blocked.get("dismiss_embargo_days", 0))
            if setting == 1:
                allowed.append(name)
            elif setting == 2 or now - (since / 1_000_000 - _CHROME_EPOCH) < EMBARGO_SECONDS:
                refusing.add(name)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"Brave's profiles could not be read ({type(error).__name__}: {error}); the window opens in the profile Brave picks", file=sys.stderr)
        return None
    if allowed:
        return allowed[0]
    if last not in refusing:
        return None
    return next((name for name in recent if name not in refusing), None)


def browser_args(place: dict[str, Any] | None) -> list[str]:
    if not place:
        return []
    return [f"--window-position={place['x']},{place['y']}", f"--window-size={place['w']},{place['h']}"]


def place_script(place: dict[str, Any]) -> str:
    return _PLACE % {**place, "fullscreen": "true" if place["fullscreen"] else "false"}


def place_set(place: dict[str, Any], seconds: float = PLACE_SECONDS) -> bool:
    """Puts the new page window at `place` through System Events once it exists (polled up to `seconds`), and into macOS
    full screen when it was. Brave ignores --window-position when it hands a new --app window to a running Brave, so this
    is the placement that counts. False says the window never appeared or System Events refused (said on stderr)."""
    deadline = time.monotonic() + seconds
    while True:
        done = subprocess.run(["osascript", "-e", place_script(place)], capture_output=True, text=True)
        if done.returncode == 0 and done.stdout.strip() == "set":
            return True
        if time.monotonic() > deadline:
            print(f"the window could not be placed ({done.stderr.strip() or 'no window appeared'})", file=sys.stderr)
            return False
        time.sleep(0.4)
