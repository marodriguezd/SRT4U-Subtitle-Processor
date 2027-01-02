# SRT4U — Engineering Manual

Normative and deterministic: every rule names its mechanism (a Gauntlet
step, a test, a lint family, a CI job). A rule with no mechanism ends with
*(Discipline only — no automated check.)* — believe the marker, not the
tone. If this manual and the code disagree, the code wins and the manual
is corrected in the same task.

Last rewritten from the code as of **11 December 2026** (version 1.1.0).

## 1. The repository and where everything lives

SRT4U is a local-first desktop + headless tool to translate, clean,
convert, analyze and burn in subtitle files (`.srt`, `.vtt`, `.ass`,
`.ssa`, `.txt`), with local Cohere transcription and an
end-to-end media pipeline. Three front-ends share one service core: the
PyQt6 GUI, the headless CLI and an optional local REST API. Licence:
GPL-3.0-only (`LICENSE`); public description: `ABOUT.md`.

| What | Exact path |
|---|---|
| This manual / public description | `AGENTS.md` · `ABOUT.md` · `README.md` (+ 5 translations) · `BUILDING.md` (the one build recipe) |
| Changelog / release body | `CHANGELOG.md` · `RELEASE_NOTES.md` |
| Licence / third-party notices | `LICENSE` · `THIRD_PARTY_NOTICES.md` |
| Version + dependency source of truth | `pyproject.toml` |
| Runtime version source | `application/version.py` (`APP_VERSION`) |
| Pinned, hashed dependency record | `uv.lock` |
| Python toolchain (only) | `uv` — `pyproject.toml` + `uv.lock`; no pip, no `requirements.txt` |
| Lint configuration | `ruff.toml` |
| The gate (local + CI) | `tools/gauntlet.py` |
| Release tag gate | `tools/release_check.py` |
| CI + release pipeline | `.github/workflows/build.yml` |
| Manual integration workflow | `.github/workflows/integration.yml` |
| Product documentation | `docs/` (`manual`, `cli`, `api`, `analytics`, `qa`, `transcription`, `pipeline`, `database`, `providers`, `benchmarking`, `benchmark_analysis`, `dependency-locking`, `testing`) |
| Benchmark analysis layer | `analysis/` · `notebooks/` |

Layout: `main.py` is the desktop entry point; `application/cli.py` is the
`srt4u` CLI (11 subcommands: `process`, `analyze`, `qa`, `benchmark`,
`history`, `transcribe`, `extract`, `merge`, `split`, `pipeline`, `serve`); `application/api/` is the
optional FastAPI layer (`app.py:create_app()`, `API_PREFIX = "/api/v1"`,
13 OpenAPI paths); `application/services/` is the domain core;
`application/ui/` is the PyQt6 front-end (no business logic); `tests/` is
the suite, with fixtures under `tests/fixtures/`.

`analysis/` is a supported offline tool, not part of the shipped app:
nothing in `application/` or `main.py` imports it. It analyzes
TranslationBenchmark exports (stdlib core; pandas/matplotlib are
optional bridges for the `plot_*` helpers) and is covered by
`tests/test_benchmark_analysis.py`. Keep it working when the benchmark
export format changes.

Two things deliberately do **not** live in this repository: temporal agent
work (`.agents/`, git-ignored) and the known-accepted tech-debt register
(an internal document kept locally, git-ignored, never committed).
Enforcement, for the in-repo half:
`tests/test_guardrails.py::test_no_agent_diary_files_in_the_tree`.

## 2. Hard prohibitions

- NEVER edit `uv.lock` by hand; regenerate with `uv lock` after any
  dependency change. Enforcement: CI installs with `uv sync --locked`
  (build.yml, job `test`) and
  `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`.
- NEVER write into `tests/fixtures/` (fixtures are frozen). Enforcement:
  Gauntlet step 0 fails on any change under `tests/fixtures/`
  (`tools/gauntlet.py`, run by CI job `test`).
- NEVER commit directly to `main`; every change arrives through a task
  branch and a pull request (§12). Enforcement: GitHub branch protection
  on `main` (approving review + required status checks).
- NEVER commit agent scratch (`.agents/`), secrets, API keys or built
  binaries. Enforcement, for the paths: `.gitignore` covers `.agents/` and
  the local tech-debt register (`git check-ignore` resolves both); secrets
  and binaries are *(Discipline only — no automated check.)*
- NEVER add a runtime dependency when the standard library can do the
  job, and never add one without updating, in the same task:
  `pyproject.toml`, `uv.lock` (via `uv lock`) and
  `THIRD_PARTY_NOTICES.md` with the licence
  verified at its source. Enforcement, for the mechanical half:
  `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`
  and `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`;
  the notices update is *(Discipline only — no automated check.)*
- NEVER rewrite dated historical records: published `CHANGELOG.md`
  entries, past `RELEASE_NOTES.md` and audit notes describe their moment.
  *(Discipline only — no automated check.)*
- NEVER mark a GitHub release as Latest, or promote a pre-release,
  without Miguel's own test and approval (§13). The pipeline cannot do it
  for you: releases are born pre-releases (Enforcement: `prerelease: true`
  in build.yml, job `release`, asserted by
  `tests/test_coherence.py::test_release_workflow_gates_publication_on_tag_validation`);
  the promotion itself is Miguel's manual act.
  *(Discipline only — no automated check.)*
