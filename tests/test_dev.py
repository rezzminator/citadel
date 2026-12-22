"""Hot reload: what a change on disk runs, and when it may restart the owner's call."""

import os
import subprocess
import sys

import pytest

from citadel import dev, keeper


def test_the_engines_code_its_prompts_and_the_page_are_watched_and_nothing_else(tmp_path):
    for name in ("citadel/voice.md", "citadel/adapter/gemini.py", "page/src/a/b.js", "page/index.html", "page/bun.lock", "tests/test_x.py", "README.md", "page/dist/x.js"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        os.utime(path, (1000, 1000))
    assert dev.stamps(tmp_path) == {"citadel/adapter/gemini.py": 1000, "citadel/voice.md": 1000, "page/bun.lock": 1000, "page/index.html": 1000, "page/src/a/b.js": 1000}


@pytest.mark.parametrize(("call", "spoken"), [(None, False), ({"unspoken": 29.9}, True), ({"unspoken": 30}, False)])
def test_a_restart_waits_until_nobody_has_spoken_for_thirty_seconds(call, spoken):
    assert dev.spoken_lately(call) is spoken


@pytest.mark.parametrize(
    ("changed", "suites"),
    [({"citadel/voice.md"}, ["names", "engine"]), ({"page/index.html"}, ["page"]), ({"page/package.json"}, ["packages", "page"]), ({"citadel/cli.py", "page/src/a.js"}, ["names", "engine", "page"])],
)
def test_a_change_runs_the_tests_of_the_side_it_touched(tmp_path, changed, suites):
    known = {"names": ([sys.executable, "-m", "ruff", "check", "-q", "citadel", "tests"], tmp_path), "engine": ([sys.executable, "-m", "pytest", "-q", "-x"], tmp_path), "page": (["bun", "test"], tmp_path / "page"), "packages": (["bun", "install"], tmp_path / "page")}
    assert dev.checks(tmp_path, changed) == [known[suite] for suite in suites]


def test_the_tests_run_without_the_running_engines_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CITADEL_KEY_FILE", "/his/key")
    look = "import os, sys; sys.exit([n for n in os.environ if n.startswith('CITADEL_')] != [] or 'PATH' not in os.environ)"
    monkeypatch.setattr(dev, "checks", lambda repo, changed: [([sys.executable, "-c", look], tmp_path)])
    assert dev.passes(tmp_path, {"citadel/voice.py"}) is True


@pytest.mark.parametrize(("extra", "code", "said"), [([], 1, "citadel dev: a hot reload already runs here; it writes to dev.log beside engine.log"), (["--kept", "1"], 0, "")], ids=["by hand", "its keeper gone"])
def test_a_second_loop_by_hand_is_refused_and_a_kept_one_waits_then_leaves_with_its_keeper(tmp_path, monkeypatch, extra, code, said):
    monkeypatch.setenv("CITADEL_STATE", str(tmp_path))
    held = keeper.lock(tmp_path / "dev.lock")
    loop = subprocess.Popen([sys.executable, "-m", "citadel.cli", "dev", *extra], stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
    if extra:
        with pytest.raises(subprocess.TimeoutExpired):
            loop.wait(4)
        held.close()
    last = (loop.communicate(timeout=60)[1].strip().splitlines() or [""])[-1]  # a loop that leaves quietly says nothing
    assert (loop.returncode, last if said else "") == (code, said)


class Stop(Exception):
    pass


def test_a_change_that_failed_is_tested_again_with_the_next_one(tmp_path, monkeypatch):
    looks, tested, went = [], [], []
    keeper.wish_write(tmp_path, "up")

    def look(_):
        looks.append(1)
        for at, name in ((2, "citadel/voice.py"), (4, "page/src/main.js")):
            if len(looks) == at:
                (tmp_path / name).parent.mkdir(parents=True)
                (tmp_path / name).write_text("new")
                os.utime(tmp_path / name, (at * 1000, at * 1000))
        if len(looks) == 6:
            raise Stop

    monkeypatch.setattr(dev.time, "sleep", look)
    monkeypatch.setattr(dev, "passes", lambda repo, changed: tested.append(sorted(changed)))
    with pytest.raises(Stop):
        dev.watch(tmp_path, went.append, tmp_path)
    assert (tested, went) == ([["citadel/voice.py"], ["citadel/voice.py", "page/src/main.js"]], [])


@pytest.mark.parametrize(
    ("passing", "wish", "engine_since", "edit_at_look", "restarts"),
    [(True, "up", None, 2, 1), (False, "up", None, 2, 0), (True, "stopped", None, 2, 0), (True, "up", 1500, 0, 1), (True, "up", 2500, 0, 0)],
    ids=["passes", "fails its tests", "he stopped the engine", "made while no loop ran", "already in the engine"],
)
def test_a_settled_change_goes_live_once_unless_its_tests_fail_or_he_stopped_the_engine(tmp_path, monkeypatch, passing, wish, engine_since, edit_at_look, restarts):
    code = tmp_path / "citadel" / "voice.py"
    code.parent.mkdir()
    code.write_text("old")
    os.utime(code, (1000, 1000))
    looks, went = [], []
    keeper.wish_write(tmp_path, wish)
    if engine_since:
        (tmp_path / "engine.json").write_text("{}")
        os.utime(tmp_path / "engine.json", (engine_since, engine_since))
        monkeypatch.setattr(keeper, "engine_found", lambda state: {"pid": 1})

    def edit():
        code.write_text("new")
        os.utime(code, (2000, 2000))

    if edit_at_look == 0:
        edit()

    def look(_):
        looks.append(1)
        if len(looks) == edit_at_look:
            edit()
        if len(looks) == 8:
            raise Stop

    monkeypatch.setattr(dev.time, "sleep", look)
    monkeypatch.setattr(dev, "passes", lambda repo, changed: passing and changed == {"citadel/voice.py"})
    monkeypatch.setattr("citadel.cli.request", lambda state, method, path: {"call": None})
    with pytest.raises(Stop):
        dev.watch(tmp_path, went.append, tmp_path)
    assert went == [tmp_path] * restarts
