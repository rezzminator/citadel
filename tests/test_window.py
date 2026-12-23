import json

import pytest
from fastapi.testclient import TestClient

from citadel import cli, window
from citadel.server import app_make
from test_server import TOKEN, engine  # noqa: F401 - the engine fixture

SAVED = {"x": 1512, "y": -40, "w": 1200, "h": 800, "fullscreen": True}
PRIMARY, SECOND = [0, 0, 1512, 982], [1512, -400, 2560, 1440]


@pytest.mark.parametrize(
    "displays, kept",
    [
        ([PRIMARY, SECOND], True),
        ([PRIMARY], False),  # the display it sat on is gone
        ([], False),  # the displays could not be read
        ([PRIMARY, [1512, -40, 601, 400]], False),  # centre (2112, 360) is just below the display's bottom edge (359)
        ([PRIMARY, [1512, -40, 601, 401]], True),  # one step inside
    ],
)
def test_a_saved_window_returns_only_to_a_display_that_still_holds_its_centre(displays, kept):
    assert window.placement(SAVED, displays) == (SAVED if kept else None)


def test_no_saved_window_means_default_placement():
    assert window.placement(None, [PRIMARY]) is None


@pytest.mark.parametrize(
    "given, said",
    [
        ({**SAVED, "x": 10.4, "w": 999.6}, {"x": 10, "y": -40, "w": 1000, "h": 800, "fullscreen": True}),
        ({**SAVED, "w": 100}, {**SAVED, "w": 100}),
        ({**SAVED, "w": 99}, "w and h must be at least 100"),
        ({**SAVED, "h": 99}, "w and h must be at least 100"),
        ({**SAVED, "x": "1"}, "x is missing or not a number"),
        ({k: v for k, v in SAVED.items() if k != "y"}, "y is missing or not a number"),
        ({**SAVED, "fullscreen": 1}, "fullscreen is missing or not true/false"),
        ([1, 2], "the bounds are not a JSON object"),
    ],
)
def test_bounds_are_checked_where_they_enter(given, said):
    if isinstance(said, dict):
        assert window.bounds_check(given) == said
    else:
        with pytest.raises(ValueError, match=said):
            window.bounds_check(given)


def test_the_window_route_keeps_the_bounds_for_the_next_start(engine, tmp_path):
    headers = {"X-Citadel-Key": TOKEN}
    with TestClient(app_make(engine)) as client:
        kept = client.post("/api/window", json=SAVED, headers=headers)
        refused = client.post("/api/window", json={**SAVED, "w": 5}, headers=headers)
        unkeyed = client.post("/api/window", json=SAVED)
    assert (kept.status_code, kept.json()) == (200, SAVED)
    assert json.loads((tmp_path / "window.json").read_text()) == SAVED
    assert (refused.status_code, refused.json()) == (400, {"detail": "w and h must be at least 100"})
    assert unkeyed.status_code == 403
    assert window.load(tmp_path) == SAVED


def test_a_missing_or_damaged_window_file_reads_as_nothing_saved(tmp_path):
    assert window.load(tmp_path) is None
    window.window_file(tmp_path).write_text("{not json")
    assert window.load(tmp_path) is None


def test_the_browser_is_told_where_to_open():
    assert window.browser_args(SAVED) == ["--window-position=1512,-40", "--window-size=1200,800"]
    assert window.browser_args(None) == []


@pytest.mark.parametrize("fullscreen", [True, False])
def test_the_placing_script_sets_position_size_and_full_screen(fullscreen):
    lines = [line.strip() for line in window.place_script({**SAVED, "fullscreen": fullscreen}).splitlines()]
    assert 'set w to a reference to (first window of proc whose name starts with "Citadel")' in lines  # by name it goes stale
    assert "set position of w to {1512, -40}" in lines
    assert "set size of w to {1200, 800}" in lines
    assert f'set value of attribute "AXFullScreen" of w to {str(fullscreen).lower()}' in lines


URL, ORIGIN = "http://127.0.0.1:4711/#k=abc", "http://127.0.0.1:4711,*"
NOW = 1_800_000_000.0
WEEK = 7 * 24 * 3600


def chrome(ago):
    return (NOW - ago + 11_644_473_600) * 1_000_000


