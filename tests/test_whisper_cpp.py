import asyncio
import io
import json
import os
import subprocess
import wave
from dataclasses import replace
from unittest.mock import Mock

import httpx
import pytest

from turbo_whisper.api import WhisperAPIError, WhisperClient
from turbo_whisper.config import Config, Options


def wav(rate=16000, channels=1, empty=False):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(channels)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b"" if empty else b"\x00\x00" * rate * channels)
    return output.getvalue()


@pytest.fixture
def cpp(monkeypatch, tmp_path):
    from turbo_whisper import whisper_cpp

    model = tmp_path / "model with spaces.bin"
    model.write_bytes(b"synthetic model")
    config = Config(
        options=Options(
            transcription_backend="whisper_cpp",
            whisper_cpp_model=str(model),
            whisper_cpp_use_gpu=True,
            whisper_cpp_require_gpu=True,
        )
    )
    monkeypatch.setattr(whisper_cpp.shutil, "which", lambda value: "/synthetic/whisper-cli")

    def run(command, **kwargs):
        assert command[command.index("-f") + 1] == "-"
        assert command[command.index("-of") + 1] == "-"
        assert kwargs["input"] == wav()
        assert kwargs["timeout"] == 120
        output = {"transcription": [{"text": " Hello,"}, {"text": " world. "}]}
        return subprocess.CompletedProcess(
            command,
            0,
            json.dumps(output).encode(),
            b"whisper_backend_init_gpu: using Vulkan0 backend\n",
        )

    runner = Mock(side_effect=run)
    monkeypatch.setattr(whisper_cpp.subprocess, "run", runner)
    http = Mock(side_effect=AssertionError("whisper.cpp audio must not be uploaded"))
    monkeypatch.setattr(httpx, "Client", http)
    monkeypatch.setattr(httpx, "AsyncClient", http)
    return config, runner


@pytest.mark.parametrize("asynchronous", [False, True])
def test_cpp_transcription_uses_pipes_only(cpp, asynchronous):
    config, runner = cpp
    client = WhisperClient(config)
    text = asyncio.run(client.transcribe(wav())) if asynchronous else client.transcribe_sync(wav())
    assert text == "Hello, world."
    command = runner.call_args.args[0]
    assert command[command.index("-m") + 1] == config.options.whisper_cpp_model
    assert command[command.index("-dev") + 1] == "0"
    assert "-ng" not in command
    assert "shell" not in runner.call_args.kwargs
    assert command[command.index("-f") + 1] == "-"


def test_cpp_requires_actual_gpu_initialization(cpp):
    config, runner = cpp
    runner.side_effect = None
    runner.return_value = subprocess.CompletedProcess([], 0, b"", b"VULKAN = 1; no GPU found")
    with pytest.raises(WhisperAPIError, match="CPU fallback was rejected"):
        WhisperClient(config).transcribe_sync(wav())


def test_cpp_cpu_fallback_can_be_explicitly_allowed(cpp):
    config, runner = cpp
    config.options = replace(config.options, whisper_cpp_require_gpu=False)
    original = runner.side_effect

    def cpu(command, **kwargs):
        result = original(command, **kwargs)
        result.stderr = b"whisper_backend_init_gpu: no GPU found"
        return result

    runner.side_effect = cpu
    assert WhisperClient(config).transcribe_sync(wav()) == "Hello, world."


def test_cpu_mode_disables_gpu_and_needs_no_gpu_initialization(cpp):
    config, runner = cpp
    config.options = replace(config.options, whisper_cpp_use_gpu=False)
    config.options = replace(config.options, whisper_cpp_require_gpu=False)
    original = runner.side_effect

    def cpu(command, **kwargs):
        result = original(command, **kwargs)
        result.stderr = b"CPU backend initialized"
        return result

    runner.side_effect = cpu
    assert WhisperClient(config).transcribe_sync(wav()) == "Hello, world."
    assert "-ng" in runner.call_args.args[0]
    assert "-dev" not in runner.call_args.args[0]


def test_inconsistent_gpu_requirement_is_rejected_before_starting(cpp):
    config, runner = cpp
    config.options = replace(config.options, whisper_cpp_use_gpu=False)
    with pytest.raises(WhisperAPIError, match="Enable GPU acceleration"):
        WhisperClient(config).transcribe_sync(wav())
    runner.assert_not_called()


def test_cpp_timeout_never_writes_a_wav(cpp):
    config, runner = cpp
    runner.side_effect = subprocess.TimeoutExpired("whisper-cli", 120)
    with pytest.raises(WhisperAPIError, match="timed out"):
        WhisperClient(config).transcribe_sync(wav())
    command = runner.call_args.args[0]
    assert command[command.index("-f") + 1] == "-"


