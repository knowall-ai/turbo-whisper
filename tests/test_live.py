import io
import struct
import threading
import wave
from unittest.mock import Mock

import pytest

from turbo_whisper.live import PhraseTranscriber


def pcm(value, seconds, rate=16000):
    return struct.pack("<h", value) * round(seconds * rate)


def unpack(audio):
    with wave.open(io.BytesIO(audio)) as source:
        return source.readframes(source.getnframes())


def session(infer=None):
    inputs, phrases, completed, errors = [], [], [], []
    delivered = threading.Event()

    def transcribe(audio, **kwargs):
        inputs.append(unpack(audio))
        return infer(audio) if infer else f"Phrase {len(inputs)}."

    client = Mock(transcribe_sync=transcribe)
    worker = PhraseTranscriber(
        client,
        16000,
        1,
        lambda text: (phrases.append(text), delivered.set()),
        completed.append,
        errors.append,
    )
    worker.start()
    return worker, inputs, phrases, completed, errors, delivered


def join(worker):
    worker.thread.join(timeout=2)
    assert not worker.thread.is_alive()


def test_phrase_arrives_during_recording_and_stop_flushes_every_sample_once():
    worker, inputs, phrases, completed, errors, delivered = session()
    first = pcm(5000, 0.4) + pcm(0, 0.65)
    worker.feed(first[:12800])
    worker.feed(first[12800:])
    assert delivered.wait(1)
    assert phrases == ["Phrase 1."]
    assert not completed
    tail = pcm(2000, 0.3) + pcm(0, 0.1)
    worker.feed(tail)
    worker.finish()
    join(worker)
    assert b"".join(inputs) == first + tail
    assert completed == ["Phrase 1. Phrase 2."]
    assert not errors


@pytest.mark.parametrize("level", [0, 1, 50, 5000])
def test_short_or_quiet_utterances_are_never_filtered_out(level):
    worker, inputs, _, completed, errors, _ = session()
    audio = pcm(level, 0.08)
    worker.feed(audio)
    worker.finish()
    join(worker)
    assert inputs == [audio]
    assert completed == ["Phrase 1."]
    assert not errors


def test_continuous_speech_is_retained_until_a_pause_or_stop():
    worker, inputs, _, _, errors, _ = session()
    audio = pcm(4000, 65)
    for offset in range(0, len(audio), 2048):
        worker.feed(audio[offset : offset + 2048])
    worker.finish()
    join(worker)
    assert b"".join(inputs) == audio
    assert not errors


def test_slow_inference_coalesces_pending_phrases_without_dropping_audio():
    entered, release = threading.Event(), threading.Event()

    def slow(audio):
        entered.set()
        assert release.wait(1)
        return "Complete phrase."

    worker, inputs, _, completed, errors, _ = session(slow)
    phrase = pcm(5000, 0.3) + pcm(0, 0.65)
    worker.feed(pcm(5000, 0.3))
    worker.feed(pcm(0, 0.65))
    assert entered.wait(1)
    for _ in range(20):
        worker.feed(pcm(5000, 0.3))
        worker.feed(pcm(0, 0.65))
    worker.finish()
    release.set()
    join(worker)
    assert len(inputs) == 2  # One in flight and one coalesced tail, not 21 jobs.
    assert b"".join(inputs) == phrase * 21
    assert len(completed) == 1
    assert not errors


def test_cancel_suppresses_an_inflight_result_and_completion():
    entered, release = threading.Event(), threading.Event()

    def slow(audio):
        entered.set()
        assert release.wait(1)
        return "Stale text."

    worker, _, phrases, completed, errors, _ = session(slow)
    worker.feed(pcm(5000, 0.3))
    worker.feed(pcm(0, 0.65))
    assert entered.wait(1)
    worker.cancel()
    release.set()
    join(worker)
    assert phrases == completed == errors == []


def test_inference_failure_cannot_be_presented_as_success_or_leak_native_details():
    def fail(audio):
        raise RuntimeError("private diagnostic or transcript")

    worker, _, phrases, completed, errors, _ = session(fail)
    worker.feed(pcm(5000, 0.3))
    worker.finish()
    join(worker)
    assert phrases == completed == []
    assert errors == ["Local live transcription failed"]


@pytest.mark.parametrize("tail_level,expected_calls", [(0, 1), (1, 2), (50, 2)])
def test_final_digital_silence_does_not_hallucinate_but_faint_tail_is_retained(
    tail_level, expected_calls
):
    worker, inputs, _, completed, errors, delivered = session()
    worker.feed(pcm(5000, 0.3))
    worker.feed(pcm(0, 0.65))
    assert delivered.wait(1)
    worker.feed(pcm(tail_level, 0.1))
    worker.finish()
    join(worker)
    assert len(inputs) == expected_calls
    assert completed == ["Phrase 1." if tail_level == 0 else "Phrase 1. Phrase 2."]
    if tail_level:
        assert inputs[-1] == pcm(tail_level, 0.1)
    assert not errors