- NEVER disguise a behaviour change as cleanup, and never introduce new
  abstraction layers, services or infrastructure (microservices, brokers,
  auth systems, cloud) that the product does not already have, unless
  Miguel explicitly requests them. *(Discipline only — no automated check.)*

## 3. The Gauntlet — the one gate, local and CI

```bash
uv run python tools/gauntlet.py     # or: .venv/bin/python tools/gauntlet.py
```

One command, six steps, stop at first failure. CI runs exactly this:
build.yml job `test` invokes `tools/gauntlet.py` after its locked install.
Before the Gauntlet, the test job and the Linux and macOS build jobs build
the bundled Blood binaries (sources in `engine/`, Blood 0.0.25) through
the steps in build.yml, which run the engine's own test suite and
`tools/build_engine.py`; the binaries land in `assets/engine/` and ship
via the existing PyInstaller data list. Alongside the engine
(`srt4u-engine`, the v1 job contract) the same script builds the
companion tools binary (`srt4u-tools`, one subcommand per migrated
utility — `retime`, `extract`, `merge`, `split`, `edit` and `repair` today — with the Python
implementation kept as reference and fallback under the same
parity discipline). The Linux
AppImage job first installs Clang 18 (its ubuntu-22.04 base ships
Clang 15; Blood requires 16+). The Windows build ships the engine
through the Rust twin: Blood 0.0.25 publishes no Windows toolchain
(macOS arm64 and Linux only), so the Windows job builds `engine-rs/`
with the runner image's Rust toolchain via `tools/build_engine_rs.py`
before PyInstaller runs, and the binary lands in the same
`assets/engine/`. The tools binary has no Windows build and no Rust
twin: on Windows the migrated utilities run on the Python
implementation, with the same results. The
architecture (Miguel, 2026-12-29): Python for the interface, Blood for
everything else it can cover, and whatever Blood cannot do yet goes to
Rust where Rust can. Blood is fully functional on Linux and macOS; the
Rust layer is written once and shared by all three platforms — on
Windows it covers the whole engine as Blood's twin (same job contract,
same byte-for-byte parity gate, not a stopgap), and on Linux and macOS
it covers the pieces designated portable to Rust — so the engine is
fully functional on all three platforms until Blood reaches Windows
and relieves the twin. The application never requires the binary:
without it, the Python implementation computes the same results
(byte-for-byte parity is the engine's admission gate).

| Step | Gate |
|---|---|
| 0 | Fixture guard: `git status --porcelain -- tests/fixtures/` must be empty |
| 1 | `ruff format --check .` |
| 2 | `ruff check .` (families in `ruff.toml`) |
| 3 | Type check: `tools/typecheck.py` (mypy over `application/`, strict flags in `pyproject.toml`) |
| 4 | Full suite: `pytest tests/ -q -m "not network"` + coverage floor (`--cov-fail-under=62`) |
| 5 | Guardrails, visible on their own: `tests/test_coherence.py`, `tests/test_comment_hygiene.py`, `tests/test_guardrails.py` |

- All steps green before a task is reported done; GUI tests run headless
  (`QT_QPA_PLATFORM=offscreen`, set by the script when unset).
- Every run writes a timestamped phase log to `gauntlet.log` in the repo
  root (one line at each step's start and end, plus the verdict); CI
  uploads it as an artifact on every run, pass or fail. The log is
  visibility only — the command, its checks and its order do not change.
- Known-flake protocol (step 4): the only known flake is
  `tests/test_burn_in_concurrency.py::test_burn_in_worker_destination_collision`
  (timing-sensitive, named in `tools/gauntlet.py`). If it is the ONLY
  failure, the script re-runs its file solo and reports both results; the
  step passes only if the solo run is green.
- Coverage of `application` stays at or above the 62 % floor (branch
  coverage). Enforcement: `fail_under = 62` in `pyproject.toml`, the flag
  inside `tools/gauntlet.py` step 3, and
  `tests/test_hardening_portfolio.py::test_coverage_floor_is_configured_and_realistic`.
- Version-adjacent changes (version bump, release tooling, workflow
  release steps) also run `python tools/release_check.py v<version>` and
  require exit code 0. Enforcement:
  `tests/test_coherence.py::test_release_gate_cli_exit_codes`.

## 4. Architecture — every invariant with its enforcement

- One version chain: `pyproject.toml` is authoritative;
  `application/version.py` re-exports it as `APP_VERSION`; CLI
  `--version`, API metadata/OpenAPI/health and the GUI version pill in all
  six catalogs derive from it; the version literal lives in no runtime
  module other than `application/version.py`. Enforcement:
  `tests/test_coherence.py::test_single_product_version_everywhere` and
  `tests/test_coherence.py::test_runtime_version_literal_lives_only_in_single_source`.
- History store is schema v3 (migration 3 adds `parse_issues`); this
  manual and `docs/database.md` describe v3. Enforcement:
  `tests/test_coherence.py::test_current_docs_describe_history_schema_v3`.
- The served OpenAPI is a contract: `ProcessResultModel` exposes
  `parse_issues` as an array of `ParseIssueModel`, and
  `JobStatusResponse.result` is the documented nullable union of the
  result models. Enforcement:
  `tests/test_coherence.py::test_api_contract_declares_parse_issues_in_openapi`
  and `tests/test_coherence.py::test_api_contract_documents_job_result_shape`.
- History operation names are one set everywhere — `process`, `analyze`,
  `qa`, `benchmark`, `transcription`, `pipeline`, `extraction`, `merge`,
  `split`. Enforcement:
  `tests/test_coherence.py::test_history_operations_coherent_cli_api`.
- The banned colloquial Spanish burn-in term never appears in
  `application/`; the product term is "burn-in". Enforcement:
  `tests/test_coherence.py::test_burn_in_terminology_no_quema_in_cli_api`.
- No stale owner-location references in product code or `docs/`; the
  author location is Sevilla in every catalog. Enforcement:
  `tests/test_coherence.py::test_no_madrid_references_in_product` and
  `tests/test_coherence.py::test_author_location_is_sevilla_everywhere`.
- The core works without Qt: parsing, cleaning, analytics, QA, history,
  providers and CLI processing never create a Qt application, and
  analytics/analyze/QA run with PyQt imports blocked. Enforcement:
  `tests/test_analytics_headless.py::test_analyze_and_qa_run_when_pyqt_imports_are_blocked`
  and `tests/test_analytics_headless.py::test_analytics_service_imports_without_pyqt6`.
- Only two service modules import PyQt6 at module level
  (`application/services/i18n_service.py`,
  `application/services/video_burner_service.py`); headless burn-in loads
  the burner only when requested. Enforcement:
  `tests/test_guardrails.py::test_only_two_service_modules_import_pyqt6_at_module_level`.
- Front-ends stay thin: GUI, CLI and API hold no business logic, and they
  never import a concrete provider class — dispatch goes through the
  registry and services. Enforcement, for the import boundary:
  `tests/test_guardrails.py::test_front_ends_never_import_concrete_provider_classes`;
  fixing a bug once, in the service layer, is
  *(Discipline only — no automated check.)*
- Long GUI work runs in `QThread` workers with cooperative cancellation
  and a progress modal that shows real stages, never invented
  percentages. *(Discipline only — no automated check.)*
- The Verdigris surfaces follow the Neon design preview exactly
  (owner decision 2026-12-29, "fix everything"): surfaces are opaque,
  and clickable shapes are Lamé superellipses painted by
  `application/ui/lame.py` (one painter mechanism, no per-widget
  geometry), including the switch (`ModernToggle` renders the designed
  44x24 Lamé track with a squircle thumb — the 2026-12-23 capsule
  exception is retired). This supersedes the 2026-12-23 D1 tint-style
  note: where the preview and the older note disagree, the preview
  wins. *(Discipline only — no automated check.)*

## 5. Dependencies and the lockfile

- Python floor is `>=3.14` (`pyproject.toml`); 3.14 is the reference
  interpreter in every CI job. Enforcement: job "Compatibility (minimum
  Python)" in build.yml runs the pyproject-reading guards on 3.14, and
  `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`
  pins the lockfile's `requires-python` to the declared floor.
- Deliberate idiom on that floor: multi-exception clauses are written
  bare, `except A, B:` (PEP 758), never parenthesized. `ruff format`
  with `target-version = "py314"` (`ruff.toml`) canonicalizes the bare
  form and rewrites parentheses away, so the formatter enforces the
  idiom mechanically. Do not "fix" these clauses for readability, and
  do not lower the floor without revisiting this: the bare form is a
  syntax error below 3.14. (Verdict of the 2026-12-25 sweep, D1.)
- The base install is exactly the desktop stack (`PyQt6>=6.6.1,<6.13`),
  declared only in `pyproject.toml` (there is no `requirements.txt`;
  uv is the only Python toolchain) and the `desktop` extra is an exact
  alias. Enforcement:
  `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`.
- The `[api]` extra declares `fastapi>=0.163.2` (floor is
  GHSA-f56c-v883-vx8r, fixed in 0.163.2; the lock resolves 0.166.0),
  `uvicorn>=0.30`, `python-multipart>=0.0.30`, `httpx>=0.27`; FastAPI has
  no upper cap. Enforcement: every locked version must fall inside its
  declared range —
  `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`.
- There is no transcription extra: the Cohere engine is the downloaded
  CrispASR companion binary, not a Python dependency, and FastAPI may not
  leak into the base list. Enforcement:
  `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`.
- The `[translation]` extra declares the local Marian runtime:
  `ctranslate2>=4.9.5,<5` and `sentencepiece>=0.2.3,<0.3`. It is the one
  sanctioned home of CTranslate2 (see §7); the base install stays free
  of it. Enforcement:
  `tests/test_guardrails.py::test_faster_whisper_is_not_part_of_the_product`.
- `uv.lock` is the pinned, hashed record (format version 1, SHA-256 per
  artifact) of every direct dependency — base, all extras and the `build`
  group, all platforms. Enforcement:
  `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`.
- CI installs from the lockfile, never from ranges:
  `uv sync --locked --extra api --extra dev --extra translation`. Enforcement:
  `tests/test_coherence.py::test_ci_test_job_installs_from_the_lockfile_not_ranges`.
- The three build jobs install the lock plus the pinned `build` group
  (`pyinstaller==6.22.3`, `pillow==13.0.0`) with
  `uv sync --locked --no-dev --group build --extra translation`, so the
  packaged app carries the Marian runtime; build tools are never runtime
  dependencies. Enforcement:
  `tests/test_coherence.py::test_ci_build_jobs_install_from_lockfile_with_pinned_build_tools`.
- The declared PyQt6 bounds are verified: job "Compatibility (minimum
  PyQt6)" pins the `pyproject.toml` minimum exactly and runs the full
  suite; job "Compatibility (maximum PyQt6)" installs the newest PyQt6
  under the `<6.13` cap and runs the full suite. Enforcement: both jobs in
  build.yml, plus
  `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`.
