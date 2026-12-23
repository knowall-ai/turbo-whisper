# Offline dictation

Cameron Weller contributed both engines in [#41](https://github.com/knowall-ai/turbo-whisper/pull/41).
Add one example to `options.json` beside `config.json` and restart.

## faster-whisper

Install uv and clone the repository. From the checkout root, run
`uv run --with-requirements requirements-local.txt turbo-whisper`.
Supply an existing CTranslate2 model directory including tokenizer.json and model.bin.
The default device is CPU with int8 computation.

```json
{"transcription_backend": "local", "local_model": "/path/to/faster-whisper-tiny.en"}
```

## whisper.cpp

Use whisper-cli v1.9.6 or newer with your existing GGML model. GPU mode
requires a build supporting `--device`. CPU mode omits the device flag.
Turbo Whisper pipes mono 16 kHz PCM audio to the CLI and reads the JSON
response directly. The adapter creates no temporary WAV or transcript files. CPU is the default.
Set `whisper_cpp_use_gpu` and `whisper_cpp_require_gpu` to true to require GPU initialization.

```json
{"transcription_backend": "whisper_cpp", "whisper_cpp_model": "/path/to/ggml-base.en.bin"}
```

To verify a local whisper.cpp installation, set `TURBO_WHISPER_CPP_MODEL`
to the absolute path of the tiny English GGML file. Optionally point
`TURBO_WHISPER_CPP_BINARY` at the CLI. Run
`python -m pytest -q tests/test_whisper_cpp.py -k installed_cli` in the
development environment to transcribe the bundled sample through pipes.

Use the exact option names shown above. Unknown keys in `options.json` or
local engine settings without an explicit `transcription_backend` stop
transcription until corrected. Existing API profiles without local settings
can still omit the backend.

Click **Test** to transcribe the sample with the selected backend.
Local errors never retry on the remote API. Loading a local backend creates
an empty `offline-only` file beside `options.json`. Keep that file with your
profile. If the options disappear, transcription stops until you restore them
or explicitly select the API. The marker contains no speech or credentials.
For a managed read-only profile, create this empty file before locking the
directory. Transcription stops if Turbo Whisper cannot establish this safeguard.

To resume remote transcription, verify the endpoint first and set
`transcription_backend` to `api` in options.json. Turbo Whisper must be able to
remove the empty marker. A non-empty file or an undeletable marker blocks uploads.
If an older fork stored a local `transcription_backend`
in config.json, remove that legacy field too. Restart after editing.
An older release may ignore offline settings and send audio to the saved endpoint.
Review the saved endpoint before downgrading an offline-only installation.

## Model lifetime

After the first dictation, faster-whisper stays in memory until the app exits
or the model settings change. Concurrent requests share a lock. Test uses
a separate temporary client so a draft cannot change a running dictation.
The whisper.cpp CLI still exits after each recording.

## Transcribe during pauses

Set `"live_transcription": true` together with `"transcription_backend": "local"`
in options.json and restart. After about 600 ms of quiet, faster-whisper can
start transcribing the preceding phrase. In hold mode, release the key to
enter one combined transcript or press Esc while holding to discard it.
In Start / stop mode, use the shortcut again to finish or select **Cancel
Recording** from the tray to discard the clip. Both cancellation methods
discard previously recognized phrases. Live mode never sends audio to an API.

A native call may finish in the background after cancellation. A new recording
can load a replacement model. If two cancelled calls are still running, wait
for one to finish before recording again. Before downgrading to a build without
live mode, remove the `live_transcription` key and keep the explicit local
backend in `options.json`.

## Start another clip immediately

Add `"rapid_recordings": true` to options.json and restart. This works with
the API and offline engines. Up to 20 results can be pending. Results are
processed in recording order. Once two recordings overlap, retrieve the
whole batch from Recent Clips. Identical results stay separate. A batch cannot
exceed `history_max`, so set it to at least 2 for overlapping recordings.
If saving fails with history enabled, copy any **Unsaved** entries before
quitting. They are held only in memory. A zero history limit disables both
overlap and the unsaved list. Failed deletions of older WAV files are retried
at startup and after successful saves. Automatic typing and clipboard changes resume
with the first recording after the batch finishes. Wait for all results before
quitting. Pending recordings are held in memory and discarded on quit.
