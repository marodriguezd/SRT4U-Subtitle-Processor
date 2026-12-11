# SRT4U — Engineering Manual

This manual is normative and deterministic: every rule names its enforcement
mechanism with an exact, closed reference (a test, a lint configuration, or a
CI job/step). A rule with no mechanism ends with the marker
*(Discipline only — no automated check.)* — believe the marker, not the tone.
If this manual and the code disagree, the code wins and the manual is
corrected in the same task.

Last rewritten from the code as of **11 December 2026** (version 1.1.0).

## 1. The repository and where everything lives

SRT4U Subtitle Processor is a local-first desktop + headless tool to
translate, clean, convert, analyze and burn in subtitle files (`.srt`,
`.vtt`, `.ass`, `.ssa`, `.txt`), with optional local Whisper transcription of
audio/video and an end-to-end media pipeline. Three front-ends share one
service core: the PyQt6 desktop GUI, the headless CLI and an optional local
REST API. The project's own licence is GPL-3.0-only (`LICENSE`); the public
description is `ABOUT.md`.

| What | Exact path |
|---|---|
| This manual | `AGENTS.md` |
| Public description | `ABOUT.md` · `README.md` (+ `README_es/de/fr/it/zh.md`) |
| Changelog / release body | `CHANGELOG.md` · `RELEASE_NOTES.md` |
| Licence / third-party notices | `LICENSE` · `THIRD_PARTY_NOTICES.md` |
| Version + dependency source of truth | `pyproject.toml` |
| Runtime version source | `application/version.py` (`APP_VERSION`) |
| Pinned, hashed dependency record | `uv.lock` |
| Base-dependency mirror for pip/CI | `requirements.txt` |
| Lint configuration | `ruff.toml` |
| CI + release pipeline | `.github/workflows/build.yml` |
| Manual integration workflow | `.github/workflows/integration.yml` |
| Dependency update automation | `.github/dependabot.yml` |
| Release tag gate | `tools/release_check.py` |
| Screenshot gallery tool | `tools/regenerate_screenshots.py` |
| Product documentation | `docs/` (`cli`, `api`, `analytics`, `qa`, `transcription`, `pipeline`, `database`, `providers`, `benchmarking`, `benchmark_analysis`, `dependency-locking`, `testing`) |
| Benchmark analysis layer | `analysis/` · `notebooks/` |

Layout: `main.py` is the desktop entry point; `application/cli.py` is the
`srt4u` CLI (8 subcommands: `process`, `analyze`, `qa`, `benchmark`,
`history`, `transcribe`, `pipeline`, `serve`); `application/api/` is the
optional FastAPI layer (`app.py:create_app()`, `API_PREFIX = "/api/v1"`, 13
OpenAPI paths); `application/services/` is the domain core;
`application/ui/` is the PyQt6 front-end (no business logic); `tests/` is the
suite, with fixtures under `tests/fixtures/`.

Two things deliberately do **not** live in this repository: temporal agent
work (`.agents/`, git-ignored) and the known-accepted tech-debt register,
which is an internal working document kept locally next to the checkout and
git-ignored — it is not `docs/` content and must never be committed.

## 2. Hard prohibitions

- NEVER edit `uv.lock` by hand. Regenerate it with `uv lock` after any
  dependency change. Enforcement: the CI `test` job installs with
  `uv sync --locked`, which fails on a stale lock (`.github/workflows/build.yml`,
  step "Install Python dependencies from the lockfile"), and
  `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`.
- NEVER write into `tests/fixtures/`. *(Discipline only — no automated check.)*
- NEVER commit directly to `main`; every change arrives through a task
  branch and a pull request (§12). Enforcement: GitHub branch protection on
  `main` (approving review + required status checks).
- NEVER commit agent scratch (`.agents/`), secrets, API keys or built
  binaries. Enforcement, for the paths: `.gitignore` covers `.agents/` and
  the local tech-debt register (`git check-ignore` resolves both); secrets
  and binaries are *(Discipline only — no automated check.)*
- NEVER add a runtime dependency when the standard library can do the job,
  and never add one without updating, in the same task: `pyproject.toml`,
  `uv.lock` (via `uv lock`), `requirements.txt` when the base stack changes,
  and `THIRD_PARTY_NOTICES.md` with the licence verified at its source.
  Enforcement, for the mechanical half:
  `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`
  and `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`;
  the notices update is *(Discipline only — no automated check.)*