- Third-party GitHub Actions are pinned to full commit SHAs (tag as a
  trailing comment); Dependabot opens weekly PRs for Actions and uv.
  Enforcement: `tests/test_hardening_portfolio.py::test_ci_actions_are_pinned_to_shas`
  and `tests/test_hardening_portfolio.py::test_dependabot_covers_actions_and_uv`.
- Binary downloads are pinned by version, never a moving tag:
  `FFMPEG_VERSION` (`b6.1.1`) and `APPIMAGETOOL_VERSION` (`1.9.1`) in
  build.yml. Enforcement:
  `tests/test_coherence.py::test_ci_pins_static_ffmpeg_version`.

## 6. Localization

- Exactly six UI catalogs — a closed set: `es`, `en`, `de`, `fr`, `it`,
  `zh-CN` — with identical key sets, no empty values, and `{placeholder}`
  sets that survive translation. Enforcement:
  `tests/test_coherence.py::test_i18n_key_parity_and_no_empty_values` and
  `tests/test_coherence.py::test_format_placeholders_survive_translation`.
- The Transcribe and Pipeline pages are genuinely translated, never an
  English fallback. Enforcement:
  `tests/test_coherence.py::test_transcribe_pipeline_pages_are_translated_not_fallback`.
- User-visible prose goes through `application/services/i18n_service.py`
  (`t()` in the GUI): no hardcoded prose literal reaches `QLabel`,
  `setText` or `setWindowTitle`. Enforcement:
  `tests/test_guardrails.py::test_ui_text_calls_receive_no_hardcoded_prose`.
  Spanish reference forms are es-ES. *(Discipline only — no automated check.)*
