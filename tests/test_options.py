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


def test_local_profile_never_sends_dictation_to_remote(tmp_path):
    from turbo_whisper.api import WhisperAPIError

    path = tmp_path / "config.json"
    path.write_text('{"transcription_backend":"whisper_cpp"}')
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
