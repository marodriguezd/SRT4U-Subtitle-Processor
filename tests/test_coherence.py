"""Coherence invariants (Phase 12): i18n parity, single version, geo, terminology.

Small regression guards for inconsistencies that functional tests do not catch:
a translated UI must never fall back to another language, the product version
must be identical in every layer, owner-location references must use Sevilla,
and CLI/API/GUI must share the same operation names and burn-in terminology.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_VERSION = "1.3.0"
OPERATIONS = {"process", "analyze", "qa", "benchmark", "transcription", "pipeline"}


def _i18n_catalogs():
    from application.services.i18n_service import I18nService

    return I18nService.TRANSLATIONS


def test_i18n_key_parity_and_no_empty_values():
    catalogs = _i18n_catalogs()
    # The UI language set is closed: exactly these six catalogs, no more.
    closed_set = {"es", "en", "de", "fr", "it", "zh-CN"}
    assert set(catalogs) == closed_set
    from application.services.i18n_service import I18nService

    assert set(I18nService.SUPPORTED_LANGUAGES) == closed_set
    reference = set(catalogs["en"])
    assert len(reference) > 200
    for lang, catalog in catalogs.items():
        assert set(catalog) == reference, f"key mismatch in {lang}"
        assert all(value.strip() for value in catalog.values()), (
            f"empty value in {lang}"
        )


def test_transcribe_pipeline_pages_are_translated_not_fallback():
    catalogs = _i18n_catalogs()
    for key in (
        "transcribe.title",
        "transcribe.subtitle",
        "transcribe.btn_start",
        "pipeline.title",
        "pipeline.subtitle",
        "pipeline.btn_start",
    ):
        values = {lang: catalogs[lang][key] for lang in catalogs}
        assert values["en"] != values["es"], f"{key} looks untranslated (en == es)"


def test_single_product_version_everywhere():
    from _toml_compat import load

    pyproject_version = load(ROOT / "pyproject.toml")["project"]["version"]
    assert pyproject_version == EXPECTED_VERSION

    # Single runtime source: application/version.py re-exports the release
    # version used by the API, the GUI pills and the CLI.
    from application.version import APP_VERSION

    assert APP_VERSION == EXPECTED_VERSION

    from application.api.schemas import APP_VERSION as SCHEMAS_APP_VERSION

    assert SCHEMAS_APP_VERSION is APP_VERSION

    from application.api.app import create_app

    assert create_app().openapi()["info"]["version"] == EXPECTED_VERSION

    catalogs = _i18n_catalogs()
    for lang in catalogs:
        assert catalogs[lang]["about.version_pill"] == f"v{EXPECTED_VERSION}"

    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "-m", "application.cli", "--version"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert proc.stdout.strip() == EXPECTED_VERSION


def test_runtime_version_literal_lives_only_in_single_source():
    """The version literal lives only in pyproject.toml + application/version.py;
    every other runtime module derives it via APP_VERSION."""
    # Restrict to application/*.py: pyproject.toml is checked by
    # test_single_product_version_everywhere instead.
    offenders = []
    for path in (ROOT / "application").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if text.count(EXPECTED_VERSION):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == ["application/version.py"], offenders


def test_no_madrid_references_in_product():
    hits = []
    for path in list((ROOT / "application").rglob("*.py")) + list(
        (ROOT / "docs").rglob("*.md")
    ):
        text = path.read_text(encoding="utf-8")
        if "Madrid" in text or "Madri," in text or "马德里" in text:
            hits.append(str(path.relative_to(ROOT)))
    assert hits == [], f"stale owner-location references: {hits}"


def test_author_location_is_sevilla_everywhere():
    catalogs = _i18n_catalogs()
    for lang, catalog in catalogs.items():
        location = catalog["about.author_location"]
        assert (
            "Sevilla" in location
            or "Sevilha" in location
            or "Siviglia" in location
            or "Séville" in location
            or "塞维利亚" in location
        ), lang


def test_history_operations_coherent_cli_api():
    from application.cli import _build_parser

    cli_choices = set()
    for action in _build_parser()._actions:
        if type(action).__name__ == "_SubParsersAction":
            history_parser = action.choices.get("history")
            if history_parser is not None:
                for sub in history_parser._actions:
                    if getattr(sub, "dest", "") == "operation":
                        cli_choices.update(sub.choices or [])
    assert OPERATIONS <= cli_choices, f"CLI history missing: {OPERATIONS - cli_choices}"

    from application.api.app import create_app

    spec = create_app().openapi()
    history_get = spec["paths"]["/api/v1/history"]["get"]
    op_desc = " ".join(
        str(p.get("description", "")) for p in history_get.get("parameters", [])
    )
    for operation in OPERATIONS:
        assert operation in op_desc, f"API history description misses {operation}"


def test_burn_in_terminology_no_quema_in_cli_api():
    for path in list((ROOT / "application").rglob("*.py")):
        if "test" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        assert "quema" not in text.lower(), f"colloquial burn term in {path.name}"


@pytest.mark.parametrize("lang", ["en", "es", "de", "it", "fr", "zh-CN"])
def test_format_placeholders_survive_translation(lang):
    catalogs = _i18n_catalogs()
    for key in (
        "transcribe.backend_info",
        "transcribe.progress_pct",
        "transcribe.error_desc",
        "pipeline.error_desc",
    ):
        source = catalogs["en"][key]
        translated = catalogs[lang][key]
        for placeholder in re.findall(r"\{[a-z_]+\}", source):
            assert placeholder in translated, f"{key} loses {placeholder} in {lang}"


def _pyproject():
    from _toml_compat import load

    return load(ROOT / "pyproject.toml")


def _normalize_requirement(requirement):
    match = re.fullmatch(r"\s*([A-Za-z0-9_.-]+)\s*(.*)\s*", requirement)
    assert match, f"unsupported dependency declaration: {requirement!r}"
    name = re.sub(r"[-_.]+", "-", match.group(1)).casefold()
    return name + match.group(2).replace(" ", "")


def test_install_contract_base_has_desktop_stack():
    """The base install must yield a functional desktop GUI + CLI base."""
    project = _pyproject()["project"]
    base = project["dependencies"]
    assert any(dep.startswith("PyQt6") for dep in base)
    assert not any(dep.startswith("deep-translator") for dep in base)

    desktop_alias = project["optional-dependencies"]["desktop"]
    assert {_normalize_requirement(dep) for dep in desktop_alias} == {
        _normalize_requirement(dep) for dep in base
    }

    extras = project["optional-dependencies"]
    assert "PyQt6" not in " ".join(extras["api"])
    assert "faster-whisper" not in " ".join(base)
    assert "fastapi" not in " ".join(base)
    for extra in ("api", "dev"):
        assert extras[extra]
    assert "transcription" not in extras
    assert project["scripts"]["srt4u"] == "application.cli:main"
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    minimum = re.search(r"PyQt6>=([0-9]+\.[0-9]+\.[0-9]+)", "\n".join(base))
    assert minimum
    assert '"PyQt6>=\\K[0-9]+\\.[0-9]+\\.[0-9]+' in workflow
    assert "pyproject.toml | head -n 1" in workflow
    assert "uv pip install" in workflow

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    readme_es = (ROOT / "README_ES.md").read_text(encoding="utf-8")
    assert "uv sync" in readme and "uv sync" in readme_es


def test_ci_pins_static_ffmpeg_version():
    """Build FFmpeg is pinned by version, never `latest`."""
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")

    # A moving tag breaks reproducibility and is also purged.
    assert "/releases/download/latest/" not in workflow, (
        "FFmpeg debe descargarse de un tag versionado, no de `latest`"
    )
    # No download may come from a publisher without a stable tag.
    assert "github.com/yt-dlp/FFmpeg-Builds/releases/download" not in workflow

    version = re.search(r'FFMPEG_VERSION:\s*"([^"]+)"', workflow)
    assert version, "declare FFMPEG_VERSION in the workflow"
    assert re.fullmatch(r"b\d+\.\d+\.\d+", version.group(1)), version.group(1)

    # All three builds consume the variable, not a repeated literal URL.
    assert "releases/download/${FFMPEG_VERSION}/" in workflow
    assert "releases/download/${{ env.FFMPEG_VERSION }}/" in workflow
    for asset in (
        "ffmpeg-win32-x64",
        "ffmpeg-linux-x64",
        "ffmpeg-darwin-arm64",
        "ffmpeg-darwin-x64",
    ):
        assert asset in workflow, asset

    # appimagetool ships inside the published AppImage: it must also be pinned,
    # otherwise the binary would keep varying between builds even with FFmpeg fixed.
    appimage = re.search(r'APPIMAGETOOL_VERSION:\s*"([^"]+)"', workflow)
    assert appimage, "declare APPIMAGETOOL_VERSION in the workflow"
    assert re.fullmatch(r"\d+\.\d+\.\d+", appimage.group(1)), appimage.group(1)
    assert "appimagetool/releases/download/${APPIMAGETOOL_VERSION}/" in workflow
    assert "appimagetool/releases/download/continuous/" not in workflow


def test_ci_installs_the_api_extra_for_the_test_suite():
    """The suite imports fastapi at module level: CI must install `[api]`.

    Without the extra, `pytest` aborts during collection with
    `ModuleNotFoundError: No module named 'fastapi'` in test_api.py,
    test_pipeline.py and test_transcription.py, and the failure takes down `test`
    and `compat-min-pyqt6`, which in turn skips the three builds and the release.
    The targeted minimum-Python job runs the same guards and needs it too.
    """
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")

    for module in (
        "tests/test_api.py",
        "tests/test_pipeline.py",
        "tests/test_transcription.py",
    ):
        assert "fastapi" in (ROOT / module).read_text(encoding="utf-8"), module

    # Every job running the suite must install the extra.
    test_job = workflow.split("\n  test:", 1)[1].split("\n  compat-min-pyqt6:", 1)[0]
    pyqt6_job = workflow.split("\n  compat-min-pyqt6:", 1)[1].split(
        "\n  compat-min-python:", 1
    )[0]
    python_job = workflow.split("\n  compat-min-python:", 1)[1].split(
        "\n  build-windows:", 1
    )[0]
    # The test job installs the extra from the lockfile (`uv sync --locked
    # --extra api`); the compat jobs install ranges because they test minimums.
    assert "uv sync --locked" in test_job and "--extra api" in test_job, (
        "job test must install the [api] extra from the lockfile"
    )
    # The test job runs the suite through the Gauntlet (tools/gauntlet.py).
    assert "tools/gauntlet.py" in test_job
    for name, block in (
        ("compat-min-pyqt6", pyqt6_job),
        ("compat-min-python", python_job),
    ):
        assert '".[api' in block, f"job {name} must install the [api] extra"
        assert "python -m pytest" in block, name

    # The extra comes from pyproject: the workflow must not re-declare its pins.
    extras = _pyproject()["project"]["optional-dependencies"]["api"]
    for dep in extras:
        assert dep not in workflow, f"{dep} no debe duplicarse en el workflow"


def test_ci_release_is_the_only_job_with_write_permission():
    """`contents: write` only in `release`; the rest must stay read-only."""
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    assert re.search(r"^permissions:\n  contents: read$", workflow, re.M)
    assert workflow.count("contents: write") == 1
    # And it must be the job publishing the release, no other.
    release_block = workflow.split("\n  release:", 1)[1]
    assert "contents: write" in release_block


# Release hardening


def _release_check_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "release_check", ROOT / "tools" / "release_check.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_release_workflow_gates_publication_on_tag_validation():
    """The `v*` trigger is wide; the release job must be the real gate."""
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    release_block = workflow.split("\n  release:", 1)[1]
    assert "tools/release_check.py" in release_block, (
        "el job release debe ejecutar la puerta de tag antes de publicar"
    )
    assert "github.ref_name" in release_block
    # Provenance: the tag must point at the published commit (no API).
    assert "git rev-parse" in release_block and "refs/tags/" in release_block
    assert "github.sha" in release_block
    # Artifact provenance: each build stamps RELEASE_VERSION and the release
    # job compares it with the tag; the binary's Python is compressed.
    _JOB_ORDER = [
        "test",
        "compat-min-pyqt6",
        "build-windows",
        "build-linux",
        "build-macos",
        "release",
    ]

    def _job_block(name):
        start = workflow.split(f"\n  {name}:", 1)[1]
        nxt = _JOB_ORDER[_JOB_ORDER.index(name) + 1]
        return start.split(f"\n  {nxt}:", 1)[0]

    for job in ("build-windows", "build-linux", "build-macos"):
        job_block = _job_block(job)
        assert "Stamp release version" in job_block, job
        assert "RELEASE_VERSION" in job_block, job
    assert "RELEASE_VERSION" in release_block
    assert "does not contain version" in release_block
    # It publishes from the versioned body, always as a pre-release: the
    # house policy (Miguel promotes to Latest after testing) is mechanized.
    assert "body_path: RELEASE_NOTES.md" in release_block
    assert "prerelease: true" in release_block


def test_release_gate_rejects_wrong_version_and_prerelease_tags():
    """v<X.Y.Z+1>, prereleases and suffixed tags must never publish."""
    tool = _release_check_module()
    pyproject = ROOT / "pyproject.toml"
    major, minor, patch = (int(part) for part in EXPECTED_VERSION.split("."))

    assert tool.check_tag(f"v{EXPECTED_VERSION}", pyproject) is None

    for bad_tag in (
        f"v{major}.{minor}.{patch + 1}",  # v1.5.0-style future bump
        f"v{major}.{minor}.{patch - 1}" if patch else f"v{major}.{minor - 1}.0",
        f"v{major + 1}.0.0",
        f"v{EXPECTED_VERSION}-rc1",
        f"v{EXPECTED_VERSION}-beta1",
        f"v{EXPECTED_VERSION}+build.7",
        f"{EXPECTED_VERSION}",  # without the 'v'
        f"v{EXPECTED_VERSION}.1",  # four components
    ):
        reason = tool.check_tag(bad_tag, pyproject)
        assert reason is not None, f"{bad_tag} debe rechazarse"
        assert bad_tag in reason, reason


def test_release_gate_cli_exit_codes():
    """The workflow relies on exit codes: 0 publish, 1 refuse."""
    import subprocess
    import sys

    tool = ROOT / "tools" / "release_check.py"
    ok = subprocess.run(
        [sys.executable, str(tool), f"v{EXPECTED_VERSION}"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert ok.returncode == 0, ok.stderr
    bad = subprocess.run(
        [sys.executable, str(tool), f"v{EXPECTED_VERSION}-rc1"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert bad.returncode == 1
    assert bad.stderr.strip()


def test_release_notes_are_release_facing_not_preparation():
    """RELEASE_NOTES.md must not claim a release exists when it does not; the
    current publishing state is whatever GitHub reports (draft / published /
    not-yet-tagged)."""
    notes = (ROOT / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    # May truthfully say "prepared / not yet published"; must not invent a
    # published release or a latest version that differs from GitHub.
    assert f"SRT4U {EXPECTED_VERSION}" in notes
    # macOS stays documented as arm64-only, never universal.
    assert "Apple Silicon (arm64)" in notes
    assert "x86_64 build is produced" not in notes
    # Must state that Intel x86_64 Macs are unsupported; the official 1.0.0
    # wording is one accepted phrasing.
    intel_exclusion = (
        "x86_64 build is NOT produced" in notes
        or "no x86_64 build" in notes.lower()
        or "Intel x86_64 Macs are not supported" in notes
        or "will not launch on Intel Macs" in notes
    )
    assert intel_exclusion


def test_current_docs_describe_history_schema_v3():
    """Current-state docs must match SCHEMA_VERSION (v3, parse_issues)."""
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "schema v3" in agents
    assert "schema v2" not in agents
    database = (ROOT / "docs/database.md").read_text(encoding="utf-8")
    assert "## Schema (v3)" in database
    from application.services import history_store

    assert history_store.SCHEMA_VERSION == 3
    assert "parse_issues" in history_store._MIGRATIONS[3]


def test_api_contract_declares_parse_issues_in_openapi():
    """The served OpenAPI must document the /process parse_issues payload."""
    from application.api.app import create_app

    spec = create_app().openapi()
    schemas = spec["components"]["schemas"]
    assert "ProcessResultModel" in schemas
    assert "ParseIssueModel" in schemas
    assert set(schemas["ParseIssueModel"]["properties"]) == {
        "kind",
        "reason",
        "line",
        "snippet",
    }
    parse_issues = schemas["ProcessResultModel"]["properties"]["parse_issues"]
    assert parse_issues["type"] == "array"
    assert parse_issues["items"]["$ref"].endswith("ParseIssueModel")


def test_api_contract_documents_job_result_shape():
    """JobStatusResponse.result must reference the job-result models.

    The slow operations return their payload inside `result`; the served
    OpenAPI documents it as a nullable union of ProcessResultModel /
    TranslationResultModel / TranscriptionResultModel instead of an opaque
    Any, so clients can discover the real shape (including parse_issues).
    """
    from application.api.app import create_app

    spec = create_app().openapi()
    schemas = spec["components"]["schemas"]
    job_status = schemas["JobStatusResponse"]
    result = job_status["properties"]["result"]
    refs = {
        item["$ref"].rsplit("/", 1)[-1] for item in result["anyOf"] if "$ref" in item
    }
    assert {
        "ProcessResultModel",
        "TranslationResultModel",
        "TranscriptionResultModel",
    } <= refs
    # Nullable: null carries the running/failed/cancelled states.
    assert any(item.get("type") == "null" for item in result["anyOf"])
    # The documented models are really present and ProcessResultModel keeps
    # exposing parse_issues to OpenAPI clients.
    for name in refs:
        assert name in schemas
    assert "parse_issues" in schemas["ProcessResultModel"]["properties"]


# Dependency locking (uv.lock + SBOM)


def _lockfile_packages():
    """Parse uv.lock [[package]] blocks into ({name: [versions]}, raw text)."""
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    packages = {}
    for name, version in re.findall(
        r'\[\[package\]\]\nname = "([^"]+)"\nversion = "([^"]+)"', lock
    ):
        packages.setdefault(name.lower(), []).append(version)
    return lock, packages


def test_lockfile_exists_and_pins_match_pyproject_ranges():
    """uv.lock pins every direct dependency inside its pyproject range, with hashes.

    The lock is the reproducible record of pyproject.toml: `uv lock --check`
    in CI (via `uv sync --locked`) fails when the two drift apart, so the
    lock must be regenerated — never hand-edited — after any pyproject change
    (see docs/dependency-locking.md).
    """
    from packaging.requirements import Requirement
    from packaging.version import Version

    assert (ROOT / "uv.lock").is_file(), "uv.lock is missing; run `uv lock`"
    lock_text, packages = _lockfile_packages()
    # Lockfile format version + a hash per artifact (sdist + wheels).
    assert lock_text.startswith("version = 1\n")
    assert lock_text.count("sha256:") > 100, "lockfile artifacts must be hashed"

    project = _pyproject()["project"]
    assert (
        lock_text.split("requires-python = ", 1)[1].split("\n", 1)[0].strip('"')
        == project["requires-python"]
    )

    direct = list(project["dependencies"])
    for extra in project["optional-dependencies"].values():
        direct.extend(extra)
    assert direct, "no direct dependencies declared"
    for dep in direct:
        req = Requirement(dep)
        versions = packages.get(req.name.lower())
        assert versions, f"{req.name} missing from uv.lock"
        for version in versions:
            assert Version(version) in req.specifier, (
                f"locked {req.name}=={version} outside {req.specifier}"
            )


def test_ci_test_job_installs_from_the_lockfile_not_ranges():
    """The test job installs the pinned, hashed lockfile, not ranges.

    `uv sync --locked` fails when uv.lock is stale, so a forgotten `uv lock`
    can never ship. pytest/pytest-cov/ruff come from the lock (dev extra),
    never from an unpinned `pip install pytest` line.
    """
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    test_job = workflow.split("\n  test:", 1)[1].split("\n  compat-min-pyqt6:", 1)[0]
    assert "uv sync --locked --extra api --extra dev" in test_job
    assert "pip install" not in test_job
    assert "requirements.txt" not in test_job
    _, packages = _lockfile_packages()
    for tool in ("pytest", "pytest-cov", "ruff"):
        assert packages.get(tool), f"{tool} missing from uv.lock"


def test_ci_build_jobs_install_from_lockfile_with_pinned_build_tools():
    """All three builds install the lock + the pinned build group.

    PyInstaller and Pillow are build-only tools: pinned in
    pyproject [dependency-groups] build (never runtime dependencies) and
    hash-locked in uv.lock. The jobs run PyInstaller from the synced venv
    (`uv run --no-sync --frozen`), so no unpinned `pip install pyinstaller`
    / `pip install pillow` line may remain in any build job.
    """
    from packaging.requirements import Requirement

    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")

    def _job_block(name, nxt):
        return workflow.split(f"\n  {name}:", 1)[1].split(f"\n  {nxt}:", 1)[0]

    for job, nxt in (
        ("build-windows", "build-linux"),
        ("build-linux", "build-macos"),
        ("build-macos", "release"),
    ):
        block = _job_block(job, nxt)
        assert "uv sync --locked --no-dev --group build" in block, job
        assert "uv run --no-sync --frozen pyinstaller" in block, job
        assert "pip install pyinstaller" not in block, job
        assert "pip install pillow" not in block, job
        assert "requirements.txt" not in block, job

    groups = _pyproject()["dependency-groups"]
    build = {
        Requirement(dep).name.lower(): str(Requirement(dep).specifier)
        for dep in groups["build"]
    }
    assert build == {"pyinstaller": "==6.22.3", "pillow": "==13.0.0"}, build
    _, packages = _lockfile_packages()
    assert packages["pyinstaller"] == ["6.22.3"]
    assert packages["pillow"] == ["13.0.0"]


def test_uv_is_the_only_python_toolchain_in_ci():
    """uv standard: no pip, no requirements.txt, anywhere in CI.

    Every workflow installs through uv (`uv sync --locked` from the lock,
    or `uv pip install` resolving the declared ranges in the compat jobs,
    which deliberately test outside the lock). A bare `pip install`,
    `python -m pip`, a pip cache or a resurrected requirements.txt fails
    here. `uv pip install` itself is uv, so the bare-pip patterns are
    matched with a lookbehind.
    """
    assert not (ROOT / "requirements.txt").exists()
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    assert workflows
    for workflow in workflows:
        text = workflow.read_text(encoding="utf-8")
        assert not re.search(r"(?<!uv )pip install", text), workflow.name
        assert "python -m pip" not in text, workflow.name
        assert "cache: 'pip'" not in text, workflow.name
        assert "requirements.txt" not in text, workflow.name


def test_ci_release_publishes_cyclonedx_sbom():
    """The release job generates a CycloneDX SBOM from the lock and ships it.

    The SBOM covers the runtime dependencies inside the three binaries (base
    stack only) and is checksummed next to them, so a release can be audited
    without rebuilding.
    """
    workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
    release_block = workflow.split("\n  release:", 1)[1]
    assert "uv export --locked --format cyclonedx1.5 --no-dev" in release_block
    assert "release-dist/sbom.cdx.json" in release_block
    assert "sha256sum SRT4U-* sbom.cdx.json > checksums.txt" in release_block
    # The SBOM is validated as CycloneDX before publishing and uploaded as a
    # release asset alongside the binaries and the checksums.
    assert '"bomFormat"] == "CycloneDX"' in release_block
    assert workflow.count("release-dist/sbom.cdx.json") >= 2


# Agent manual (AGENTS.md / ABOUT.md)


def test_agents_manual_citations_resolve():
    """Every test path (and test name) cited in AGENTS.md must exist.

    The manual is normative because its rules point at real enforcement:
    a citation that rots would silently turn a checked rule into prose.
    """
    manual = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    cited_paths = set(re.findall(r"tests/[\w/]+\.py", manual))
    assert cited_paths, "AGENTS.md must cite its enforcement tests"
    missing = [path for path in sorted(cited_paths) if not (ROOT / path).is_file()]
    assert not missing, f"AGENTS.md cites missing test files: {missing}"

    citations = set(re.findall(r"(tests/[\w/]+\.py)::(test_\w+)", manual))
    assert citations, "AGENTS.md must cite enforcement tests by name"
    unresolved = []
    for path, name in sorted(citations):
        source = (ROOT / path).read_text(encoding="utf-8")
        if not re.search(rf"^def {name}\(", source, re.M):
            unresolved.append(f"{path}::{name}")
    assert not unresolved, f"AGENTS.md cites missing tests: {unresolved}"


def test_about_md_exists_and_names_current_version():
    """ABOUT.md is the public description: it must track the release."""
    about = (ROOT / "ABOUT.md").read_text(encoding="utf-8")
    assert EXPECTED_VERSION in about
    assert "GPL-3.0-only" in about
