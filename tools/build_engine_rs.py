#!/usr/bin/env python3
"""Build the bundled Rust engine into ``assets/engine/``.

The Rust twin of the Blood engine lives in ``engine-rs/`` (a cargo
workspace: core library plus the ``srt4u-engine`` job binary). This
script runs its test suite, builds the release binary and places it
where the PyInstaller data list already ships it. On Windows this is
the engine build; on Linux and macOS it builds the shared Rust layer.
Without the binary the application simply uses its Python fallback,
so this step is an optimization gate, never a runtime requirement.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE_RS = ROOT / "engine-rs"
TARGET_DIR = ROOT / "assets" / "engine"


def find_cargo() -> str:
    found = shutil.which("cargo")
    if found:
        return found
    # The rustup shim is cargo.exe on Windows; without the suffix the
    # fallback path never exists there and the build dies before starting.
    suffix = ".exe" if os.name == "nt" else ""
    candidate = Path.home() / ".cargo" / "bin" / f"cargo{suffix}"
    if candidate.exists():
        return str(candidate)
    raise SystemExit("cargo not found: install the Rust toolchain (https://rustup.rs)")


def run(cmd: list[str], cwd: Path) -> None:
    print(f"+ {' '.join(cmd)}  (in {cwd})", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def main() -> int:
    cargo = find_cargo()
    run([cargo, "test"], ENGINE_RS)
    run([cargo, "build", "--release"], ENGINE_RS)
    suffix = ".exe" if os.name == "nt" else ""
    built = ENGINE_RS / "target" / "release" / f"srt4u-engine{suffix}"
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
