"""X11 command selection without affecting the user's desktop."""

import os
import subprocess
from unittest.mock import patch

import pytest

from turbo_whisper.typer import Typer


@pytest.fixture
def x11(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":test")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    with (
        patch.object(Typer, "_setup_linux"),
        patch("shutil.which", return_value="tool"),
        patch("subprocess.run") as run,
    ):
        typer = Typer(typing_delay_ms=7)
        typer.system = "Linux"
        yield typer, run


def test_private_stdin_and_no_replay_after_failure(x11):
    typer, run = x11
    run.side_effect = subprocess.TimeoutExpired("xdotool", timeout=10)
    assert not typer.type_text("--help\nnext")
    run.assert_called_once()
    assert run.call_args.args[0][-3:] == ["7", "--file", "-"]
    assert run.call_args.kwargs["input"] == b"--help next"


def test_no_x11_commands_on_wayland(x11):
    typer, run = x11
    with patch.dict(os.environ, XDG_SESSION_TYPE="wayland"):
        assert not typer.type_text("test")
    run.assert_not_called()


def test_clipboard_only_never_primary(x11):
    typer, run = x11
    typer.paste_mode = True
    assert typer.type_text("zy\nnext")
    copy, paste = run.call_args_list
    assert copy.args[0] == ["xclip", "-selection", "clipboard", "-i"]
    assert copy.kwargs["input"] == b"zy next"
    assert paste.args[0][-1] == "ctrl+v"


def test_failed_copy_does_not_paste_stale_clipboard(x11):
    typer, run = x11
    typer.paste_mode = True
    run.side_effect = [OSError(), None]
    assert typer.type_text("test")
    assert run.call_args.args[0][1] == "type"
