from unittest.mock import Mock

from turbo_whisper.hotkey import HotkeyManager


def test_letter_and_ctrl_character_trigger_once_after_modifiers():
    manager = HotkeyManager.__new__(HotkeyManager)
    manager._keyboard = Mock()
    manager._keyboard.KeyCode = type('KeyCode', (), {})
    key = manager._keyboard.Key
    key.ctrl_r.char = None
    manager.hotkey_combo = {key.ctrl, manager._keyboard.KeyCode()}
    manager.hotkey_chars = {'w'}
    manager.current_keys, manager.current_chars = set(), set()
    manager.callback = Mock()
    manager._last_trigger, manager._debounce_ms = 0, 300
    manager._on_press(key.ctrl_r)
    manager.callback.assert_not_called()
    manager._on_press(Mock(char="\x17"))
    manager._on_press(Mock(char="w"))
    manager.callback.assert_called_once()
