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
  - **Windows:** available today. The engine is a Rust twin of
    the Blood engine — same job contract, same parity gate —
    built from the sources in `engine-rs/`; the Windows build
    compiles it and ships it inside the executable, so the
    `.msi` installer is the full sandwich. It serves the same
    runs as on Linux and macOS: processing without translation
    for `.srt`, `.vtt` and `.txt` files; translation runs and
    `.ass` files still go through the Python path.

## 1. Prerequisites

Common to both routes, all systems:

- `git`
- Python **3.14 or higher**
- [`uv`](https://docs.astral.sh/uv/) — the project's only Python
  toolchain (there is no pip / `requirements.txt` flow)
- FFmpeg on `PATH` if you want video burn-in from a source install
  (CI builds bundle a pinned static FFmpeg; see the README note)

Route B adds:

- On Linux and macOS: the **Blood 0.0.25** toolchain (installed
  in step 4) and a C toolchain with Clang **16 or newer**
  (Linux: your distro's `clang` package or
  [apt.llvm.org](https://apt.llvm.org); macOS: the Xcode
  Command Line Tools)
- On Windows: the **Rust** toolchain via
  [rustup](https://rustup.rs) (used in step 4)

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

## 4. Route B only: build the native engine

Install the pinned Blood toolchain:

```bash
curl -fsSL https://blood-lang.org/install.sh | sh -s -- --version 0.0.25
```

Then build the engine from the vendored sources:

```bash
uv run python tools/build_engine.py
```

The script locks the engine's package dependencies, runs the
engine's own test suite, builds the release binaries and places
them at `assets/engine/srt4u-engine` and
`assets/engine/srt4u-tools` — the locations the application looks
for and the PyInstaller data list already ships. To run a
different engine binary (for example a locally built Rust twin),
point the `SRT4U_ENGINE` environment variable at it; the tools
binary has the analogous `SRT4U_TOOLS` variable.

`srt4u-tools` is the companion binary: one subcommand per migrated
utility (`retime`, `extract`, `merge`, `split`, `edit` and `repair` today), each with its
Python implementation kept as the reference and the fallback,
under the same parity discipline as the engine. There is no Windows build of it: Blood publishes no
Windows toolchain and the tools binary has no Rust twin, so on
Windows those utilities are computed by the Python implementation
— the same results, by the parity gate.

**Windows:** build the Rust twin instead, with the Rust
toolchain:

```bash
uv run python tools/build_engine_rs.py
```

The script runs the twin's test suite, builds the release
binary and places it at `assets/engine/srt4u-engine.exe` —
the same location the application looks for and the
PyInstaller data list already ships, exactly as on the other
platforms.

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
| Windows | `.msi` (sandwich) · `.exe` (Pure Python route) | `.exe` — the Pure Python artifact. The sandwich `.msi` (the executable with the Rust twin inside) is already produced by CI from `main` and ships with the next release; v1.1.2 predates it |
| Linux | `.deb` (Debian/Ubuntu) · `.rpm` (Fedora) · `.AppImage` (universal) | `.AppImage` + `.tar.gz`; `.deb` / `.rpm` not yet published |
| Arch Linux | No binary — Arch builds from this recipe | — |

The target map is a goal, not a claim: an artifact counts as
available only when a release actually publishes it.
