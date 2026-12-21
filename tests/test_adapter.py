from importlib.metadata import EntryPoint, entry_points

import pytest

from citadel import adapter as adapters
from citadel.adapter import Adapter

INSTALLED = sorted(point.name for point in entry_points(group=adapters.GROUP))


def test_the_installed_adapters_are_the_registered_ones():
    assert INSTALLED, f"no entry point in {adapters.GROUP}: the package is not installed"
    assert adapters.names() == INSTALLED


@pytest.mark.parametrize("name", INSTALLED)
def test_every_installed_adapter_describes_what_the_engine_and_the_meter_read(name):
    found = adapters.load(name)
    assert isinstance(found, Adapter) and found.name == name
    assert (bool(found.label), bool(found.provider), bool(found.key_env)) == (True, True, True), name
    assert found.models and found.voices, name
    assert found.model_of(found.model) is not None, f"{name}: default model {found.model!r} is not among its models"
    assert found.voice in {v.id for v in found.voices}, f"{name}: default voice {found.voice!r} is not among its voices"
    for model in found.models:
        assert 0 < model.trigger <= model.context, (name, model.id)
        ids = [limit.id for limit in model.limits]
        assert len(ids) == len(set(ids)), (name, model.id, ids)
        for limit in model.limits:
            assert limit.counts in ("tokens", "turns", "sessions") and limit.amount > 0 and limit.seconds > 0, (name, limit)
    assert len({v.id for v in found.voices}) == len(found.voices), name
    assert found.settings()["voices"] == [{"id": v.id, "word": v.word} for v in found.voices]


def test_an_adapter_is_loaded_once_and_an_unknown_name_says_what_is_registered(adapter_fake):
    assert adapters.load("fake") is adapter_fake
    with pytest.raises(ValueError) as unknown:
        adapters.load("nobody")
    assert str(unknown.value) == f"no voice adapter named 'nobody'; registered: {', '.join(sorted(INSTALLED + ['fake']))}"


def test_a_name_two_packages_register_is_refused_and_one_registration_loads(monkeypatch):
    point = EntryPoint(name="twin", value="fake_adapter:Fake", group=adapters.GROUP)
    monkeypatch.setattr(adapters, "_loaded", {})
    monkeypatch.setattr(adapters, "entry_points", lambda group: [point])
    assert adapters.load("twin").name == "fake"
    monkeypatch.setattr(adapters, "_loaded", {})
    monkeypatch.setattr(adapters, "entry_points", lambda group: [point, point])
    assert adapters.names() == ["twin"]
    with pytest.raises(ValueError) as twice:
        adapters.load("twin")
    assert str(twice.value) == "the voice adapter 'twin' is registered by more than one package"
