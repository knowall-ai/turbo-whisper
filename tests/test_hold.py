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
from turbo_whisper.hotkey import HotkeyManager, PortalHotkeyManager
from turbo_whisper.main import DictationOrb, RecordingWindow, SignalBridge, TurboWhisper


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

    def test_native_hold_survives_shifted_release_and_windows_altgr(self):
        manager = HotkeyManager.__new__(HotkeyManager)
        manager._keyboard = Mock()
        manager.current_keys = set()
        manager.current_chars = set()
        manager.hotkey_chars = set()
        manager.callback = None
        kb = manager._keyboard.Key
        for key in (kb.shift_l, kb.ctrl_l, kb.alt_gr):
            key.char = None
        manager._on_press(kb.shift_l)
        manager._on_press(Mock(char="!", vk=33))
        manager._on_release(kb.shift_l)
        manager._on_release(Mock(char="1", vk=49))
        with patch("turbo_whisper.hotkey.sys.platform", "win32"):
            manager._on_press(kb.ctrl_l)
            manager._on_press(kb.alt_gr)
            self.assertEqual(manager.hold_state("alt_gr"), (True, False, False))
            manager._on_release(kb.alt_gr)
            manager._on_release(kb.ctrl_l)
            self.assertEqual(manager.hold_state("alt_gr"), (False, False, False))

    def test_space_autorepeat_gap_on_native_listener(self):
        self.hold.hotkey_manager = Mock()
        self.hold.key = "space"
        for down, when in [
            (True, 0),
            (False, 0.4),
            (True, 0.425),
            (True, 0.6),
            (False, 1),
            (True, 1.025),
            (False, 2),
        ]:
            self.hold._update(down, False, False, when)
        self.assertEqual(self.events, ["start"])
        self.hold._update(False, False, False, 2.06)
        self.assertEqual(self.events, ["start", "stop"])

    def test_portal_switch_removes_old_callbacks(self):
        portal = PortalHotkeyManager.__new__(PortalHotkeyManager)
        portal._loop = None
        portal._running = True
        portal._session = "/test"
        portal._bus = Mock()
        receiver = Mock()
        portal._receivers = [receiver]
        portal.callback = Mock()
        portal.stop()
        receiver.remove.assert_called_once()
        portal._bus.get_object.return_value.Close.assert_called_once()
        portal._on_activated("/test", "turbo-whisper-toggle", 1, {})
        portal.callback.assert_not_called()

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
        app._queue = None
        app._batch_size = 0
        app._pending = 0
        app._overlap = False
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
        app.recorder.overflows = 0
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
            patch.dict(os.environ, XDG_SESSION_TYPE="x11", WAYLAND_DISPLAY=""),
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

    def test_live_settings_error_never_opens_microphone(self):
        from turbo_whisper.config import Options

        app = self.make_app()
        for backend in ("invalid", "api", "whisper_cpp"):
            app.config.options = Options(live_transcription=True, transcription_backend=backend)
            app._start_hold()
            message = app.tray.showMessage.call_args.args[1]
            self.assertIn("options.json", message)
            self.assertNotIn("Microphone", message)
            self.assertFalse(app._held_recording)
            app.recorder.start.assert_not_called()

    def test_live_cancellation_and_failed_capture_detach_callbacks(self):
        from turbo_whisper.api import WhisperClient
        from turbo_whisper.config import Options

        app = self.make_app()
        app.config.options = Options(live_transcription=True, transcription_backend="local")
        app.client = WhisperClient(app.config)
        app._start_hold()
        worker = app._live.worker
        app._cancel_hold()
        worker.thread.join(timeout=1)
        self.assertFalse(worker.thread.is_alive())
        self.assertIsNone(app.recorder.frame_callback)
        app.recorder.start.side_effect = OSError("disconnected")
        app._start_hold()
        self.assertIsNone(app.recorder.frame_callback)
        self.assertIsNone(app._live)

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

    def test_recording_recovers_after_stop_and_worker_errors(self):
        app = self.make_app()
        app.signals = SignalBridge()
        app.signals.transcription_error.connect(app._on_transcription_error)
        app.client = Mock()
        app.client.transcribe_sync.side_effect = RuntimeError("private details")
        app.recorder.stop.side_effect = [OSError("unplugged"), b"audio", b"audio"]
        with patch("turbo_whisper.main.threading.Thread") as thread:
            thread.side_effect = lambda target, daemon: Mock(start=target)
            for _ in range(2):
                app._start_hold()
                self.assertTrue(app.is_recording)
                app._release_hold()
                self.assertFalse(app._processing)
                self.assertFalse(app.orb.isVisible())
                app.toggle_action.setEnabled.assert_called_with(True)
        self.assertEqual(app.tray.showMessage.call_count, 2)
        self.assertNotIn("private details", str(app.tray.showMessage.call_args))
        app._start_hold()
        self.assertTrue(app.is_recording)
        app._cancel_recording()

    def test_rapid_recordings_preserve_orb_and_keep_both_results_in_history(self):
        app = self.make_app()
        app._queue = Mock()
        app.config.copy_to_clipboard = True
        app.config.store_recordings = False
        app.client = Mock()
        app.client.transcribe_sync.side_effect = ["first", "second"]
        app.signals = SignalBridge()
        app.signals.transcription_complete.connect(app._on_transcription_complete)
        with patch.object(app.config, "add_to_history") as save:
            app._start_hold()
            app._release_hold()
            app._start_hold()
            self.assertTrue(app.is_recording)
            app._queue.submit.call_args.args[0]()
            self.assertTrue(app.orb.isVisible())
            self.assertTrue(app.is_recording)
            app._release_hold()
            app._queue.submit.call_args.args[0]()
            self.assertEqual([call.args[0] for call in save.call_args_list], ["first", "second"])
            self.assertFalse(app._processing)
            self.assertFalse(app.orb.isVisible())
            app.typer.type_text.assert_not_called()
            app.typer.copy_to_clipboard.assert_not_called()

    def test_history_must_have_room_for_entire_overlap_batch(self):
        for limit in (0, 1, 2):
            with self.subTest(limit=limit):
                app = self.make_app()
                app._queue = Mock()
                app.config.history_max = limit
                app._start_hold()
                app._release_hold()
                if limit == 2:
                    app._start_hold()
                    app._on_transcription_complete("first", None)
                    app._release_hold()
                app.recorder.start.reset_mock()
                app._start_hold()
                app.recorder.start.assert_not_called()
                self.assertFalse(app._held_recording)
                self.assertFalse(app.is_recording)

    def test_overlapping_identical_phrases_keep_both_recordings(self):
        app = self.make_app()
        app._overlap = True
        folder = app.config.get_config_path().parent
        with patch.object(app.config, "get_recordings_dir", return_value=folder):
            for name in ("first.wav", "second.wav"):
                (folder / name).write_bytes(b"synthetic")
                app._deliver_text("Same phrase", name)
            saved = Config.load().history
            self.assertEqual([x["audio_file"] for x in saved], ["second.wav", "first.wav"])
            self.assertTrue(all((folder / item["audio_file"]).exists() for item in saved))

    def test_failed_overlap_save_is_recoverable_without_automatic_clipboard_access(self):
        app = self.make_app()
        app._overlap = True
        app.config.history_max = 1
        app.config.copy_to_clipboard = True
        folder = app.config.get_config_path().parent
        with patch.object(app.config, "get_recordings_dir", return_value=folder):
            (folder / "old.wav").write_bytes(b"old")
            (folder / "new.wav").write_bytes(b"new")
            app.config.add_to_history("Previous", "old.wav")
            with patch.object(app.config, "save", side_effect=OSError("disk full")):
                app._deliver_text("Recover me", "new.wav")
            self.assertTrue((folder / "old.wav").exists())
            self.assertFalse((folder / "new.wav").exists())
        self.assertEqual(app.config.history, Config.load().history)
        self.assertEqual(app.window.unsaved_clips, ["Recover me"])
        self.assertEqual(app.window.history_list.count(), 2)
        app.tray.showMessage.assert_called_once()
        self.assertIn("before quitting", app.tray.showMessage.call_args.args[1])
        app.typer.type_text.assert_not_called()
        app.typer.copy_to_clipboard.assert_not_called()

    def test_single_failed_save_still_types_and_removes_untracked_audio(self):
        app = self.make_app()
        folder = app.config.get_config_path().parent
        (folder / "new.wav").write_bytes(b"new")
        with (
            patch.object(app.config, "get_recordings_dir", return_value=folder),
            patch.object(app.config, "save", side_effect=OSError("disk full")),
        ):
            app._deliver_text("Recover me", "new.wav")
        self.assertFalse((folder / "new.wav").exists())
        self.assertEqual(app.window.unsaved_clips, ["Recover me"])
        app.typer.type_text.assert_called_once_with("Recover me")

    def test_empty_or_failed_results_release_the_history_slot(self):
        for error in (True, False):
            with self.subTest(error=error):
                app = self.make_app()
                app._queue = Mock()
                app.config.history_max = 2
                app._start_hold()
                app._release_hold()
                app._start_hold()
                if error:
                    app._on_transcription_error("Unavailable")
                else:
                    app._on_transcription_complete("", None)
                app._release_hold()
                app._start_hold()
                self.assertTrue(app.is_recording)

    def test_disabled_history_does_not_report_overlap_success(self):
        app = self.make_app()
        app.config.history_max = 0
        app._overlap = True
        app._deliver_text("Private", None)
        self.assertEqual(app.window.unsaved_clips, [])
        self.assertEqual(app.config.history, [])
        self.assertIn("History disabled", app.tray.showMessage.call_args.args[1])
        app.typer.type_text.assert_not_called()

    def test_single_failed_save_respects_disabled_history(self):
        app = self.make_app()
        app.config.history_max = 0
        with patch.object(app.config, "save", side_effect=OSError("disk full")):
            app._deliver_text("Private", None)
        self.assertFalse(app.window.unsaved_clips)
        self.assertFalse(app.config.history)
        self.assertEqual(app.window.history_list.count(), 0)
        app.typer.type_text.assert_called_once_with("Private")
        self.assertNotIn("Private", str(app.tray.showMessage.call_args_list))

    def test_queue_limit_refuses_capture_before_microphone_start(self):
        app = self.make_app()
        app._queue = Mock()
        app._pending = 20
        app._processing = True
        app._start_hold()
        app.recorder.start.assert_not_called()
        self.assertFalse(app._held_recording)

    def test_paste_hint_when_typing_falls_back_to_clipboard(self):
        app = self.make_app()
        app.typer.type_text.return_value = False
        app.config.copy_to_clipboard = True
        app.typer.copy_to_clipboard.return_value = True
        with patch.object(app.config, "add_to_history"):
            app._on_transcription_complete("original\nformat", None)
        app.typer.copy_to_clipboard.assert_called_once_with("original\nformat")
        self.assertIn("Paste", app.tray.showMessage.call_args.args[1])

    def test_disabling_copy_also_disables_paste_and_clipboard_fallback(self):
        from turbo_whisper.config import Options

        app = self.make_app()
        app.config.options = Options(x11_paste_mode=True)
        app.config.copy_to_clipboard = True
        with patch.object(app.config, "add_to_history"):
            app._on_transcription_complete("test", None)
            self.assertTrue(app.typer.paste_mode)
            app.config.copy_to_clipboard = False
            app.typer.copy_to_clipboard.reset_mock()
            app.typer.type_text.return_value = False
            app._on_transcription_complete("private", None)
            self.assertFalse(app.typer.paste_mode)
            app.typer.copy_to_clipboard.assert_not_called()

    def test_combo_hold_requires_full_chord_and_release_stops_once(self):
        app = self.make_app()
        picker = app.window.shortcut_combo
        with (
            patch.object(self.hold, "_find_keyboards"),
            patch.dict(os.environ, XDG_SESSION_TYPE="x11", WAYLAND_DISPLAY=""),
            patch("turbo_whisper.hold.HotkeyManager") as native,
        ):
            app._choose_shortcut("hold:combo")
            self.assertEqual(self.hold.key, "combo")
            native.assert_called_once_with(["ctrl", "shift", "space"], None)
            self.assertIn("Ctrl+Shift+Space", picker.itemText(picker.findData("hold:combo")))
            for down, when in [
                (False, 0),
                (True, 1),
                (True, 1.51),
                (False, 2),
                (False, 2.1),
                (False, 3),
            ]:
                self.hold._update(down, False, False, when)
            self.assertEqual(self.events, ["start", "stop"])

    def test_window_tooltip_ignores_stale_and_late_results(self):
        app = self.make_app()
        app._recording_token = 2
        app.is_recording = True
        app._on_focused_window_detected("old", 1)
        app.tray.setToolTip.assert_not_called()
        app._on_focused_window_detected("editor", 2)
        self.assertIn("editor", app.tray.setToolTip.call_args.args[0])
        app.is_recording = False
        app._on_focused_window_detected("late", 2)
        app.tray.setToolTip.assert_called_once()
