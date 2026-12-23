"""Hold a single key to record and release it to transcribe."""

import os
import sys
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .hotkey import HotkeyManager

HOLD_KEYS = {"alt_gr": "AltGr (Right Alt)", "ctrl_r": "Right Ctrl", "space": "Space"}
HOLD_SECONDS = 0.5


class HoldShortcut(QObject):
    """Report one start and one release for a deliberate, unmodified hold."""

    started = pyqtSignal()
    released = pyqtSignal()
    cancelled = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.hotkey_manager = None
        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self._poll)
        self.key = ""
        self.devices = {}
        self._reset()

    def _reset(self):
        self._since = None
        self._released_at = None
        self._blocked = False
        self._active = False

    def stop(self):
        self.timer.stop()
        if self.hotkey_manager:
            self.hotkey_manager.stop()
            self.hotkey_manager = None
        for device in self.devices.values():
            device.close()
        self.devices.clear()
        if self._active:
            self.cancelled.emit()
        self._reset()
        self.key = ""

    def configure(self, key: str) -> bool:
        self.stop()
        if not key:
            return True
        if key not in HOLD_KEYS:
            return False
        self.key = key
        self._seen = set()
        if sys.platform.startswith("linux"):
            self._find_keyboards()
        if not self.devices:
            if os.getenv("XDG_SESSION_TYPE") == "wayland":
                self.key = ""
                return False
            try:
                self.hotkey_manager = HotkeyManager([], None)
                self.hotkey_manager.start()
            except (ImportError, OSError):
                self.stop()
                return False
        # A key already down when enabling the shortcut must first be released.
        self._blocked = True
        self.timer.start()
        return True

    def _find_keyboards(self):
        """Use physical key state on Wayland, where X11 can miss releases."""
        try:
            from evdev import InputDevice, ecodes, list_devices
        except ImportError:
            return
        self._next_scan = time.monotonic() + 3
        self._code = {
            "alt_gr": ecodes.KEY_RIGHTALT,
            "ctrl_r": ecodes.KEY_RIGHTCTRL,
            "space": ecodes.KEY_SPACE,
        }[self.key]
        self._escape = ecodes.KEY_ESC
        try:
            paths = set(list_devices())
        except OSError:
            return
        for path in paths - self._seen:
            try:
                device = InputDevice(path)
            except OSError:
                continue
            try:
                keys = device.capabilities().get(ecodes.EV_KEY, [])
            except OSError:
                device.close()
                continue
            if (
                self._code in keys
                and ecodes.KEY_SPACE in keys
                and device.name not in ("turbo-whisper-keyboard", "ydotoold virtual device")
            ):
                self.devices[path] = device
            else:
                device.close()
        self._seen = paths

    def _poll(self):
        now = time.monotonic()
        if self.hotkey_manager is None:
            if now >= self._next_scan:
                self._find_keyboards()
            # Query current state only. Never grab a keyboard or retain its input.
            keys = set()
            for path, device in list(self.devices.items()):
                try:
                    keys.update(device.active_keys())
                except OSError:
                    self.devices.pop(path).close()
                    self._seen.discard(path)
                    self._update(False, False, True, now)
                    return
            self._update(self._code in keys, len(keys) > 1, self._escape in keys, now)
        else:
            self._update(*self.hotkey_manager.hold_state(self.key), now)

    def _update(self, down: bool, chord: bool, cancel: bool, now: float):
        # X11 autorepeat can briefly report Space up between repeated presses.
        if self.hotkey_manager and self.key == "space" and not cancel:
            if down:
                self._released_at = None
            elif self._since is not None:
                if self._released_at is None:
                    self._released_at = now
                if now - self._released_at < 0.05:
                    return
        if cancel or not down:
            active = self._active
            self._reset()
            self._blocked = down
            if active:
                (self.cancelled if cancel else self.released).emit()
        elif not self._active:
            if chord:
                self._blocked = True
            elif not self._blocked:
                if self._since is None:
                    self._since = now
                elif now - self._since >= HOLD_SECONDS:
                    self._active = True
                    self.started.emit()
