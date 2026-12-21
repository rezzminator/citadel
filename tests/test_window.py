import json

import pytest
from fastapi.testclient import TestClient

from citadel import window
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
    assert "set position of w to {1512, -40}" in lines
    assert "set size of w to {1200, 800}" in lines
    assert f'set value of attribute "AXFullScreen" of w to {str(fullscreen).lower()}' in lines
