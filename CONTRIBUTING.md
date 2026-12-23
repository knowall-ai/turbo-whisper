# Contributing to Turbo Whisper

Thanks for helping make Turbo Whisper better. Pull requests from the community are very welcome, and this page explains what a PR needs so it can be reviewed and merged quickly.

## Before you start

- Open or find an issue first for anything beyond a small fix, so we can agree on the approach.
- One change per PR. Keep unrelated refactors, formatting sweeps and lockfile churn out of feature/fix PRs.
- Base your branch on the current `main` and keep it rebased if `main` moves.

## Development setup

```bash
git clone https://github.com/knowall-ai/turbo-whisper.git
cd turbo-whisper
uv sync --extra dev --extra linux   # dev = pytest/black/ruff, linux = evdev typing backend
# or: python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev,linux]"
uv run turbo-whisper # run the app
```

See `CLAUDE.md` for the module layout, how to kill stray instances, and the `sg input -c` wrapper needed for `/dev/uinput` typing on Linux.

## Coding standards

- Python 3.10+, formatted with `black src/` and linted with `ruff check src/`.
- Platform-specific code goes behind the existing backend pattern (see `hotkey.py` and `typer.py`): try the best backend for the platform, fall back gracefully, and never leave the user with *no* hotkey or *no* typing path.
- New config keys get a default in `config.py`, an entry in `config.example.json`, and a line in the JSON example under the README's **Configuration** section.
- Keep the docs in `docs/` current: `TROUBLESHOOTING.adoc` for user-facing fixes, `SOLUTION_DESIGN.adoc` when cross-platform behaviour changes.

## What every PR must include

1. **A clear description**: what changed, why, and which issue it fixes (`Fixes #NN`).
2. **Test evidence from a real run**: state which platform/session you tested on (e.g. *Ubuntu 24.04, KDE, X11*) and what you did. `py_compile` alone is not a test.
3. **Screenshots or a short recording** for anything a user can see or feel: the orb window, status text, typed output landing in an app, tray notifications. A before/after pair is ideal for bug fixes. Small screenshots committed under `docs/screenshots/` on your branch and referenced with a `raw.githubusercontent.com` URL render inline and travel with the PR.
4. **Backwards compatibility**: existing configs must keep loading and default behaviour must not change unless the PR says so.
5. **Cross-platform sanity**: if you can only test one platform, say so, and make sure other platforms are unaffected (guard with `platform.system()` / session checks).

## Review process

- Copilot and CodeRabbit review every PR automatically. Please address or reply to their comments; the maintainer reads them too.
- A maintainer will test the change locally and may push screenshots or small fixes to your branch (leave *Allow edits from maintainers* enabled).
- Once approved the PR is squash-merged. Version bumps and packaging (AUR, PPA) are handled by the maintainer.

## Reporting security issues

Please do not open public issues for vulnerabilities. See [SECURITY.md](SECURITY.md).

## Continuous integration

For a reviewable PR, write a descriptive title, explain the change, add a
**Test plan for QA** section and include a screenshot or recording. For a
change without visual evidence, include a sentence beginning with
`No visible change because ` explaining why. The PR template includes these
sections. Draft and bot PRs still run the code checks.

The `ci-ok` check combines workflow lint, Gitleaks, packaging, Ruff, Black
and tests of the built wheel. Linux runs Python 3.10, 3.12 and 3.14 plus
isolated X11 tests. Windows and macOS use Python 3.12. Failure reports and
tested distributions are available from the Actions run for seven days.

To check on Linux with PortAudio headers installed, run the following.

```bash
uv sync --locked --python 3.14 --extra dev --extra linux
uv run --no-sync ruff check src tests tools
uv run --no-sync black --check src tests tools
QT_QPA_PLATFORM=offscreen uv run --no-sync python -m pytest -q
TURBO_WHISPER_TEST_X11=1 xvfb-run -a uv run --no-sync python -m pytest -q tests/test_x11_integration.py
uv build --python 3.14
uv run --no-sync python tools/check_distributions.py
```

For a release, first merge the version bump to main. Push a matching
`vX.Y.Z` tag on that history. The tag reruns CI, verifies the version and
stages a draft GitHub release containing the tested wheel, source distribution
and SHA256SUMS. Review the release notes, checksums and build attestations
before manually publishing the draft. This workflow does not publish to PyPI,
AUR or a PPA.

### Synthetic dictation

The Linux Python 3.14 job feeds the bundled synthetic “Testing one, two,
three” recording through the recorder, Qt signals and real CPU inference.
Batch and live dictation must deliver the expected words once after release.
Cancelling after a pause must discard the recognized phrase. The test uses
a temporary profile and replaces the microphone, typing and tray interfaces.
It needs no audio hardware, desktop session, API key or user recordings.

To run this check in a development environment with the Linux dependencies
above, use a fresh directory for the model. The setup downloads about 75 MiB
from a pinned revision of Systran/faster-whisper-tiny.en and verifies SHA-256
checksums. Inference uses only local files.

```bash
uv sync --locked --extra dev --extra linux --python 3.14
uv pip install --only-binary :all: -r requirements-local.txt
export TURBO_WHISPER_TEST_MODEL="$(mktemp -d)/tiny.en"
bash tools/fetch_test_model.sh "$TURBO_WHISPER_TEST_MODEL"
QT_QPA_PLATFORM=offscreen HF_HUB_OFFLINE=1 uv run --no-sync python -m pytest -q tests/speech
```

Without `TURBO_WHISPER_TEST_MODEL`, ordinary unit runs skip these tests.

### Short performance check

With the same model and dependencies, start a fresh test process on Linux.

```bash
QT_QPA_PLATFORM=offscreen HF_HUB_OFFLINE=1 uv run --no-sync python -m pytest -qs tests/speech/test_performance.py
```

The check plays the bundled phrase three times at recording speed. The first
batch includes model loading. The second batch and live run must reuse that
model. CI publishes the results in the Actions job summary.

| Measurement | CI limit |
| --- | ---: |
| First audio block above −50 dBFS to first responsive offscreen orb paint | 250 ms |
| Cold batch release to delivery | 15 s |
| Warm batch or live release to delivery | 7 s |
| Peak resident memory of the Python process across all three clips | 1,536 MiB |

These broad limits catch stalls and large regressions on shared Linux runners.
Delivery ends at the typing boundary. The timing excludes desktop input and
display hardware. The memory reading includes Qt, pytest and native libraries,
and is a high-water mark for the whole process. Compare runs on similar CPUs.
