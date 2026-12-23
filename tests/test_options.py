"""Compatibility checks for optional settings and both API clients."""

import json
import os
from unittest.mock import patch

import pytest

from turbo_whisper.api import WhisperClient
from turbo_whisper.config import Config


@pytest.mark.parametrize(
    "limit,expected",
    [
        (600, 600),
        (1, 1),
        (None, 30),
        ("30", 30),
        (0, 30),
        (True, 30),
        (601, 30),
        (float("nan"), 30),
    ],
)
def test_timeout_and_legacy_settings(tmp_path, limit, expected):
    path = tmp_path / "config.json"
    options = tmp_path / "options.json"
    options.write_text(json.dumps({"transcription_timeout": limit}))
    with patch.object(Config, "get_config_path", return_value=path):
        config = Config.load()
        config.api_key = "private"
        config.save()
        stored = json.loads(path.read_text())
        assert "options" not in stored and "transcription_timeout" not in stored
        assert Config.load().api_key == "private"
        timeout = WhisperClient(Config.load())._timeout()
        assert timeout.read == timeout.write == expected
        assert timeout.connect == min(5, expected)
        assert timeout.pool == min(10, expected)


def test_unknown_fields_survive_a_private_atomic_save(tmp_path):
    path = tmp_path / "config.json"
    old = {"api_key": "saved", "future_option": {"enabled": True}}
    path.write_text(json.dumps(old))
    with patch.object(Config, "get_config_path", return_value=path):
        config = Config.load()
        assert config.api_key == "saved"
        with patch("os.replace", side_effect=OSError("disk full")), pytest.raises(OSError):
            config.save()
        assert json.loads(path.read_text()) == old
        assert list(tmp_path.iterdir()) == [path]
        config.save()
        assert json.loads(path.read_text())["future_option"] == old["future_option"]
        if os.name == "posix":
            assert path.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize(
    "key",
    [
        "transcription_backend",
        "transcription-backend",
        " transcription_backend",
        "transcriptionBackend",
    ],
)
def test_local_profile_never_sends_dictation_to_remote(tmp_path, key):
    from turbo_whisper.api import WhisperAPIError

    path = tmp_path / "config.json"
    path.write_text(json.dumps({key: "whisper_cpp"}))
    with patch.object(Config, "get_config_path", return_value=path), patch("httpx.Client") as post:
        with pytest.raises(WhisperAPIError, match="No audio sent"):
            WhisperClient(Config.load()).transcribe_sync(b"sample")
        post.assert_not_called()


@pytest.mark.parametrize("value", [[], "text", 7, None])
def test_config_root_must_be_an_object(tmp_path, value):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(value))
    with patch.object(Config, "get_config_path", return_value=path):
        assert Config.load() == Config()


@pytest.mark.skipif(os.name != "posix", reason="requires symlink support")
def test_save_preserves_config_symlink(tmp_path):
    path = tmp_path / "config.json"
    target = tmp_path / "settings"
    path.symlink_to(target)
    with patch.object(Config, "get_config_path", return_value=path):
        Config(api_key="saved").save()
    assert path.is_symlink()
    assert json.loads(target.read_text())["api_key"] == "saved"


@pytest.mark.parametrize(
    "values",
    [
        {"push_to_talk": True, "transcription_timeout": 60},
        {"transcription_backend": "api", "local_model": "saved-model"},
    ],
)
def test_valid_api_profiles_still_send_one_request(tmp_path, values):
    (tmp_path / "options.json").write_text(json.dumps(values))
    with (
        patch.object(Config, "get_config_path", return_value=tmp_path / "config.json"),
        patch("httpx.Client") as client,
    ):
        post = client.return_value.__enter__.return_value.post
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"text": "Test"}
        assert WhisperClient(Config.load()).transcribe_sync(b"sample") == "Test"
        post.assert_called_once()


def test_unknown_option_keeps_valid_shortcuts_but_blocks_uploads(tmp_path):
    (tmp_path / "options.json").write_text('{"push_to_talk":true,"future_key":1}')
    with patch.object(Config, "get_config_path", return_value=tmp_path / "config.json"):
        config = Config.load()
        assert config.options.push_to_talk is True
        assert not config.uses_remote_api()


@pytest.mark.parametrize("backend", ["local", "whisper_cpp"])
@pytest.mark.parametrize("replacement", [None, "{}", '{"push_to_talk":true}'])
def test_offline_profile_requires_explicit_opt_in_after_options_loss(
    tmp_path, monkeypatch, backend, replacement
):
    from turbo_whisper.api import WhisperAPIError

    monkeypatch.setattr(Config, "get_config_path", lambda: tmp_path / "config.json")
    path = tmp_path / "options.json"
    path.write_text(json.dumps({"transcription_backend": backend}))
    assert Config.load().options.transcription_backend == backend
    if replacement is None:
        path.unlink()
    else:
        path.write_text(replacement)
    with patch("httpx.Client") as http:
        with pytest.raises(WhisperAPIError, match="No audio sent"):
            WhisperClient(Config.load()).transcribe_sync(b"sample")
        http.assert_not_called()
    path.write_text('{"transcription_backend": "api"}')
    assert Config.load().uses_remote_api()
    path.unlink()
    assert Config.load().uses_remote_api()


def test_unusable_offline_marker_cannot_enable_api(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "get_config_path", lambda: tmp_path / "config.json")
    (tmp_path / "offline-only").mkdir()
    for backend in ["local", "api"]:
        (tmp_path / "options.json").write_text(json.dumps({"transcription_backend": backend}))
        assert not Config.load().uses_remote_api()


def test_explicit_api_does_not_remove_unrelated_file(tmp_path, monkeypatch):
    from turbo_whisper.api import WhisperAPIError

    monkeypatch.setattr(Config, "get_config_path", lambda: tmp_path / "config.json")
    marker = tmp_path / "offline-only"
    marker.write_text("unrelated contents")
    (tmp_path / "options.json").write_text('{"transcription_backend":"api"}')
    with pytest.raises(WhisperAPIError, match="offline-only"):
        WhisperClient(Config.load()).transcribe_sync(b"sample")
    assert marker.read_text() == "unrelated contents"


def test_managed_profile_needs_no_write_with_existing_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "get_config_path", lambda: tmp_path / "config.json")
    marker = tmp_path / "offline-only"
    marker.touch()
    (tmp_path / "options.json").write_text('{"transcription_backend":"local"}')
    original = type(marker).open

    def read_only(path, *args, **kwargs):
        if path == marker:
            raise PermissionError("locked")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(type(marker), "open", read_only)
    assert Config.load().options.transcription_backend == "local"
    marker.unlink()
    assert Config.load().options.transcription_backend == "marker_error"


@pytest.mark.parametrize("contents,expected", [(b"", "local"), (b"other", "marker_error")])
def test_concurrent_first_start_validates_winning_marker(tmp_path, monkeypatch, contents, expected):
    monkeypatch.setattr(Config, "get_config_path", lambda: tmp_path / "config.json")
    marker = tmp_path / "offline-only"
    (tmp_path / "options.json").write_text('{"transcription_backend":"local"}')
    original = type(marker).open

    def competing_create(path, mode="r", *args, **kwargs):
        if path == marker and mode == "xb":
            with original(path, "xb") as winner:
                winner.write(contents)
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(type(marker), "open", competing_create)
    assert Config.load().options.transcription_backend == expected
    assert marker.read_bytes() == contents
