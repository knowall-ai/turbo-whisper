"""Test keyboard input without generating system keystrokes."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from turbo_whisper.api import WhisperAPIError
from turbo_whisper.main import TurboWhisper
from turbo_whisper.typer import Typer


class DictationTests(unittest.TestCase):
    def test_only_successfully_transcribed_audio_is_saved(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Mock()
            app._live = app._queue = None
            app._pending = 0
            app.config.history_max = 20
            app.config.store_recordings = True
            app.config.get_recordings_dir.return_value = Path(folder)
            app.recorder.stop.return_value = b"recorded WAV"
            app.client.transcribe_sync.side_effect = [WhisperAPIError("Missing text"), "", "Hi"]
            with patch("turbo_whisper.main.threading.Thread") as thread:
                # Run each worker synchronously so its filesystem effects can be asserted.
                thread.side_effect = lambda target, daemon: Mock(start=target)
                for _ in range(2):
                    app.is_recording = True
                    TurboWhisper._stop_recording(app)
                    self.assertEqual(list(Path(folder).iterdir()), [])
                app.signals.transcription_error.emit.assert_called_once_with("Missing text")
                app.signals.transcription_complete.emit.assert_called_once_with("", None)
                app.is_recording = True
                TurboWhisper._stop_recording(app)
                (clip,) = Path(folder).iterdir()
                self.assertEqual(clip.read_bytes(), b"recorded WAV")
                app.signals.transcription_complete.emit.assert_called_with("Hi", clip.name)

    def test_codex_prompt_does_not_send_enter_or_tab(self):
        text = "Review this.\r\nThen test\tit."
        with patch.object(Typer, "_setup_linux"):
            typer = Typer()
        for system in ("Windows", "Darwin", "Linux"):
            with self.subTest(system=system):
                typer.system = system
                typer._type_linux = Mock(return_value=False)
                typer._type_pyautogui = Mock(return_value=False)
                typer.copy_to_clipboard = Mock(return_value=True)
                self.assertFalse(typer.type_text(text))
                backend = typer._type_linux if system == "Linux" else typer._type_pyautogui
                backend.assert_called_once_with("Review this. Then test it.")
                typer.copy_to_clipboard.assert_not_called()
