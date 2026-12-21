"""Hot reload: what a change on disk runs, and when it may restart the owner's call."""

import os
import sys

import pytest

from citadel import dev


def test_the_engines_code_its_prompts_and_the_page_are_watched_and_nothing_else(tmp_path):
    for name in ("citadel/voice.md", "citadel/adapter/gemini.py", "page/src/a/b.js", "page/index.html", "tests/test_x.py", "README.md", "page/dist/x.js"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        os.utime(path, (1000, 1000))
    assert dev.stamps(tmp_path) == {"citadel/adapter/gemini.py": 1000, "citadel/voice.md": 1000, "page/index.html": 1000, "page/src/a/b.js": 1000}


@pytest.mark.parametrize(("call", "spoken"), [(None, False), ({"unspoken": 29.9}, True), ({"unspoken": 30}, False)])
def test_a_restart_waits_until_nobody_has_spoken_for_thirty_seconds(call, spoken):
    assert dev.spoken_lately(call) is spoken


@pytest.mark.parametrize(
    ("changed", "suites"),
    [({"citadel/voice.md"}, ["names", "engine"]), ({"page/index.html"}, ["page"]), ({"citadel/cli.py", "page/src/a.js"}, ["names", "engine", "page"])],
)
def test_a_change_runs_the_tests_of_the_side_it_touched(tmp_path, changed, suites):
    known = {"names": ([sys.executable, "-m", "ruff", "check", "-q", "citadel", "tests"], tmp_path), "engine": ([sys.executable, "-m", "pytest", "-q", "-x"], tmp_path), "page": (["bun", "test"], tmp_path / "page")}
    assert dev.checks(tmp_path, changed) == [known[suite] for suite in suites]


class Stop(Exception):
    pass


@pytest.mark.parametrize(("passing", "restarts"), [(True, 1), (False, 0)])
def test_a_settled_change_goes_live_once_and_one_that_fails_its_tests_never_does(tmp_path, monkeypatch, passing, restarts):
    code = tmp_path / "citadel" / "voice.py"
    code.parent.mkdir()
    code.write_text("old")
    os.utime(code, (1000, 1000))
    looks, went = [], []

    def look(_):
        looks.append(1)
        if len(looks) == 2:
            code.write_text("new")
            os.utime(code, (2000, 2000))
        if len(looks) == 8:
            raise Stop

    monkeypatch.setattr(dev.time, "sleep", look)
    monkeypatch.setattr(dev, "passes", lambda repo, changed: passing and changed == {"citadel/voice.py"})
    monkeypatch.setattr("citadel.cli.request", lambda state, method, path: {"call": None})
    with pytest.raises(Stop):
        dev.watch(tmp_path, went.append, tmp_path)
    assert went == [tmp_path] * restarts
