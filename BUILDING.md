# Building SRT4U — The One Recipe

This file is the single build recipe for SRT4U, in the spirit of an
Arch PKGBUILD: one prepared recipe that builds **either run route**
on **any operating system**. Where a step differs per system, the
variants sit inside the same numbered step — there are no separate
per-OS guides.

| | |
|---|---|
| **Builds** | SRT4U from source — Pure Python route or Compiled route |
| **Platforms** | Linux · macOS · Windows |
| **Version sources** | App: `pyproject.toml` · Engine toolchain: Blood 0.0.25 (pinned by `engine/core/package.lock`) |
| **Result** | A runnable checkout; packaging into release artifacts is done by CI (`.github/workflows/build.yml`) |

## 0. Choose a route

- **Route A — Pure Python.** Everything runs through Python; nothing
  is compiled. Needs only Python 3.14+ and `uv`.
- **Route B — Compiled (the "sandwich").** The same Python interface,
  with the subtitle core (parsing, cleaning, QA, analytics) executed
  by a compiled native engine. Results are byte-for-byte identical
  to Route A: the engine's admission gate is parity with the Python
  implementation, and if the engine binary is missing the Python
  implementation computes the same output. The engine is an
  optimization, never a requirement.
  - **Linux / macOS:** available today. The engine is written in
    [Blood](https://blood-lang.org); its sources live in `engine/`.
    It currently serves processing runs without translation for
    `.srt`, `.vtt` and `.txt` files; translation runs and `.ass`
    files still go through the Python path.
  - **Windows:** **under development.** A Rust twin of the Blood
    engine — same job contract, same parity gate — is being built
    in a parallel workstream. Until it lands, Windows builds
    Route A and produces identical results.

## 1. Prerequisites

Common to both routes, all systems:

- `git`
- Python **3.14 or higher**
- [`uv`](https://docs.astral.sh/uv/) — the project's only Python
  toolchain (there is no pip / `requirements.txt` flow)
- FFmpeg on `PATH` if you want video burn-in from a source install
  (CI builds bundle a pinned static FFmpeg; see the README note)

Route B adds, on Linux and macOS only:

- The **Blood 0.0.25** toolchain (installed in step 4)
- A C toolchain with Clang **16 or newer** (Linux: your distro's
  `clang` package or [apt.llvm.org](https://apt.llvm.org); macOS:
  the Xcode Command Line Tools)

## 2. Get the sources

```bash
git clone https://github.com/marodriguezd/SRT4U-Subtitle-Processor.git
cd SRT4U-Subtitle-Processor
```

(PowerShell and cmd users run the same two commands.)

## 3. Install the Python side (both routes)

```bash
# Base install: GUI + CLI + analytics/QA/translation/history/pipeline
uv sync

# Optional extras, only if you need them
uv sync --extra api            # local REST API (srt4u serve)
uv sync --extra transcription  # local Whisper transcription
uv sync --extra dev            # test suite and linter, for contributors
```

`uv sync` creates `.venv` from the hashed pins in `uv.lock`. This
step is the whole of Route A — continue at step 5.

## 4. Route B only: build the native engine (Linux / macOS)

Install the pinned Blood toolchain:

```bash
curl -fsSL https://blood-lang.org/install.sh | sh -s -- --version 0.0.25
```

Then build the engine from the vendored sources:

```bash
uv run python tools/build_engine.py
```

The script locks the engine's package dependencies, runs the
engine's own test suite, builds the release binary and places it
at `assets/engine/srt4u-engine` — the location the application
looks for and the PyInstaller data list already ships. To run a
different engine binary (for example a locally built Rust twin),
point the `SRT4U_ENGINE` environment variable at it.

**Windows:** skip this step for now — see the Route B note in
step 0. The application detects the missing binary and uses the
Python implementation.

## 5. Run

```bash
uv run python main.py                                    # desktop app
uv run python -m application.cli process input.srt --clean   # headless CLI
```

## 6. Verify the build

```bash
# Built-in smoke test (resources, FFmpeg, visible window)
uv run python main.py --smoke-test

# Deterministic test suite: no network, keys or Whisper models needed
uv run --extra dev pytest tests/ -m "not network"
```

Two checks worth knowing about:

- The suite includes engine-parity tests that compare the compiled
  engine against the Python implementation byte for byte. They run
  when an engine binary is present and **skip** when it is not, so
  both routes pass the same suite.
- Contributors run the full gate before opening a pull request —
  the exact command CI runs:

```bash
uv run python tools/gauntlet.py
```

## 7. Release artifacts: today vs. the target map

Packaging is produced by CI from this same recipe. The pattern's
**target map** for compiled releases is the sandwich by default:

| Platform | Target artifact | Published today (v1.1.2) |
|---|---|---|
| macOS | `.dmg` (sandwich) | `.dmg` — matches |
| Windows | `.msi` (sandwich) · `.exe` (Pure Python route) | `.exe` — the Pure Python artifact; the sandwich `.msi` arrives with the Rust twin |
| Linux | `.deb` (Debian/Ubuntu) · `.rpm` (Fedora) · `.AppImage` (universal) | `.AppImage` + `.tar.gz`; `.deb` / `.rpm` not yet published |
| Arch Linux | No binary — Arch builds from this recipe | — |

The target map is a goal, not a claim: an artifact counts as
available only when a release actually publishes it.