- NEVER rewrite dated historical records: published `CHANGELOG.md` entries,
  past `RELEASE_NOTES.md` and audit notes describe their moment, not the
  present. *(Discipline only — no automated check.)*
- NEVER mark a GitHub release as Latest, or promote a pre-release, without
  Miguel's own test and approval (§13). *(Discipline only — no automated check.)*
- NEVER disguise a behaviour change as cleanup, and never introduce new
  abstraction layers, services or infrastructure (microservices, brokers,
  auth systems, cloud) that the product does not already have, unless Miguel
  explicitly requests them. *(Discipline only — no automated check.)*

## 3. The Gauntlet — after every task, in this order

```bash
uv sync --locked --extra api --extra dev
.venv/bin/python -m pytest tests/ -q -m "not network"
.venv/bin/ruff check application main.py conftest.py tests tools
.venv/bin/ruff format --check application main.py conftest.py tests tools
```

- All four steps must be green before a task is reported done; GUI tests run
  headless with `QT_QPA_PLATFORM=offscreen`. Enforcement: the CI `test` job
  in `.github/workflows/build.yml` runs exactly these lint and format
  commands, the screenshot-tool smoke test
  (`tests/test_screenshot_tool.py`) and the same suite selection.
- Coverage of `application` must stay at or above the 62 % floor (branch
  coverage). Enforcement: `fail_under = 62` in `pyproject.toml`
  (`[tool.coverage.report]`), the CI step's `--cov-fail-under=62`, and
  `tests/test_hardening_portfolio.py::test_coverage_floor_is_configured_and_realistic`.
- When a change is version-adjacent (version bump, release tooling, workflow
  release steps), also run `python tools/release_check.py v<version>` and
  require exit code 0. Enforcement:
  `tests/test_coherence.py::test_release_gate_cli_exit_codes`.

## 4. Architecture — every invariant with its enforcement

- One version chain, no repeats: `pyproject.toml` is authoritative;
  `application/version.py` re-exports it as `APP_VERSION`, and the CLI
  `--version`, the API metadata/OpenAPI/health and the GUI version pill in
  all seven i18n catalogs derive from it. The version literal appears in no
  runtime module other than `application/version.py`. Enforcement:
  `tests/test_coherence.py::test_single_product_version_everywhere` and
  `tests/test_coherence.py::test_runtime_version_literal_lives_only_in_single_source`.
- The history store is schema v3: the `parse_issues` migration is migration
  3, and this manual and `docs/database.md` must describe schema v3.
  Enforcement: `tests/test_coherence.py::test_current_docs_describe_history_schema_v3`.
- The served OpenAPI is a contract: `ProcessResultModel` exposes
  `parse_issues` as an array of `ParseIssueModel` (`kind`, `reason`, `line`,
  `snippet`), and `JobStatusResponse.result` is the documented nullable
  union of the process/translation/transcription result models.
  Enforcement: `tests/test_coherence.py::test_api_contract_declares_parse_issues_in_openapi`
  and `tests/test_coherence.py::test_api_contract_documents_job_result_shape`.
- History operation names are one set everywhere — `process`, `analyze`,
  `qa`, `benchmark`, `transcription`, `pipeline` — shared by the CLI
  `history` filter and the API history parameter documentation.
  Enforcement: `tests/test_coherence.py::test_history_operations_coherent_cli_api`.
- The colloquial Spanish burn-in term banned by the coherence suite never
  appears in `application/` code; the product term is "burn-in".
  Enforcement: `tests/test_coherence.py::test_burn_in_terminology_no_quema_in_cli_api`.
- No stale owner-location references remain in product code or `docs/`, and
  the author location shown by the app is Sevilla in every catalog.
  Enforcement: `tests/test_coherence.py::test_no_madrid_references_in_product`
  and `tests/test_coherence.py::test_author_location_is_sevilla_everywhere`.
- The core works without Qt: parsing, cleaning, analytics, QA, history,
  translation providers and CLI processing never create a Qt application,
  and analytics/analyze/QA run with PyQt imports blocked. Enforcement:
  `tests/test_analytics_headless.py::test_analyze_and_qa_run_when_pyqt_imports_are_blocked`
  and `tests/test_analytics_headless.py::test_analytics_service_imports_without_pyqt6`.
- Only two service modules import PyQt6 at module level
  (`application/services/i18n_service.py` and
  `application/services/video_burner_service.py`, which also hosts the
  UI-bound `BurnInWorker`); headless burn-in loads the burner only when
  requested. *(Discipline only — no automated check.)*
