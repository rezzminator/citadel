import os
import subprocess
from types import SimpleNamespace

import reaper


def test_where_ps_tells_the_environment_the_reaper_is_not_its_own_prey(monkeypatch):
    listed = f"{os.getpid()} python reaper.py TEST_RUN=x\n7 engine TEST_RUN=x\n8 engine TEST_RUN=y\n"
    monkeypatch.setattr(os.path, "isdir", lambda path: False)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout=listed))
    assert reaper.marked("TEST_RUN=x") == [7]
