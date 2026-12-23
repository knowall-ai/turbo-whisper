"""Global hotkey handling with platform-specific backends."""

import os
import select
import sys
import threading
import time
from typing import Callable


def is_wayland() -> bool:
    """Check if running on Wayland.

    Note: We default to pynput (X11) because it works on Wayland via XWayland.
    The xdg-desktop-portal GlobalShortcuts is experimental and doesn't work
    reliably on all desktop environments (e.g., KDE Plasma).

    Set TURBO_WHISPER_USE_PORTAL=1 to try the portal backend.
    """
    return os.getenv("XDG_SESSION_TYPE") == "wayland" or bool(os.getenv("WAYLAND_DISPLAY"))


def _format_hotkey_for_portal(hotkey_combo: list[str]) -> str:
    """Convert hotkey combo to portal format (e.g., 'CTRL+SHIFT+space')."""
    parts = []
    for key in hotkey_combo:
        key_lower = key.lower()
        if key_lower in ("ctrl", "ctrl_l", "ctrl_r"):
            parts.append("CTRL")
        elif key_lower in ("alt", "alt_l", "alt_r"):
            parts.append("ALT")
        elif key_lower in ("shift", "shift_l", "shift_r"):
            parts.append("SHIFT")
        elif key_lower in ("super", "cmd"):
            parts.append("SUPER")
        else:
            parts.append(key_lower)
    return "+".join(parts)


