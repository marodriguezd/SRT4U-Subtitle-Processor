# Rust engine — provenance

This crate is the Rust twin of the Blood engine in `engine/`, written
under the sandwich doctrine (Python interface, Blood engine, Rust for
what Blood cannot cover yet — on Windows, the whole engine).

- The twin is ported **from the Blood sources**: `engine/core/*.blood`
  and `engine/job/*.blood` are the tested specification, and their
  suites (`*_tests.blood`, 53 tests) are the parity gate. The Rust
  suites in `core/tests/` and `job/tests/` port those cases one to
  one (52 tests; the one scaffold test in `lib.blood` is not ported).
- Standard library only: the cleaner's matchers are the hand-written
  scanners of `core/handmatch.rs`, exactly as in Blood — no regex
  crate, per the pilot's measurement (hand matchers beat the regex
  engine and match its verdicts).
- Known divergence inherited from the spec: on the line
  `Music: [music] playing` the Blood engine reports spam (its
  combined whole-line pattern fires on the bracketed token mid-line)
  where the Python legacy's `fullmatch` does not. The twin reproduces
  the Blood verdict, as the Blood engine itself ships it.
- Build with `tools/build_engine_rs.py` (cargo test + release build,
  binary placed in `assets/engine/`).
