import io
import struct
import threading
import wave
from unittest.mock import Mock

import pytest

from turbo_whisper import recorder
from turbo_whisper.config import Config


def test_linux_microphone_selection_and_wave_encoding(monkeypatch):
    raw = struct.pack("<hhhh", -32768, 0, 32767, 0)
    done = threading.Event()

    class Pipe(io.BytesIO):
        def read(self, size):
            if self.tell() == len(raw):
                done.wait(1)
            return super().read(size)

    process = Mock(stdout=Pipe(raw))
    process.poll.return_value = None
    process.wait.return_value = 0
    process.terminate.side_effect = done.set
    spawn = Mock(return_value=process)
    monkeypatch.setattr(recorder.sys, "platform", "linux")
    monkeypatch.setattr(recorder.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(recorder.subprocess, "Popen", spawn)
    native_audio = Mock()
    monkeypatch.setattr(recorder.pyaudio, "PyAudio", native_audio)
    audio = recorder.AudioRecorder(Config(input_device_index="alsa_input.synthetic"))
    levels = []
    audio.start(lambda level: levels.append(level))
    wav = audio.stop()
    assert "--device=alsa_input.synthetic" in spawn.call_args.args[0]
    assert "--latency-msec=20" in spawn.call_args.args[0]
    assert "--process-time-msec=20" in spawn.call_args.args[0]
    process.terminate.assert_called_once()
    with wave.open(io.BytesIO(wav)) as source:
        assert source.getframerate() == 16000
        assert source.getsampwidth() == 2
        assert source.readframes(4) == raw
    assert levels[0] > 0.49  # int16 minimum must not overflow in abs().


def test_stop_drains_audio_already_buffered_in_the_capture_pipe(monkeypatch):
    """Stopping must not discard unread blocks queued before the stop request."""
    reading = threading.Event()
    terminated = threading.Event()
    raw = struct.pack("<h", 1234) * (1024 * 6 + 123)

    class Pipe(io.BytesIO):
        def read(self, size):
            reading.set()
            assert terminated.wait(1)
            return super().read(size)

    process = Mock(stdout=Pipe(raw))
    process.terminate.side_effect = terminated.set
    process.poll.return_value = None
    process.wait.return_value = 0
    monkeypatch.setattr(recorder.sys, "platform", "linux")
    monkeypatch.setattr(recorder.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(recorder.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(recorder.pyaudio, "PyAudio", Mock())
    audio = recorder.AudioRecorder(Config(input_device_index="mic"))
    audio.start()
    assert reading.wait(1)
    result = audio.stop()
    with wave.open(io.BytesIO(result)) as source:
        assert source.readframes(source.getnframes()) == raw


def test_capture_process_exiting_early_is_reported_instead_of_successful_short_audio(monkeypatch):
    process = Mock(stdout=io.BytesIO(b"\0\0" * 1024))
    process.poll.return_value = 1
    monkeypatch.setattr(recorder.sys, "platform", "linux")
    monkeypatch.setattr(recorder.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(recorder.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(recorder.pyaudio, "PyAudio", Mock())
    audio = recorder.AudioRecorder(Config(input_device_index="mic"))
    audio.start()
    audio._record_thread.join(timeout=1)
    with pytest.raises(OSError, match="interrupted"):
        audio.stop()


def test_portaudio_consumes_buffered_tail_once(monkeypatch):
    native = Mock()
    monkeypatch.setattr(recorder.pyaudio, "PyAudio", native)
    stream = native.return_value.open.return_value
    stream.get_read_available.return_value = 2
    stream.read.side_effect = [b"ab" * 256, b"tail"]
    audio = recorder.AudioRecorder(Config(input_device_index=2))
    audio.start(lambda level: setattr(audio, "is_recording", False))
    audio._record_thread.join(1)
    with wave.open(io.BytesIO(audio.stop())) as source:
        assert source.readframes(source.getnframes()) == b"ab" * 256 + b"tail"
    stream.get_read_available.assert_called_once()
    assert native.return_value.open.call_args.kwargs["input_device_index"] == 2


def test_legacy_number_cannot_select_an_unrelated_device(monkeypatch):
    monkeypatch.setattr(recorder.sys, "platform", "linux")
    monkeypatch.setattr(recorder.pyaudio, "PyAudio", Mock())
    monkeypatch.setattr(
        recorder,
        "get_pipewire_sources",
        lambda: [{"id": "52", "description": "Unrelated", "name": "alsa_input.other"}],
    )
    audio = recorder.AudioRecorder(Config(input_device_index="52", input_device_name="Office"))
    with pytest.raises(OSError, match="Reselect"):
        audio.start()


def test_overflow_during_stop_preserves_earlier_audio(monkeypatch):
    monkeypatch.setattr(recorder.pyaudio, "PyAudio", Mock())
    audio = recorder.AudioRecorder(Config())
    audio.frames = [b"hi"]
    stream = audio.stream = Mock()
    stream.get_read_available.return_value = 1
    stream.read.side_effect = OSError(recorder.pyaudio.paInputOverflowed, "overflow")
    with wave.open(io.BytesIO(audio.stop())) as source:
        assert source.readframes(1) == b"hi"
    stream.stop_stream.assert_not_called()
    stream.close.assert_called_once()
    assert audio.overflows == 1


def test_stuck_reader_closes_stream_and_cleanup_terminates(monkeypatch):
    monkeypatch.setattr(recorder.pyaudio, "PyAudio", Mock())
    audio = recorder.AudioRecorder(Config())
    audio._record_thread = Mock()
    audio._record_thread.is_alive.return_value = True
    stream = audio.stream = Mock()
    audio.cleanup()
    stream.stop_stream.assert_called_once()
    stream.close.assert_called_once()
    audio.audio.terminate.assert_called_once()


def test_parec_failure_during_stop_rejects_partial_result(monkeypatch):
    monkeypatch.setattr(recorder.pyaudio, "PyAudio", Mock())
    audio = recorder.AudioRecorder(Config())
    audio.frames = [b"hi"]
    process = audio._process = Mock()
    process.poll.return_value = None
    process.wait.return_value = 1
    with pytest.raises(OSError, match="interrupted"):
        audio.stop()
    process.stdout.close.assert_called_once()
