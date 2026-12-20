"""Type-check gate: mypy over ``application/`` at the strict flag set.

The adoption (2026-12-20) hardened the package module by module until
the open inventory reached zero; since then the strict flags in
``pyproject.toml`` apply to the whole package and this gate is a plain
full run: any mypy error anywhere in ``application/`` fails it. It is
step 3 of the Gauntlet and can also run on its own.

Usage: ``uv run python tools/typecheck.py`` (exit 0 = clean, 1 = type
errors, 2 = mypy did not run).
"""

from __future__ import annotations

import subprocess
import sys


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
    errors = [line for line in proc.stdout.splitlines() if ": error: " in line]
    for line in errors:
        print(line)
    print(f"typecheck: {len(errors)} error(s) in application/")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
