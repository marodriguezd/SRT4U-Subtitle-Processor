"""Client for the bundled native engine (Blood; shared Rust layer).

The engine is an optimization, never a requirement: every failure
mode returns None and the caller computes the same result with the
Python implementation, which stays as the reference and the oracle.
"""

import json
import logging
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

ENGINE_FORMATS = frozenset({"srt", "vtt", "ass", "txt"})
# Every engine format is wired: the ASS parser unescapes \{ and \},
# so items rebuilt from engine output match the Python reference.
WIRED_FORMATS = frozenset({"srt", "vtt", "ass", "txt"})
JOB_TIMEOUT_SECONDS = 600


@dataclass(frozen=True)
class EngineResult:
    """One finished engine job: rendered output plus its JSON report."""

    output_content: str
    report: dict[str, Any]


def find_engine() -> Optional[Path]:
    """Locate the engine binary, or None when this install has none."""
    override = os.environ.get("SRT4U_ENGINE")
    if override:
        candidate = Path(override)
        return candidate if candidate.is_file() else None
    name = "srt4u-engine.exe" if sys.platform.startswith("win") else "srt4u-engine"
    roots = [Path(getattr(sys, "_MEIPASS", "") or ".")]
    roots.append(Path(__file__).resolve().parents[2])
    for root in roots:
        candidate = root / "assets" / "engine" / name
        if candidate.is_file():
            return candidate
    return None


def run_engine_job(
    *,
    input_path: str,
    input_format: str,
    clean: bool,
    target_format: str,
    qa: bool,
    analytics: bool,
) -> Optional[EngineResult]:
    """Run one engine job; None means the caller falls back to Python."""
    engine = find_engine()
    if engine is None or input_format not in ENGINE_FORMATS:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="srt4u-engine-") as work:
            work_dir = Path(work)
            output_path = work_dir / "output.txt"
            report_path = work_dir / "report.json"
            spec = {
                "input_path": str(Path(input_path).resolve()),
                "input_format": input_format,
                "clean": clean,
                "target_format": target_format,
                "qa": qa,
                "analytics": analytics,
                "output_path": str(output_path),
                "report_path": str(report_path),
            }
            spec_path = work_dir / "job.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            completed = subprocess.run(
                [str(engine), str(spec_path)],
                capture_output=True,
                timeout=JOB_TIMEOUT_SECONDS,
                check=False,
            )
            if completed.returncode != 0 or not output_path.is_file():
                logger.warning(
                    "engine job failed (exit %s); falling back to Python",
                    completed.returncode,
                )
                return None
            report = json.loads(report_path.read_text(encoding="utf-8"))
            output = output_path.read_text(encoding="utf-8")
            return EngineResult(output_content=output, report=report)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        logger.warning("engine job unavailable (%s); falling back to Python", exc)
        return None