class PortalHotkeyManager:
    """Wayland hotkey manager using xdg-desktop-portal GlobalShortcuts."""

    def __init__(self, hotkey_combo: list[str], callback: Callable[[], None]):
        """Initialize portal hotkey manager."""
        # Import here to make dependencies optional
        import dbus
        from dbus.mainloop.glib import DBusGMainLoop
        from gi.repository import GLib

        self.callback = callback
        self.hotkey_combo = hotkey_combo
        self.hotkey_str = _format_hotkey_for_portal(hotkey_combo)
        self._running = False
        self._loop = None
        self._thread = None
        self._session = None
        self._receivers = []

        # D-Bus setup
        DBusGMainLoop(set_as_default=True)
        self._bus = dbus.SessionBus()
        self._portal = self._bus.get_object(
            "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
        )

        self._GLib = GLib
        self._dbus = dbus

    def _on_activated(self, session_handle, shortcut_id, timestamp, options):
        """Handle shortcut activation."""
        if (
            self._running
            and session_handle == self._session
            and shortcut_id == "turbo-whisper-toggle"
        ):
            self.callback()

    def _on_session_created(self, response, results):
        """Handle session creation response."""
        if not self._running:
            return
        if response != 0:
            print(f"Portal: Failed to create session (response={response})")
            return

        self._session = results.get("session_handle")
        if not self._session:
            print("Portal: No session handle in response")
            return

        print(f"Portal: Session created: {self._session}")

        # Register Activated signal on the session path (not desktop path)
        receiver = self._bus.add_signal_receiver(
            self._on_activated,
            signal_name="Activated",
            dbus_interface="org.freedesktop.portal.GlobalShortcuts",
            bus_name="org.freedesktop.portal.Desktop",
            path=self._session,
        )
        self._receivers.append(receiver)
        print(f"Portal: Listening for Activated on {self._session}")

        # Bind the shortcut
        shortcuts = [
            (
                "turbo-whisper-toggle",
                {
                    "description": self._dbus.String("Toggle Turbo Whisper recording"),
                    "preferred-trigger": self._dbus.String(self.hotkey_str),
                },
            ),
        ]

        try:
            self._portal.BindShortcuts(
                self._session,
                shortcuts,
                "",  # parent_window
                {},  # options
                dbus_interface="org.freedesktop.portal.GlobalShortcuts",
            )
            print(f"Portal: Bound shortcut with preferred trigger: {self.hotkey_str}")
        except Exception as e:
            print(f"Portal: Failed to bind shortcuts: {e}")

    def _run_loop(self):
        """Run GLib main loop in background thread."""
        self._loop = self._GLib.MainLoop()
        self._loop.run()

    def start(self) -> None:
        """Start listening for hotkeys via portal."""
        if self._running:
            return

        self._running = True

        # Create session
        options = {
            "handle_token": self._dbus.String("turbo_whisper"),
            "session_handle_token": self._dbus.String("turbo_whisper_session"),
        }

        try:
            reply = self._portal.CreateSession(
                options, dbus_interface="org.freedesktop.portal.GlobalShortcuts"
            )

            # Listen for response
            receiver = self._bus.add_signal_receiver(
                self._on_session_created,
                signal_name="Response",
                dbus_interface="org.freedesktop.portal.Request",
                bus_name="org.freedesktop.portal.Desktop",
                path=reply,
            )
            self._receivers.append(receiver)

            print("Portal: Creating session...")

        except Exception as e:
            print(f"Portal: Failed to create session: {e}")
            self._running = False
            return

        # Start GLib main loop in background thread
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop listening for hotkeys."""
        self._running = False
        for receiver in self._receivers:
            receiver.remove()
        self._receivers.clear()
        if self._session:
            try:
                session = self._bus.get_object("org.freedesktop.portal.Desktop", self._session)
                session.Close(dbus_interface="org.freedesktop.portal.Session", timeout=1)
            except self._dbus.DBusException as error:
                print(f"Portal: Failed to close shortcut session: {error}")
            self._session = None
        if self._loop:
            self._loop.quit()
            self._loop = None
        self._thread = None


class HotkeyManager:
    """Manages global hotkey registration using pynput (X11/Windows/macOS)."""

    def __init__(self, hotkey_combo: list[str], callback: Callable[[], None] | None):
        """
        Initialize hotkey manager.

        Args:
            hotkey_combo: List of key names, e.g., ["alt", "space"]
            callback: Function to call when hotkey is pressed
        """
        # Import here to make dependency optional (only needed on non-Wayland)
        from pynput import keyboard

        self._keyboard = keyboard

        self.callback = callback
        self.hotkey_combo = self._parse_hotkey(hotkey_combo)
        self.hotkey_chars = self._get_char_keys(hotkey_combo)
        self.current_keys = set()
        self.current_chars = set()
        self._char_down = False
        self.listener = None
        self._running = False
        self._last_trigger = 0
        self._debounce_ms = 300  # Prevent double triggers

    def _get_char_keys(self, combo: list[str]) -> set:
        """Extract single character keys from combo."""
        return {k.lower() for k in combo if len(k) == 1}

    def hold_state(self, name: str) -> tuple[bool, bool, bool]:
        """Snapshot the native listener's key state for the optional hold shortcut."""
        kb = self._keyboard.Key
        keys = self.current_keys.copy()
        if name == "combo":
            required = {
                key for key in self.hotkey_combo if not isinstance(key, self._keyboard.KeyCode)
            }
            # Generic modifiers are added alongside their left/right variants.
            allowed = required.copy()
            for generic, left, right in (
                (kb.ctrl, kb.ctrl_l, kb.ctrl_r),
                (kb.alt, kb.alt_l, kb.alt_r),
                (kb.shift, kb.shift_l, kb.shift_r),
                (kb.cmd, kb.cmd_l, kb.cmd_r),
            ):
                if generic in required:
                    allowed.update((left, right))
                elif left in required or right in required:
                    allowed.add(generic)
            chars = self.current_chars.copy()
            down = required <= keys and self.hotkey_chars <= chars
            return down, bool(keys - allowed or self._char_down), kb.esc in keys
        if name == "alt_gr":
            # XKB can report ISO_Level3_Shift instead of Alt_R.
            down = bool(keys & {kb.alt_r, kb.alt_gr}) or any(
                getattr(key, "vk", None) == 0xFE03 for key in keys
            )
            keys = {key for key in keys if getattr(key, "vk", None) != 0xFE03}
            keys.difference_update((kb.alt, kb.alt_r, kb.alt_gr))
            if sys.platform == "win32":
                # Windows synthesizes left Ctrl for AltGr.
                keys.difference_update((kb.ctrl, kb.ctrl_l))
        elif name == "ctrl_r":
            down = kb.ctrl_r in keys
            keys.difference_update((kb.ctrl, kb.ctrl_r))
        else:
            down = kb.space in keys
            keys.discard(kb.space)
        return down, bool(keys or self._char_down), kb.esc in keys

    def _parse_hotkey(self, combo: list[str]) -> set:
        """Parse hotkey string names to pynput keys."""
        kb = self._keyboard
        key_map = {
            "alt": kb.Key.alt,
            "alt_l": kb.Key.alt_l,
            "alt_r": kb.Key.alt_r,
            "ctrl": kb.Key.ctrl,
            "ctrl_l": kb.Key.ctrl_l,
            "ctrl_r": kb.Key.ctrl_r,
            "shift": kb.Key.shift,
            "shift_l": kb.Key.shift_l,
            "shift_r": kb.Key.shift_r,
            "cmd": kb.Key.cmd,
            "super": kb.Key.cmd,
            "space": kb.Key.space,
            "tab": kb.Key.tab,
            "enter": kb.Key.enter,
            "esc": kb.Key.esc,
            "backspace": kb.Key.backspace,
            "f1": kb.Key.f1,
            "f2": kb.Key.f2,
            "f3": kb.Key.f3,
            "f4": kb.Key.f4,
            "f5": kb.Key.f5,
            "f6": kb.Key.f6,
            "f7": kb.Key.f7,
            "f8": kb.Key.f8,
            "f9": kb.Key.f9,
            "f10": kb.Key.f10,
            "f11": kb.Key.f11,
            "f12": kb.Key.f12,
        }

        parsed = set()
        for key_name in combo:
            key_lower = key_name.lower()
            if key_lower in key_map:
                parsed.add(key_map[key_lower])
            elif len(key_lower) == 1:
                # Single character key
                parsed.add(kb.KeyCode.from_char(key_lower))
            else:
                raise ValueError(f"Unknown shortcut key: {key_name}")

        return parsed

    @staticmethod
    def _character(key):
        char = getattr(key, "char", None)
        if char and len(char) == 1 and 1 <= ord(char) <= 26:
            return chr(ord(char) + 96)
        return char.lower() if char else None

    def _on_press(self, key) -> None:
        """Handle key press event."""
        kb = self._keyboard
        # Track character keys separately
        if char := self._character(key):
            if self.callback is None and char not in self.hotkey_chars:
                # In hold mode the layout can change between press and release
                # (e.g. Shift+1). Only the presence of a chord matters.
                self._char_down = True
                return
            self.current_chars.add(char)
        else:
            self.current_keys.add(key)

        # Check for alt variants
        if key in (kb.Key.alt_l, kb.Key.alt_r):
            self.current_keys.add(kb.Key.alt)
        if key in (kb.Key.ctrl_l, kb.Key.ctrl_r):
            self.current_keys.add(kb.Key.ctrl)
        if key in (kb.Key.shift_l, kb.Key.shift_r):
            self.current_keys.add(kb.Key.shift)

        if key in (kb.Key.cmd_l, kb.Key.cmd_r):
            self.current_keys.add(kb.Key.cmd)
        if self.callback is None:
            return  # HoldShortcut only needs the current state.

        # Check if hotkey combo is pressed (special keys + char keys).
        # Character keys are tracked in current_chars (not current_keys), so only
        # the non-character members of the combo need to be in current_keys;
        # char_keys_match below covers the letter keys. Without this, any hotkey
        # containing a letter (e.g. super+h) silently never fires.
        special_keys_match = all(
            k in self.current_keys for k in self.hotkey_combo if not isinstance(k, kb.KeyCode)
        )
        char_keys_match = self.hotkey_chars.issubset(self.current_chars)

        if special_keys_match and char_keys_match:
            # Debounce to prevent double triggers
            now = time.time() * 1000
            if now - self._last_trigger > self._debounce_ms:
                self._last_trigger = now
                # Clear key state to ensure next press re-triggers
                # (release events may be lost when window is shown)
                self.current_keys.clear()
                self.current_chars.clear()
                self.callback()

    def _on_release(self, key) -> None:
        """Handle key release event."""
        kb = self._keyboard
        # Clear character keys
        if char := self._character(key):
            if self.callback is None and char not in self.hotkey_chars:
                self._char_down = False
                # A modifier change can change the character on key-up.
                self.current_chars.clear()
                return
            self.current_chars.discard(char)
        else:
            self.current_keys.discard(key)

        if key in (kb.Key.cmd_l, kb.Key.cmd_r):
            self.current_keys.discard(kb.Key.cmd)

        # Also remove generic versions
        if key in (kb.Key.alt_l, kb.Key.alt_r):
            self.current_keys.discard(kb.Key.alt)
        if key in (kb.Key.ctrl_l, kb.Key.ctrl_r):
            self.current_keys.discard(kb.Key.ctrl)
        if key in (kb.Key.shift_l, kb.Key.shift_r):
            self.current_keys.discard(kb.Key.shift)

    def start(self) -> None:
        """Start listening for hotkeys."""
        if self._running:
            return

        self._running = True
        self.listener = self._keyboard.Listener(
            on_press=self._on_press,
            on_release=self._on_release,
        )
        self.listener.start()

    def stop(self) -> None:
        """Stop listening for hotkeys."""
        self._running = False
        if self.listener:
            self.listener.stop()
            self.listener = None


