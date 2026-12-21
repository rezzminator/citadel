import plistlib
import subprocess
import sys

import pytest

from citadel import app


def git(repo, *argv):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *argv], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path / "main"
    (repo / "page" / "src").mkdir(parents=True)
    git(tmp_path, "init", "-q", str(repo))
    for name in ("uv.lock", "page/src/main.js", "page/package.json", "README.md"):
        (repo / name).write_text("one")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "one")
    return repo


@pytest.mark.parametrize(
    "changed, steps",
    [
        ([], []),  # same commit: nothing to build
        (["README.md", "citadel/voice.py"], []),
        (["uv.lock"], [["uv", "sync"]]),
        (["pyproject.toml"], [["uv", "sync"]]),
        (["page/src/hud.js"], [["bun", "run", "build"]]),
        (["page/package.json"], [["bun", "install"], ["bun", "run", "build"]]),
        (["uv.lock", "page/src/main.js"], [["uv", "sync"], ["bun", "run", "build"]]),
        (["page/README.md"], []),
    ],
)
def test_the_launcher_builds_only_what_changed(changed, steps):
    assert app.launch_steps(changed, "uv", "bun") == steps


def test_changes_are_read_from_git_between_the_engines_commit_and_head(checkout):
    first = app.head(checkout)
    (checkout / "uv.lock").write_text("two")
    (checkout / "page" / "src" / "main.js").write_text("two")
    git(checkout, "commit", "-qam", "two")
    assert app.head(checkout) != first
    assert sorted(app.changed_files(checkout, first, app.head(checkout))) == ["page/src/main.js", "uv.lock"]
    assert app.changed_files(checkout, app.head(checkout), app.head(checkout)) == []
    assert app.changed_files(checkout, "0" * 40, app.head(checkout)) == ["uv.lock", "page/src/"]  # unknown commit: build all


def test_a_worktree_resolves_to_the_checkout_that_owns_it(checkout, tmp_path):
    git(checkout, "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "lane")
    assert app.main_checkout(tmp_path / "wt").resolve() == checkout.resolve()
    assert app.head(tmp_path) is None


def test_the_launcher_names_every_tool_by_absolute_path_and_the_main_checkout(tmp_path):
    script = app.launcher(tmp_path / "main", tmp_path / "state", ["/opt/bin/uv", "/srv/b/bun", "/usr/bin/git"], state_pinned=True)
    assert script.splitlines() == [
        "#!/bin/sh",
        'export PATH="/opt/bin:/srv/b:/usr/bin:/bin:/usr/sbin:/sbin"',
        f'export CITADEL_STATE="{tmp_path}/state"',
        f'mkdir -p "{tmp_path}/state"',
        f'cd "{tmp_path}/main" || exit 1',
        f'exec "/opt/bin/uv" run --project "{tmp_path}/main" citadel launch >> "{tmp_path}/state/app.log" 2>&1',
    ]


@pytest.mark.skipif(sys.platform != "darwin", reason="the app is macOS only")
def test_install_writes_a_bundle_with_icon_and_launcher(checkout, tmp_path):
    bundle = app.install(tmp_path / "Applications", checkout, tmp_path / "state")
    contents = bundle / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    assert (info["CFBundleExecutable"], info["CFBundleIconFile"], info["CFBundlePackageType"]) == ("Citadel", "Citadel", "APPL")
    launcher = contents / "MacOS" / "Citadel"
    assert launcher.stat().st_mode & 0o111 == 0o111
    assert f'cd "{checkout}" || exit 1' in launcher.read_text().splitlines()
    assert not any("CITADEL_STATE" in line for line in launcher.read_text().splitlines())
    assert (contents / "Resources" / "Citadel.icns").read_bytes()[:4] == b"icns"
