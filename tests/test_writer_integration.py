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