- No emojis in the UI (Qt/X11 FreeType limitation); icons are SVG via
  `application/ui/icons.py`. The `♪/♫` characters in cleaning patterns are
  functional, not UI. Enforcement:
  `tests/test_guardrails.py::test_no_emojis_in_ui_sources`.

## 7. Translation providers

- `TranslationService` dispatches through `ProviderRegistry` to
  `MarianProvider` — the only registered translation provider — and the
  requested provider is preserved in the metrics.
  Enforcement: `tests/test_translation_providers.py::test_registry_registers_marian_and_creates_valid_provider`.
- **Marian is the default provider on every surface** (P4, 2027-01-01):
  local CTranslate2 inference over one pinned opus-mt model per language
  pair, in `application/services/translation_marian.py` — the only module
  that may import `ctranslate2` or `sentencepiece`. Models are never
  bundled: each pair downloads on first use at a pinned revision with a
  pinned SHA-256 per file, after telling the user, and a cached pair is
  only accepted when the marker, the sizes and a re-hash of `model.bin`
  all match. Enforcement:
  `tests/test_translation_marian.py::test_marian_catalogue_is_complete_and_well_formed`,
  `tests/test_translation_marian.py::test_marian_acquisition_verifies_hash_and_caches`
  and `tests/test_translation_marian.py::test_marian_cache_rejects_a_corrupted_model`.
- Marian translates **sentence units**: consecutive cues are grouped up
  to `marian_unit_size` (1–3, configurable in Settings; the default is
  the size measured best on the TED2020 EN→ES corpus, recorded in
  `docs/providers.md`) without crossing a sentence end, translated as
  one string, and split back over the cues; a unit that cannot be split
  without emptying a cue falls back to cue-by-cue translation *inside
  the unit*. Enforcement:
  `tests/test_translation_marian.py::test_form_units_respects_sentence_ends_and_cap`
  and `tests/test_translation_marian.py::test_translate_batch_uses_the_group_path`.
- There are no remote translation providers: Google, DeepL and the
  OpenAI-compatible provider were removed on 2027-01-02 by Miguel's
  decision, and translation is local-only. No provider carries a
  default fallback, so Marian's failures surface as typed errors. A
  persisted `preferred_engine` naming a removed provider resolves to
  Marian in the GUI (a declared benign correction, never an opaque
  error); explicitly requesting an unregistered provider is a typed
  configuration error (API 422). Enforcement:
  `tests/test_guardrails.py::test_remote_translation_providers_are_not_part_of_the_product`,
  `tests/test_translation_marian.py::test_marian_has_no_silent_fallback`,
  `tests/test_theme_toggle_persistence.py::test_removed_engine_in_old_settings_resolves_to_marian`
  and
  `tests/test_deep_audit_network_gui.py::test_api_rejects_unknown_provider_with_422`.
- The **Qwen polish layer** (P4b, 2027-01-02) is not a provider: it is
  an optional layer in `application/services/translation_polish.py`,
  off by default (`polish_enabled`), that refines the register of
  Marian's output with a local Qwen3.5-4B served by a pinned llama.cpp
  `llama-server` — never a from-scratch translation, never another
  engine, and cue timings are never touched. Because its prompt shows
  each cue's source beside its draft, the layer may also restore a
  source fragment the draft omitted (on the study corpus, 25 of 309
  polished cues gained sentences that way, every addition faithful to
  the source and none invented): declared behaviour, not a hidden
  effect. Runtime and model are
  never bundled: both download the first time the layer is enabled, at
  pinned revisions with pinned SHA-256 values, and the backend the
  server log declares is the one the report and metrics carry. If the
  layer fails, Marian's text stands untouched and the failure is
  declared in the polish report and the translation metrics — no
  silent fallback, no unmarked partial output. Enforcement:
  `tests/test_translation_polish.py::test_polish_catalogue_is_complete_and_well_formed`,
  `tests/test_translation_polish.py::test_service_polish_is_off_by_default`,
  `tests/test_translation_polish.py::test_service_polish_failure_keeps_the_marian_texts`,
  `tests/test_translation_polish.py::test_polish_failure_keeps_drafts_and_declares`
  and
  `tests/test_translation_polish.py::test_polish_restores_a_source_fragment_the_draft_omitted`.
