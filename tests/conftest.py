from importlib.metadata import EntryPoint

import pytest

from citadel import adapter as adapters


@pytest.fixture
def adapter_fake(monkeypatch):
    """The fake adapter, registered beside the installed ones the way a third party's package would be."""
    installed = adapters._points
    point = EntryPoint(name="fake", value="fake_adapter:Fake", group=adapters.GROUP)
    monkeypatch.setattr(adapters, "_points", lambda: {**installed(), "fake": point})
    monkeypatch.setattr(adapters, "_loaded", {})
    monkeypatch.setenv("CITADEL_FAKE_KEY", "fake-key-for-tests")
    return adapters.load("fake")
