# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.3.0] - 2027-01-02

### Added
- **Local transcription (Cohere)**: Cohere Transcribe 2.0 Nano via the
  pinned CrispASR companion binary — runtime and model download once,
  pinned by version and SHA-256, on first use. Silence-map routing
  with per-segment detected language, a declared backend on every
  surface, and hot words: per-language dictionaries that bias decoding
  and correct the transcript, with every fire recorded.
- **Local translation (Marian)**: opus-mt models with CTranslate2
  inference, one pinned model per language pair downloaded on first
  use, translating in sentence units (default 3 cues, adjustable
  1–3). An optional Qwen polish layer (off by default) refines
  register and can restore fragments the draft omitted.
- **Audit backlog**: retiming (shift, scale, frame-rate conversion),
  extraction of embedded subtitle tracks, merge and split of subtitle
  files, Studio cue-time editing and find & replace, automatic repair
  of safe QA findings, ASS export for transcription and the pipeline,
  and persisted theme and Home toggles.
- **Surface parity battery**: the same input produces the same output
  and the same declared result through the GUI, the CLI, the API and
  the pipeline, certified permanently in the suite.
- **Two-route user manual**: `docs/manual.md` — the fast route and
  the detail route over the whole product.

### Removed
- **Remote translation providers**: Google, DeepL and the
  OpenAI-compatible provider (with the `llm`/`ollama` aliases) are
  gone; Marian is the only translation route and translation is
  fully local. A persisted setting naming a removed provider
  resolves to Marian.

### Changed
- **Documentation corrected**: the five audit discrepancies (burn-in
  reading boxes, theme naming, history operations in
  `docs/database.md`, the published-release state, and pipeline
  cancellation semantics) now match the product in the README's six
  languages, `ABOUT.md` and the guides.

## [1.2.0] - 2026-12-29

### Added
- **Native engine on every platform**: the Blood engine serves Linux
  and macOS; its Rust twin, ported from Blood under the same job
  contract and byte-for-byte parity battery, serves Windows — the
  Windows build compiles it into the executable, so the `.msi`
  installer is the complete sandwich.
- **ASS in the engine**: ASS parsing completed in the engine
  (escaped braces, style remapping, empty documents) and wired like
  the other formats; 88-case parity battery across the Python,
  Blood and Rust implementations.
- **Linux packages**: `.deb` and `.rpm` join the AppImage and the
  tarball, built from the same binary in the same job.
- **Two run routes documented**: the README opens with the pure
  Python and compiled routes; `BUILDING.md` is the one general
  build recipe for both.

### Changed
- **Cleaner**: a bracketed music token (`[music]`, `(music)`) now
  counts as spam anywhere in the line in the Python path too,
  matching the engine's standard.

## [1.1.2] - 2026-12-17

### Changed
- **Verdigris theme**: the interface adopts the fleet's Verdigris
  scheme, sampled from Project Mountain's real render — slate
  background `#11131A`, cards `#1A1B23`, primary green `#A5D48B`,
  mint secondary `#85D7AE` and warm orange tertiary `#FFB86A` —
  replacing the indigo/violet glass palette across the main window,
  dialogs, badges and the burn-in flow. Selected states sit on the
  deep green primary container `#295017`; primary buttons carry dark
  on-primary text. The light scheme is re-derived from the same seed
  with Material 3 tonal roles. No workflow or behavior changes.

## [1.1.1] - 2026-12-15

### Fixed
- **One burn-in implementation and small correctness fixes**: the
  pipeline's headless burn-in now drives the same worker as the GUI
  (single FFmpeg command, progress, cancellation and temp-promotion
  logic) and honours the configured quality preset instead of a
  hardcoded one; the spam matcher's cache is keyed by pattern content
  rather than count, so replacing the pattern list can no longer
  reuse a stale matcher; and exporting edited subtitles from the
  preview reports write failures with the same error dialog as the
  other save paths instead of raising.
- **Pipeline and Whisper hardening**: `MediaPipeline.run` now always
  returns a result — an unexpected stage exception is wrapped as an
  `internal_error` entry with the failed stage instead of propagating —
  the Whisper model is loaded once and reused across files instead of
  being re-parsed per file, and the transcription page probes Whisper
  availability on a worker thread instead of freezing the interface
  with the faster-whisper import.
- **GUI threading and dialog lifecycle**: the burn-in modal can no
  longer close over a live FFmpeg worker and cancelling the burn no
  longer blocks the interface while the process shuts down; the batch
  page gains a working Cancel button (and a stale cancel flag can no
  longer swallow the next Start click); fast clean runs with the same
  progress modal, cancellation and file checks as the main flow; and
  every flow's progress modal is freed when the flow ends instead of
  lingering hidden for the session.
- **The API stops exposing server and user paths**: pipeline job results
  sanitize stage-error messages to a stable public text (stage and error
  type are kept; the raw message could embed server paths), and the
  history endpoints return only the file name instead of the absolute
  path recorded locally — which mattered under `serve --allow-remote`.
- **Three silent wrong answers from the 2026-12-14 audit**: a subtitle file
  with text but no readable cues no longer reports success (it records a
  `no_cues_found` parse issue and `process` fails truthfully); an ASS file
  whose style section declares a non-canonical field order no longer gets
  its style values scrambled on export (the source `Format:` line is now
  honoured); and `srt4u benchmark` exits 1 when any run failed instead of
  always exiting 0.
- **The GUI no longer freezes on large subtitle files**: format conversion
  and preview loading read and parse the file on a worker thread instead of
  the UI thread, and local files over 25 MB are rejected up front with a
  message that names the file size and the limit (the API already capped
  uploads at 5 MB; the GUI had no cap at all).

