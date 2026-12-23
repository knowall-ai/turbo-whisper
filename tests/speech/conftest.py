"""Feed the bundled synthetic phrase through the app without hardware or a desktop."""

import io
import json
import os
import socket
import threading
import time
import wave
from importlib.resources import files
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest
from PyQt6.QtWidgets import QApplication

from turbo_whisper import main, recorder
from turbo_whisper.config import Config


class SpeechStream:
    """PortAudio input with the same timing and quiet tail as a held microphone."""

    def __init__(self):
        sample = files("turbo_whisper").joinpath("test-phrase.wav")
        with wave.open(io.BytesIO(sample.read_bytes())) as wav:
            assert wav.getparams()[:3] == (1, 2, 16000)
            self.pcm = io.BytesIO(wav.readframes(wav.getnframes()))
        self.finished = threading.Event()
        self.speech_started = None

    def read(self, frames, *, exception_on_overflow):
        time.sleep(frames / 16000)
        data = self.pcm.read(frames * 2)
        if not data:
            self.finished.set()
        elif self.speech_started is None:
            # First block above the orb's -50 dBFS floor, at the recorder input.
            samples = np.frombuffer(data, dtype="<i2").astype(np.float32)
            if np.sqrt(np.mean(samples * samples)) / 32768 > 10 ** (-50 / 20):
                self.speech_started = time.perf_counter()
        return data.ljust(frames * 2, b"\0")

    def get_read_available(self):
        return 0

    def stop_stream(self):
        pass

    def close(self):
        self.pcm.close()


def wait_until(predicate):
    deadline = time.monotonic() + 30
    while not predicate():
        QApplication.processEvents()
        assert time.monotonic() < deadline, "Timed out waiting for dictation"
        time.sleep(0.002)


@pytest.fixture
def dictation(monkeypatch, tmp_path):
    model = os.environ.get("TURBO_WHISPER_TEST_MODEL")
    if model is None:
        pytest.skip("Set TURBO_WHISPER_TEST_MODEL to run real synthetic speech inference")
    assert model and (Path(model) / "model.bin").is_file()
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    connect = Mock(side_effect=AssertionError("Unexpected network connection"))
    monkeypatch.setattr(socket.socket, "connect", connect)

    # Read and persist only the temporary profile. Never open a keyboard, tray or mic.
    path = tmp_path / "config.json"
    monkeypatch.setattr(Config, "get_config_path", staticmethod(lambda: path))
    Config(claude_integration=False, store_recordings=False, copy_to_clipboard=False).save()
    options = {"transcription_backend": "local", "local_model": model}
    (tmp_path / "options.json").write_text(json.dumps(options), encoding="utf-8")
    audio = Mock()
    audio.open.side_effect = lambda **kwargs: SpeechStream()
    audio.get_sample_size.return_value = 2
    monkeypatch.setattr(recorder.pyaudio, "PyAudio", lambda: audio)
    monkeypatch.setattr(main.RecordingWindow, "_populate_mic_dropdown", lambda self: None)
    monkeypatch.setattr(main, "Typer", Mock())
    monkeypatch.setattr(main, "QSystemTrayIcon", Mock())
    qt = QApplication.instance() or QApplication([])
    monkeypatch.setattr(main, "QApplication", Mock(wraps=QApplication, return_value=qt))
    app = main.TurboWhisper()
    app.hold.key = "alt_gr"
    try:
        yield app, wait_until
    finally:
        app.hold.stop()
        app.recorder.cleanup()
        app.orb.close()
        app.window.hide()
        connect.assert_not_called()
        app.typer.copy_to_clipboard.assert_not_called()