- Front-ends stay thin: GUI, CLI and API hold no business logic; a bug is
  fixed once, in the service layer, never once per front-end. Optional
  dependencies stay truly optional (lazy imports plus a clear install hint).
  *(Discipline only — no automated check.)*
- Long GUI work runs in `QThread` workers with cooperative cancellation and
  a progress modal that shows real stages, never invented percentages.
  *(Discipline only — no automated check.)*

## 5. Dependencies and the lockfile

- Python floor is `>=3.14` (`pyproject.toml`), and 3.14 is the reference
  interpreter: every CI job in both workflows sets up Python 3.14.
  Enforcement: the `compat-min-python` job ("Compatibility (minimum
  Python)") in `.github/workflows/build.yml` runs the pyproject-reading
  guards on 3.14, and
  `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`
  pins the lockfile's `requires-python` to the declared floor.
- The base install is exactly the desktop stack: `PyQt6>=6.6.1,<6.13`, and
  `requirements.txt` mirrors the base dependency list exactly — a drift
  fails the suite. The `desktop` extra is an exact alias of the base list.
  Enforcement: `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`.
- The `[api]` extra declares `fastapi>=0.163.2` (the floor is
  GHSA-f56c-v883-vx8r, fixed in 0.163.2; the lock currently resolves
  FastAPI 0.166.0), `uvicorn>=0.30`, `python-multipart>=0.0.30` and
  `httpx>=0.27`. FastAPI carries no upper cap. Enforcement: the declared
  ranges live in `pyproject.toml` and every locked version must fall inside
  its declared range —
  `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`.
- The `[transcription]` extra is `faster-whisper>=1.0,<2`; neither it nor
  FastAPI may leak into the base list. Enforcement:
  `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`.
- `uv.lock` is the pinned, hashed record (format version 1, SHA-256 hash
  per artifact) of every direct dependency — base, all extras and the
  `build` dependency group, all platforms. Enforcement:
  `tests/test_coherence.py::test_lockfile_exists_and_pins_match_pyproject_ranges`.
- The CI `test` job installs from the lockfile, never from ranges:
  `uv sync --locked --extra api --extra dev`. Enforcement:
  `tests/test_coherence.py::test_ci_test_job_installs_from_the_lockfile_not_ranges`.
- The three build jobs install the lock plus the pinned `build` group
  (`pyinstaller==6.22.3`, `pillow==13.0.0`) with
  `uv sync --locked --no-dev --group build` and run PyInstaller from the
  synced environment; build tools are never runtime dependencies.
  Enforcement: `tests/test_coherence.py::test_ci_build_jobs_install_from_lockfile_with_pinned_build_tools`.
- The declared PyQt6 bounds are verified, not just promised: the
  `compat-min-pyqt6` job greps the minimum from `requirements.txt`, pins it
  exactly and runs the full suite; the `compat-max-pyqt6` job installs the
  newest PyQt6 under the `<6.13` cap and runs the full suite. Enforcement:
  jobs "Compatibility (minimum PyQt6)" and "Compatibility (maximum PyQt6)"
  in `.github/workflows/build.yml`, plus
  `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`
  for the requirements.txt grep contract.
- Third-party GitHub Actions are pinned to full commit SHAs (the tag stays
  as a trailing comment), and Dependabot opens weekly update PRs for both
  the Actions and the pip dependencies. Enforcement:
  `tests/test_hardening_portfolio.py::test_ci_actions_are_pinned_to_shas`
  and `tests/test_hardening_portfolio.py::test_dependabot_covers_actions_and_pip`,
  with the schedule in `.github/dependabot.yml`.
- Binary downloads in the pipeline are pinned by version, never by a moving
  tag: `FFMPEG_VERSION` (`b6.1.1`, eugeneware/ffmpeg-static) and
  `APPIMAGETOOL_VERSION` (`1.9.1`) in `.github/workflows/build.yml`.
  Enforcement: `tests/test_coherence.py::test_ci_pins_static_ffmpeg_version`.

## 6. Localization

- Exactly seven UI catalogs — `en`, `es`, `pt`, `de`, `it`, `fr`, `zh-CN` —
  with identical key sets, no empty values, and `{placeholder}` sets that
  survive translation. Enforcement:
  `tests/test_coherence.py::test_i18n_key_parity_and_no_empty_values` and
  `tests/test_coherence.py::test_format_placeholders_survive_translation`.