- `deep-translator` is **not** a dependency and must not come back.
  Enforcement: `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`
  asserts the base list carries no `deep-translator`.
- Errors are normalized into seven `TranslationProviderError` categories
  (`error_type`, `retryable`); on provider failure the retained
  `error_message` stays `None`, so raw backend details never reach logs,
  errors, history or API responses. Enforcement:
  `tests/test_translation_providers.py::test_translation_logs_never_contain_api_keys_or_input_text`
  and `tests/test_api.py::test_no_tracebacks_or_keys_in_errors`.
- Retries are opt-in (`max_retries`); fallbacks are explicit, configurable
  and cycle-safe, with the chain length capped. Enforcement:
  `tests/test_translation_providers.py::test_translation_service_limits_retries_and_explicit_fallback`,
  `tests/test_translation_providers.py::test_translation_service_rejects_fallback_cycle`
  and `tests/test_translation_providers.py::test_translation_service_rejects_overlong_fallback_chain`.
- A fallback that fires is always surfaced (`TranslationMetrics.fallback_notice`);
  when none fires the notice stays `None`. Enforcement:
  `tests/test_translation_providers.py::test_fallback_activation_is_visible_in_result_and_log`
  and `tests/test_translation_providers.py::test_no_fallback_leaves_fallback_notice_none`.
- Never invent tariffs: `estimated_cost` and token counts stay `null`
  when the provider reports no reliable data. Enforcement:
  `tests/test_translation_benchmark.py::test_benchmark_tokens_and_cost_stay_null_without_data`.
## 8. Transcription (local Cohere)

- Cohere Transcribe is the only transcription engine (Whisper was removed
  in P1b, 2027-01-01) and it is never a Python dependency: the engine is
  the CrispASR companion binary, and no product module imports
  `faster_whisper`. (CTranslate2 returned in P4 as the *translation*
  runtime, confined to `translation_marian.py` — see §7.) Enforcement:
  `tests/test_guardrails.py::test_faster_whisper_is_not_part_of_the_product`
  and `tests/test_transcription.py::test_registry_has_cohere_and_rejects_unknown`.
- The runtime and the model are never bundled. The catalogue is the single
  `cohere-transcribe-2-nano`; the per-platform CrispASR asset and the GGUF
  model download on first use, each pinned by version and SHA-256, after
  telling the user, and a cached model is only accepted when its SHA-256
  matches the pin. Enforcement:
  `tests/test_transcription_cohere.py::test_cohere_pins_are_complete_and_well_formed`,
  `tests/test_transcription_cohere.py::test_runtime_acquisition_verifies_hash_and_caches`
  and `tests/test_transcription_cohere.py::test_model_cache_revalidates_checksum_not_just_size`.
- The runtime declares its backend on every run and the declared backend
  — never the expected one — is what results, metrics and surfaces report;
  a chunk that diverges from the startup probe re-headlines the result.
  Enforcement:
  `tests/test_transcription_cohere.py::test_stub_run_declared_cpu_under_cuda_request_is_visible`
  and `tests/test_transcription_cohere.py::test_stub_run_chunk_divergence_headlines_the_work_backend`.
- A non-zero CrispASR exit raises locally with the last 300 characters of
  the binary's stderr in the exception message — a chosen, bounded
  diagnostic on the user's own machine (CLI and app log). The API reduces
  it through `safe_detail` to the normalized category, and the GUI and
  history only ever show the error type or the generic message.
  Enforcement:
  `tests/test_transcription_cohere.py::test_stub_failure_tail_is_bounded_and_never_reaches_safe_detail`.
- The Silero silence map comes from a separate `--vad`-only run of the
  pinned binary, never combined with a transcription run (with
  `cohere_v2` the flag ends the run without transcribing); the parsed
  segment lines must agree with the run's own final count, or the stage
  fails typed instead of returning an unverified map. Enforcement:
  `tests/test_transcription_pre_asr.py::test_vad_log_parsing_rejects_unverifiable_output`.
- Routing cuts fall only in silences: windows group consecutive speech
  up to the engine's 35 s internal chunk, each segment carries its
  routed language, and in auto mode speech the engine dropped inside a
  committed window is re-decoded on its own, so a foreign-language
  insert is recovered instead of lost. Enforcement:
  `tests/test_transcription_pre_asr.py::test_mixed_insert_in_the_middle_is_rescued`
  and
  `tests/test_transcription_pre_asr.py::test_monolingual_dense_speech_never_splits`.
- Language oscillation is a declared limitation, not a silent one: at
  four or more detected language switches the run warns on every surface
  and records the switches and spans in the result; a user-fixed
  language disables detection and rescue entirely. Enforcement:
  `tests/test_transcription_pre_asr.py::test_oscillation_warns_and_is_recorded`
  and
  `tests/test_transcription_pre_asr.py::test_fixed_language_disables_routing_detection`.
