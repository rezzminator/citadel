import pytest

from citadel import key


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


def test_load_takes_the_environment_before_the_file_and_redact_hides_what_was_loaded(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(key, "_value", "")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("CITADEL_KEY_FILE", raising=False)
    assert key.redact("nothing loaded yet") == "nothing loaded yet"

    with pytest.raises(key.KeyMissing) as caught:
        key.load(tmp_path)
    assert str(caught.value) == (
        f"no API key: set GEMINI_API_KEY, or put the key in {tmp_path / 'gemini.key'} "
        "(No such file or directory)"
    )

    (tmp_path / "gemini.key").write_text("NAME=some-name\n")
    with pytest.raises(key.KeyMissing) as caught:
        key.load(tmp_path)
    assert str(caught.value) == (
        f"no API key: GEMINI_API_KEY or {tmp_path / 'gemini.key'} must hold the bare key "
        "or a line API_KEY=..."
    )

    (tmp_path / "gemini.key").write_text("API_KEY=file-key-1\n")
    assert key.load(tmp_path) == "file-key-1"
    assert key.redact("Bearer file-key-1 sent") == "Bearer [key] sent"

    other = tmp_path / "other.env"
    other.write_text("other-key-3\n")
    monkeypatch.setenv("CITADEL_KEY_FILE", str(other))
    assert key.load(tmp_path) == "other-key-3"

    monkeypatch.setenv("GEMINI_API_KEY", "env-key-2")
    assert key.load(tmp_path) == "env-key-2"
    assert key.redact("file-key-1 env-key-2") == "file-key-1 [key]"
