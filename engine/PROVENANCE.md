# Provenance

The Blood sources in this directory come from the SRT4U Blood pilot
(`~/workspace/srt4u-blood-pilot/`, December 2026), where the subtitle
core was ported from the Python implementation in `application/`
with byte-for-byte parity against it (cleaner with hand-written
matchers, parsers/formatters for SRT/VTT/ASS/TXT, QA and analytics).
They are vendored here, not copied from any third-party project;
the only external dependency is the `regex` package pinned by
`core/package.lock` to the official Blood repository (tag v0.0.25).
Toolchain: Blood 0.0.25.
