# About SRT4U

**SRT4U Subtitle Processor** is a local-first desktop and headless tool to
translate, clean, convert, analyze and burn in subtitle files. Processing
runs on your own machine: the base install works offline except for the
translation provider you explicitly choose, and no account or paid service
is required — the free Google Translate tier needs no API key.

## What it does

- **Translate** subtitles with interchangeable providers: Google Translate
  (free tier, zero setup), DeepL (Free and Pro keys) and any
  OpenAI-compatible endpoint (OpenAI, Ollama, OpenRouter). Errors are
  normalized, retries are opt-in, and fallbacks are explicit — if a fallback
  provider produces your translation, the app tells you.
- **Clean** subtitle files automatically: advertising, channel credits and
  musical markers are stripped while dialogue and formatting tags are
  preserved.
- **Convert** between SubRip (`.srt`), WebVTT (`.vtt`), SubStation Alpha
  (`.ass`/`.ssa`) and plain text (`.txt`), and edit translations in a
  side-by-side studio synchronized with a built-in video player.
- **Burn in** subtitles directly into video (MP4, MKV, WebM, …) with
  adjustable font size, colour and reading boxes, scaled from 480p to 4K.
- **Transcribe** audio and video locally with Whisper (optional extra):
  models are never bundled — they download once, at a pinned revision, on
  first use — and the resulting subtitles flow into cleaning, analytics,
  QA, translation and burn-in.
- **Analyze and validate** subtitles with grouped content/timing/quality
  metrics and deterministic, rule-based QA (no AI judging), plus
  reproducible translation benchmarks with JSON/CSV reports.
- **Chain everything** in an end-to-end media pipeline: transcription →
  cleaning → analytics → QA → optional translation → final QA → export →
  optional burn-in, with per-stage status and strict QA gates.
- **Remember** every run in a local SQLite history with aggregate metrics
  only — subtitle texts, transcripts, media and API keys are never stored.

Three front-ends share the same core: a PyQt6 desktop application (7 UI
languages: English, Spanish, Portuguese, German, Italian, French and
Simplified Chinese, with dark/light glass themes), a headless CLI
(`srt4u`, 8 subcommands) for batch and scripted work, and an optional local
REST API (`/api/v1`, OpenAPI-documented, bound to localhost by default)
for integrations.

## Technology

Python 3.14+ with PyQt6 for the desktop interface. Translation providers
sit behind a registry and are interchangeable; transcription uses
`faster-whisper` (optional `[transcription]` extra); the REST API uses
FastAPI (optional `[api]` extra); burn-in uses FFmpeg. Dependencies are
pinned in a hashed `uv.lock`, releases ship with a CycloneDX SBOM and
SHA-256 checksums, and packaged binaries are built by GitHub Actions for
Windows (`.exe`), Linux (AppImage and tarball) and macOS (`.dmg`, Apple
Silicon).

## Status and licence

Current release: **1.1.0**, published as a pre-release pending final
device testing; the latest stable release is 1.0.0. The full feature list
and installation instructions are in `README.md`, and per-area guides live
in `docs/`.

SRT4U Subtitle Processor is free software, licensed under the
**GNU General Public License v3.0 only (GPL-3.0-only)** — see `LICENSE`.
Third-party components and their licences are listed in
`THIRD_PARTY_NOTICES.md`.