### Removed
- Dead code with no callers: `SubtitleItem.get_ass_start()` /
  `get_ass_end()` and the `SubtitleService.DEFAULT_SPAM_PATTERNS`
  backwards-compatibility alias (the canonical name is
  `WHOLE_LINE_SPAM_PATTERNS`).

### Changed
- **uv is now the only Python toolchain** (the uv standard): `requirements.txt`
  is deleted and pip is gone from every workflow and document. The test and
  build jobs already installed with `uv sync --locked`; the compatibility
  jobs (minimum/maximum PyQt6, minimum Python) and the manual integration
  workflow now resolve through uv too — the compat jobs read the declared
  ranges from `pyproject.toml` and install them with `uv pip install` into
  a uv venv, still deliberately outside the lock. The READMEs (all six
  locales) document the `uv sync` / `uv run` flow as the only one,
  Dependabot tracks the `uv` ecosystem, CI pins uv 0.13.15, and a new
  coherence guardrail fails if pip or a requirements.txt ever returns.
- **Dependency bumps** (Dependabot): FastAPI 0.166.0 → 0.167.0 and
  ruff 0.17.6 → 0.17.7 in the lock.


### Added
- **ABOUT.md**: public description of the project (what it does,
  technology, status and licence) at the repository root.
- **The Gauntlet** (`tools/gauntlet.py`): one verification gate for local
  runs and CI alike — fixture guard, `ruff format --check`, `ruff check`,
  the full deterministic suite with the coverage floor, and the guardrail
  tests as a distinct final step, with a named known-flake protocol for
  the one timing-sensitive burn-in concurrency test.
- **Guardrail tests** (`tests/test_guardrails.py`): mechanized forms of
  manual rules that were prose-only — no agent diary files in the tree,
  PyQt6 confined to two service modules, no emojis or hardcoded prose in
  the UI, lazy faster-whisper import, front-ends never importing concrete
  provider classes, and preservation of linter directives/audit markers.

### Changed
- **Closed UI language set**: the interface now ships in exactly six
  languages — Spanish, English, German, French, Italian and Simplified
  Chinese. The Portuguese UI localization was removed (Portuguese remains
  available as a subtitle translation target), and the six remaining
  catalogues were reviewed in full: mistranslations, untranslated
  leftovers, register and terminology inconsistencies, and punctuation
  conventions corrected (101 strings). The coherence suite now asserts
  the closed set exactly.
- **Public documentation surface**: the internal tech-debt register
  (`docs/tech-debt.md`) is no longer published in this repository; it is
  kept as a local working document (git-ignored). The QA and benchmark
  analysis guides stay: they document shipped features.
- **AGENTS.md rewritten from scratch** as a deterministic engineering
  manual: every rule names its enforcement (test, lint configuration or
  CI job) or is explicitly marked as discipline-only, and two new
  coherence tests pin the manual's own citations and ABOUT.md's version.
  Condensed again with the Gauntlet: mechanized rules are one-liners
  citing their mechanism; prose remains only where no mechanism exists.
- **Ruff expanded**: `target-version` raised to `py314` (the declared
  Python floor) and the `C4` and `RET` families enabled with small
  behaviour-preserving fixes; `I`, `UP`, `SIM`, `N` and `PLR` were
  measured and rejected (counts recorded in `ruff.toml`).
- **CI test job runs the Gauntlet**: build.yml's `test` job now invokes
  `tools/gauntlet.py` instead of separate lint/format/suite steps, so the
  local and CI gates cannot drift apart.
- **Releases are born pre-releases**: the release job creates releases
  with `prerelease: true` and publishes them still flagged; promotion to
  Latest is Miguel's manual step after testing (house policy, previously
  applied by hand after publishing).

## [1.1.0] - 2026-12-10