@pytest.mark.parametrize("body", ["invalid", "[]", "{}", '{"transcription": [1]}'])
def test_cpp_malformed_output_is_handled(cpp, body):
    config, runner = cpp
    original = runner.side_effect

    def malformed(command, **kwargs):
        result = original(command, **kwargs)
        result.stdout = body.encode()
        return result

    runner.side_effect = malformed
    with pytest.raises(WhisperAPIError, match="unreadable"):
        WhisperClient(config).transcribe_sync(wav())


def test_cpp_process_failure_does_not_echo_private_output(cpp):
    config, runner = cpp
    runner.side_effect = None
    runner.return_value = subprocess.CompletedProcess(
        [],
        1,
        b"private transcript",
        b"whisper_backend_init_gpu: using Vulkan0 backend\nprivate log",
    )
    with pytest.raises(WhisperAPIError, match="whisper.cpp failed") as error:
        WhisperClient(config).transcribe_sync(wav())
    assert "private" not in str(error.value)


@pytest.mark.parametrize(
    "value", [b"", b"RIFF-truncated", wav(48000), wav(channels=2), wav(empty=True)]
)
def test_cpp_invalid_audio_never_starts_process(cpp, value):
    config, runner = cpp
    with pytest.raises(WhisperAPIError):
        WhisperClient(config).transcribe_sync(value)
    runner.assert_not_called()


def test_cpp_missing_binary_is_actionable(cpp, monkeypatch):
    config, runner = cpp
    monkeypatch.setattr("turbo_whisper.whisper_cpp.shutil.which", lambda value: None)
    with pytest.raises(WhisperAPIError, match="not found"):
        WhisperClient(config).transcribe_sync(wav())
    runner.assert_not_called()


def test_cpp_missing_model_never_starts_process(cpp):
    config, runner = cpp
    config.options = replace(config.options, whisper_cpp_model="")
    with pytest.raises(WhisperAPIError, match="existing whisper.cpp"):
        WhisperClient(config).transcribe_sync(wav())
    runner.assert_not_called()


def test_cpp_auto_language_and_device_setting(cpp):
    config, runner = cpp
    config.language = ""
    config.options = replace(config.options, whisper_cpp_device=2)
    assert WhisperClient(config).transcribe_sync(wav()) == "Hello, world."
    command = runner.call_args.args[0]
    assert command[command.index("-dev") + 1] == "2"
    assert command[command.index("-l") + 1] == "auto"


@pytest.mark.skipif(os.name == "nt", reason="Synthetic executable uses a POSIX shebang")
def test_native_cli_pipe_contract(tmp_path):
    """Exercise subprocess pipe I/O with a synthetic engine, without GPU or weights."""
    executable = tmp_path / "fake-whisper-cli"
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        'assert args[args.index("-f") + 1] == args[args.index("-of") + 1] == "-"\n'
        'assert sys.stdin.buffer.read().startswith(b"RIFF")\n'
        'print(json.dumps({"transcription": [{"text": "A native process result."}]}))\n'
        'print("whisper_backend_init_gpu: using Vulkan0 backend", file=sys.stderr)\n'
    )
    executable.chmod(0o700)
    model = tmp_path / "model file.bin"
    model.write_bytes(b"synthetic weights")
    config = Config(
        options=Options(
            transcription_backend="whisper_cpp",
            whisper_cpp_binary=str(executable),
            whisper_cpp_model=str(model),
        )
    )
    assert WhisperClient(config).transcribe_sync(wav()) == "A native process result."


def test_reject_failed_gpu_after_attempt(cpp):
    config, runner = cpp
    runner.side_effect = None
    runner.return_value = subprocess.CompletedProcess(
        [],
        0,
        b"",
        b"whisper_backend_init_gpu: using Vulkan0 backend\n"
        b"whisper_backend_init_gpu: failed to initialize Vulkan0 backend",
    )
    with pytest.raises(WhisperAPIError, match="CPU fallback was rejected"):
        WhisperClient(config).transcribe_sync(wav())


@pytest.mark.skipif(
    not os.environ.get("TURBO_WHISPER_CPP_MODEL"),
    reason="Requires native whisper-cli and a local tiny English GGML model",
)
def test_installed_cli_uses_pipes_without_creating_files(tmp_path, monkeypatch):
    from importlib.resources import files

    config = Config(
        options=Options(
            transcription_backend="whisper_cpp",
            whisper_cpp_model=os.environ["TURBO_WHISPER_CPP_MODEL"],
            whisper_cpp_binary=os.environ.get("TURBO_WHISPER_CPP_BINARY", "whisper-cli"),
        )
    )
    sample = files("turbo_whisper").joinpath("test-phrase.wav").read_bytes()
    monkeypatch.chdir(tmp_path)
    text = WhisperClient(config).transcribe_sync(sample)
    assert "test" in text.casefold()
    assert not list(tmp_path.iterdir())
