# Release Notes — SRT4U 1.3.0

SRT4U 1.3.0 is the local-first release: transcription and translation run on your machine, audit backlog included. Nothing you subtitle leaves the computer.

## Changed

- Transcription is local with Cohere Transcribe 2.0 Nano, run by the pinned CrispASR binary. Runtime and model download once, pinned by version and SHA-256, on first use. Speech is routed over a silence map, each segment carries its detected language, and the backend that ran (CUDA, Vulkan or CPU) is declared on every surface. Hot words bias decoding and correct the transcript per language, with every correction recorded.
- Translation is local with Marian (opus-mt, one pinned model per pair, downloaded on first use), in sentence units of up to three cues. An optional Qwen polish layer (off by default) refines register afterwards. The remote providers — Google, DeepL, OpenAI-compatible — are removed; an old settings file naming one resolves to Marian.
- The audit backlog lands: retiming (shift, scale, frame-rate conversion), extraction of embedded tracks, merge and split, Studio cue-time editing with find & replace, one-click repair of safe QA findings, ASS export for transcription and pipeline, and persisted theme and Home toggles.
- A permanent parity battery holds every surface — GUI, CLI, API, pipeline — to the same output for the same input.

## Platform Binaries

Binaries: Windows x64 `.msi` installer and portable `.exe`; Linux x86_64 AppImage, `.deb`, `.rpm` and tarball; macOS Apple Silicon (arm64) DMG. Intel x86_64 Macs are not supported. SHA-256 checksums in `checksums.txt`; SBOM in `sbom.cdx.json`.
