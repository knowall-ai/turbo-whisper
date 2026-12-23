"""Hold timing, shortcut switching, and orb lifecycle without microphone input."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from turbo_whisper.config import Config
from turbo_whisper.hold import HoldShortcut
from turbo_whisper.main import DictationOrb, RecordingWindow, TurboWhisper


class HoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.hold = HoldShortcut()
        self.events = []
        self.hold.started.connect(lambda: self.events.append("start"))
        self.hold.released.connect(lambda: self.events.append("stop"))
        self.hold.cancelled.connect(lambda: self.events.append("cancel"))
        self.addCleanup(self.hold.stop)

    def test_taps_and_altgr_chords_do_not_record(self):
        self.hold._update(True, False, False, 0)
        self.hold._update(False, False, False, 0.4)
        self.hold._update(True, False, False, 1)
        self.hold._update(True, True, False, 1.1)
        self.hold._update(True, False, False, 1.8)
        self.hold._update(False, False, False, 2)
        self.assertEqual(self.events, [])

    def test_continuous_hold_starts_once_until_release(self):
        for now in (0, 0.1, 0.49):
            self.hold._update(True, False, False, now)
        self.assertEqual(self.events, [])
        for now in (0.5, 0.6, 12, 40):
            self.hold._update(True, False, False, now)
        self.assertEqual(self.events, ["start"])
        self.hold._update(False, False, False, 41)
        self.hold._update(False, False, False, 42)
        self.assertEqual(self.events, ["start", "stop"])

    def test_escape_disarms_until_release_and_device_loss_cancels(self):
        self.hold._update(True, False, False, 0)
        self.hold._update(True, False, False, 1)
        self.hold._update(True, True, True, 2)
        self.hold._update(True, False, False, 3)
        self.hold._update(True, False, False, 4)
        self.hold._update(False, False, False, 5)
        self.assertEqual(self.events, ["start", "cancel"])
        self.hold._update(True, False, False, 6)
        self.hold._update(True, False, False, 7)
        device = Mock()
        device.active_keys.side_effect = OSError("Unplugged")
        self.hold.devices = {"keyboard": device}
        self.hold._seen = {"keyboard"}
        self.hold._next_scan = float("inf")
        self.hold._poll()
        self.assertEqual(self.events, ["start", "cancel", "start", "cancel"])
        device.close.assert_called_once()

    def make_app(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "config.json"
        config_path = patch.object(Config, "get_config_path", return_value=path)
        config_path.start()
        self.addCleanup(config_path.stop)
        app = TurboWhisper.__new__(TurboWhisper)
        app.config = Config(
            hotkey=["ctrl", "shift", "space"], claude_integration=False, copy_to_clipboard=False
        )
        with patch.object(RecordingWindow, "_populate_mic_dropdown"):
            app.window = RecordingWindow(app.config)
        app.orb = DictationOrb()
        self.addCleanup(app.orb.hide)
        self.addCleanup(app.window.hide)
        app.hotkey_manager = None
        app.hold = self.hold
        app.window.shortcut_changed.connect(app._choose_shortcut)
        app.is_recording = app._processing = app._held_recording = False
        for name in (
            "signals",
            "tray",
            "toggle_action",
            "cancel_action",
            "recorder",
            "typer",
        ):
            setattr(app, name, Mock())
        return app

    def test_minimize_restores_compact_and_expanded_windows_without_cancelling(self):
        app = self.make_app()
        window = app.window
        cancelled = Mock()
        window.cancel_requested.connect(cancelled)
        app._show_window()
        self.assertLess(window.minimize_btn.x(), window.close_btn.x())
        for expanded in (False, True):
            if expanded:
                window.settings_btn.click()
                window.model_input.setText("unsaved model")
            self.assertTrue(window.minimize_btn.isVisible())
            QTest.mouseClick(window.minimize_btn, Qt.MouseButton.LeftButton)
            self.assertFalse(window.isVisible())
            self.assertFalse(window._claude_status_timer.isActive())
            app._on_tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
            self.assertTrue(window.isVisible())
            self.assertEqual(window.settings_panel.isVisible(), expanded)
            self.assertEqual(window._claude_status_timer.isActive(), expanded)
        self.assertEqual(window.model_input.text(), "unsaved model")
        cancelled.assert_not_called()
        window.close_btn.click()
        cancelled.assert_called_once()

    def test_orb_tracks_short_peaks_without_replaying_stale_audio(self):
        app = self.make_app()
        app._start_hold()
        waveform = app.orb.waveform
        report = app.recorder.start.call_args.kwargs["level_callback"]
        report(0.02)
        report(0.0)
        waveform._animate()
        self.assertGreater(waveform.current_level, 0.3)
        report(0.1)
        waveform._animate()
        self.assertGreater(waveform.current_level, 0.6)
        for _ in range(16):
            waveform._animate()
        self.assertLess(waveform.current_level, waveform.silence_threshold)
        report(1)
        app._cancel_recording()
        app._start_hold()
        waveform._animate()
        self.assertEqual(waveform.current_level, 0)

    def test_picker_switches_live_and_remembers_selection(self):
        app = self.make_app()
        picker = app.window.shortcut_combo
        self.assertEqual(picker.currentData(), "ctrl+shift+space")
        self.assertGreaterEqual(picker.findData("hold:space"), 0)
        with (
            patch("turbo_whisper.main.create_hotkey_manager") as create,
            patch.object(self.hold, "_find_keyboards"),
            patch.dict(os.environ, XDG_SESSION_TYPE="x11"),
            patch("turbo_whisper.hold.HotkeyManager") as native,
        ):

            def select(value):
                picker.setCurrentIndex(picker.findData(value))
                picker.activated.emit(picker.currentIndex())

            select("ctrl+alt+space")
            self.assertEqual(Config.load().hotkey, ["ctrl", "alt", "space"])
            select("hold:alt_gr")
            create.return_value.stop.assert_called_once()
            self.assertEqual(app.hold.key, "alt_gr")
            with patch.object(RecordingWindow, "_populate_mic_dropdown"):
                reopened = RecordingWindow(Config.load())
            self.assertEqual(reopened.shortcut_combo.currentData(), "hold:alt_gr")
            select("ctrl+shift+space")
            native.return_value.stop.assert_called_once()
            self.assertFalse(app.hold.timer.isActive())
            self.assertEqual(app.hold.key, "")

    def test_only_orb_appears_and_stays_until_typing_finishes(self):
        app = self.make_app()
        app._start_hold()
        self.qt.processEvents()
        self.assertTrue(app.is_recording)
        self.assertFalse(app.window.isVisible())
        self.assertTrue(app.orb.isVisible())
        self.assertTrue(app.orb.waveform.is_recording)
        self.assertTrue(app.orb.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        self.assertTrue(app.orb.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        bounds = app.orb.screen().geometry()
        center = app.orb.geometry().center()
        self.assertAlmostEqual(center.x(), bounds.center().x(), delta=1)
        self.assertAlmostEqual(center.y(), bounds.y() + round(bounds.height() * 2 / 3), delta=1)
        with patch("turbo_whisper.main.threading.Thread"):
            app._release_hold()
            app._release_hold()
        app.recorder.stop.assert_called_once()
        self.assertFalse(app.is_recording)
        self.assertFalse(app.orb.waveform.is_recording)
        self.assertTrue(app.orb.isVisible())
        visible = []
        app.typer.type_text.side_effect = lambda text: visible.append(app.orb.isVisible()) or True
        with patch.object(app.config, "add_to_history"):
            app._on_transcription_complete("Testing", None)
        self.assertEqual(visible, [True])
        self.assertFalse(app.orb.isVisible())
        self.assertFalse(app.orb.waveform.animation_timer.isActive())
        app.tray.showMessage.assert_not_called()

    def test_manual_recording_survives_unrelated_hold_release(self):
        app = self.make_app()
        app._toggle_recording()
        app._start_hold()
        app._release_hold()
        self.assertTrue(app.is_recording)
        app._cancel_recording()
        self.assertFalse(app.orb.isVisible())
        app._start_hold()
        with patch("turbo_whisper.main.threading.Thread"):
            app._release_hold()
        app._on_transcription_error("No server")
        self.assertFalse(app.orb.isVisible())
        self.assertFalse(app._processing)
