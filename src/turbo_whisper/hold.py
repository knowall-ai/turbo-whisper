"""Hold a single key to record and release it to transcribe."""

import sys
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from .hotkey import HotkeyManager, is_wayland

HOLD_KEYS = {"alt_gr": "AltGr (Right Alt)", "ctrl_r": "Right Ctrl", "space": "Space"}
HOLD_SECONDS = 0.5


def _key_groups(hotkey_combo, ecodes):
    """Match every configured key, allowing either side for generic modifiers."""
    groups = []
    names = {"super": "META", "cmd": "META", "ctrl": "CTRL", "alt": "ALT", "shift": "SHIFT"}
    special = {
        "space": "SPACE",
        "enter": "ENTER",
        "tab": "TAB",
        "esc": "ESC",
        "backspace": "BACKSPACE",
    }
    for raw in hotkey_combo:
        key = raw.lower()
        generic = key.removesuffix("_l").removesuffix("_r")
        if generic in names:
            sides = (
                ["LEFT", "RIGHT"] if key == generic else ["RIGHT" if key.endswith("_r") else "LEFT"]
            )
            groups.append({getattr(ecodes, "KEY_" + side + names[generic]) for side in sides})
        else:
            name = special.get(key, key.upper())
            if not (
                (len(key) == 1 and key.isascii() and key.isalnum())
                or key in special
                or key in {f"f{i}" for i in range(1, 13)}
            ):
                raise ValueError(f"Unsupported evdev key: {raw}")
            groups.append({getattr(ecodes, "KEY_" + name)})
    if not groups:
        raise ValueError("A shortcut cannot be empty")
    return groups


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
        self._groups = []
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
        self._groups = []

    def configure(self, key: str, combo: list[str] | None = None) -> bool:
        self.stop()
        if not key:
            return True
        if key == "combo":
            if not combo or any(k.lower() == "esc" for k in combo):
                return False
            if sys.platform.startswith("linux"):
                try:
                    from evdev import ecodes

                    self._groups = _key_groups(combo, ecodes)
                except (ImportError, ValueError):
                    if is_wayland():
                        return False
        elif key not in HOLD_KEYS:
            return False
        self.key = key
        self._seen = set()
        if sys.platform.startswith("linux") and (key != "combo" or self._groups):
            self._find_keyboards()
        if not self.devices:
            if is_wayland():
                self.key = ""
                return False
            try:
                self.hotkey_manager = HotkeyManager(combo if key == "combo" else [], None)
                self.hotkey_manager.start()
            except (ImportError, OSError, ValueError):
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
        if not self._groups:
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
                (
                    all(group.intersection(keys) for group in self._groups)
                    if self._groups
                    else self._code in keys
                )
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
            if self._groups:
                down = all(group & keys for group in self._groups)
                self._update(
                    down,
                    bool(keys.difference(*self._groups)),
                    self.key == "combo" and self._escape in keys,
                    now,
                )
            else:
                self._update(self._code in keys, len(keys) > 1, self._escape in keys, now)
        else:
            self._update(*self.hotkey_manager.hold_state(self.key), now)

    def _update(self, down: bool, chord: bool, cancel: bool, now: float):
        # X11 autorepeat can briefly report Space up between repeated presses.
        if self.hotkey_manager and self.key in ("space", "combo") and not cancel:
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


class EvdevHotkeyManager(HoldShortcut):
    """Non-exclusive Wayland toggles using the same snapshots as single-key holds."""

    def __init__(self, combo, callback):
        from evdev import ecodes

        super().__init__()
        self._groups = _key_groups(combo, ecodes)
        self._seen = set()
        self._find_keyboards()
        if not self.devices:
            raise OSError("No readable keyboard for this shortcut")
        self.started.connect(callback)

    def start(self):
        self._blocked = True
        self.timer.start()

    def _update(self, down, chord, cancel, now):
        if not down:
            self._blocked = False
        elif not self._blocked:
            self._blocked = True
            if not chord and not cancel:
                self.started.emit()
