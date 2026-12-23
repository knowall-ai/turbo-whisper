"""Short Linux CPU regression checks. CI runs this file in a fresh Python process."""

import os
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from turbo_whisper.waveform import WaveformWidget

# Generous limits for shared CI runners, independent of typical desktop targets.
ORB_MS = 250
COLD_MS = 15_000
WARM_MS = 7_000
PEAK_MIB = 1536


@pytest.mark.skipif(sys.platform != "linux", reason="Linux reports ru_maxrss in KiB")
def test_synthetic_speech_budgets(dictation, monkeypatch):
    import resource

    app, wait_until = dictation
    waveform = app.orb.waveform
    original_paint = WaveformWidget.paintEvent
    painted = []
    delivered = []

    def paint(widget, event):
        original_paint(widget, event)
        if widget is waveform and widget.current_level > 0 and not painted:
            painted.append(time.perf_counter())

    def deliver(text):
        delivered.append((time.perf_counter(), text))
        return True

    monkeypatch.setattr(WaveformWidget, "paintEvent", paint)
    app.typer.type_text.side_effect = deliver
    rows = [
        "### Synthetic speech on CPU",
        "",
        "| Session | First orb response (ms) | Release to delivery (ms) | Process peak (MiB) |",
        "|---|---:|---:|---:|",
    ]
    failures = []
    for label, live, limit in (
        ("Cold batch", False, COLD_MS),
        ("Warm batch", False, WARM_MS),
        ("Warm live", True, WARM_MS),
    ):
        painted.clear()
        delivered.clear()
        app.config.options = replace(app.config.options, live_transcription=live)
        app.hold._update(True, False, False, 0)
        app.hold._update(True, False, False, 0.5)
        assert app.is_recording
        stream = app.recorder.stream
        wait_until(stream.finished.is_set)
        assert not delivered
        released = time.perf_counter()
        app.hold._update(False, False, False, 4)
        wait_until(lambda: not app._processing)
        assert stream.speech_started is not None
        assert painted and stream.speech_started <= painted[0] <= released
        assert len(delivered) == 1 and delivered[0][1].strip()
        orb_ms = (painted[0] - stream.speech_started) * 1000
        latency_ms = (delivered[0][0] - released) * 1000
        peak_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        rows.append(f"| {label} | {orb_ms:.1f} | {latency_ms:.1f} | {peak_mib:.1f} |")
        if orb_ms > ORB_MS:
            failures.append(f"{label} orb exceeded {ORB_MS} ms")
        if latency_ms > limit:
            failures.append(f"{label} delivery exceeded {limit} ms")
        if peak_mib > PEAK_MIB:
            failures.append(f"{label} process peak exceeded {PEAK_MIB} MiB")
        if label == "Cold batch":
            model = app.client._local_client._model
            assert model is not None
        else:
            assert app.client._local_client._model is model, "Warm recording reloaded the model"

    report = "\n".join(rows) + "\n"
    print(report)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as output:
            output.write(report)
    assert not failures, failures
