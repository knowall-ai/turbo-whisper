# Offline dictation

Cameron Weller contributed both engines in [#41](https://github.com/knowall-ai/turbo-whisper/pull/41).
Add one example to `options.json` beside `config.json` and restart.

## faster-whisper

Run `uv run --with-requirements requirements-local.txt turbo-whisper`.
Supply an existing CTranslate2 model directory including tokenizer.json and model.bin.
The default device is CPU with int8 computation.

```json
{"transcription_backend": "local", "local_model": "/path/to/faster-whisper-tiny.en"}
```

## whisper.cpp

Install whisper-cli and supply your existing GGML model. The CLI uses mono
16 kHz PCM and a private temporary directory. CPU is the default.
Set `whisper_cpp_use_gpu` and `whisper_cpp_require_gpu` to true to require GPU initialization.

```json
{"transcription_backend": "whisper_cpp", "whisper_cpp_model": "/path/to/ggml-base.en.bin"}
```

Click **Test** to transcribe the sample with the selected backend.
Local errors never retry on the remote API. Removing options.json or reverting
to a release without these features restores API mode. Review the saved endpoint
before downgrading an offline-only installation.

## Model lifetime

After the first dictation, faster-whisper stays in memory until the app exits
or the model settings change. Concurrent requests share a lock. Test uses
a separate temporary client so a draft cannot change a running dictation.
The whisper.cpp CLI still exits after each recording.

## Transcribe during pauses

Set `"live_transcription": true` together with `"transcription_backend": "local"`
in options.json and restart. After about 600 ms of quiet, faster-whisper can
start transcribing the preceding phrase. The app enters one combined transcript
after release. Esc discards the recording, including phrases already recognized.
This mode requires the in-process model and never sends partial audio to an API.

## Start another clip immediately

Add `"rapid_recordings": true` to options.json and restart. This works with
the API and offline engines. Up to 20 results can be pending. Results are
processed in recording order. Once two recordings overlap, retrieve the
whole batch from Recent Clips. Automatic typing and clipboard changes resume
with the first recording after the batch finishes. Wait for all results before
quitting. Pending recordings are held in memory and discarded on quit.
