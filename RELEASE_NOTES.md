# Release Notes — SRT4U 1.1.0

SRT4U Subtitle Processor 1.1.0 is a maintenance and hardening release of the local-first desktop, CLI, and REST API platform for subtitle translation, cleaning, format conversion, deterministic quality assurance, and video burn-in. No user workflow changes; the release consolidates the full post-1.0.0 audit: platform upgrade, dependency security, reproducible installs, and provider cleanup.

## What's New Since 1.0.0

- **Python 3.14 platform**: the supported runtime floor is now Python 3.14 (the current stable line); CI runs 3.14 throughout and the `tomli` backport is gone.
- **Dependency security**: FastAPI floor raised to `>=0.163.2` (GHSA-f56c-v883-vx8r; the lock resolves 0.166.0) on top of the earlier `>=0.162` / `python-multipart >=0.0.30` CVE floors. The documented 500 MB API upload cap is unchanged and re-verified.
- **Reproducible installs**: `uv.lock` pins the full dependency set with hashes; CI installs with `uv sync --locked`, and every release now ships a CycloneDX SBOM (`sbom.cdx.json`) generated from that lock. A `THIRD_PARTY_NOTICES.md` inventory ships with the project and inside the packaged binaries.
- **Visible provider fallback**: when a configured provider fails and a fallback answers, the result now carries a visible `fallback_notice` instead of silently switching engines.
- **Masked API keys**: DeepL and OpenAI key fields in Settings are password-masked with a show/hide toggle.
- **CLI parity**: `analyze` and `qa` accept `--db` like the other subcommands, and the API runs their CPU-bound work off the event loop (`asyncio.to_thread`).
- **Whisper supply chain**: every transcription model is pinned to a verified Hugging Face revision, and the transcribe endpoint announces the model in its 202 response before any large download.
- **Leaner Google provider**: the unmaintained `deep-translator` dependency (and its `requests`/`beautifulsoup4` transitives) is removed; Google translation uses SRT4U's own urllib integration, so every request is bounded by a 10-second timeout.
- **PyQt6 range extended to `<6.13`** (6.12.1 verified), with a CI compatibility job that continuously revalidates both the minimum and the maximum supported versions.

## Platform Binaries

Automated GitHub Actions builds produce standalone binaries, published with SHA-256 checksums (`checksums.txt`):
- Windows: x64 standalone executable.
- Linux: x86_64 AppImage and portable tarball.
- macOS: Apple Silicon (arm64) DMG. Intel x86_64 Macs are not supported.