- The Transcribe and Pipeline pages are genuinely translated, never an
  English fallback wearing another language's label. Enforcement:
  `tests/test_coherence.py::test_transcribe_pipeline_pages_are_translated_not_fallback`.
- Every user-visible string goes through `application/services/i18n_service.py`
  (`t()` in the GUI); no hardcoded fallback strings in another language.
  Spanish reference forms are es-ES. *(Discipline only — no automated check.)*
- No emojis in the UI (Qt/X11 FreeType limitation); icons are SVG via
  `application/ui/icons.py`. The `♪/♫` characters in cleaning patterns are
  functional, not UI. *(Discipline only — no automated check.)*

## 7. Translation providers

- `TranslationService` dispatches through `ProviderRegistry` to
  `GoogleProvider`, `DeepLProvider` and `OpenAICompatibleProvider`; the
  `openai`/`llm`/`ollama` names are aliases of the OpenAI-compatible
  implementation, and the requested provider is preserved in the metrics.
  Enforcement: `tests/test_translation_providers.py::test_registry_registers_aliases_and_creates_valid_provider`.
- The Google provider is implemented on the standard library only
  (`urllib`, 10 s timeout). `deep-translator` is **not** a dependency of
  this project and must not come back. Enforcement, for the dependency
  half: `tests/test_coherence.py::test_install_contract_base_has_desktop_stack`
  asserts the base list carries no `deep-translator`.
- Errors are normalized into seven `TranslationProviderError` categories
  carrying `error_type` and `retryable`; on provider failure the retained
  `error_message` stays `None`, so raw backend details never reach logs,
  errors, history or API responses. Enforcement:
  `tests/test_translation_providers.py::test_translation_logs_never_contain_api_keys_or_input_text`,
  `tests/test_api.py::test_no_tracebacks_or_keys_in_errors` and
  `tests/test_whisper_fallback.py::test_secrets_in_backend_message_are_not_exposed`.
- Retries are opt-in (`max_retries`) and fallbacks are explicit,
  configurable and cycle-safe, with the chain length capped. Enforcement:
  `tests/test_translation_providers.py::test_translation_service_limits_retries_and_explicit_fallback`,
  `tests/test_translation_providers.py::test_translation_service_rejects_fallback_cycle`
  and `tests/test_translation_providers.py::test_translation_service_rejects_overlong_fallback_chain`.
- A fallback that fires is always surfaced to the user
  (`TranslationMetrics.fallback_notice`), never silent; when no fallback
  fires the notice stays `None`. Enforcement:
  `tests/test_translation_providers.py::test_fallback_activation_is_visible_in_result_and_log`
  and `tests/test_translation_providers.py::test_no_fallback_leaves_fallback_notice_none`.
- Never invent tariffs: `estimated_cost` (and token counts) stay `null`
  when the provider reports no reliable data. Enforcement:
  `tests/test_translation_benchmark.py::test_benchmark_tokens_and_cost_stay_null_without_data`.
- An API key is never forwarded across origins: a cross-origin redirect
  drops the key header. Enforcement:
  `tests/test_deep_audit_network_gui.py::test_cross_origin_redirect_must_not_receive_the_api_key`.
- Provider keys in Settings are masked password fields with a show/hide
  toggle; they are never displayed in plain text by default. Enforcement:
  `tests/test_api_key_fields.py::test_api_key_fields_start_in_password_mode`
  and `tests/test_api_key_fields.py::test_deepl_key_toggle_shows_and_hides`.

## 8. Transcription (local Whisper)

- `faster-whisper` sits behind the `[transcription]` extra and is imported
  lazily; the base install, GUI, CLI, analytics, QA, translation and API
  all work without it and fail with a clear install hint when it is missing.
  *(Discipline only — no automated check.)*
- Whisper models are never bundled. The catalogue is `tiny`, `base`,
  `small` (default), `medium`, `large-v3`, `turbo`, and every model
  downloads from Hugging Face at a pinned revision (commit SHA) on first
  use, after telling the user. Enforcement:
  `tests/test_transcription.py::test_whisper_models_have_pinned_huggingface_revisions`
  and `tests/test_whisper_fallback.py::test_model_init_passes_pinned_revision`.
- Upload caps are centralized and distinct: subtitle uploads are capped at
  5 MB and media uploads at 500 MB, both enforced from
  `application/api/deps.py` constants and their route-level counterparts.
  Enforcement: `tests/test_hardening_portfolio.py::test_upload_caps_are_centralized_and_distinct`.