- Hot words (P5) work as two measured layers over per-language
  dictionaries: the decoding bias (`--hotwords` per decode language,
  the union in auto mode, names and terms only — anchored common-word
  rules never bias — capped with domain-then-user priority) and a
  correction layer that opens the post's transformations on the
  reconciled stream, keyed by routed language, with every fire
  recorded in the result metadata and exposed by the API. The bundled
  dictionary is the hot-words study's rules v2, admitted per entry by
  its battery; user entries live next to the settings and win in their
  layer; the gate-C-demoted form ships only inside its recorded
  domain. Enforcement:
  `tests/test_transcription_hotwords.py::test_seed_rules_fire_only_as_admitted`,
  `tests/test_transcription_hotwords.py::test_study_gate_reproduced_inside_the_product`,
  `tests/test_transcription_hotwords.py::test_bias_list_is_capped_with_domain_priority`
  and
  `tests/test_transcription_hotwords.py::test_stub_run_feeds_hotwords_by_language_and_records_fires`.
- The post stage (`transcription_post.py`) owns the seams: where units
  touch, each spoken word survives exactly once — the later unit owns
  an overlap zone when it has words centered there, and a cross-unit
  duplicate (same normalized text, spans overlapping by more than half
  the shorter) keeps the copy centered inside its own unit's span. The
  post formats digits, never recovers them: only an unambiguous
  decimal separator is localized, thousands groups keep the engine's
  form, the percent sign is spaced only in Spanish, and the measured
  recognition losses stay as emitted. Segmentation breaks on sentence
  ends, pauses over 700 ms and the 7 s / 84-char ceilings, preferring a
  clause boundary when a ceiling forces the cut, and no cue crosses a
  language run. Enforcement:
  `tests/test_transcription_post.py::test_zone_ownership_later_unit_wins`,
  `tests/test_transcription_post.py::test_duplicate_guard_drops_the_spilling_guest_copy`,
  `tests/test_transcription_post.py::test_measured_losses_are_not_invented_back`
  and
  `tests/test_transcription_post.py::test_segments_never_cross_a_language_change`.
- Upload caps are centralized and distinct: subtitle uploads 5 MB, media
  uploads 500 MB, enforced from `application/api/deps.py` constants and
  their route-level counterparts. Enforcement:
  `tests/test_hardening_portfolio.py::test_upload_caps_are_centralized_and_distinct`.
- Surface parity (P6) is a permanent battery, not a one-off check: the
  same job through the GUI, the CLI, the API and the pipeline produces
  the same subtitle bytes and the same declared result (engine, backend,
  languages, hot-word fires, polish state), the pipeline agrees with
  the loose transcribe/translate routes, and every surface records the
  same history row on the shared fields — a translation-only pipeline
  row takes its model from the translation metrics when no
  transcription ran. Per-run timing fields are the only allowed
  difference. The battery drives the chain's stubs (CrispASR stand-in,
  fake Marian runtime, stub polish server); the declared surface
  differences are pinned in its module docstring. Enforcement:
  `tests/test_asr_surface_parity.py::test_transcription_cli_matches_direct`,
  `tests/test_asr_surface_parity.py::test_transcription_api_matches_direct`,
  `tests/test_asr_surface_parity.py::test_transcription_gui_matches_direct`,
  `tests/test_asr_surface_parity.py::test_transcription_pipeline_matches_direct`,
  `tests/test_asr_surface_parity.py::test_translation_pipeline_matches_direct`,
  `tests/test_asr_surface_parity.py::test_polish_api_matches_direct`
  and
  `tests/test_asr_surface_parity.py::test_distribution_engine_and_python_agree`.

## 9. API and security

- The API is optional, local and unauthenticated **by design**: it binds
  `127.0.0.1:8000` by default and the threat model is loopback only. If
  SRT4U is ever exposed beyond loopback, an auth token becomes mandatory
  before, not after (§14). *(Discipline only — no automated check.)*
- Every CI job that runs the suite installs the `[api]` extra, because
  three test modules import FastAPI at module level. Enforcement:
  `tests/test_coherence.py::test_ci_installs_the_api_extra_for_the_test_suite`.
- `contents: write` exists exactly once in the pipeline — in the `release`
  job; every other job runs read-only. Enforcement:
  `tests/test_coherence.py::test_ci_release_is_the_only_job_with_write_permission`.
- Slow operations (translate, process, transcribe, pipeline) run as
  in-memory `JobManager` jobs (202 + polling); cancelling a queued job
  drops its temporary files immediately via `on_drop`, and a cancelled
  running job's result is discarded. Enforcement:
  `tests/test_hardening_portfolio.py::test_job_manager_queued_cancel_calls_on_drop_immediately`
  and `tests/test_hardening_portfolio.py::test_job_manager_running_cancel_discards_result`.
- API errors are sanitized: no tracebacks, no keys, no internal paths in
  responses; FFmpeg stderr goes to the server log, never to the client.
  Enforcement: `tests/test_api.py::test_no_tracebacks_or_keys_in_errors`.
- Configuration is written atomically with restrictive permissions:
  `settings.json` is `0600` and its directory `0700` on POSIX.
  Enforcement: `tests/test_deep_audit_remediation.py::test_config_save_is_valid_json_and_0600`.
- Comments and docstrings are professional English; inline comments are
  reserved for the "why": no banners, no step narration, no empty labels,
  no prose blocks over two lines. Enforcement:
  `tests/test_comment_hygiene.py::test_comments_have_no_decorative_or_redundant_patterns`.
