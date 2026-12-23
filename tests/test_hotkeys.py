from unittest.mock import Mock

from turbo_whisper.hotkey import HotkeyManager


def test_letter_and_ctrl_character_trigger_once_after_modifiers():
    manager = HotkeyManager.__new__(HotkeyManager)
    manager._keyboard = Mock()
    manager._keyboard.KeyCode = type("KeyCode", (), {})
    key = manager._keyboard.Key
    key.ctrl_r.char = None
    manager.hotkey_combo = {key.ctrl, manager._keyboard.KeyCode()}
    manager.hotkey_chars = {"w"}
    manager.current_keys, manager.current_chars = set(), set()
    manager.callback = Mock()
    manager._last_trigger, manager._debounce_ms = 0, 300
    manager._on_press(key.ctrl_r)
    manager.callback.assert_not_called()
    manager._on_press(Mock(char="\x17"))
    manager._on_press(Mock(char="w"))
    manager.callback.assert_called_once()


def test_evdev_toggle_checks_all_keys_and_sides():
    import pytest

    ec = pytest.importorskip("evdev").ecodes
    from unittest.mock import patch

    from turbo_whisper.hold import EvdevHotkeyManager, _key_groups

    with pytest.raises(ValueError):
        _key_groups(["ctrl", "bogus"], ec)
    callback = Mock()
    keyboard = Mock()
    with patch.object(
        EvdevHotkeyManager,
        "_find_keyboards",
        lambda manager: manager.devices.update({"keyboard": keyboard}),
    ):
        manager = EvdevHotkeyManager(["ctrl", "alt", "w"], callback)
    manager._next_scan = float("inf")
    ctrl_alt = [ec.KEY_RIGHTCTRL, ec.KEY_LEFTALT]
    chord = ctrl_alt + [ec.KEY_W]
    for keys in [[], ctrl_alt, chord, chord, ctrl_alt, chord, []]:
        keyboard.active_keys.return_value = keys
        manager._poll()
    assert callback.call_count == 2
    manager.stop()
    keyboard.close.assert_called_once()


def test_no_evdev_keyboard_rejects_backend():
    import pytest

    pytest.importorskip("evdev")
    from unittest.mock import patch

    from turbo_whisper.hold import EvdevHotkeyManager

    with patch.object(EvdevHotkeyManager, "_find_keyboards"), pytest.raises(OSError):
        EvdevHotkeyManager(["super", "k"], Mock())


def test_releasing_an_extra_letter_does_not_end_combo_hold():
    manager = HotkeyManager.__new__(HotkeyManager)
    manager._keyboard = Mock()
    manager._keyboard.KeyCode = type("KeyCode", (), {})
    key = manager._keyboard.Key
    key.ctrl_r.char = None
    manager.hotkey_combo = {key.ctrl, manager._keyboard.KeyCode()}
    manager.hotkey_chars = {"w"}
    manager.current_keys, manager.current_chars = set(), set()
    manager.callback = None
    manager._char_down = False
    manager._on_press(key.ctrl_r)
    manager._on_press(Mock(char="w"))
    assert manager.hold_state("combo") == (True, False, False)
    manager._on_press(Mock(char="x"))
    assert manager.hold_state("combo") == (True, True, False)
    manager._on_release(Mock(char="x"))
    assert manager.hold_state("combo") == (True, False, False)
    manager._on_release(Mock(char="w"))
    assert manager.hold_state("combo") == (False, False, False)
