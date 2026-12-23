"""Recover interrupted history updates without deleting referenced or unrelated audio."""

from pathlib import Path

import pytest

from turbo_whisper.config import Config


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "get_config_path", staticmethod(lambda: tmp_path / "config.json"))
    config = Config(history_max=1)
    old = config.get_recordings_dir() / Config.recording_filename()
    old.write_bytes(b"synthetic audio")
    config.add_to_history("first", old.name)
    return config, old


@pytest.mark.parametrize("restart", [True, False])
def test_unlink_failure_is_retried(profile, monkeypatch, restart):
    config, old = profile
    other = old.with_name("unrelated.wav")
    other.touch()
    unlink = Path.unlink

    def fail(path, *args, **kwargs):
        if path == old:
            raise PermissionError("locked")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "unlink", fail)
        config.add_to_history("second")
        assert old.exists()
    if restart:
        Config.load()
    else:
        config.save()
    assert not old.exists()
    assert other.exists()


def test_crash_after_save_retries_deletion(profile, monkeypatch):
    config, old = profile
    monkeypatch.setattr(config, "_retry_audio_cleanup", lambda: None)
    config.add_to_history("second")
    assert old.exists()
    restored = Config.load()
    assert restored.history[0]["text"] == "second"
    assert not old.exists()


def test_failed_history_commit_keeps_previous_audio(profile, monkeypatch):
    config, old = profile

    def fail():
        raise OSError("disk full")

    monkeypatch.setattr(config, "save", fail)
    with pytest.raises(OSError):
        config.add_to_history("second")
    assert Config.load().history == config.history
    assert old.exists()


def test_never_delete_a_shared_wav_or_follow_path_components(profile, tmp_path):
    config, old = profile
    config.add_to_history("second", old.name)
    assert old.exists()
    outside = tmp_path / "outside.wav"
    outside.touch()
    config.history[0]["audio_file"] = "../outside.wav"
    config.add_to_history("third")
    assert outside.exists()
