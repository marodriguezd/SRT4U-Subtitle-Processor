# Release Notes — SRT4U 1.1.1

SRT4U 1.1.1 is a correctness and hardening release: the full 2026-12-14 audit round. No workflow changes: silent wrong answers are gone, the local API no longer exposes server or user paths, and the GUI no longer freezes. Pre-release; the latest stable release remains 1.0.0.

## Fixed

- Truthful results: a file with text but no readable cues fails with a `no_cues_found` issue, not success; ASS style values survive non-canonical `Format:` field orders; `srt4u benchmark` exits 1 when any run failed.
- GUI freezes and stuck dialogs: conversion and preview loading parse on a worker thread; local files over 25 MB are rejected with size and limit named; burn-in cancel no longer blocks the interface; the burn modal cannot close over a live worker; the batch page gains a Cancel button; finished flows free their progress modal.
- API privacy: pipeline results sanitize stage errors; history returns file names, not absolute paths.
- Pipeline and Whisper: `MediaPipeline.run` always returns a result (stage exceptions wrapped as `internal_error`); the Whisper model loads once and is reused.

## Changed

- One burn-in implementation: the pipeline burn-in drives the same worker as the GUI, with progress, cancellation and the configured quality preset.
- uv is now the only Python toolchain. The lock carries FastAPI 0.167.0 and ruff 0.17.7.

## Platform Binaries

Binaries: Windows x64 executable; Linux x86_64 AppImage and tarball; macOS Apple Silicon DMG (no Intel), with SHA-256 checksums (`checksums.txt`) and a CycloneDX SBOM (`sbom.cdx.json`).
