"""Opt-in native office checks; never bind the user's LibreOffice profile."""

import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(
    os.environ.get("TURBO_WHISPER_TEST_WRITER") != "1",
    reason="Requires isolated native LibreOffice and its UNO Python",
)
def test_native_writer_range_lifecycle():
    root = Path(__file__).resolve().parents[1]
    environment = {**os.environ, "PYTHONPATH": str(root / "src")}
    result = subprocess.run(
        [
            os.environ.get("TURBO_WHISPER_UNO_PYTHON", "/usr/bin/python3"),
            str(root / "tools/check_writer.py"),
        ],
        env=environment,
        capture_output=True,
        text=True,
        timeout=40,
    )
    assert result.returncode == 0, result.stderr
    assert "closed-document-does-not-retarget" in result.stdout


def test_failed_startup_cannot_receive_an_insert(monkeypatch):
    from unittest.mock import Mock

    from turbo_whisper.writer import WriterBridge, WriterError

    bridge = WriterBridge()

    def fail():
        bridge.process = Mock()
        bridge.process.poll.return_value = 1
        raise WriterError("Startup failed")

    monkeypatch.setattr(bridge, "_start", fail)
    with pytest.raises(WriterError, match="Startup"):
        bridge.call("begin", id="one")
    with pytest.raises(WriterError, match="unavailable"):
        bridge.call("replace", id="one", text="test")
    bridge.process.stdin.write.assert_not_called()


def test_review_targets_only_the_original_writer_range(monkeypatch):
    from unittest.mock import Mock

    from PyQt6.QtWidgets import QApplication

    from turbo_whisper.config import Config, Options
    from turbo_whisper.review import ClipReview
    from turbo_whisper.writer import WriterError

    app = QApplication.instance() or QApplication([])
    bridge = Mock()
    monkeypatch.setattr("turbo_whisper.review.WriterBridge", lambda: bridge)
    monkeypatch.setattr("threading.Thread.start", lambda thread: thread.run())
    review = ClipReview(Config(options=Options(writer_enabled=True)), "Original")
    review.writer.click()
    app.processEvents()
    review.draft.setPlainText("New text")
    review.writer.click()
    calls = bridge.call.call_args_list
    assert [item.args[0] for item in calls] == ["begin", "replace", "replace"]
    assert {item.kwargs["id"] for item in calls} == {review.writer_id}
    assert calls[-1].kwargs["text"] == "New text"
    bridge.call.side_effect = WriterError("Document changed")
    review.writer.click()
    assert review.writer.isHidden()
    assert review.draft.toPlainText() == "New text"
    review.reject()
    bridge.close.assert_called_once()


def test_unresolved_writer_removes_only_the_requested_listener(monkeypatch):
    import io
    import json
    import sys
    from unittest.mock import Mock

    from turbo_whisper import writer_helper

    options = {"office": "office", "pipe": "test_only", "profile": "file:///test", "headless": True}
    uno = Mock()
    resolver = uno.getComponentContext().ServiceManager.createInstanceWithContext.return_value
    resolver.resolve.side_effect = RuntimeError("unavailable")
    monkeypatch.setitem(sys.modules, "uno", uno)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(options)))
    monkeypatch.setattr(writer_helper.time, "sleep", lambda _: None)
    launch, cleanup = Mock(), Mock()
    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr(subprocess, "run", cleanup)
    writer_helper.serve()
    opened = launch.call_args.args[0]
    assert opened[-1].startswith("--accept=pipe,name=test_only;")
    cleanup.assert_called_once()
    assert cleanup.call_args.args[0] == [
        *opened[:-1],
        opened[-1].replace("--accept=", "--unaccept="),
    ]


@pytest.mark.parametrize("crashed", [False, True])
def test_parent_cleans_up_after_stuck_or_dead_helper(monkeypatch, crashed):
    from unittest.mock import Mock

    from turbo_whisper.writer import WriterBridge

    bridge = WriterBridge()
    bridge._listener = {"office": "office", "pipe": bridge.pipe_name}
    bridge.process = Mock()
    bridge.process.poll.return_value = 1 if crashed else None
    bridge.process.wait.side_effect = [1] if crashed else [subprocess.TimeoutExpired("uno", 4), -15]
    cleanup = Mock()
    monkeypatch.setattr(subprocess, "run", cleanup)
    bridge.close()
    bridge.close()
    bridge._reaper.join(timeout=2)
    assert not bridge._reaper.is_alive()
    assert bridge.process.terminate.call_count == int(not crashed)
    cleanup.assert_called_once()
    assert cleanup.call_args.args[0][-1] == (
        f"--unaccept=pipe,name={bridge.pipe_name};urp;StarOffice.ComponentContext"
    )