- Never remove linter directives (`# noqa`, `# type: ignore`) or
  deep-audit tags (`deep-audit H1`, `L9`, `D6`, …) from existing code.
  Enforcement, for the markers that exist today:
  `tests/test_guardrails.py::test_linter_directives_and_audit_markers_are_preserved`.

## 10. History / SQLite

- The store is schema v3 (`runs` + `qa_findings`, `user_version`
  migrations): v1 → v2 adds `media_duration_ms`, v2 → v3 adds
  `parse_issues`, and migrations preserve existing rows. Enforcement:
  `tests/test_hardening_portfolio.py::test_history_migrates_v1_to_v3_without_losing_rows`
  and `tests/test_hardening_portfolio.py::test_history_migrates_v2_to_v3_preserving_media_duration`.
- History records aggregate metrics only: never subtitle texts,
  transcripts, media, API keys, headers or secrets; unknown fields are
  rejected instead of silently stored. Enforcement:
  `tests/test_hardening_portfolio.py::test_history_schema_has_no_secret_columns`
  and `tests/test_hardening_portfolio.py::test_history_unknown_field_rejected_not_silently_stored`.
- History never breaks execution: storage failures surface as bounded
  `HistoryError`s at the GUI/CLI/API edges and `record_safely` keeps
  processing alive. Enforcement:
  `tests/test_history_failure_paths.py::test_corrupt_database_fails_with_bounded_history_error`.

## 11. Test standard

- The default suite is deterministic: `pytest -m "not network"` — no
  network, no API keys, no transcription models, no media fixtures. The
  `network` marker is declared in `pyproject.toml`
  (`[tool.pytest.ini_options]`); network tests run only from
  `.github/workflows/integration.yml`, manual-dispatch only. Enforcement:
  the marker declaration in `pyproject.toml` and the
  `on: workflow_dispatch` trigger plus its `-m network` step in
  `.github/workflows/integration.yml`.
- Ruff is the only linter/formatter: families `F`, `E7`, `E9`, `B`, `C4`,
  `RET`, `I`, `BLE`, `G`, `A` from `ruff.toml` at target `py314`, run by
  Gauntlet steps 1–2
  over the repository root (`docs/`, `notebooks/` and `skills/` are
  excluded there: documentation, notebooks and the vendored skill set
  are not lint targets). Families measured
  and rejected on 2026-12-11 (counts in `ruff.toml`): `UP`, `SIM`, `N`,
  `PLR` — revisit one family per dedicated PR. (`I` was adopted on
  2026-12-12 by its dedicated PR: 43 hits, all auto-fixed; `BLE`, `G`
  and `A` were adopted on 2026-12-20 by their dedicated PR: counts and
  the disposition of the BLE hits are recorded in `ruff.toml`.)
- mypy is the type checker, adopted on 2026-12-20 and hardened module
  by module until the whole `application/` package reached zero errors;
  the strict flags (`check_untyped_defs`, `disallow_untyped_defs`,
  `disallow_incomplete_defs`, `warn_return_any`, `warn_unused_ignores`)
  now apply globally from `[tool.mypy]` in `pyproject.toml`, and the
  gate is Gauntlet step 3 via `tools/typecheck.py`. Known PyQt6 stub
  defects (the `pyqtSignal` `arguments` parameter, `Self`-typed
  `QObject`/`QWidget` parent and event-filter parameters) are handled
  with targeted coded `# type: ignore[...]` comments at the call site,
  never with a per-module relaxation; `warn_unused_ignores` retires
  each one if the stubs are fixed upstream.
- Every behaviour fix carries at least one direct regression test; a
  skipped test is never reported as a pass, and opt-in paths (real
  Cohere with `SRT4U_TEST_REAL_COHERE=1`, real-media end-to-end with
  `SRT4U_E2E_MEDIA`) are documented in `docs/testing.md`.
  *(Discipline only — no automated check.)*
- This manual's citations are themselves guarded: every `tests/…` path
  and test name cited in `AGENTS.md` must exist, and `ABOUT.md` must exist
  and name the current version. Enforcement:
  `tests/test_coherence.py::test_agents_manual_citations_resolve` and
  `tests/test_coherence.py::test_about_md_exists_and_names_current_version`.

## 12. Workflow

- Work happens on a task branch from `main` (`feat/…`, `fix/…`, `docs/…`,
  `chore/…`). Pushing the branch and opening the pull request needs no
  permission. **Merging into `main` and deleting the branch is Miguel's
  call, every time**, even with CI fully green.
  *(Discipline only — no automated check.)*
- The record of the work is git: branch, commits and pull request. There
  is no progress diary in this repository; internal registers live locally
  (§1). Enforcement, for the in-repo half:
  `tests/test_guardrails.py::test_no_agent_diary_files_in_the_tree`.
- Before reporting, review `git status`/`git diff`: only the intended
  files, no secrets, no stray artifacts. *(Discipline only — no automated check.)*

## 13. Release pipeline — source of truth: `.github/workflows/build.yml`

- Triggers: pushes to `main`, tags `v*`, pull requests and manual
  dispatch. The three platform builds run only after `test`,
  `compat-min-pyqt6`, `compat-max-pyqt6` and `compat-min-python` all pass
  (job `needs` in build.yml).
