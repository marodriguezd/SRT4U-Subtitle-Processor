# Release Notes — SRT4U 1.2.0

SRT4U 1.2.0 is the sandwich release: the subtitle engine now runs natively on every platform. Linux and macOS use the Blood engine; Windows uses its Rust twin, ported from Blood and held to the same job contract. Both pass a byte-for-byte parity battery against the Python reference, which remains the interface and the fallback on every platform.

## Changed

- The engine now serves ASS in full, alongside SRT, VTT and TXT. ASS parsing was completed in the engine — escaped braces, style remapping, empty documents — and verified by an 88-case parity battery run across the Python, Blood and Rust implementations.
- Windows: the build compiles the Rust engine and ships it inside the executable, so the new `.msi` installer is the complete sandwich. The portable `.exe` remains the pure Python route.
- Linux: `.deb` and `.rpm` packages join the AppImage and the tarball, all built from the same binary in the same job.
- Cleaner: a bracketed music token such as `[music]` or `(music)` now counts as spam anywhere in the line, in the Python path as well — the engine's standard, applied consistently.
- Documentation: the README opens with the two run routes (pure Python, or the compiled sandwich), and `BUILDING.md` carries the one general build recipe.

## Platform Binaries

Binaries: Windows x64 `.msi` installer and portable `.exe`; Linux x86_64 AppImage, `.deb`, `.rpm` and tarball; macOS Apple Silicon (arm64) DMG. Intel x86_64 Macs are not supported. SHA-256 checksums in `checksums.txt`; SBOM in `sbom.cdx.json`.
