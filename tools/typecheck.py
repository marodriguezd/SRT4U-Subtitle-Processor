"""Type-check gate for the modules locked at strict (adoption piece 2).

Runs mypy over ``application/`` with the project configuration and
fails only when an error lands in a locked module — the modules whose
``[[tool.mypy.overrides]]`` entry in ``pyproject.toml`` carries the
strict flags. Errors elsewhere are reported as the remaining inventory
for the module-by-module hardening (piece 3); when that inventory
reaches zero this gate becomes a plain full run (piece 4).

Usage: ``uv run python tools/typecheck.py`` (exit 0 = no locked module
regressed, 1 = a locked module has errors, 2 = mypy did not run).
"""

from __future__ import annotations

import re
import subprocess
import sys

# Mirror of the strict-override module list in pyproject.toml; the two
# change together in the same PR whenever a module is locked.
LOCKED_MODULES = (
    "application",
    "application.cli",
    "application.api",
    "application.api.app",
    "application.api.jobs",
    "application.api.deps",
    "application.api.routes",
    "application.api.routes.analyze",
    "application.api.routes.benchmarks",
    "application.api.routes.health",
    "application.api.routes.history",
    "application.api.routes.jobs",
    "application.api.routes.pipeline",
    "application.api.routes.qa",
    "application.api.routes.transcribe",
    "application.api.routes.translate",
    "application.api.schemas",
    "application.platform_utils",
    "application.services",
    "application.services.atomic_write",
    "application.services.history_store",
    "application.services.i18n_service",
    "application.logging_setup",
    "application.services.ass_utils",
    "application.services.config_service",
    "application.services.media_pipeline",
    "application.services.subtitle_analytics",
    "application.services.transcription_service",
    "application.services.translation_benchmark",
    "application.services.translation_models",
    "application.services.translation_providers",
    "application.services.translation_service",
    "application.services.timestamps",
    "application.services.subtitle_qa",
    "application.services.subtitle_service",
    "application.services.transcription_providers",
    "application.services.transcription_whisper",
    "application.services.transcription_models",
    "application.services.video_burner_service",
    "application.ui",
    "application.ui.burn_in_dialog",
    "application.ui.file_dialogs",
    "application.ui.icons",
    "application.ui.message_boxes",
    "application.ui.styles",
    "application.ui.main_window",
    "application.ui.widgets",
    "application.version",
)

_ERROR_LINE = re.compile(r"^(?P<path>application/[^:]+):\d+: error: ")


def _module_of(path: str) -> str:
    dotted = path.removesuffix(".py").replace("/", ".")
    return dotted.removesuffix(".__init__")


def main() -> int:
    proc = subprocess.run(
        [sys.executable, "-m", "mypy", "--no-error-summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode not in (0, 1):
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        print("typecheck: mypy itself failed to run", file=sys.stderr)
        return 2
    locked_errors: list[str] = []
    open_errors = 0
    for line in proc.stdout.splitlines():
        match = _ERROR_LINE.match(line)
        if match is None:
            continue
        if _module_of(match.group("path")) in LOCKED_MODULES:
            locked_errors.append(line)
        else:
            open_errors += 1
    for line in locked_errors:
        print(line)
    print(
        f"typecheck: {len(locked_errors)} error(s) in locked modules, "
        f"{open_errors} still open elsewhere"
    )
    return 1 if locked_errors else 0


if __name__ == "__main__":
    sys.exit(main())
