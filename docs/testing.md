# Testing — deterministic suite and opt-in integrations

SRT4U separates its tests into a deterministic suite (the one CI runs on every
change) and opt-in integration suites that need Internet access, the
downloaded transcription runtime/model or local media fixtures. A skipped
test is never a pass: any
path run without its prerequisites stays explicitly unverified.

## Default (deterministic) suite

```bash
pytest tests/ -q -m "not network"                          # same selection as CI
pytest tests/ -q -m "not network" --cov=application --cov-report=term-missing
```

- Never contacts the network and never needs API keys, transcription models or media.
- Translation providers run against mocked HTTP in
  `tests/test_translation_providers.py` (protocol, error normalization,
  retries, secrets never logged).
- GUI tests use `QT_QPA_PLATFORM=offscreen`; the screenshot gallery smoke test
  (`tests/test_screenshot_tool.py`) regenerates the full 74-shot,
  7-language gallery in a subprocess.
- The coverage floor lives in `[tool.coverage.report]` (pyproject.toml).

## Network-marked tests

```bash
pytest tests/ -q -m network
```

Three tests carry the `network` marker; none of them needs API credentials:

| Test | Needs | Notes |
|---|---|---|
| `tests/test_translation_free.py::test_free_google_translation` | Internet | keyless Google free tier; skips itself when offline |
| `tests/test_translation_free.py::test_parallel_vs_sequential_subtitles_translation` | Internet | same free tier, parallel vs sequential |
| `tests/test_e2e_real_media.py::test_04_free_translation_engine_on_real_subtitles` | Internet + media fixture | also skipped when `SRT4U_E2E_MEDIA` is unset |

DeepL, OpenAI-compatible and Ollama endpoints are covered deterministically
with mocked HTTP; live calls against those configurable providers are not part
of any suite and remain a manual maintenance activity (for example through the
`benchmark` CLI with real credentials).

### Manual workflow

The `Integration Tests (manual)` workflow (`.github/workflows/integration.yml`,
`workflow_dispatch` only) runs the network selection on a GitHub runner. It
never triggers on push, pull request or tags, and it does not publish
anything.

## Real Cohere inference (opt-in)

Prerequisites: a local media file with a human-verified reference (subtitle
or plain text) and network access for the one-time download of the pinned
CrispASR runtime and the Cohere model (~740 MB; more on Linux with CUDA).
The run is the declared-backend evidence check as much as a quality check:
it fails unless the runtime declares the expected backend.

```bash
SRT4U_TEST_REAL_COHERE=1 SRT4U_TEST_MEDIA=/path/clip.wav \
  SRT4U_TEST_REFERENCE=/path/reference.srt \
  SRT4U_TEST_EXPECT_BACKEND=cuda \
  python -m pytest tests/test_transcription_cohere_real.py -q -s
```

Environment variables:

- `SRT4U_TEST_REAL_COHERE=1` — required opt-in switch.
- `SRT4U_TEST_MEDIA` — local audio/video file.
- `SRT4U_TEST_REFERENCE` — verified `.srt`/`.vtt`/`.txt` reference for the WER.
- `SRT4U_TEST_MAX_WER` — word-error-rate ceiling, default `0.08` (the desktop
  ASR study measured 1.99 % ES / 4.08 % EN on its reference corpus).
- `SRT4U_TEST_EXPECT_BACKEND` — optional; the declared backend must match.
- `SRT4U_TEST_LANGUAGE`, `SRT4U_TEST_DEVICE` — optional run settings.

Without the opt-in switch the test is skipped, never passed. The first
execution of this check is pending the measurement session on the reference
laptop (piece P0 of the ASR chain).

## Real Marian inference (opt-in)

Prerequisites: the `[translation]` extra installed, a sentence-aligned
source/reference text pair (one sentence per line, like the TED2020 sample
of the translation study), and network access for the one-time download
of the pinned model pair (~160 MB for EN→ES). The test drives the real
`MarianProvider` over the sample and asserts the study's chrF floor.

```bash
SRT4U_TEST_REAL_MARIAN=1 SRT4U_TEST_MARIAN_SOURCE=/path/sample.en.txt \
  SRT4U_TEST_MARIAN_REFERENCE=/path/sample.es.txt \
  python -m pytest tests/test_translation_marian_real.py -q -s
```

Environment variables:

- `SRT4U_TEST_REAL_MARIAN=1` — required opt-in switch.
- `SRT4U_TEST_MARIAN_SOURCE` / `SRT4U_TEST_MARIAN_REFERENCE` — the aligned
  sample pair (source EN, reference ES).
- `SRT4U_TEST_MARIAN_MIN_CHRF` — chrF floor, default `65.0` (the desktop
  translation study measured 68.23 for EN→ES cue by cue; the floor leaves
  room for CPU quantization differences).

Without the opt-in switch the test is skipped, never passed.

## Real-media end-to-end (opt-in)

Prerequisites: the external `ffmpeg` and `ffprobe` executables on `PATH`
(burn-in and metadata inspection invoke the binaries directly) and a fixture directory with
exactly these files:

- `S1pK5hmTzkE_1min.mp4` — 1920×1080, 60 fps, with audio, 60 s.
- `S1pK5hmTzkE_1min.srt` — 25 cues with overlaps and a 1 s gap.

```bash
SRT4U_E2E_MEDIA=/path/to/media python -m pytest tests/test_e2e_real_media.py -q
```

The whole module is skipped when either file is missing. It exercises parsing,
cleaning, translation, cross-format conversion, video metadata, ASS
generation, real burn-in and the GUI flows on genuine media; one of its tests
is network-marked (free Google translation).

## Coverage matrix

| Area | Deterministic suite | Opt-in | Live/real path exercised by |
|---|---|---|---|
| Parsing, cleaning, QA, analytics, conversion | yes | — | default suite |
| Translation protocol, errors, retries | yes (mocked HTTP) | — | default suite |
| Google free tier | — | `-m network` | manual run or manual workflow |
| DeepL / OpenAI-compatible / Ollama live calls | — | not covered | manual run with real credentials |
| Transcription service wiring (fake backend) | yes | — | default suite |
| Cohere provider wiring (stub binary) | yes | — | default suite |
| Real Cohere inference | — | `SRT4U_TEST_REAL_COHERE=1` | manual run (runtime + model download) |
| Marian provider wiring (fake runtime) | yes | — | default suite |
| Real Marian inference | — | `SRT4U_TEST_REAL_MARIAN=1` | manual run (model download) |
| Real media pipeline + burn-in | — | `SRT4U_E2E_MEDIA` | manual run (media fixture) |
| Windows/Linux/macOS packaging + launch smoke | CI builds | — | `Build & Release Multiplatform` |
