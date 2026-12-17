# Release Notes — SRT4U 1.1.2

SRT4U 1.1.2 is a visual release: the interface adopts Verdigris, the fleet-wide theme sampled from Project Mountain's real render. No workflow changes: every screen, dialog and control keeps its place and behavior, rendered in the new scheme. Pre-release; the latest stable release remains 1.1.1.

## Changed

- Verdigris dark scheme: slate background #11131A, cards #1A1B23, primary green #A5D48B, mint secondary #85D7AE and warm orange tertiary #FFB86A replace the indigo and violet glass palette across the main window, system dialogs, badges and the burn-in flow.
- Selected navigation and list states now sit on the deep green primary container #295017 with its matching light text, and primary buttons carry dark text on the green gradient for legibility.
- The light scheme is re-derived from the same Verdigris seed with Material 3 tonal roles, replacing the indigo-tinted light palette.
- One dialog test now follows the palette's declared selection text color instead of a frozen literal, so future re-themes stay testable.

## Platform Binaries

Binaries: Windows x64 executable; Linux x86_64 AppImage and tarball; macOS Apple Silicon (arm64) DMG. Intel x86_64 Macs are not supported. SHA-256 checksums in `checksums.txt`; SBOM in `sbom.cdx.json`.
