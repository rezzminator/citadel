import os
from importlib.metadata import EntryPoint
from types import SimpleNamespace

import pytest

from citadel import adapter as adapters


@pytest.fixture(autouse=True)
def wake_word_off(monkeypatch):
    """No engine a test starts downloads the wake word's model; a test of the word gives the engine its own spotter."""
    monkeypatch.setenv("CITADEL_WAKE_WORD", "0")


@pytest.fixture(autouse=True)
def no_real_ledger(monkeypatch, tmp_path):
    """No engine a test starts reads the messages of this machine's own chats."""
    monkeypatch.setenv("CITADEL_PFM_DB", str(tmp_path / "no-pfm.db"))


@pytest.fixture(autouse=True)
def no_real_herdr(monkeypatch, tmp_path_factory):
    """No engine a test starts reads the Herdr of this machine: the one it finds runs no session."""
    folder = tmp_path_factory.mktemp("herdr")
    script = folder / "herdr"
    script.write_text("""#!/bin/sh\necho '{"sessions": []}'\n""")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


@pytest.fixture(autouse=True)
def no_real_keyboard(monkeypatch):
    """No engine a test starts asks which chat is typed in on this machine; tests of keyboard.py call it directly."""
    monkeypatch.setattr("citadel.news.keyboard", SimpleNamespace(chat_at=lambda: None))


@pytest.fixture
def adapter_fake(monkeypatch):
    """The fake adapter, registered beside the installed ones the way a third party's package would be."""
    installed = adapters._points
    point = EntryPoint(name="fake", value="fake_adapter:Fake", group=adapters.GROUP)
    monkeypatch.setattr(adapters, "_points", lambda: {**installed(), "fake": point})
    monkeypatch.setattr(adapters, "_loaded", {})
    monkeypatch.setenv("CITADEL_FAKE_KEY", "fake-key-for-tests")
    return adapters.load("fake")