ALLOWED = {"content_settings": {"exceptions": {"media_stream_mic": {ORIGIN: {"setting": 1, "last_used": "13442414337824689"}}}}}
ONCE = {"content_settings": {"exceptions": {"media_stream_mic": {ORIGIN: {"last_used": "13442363164453393"}}}}}
BLOCKED = {"content_settings": {"exceptions": {"media_stream_mic": {ORIGIN: {"setting": 2}}}}}
REFUSED = {"default_content_setting_values": {"media_stream_mic": 2}}  # by every site


def embargoed(ago, kind="ignore_embargo_days"):
    return {"content_settings": {"exceptions": {"permission_autoblocking_data": {ORIGIN: {"setting": {"AudioCapture": {"ignore_count": 5, kind: chrome(ago)}}}}}}}


def brave(root, last_used, **profiles):
    """A Brave folder: the profiles in order of growing recency, each with its `profile` preferences (a str: the raw file)."""
    cache = {name: {"active_time": float(n)} for n, name in enumerate(profiles)}
    (root / "Local State").write_text(json.dumps({"profile": {"last_used": last_used, "info_cache": cache}}))
    for name, held in profiles.items():
        (root / name).mkdir()
        (root / name / "Preferences").write_text(held if isinstance(held, str) else json.dumps({"profile": held}))
    return root


@pytest.mark.parametrize(
    "last_used, profiles, picked",
    [
        ("b", {"a": ALLOWED, "b": ONCE}, "a"),  # allowed for good wins over the last used
        ("a", {"a": ALLOWED, "b": ALLOWED}, "a"),  # of two allowed, the last used
        ("c", {"a": ALLOWED, "b": ALLOWED, "c": ONCE}, "b"),  # else the more recently active
        ("a", {"a": ONCE, "b": {}}, None),  # one-time grants only: no flag
        ("b", {"a": ONCE, "b": embargoed(WEEK - 1)}, "a"),
        ("b", {"a": ONCE, "b": embargoed(WEEK - 1, "dismiss_embargo_days")}, "a"),
        ("b", {"a": ONCE, "b": embargoed(WEEK)}, None),  # the embargo is over
        ("c", {"a": {}, "b": ONCE, "c": BLOCKED}, "b"),
        ("b", {"a": ONCE, "b": REFUSED}, "a"),
        ("b", {"a": {}, "b": {**REFUSED, **ALLOWED}}, "b"),  # but this one
        ("b", {"a": BLOCKED, "b": embargoed(1)}, None),  # no profile will ask
        ("a", {"a": ONCE, "b": BLOCKED}, None),  # the last used one asks
    ],
)
def test_the_window_opens_in_the_profile_that_keeps_the_microphone(tmp_path, capsys, last_used, profiles, picked):
    assert window.profile_pick(URL, brave(tmp_path, last_used, **profiles), NOW) == picked
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("damage", ["preferences", "state", "shape", "absent"])
def test_unreadable_brave_files_leave_the_profile_to_brave_and_say_why(tmp_path, capsys, damage):
    root = brave(tmp_path, "b", a=ALLOWED, b="{not json" if damage == "preferences" else ONCE)
    if damage in ("state", "shape"):
        (root / "Local State").write_text("{not json" if damage == "state" else '{"profile": []}')
    if damage == "absent":
        (root / "Local State").unlink()
    assert window.profile_pick(URL, root, NOW) is None
    said = capsys.readouterr().err
    assert said.startswith("Brave's profiles could not be read (") and said.count("\n") == 1


@pytest.mark.parametrize("held, flags", [(ALLOWED, ["--profile-directory=Profile 1"]), (ONCE, [])])
def test_the_page_is_opened_with_that_profile(tmp_path, monkeypatch, held, flags):
    ran = []
    monkeypatch.setattr(window, "BRAVE", brave(tmp_path, "Profile 1", **{"Profile 1": held}))
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    monkeypatch.setattr(cli.subprocess, "run", lambda args, **_: ran.append(args) or cli.subprocess.CompletedProcess(args, 0))
    cli.page_open(URL)
    assert ran == [["open", "-na", "Brave Browser", "--args", f"--app={URL}", *flags, "--autoplay-policy=no-user-gesture-required"]]
