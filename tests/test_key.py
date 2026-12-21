from types import SimpleNamespace

import pytest

from citadel import key

ADAPTER = SimpleNamespace(name="some", key_env="SOME_API_KEY")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("abc.DEF-123\n", "abc.DEF-123"),
        ("API_KEY=abc.DEF-123\nNAME=some-name\n", "abc.DEF-123"),
        ('NAME=some-name\nAPI_KEY="abc"\n', "abc"),
        ("NAME=some-name\n", ""),
        ("two words\n", ""),
        ("line-one\nline-two\n", ""),
        ("", ""),
    ],
)
def test_parse_reads_a_bare_key_or_an_api_key_line(raw, expected):
    assert key.parse(raw) == expected


def test_load_takes_the_adapters_environment_before_the_file_and_redact_hides_what_was_loaded(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(key, "_values", set())
    monkeypatch.delenv("SOME_API_KEY", raising=False)
    monkeypatch.delenv("CITADEL_KEY_FILE", raising=False)
    assert key.redact("nothing loaded yet") == "nothing loaded yet"

    with pytest.raises(key.KeyMissing) as caught:
        key.load(tmp_path, ADAPTER)
    assert str(caught.value) == (
        f"no API key: set SOME_API_KEY, or put the key in {tmp_path / 'some.key'} "
        "(No such file or directory)"
    )

    (tmp_path / "some.key").write_text("NAME=some-name\n")
    with pytest.raises(key.KeyMissing) as caught:
        key.load(tmp_path, ADAPTER)
    assert str(caught.value) == (
        f"no API key: SOME_API_KEY or {tmp_path / 'some.key'} must hold the bare key "
        "or a line API_KEY=..."
    )

    (tmp_path / "some.key").write_text("API_KEY=file-key-1\n")
    assert key.load(tmp_path, ADAPTER) == "file-key-1"
    assert key.redact("Bearer file-key-1 sent") == "Bearer [key] sent"

    other = tmp_path / "other.env"
    other.write_text("other-key-3\n")
    monkeypatch.setenv("CITADEL_KEY_FILE", str(other))
    assert key.load(tmp_path, ADAPTER) == "other-key-3"

    monkeypatch.setenv("SOME_API_KEY", "env-key-2")
    assert key.load(tmp_path, ADAPTER) == "env-key-2"
    assert key.redact("file-key-1 env-key-2") == "[key] [key]"  # a replaced key may still serve an open call

    monkeypatch.setenv("SOME_API_KEY", "env-key-2-longer")
    assert key.load(tmp_path, ADAPTER) == "env-key-2-longer"
    assert key.redact("Bearer env-key-2-longer") == "Bearer [key]"  # a key holding another is hidden whole


def test_an_adapter_with_no_key_variable_names_only_the_key_file(tmp_path, monkeypatch):
    monkeypatch.setattr(key, "_values", set())
    monkeypatch.delenv("CITADEL_KEY_FILE", raising=False)
    filed = SimpleNamespace(name="filed", key_env="")
    with pytest.raises(key.KeyMissing) as caught:
        key.load(tmp_path, filed)
    assert str(caught.value) == f"no API key: put the key in {tmp_path / 'filed.key'} (No such file or directory)"
    (tmp_path / "filed.key").write_text("NAME=x\n")
    with pytest.raises(key.KeyMissing) as caught:
        key.load(tmp_path, filed)
    assert str(caught.value) == f"no API key: {tmp_path / 'filed.key'} must hold the bare key or a line API_KEY=..."
    (tmp_path / "filed.key").write_text("filed-key-4\n")
    assert key.load(tmp_path, filed) == "filed-key-4"
