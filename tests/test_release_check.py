"""scripts/release-check.sh, run on a copy of the files it reads."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MANIFESTS = ("plugins/citadel/.claude-plugin/plugin.json", "plugins/citadel/.codex-plugin/plugin.json")


@pytest.mark.parametrize(
    "base, code, line",
    [
        (["1.0.0"], 0, "PASS release 1.0.1: versions agree, CHANGELOG dated, past 1.0.0"),
        (["1.0.1"], 1, "FAIL version 1.0.1 has not moved past main's 1.0.1"),
        ([""], 2, "ERROR main's version is empty"),
    ],
)
def test_the_version_on_main_is_compared_or_the_check_fails(tmp_path, base, code, line):
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts/release-check.sh", tmp_path / "scripts")
    (tmp_path / "VERSION").write_text("1.0.1\n")
    (tmp_path / "CHANGELOG.md").write_text("## [1.0.1] — 2026-01-02\n\n- A change.\n")
    for manifest in MANIFESTS:
        (tmp_path / manifest).parent.mkdir(parents=True)
        (tmp_path / manifest).write_text(json.dumps({"version": "1.0.1"}))

    run = subprocess.run(
        ["bash", tmp_path / "scripts/release-check.sh", *base], capture_output=True, text=True, timeout=30
    )

    assert (run.returncode, run.stdout.strip()) == (code, line)