## 9. API and security

- The API is optional, local and unauthenticated **by design**: it binds
  `127.0.0.1:8000` by default and the threat model is loopback only. If
  SRT4U is ever exposed beyond loopback, an auth token becomes mandatory
  before, not after (§14). *(Discipline only — no automated check.)*
- Every CI job that runs the suite installs the `[api]` extra, because
  three test modules import FastAPI at module level; without it, collection
  fails and no build or release runs. Enforcement:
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
  `settings.json` is `0600` and its directory `0700` on POSIX. Enforcement:
  `tests/test_deep_audit_remediation.py::test_config_save_is_valid_json_and_0600`.
- Comments and docstrings are professional English, and inline comments are
  reserved for the "why" (architecture, concurrency contracts, OS/Qt/FFmpeg
  workarounds, regex logic, audit notes): no banners, no step narration, no
  empty labels, no prose blocks over two lines. Enforcement:
  `tests/test_comment_hygiene.py::test_comments_have_no_decorative_or_redundant_patterns`.
- Never remove linter directives (`# noqa`, `# type: ignore`) or deep-audit
  tags (`deep-audit H1`, `L9`, `D6`, …) from existing code.
  *(Discipline only — no automated check.)*

## 10. History / SQLite

- The store is schema v3 (`runs` + `qa_findings`, `user_version`
  migrations): v1 → v2 adds `media_duration_ms`, v2 → v3 adds
  `parse_issues`, and migrations preserve existing rows. Enforcement:
  `tests/test_hardening_portfolio.py::test_history_migrates_v1_to_v3_without_losing_rows`
  and `tests/test_hardening_portfolio.py::test_history_migrates_v2_to_v3_preserving_media_duration`.
- History records aggregate metrics only: never subtitle texts,
  transcripts, media, API keys, headers or secrets, and unknown fields are
  rejected instead of silently stored. Enforcement:
  `tests/test_hardening_portfolio.py::test_history_schema_has_no_secret_columns`
  and `tests/test_hardening_portfolio.py::test_history_unknown_field_rejected_not_silently_stored`.
- History never breaks execution: storage failures surface as bounded
  `HistoryError`s at the GUI/CLI/API edges and `record_safely` keeps
  processing alive. Enforcement:
  `tests/test_history_failure_paths.py::test_corrupt_database_fails_with_bounded_history_error`.

## 11. Test standard

- The default suite is deterministic: `pytest -m "not network"` — no
  network, no API keys, no Whisper models, no media fixtures. The `network`
  marker is declared in `pyproject.toml` (`[tool.pytest.ini_options]`) and
  network tests run only from `.github/workflows/integration.yml`, which is
  manual-dispatch only. Enforcement: the marker declaration in
  `pyproject.toml` and the `on: workflow_dispatch` trigger plus its
  `-m network` step in `.github/workflows/integration.yml`.
- Ruff is the only linter/formatter: rule families `F`, `E7`, `E9`, `B`
  from `ruff.toml`, checked over `application main.py conftest.py tests tools`
  (§3). Enforcement: `ruff.toml` (`[lint] select`) and the "Lint with ruff"
  / "Check formatting with ruff format" steps of the CI `test` job in
  `.github/workflows/build.yml`.
- Every behaviour fix carries at least one direct regression test; a
  skipped test is never reported as a pass, and opt-in paths (real Whisper
  with `SRT4U_TEST_REAL_WHISPER=1`, real-media end-to-end with
  `SRT4U_E2E_MEDIA`) are documented in `docs/testing.md`.
  *(Discipline only — no automated check.)*
- This manual's citations are themselves guarded: every `tests/…` path and
  test name cited in `AGENTS.md` must exist, and `ABOUT.md` must exist and
  name the current version. Enforcement:
  `tests/test_coherence.py::test_agents_manual_citations_resolve` and
  `tests/test_coherence.py::test_about_md_exists_and_names_current_version`.

## 12. Workflow

- Work happens on a task branch from `main` (`feat/…`, `fix/…`, `docs/…`,
  `chore/…`). Pushing the branch and opening the pull request needs no
  permission. **Merging into `main` and deleting the branch is Miguel's
  call, every time**, even with CI fully green.
  *(Discipline only — no automated check.)*
- The record of the work is git: branch, commits and pull request. There is
  no progress diary in this repository; internal registers live locally
  (§1). *(Discipline only — no automated check.)*
