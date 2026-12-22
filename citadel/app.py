"""The Spotlight app: `citadel app` installs Citadel.app, whose launcher starts Citadel on the code `citadel install` keeps.

- install: Info.plist, the icon, the launcher
- launch_steps: the build decision, from what changed between the engine's commit and HEAD
- head, main_checkout, changed_files: the git facts both the engine and the launcher read
"""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ICON = Path(__file__).parent / "assets" / "icon-1024.png"
ICON_SIZES = (16, 32, 128, 256, 512)  # each also at 2x
NAME = "Citadel"
EVERYTHING = ["uv.lock", "page/package.json", "page/src/"]  # as if all of it had changed: every build step
PAGE_SOURCES = ("page/src/", "page/index.html", "page/package.json", "page/bun.lock", "page/fixtures/")


def head(repo: Path) -> str | None:
    """The commit `repo` stands on, None when it is not a git checkout."""
    done = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


def main_checkout(here: Path) -> Path:
    """The main working tree of the repo `here` sits in (a worktree resolves to the checkout that owns it)."""
    done = subprocess.run(["git", "-C", str(here), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
    if done.returncode != 0:
        raise ValueError(f"{here} is not in a git checkout: {done.stderr.strip()}")
    return Path(done.stdout.strip()).parent


def launch_steps(changed: list[str], uv: str, bun: str) -> list[list[str]]:
    """The build commands for the files that changed between the engine's commit and HEAD."""
    steps: list[list[str]] = []
    if "uv.lock" in changed or "pyproject.toml" in changed:
        steps.append([uv, "sync"])
    if any(path.startswith(PAGE_SOURCES) for path in changed):
        if "page/package.json" in changed or "page/bun.lock" in changed:
            steps.append([bun, "install"])
        steps.append([bun, "run", "build"])
    return steps


def changed_files(repo: Path, old: str, new: str) -> list[str]:
    done = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", old, new], capture_output=True, text=True)
    if done.returncode != 0:  # an unknown old commit: build everything
        return EVERYTHING
    return done.stdout.split()


def plist() -> bytes:
    return plistlib.dumps(
        {
            "CFBundleName": NAME,
            "CFBundleDisplayName": NAME,
            "CFBundleIdentifier": "dev.citadel.app",
            "CFBundleExecutable": NAME,
            "CFBundleIconFile": NAME,
            "CFBundlePackageType": "APPL",
            "CFBundleVersion": "1",
            "LSUIElement": True,  # the launcher runs for seconds; no Dock icon to bounce
        }
    )


def launcher(repo: Path, state: Path, tools: list[str], state_pinned: bool) -> str:
    """The launcher script (tools[0] is uv): a Finder launch has a bare PATH, so every tool's directory is written in."""
    path = ":".join(dict.fromkeys([str(Path(tool).parent) for tool in tools] + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
    lines = ["#!/bin/sh", f'export PATH="{path}"']
    if state_pinned:
        lines.append(f'export CITADEL_STATE="{state}"')
    lines += [f'mkdir -p "{state}"', f'cd "{repo}" || exit 1', f'exec "{tools[0]}" run --project "{repo}" citadel launch >> "{state}/app.log" 2>&1', ""]
    return "\n".join(lines)


def icns_build(png: Path, out: Path, work: Path) -> None:
    """The .icns from the 1024 px PNG, by macOS sips and iconutil."""
    iconset = work / "Citadel.iconset"
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir(parents=True)
    for size in ICON_SIZES:
        for scale in (1, 2):
            target = iconset / f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            subprocess.run(["sips", "-z", str(size * scale), str(size * scale), str(png), "--out", str(target)], check=True, capture_output=True)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True, capture_output=True)


def install(apps: Path, repo: Path, state: Path, state_pinned: bool = False) -> Path:
    """Writes `{apps}/Citadel.app`, its launcher pointing at `repo`; returns the bundle."""
    if sys.platform != "darwin":
        raise ValueError("the app is for macOS only")
    tools = {name: shutil.which(name) for name in ("uv", "bun", "git")}
    if missing := [name for name, found in tools.items() if not found]:
        raise ValueError(f"not on PATH: {', '.join(missing)}")
    bundle = apps / f"{NAME}.app"
    shutil.rmtree(bundle, ignore_errors=True)
    (bundle / "Contents" / "MacOS").mkdir(parents=True)
    (bundle / "Contents" / "Resources").mkdir()
    (bundle / "Contents" / "Info.plist").write_bytes(plist())
    script = bundle / "Contents" / "MacOS" / NAME
    script.write_text(launcher(repo, state, [str(tools["uv"]), str(tools["bun"]), str(tools["git"])], state_pinned), encoding="utf-8")
    script.chmod(0o755)
    with tempfile.TemporaryDirectory() as work:
        icns_build(ICON, bundle / "Contents" / "Resources" / f"{NAME}.icns", Path(work))
    subprocess.run(["touch", str(bundle)], check=False)
    subprocess.run(["mdimport", str(bundle)], check=False, capture_output=True)  # so Spotlight lists it now
    return bundle