def test_release_delivers_one_result_with_drained_final_samples():
    from turbo_whisper.config import Config
    from turbo_whisper.live import LiveRecording

    sent = []
    ready = threading.Event()

    def transcribe(data, **kwargs):
        sent.append(unpack(data))
        ready.set()
        return str(len(sent))

    client = Mock(transcribe_sync=transcribe)
    client.live_backend.return_value = client
    recording = LiveRecording(client, Config())
    first, pause, tail = pcm(5000, 0.3), pcm(0, 0.65), pcm(3000, 0.2)
    recording.feed(first)
    recording.feed(pause)
    assert ready.wait(2)
    assert recording.text == ""
    wav = recording.worker._wav(first + pause + tail)
    assert recording.result(wav) == "1 2"
    assert b"".join(sent) == first + pause + tail


@pytest.mark.parametrize(
    "language,code,phrases,expected",
    [
        ("JA", "ja", ["今日は", "晴れです。"], "今日は晴れです。"),
        ("zh-CN", "zh", ["今天", "晴天。"], "今天晴天。"),
        ("yue_HK", "yue", ["你好", "世界"], "你好世界"),
        ("th", "th", ["สวัสดี", "ครับ"], "สวัสดีครับ"),
        ("en", "en", ["Hello", "again."], "Hello again."),
    ],
)
@pytest.mark.parametrize("configured", [True, False])
def test_join_paused_phrases(language, code, phrases, expected, configured):
    from types import SimpleNamespace

    from turbo_whisper.api import WhisperClient
    from turbo_whisper.config import Config, Options
    from turbo_whisper.live import LiveRecording

    config = Config(
        language=language if configured else "", options=Options(transcription_backend="local")
    )
    client = WhisperClient(config)
    backend = client.live_backend()
    backend._load_model = Mock()
    backend._model = Mock()
    backend._model.transcribe.side_effect = [
        ([SimpleNamespace(text=text)], SimpleNamespace(language=code)) for text in phrases
    ]
    first = threading.Event()
    recording = LiveRecording(client, config)
    recording.worker.on_phrase = lambda text: first.set()
    speech, pause = pcm(5000, 0.3), pcm(0, 0.65)
    recording.feed(speech)
    recording.feed(pause)
    assert first.wait(2)
    assert recording.result(recording.worker._wav(speech + pause + speech)) == expected
    assert backend._model.transcribe.call_args.kwargs["language"] == (code if configured else None)


def test_cancel_discards_already_recognized_text():
    worker, _, _, completed, errors, ready = session()
    worker.feed(pcm(5000, 0.3))
    worker.feed(pcm(0, 0.65))
    assert ready.wait(2)
    worker.cancel()
    join(worker)
    assert not worker._text and not worker._pending
    assert completed == errors == []


def test_failed_model_stops_buffering():
    worker, _, _, _, errors, _ = session(lambda audio: 1 / 0)
    worker.feed(pcm(5000, 0.3))
    worker.feed(pcm(0, 0.65))
    join(worker)
    worker.feed(pcm(5000, 1))
    assert errors and not worker._pending


@pytest.mark.parametrize("stage", ["prepare", "transcribe"])
def test_cancelled_native_work_cannot_block_next_clip(monkeypatch, stage):
    from turbo_whisper.api import WhisperAPIError, WhisperClient
    from turbo_whisper.config import Config, Options
    from turbo_whisper.live import LiveRecording

    config = Config(options=Options(transcription_backend="local"))
    client = WhisperClient(config)
    entered, release = threading.Event(), threading.Event()

    def blocked(*args, **kwargs):
        entered.set()
        release.wait(5)
        return "cancelled"

    def backend(*args):
        model = Mock()
        model.transcribe_sync.return_value = "fresh"
        return model

    factory = Mock(side_effect=backend)
    monkeypatch.setattr("turbo_whisper.local.LocalWhisperClient", factory)
    speech, pause = pcm(5000, 0.3), pcm(0, 0.65)
    workers = []
    try:
        for i in range(2):
            entered.clear()
            clip = LiveRecording(client, config)
            workers.append(clip.worker)
            model = client._local_client
            if stage == "prepare":
                model.prepare.side_effect = blocked
            else:
                model.transcribe_sync.side_effect = blocked
            clip.feed(speech)
            clip.feed(pause)
            assert entered.wait(1)
            clip.cancel()
            if i == 0:
                fresh = LiveRecording(client, config)
                fresh.feed(speech)
                fresh.worker.finish()
                join(fresh.worker)
                assert fresh.text == "fresh" and not release.is_set()
        with pytest.raises(WhisperAPIError, match="still cancelling"):
            LiveRecording(client, config)
        assert factory.call_count == 2
    finally:
        release.set()
        for worker in workers:
            join(worker)
            assert not worker._text
    retry = LiveRecording(client, config)
    retry.cancel()
    join(retry.worker)
    client._local_client.prepare.assert_not_called()
