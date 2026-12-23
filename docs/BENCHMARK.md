# Compare latency and accuracy

From a source checkout run the following command with a local model.

```sh
uv run --with-requirements requirements-local.txt python -m tools.benchmark_dictation --model /path/to/model
```

The benchmark from Cameron Weller uses the bundled synthetic phrase. Live mode
feeds audio in real time. Batch mode hands the whole WAV to the engine at release.
Each mode uses a new client for its first run and reuses it on subsequent runs.
Compare release-to-text milliseconds and word error rates on the same host.
The numbers exclude keyboard and UI delays. No microphone, desktop input or
user configuration is involved. For longer synthetic cases install espeak-ng
and ffmpeg and add `--case continuous` or `--case minute`.
