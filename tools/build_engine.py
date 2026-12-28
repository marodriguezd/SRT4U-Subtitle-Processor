#!/usr/bin/env python3
"""Build the bundled Blood engine into ``assets/engine/``.

The engine sources live in ``engine/`` (Blood 0.0.25, pinned by
``engine/core/package.lock``). This script locks the engine's package
dependencies, runs its test suite, builds the release binary and
places it where the PyInstaller data list already ships it. Without
the binary the application simply uses its Python fallback, so this
step is an optimization gate, never a runtime requirement.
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


def main() -> int:
    blood = find_blood()
    run([blood, "pkg", "lock"], ENGINE / "core")
    run([blood, "test"], ENGINE)
    run([blood, "build", "--release"], ENGINE / "job")
    suffix = ".exe" if os.name == "nt" else ""
    built = ENGINE / "job" / f"job{suffix}"
    if not built.exists():
        raise SystemExit(f"engine build produced no binary at {built}")
    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    target = TARGET_DIR / f"srt4u-engine{suffix}"
    shutil.copy2(built, target)
    if os.name != "nt":
        target.chmod(0o755)
    print(f"engine: {target} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
