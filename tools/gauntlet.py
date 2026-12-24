"""The Gauntlet: the single verification gate for SRT4U, local and CI alike.

Run it from the repository root, with the project environment active:

    uv run python tools/gauntlet.py
    .venv/bin/python tools/gauntlet.py        # when the venv already exists

Steps run in order and the gate stops at the first failure:

    0. Fixture guard: tests/fixtures/ must be untouched (fixtures are frozen).
    1. ruff format --check .
    2. ruff check .            (rule families in ruff.toml)
    3. Type check: mypy over application/ at the strict flag set
       (tools/typecheck.py).
    4. Full deterministic suite: pytest tests/ -m "not network", with the
       coverage floor CI has always enforced (--cov-fail-under=62).
    5. Guardrail tests on their own, for visibility: coherence, comment
       hygiene and the mechanized manual rules in tests/test_guardrails.py.

Known-flake protocol (step 4 only): exactly one test is a known timing
flake, named in KNOWN_FLAKES below. If it is the ONLY failure of the full
suite, its file is re-run solo and both results are reported; the step
passes only when the solo run is green. Any other failure, or the flake
failing again solo, fails the gate. Standard library only.

Visibility: every run also writes a phase log to ``gauntlet.log`` in the
repository root — one timestamped line when each step starts and ends,
plus the run's start and verdict lines — so a long run is never a black
box: a fresh last line means it is alive, a stopped clock means it is
hung. CI uploads the file as an artifact on every run, pass or fail.
The checks, their order and the verdict are unchanged by the log.
"""

import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The one known timing-sensitive test (see the module docstring): it can
# lose its race under full-suite load and passes deterministically solo.
KNOWN_FLAKES = {
    "tests/test_burn_in_concurrency.py::test_burn_in_worker_destination_collision",
}
_FLAKE_FILE = "tests/test_burn_in_concurrency.py"

LOG_PATH = ROOT / "gauntlet.log"

_PYTEST_BASE = [sys.executable, "-m", "pytest", "-q", "-m", "not network"]
_COVERAGE = ["--cov=application", "--cov-report=term-missing", "--cov-fail-under=62"]


def _run(argv, capture=False):
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    if capture:
        return subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True)
    return subprocess.run(argv, cwd=ROOT, env=env)


# The running step's number, title and start, so main() can close its
# phase-log line with the outcome and the elapsed time.
_CURRENT_STEP = {"number": -1, "title": "", "started": 0.0}


def _phase_log(message):
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(f"[{stamp}] {message}\n")


def _step(number, title):
    _CURRENT_STEP.update(number=number, title=title, started=time.monotonic())
    _phase_log(f"step {number} START: {title}")
    print(f"\n=== Gauntlet step {number}: {title} ===", flush=True)


def _step_end(outcome):
    number = _CURRENT_STEP["number"]
    title = _CURRENT_STEP["title"]
    elapsed = time.monotonic() - _CURRENT_STEP["started"]
    verdict = "OK" if outcome == 0 else "FAILED"
    _phase_log(f"step {number} {verdict}: {title} ({elapsed:.0f}s)")


def _fail(number, title, detail=""):
    print(f"\nGAUNTLET FAILED at step {number} ({title}).")
    if detail:
        print(detail)
    return 1


def _fixture_guard():
    _step(0, "fixture guard (tests/fixtures/ is frozen)")
    result = _run(
        ["git", "status", "--porcelain", "--", "tests/fixtures/"], capture=True
    )
    if result.returncode != 0:
        return _fail(0, "fixture guard", "git status failed; the guard cannot run.")
    dirty = result.stdout.strip()
    if dirty:
        return _fail(0, "fixture guard", f"fixtures were modified:\n{dirty}")
    print("fixtures untouched")
    return 0


def _ruff_step(number, title, args):
    _step(number, title)
    result = _run([sys.executable, "-m", "ruff", *args])
    if result.returncode != 0:
        return _fail(number, title, f"ruff exited with {result.returncode}")
    return 0


def _failed_test_ids(pytest_output):
    ids = set()
    for line in pytest_output.splitlines():
        if line.startswith("FAILED "):
            ids.add(line[len("FAILED ") :].split(" - ")[0].strip())
    return ids


def _typecheck_step():
    _step(3, "type check (mypy, strict, application/)")
    result = _run([sys.executable, "tools/typecheck.py"])
    if result.returncode != 0:
        return _fail(3, "type check", f"typecheck exited with {result.returncode}")
    return 0


def _full_suite():
    _step(4, 'full suite (pytest -m "not network", coverage floor 62%)')
    result = _run([*_PYTEST_BASE, "tests/", *_COVERAGE], capture=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    if result.returncode == 0:
        return 0
    failed = _failed_test_ids(result.stdout)
    if failed != KNOWN_FLAKES:
        return _fail(
            4, "full suite", f"failures outside the flake protocol: {sorted(failed)}"
        )
    print("\nKnown flake was the only failure; re-running its file solo...")
    solo = _run([*_PYTEST_BASE, _FLAKE_FILE], capture=True)
    sys.stdout.write(solo.stdout)
    sys.stderr.write(solo.stderr)
    print(
        "Flake protocol: full suite FAILED "
        f"{sorted(failed)}; solo re-run {'PASSED' if solo.returncode == 0 else 'FAILED'}."
    )
    if solo.returncode != 0:
        return _fail(4, "full suite", "the known flake also failed its solo re-run")
    return 0


def _guardrails():
    _step(5, "guardrail tests (coherence, comment hygiene, guardrails)")
    result = _run(
        [
            *_PYTEST_BASE,
            "tests/test_coherence.py",
            "tests/test_comment_hygiene.py",
            "tests/test_guardrails.py",
        ]
    )
    if result.returncode != 0:
        return _fail(5, "guardrail tests", f"pytest exited with {result.returncode}")
    return 0


def main():
    LOG_PATH.write_text("", encoding="utf-8")
    _phase_log("gauntlet run started")
    started = time.monotonic()
    steps = [
        _fixture_guard,
        lambda: _ruff_step(1, "ruff format --check .", ["format", "--check", "."]),
        lambda: _ruff_step(2, "ruff check .", ["check", "."]),
        _typecheck_step,
        _full_suite,
        _guardrails,
    ]
    for step in steps:
        outcome = step()
        _step_end(outcome)
        if outcome != 0:
            _phase_log(
                f"GAUNTLET FAILED at step {_CURRENT_STEP['number']} "
                f"({_CURRENT_STEP['title']})"
            )
            return outcome
    elapsed = time.monotonic() - started
    _phase_log(f"GAUNTLET PASSED (all steps green in {elapsed:.0f}s)")
    print(f"\nGAUNTLET PASSED (all steps green in {elapsed:.0f}s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
