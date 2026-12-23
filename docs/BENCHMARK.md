# Compare latency and accuracy

Run this command from a source checkout. Pass the path to a local
**faster-whisper CTranslate2 model directory** containing `model.bin` and
`tokenizer.json`. A whisper.cpp GGML file or a model name will not work.
The benchmark does not download weights. See [offline setup](OFFLINE.md).

```sh
uv run --with-requirements requirements-local.txt python -m tools.benchmark_dictation --model /path/to/model
```

The benchmark from Cameron Weller uses the bundled synthetic phrase. Live mode
feeds audio in real time. Batch mode hands the whole WAV to the engine at release.
Each mode uses a new client for its first run and reuses it on subsequent runs.
Compare warm runs on the same host. The cold batch timing includes model
loading, while live mode can load the model during speech.
The numbers exclude keyboard and UI delays. No microphone, desktop input or
user configuration is involved. For longer synthetic cases install espeak-ng
and ffmpeg and add `--case continuous` or `--case minute`.
