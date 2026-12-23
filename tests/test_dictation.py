"""Test keyboard input without generating system keystrokes."""

import unittest
from unittest.mock import Mock, patch

from turbo_whisper.typer import Typer


class DictationTests(unittest.TestCase):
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
                self.assertTrue(typer.type_text(text))
                backend = typer._type_linux if system == "Linux" else typer._type_pyautogui
                backend.assert_called_once_with("Review this. Then test it.")
                typer.copy_to_clipboard.assert_called_once_with(text)