- Builds: Windows on `windows-latest` (one-file PyInstaller `.exe`
  with the Rust engine built in — the job runs
  `tools/build_engine_rs.py` before PyInstaller — plus a WiX `.msi`
  installer wrapping that same executable —
  per-user install with a Start Menu shortcut,
  `packaging/windows/SRT4U.wxs`; the job also extracts the installer
  payload via an administrative install to prove it is not empty),
  Linux on `ubuntu-22.04` (AppImage + fallback tarball + native
  `.deb`/`.rpm` generated by nfpm from the same binary, one config in
  `packaging/nfpm.yaml`), macOS on `macos-15` (`.dmg`, Apple Silicon
  arm64 only). Each build smoke-tests
  the real binary (`--smoke-test`) and stamps a `RELEASE_VERSION` file
  from `pyproject.toml` next to the artifact. Enforcement, for the stamp
  contract: `tests/test_coherence.py::test_release_workflow_gates_publication_on_tag_validation`.
- The `release` job runs on tags only, and before publishing it
  validates: the tag is a stable `vMAJOR.MINOR.PATCH` equal to the
  `pyproject.toml` version (`tools/release_check.py`), the tag points at
  the built commit, and every artifact's `RELEASE_VERSION` stamp matches
  the tag. Suffixes (`-rc1`, `+build`), missing `v` and four-component
  tags are refused. Enforcement:
  `tests/test_coherence.py::test_release_workflow_gates_publication_on_tag_validation`,
  `tests/test_coherence.py::test_release_gate_rejects_wrong_version_and_prerelease_tags`
  and `tests/test_coherence.py::test_release_gate_cli_exit_codes`.
- The release ships nine assets: `SRT4U-Windows-x64.exe` (the
  portable executable), `SRT4U-Windows-x64.msi` (the installer line —
  the full sandwich: it wraps that same executable, with the Rust
  engine inside, §3), `SRT4U-Linux-x86_64.AppImage`,
  `SRT4U-Linux-x86_64.tar.gz`, `SRT4U-Linux-x86_64.deb`,
  `SRT4U-Linux-x86_64.rpm`, `SRT4U-macOS.dmg`, a CycloneDX SBOM
  generated from the lockfile
  (`uv export --locked --format cyclonedx1.5`, base stack only) and
  `checksums.txt` (SHA-256 of every `SRT4U-*` binary and the SBOM).
  Arch Linux ships no binary: it is served by the documented build
  recipe instead. The release
  body is `RELEASE_NOTES.md`. Enforcement:
  `tests/test_coherence.py::test_ci_release_publishes_cyclonedx_sbom` and
  `tests/test_coherence.py::test_release_workflow_gates_publication_on_tag_validation`.
- Releases are born **pre-releases**: the `release` job creates the
  release with `prerelease: true` and publishes it still flagged, so
  Latest stays on the previous version until Miguel tests the binaries
  and promotes it himself (house policy, §2). Enforcement:
  `tests/test_coherence.py::test_release_workflow_gates_publication_on_tag_validation`.
- `RELEASE_NOTES.md` is release-facing and truthful: it must not claim a
  release exists when it does not, and it documents macOS as arm64-only.
  Enforcement: `tests/test_coherence.py::test_release_notes_are_release_facing_not_preparation`.

## 14. Live state and pending items

State as of 2 January 2027:

- Current version **1.3.0** in the tree: the audit backlog (D1–D7),
  the desktop ASR chain (Cohere transcription, Marian translation,
  hot words, the optional Qwen polish layer, remote translation
  providers removed) and the two-route user manual are in; the
  release itself is not yet published — when tagged it is born a
  pre-release (§13) and its promotion is Miguel's act. **Latest
  published is v1.2.0** (the sandwich release, promoted after his
  test of the published binaries).
- Open pull requests: none.

Closed, verifiable pending list — when an item closes, it leaves this
list in the same task that closes it:

- [ ] The bundled FFmpeg binary's effective licence is NOT DETERMINED
  (documented in `THIRD_PARTY_NOTICES.md`): the highest-risk bundled
  component, unresolved upstream.
- [ ] The local API has no authentication by design (loopback only, §9);
  any future exposure beyond loopback (for example serving a phone as a
  hub) requires an auth token first.

## 15. Project skill set

The set under `skills/` (at the repository root) is part of this
project, not an external extra (provenance and pins:
`skills/PROVENANCE.md`). Apply it as standing practice, continuously:

- Python and uv work: `uv-package-manager`, `python-code-style`,
  `python-anti-patterns`, `python-error-handling`,
  `python-type-safety`.
- Tests: `python-testing-patterns` for the pytest suite in general,
  `pyqt-testing` for Qt-specific patterns. The maintainer adopted
  pytest-qt on 2026-12-20: the plugin's session `qapp` and its
  `qtbot` are the standard, widget constructions are registered with
  `qtbot.addWidget`, and the former house `qapp` fixture in the root
  `conftest.py` is retired.
- PyQt6 interface work: the `pyqt` hub and its sub-skills —
  `pyqt-core`, `pyqt-widgets`, `pyqt-dialogs`, `pyqt-styling`,
  `pyqt-threading`, `pyqt-multimedia`. Theming stays governed by
  this repo's Verdigris token system in `application/ui/styles.py`:
  where `pyqt-styling` and the house tokens disagree, the house
  tokens win.

Update the set by re-vendoring from upstream and bumping the
revision in `skills/PROVENANCE.md`; never edit a vendored skill in
place. Local adaptations belong in this manual or in a
project-owned skill under a different name. The set is
documentation only: no build, test or Gauntlet step reads it, and
the guardrail scans (§3, §11) stay scoped to `application/` and
`docs/` as they are. *(Discipline only — no automated check.)*
