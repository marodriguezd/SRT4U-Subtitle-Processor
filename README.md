<div align="center">
  <img src="assets/icon.png" alt="SRT4U logo" height="96" />
</div>

# SRT4U - Subtitle Processor

[![License: GPL-3.0-only](https://img.shields.io/badge/License-GPL--3.0--only-blue.svg)](LICENSE)
[![Python: 3.14+](https://img.shields.io/badge/Python-3.14+-3776AB.svg?logo=python&logoColor=white)](https://python.org)
[![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52.svg?logo=qt&logoColor=white)](https://pypi.org/project/PyQt6/)
![Platforms](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)

**English** | [**Español**](README_ES.md) | [**Deutsch**](README_DE.md) | [**Français**](README_FR.md) | [**Italiano**](README_IT.md) | [**中文**](README_ZH.md)

Desktop app to translate, edit, clean, and convert subtitle files (`.srt`, `.vtt`, `.ass`/`.ssa`, `.txt`) with a real-time synchronized video player and direct video burn-in export.

Current release: **[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)** (Latest). See [RELEASE_NOTES.md](RELEASE_NOTES.md) for details.

![SRT4U Preview](assets/preview_en.png)

![Burn-in dialog](assets/burn_en_light.png)

![Pipeline page](assets/pipeline_en_light.png)

## Two Ways to Run SRT4U

SRT4U is one application with two supported ways to run it. They
differ in what you install and in how the subtitle core (parsing,
cleaning, QA, analytics) is executed — never in the results.

### Route A — Pure Python

Clone the repository and run everything through Python. Nothing
is compiled: `uv sync` and you are done.

- **You get:** the complete application — GUI, CLI, REST API,
  translation, transcription, pipeline — with the subtitle core
  computed by the Python implementation.
- **You need:** Python 3.14+ and `uv`. Nothing else.
- **Good to know:** FFmpeg is only needed for video burn-in
  (and the video utilities); everything else works without it.
  The optional `api` extra is only installed if you need
  the REST API; transcription needs no extra.
- **Best for:** trying SRT4U out, contributing, reading or
  learning from the code, and any setup where compiling is not
  an option.

### Route B — Compiled (the "sandwich")

The same Python interface, with the subtitle core executed by a
compiled native engine for speed. The engine's admission gate is
byte-for-byte parity with the Python implementation, and if the
engine binary is missing the Python implementation computes the
same output — the engine is an optimization, never a requirement.

- **Linux and macOS:** the engine is written in
  [Blood](https://blood-lang.org) and built from the sources in
  `engine/` with a single command (see the recipe). It currently
  serves processing runs without translation for `.srt`, `.vtt`,
  `.ass` and `.txt` files; translation runs still go
  through the Python path.
- **Windows:** the engine is a Rust twin of the Blood engine,
  held to the same contract and parity gate, and built from
  the sources in `engine-rs/` with a single command (see the
  recipe). The Windows build ships it inside the executable,
  so the `.msi` installer is the full sandwich.
- **You need:** everything Route A needs, plus the engine
  toolchain — Blood on Linux and macOS, Rust on Windows
  (pinned version; one install command in the recipe).
- **Best for:** large files and batch work on Linux, macOS
  and Windows today.

### The build recipe

One recipe builds either route on any operating system:
**[BUILDING.md](BUILDING.md)** — prerequisites per route, the
numbered steps, how to build the engine, and how to verify the
result. The [Installation & Running](#installation--running)
section below walks through Route A in detail.

## Features

- Multi-language Interface (i18n):
  - Automatic system language detection on startup via `QLocale`.
  - Live on-the-fly language switching without restarting the app.
  - 6 supported languages: English (`en`), Spanish (`es`), German (`de`), Italian (`it`), French (`fr`), and Simplified Chinese (`zh-CN`).
  - Dual access: Quick switcher in the top bar and persistent selection in the Settings page.
- Video Burn-In (Hardsub Export):
  - Permanently embeds subtitles into video files (`.mp4`, `.mkv`, `.webm`, etc.).
  - Visual customization: Font size, color (White, Yellow, Cyan), and reading boxes (Semitransparent, Solid, or None — a text border with no box).
  - Adaptive resolution rendering: Subtitles scale proportionally to video height (from 480p to 4K and vertical Reels/TikTok).
  - Automatic overlap sanitizer: Prevents overlapping subtitle timecodes from colliding on screen.
  - Real-time progress modal with encoding speed (x), elapsed time, and ETA.
- Interactive Translation Studio:
  - Live side-by-side card editor to review and refine translations line-by-line.
  - Synchronized with the built-in video player (click any subtitle to seek to that video frame).
  - Search and filter cues instantly.
- Translation Engine:
  - Marian (local): opus-mt models with CTranslate2 inference on your own machine; the model for each language pair downloads on first use. No accounts, no API keys, nothing leaves the machine.
- Automated Cleaner: Strips out Telegram channels (`t.me`), URLs, fansub credits, ads, and musical markers (`♪`) while preserving valid dialogue and formatting tags (`<i>`, `<b>`, ASS styles).
- Format Converter: Bi-directional conversion between `.srt`, `.vtt`, `.ass`, and plain text `.txt`.
- Batch Processing: Queue multiple files with per-file progress tracking.
- Subtitle Analytics & deterministic QA: grouped content/timing/quality metrics plus rule-based validation (`analyze`/`qa`, JSON/CSV).
- Translation benchmarks: reproducible provider comparison with JSON/CSV reports and offline analysis notebook.
- Local SQLite history: every execution recorded with aggregate metrics (History page, `history` CLI); no texts, keys, or media stored.
- Local REST API (optional `[api]` extra): `/api/v1` with analyze, QA, translate/process/transcribe/pipeline jobs, history, benchmarks, OpenAPI docs; binds to localhost by default, no authentication.
- Local Cohere transcription: audio/video → subtitles feeding analytics, QA, cleaning, translation, burn-in. The CrispASR runtime and the model are not bundled; they download once, pinned by version and SHA-256, on first use.
- End-to-end media pipeline: `srt4u pipeline` / Pipeline page / `POST /api/v1/pipeline` chaining transcription → cleaning → analytics → QA → optional translation → final QA → export → optional burn-in, with per-stage errors and cooperative cancellation between stages.
- Headless CLI: Process batches, analyze subtitle metrics, and run deterministic QA with JSON/CSV exports without starting PyQt6.
- Parallel Execution: Multi-threaded block translation to speed up large subtitle files.
- Dark / Light Theme: the Verdigris house theme with instant switching between dark and light modes.

## Installation & Running

### Requirements
- Python 3.14 or higher
- [`uv`](https://docs.astral.sh/uv/): the project's only Python toolchain

### Run from Source

```bash
# Clone the repository
git clone https://github.com/marodriguezd/SRT4U-Subtitle-Processor.git
cd SRT4U-Subtitle-Processor

# Install the locked dependencies (creates .venv from uv.lock)
uv sync

# Run the desktop application
uv run python main.py

# Process without opening the UI
uv run python -m application.cli process input.srt --output output.srt --clean
```

### Optional extras

```bash
uv sync --extra api            # local REST API: srt4u serve (/api/v1, OpenAPI; localhost by default, no auth)
uv sync --extra dev            # pytest + ruff for contributors
```

The base install includes the GUI and CLI stack (PyQt6)
as well as analytics, QA, translation, history, and the
pipeline for subtitle inputs. Dependencies are declared in
`pyproject.toml` and pinned, with hashes, in `uv.lock`; there is no
`requirements.txt` and no pip flow. The `[api]` and
`[dev]` extras add FastAPI and development tools. Transcription needs no
extra: its CrispASR runtime is a downloaded companion binary.

> [!NOTE]
> The transcription runtime and model are not bundled; they download on
> first use with prior notice, pinned by version and SHA-256
> (`SRT4U_COHERE_DIR` relocates the cache). Burn-in requires FFmpeg; CI
> builds bundle an FFmpeg executable, while source installs need a usable FFmpeg
> on `PATH` or in the application bundle.

### 60-second quickstart

```bash
uv run python -m application.cli analyze input.srt --json
uv run python -m application.cli qa input.srt --strict
uv run python -m application.cli process input.srt --clean --translate --target en
uv run python -m application.cli transcribe clip.mp4 --model cohere-transcribe-2-nano --language auto
uv run python -m application.cli pipeline clip.mp4 --translate --target en -o out.srt --stats-json
uv run python -m application.cli serve  # docs at http://127.0.0.1:8000/docs
```

Architecture (GUI/CLI/API → services → providers/SQLite/FFmpeg) and per-area
guides: [docs/manual.md](docs/manual.md), [docs/cli.md](docs/cli.md), [docs/api.md](docs/api.md),
[docs/transcription.md](docs/transcription.md), [docs/pipeline.md](docs/pipeline.md),
[docs/database.md](docs/database.md).

### Pre-built Binaries

The current release is **[v1.2.0](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.2.0)**. GitHub Actions builds and attaches these assets for every `v*` tag:

| Asset | Platform | Architecture |
|---|---|---|
| [`SRT4U-Windows-x64.exe`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.exe) | Windows 10/11 | x86_64 |
| [`SRT4U-Windows-x64.msi`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Windows-x64.msi) | Windows 10/11 | x86_64 |
| [`SRT4U-Linux-x86_64.AppImage`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.AppImage) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.tar.gz`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.tar.gz) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.deb`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.deb) | Linux | x86_64 |
| [`SRT4U-Linux-x86_64.rpm`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-Linux-x86_64.rpm) | Linux | x86_64 |
| [`SRT4U-macOS.dmg`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/SRT4U-macOS.dmg) | macOS (Apple Silicon) | **arm64 only**; will not launch on Intel Macs |
| [`sbom.cdx.json`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/sbom.cdx.json) | CycloneDX SBOM | — |
| [`checksums.txt`](https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/download/v1.2.0/checksums.txt) | SHA-256 checksums of the assets above | — |

The CI builds bundle a version-pinned static FFmpeg executable, so burn-in
works out of the box; platform runtime-library requirements still apply.
Source installs (previous section) need a usable FFmpeg on `PATH` for burn-in.

## Headless CLI

The CLI reuses `SubtitleService` to clean, translate, convert formats, and process directories in batches without creating a Qt application. After `uv sync`, run `uv run srt4u process`; equivalently, from a checkout use `uv run python -m application.cli process`. JSON presets and options such as `--translate --source auto --target es --engine marian` are supported. See [docs/cli.md](docs/cli.md) for examples, preset keys, and output behavior.

## Analytics & QA

`analyze` calculates grouped content, timing, quality, and processing metrics. `qa` reports deterministic subtitle issues with configurable thresholds. Both commands support JSON; analytics can also be exported to CSV. See [docs/analytics.md](docs/analytics.md) for metric definitions, rule defaults, and CLI export examples.

## Translation providers & metrics

`TranslationService` dispatches through `ProviderRegistry` to `MarianProvider`, the only translation provider: local opus-mt inference (the requested provider is preserved in metrics). Errors are normalized (`error_type`), retries are opt-in, and fallbacks are explicit, configurable, and cycle-safe. `translate_with_metrics()` returns `TranslationResult` with JSON-serializable `TranslationMetrics`; the CLI prints them with `--stats` or `--stats-json`, and `estimated_cost` stays `null`: no invented tariffs.

`benchmark` runs a versioned dataset against several providers over N runs and exports JSON/CSV for offline analysis (`notebooks/benchmark_analysis.ipynb` + `analysis/benchmark_analysis.py`). Executions are recorded in a local SQLite history (`history` CLI, History page, `--store` for benchmarks): aggregate metrics only: no texts, keys, or media ever stored.

Deep dives: [docs/providers.md](docs/providers.md), [docs/benchmarking.md](docs/benchmarking.md), [docs/benchmark_analysis.md](docs/benchmark_analysis.md), [docs/database.md](docs/database.md), [docs/api.md](docs/api.md), [docs/transcription.md](docs/transcription.md), and [docs/pipeline.md](docs/pipeline.md).

## Running Tests

The test suite covers parsing, cleaning, cross-format conversion, free translation, UI flows, UI layout regression (clipped-text detection in 6 languages × 2 themes), and dialog geometry invariants:

```bash
uv run --extra dev pytest tests/ -m "not network"  # no network, keys, or transcription models needed
uv run --extra dev pytest tests/ -m "not network" --cov=application --cov-report=term-missing  # same suite with coverage (floor: 62%, see [tool.coverage.report])
```

The default suite is deterministic: no network, API keys, transcription models or media fixtures. Opt-in integration suites (real Marian, real Cohere, real-media end-to-end) and their exact environment variables are documented in [docs/testing.md](docs/testing.md).

## Developer Tools

### Screenshot Gallery Generator

`tools/regenerate_screenshots.py` regenerates the offscreen visual-verification gallery used during UI review: the main window pages (Home, Settings, About) × the 6 UI languages × dark/light themes, plus the burn-in dialog, progress modals, themed file dialog (dark/light) and message box per language.

```bash
QT_QPA_PLATFORM=offscreen uv run python tools/regenerate_screenshots.py [--out DIR] [--langs en,es,...]
```

- Output defaults to `/tmp/srt4u-shots` (64 PNGs with the 6 UI languages); previous PNGs in the target directory are overwritten.
- The Qt offscreen platform is used when no display is available, and the FFmpeg burn-in worker is neutralized, so the tool is safe to run headless.
- Each dialog's resulting size and declared minimum size are printed as a quick geometry sanity check (`size == min` expected).
- The tool is protected against bit-rot by the `tests/test_screenshot_tool.py` smoke test, which runs it in a subprocess on every CI test job.

## Logs & Troubleshooting

Failures are written to a rotating log file (512 KB × 3) instead of being swallowed:

| Platform | Location |
|---|---|
| Windows | `%APPDATA%\SRT4U\srt4u.log` |
| macOS | `~/Library/Application Support/SRT4U/srt4u.log` |
| Linux | `~/.config/SRT4U/srt4u.log` (or `$XDG_CONFIG_HOME/SRT4U/srt4u.log`) |

It records configuration read/write failures, per-block translation engine errors, FFmpeg detection/duration/dimension problems, unexpected exceptions (with traceback) and the final exit code. Qt's own messages are routed there too (`qWarning`/`qCritical`/`qFatal`, and `qDebug`/`qInfo` at debug level), so multimedia/codec warnings and platform-plugin diagnostics show up alongside the app's own entries. When a failure is user-visible (settings not saved, incomplete translation, unreadable settings file, unhandled error), the app shows a dialog pointing to this file.

## Supported Formats

| Format | Extension | Read | Write | Style Preservation |
|---|---|:---:|:---:|:---:|
| SubRip Subtitle | `.srt` | Yes | Yes | Yes (HTML tags) |
| Web Video Text Tracks | `.vtt` | Yes | Yes | Yes (cue settings & tags) |
| Advanced SubStation Alpha | `.ass` / `.ssa` | Yes | Yes | Yes (styles & positions) |
| Plain Text Dialogue | `.txt` | Yes | Yes | Lines only |

## Privacy

SRT4U runs locally: translation and transcription both run on-device, and subtitle text never leaves the machine. Their runtimes and models download on first use. The execution history in the local SQLite database holds aggregate metrics only: no subtitle texts, API keys, or media. The optional REST API binds to localhost by default and has no authentication, so keep it on loopback or a trusted network.

## License

Copyright (C) 2026 Miguel Ángel Rodríguez Dalí (@marodriguezd)

SRT4U is free software under the GNU General Public License v3.0 only. See [LICENSE](LICENSE) for the full text.