class X11GrabHotkeyManager:
    """Consume an X11 shortcut without leaking its key into the focused app."""

    def __init__(self, hotkey_combo, callback, on_deactivate=None):
        from Xlib import XK, X, error
        from Xlib.display import Display

        self.callback = callback
        self.on_deactivate = on_deactivate
        self.hotkey_combo = [k.lower() for k in hotkey_combo]
        self._running = False
        self._active = False
        self._thread = None
        self._disp = Display()  # Probe before factory selection, not in a doomed worker.
        root = self._disp.screen().root
        try:
            mod, self._keycode = self._resolve(self._disp)
            if not self._keycode:
                raise ValueError("Use a modified shortcut or a function key for X11 grabs")
            self._masks = []
            # Discover actual lock modifiers. Mod5 may instead be AltGr.
            lock_codes = {
                self._disp.keysym_to_keycode(XK.string_to_keysym(k))
                for k in ("Num_Lock", "Scroll_Lock", "Caps_Lock")
            } - {0}
            variants = {mod}
            for index, keycodes in enumerate(self._disp.get_modifier_mapping()):
                if lock_codes.intersection(keycodes):
                    variants |= {mask | (1 << index) for mask in variants}
            for variant in variants:
                catcher = error.CatchError(error.BadAccess)
                root.grab_key(
                    self._keycode, variant, False, X.GrabModeAsync, X.GrabModeAsync, onerror=catcher
                )
                self._disp.sync()
                if not catcher.get_error():
                    self._masks.append(variant)
            if len(self._masks) != len(variants):
                raise RuntimeError("The shortcut is already in use")
        except Exception:
            self._disp.close()
            self._disp = None
            raise

    def _resolve(self, disp):
        from Xlib import XK, X

        modifiers = {
            "super": X.Mod4Mask,
            "cmd": X.Mod4Mask,
            "ctrl": X.ControlMask,
            "alt": X.Mod1Mask,
            "shift": X.ShiftMask,
        }
        mod = 0
        keys = []
        for key in self.hotkey_combo:
            if key.endswith(("_l", "_r")):
                raise ValueError("A sided shortcut requires the native listener")
            generic = key
            if generic in modifiers:
                mod |= modifiers[generic]
            else:
                keys.append(key)
        if len(keys) != 1 or (not mod and keys[0] not in {f"f{i}" for i in range(1, 25)}):
            return None, None
        special = {
            "space": "space",
            "enter": "Return",
            "tab": "Tab",
            "esc": "Escape",
            "backspace": "BackSpace",
        }
        name = special.get(
            keys[0],
            keys[0].upper() if keys[0].startswith("f") and keys[0][1:].isdigit() else keys[0],
        )
        return mod, disp.keysym_to_keycode(XK.string_to_keysym(name))

    def _run(self):
        from Xlib import X

        pending = None
        try:
            while self._running:
                if pending is None and not self._disp.pending_events():
                    if not select.select([self._disp.fileno()], [], [], 0.15)[0]:
                        continue
                    if not self._disp.pending_events():
                        continue
                event = pending if pending is not None else self._disp.next_event()
                pending = None
                if event.type not in (X.KeyPress, X.KeyRelease):
                    continue
                if event.detail != self._keycode:
                    continue
                if event.type == X.KeyPress and not self._active:
                    self._active = True
                    self.callback()
                elif event.type == X.KeyRelease:
                    # X11 auto-repeat can emit release/press pairs at the same timestamp.
                    if not self._disp.pending_events():
                        select.select([self._disp.fileno()], [], [], 0.01)
                    if self._disp.pending_events():
                        following = self._disp.next_event()
                        if (
                            following.type == X.KeyPress
                            and following.detail == event.detail
                            and following.time == event.time
                        ):
                            continue
                        pending = following
                    if self._active:
                        self._active = False
                        if self.on_deactivate:
                            self.on_deactivate()
        finally:
            self._close()

    def _close(self):
        if self._disp is not None:
            try:
                root = self._disp.screen().root
                for mask in self._masks:
                    root.ungrab_key(self._keycode, mask)
                self._disp.sync()
            finally:
                self._disp.close()
                self._disp = None

    def start(self):
        if not self._running:
            self._running = True
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=1)
            self._thread = None
        else:
            self._close()


