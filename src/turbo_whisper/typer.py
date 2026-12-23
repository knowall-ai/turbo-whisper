"""Auto-type functionality - cross-platform keyboard and clipboard support."""

import os
import platform
import shutil
import subprocess

from .hotkey import is_wayland

SYSTEM = platform.system()


class Typer:
    """Types text into the currently focused window."""

    def __init__(
        self,
        typing_delay_ms: int = 5,
        paste_mode: bool = False,
        paste_hotkey: list[str] | None = None,
    ):
        self.system = SYSTEM
        self._uinput = None
        self._evdev_available = False
        self._typing_delay = typing_delay_ms / 1000.0  # Convert to seconds
        self.paste_mode = paste_mode is True
        self.paste_hotkey = paste_hotkey or ["ctrl", "v"]

        if self.system == "Linux":
            self._setup_linux()

    def _setup_linux(self) -> None:
        """Set up Linux typing backend (evdev for uinput access)."""
        try:
            from evdev import UInput, ecodes

            # Key mapping: character -> (keycode, needs_shift)
            self._key_map = self._build_key_map(ecodes)
            self._ecodes = ecodes

            # Try to create UInput device
            cap = {ecodes.EV_KEY: list(range(1, 128))}
            self._uinput = UInput(cap, name="turbo-whisper-keyboard")
            self._evdev_available = True
        except PermissionError:
            print("evdev: Permission denied for /dev/uinput")
            print("Fix with: sudo usermod -aG input $USER (then log out/in)")
            self._evdev_available = False
        except Exception as e:
            print(f"evdev unavailable: {e}")
            self._evdev_available = False

    def _build_key_map(self, ecodes) -> dict:
        """Build character to keycode mapping."""
        # US QWERTY layout
        key_map = {
            # Letters (lowercase - no shift)
            "a": (ecodes.KEY_A, False),
            "b": (ecodes.KEY_B, False),
            "c": (ecodes.KEY_C, False),
            "d": (ecodes.KEY_D, False),
            "e": (ecodes.KEY_E, False),
            "f": (ecodes.KEY_F, False),
            "g": (ecodes.KEY_G, False),
            "h": (ecodes.KEY_H, False),
            "i": (ecodes.KEY_I, False),
            "j": (ecodes.KEY_J, False),
            "k": (ecodes.KEY_K, False),
            "l": (ecodes.KEY_L, False),
            "m": (ecodes.KEY_M, False),
            "n": (ecodes.KEY_N, False),
            "o": (ecodes.KEY_O, False),
            "p": (ecodes.KEY_P, False),
            "q": (ecodes.KEY_Q, False),
            "r": (ecodes.KEY_R, False),
            "s": (ecodes.KEY_S, False),
            "t": (ecodes.KEY_T, False),
            "u": (ecodes.KEY_U, False),
            "v": (ecodes.KEY_V, False),
            "w": (ecodes.KEY_W, False),
            "x": (ecodes.KEY_X, False),
            "y": (ecodes.KEY_Y, False),
            "z": (ecodes.KEY_Z, False),
            # Letters (uppercase - with shift)
            "A": (ecodes.KEY_A, True),
            "B": (ecodes.KEY_B, True),
            "C": (ecodes.KEY_C, True),
            "D": (ecodes.KEY_D, True),
            "E": (ecodes.KEY_E, True),
            "F": (ecodes.KEY_F, True),
            "G": (ecodes.KEY_G, True),
            "H": (ecodes.KEY_H, True),
            "I": (ecodes.KEY_I, True),
            "J": (ecodes.KEY_J, True),
            "K": (ecodes.KEY_K, True),
            "L": (ecodes.KEY_L, True),
            "M": (ecodes.KEY_M, True),
            "N": (ecodes.KEY_N, True),
            "O": (ecodes.KEY_O, True),
            "P": (ecodes.KEY_P, True),
            "Q": (ecodes.KEY_Q, True),
            "R": (ecodes.KEY_R, True),
            "S": (ecodes.KEY_S, True),
            "T": (ecodes.KEY_T, True),
            "U": (ecodes.KEY_U, True),
            "V": (ecodes.KEY_V, True),
            "W": (ecodes.KEY_W, True),
            "X": (ecodes.KEY_X, True),
            "Y": (ecodes.KEY_Y, True),
            "Z": (ecodes.KEY_Z, True),
            # Numbers
            "1": (ecodes.KEY_1, False),
            "2": (ecodes.KEY_2, False),
            "3": (ecodes.KEY_3, False),
            "4": (ecodes.KEY_4, False),
            "5": (ecodes.KEY_5, False),
            "6": (ecodes.KEY_6, False),
            "7": (ecodes.KEY_7, False),
            "8": (ecodes.KEY_8, False),
            "9": (ecodes.KEY_9, False),
            "0": (ecodes.KEY_0, False),
            # Shifted numbers (symbols)
            "!": (ecodes.KEY_1, True),
            "@": (ecodes.KEY_2, True),
            "#": (ecodes.KEY_3, True),
            "$": (ecodes.KEY_4, True),
            "%": (ecodes.KEY_5, True),
            "^": (ecodes.KEY_6, True),
            "&": (ecodes.KEY_7, True),
            "*": (ecodes.KEY_8, True),
            "(": (ecodes.KEY_9, True),
            ")": (ecodes.KEY_0, True),
            # Punctuation
            " ": (ecodes.KEY_SPACE, False),
            "\n": (ecodes.KEY_ENTER, False),
            "\t": (ecodes.KEY_TAB, False),
            "-": (ecodes.KEY_MINUS, False),
            "_": (ecodes.KEY_MINUS, True),
            "=": (ecodes.KEY_EQUAL, False),
            "+": (ecodes.KEY_EQUAL, True),
            "[": (ecodes.KEY_LEFTBRACE, False),
            "{": (ecodes.KEY_LEFTBRACE, True),
            "]": (ecodes.KEY_RIGHTBRACE, False),
            "}": (ecodes.KEY_RIGHTBRACE, True),
            "\\": (ecodes.KEY_BACKSLASH, False),
            "|": (ecodes.KEY_BACKSLASH, True),
            ";": (ecodes.KEY_SEMICOLON, False),
            ":": (ecodes.KEY_SEMICOLON, True),
            "'": (ecodes.KEY_APOSTROPHE, False),
            '"': (ecodes.KEY_APOSTROPHE, True),
            ",": (ecodes.KEY_COMMA, False),
            "<": (ecodes.KEY_COMMA, True),
            ".": (ecodes.KEY_DOT, False),
            ">": (ecodes.KEY_DOT, True),
            "/": (ecodes.KEY_SLASH, False),
            "?": (ecodes.KEY_SLASH, True),
            "`": (ecodes.KEY_GRAVE, False),
            "~": (ecodes.KEY_GRAVE, True),
        }
        return key_map

    def type_text(self, text: str) -> bool:
        """
        Type text into the currently focused window.

        Args:
            text: Text to type

        Returns:
            True only when the text was typed. The caller handles clipboard fallback.
        """
        if not text:
            return False

        # Enter can submit a terminal prompt and Tab can queue it. Preserve
        # the original transcript if typing falls back to the clipboard.
        keys = " ".join(text.splitlines()).replace("\t", " ")
        type_keys = (
            self._type_pyautogui if self.system in ("Windows", "Darwin") else self._type_linux
        )
        return type_keys(keys)

    def _type_pyautogui(self, text: str) -> bool:
        """Type text using PyAutoGUI (Windows/macOS)."""
        try:
            import time

            import pyautogui

            # Small delay to let focus settle
            time.sleep(0.1)
            pyautogui.write(text, interval=0.01)
            return True
        except Exception as e:
            print(f"PyAutoGUI typing error: {e}")
            return False

    def _type_linux(self, text: str) -> bool:
        """Use X11 tools only in an X11 session."""
        import time

        # Small delay to let focus settle after our window hides
        time.sleep(0.05)

        if not is_wayland() and os.getenv("DISPLAY") and shutil.which("xdotool"):
            if (
                self.paste_mode
                and self.paste_hotkey in (["ctrl", "v"], ["ctrl", "shift", "v"])
                and shutil.which("xclip")
            ):
                try:
                    subprocess.run(
                        ["xclip", "-selection", "clipboard", "-i"],
                        input=text.encode(),
                        check=True,
                        timeout=5,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass  # No paste attempted. Safe to type instead.
                else:
                    try:
                        subprocess.run(
                            ["xdotool", "key", "--clearmodifiers", "+".join(self.paste_hotkey)],
                            check=True,
                            timeout=5,
                        )
                        return True
                    except (OSError, subprocess.SubprocessError):
                        return False
            # Read text via stdin. This also handles leading dashes and keeps
            # private transcripts out of process listings.
            try:
                subprocess.run(
                    [
                        "xdotool",
                        "type",
                        "--clearmodifiers",
                        "--delay",
                        str(round(self._typing_delay * 1000)),
                        "--file",
                        "-",
                    ],
                    input=text.encode(),
                    check=True,
                    timeout=10 + len(text) * max(0.01, self._typing_delay * 2),
                )
                return True
            except (OSError, subprocess.SubprocessError):
                # Some text may already have landed. Never type it a second time.
                return False

        if self._evdev_available and self._uinput:
            try:
                return self._type_evdev(text)
            except Exception:
                return False
        if is_wayland() or not os.getenv("DISPLAY"):
            return False

        return self._type_x11(text)

    def _type_x11(self, text: str) -> bool:
        """Use XTEST directly so terminals that ignore XSendEvent still receive text."""
        import time
        from contextlib import closing

        try:
            from Xlib import XK, X
            from Xlib.display import Display
            from Xlib.ext.xtest import fake_input

            with closing(Display()) as display:
                if not display.has_extension("XTEST"):
                    return False
                # Resolve the full clip first. Leave unsupported layouts and
                # characters to the clipboard without typing a partial prefix.
                shift = display.keysym_to_keycode(XK.XK_Shift_L)
                keys = []
                for char in text:
                    if not char.isprintable():
                        return False
                    symbol = ord(char) if ord(char) <= 255 else 0x01000000 | ord(char)
                    mapping = next(iter(display.keysym_to_keycodes(symbol)), None)
                    if mapping is None or mapping[1] > 1 or (mapping[1] and not shift):
                        return False
                    keys.append(mapping)
                mask = display.screen().root.query_pointer().mask
                # XkbGroupForCoreState uses bits 13–14. Our mappings cover
                # only the first layout, so defer other groups to the clipboard.
                if mask & (3 << 13):
                    return False
                if mask & (
                    X.ShiftMask | X.LockMask | X.ControlMask | X.Mod1Mask | X.Mod4Mask | X.Mod5Mask
                ):
                    return False
                for code, shifted in keys:
                    if shifted:
                        fake_input(display, X.KeyPress, shift)
                    try:
                        fake_input(display, X.KeyPress, code)
                        fake_input(display, X.KeyRelease, code)
                    finally:
                        if shifted:
                            fake_input(display, X.KeyRelease, shift)
                    display.sync()
                    time.sleep(0.01)
            return True
        except Exception:
            return False

    def _type_evdev(self, text: str) -> bool:
        """Type text using evdev UInput (works on Wayland)."""
        import time

        ecodes = self._ecodes

        for char in text:
            if char in self._key_map:
                keycode, needs_shift = self._key_map[char]

                if needs_shift:
                    self._uinput.write(ecodes.EV_KEY, ecodes.KEY_LEFTSHIFT, 1)
                    self._uinput.syn()

                # Key press
                self._uinput.write(ecodes.EV_KEY, keycode, 1)
                self._uinput.syn()
                # Key release
                self._uinput.write(ecodes.EV_KEY, keycode, 0)
                self._uinput.syn()

                if needs_shift:
                    self._uinput.write(ecodes.EV_KEY, ecodes.KEY_LEFTSHIFT, 0)
                    self._uinput.syn()

                # Small delay between characters to prevent dropped keystrokes
                time.sleep(self._typing_delay)

        return True

    def copy_to_clipboard(self, text: str) -> bool:
        """
        Copy text to clipboard.

        Args:
            text: Text to copy

        Returns:
            True if successful, False otherwise
        """
        if self.system == "Windows":
            try:
                import pyperclip

                pyperclip.copy(text)
                return True
            except Exception:
                pass
            return False

        if self.system == "Darwin":
            try:
                proc = subprocess.Popen(
                    ["pbcopy"],
                    stdin=subprocess.PIPE,
                )
                proc.communicate(input=text.encode())
                return proc.returncode == 0
            except Exception:
                pass
            return False

        # Linux - try multiple clipboard tools
        clipboard_commands = [
            ["wl-copy"],  # Wayland
            ["xclip", "-selection", "clipboard"],  # X11
            ["xsel", "--clipboard", "--input"],  # X11 alternative
        ]

        for cmd in clipboard_commands:
            if shutil.which(cmd[0]):
                try:
                    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
                    proc.communicate(input=text.encode())
                    if proc.returncode == 0:
                        return True
                except Exception:
                    pass

        return False

    def __del__(self):
        """Clean up UInput device."""
        if self._uinput:
            try:
                self._uinput.close()
            except Exception:
                pass
