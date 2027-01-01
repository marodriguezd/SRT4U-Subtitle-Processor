#!/usr/bin/env python3
"""Build the bundled Blood binaries into ``assets/engine/``.

The sources live in ``engine/`` (Blood 0.0.25, pinned by the package
locks). This script locks the workspace packages' dependencies,
runs its test suite, builds the release binaries — the engine and
the companion tools binary — and places them where the PyInstaller
data list already ships them. Without a binary the application
simply uses its Python fallback, so this step is an optimization
gate, never a runtime requirement.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "engine"
TARGET_DIR = ROOT / "assets" / "engine"


def find_blood() -> str:
    found = shutil.which("blood")
    if found:
        return found
    candidate = Path.home() / ".blood" / "bin" / "blood"
    if candidate.exists():
        return str(candidate)
    raise SystemExit(
        "blood not found: install Blood 0.0.25 "
        "(curl -fsSL https://blood-lang.org/install.sh | sh -s -- --version 0.0.25)"
    )


def run(cmd: list[str], cwd: Path) -> None:
    print(f"+ {' '.join(cmd)}  (in {cwd})", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def _place(built: Path, name: str) -> None:
    if not built.exists():
        raise SystemExit(f"build produced no binary at {built}")
    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    target = TARGET_DIR / name
    shutil.copy2(built, target)
    if os.name != "nt":
        target.chmod(0o755)
    print(f"{name}: {target} ({target.stat().st_size} bytes)")


def main() -> int:
    blood = find_blood()
    run([blood, "pkg", "lock"], ENGINE / "core")
    run([blood, "pkg", "lock"], ENGINE / "retime")
    run([blood, "pkg", "lock"], ENGINE / "extract")
    run([blood, "pkg", "lock"], ENGINE / "mergesplit")
    run([blood, "pkg", "lock"], ENGINE / "studioedit")
    run([blood, "pkg", "lock"], ENGINE / "qarepair")
    run([blood, "pkg", "lock"], ENGINE / "tools")
    run([blood, "test"], ENGINE)
    suffix = ".exe" if os.name == "nt" else ""
    run([blood, "build", "--release"], ENGINE / "job")
    _place(ENGINE / "job" / f"job{suffix}", f"srt4u-engine{suffix}")
    run([blood, "build", "--release"], ENGINE / "tools")
    _place(ENGINE / "tools" / f"tools{suffix}", f"srt4u-tools{suffix}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
