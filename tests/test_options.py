"""Compatibility checks for optional settings and both API clients."""

import json
from unittest.mock import patch

import pytest

from turbo_whisper.api import WhisperClient
from turbo_whisper.config import Config


@pytest.mark.parametrize("limit,expected", [(600,600),(1,1),(None,30),("30",30),(0,30),
                                            (True,30),(601,30), (float("nan"),30)])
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