- Before reporting, review `git status`/`git diff`: only the intended
  files, no secrets, no stray artifacts. *(Discipline only — no automated check.)*

## 13. Release pipeline — source of truth: `.github/workflows/build.yml`

- Triggers: pushes to `main`, tags `v*`, pull requests and manual dispatch.
  The three platform builds run only after `test`, `compat-min-pyqt6`,
  `compat-max-pyqt6` and `compat-min-python` all pass (job `needs` in
  `.github/workflows/build.yml`).
- Builds: Windows on `windows-latest` (one-file PyInstaller `.exe`), Linux
  on `ubuntu-22.04` (AppImage + fallback tarball), macOS on `macos-15`
  (`.dmg`, Apple Silicon arm64 only). Each build smoke-tests the real
  binary (`--smoke-test`) and stamps a `RELEASE_VERSION` file from
  `pyproject.toml` next to the artifact. Enforcement, for the stamp
  contract: `tests/test_coherence.py::test_release_workflow_gates_publication_on_tag_validation`.
- The `release` job runs on tags only, and before publishing it validates:
  the tag is a stable `vMAJOR.MINOR.PATCH` equal to the `pyproject.toml`
  version (`tools/release_check.py`), the tag points at the built commit,
  and every artifact's `RELEASE_VERSION` stamp matches the tag. Suffixes
  (`-rc1`, `+build`), missing `v` and four-component tags are refused.
  Enforcement: `tests/test_coherence.py::test_release_workflow_gates_publication_on_tag_validation`,
  `tests/test_coherence.py::test_release_gate_rejects_wrong_version_and_prerelease_tags`
  and `tests/test_coherence.py::test_release_gate_cli_exit_codes`.
- The release ships six assets: `SRT4U-Windows-x64.exe`,
  `SRT4U-Linux-x86_64.AppImage`, `SRT4U-Linux-x86_64.tar.gz`,
  `SRT4U-macOS.dmg`, a CycloneDX SBOM generated from the lockfile
  (`uv export --locked --format cyclonedx1.5`, base stack only) and
  `checksums.txt` (SHA-256 of the binaries and the SBOM). The release body
  is `RELEASE_NOTES.md`. Enforcement:
  `tests/test_coherence.py::test_ci_release_publishes_cyclonedx_sbom` and
  `tests/test_coherence.py::test_release_workflow_gates_publication_on_tag_validation`.
- `RELEASE_NOTES.md` is release-facing and truthful: it must not claim a
  release exists when it does not, and it documents macOS as arm64-only.
  Enforcement: `tests/test_coherence.py::test_release_notes_are_release_facing_not_preparation`.
- House policy overrides the workflow's last step: although `build.yml`
  creates the release as a draft and then promotes it, a release is only
  final after Miguel's test — until he approves, the GitHub release stays
  a **pre-release** and Latest stays on the previous version (§2, §14).
  *(Discipline only — no automated check.)*

## 14. Live state and pending items

State as of 11 December 2026:

- Current version **1.1.0**. The `v1.1.0` GitHub release was published on
  10 December 2026 with all six assets; per house policy it is currently
  set to **pre-release**, pending Miguel's own test of the binaries, and
  **Latest remains v1.0.0**.
- Open pull requests: none, other than the pull request that lands this
  manual.

Closed, verifiable pending list — when an item closes, it leaves this list
in the same task that closes it:

- [ ] `build.yml` promotes a tagged release to stable automatically (its
  final step un-drafts it); the house pre-release gate (§13) is applied
  manually on GitHub afterwards. Decide whether the workflow should create
  pre-releases directly.
- [ ] `THIRD_PARTY_NOTICES.md`'s resolved-version table predates the
  lockfile: it still states that no lockfile exists and lists superseded
  constraints (PyQt6 `<6.12`, the FastAPI 0.146 line, an unpinned
  PyInstaller). Refresh it against `uv.lock`.
- [ ] The bundled FFmpeg binary's effective licence is NOT DETERMINED
  (documented in `THIRD_PARTY_NOTICES.md`): the highest-risk bundled
  component, unresolved upstream.
- [ ] Miguel's test of the 1.1.0 binaries on real devices is the gate for
  promoting `v1.1.0` from pre-release to Latest.
- [ ] The local API has no authentication by design (loopback only, §9);
  any future exposure beyond loopback (for example serving a phone as a
  hub) requires an auth token first.
