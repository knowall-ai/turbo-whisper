"""Check meter timing and audio fidelity with a synthetic microphone."""

import io
import unittest
import wave
from unittest.mock import patch

import pyaudio

from turbo_whisper.config import Config
from turbo_whisper.recorder import AudioRecorder


class RecorderTests(unittest.TestCase):
    def test_meter_uses_short_reads_and_preserves_wav_samples(self):
        with patch("turbo_whisper.recorder.pyaudio.PyAudio") as audio:
            recorder = AudioRecorder(Config(sample_rate=16000, chunk_size=1024))
        recorder.audio.get_sample_size.return_value = 2
        samples = b"\x00\x80" * 256  # Full-scale negative PCM
        stream = audio.return_value.open.return_value
        stream.get_read_available.return_value = 0
        stream.read.return_value = samples
        levels = []

        def capture(level):
            levels.append(level)
            recorder.is_recording = False

        recorder.start(level_callback=capture)
        recorder._record_thread.join(timeout=1)
        data = recorder.stop()
        self.assertEqual(audio.return_value.open.call_args.kwargs["frames_per_buffer"], 256)
        stream.read.assert_called_once_with(256, exception_on_overflow=True)
        self.assertEqual(levels, [1.0])
        with wave.open(io.BytesIO(data)) as wav:
            self.assertEqual(wav.getframerate(), 16000)
            self.assertEqual(wav.readframes(wav.getnframes()), samples)

    def test_overflow_is_counted_and_failed_stop_still_closes_stream(self):
        with patch("turbo_whisper.recorder.pyaudio.PyAudio"):
            recorder = AudioRecorder(Config())
        stream = recorder.audio.open.return_value
        stream.get_read_available.return_value = 0
        stream.read.side_effect = [
            OSError(pyaudio.paInputOverflowed, "input overflow"),
            b"\x00\x00" * 256,
        ]
        stream.stop_stream.side_effect = OSError("disconnected")
        recorder.start(level_callback=lambda level: setattr(recorder, "is_recording", False))
        recorder._record_thread.join(timeout=1)
        self.assertEqual(recorder.overflows, 1)
        self.assertEqual(len(recorder.frames), 1)
        with self.assertRaises(OSError):
            recorder.stop()
        stream.close.assert_called_once()
        self.assertIsNone(recorder.stream)
