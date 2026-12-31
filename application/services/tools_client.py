"""Client for the bundled companion tools binary (Blood).

The tools binary is an optimization, never a requirement: every
failure mode returns None and the caller computes the same result
with the Python implementation, which stays as the reference and
the oracle. Same discipline as the engine client.
"""

import logging
import os
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

RETIME_TIMEOUT_SECONDS = 600


def find_tools() -> Optional[Path]:
    """Locate the tools binary, or None when this install has none."""
    override = os.environ.get("SRT4U_TOOLS")
    if override:
        candidate = Path(override)
        return candidate if candidate.is_file() else None
    name = "srt4u-tools.exe" if sys.platform.startswith("win") else "srt4u-tools"
    roots = [Path(getattr(sys, "_MEIPASS", "") or ".")]
    roots.append(Path(__file__).resolve().parents[2])
    for root in roots:
        candidate = root / "assets" / "engine" / name
        if candidate.is_file():
            return candidate
    return None


def run_retime_cues(
    pairs: list[tuple[int, int]], shift_ms: int, scale: Optional[Fraction]
) -> Optional[list[tuple[int, int]]]:
    """Retime cue times with the tools binary; None means Python computes.

    The scale travels as its exact fraction text, the grammar the
    port parses with the same rules as ``parse_scale_factor``; a
    result outside the port's exact domain is a typed refusal and
    also lands here as None, so the Python bignum path answers.
    """
    if not pairs:
        return None
    tools = find_tools()
    if tools is None:
        return None
    scale_text = "none" if scale is None else str(scale)
    stdin = "".join(f"{start} {end}\n" for start, end in pairs)
    try:
        completed = subprocess.run(
            [str(tools), "retime", "cues", str(shift_ms), scale_text],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=RETIME_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("tools binary unavailable (%s); falling back to Python", exc)
        return None
    if completed.returncode != 0 or completed.stdout.strip() == "ERROR":
        logger.warning(
            "tools retime failed (exit %s); falling back to Python",
            completed.returncode,
        )
        return None
    try:
        retimed = []
        for line in completed.stdout.splitlines():
            if not line.strip():
                continue
            start_text, end_text = line.split()
            retimed.append((int(start_text), int(end_text)))
    except ValueError:
        logger.warning("tools retime output unparsable; falling back to Python")
        return None
    if len(retimed) != len(pairs):
        logger.warning("tools retime cue count mismatch; falling back to Python")
        return None
    return retimed
