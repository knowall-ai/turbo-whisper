"""Exercise the actual recording thread, Qt signals, WAV encoding and CPU inference."""

import re
from dataclasses import replace

import pytest

from turbo_whisper.config import Config


@pytest.mark.parametrize("mode", ["batch", "live", "cancel"])
def test_synthetic_hold_to_release(dictation, mode):
    app, wait_until = dictation
    app.config.options = replace(app.config.options, live_transcription=mode != "batch")
    observed = []

    def deliver(text):
        observed.append((app.orb.isVisible(), app.is_recording, app.window.isVisible()))
        return True

    app.typer.type_text.side_effect = deliver
    app.hold._update(True, False, False, 0)
    app.hold._update(True, False, False, 0.49)
    assert not app.is_recording
    app.hold._update(True, False, False, 0.5)
    assert app.is_recording and app.orb.isVisible() and not app.window.isVisible()
    wait_until(app.recorder.stream.finished.is_set)
    if mode != "batch":
        # A pause should allow recognition before release, with nothing delivered yet.
        live = app._live
        wait_until(lambda: live.worker._text or live.error)
        assert not live.error
    assert app.is_recording and app.orb.isVisible()
    app.typer.type_text.assert_not_called()
    assert not Config.load().history

    if mode == "cancel":
        app.hold._update(True, False, True, 4)
    app.hold._update(False, False, False, 5)
    assert not app.is_recording
    wait_until(lambda: not app._processing)
    assert not app.orb.isVisible()
    if mode == "cancel":
        live.worker.thread.join(timeout=3)
        assert not live.worker.thread.is_alive()
        app.app.processEvents()
        app.typer.type_text.assert_not_called()
        assert not Config.load().history
        return

    app.typer.type_text.assert_called_once()
    assert observed == [(True, False, False)]
    text = app.typer.type_text.call_args.args[0]
    digits = {"one": "1", "two": "2", "three": "3"}
    tokens = re.findall(r"\w+", text.casefold())
    assert [digits.get(token, token) for token in tokens] == ["testing", "1", "2", "3"]
    assert [entry["text"] for entry in Config.load().history] == [text]
