# Release Notes — SRT4U 1.1.1

SRT4U Subtitle Processor 1.1.1 is a correctness and hardening release. It carries the full 2026-12-14 audit round: no workflow changes, but several silent wrong answers are gone, the local API no longer exposes server or user paths, and the GUI no longer freezes or deadlocks on heavy work. Published as a pre-release pending the maintainer's own test of the binaries; the latest stable release remains 1.0.0.

## What's New Since 1.1.0

- **Truthful results**: a subtitle file with text but no readable cues no longer reports success — it records a `no_cues_found` parse issue and processing fails honestly. An ASS file whose style section declares a non-canonical field order no longer gets its style values scrambled on export; the source `Format:` line is honoured. `srt4u benchmark` exits 1 when any run failed instead of always exiting 0.
- **No more GUI freezes on large files**: format conversion and preview loading read and parse on a worker thread instead of the UI thread, and local files over 25 MB are rejected up front with a message that names the size and the limit.
- **API privacy**: pipeline job results sanitize stage-error messages to a stable public text (raw messages could embed server paths), and the history endpoints return only the file name instead of the absolute path — which mattered under `serve --allow-remote`.
- **GUI threading and dialogs**: cancelling a burn-in no longer blocks the interface while FFmpeg shuts down, and the burn modal cannot close over a live worker; the batch page gains a working Cancel button; fast clean runs with the same progress modal and cancellation as the main flow; finished flows free their progress modal instead of leaving it lingering.
- **Pipeline and Whisper**: `MediaPipeline.run` now always returns a result — an unexpected stage exception is wrapped as an `internal_error` entry instead of propagating — the Whisper model is loaded once and reused across files instead of being re-parsed per file, and the transcription page probes Whisper availability on a worker thread.
- **One burn-in implementation**: the pipeline's headless burn-in drives the same worker as the GUI (single FFmpeg command, progress, cancellation) and honours the configured quality preset; the spam matcher cache is keyed by pattern content, and preview exports report write failures with a proper error dialog.
- **Toolchain**: uv is now the only Python toolchain (no pip, no `requirements.txt`), and the lock carries FastAPI 0.167.0 and ruff 0.17.7.

## Platform Binaries

Automated GitHub Actions builds produce standalone binaries, published with SHA-256 checksums (`checksums.txt`) and a CycloneDX SBOM (`sbom.cdx.json`):
- Windows: x64 standalone executable.
- Linux: x86_64 AppImage and portable tarball.
- macOS: Apple Silicon (arm64) DMG. Intel x86_64 Macs are not supported.