### Added
- **Provider architecture**: `TranslationService` now dispatches through `ProviderRegistry` to `GoogleProvider`, `DeepLProvider`, and `OpenAICompatibleProvider` (`openai`/`llm`/`ollama` aliases share the HTTP implementation; `requested_provider` preserves the user's choice). New `translate_with_metrics()` returns `TranslationResult` next to the legacy `translate_text()` API.
- **Normalized errors, retries, fallback**: seven `TranslationProviderError` categories with `error_type`/`retryable`; opt-in `max_retries` for transient errors; explicit configurable `fallbacks` (historic DeepL/OpenAI→Google preserved, cycles rejected).
- **Structured translation metrics**: JSON-serializable `TranslationMetrics` (provider, model, languages, cues/chars/words, wall-time `duration_ms`, retries, fallback, tokens when reported, `estimated_cost` stays `null` when no reliable tariff exists). `SubtitleService` aggregates per-cue metrics into `last_translation_metrics` / `ProcessingResult.translation_metrics`.
- **CLI metrics output**: `process --stats` prints human-readable metrics; `process --stats-json` emits `TranslationMetrics.to_dict()` per file.
- **Security hardening**: provider-failure `error_message` stays `None` (raw backend details never retained); logs carry only provider/model/duration/retries/`error_type`; `settings.json` written with `0600` / config dir `0700` on POSIX.
- **Translation benchmarking**: new `TranslationBenchmark` runs a versioned cue dataset (built-in list or subtitle files) against several providers over N runs, reusing `TranslationService`/`TranslationMetrics`; per-(provider, run) rows with throughput derivatives (`cues_per_second`, `latency_per_cue_ms`, …), JSON + stdlib-CSV exporters for Pandas/Jupyter analysis, and a `benchmark` CLI command (`--providers`, `--runs`, `--output`, `--output-csv`, `--include-texts`, `--max-retries`, `--no-fallback`). No quality judging, no new runtime dependencies.
- **Benchmark data analytics**: new `analysis/benchmark_analysis.py` (stdlib statistics core; pandas/matplotlib only as optional analysis-env bridges) with validation/cleaning reports, per-provider descriptives (count/mean/median/min/max/stdev/percentiles/IQR/CV), error and fallback rates, size-vs-duration correlations, explicit data-quality findings, data-bound conclusions (never a winner), and exporters (`summary.csv`, `cleaned_dataset.csv`, `analysis_report.json`, 7 PNG plots under `reports/benchmark/`); reproducible `notebooks/benchmark_analysis.ipynb` over a committed synthetic sample (`analysis/sample_benchmark.json`/`.csv`).
- **SQLite history**: new `HistoryStore` (`runs` + `qa_findings`, versioned `user_version` migrations, platform-aware `history.db`, `SRT4U_HISTORY_DB` override) recording process/analyze/qa executions and benchmark reports as an auxiliary capability that never breaks processing; parameterized queries (`recent_runs`, `run_stats`, `export_rows` for offline DataFrames); `history` CLI (`--provider`, `--operation`, `--errors-only`, `--fallback-only`, `--json`, `--stats`, `--db`), `benchmark --store`, and a read-only History page in the desktop UI. No texts, keys, or secrets are persisted.
- **Local REST API**: new optional `application/api` layer (FastAPI `[api]` extra; desktop/CLI unaffected) over `/api/v1` sharing the existing services — `health`, `analyze`, `qa`, job-based `translate`/`process` via a local in-memory `JobManager` (queued/running/completed/failed/cancelled), `history`, stored `benchmarks`, typed Pydantic schemas, sanitized HTTP error mapping, OpenAPI docs, and `srt4u serve` (localhost by default). No auth, no cloud, no brokers.
- **Local Whisper transcription**: new optional `TranscriptionProvider` abstraction (`TranscriptionRegistry`, normalized errors, `TranscriptionResult`/`TranscriptionMetrics` with real-time factor only when known) with a `faster-whisper` backend behind the `[transcription]` extra — base install, GUI, CLI, Analytics, QA, translation, and API all work without it and fail clearly when it is missing. `TranscriptionService` validates media (mp4/mkv/webm/mov/mp3/wav/m4a/…), converts segments to `SubtitleItem`, and renders SRT/VTT reusing `SubtitleService.format_output()` so results flow into Analytics, QA, cleaning, translation, and burn-in. `srt4u transcribe` CLI (`--model tiny…turbo`, `--language auto`, `--format srt/vtt`, `--device`, `--stats-json`), `POST /api/v1/transcribe` as a `JobManager` job (500 MB cap), and a Transcribe page in the desktop UI (progress without invented percentages, cooperative cancel, result reuse). History records `operation = transcription` (schema v2 adds `media_duration_ms`; no texts, media, keys, or secrets stored). 22 fake-backend tests plus an opt-in real-model test; see `docs/transcription.md`.
- **End-to-end media pipeline**: new `MediaPipeline` orchestrator (`PipelineConfig` validated up front, `PipelineResult` with per-stage status/durations, `failed_stage`, `errors`/`warnings`, JSON-safe) chaining transcription/parse → cleaning → analytics → QA → optional translation → final analytics/QA → SRT/VTT export → optional burn-in, reusing `TranscriptionService`, `SubtitleService`, `TranslationService`, and the `VideoBurnerService` recipe (headless `run_burn_in_sync` with real ffmpeg progress since `BurnInWorker` is Qt-bound) with zero duplicated domain logic. `srt4u pipeline` CLI (stage table or `--stats-json`, `--db/--no-history`), `POST /api/v1/pipeline` as a `JobManager` job, and a Pipeline page in the desktop UI (real stages in `ProgressModal`, cooperative cancel, result reuse). Strict QA gates with existing `strict_passed` semantics; translation keeps provider/fallback/retries/`TranslationMetrics`; one main `operation='pipeline'` history row (no texts, media, keys, or secrets). 20 fake-backend tests; see `docs/pipeline.md`.
- **Hardening / release candidate**: full audit with no new product features — fixed queued-cancel temp leaks (`JobManager.submit(..., on_drop=...)` wired in all upload routes), pipeline API no longer writes/leaks server temp paths (sibling export temp, `output_subtitle: null`, history records the original filename), ffmpeg stderr captured to server logs (generic client message), history API accepts `transcription`/`pipeline` operations like the CLI, `dev` extra in pyproject, and FULL-build guidance in `build_exe.bat`. Verified: base imports without PyQt6/extras (wheel proof), no secrets in logs/errors, cycle-safe fallbacks, bounded retries, SQLite v1→v2, 13 OpenAPI paths. Docs: quickstart + extras + `docs/tech-debt.md`. 360+ tests green with `-m "not network"`; Ruff and format green.

- **Dependency lockfile + SBOM**: `uv.lock` pins every dependency (base,
  `api`, `transcription`, `dev` extras and the new `build` group) with SHA-256
  hashes for all platforms; CI installs from it (`uv sync --locked`) and the
  release publishes a CycloneDX SBOM (`sbom.cdx.json`) next to the checksums.
  PyInstaller 6.22.3 and Pillow 12.0.0 are pinned in the `build` dependency
  group. See `docs/dependency-locking.md`.
- **Third-party notices in the binaries**: the PyInstaller builds (and
  `build_exe.bat`) now bundle `THIRD_PARTY_NOTICES.md` next to `LICENSE`,
  so the shipped executables carry the third-party license notices.
- **Visible provider fallback**: when a translation falls back to another
  provider, the result now says so — `fallback_notice` on the translation
  result and in the API schema names the fallback instead of switching
  silently.
- **Masked API key fields**: the DeepL and OpenAI key fields in Settings
  are password fields with per-field show/hide toggles; keys are no longer
  displayed in clear text on screen.
- **CLI `--db` for analyze/qa**: `srt4u analyze` and `srt4u qa` now accept
  `--db` like the other commands, writing their history rows to the chosen
  database instead of always using the default one.

### Changed
- **PyQt6 support range raised to `<6.13`**: PyQt6 6.12.1 (Qt 6.12.0) verified with the full deterministic suite green. New `compat-max-pyqt6` CI job installs the newest PyQt6 under the cap and runs the suite against it, so the upper bound can no longer rot silently; it gates the release job like `compat-min-pyqt6`.
- **Whisper models pinned to verified revisions**: every faster-whisper
  model is pinned to a verified Hugging Face revision (passed as
  `revision=` when the model loads), and `POST /api/v1/transcribe` now
  announces `model` and `model_size` in its 202 response, so the first
  (up to ~3 GB) model download is never a surprise. faster-whisper is
  capped at `<2`.
- **API analyze/qa off the event loop**: the `analyze` and `qa` handlers
  run their CPU-bound work via `asyncio.to_thread`, so a heavy request no
  longer blocks the local API.
- **Python 3.14 is now the floor**: `requires-python >=3.14` (the current
  stable line), CI runs Python 3.14 throughout, and `tomli` is gone —
  `tomllib` is stdlib. The FastAPI cap the old floor forced is no longer
  needed.

### Removed
- **deep-translator dependency**: the Google provider now uses only its
  own urllib integration (10 s timeout). deep-translator 1.11.4 has been
  unmaintained since 2023 and offers no timeout, so every Google request
  is now time-bounded; the base install no longer carries the library
  (nor its `requests`/`beautifulsoup4` transitives).

### Security
- **Dependency floors raised (CVE fixes)**: the `api` extra now requires
  FastAPI `>=0.162` and `python-multipart >=0.0.30`,
  closing CVE-2026-42561 and CVE-2026-53537 in multipart parsing.
- **FastAPI floor raised to `>=0.163.2`**: GHSA-f56c-v883-vx8r (quadratic-cost request-parameter parsing, a denial-of-service vector in the optional local API) affected FastAPI >=0.123.2,<0.163.2; `uv.lock` now resolves FastAPI 0.166.0. The documented 500 MB upload cap is unchanged: it is enforced by the app's own streaming guard, and multi-MB uploads were re-verified against the new version.

## [1.0.0] - 2026-10-18

Consolidated major release of SRT4U Subtitle Processor.

> **Note on the version history below:** this consolidated 1.0.0
> (2026-10-18) is the current release. The dated entries that follow
> (1.4.12 down to 1.1.0, plus the pre-consolidation entry of
> 2026-09-26) record the development line that led to it and are
> kept, in descending chronological order, as history.

### Added
- **Whisper transcription & media pipeline**: local speech-to-text with `faster-whisper` and end-to-end processing pipeline.
- **REST API**: local FastAPI service with `/api/v1` routes and background jobs.
- **Multi-language UI**: support for English, Spanish, Portuguese, German, Italian, French, and Chinese.

### Optimized
- **Performance**: consolidated analytics loop, precompiled regexes, vector icon cache, and fast file I/O.
- **Robustness**: 752 automated tests passing 100% green (26 skipped, 3 deselected, 1 upstream starlette.testclient deprecation warning, ~82% code coverage).
- **FFmpeg Burn-in Concurrency**: unique temporary file generation per operation and active destination locking to prevent race conditions during concurrent burn-in executions.

## [1.4.12] - 2026-10-17

Maintenance and bug-fix release, published as tag `v1.4.12` (stable) with no
new product functionality.

### Fixed
- **History (SQLite)**: opening the history store no longer changes the
  permissions of the parent directory of a caller-supplied database path
  (`--db`, `SRT4U_HISTORY_DB` or an explicit constructor argument); only the
  application-managed SRT4U directory is hardened to `0700`, and a custom
  location keeps the permissions its owner chose. Regression tests cover
  explicit, relative, environment-override, default and empty paths.
- **Real-Whisper test**: removed an always-true assertion so the opt-in test
  no longer reports a passing FFmpeg check regardless of availability. The
  documentation now states the verified requirement: faster-whisper decodes
  media through the FFmpeg libraries bundled by PyAV, so the external `ffmpeg`
  executable is not needed for transcription.

### Added
- **Python 3.10 CI coverage**: a dedicated CI job runs the pyproject-reading
  coherence, packaging and hardening guards on the declared minimum Python
  version, with a `tomli` fallback for `tomllib` (stdlib only from 3.11).
- **Seven-language screenshot coverage**: the screenshot tool derives its
  gallery matrix from `I18nService.SUPPORTED_LANGUAGES`, and the smoke test
  verifies the full 74-shot gallery covers every declared language.

### Changed
- **Testing documentation**: added `docs/testing.md`, the integration matrix
  for network-marked tests, real Whisper and real-media end-to-end paths with
  their exact prerequisites and environment variables.

## [1.4.11] - 2026-10-17

Stability, security and reliability release, published as tag `v1.4.11` (stable)
with no new product functionality.

### Added
- **Packaged-app smoke checks (CI)**: each build — Windows `.exe`, Linux
  AppImage/tarball and macOS `.app` — is launched once in a hidden
  `--smoke-test` mode that verifies bundled resources, the bundled FFmpeg and
  the main window under a watchdog, with configuration and history redirected
  to a temporary directory so no user data is touched.

### Fixed
- **API uploads**: temporary upload files are closed before removal
  (Windows-safe) and cleaned on every error path; uploaded filenames are
  stripped of path-traversal components.
- **API jobs**: admission control bounds the pending queue (`JobQueueFullError`
  → HTTP 503 with `Retry-After`); submissions after shutdown are rejected;
  queued jobs cancelled or rejected release their temporary files exactly
  once; a shutdown race that could still execute a dropped job whose inputs
  were already removed was fixed.
- **Translation redirects**: same-origin redirect handling normalizes default
  HTTP/HTTPS ports so legitimate redirects keep working, and malformed ports
  in `Location` headers are rejected cleanly instead of raising.
- **Translation languages**: DeepL source/target codes are normalized for
  Chinese (`ZH-HANS`/`ZH-HANT`) and regional variants.
- **History (SQLite)**: WAL journal mode and a busy timeout reduce lock
  errors; migrations re-check `user_version` inside `BEGIN IMMEDIATE` so
  concurrent opens cannot replay DDL; `:memory:` databases are supported;
  read-only or unwritable stores fail with `HistoryError` without breaking
  execution.
- **Whisper**: with `device=auto`, a CUDA initialization failure now retries
  on CPU; an explicit `cuda` device still fails without silently falling
  back; non-finite segment timestamps no longer produce invalid values.
- **GUI**: Qt Multimedia is optional at startup — if it cannot be imported,
  the application still launches and the preview controls are disabled;
  start/cancel/close, batch, language, history and burn-in validation
  workflows are covered by deterministic GUI tests.
- **Persistence**: atomic writes fsync the parent directory; a corrupt
  `settings.json` is preserved as `.corrupt` before defaults are restored.
- **Diagnostics**: API, CLI, parser and QA user-facing messages are
  consistently in English.

### Changed
- **CI dependencies**: GitHub Actions bumped (checkout 7.0.1, setup-python
  7.0.0, upload-artifact 7.0.1, download-artifact 8.0.2, action-gh-release
  3.0.3).

## [1.4.10] - 2026-10-07

Maintenance release, published as tag `v1.4.10` (stable) with no new product
functionality.

### Fixed
- **GPL fallback URL**: the About page now falls back to the official GNU GPL v3 page when the bundled `LICENSE` file cannot be opened. No product functionality changes.

## [1.4.9] - 2026-10-01

Cierre de la auditoría integral (pre-release cleanup, sin funcionalidades nuevas):

- **ASS: escape de llaves del texto de usuario.** En `generate_ass_script` las
  llaves `{`/`}` del texto del subtítulo se escapan (`\{`, `\}`) ANTES de generar
  los tags legítimos de `<i>`/`<b>`/`<u>` y de convertir saltos de línea en `\N`.
  Antes, un subtítulo con `{\b1}`/`{\p1}m ...{\p0}` introducía bloques de override
  ASS no generados por la aplicación (negrita, cursiva, posición, dibujo) en el
  vídeo quemado. Verificado empíricamente contra libass: `\{` se dibuja
  literal y no abre bloque de override; los tags que la aplicación sí genera y el
  `\N` siguen funcionando. Cubierto por dos tests nuevos en
  `tests/test_video_burner.py`.
- **Documentación de macOS corregida.** `RELEASE_NOTES.md` afirmaba
  "Universal (ARM64 / x86_64)" con "embedded universal FFmpeg". El artefacto
  real —verificado inspeccionando el `.app` del build de CI— es **arm64-only**
  (runner `macos-14-arm64`; `SRT4U.app/Contents/MacOS/SRT4U` y
  `Contents/Frameworks/ffmpeg` son Mach-O thin arm64, sin slice x86_64). La
  tabla y la nota de instalación describen ahora el artefacto real y avisan de
  que no arranca en Macs Intel. No se cambia el workflow en esta ronda.
- **`RELEASE_NOTES.md` deja de ser el cuerpo de la v1.1.0.** Seguía titulado
  "What's New in 1.1.0" pese a ser el `body_path` del job `release`: una futura
  tag publicaría notas obsoletas. Reescrito con el estado real de 1.4.9, marcado
  explícitamente como preparado y no publicado, y sin presentar 1.4.9 como
  existente.
- **`build_exe.bat` alineado con el build de Windows de CI.** El script local no
  empaquetaba `LICENSE` ni FFmpeg, de modo que su `.exe` no era equivalente al
  publicado pese a que las notas lo describen como autocontenido. Ahora usa los
  mismos cuatro `--add-data`/`--add-binary`, exige `bin\ffmpeg.exe` con un error
  claro si falta, y documenta la variante BASE (sin extras) y cómo obtener
  FFmpeg. Sin descargas automáticas.

Versión consolidada del estado actual del desarrollo en la rama `optimizaciones`:
incluye todo lo documentado abajo como `[Unreleased]` (fases 1–11) más la
auditoría integral de coherencia (fase 12: catálogo i18n completo para las
páginas Transcribir/Pipeline en los 6 idiomas, ubicación del autor
Sevilla, España, versión única 1.4.9 en package/CLI/API/GUI, terminología
burn-in coherente en CLI/API/GUI/documentación). Publicada en GitHub
Releases como v1.4.9 (no en PyPI).

Hardening final post-auditoría (sin funcionalidades nuevas): corregido
`translation_failures` del historial de pipeline (registraba `number_of_cues`
en vez de fallos reales); contrato de instalación oficial (`pip install .`
provee la base GUI+CLI, `requirements.txt` vía checkout con los mismos pines,
`desktop` como alias, `api`/`transcription`/`dev` opcionales); navegación sin
hack de espacios; fuente multiplataforma (`Styles.ui_font()`); icono
play/pause sincronizado con el reproductor; accesibilidad básica en controles
icon-only; normalización selectiva de QSS a constantes `Styles`.

Cierre de production readiness: **CI estaba en rojo desde al menos cuatro
pushes a `main`**. Los jobs `test` y `compat-min-pyqt6` fallaban en la
colección con `ModuleNotFoundError: No module named 'fastapi'`, porque
`tests/test_api.py`, `tests/test_pipeline.py` y `tests/test_transcription.py`
importan `fastapi.testclient` a nivel de módulo y el workflow sólo instalaba
la base de `requirements.txt`; ese fallo saltaba los tres builds y la release,
así que no se publicaba ningún artefacto. Ambos jobs instalan ahora `".[api]"`
(pyproject sigue siendo la única fuente de esos pines) y
`test_ci_installs_the_api_extra_for_the_test_suite` lo vigila.

Además: las puertas de `ruff check` y `ruff format --check` estaban en rojo
con el mismo pin que usa CI (10 errores y 6 archivos), lo que dejaba pasar
regresiones inadvertidas; se eliminó estado write-only duplicado en
`MainWindow`; `btn_load_video` ya se nombra al construirse. El FFmpeg de los
tres builds pasa a estar fijado por versión (`b6.1.1` de
`eugeneware/ffmpeg-static`) en lugar de la etiqueta móvil `latest`, que hacía
los artefactos irreproducibles; el binario se validó (`--enable-libass`,
filtro `ass`, burn-in real) antes de fijarlo, y `appimagetool` también queda
fijado porque iba por `continuous`. Un test impide volver a las etiquetas
móviles. `contents: write` queda limitado al job `release`.

Hardening final pre-release (sin funcionalidades nuevas):

- **Workflow de release**: los artefactos se descargan ANTES de validar su
  contenido/procedencia (antes se validaban ficheros aún no descargados;
  cualquier tag habría fallado en ese paso). Se preservan la verificación de
  formato estable, la coincidencia tag/pyproject y la proveniencia del commit.
  La comprobación de versión de los artefactos pasa a un sello de texto
  plano (`RELEASE_VERSION`, escrito por cada build junto al binario): los
  ejecutables PyInstaller comprimen todo el código Python (PYZ/zlib), de
  modo que el literal de versión nunca es localizable con `grep` dentro del
  binario — verificado empíricamente con un build onefile local. Un DMG UDZO,
  además, no admite bytes añadidos tras su trailer `koly`.
- **Historial `parse_issues` (schema v3)**: `record_processing_result()` no
  persistía la columna que declara la migración v3; ahora registra el
  contador de `ProcessingStats.parse_issues`, igual que ya hacían
  transcripción y pipeline. Regresiones cubiertas a nivel de servicio, CLI
  implícito y API (`/process` → fila de historial con `parse_issues`).
- **Contrato OpenAPI de jobs**: `JobStatusResponse.result` se documenta como
  unión nullable de `ProcessResultModel` / `TranslationResultModel` /
  `TranscriptionResultModel` (la pipeline conserva su objeto), de modo que
  el schema servido describe el payload real —incluido `parse_issues`—
  sin duplicar lógica de negocio (las rutas ya construían esos modelos).
- **Métricas de fallback**: cuando el provider solicitado Y el fallback
  fallan, `fallback_error_type` conserva la categoría del error ORIGINAL
  (del provider solicitado) en vez de ser sobrescrita por la del fallback.
- **Versión con fuente única en runtime**: nuevo `application/version.py`
  (`APP_VERSION`); CLI `--version`, metadatos/OpenAPI de la API, health y
  los seis `about.version_pill` lo importan en lugar de repetir el literal.
  `pyproject.toml` sigue siendo la fuente autoridad (release gate), vigilada
  por `test_single_product_version_everywhere` y un test nuevo que impide
  literales de versión duplicados en runtime.
- **CI determinista**: el job `test` ejecuta la suite con `-m "not network"`
  (igual que la política local y `compat-min-pyqt6`); los tests `network`
  quedan como integración opt-in. Sin cambios de build.
- **Cancelación documentada con precisión**: la cancelación de jobs de la
  API es cooperativa/best-effort (un job en ejecución NO se interrumpe:
  termina y se descarta su resultado); `docs/api.md` y la entrada de
  cancellation lo describen ya sin ambigüedad.

## [1.1.0] - 2026-09-27

### Added
- **End-to-End Suite on Real Media**: `tests/test_e2e_real_media.py` (26 tests, 21 app areas) exercises the whole application against a real 1-minute 1920×1080/60 fps video and its 25-cue SRT — reading, cleaning, free Google translation (online and offline branches), the six-step pipeline, all four output formats, FFmpeg metadata, ASS generation for every style combination, a full-minute hardsub validated **pixel by pixel** (subtitle band verified, the source's 30–31 s gap verified empty), broken-video error handling, the preview player and its synchronized overlay, and every UI page (process, convert, clean, batch, burn-in dialog, settings persistence, all 6 UI languages). The media is located via `SRT4U_E2E_MEDIA` and the whole module skips when absent, so CI stays green without it.
- **Layout Regression Suite**: 54 offscreen UI tests (`tests/test_ui_layout.py`) covering clipped-text detection across all 8 pages, burn-in dialog fit, ×1.5 scaled-font variants for the settings/about pages and all progress dialogs, and a `minimumSize >= minimumSizeHint` invariant for every app dialog in all 6 UI languages and both themes.
- **Dynamic Dialog Minimum Sizing**: New `Styles.sync_minimum_size()` helper keeps every dialog's declared minimum size in sync with its real content (`ensurePolished` + layout activation + `minimumSizeHint`), with design floors as lower bounds; applied to `BurnInDialog`, `BurnInProgressModal`, and `ProgressModal` (replacing fixed sizing).
- **Centralized Multiplatform Helpers**: New `application/platform_utils.py` (`open_path`, `reveal_path`) replacing five duplicated platform-dispatch blocks.
- **Screenshot Utility**: `tools/regenerate_screenshots.py` regenerates the offscreen visual-verification gallery (main window pages × languages × themes plus per-language dialogs) with a smoke test (`tests/test_screenshot_tool.py`) wired into CI.
- **Shared Lint Configuration**: `ruff.toml` (pyflakes, pycodestyle statement/parse errors, flake8-bugbear) now drives both local and CI linting, complemented by a `ruff format --check` gate; CI test job runs lint → format → screenshot smoke test → full suite before any build.
- **Diagnostic Logging**: new `application/logging_setup.py` configures a rotating log file (512 KB × 3) in the user config directory; the app no longer fails silently (see below) and records startup, theme/language, FFmpeg detection, translation-engine errors and the final exit code.
- **Qt Message Routing**: a `qInstallMessageHandler` hook (`install_qt_message_handler()`) forwards `qDebug`/`qInfo`/`qWarning`/`qCritical`/`qFatal` messages to the same log via the `srt4u.qt` logger, so Qt Multimedia warnings (codecs, FFmpeg backend, audio), platform-plugin and QSS diagnostics are captured with their severity and log category instead of being scattered on stderr; `QtInfoMsg` is kept at DEBUG level to avoid flooding the log with the noisy Qt Multimedia version banner.
- **Effective-Language Label**: the settings page now states which language is actually in force (new `settings.lang_effective_auto` / `settings.lang_effective` strings in 6 languages), and the top-bar language selector's tooltip repeats it while “Automatic (System)” is selected, so it is unambiguous whether the app follows the system locale or a previously saved choice.
- **User-Visible Failure Notices**: incomplete translations, settings that could not be saved, an unreadable settings file and unhandled exceptions now raise a themed dialog explaining what happened and pointing to the log file.
- **Compatibility Gate for the Declared Minimum**: `compat-min-pyqt6` CI job (see below).
- **Themed System Dialogs**: `QFileDialog` and `QMessageBox` are now rendered non-natively with a deterministic Fusion style, an explicit palette, a scoped stylesheet, a themed SVG icon provider (file/folder/drive/monitor icons) and SVG toolbar icons, replacing the desktop-theme icons that clashed with the app (one of them invisible). Both follow the active dark/light theme via `Styles.set_dark()`.
- **Themed Tooltips**: the application-level tooltip stylesheet is now theme-aware and re-applied whenever the theme changes.
- **License Bundled in Binaries**: `LICENSE` is packaged into the Windows, Linux and macOS builds, so the About page "View license" button opens the local file instead of always falling back to the web page.
- **System Dialog Regression Tests**: 18 new tests (`tests/test_system_dialogs.py`) assert dialog palette contrast, themed toolbar icons with a minimum contrast, the themed icon provider, and message-box theming in all 6 languages × 2 themes.
- **Expanded i18n Catalog**: ~65 new translation keys across the burn-in dialog, progress modals, preview counters, and alerts; 212 consistent keys per language verified by invariant scripts.

### Changed
- **Full Codebase Remediation** (audit §16, 13/13 items): removed all dead code (`FileService`, unused constants, 24 unused imports), migrated ~65 hardcoded UI strings to the i18n service, centralized the color palette in `Styles`, centralized file-dialog filters as i18n keys, repaired ineffective tests (J1–J5), and de-duplicated test fixtures into `conftest.py`.
- **Emoji-Free UI**: removed all emoji/graphic-symbol prefixes (`🔥`, `⌛`, `✓`, `⏱`, `▶`, `⏸`, `🔊`/`🔉`/`🔇`, flag emojis) from widgets and translation strings per project style rules; replaced with recolorable SVG icons (`pause`, `volume`, `volume_low`, `volume_mute`).
- **Neutral Combo Values**: burn-in dialog options (size, color, box style, quality) now use language-neutral IDs resolved via `currentData()`, keeping `BurnInOptions` stable across translations.
- **Config Persistence**: Home-page choices (source/target language, engine, cleaning and format options) are now loaded from and saved to user configuration; the default engine respects `preferred_engine`.
- **Light Theme Correctness**: inline text colors are now theme-aware via `Styles.retint_inline_text()`, fixing white-on-white labels in light mode while preserving permanent-dark surfaces.
- **CI Quality Gates**: test job gained a ruff lint step (shared config, pinned version), a `ruff format --check` step, and an explicit screenshot-tool smoke test ahead of the full suite; builds run only after all gates pass.
- **Minimum-Version Compatibility Gate**: the new `compat-min-pyqt6` CI job derives the PyQt6 lower bound from `requirements.txt`, installs exactly that version with the matching `PyQt6-Qt6` runtime, asserts the pinned version is really the one installed, and runs the suite against it; it is a `needs` prerequisite of the release job, so the declared minimum can no longer silently rot.
- **Pinned PyQt6 Support Range**: `requirements.txt` now declares the verified minimum and an upper bound (`>=6.6.1,<6.12`) instead of an open-ended `>=6.4.0` — 6.4/6.5 lack `QMessageBox.Option`/`setOption`, which the themed message boxes rely on.
- **Lint/Format Scope**: `tools/` is now covered by the ruff lint and format gates, and the screenshot utility was reformatted accordingly.
- **Hermetic Test Configuration**: the suite redirects `ConfigService` to a temporary directory, so tests no longer read or overwrite the real user `settings.json` (previously the UI language persisted by a test could change later results).
- **Network-Dependent Tests Marked**: the free Google Translate tests are tagged `network` and skip gracefully when the engine returns untranslated text (no connectivity), instead of failing the run.
- **Dependency Cleanup**: removed the unused `requests` dependency from `requirements.txt`.
- **Silent Failures Removed**: the 26 `except Exception` blocks that hid problems behind `pass`/`print()` now log with context — configuration read/write (`ConfigService.save()` returns a success flag), translation engine failures (`TranslationService.last_error`, per thread so parallel workers do not race), per-block translation failures (counted in `ProcessingStats.translation_failures`), FFmpeg binary/duration/dimension detection and cleanup failures, i18n formatting errors and PyInstaller path fallbacks.

### Fixed
- **Light theme contrast**: labels rendered white-on-white (~1.0 contrast) in light mode; all inline text now retints to the active theme (WCAG ≥ 3.0 verified offscreen in 6 languages × 2 themes).
- **Unreadable active sidebar tab in light mode**: the active navigation item used a hardcoded light-lavender text (`#C7D2FE`, ~1.1:1) over the primary tint, and its icon and the idle icons used dark-theme defaults below 3:1. Text and icons are now theme-aware (`Styles.NAV_ACTIVE_TEXT_*`, `NAV_ACTIVE_ICON_*`, `NAV_IDLE_ICON_*`): measured on the rendered pixels, the active tab goes from ~1.1:1 to 5.69:1 (light) and 9.39:1 (dark), and idle items reach 4.72–7.20:1.
- **Clipped text across languages**: missing `setWordWrap` on `OptionCard`, `DropZone`, page subtitles, and burn-in captions clipped long German/Portuguese/Italian/English strings; all now wrap and the burn-in dialog auto-sizes per language (620–684 px wide).
- **Burn-in dialog minimum size**: its declared minimum (620 px) could fall below the content-driven `minimumSizeHint` (654 px in English); minimums are now content-derived, so the dialog can always be resized to fit.
- **German license text truncation** on the About page (word wrap + flexible layout).
- **Batch wording** in `README.md` (files, not folders) and `.desktop` alignment in CI packaging (added `GenericName`, `Categories`, `StartupWMClass`, `Keywords`).
- **Test suite reliability**: generated FFmpeg fixture replaces a hardcoded personal path; offline-resilience and conversion tests now assert real outcomes; QMessageBox monkeypatching centralized; the conversion test works on a temporary copy instead of writing into `tests/fixtures/`.
- **Invisible system-dialog controls**: the file dialog's "up one level" and "new folder" buttons rendered with the same color as the dialog background (contrast 1.00–1.02) and the sidebar used amber desktop-theme icons; all system dialog controls now use themed SVG icons (contrast ≥ 10.5).

[1.1.0]: https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.1.0

## [Pre-consolidation] - 2026-09-26

Earliest recorded state of the project, originally entered as a
first `[1.0.0]` entry on this date. It is superseded by the
consolidated 1.0.0 release of 2026-10-18 above and is kept
verbatim as history.

### Added
- **Glassmorphism Desktop UI**: Modern dark theme interface built with PyQt6, featuring responsive split layouts, status indicators, and dedicated workflow sections.
- **Parallel Subtitle Translation**: Multi-threaded translation pipeline using `ThreadPoolExecutor` with automatic CPU-aware thread scaling (`max_workers`).
- **Translation Studio**: Integrated synchronized video preview player with subtitle overlay, timestamp seeking, and dedicated audio/volume controls.
- **Direct Subtitle Editing**: Live inline subtitle block editor with timestamp validation and batch text modifications.
- **Hardsub / Burn-in Video Export**: Subtitle burn-in rendering directly to video via embedded static FFmpeg, supporting customizable fonts, outline, shadow, box backdrops, and proportional font scaling (`PlayResX`/`PlayResY`).
- **Multi-language Support (i18n)**: Native UI localizations for English, Spanish, German, Italian, Portuguese, and Simplified Chinese with automatic system locale detection.
- **Multi-format Conversion**: Seamless conversion and parsing between SRT, VTT, ASS, and plain TXT subtitle transcripts.
- **Automated CI/CD Multiplatform Packaging**: GitHub Actions release pipeline for standalone Windows x64 executable, Linux x86_64 AppImage & tarball, and macOS arm64 DMG.

### Fixed
- Proportional subtitle sizing during video burn-in across arbitrary video resolutions via ASS header scaling.
- Audio playback and synchronization in video preview.
- Linux X11/Mesa hardware acceleration crashes by setting `QT_XCB_GL_INTEGRATION=none`.
- Linux desktop icon visibility by switching from color bitmap emojis to scalable vector SVG icons.
- Subtitle parsing edge cases for single timestamps, unindexed transcripts, and malformed spacing.

[1.0.0]: https://github.com/marodriguezd/SRT4U-Subtitle-Processor/releases/tag/v1.0.0