def create_hotkey_manager(
    hotkey_combo: list[str], callback: Callable[[], None], *, x11_grab: bool = False
) -> HotkeyManager | PortalHotkeyManager | X11GrabHotkeyManager | None:
    """
    Create appropriate hotkey manager for the current platform.

    Returns:
        X11GrabHotkeyManager for opt-in X11 shortcut grabs
        HotkeyManager for X11/Windows/macOS
        PortalHotkeyManager for Wayland
        None if no backend is available
    """
    if is_wayland() and os.getenv("TURBO_WHISPER_USE_PORTAL") == "1":
        try:
            manager = PortalHotkeyManager(hotkey_combo, callback)
            print("Using xdg-desktop-portal for global hotkeys (Wayland)")
            return manager
        except ImportError as e:
            print(f"Portal hotkeys unavailable (missing dependencies): {e}")
            print("Install with: pip install dbus-python PyGObject")
            return None
        except Exception as e:
            print(f"Portal hotkeys unavailable: {e}")
            return None
    else:
        # On X11, prefer a server-side XGrabKey so the hotkey's letter is
        # swallowed (not typed into the focused window). Fall back to the
        # pynput passive listener if xlib is unavailable.
        if (
            x11_grab is True
            and sys.platform.startswith("linux")
            and os.getenv("DISPLAY")
            and not is_wayland()
        ):
            try:
                mgr = X11GrabHotkeyManager(hotkey_combo, callback)
                print("Using X11 XGrabKey for global hotkey (key is swallowed)")
                return mgr
            except Exception as e:
                print(f"X11 grab unavailable ({e}); falling back to pynput listener")
        return HotkeyManager(hotkey_combo, callback)
