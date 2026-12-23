import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from turbo_whisper.api import WhisperAPIError, WhisperClient
from turbo_whisper.config import Config, Options


@pytest.fixture
def engine(monkeypatch, tmp_path):
    (tmp_path / "tokenizer.json").touch()
    monkeypatch.chdir(tmp_path)
    model = Mock()
    model.transcribe.side_effect = lambda *args, **kwargs: (
        iter([SimpleNamespace(text=" Hello,"), SimpleNamespace(text=" world. ")]),
        None,
    )
    factory = Mock(return_value=model)
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=factory))
    return factory, model


@pytest.mark.parametrize("asynchronous", [False, True])
def test_local_transcription_never_uses_http(monkeypatch, engine, asynchronous):
    http = Mock(side_effect=AssertionError("Local audio must not be uploaded"))
    monkeypatch.setattr(httpx, "Client", http)
    monkeypatch.setattr(httpx, "AsyncClient", http)
    client = WhisperClient(Config(options=Options(transcription_backend="local", local_model=".")))
    text = (
        asyncio.run(client.transcribe(b"wav-data"))
        if asynchronous
        else client.transcribe_sync(b"wav-data")
    )
    assert text == "Hello, world."
    factory, model = engine
    factory.assert_called_once_with(
        str(Path.cwd()), device="cpu", compute_type="int8", local_files_only=True
    )
    args, kwargs = model.transcribe.call_args
    assert args[0].read() == b"wav-data"
    assert kwargs == {"language": "en", "beam_size": 5, "vad_filter": True}
    http.assert_not_called()


def test_preserve_decoded_spacing_without_inserting_spaces(engine):
    _, model = engine
    model.transcribe.side_effect = lambda *a, **kw: (
        iter([SimpleNamespace(text="今日は"), SimpleNamespace(text="晴れです。")]),
        None,
    )
    client = WhisperClient(Config(options=Options(transcription_backend="local", local_model=".")))
    assert client.transcribe_sync(b"wav-data") == "今日は晴れです。"


def test_model_load_failure_does_not_fall_back_and_can_retry(engine):
    factory, model = engine
    factory.side_effect = [RuntimeError("private details"), model]
    client = WhisperClient(Config(options=Options(transcription_backend="local", local_model=".")))
    with pytest.raises(WhisperAPIError, match="Could not load the local model") as error:
        client.transcribe_sync(b"wav")
    assert "private details" not in str(error.value)
    assert client.transcribe_sync(b"wav") == "Hello, world."


def test_lazy_inference_failure_is_handled(engine):
    _, model = engine

    def segments():
        raise RuntimeError("private inference error")
        yield

    model.transcribe.return_value = segments(), None
    model.transcribe.side_effect = None
    with pytest.raises(WhisperAPIError, match="Local transcription failed"):
        WhisperClient(
            Config(options=Options(transcription_backend="local", local_model="."))
        ).transcribe_sync(b"wav")


def test_silence_returns_empty_text(engine):
    _, model = engine
    model.transcribe.side_effect = lambda *args, **kwargs: (iter([]), None)
    assert (
        WhisperClient(
            Config(options=Options(transcription_backend="local", local_model="."))
        ).transcribe_sync(b"wav")
        == ""
    )


@pytest.mark.parametrize(
    "options",
    [
        '{"transcription_backend":"typo"}',
        '{"transcription-backend":"local","local_model":"./example"}',
        '{"transcription-backend":"whisper_cpp"}',
        '{"local_model":"./example"}',
        '{"whisper_cpp_model":"model.bin"}',
        "[",
        "null",
    ],
)
def test_invalid_backend_cannot_silently_upload_audio(tmp_path, monkeypatch, options):
    (tmp_path / "options.json").write_text(options)
    monkeypatch.setattr(Config, "get_config_path", lambda: tmp_path / "config.json")
    http = Mock(side_effect=AssertionError("Unexpected network access"))
    monkeypatch.setattr(httpx, "Client", http)
    with pytest.raises(WhisperAPIError, match="No audio sent"):
        WhisperClient(Config.load()).transcribe_sync(b"wav")
    http.assert_not_called()


def test_model_is_cached_and_reloads_when_settings_change(engine):
    from dataclasses import replace

    factory, _ = engine
    config = Config(options=Options(transcription_backend="local", local_model="."))
    client = WhisperClient(config)
    for _ in range(2):
        assert client.transcribe_sync(b"wav") == "Hello, world."
    factory.assert_called_once()
    config.options = replace(config.options, local_compute_type="float32")
    client.transcribe_sync(b"wav")
    assert factory.call_count == 2


def test_concurrent_requests_share_one_model(engine):
    from concurrent.futures import ThreadPoolExecutor

    factory, _ = engine
    config = Config(options=Options(transcription_backend="local", local_model="."))
    client = WhisperClient(config)
    with ThreadPoolExecutor(4) as executor:
        assert list(executor.map(client.transcribe_sync, [b"wav"] * 4)) == ["Hello, world."] * 4
    factory.assert_called_once()
