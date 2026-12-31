"""Client for the bundled companion tools binary (Blood).

The tools binary is an optimization, never a requirement: every
failure mode returns None and the caller computes the same result
with the Python implementation, which stays as the reference and
the oracle. Same discipline as the engine client.
"""

import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

RETIME_TIMEOUT_SECONDS = 600
MERGE_SPLIT_TIMEOUT_SECONDS = 600

_MERGE_OK = re.compile(
    r"^OK format=(?P<format>\S+) cues=(?P<cues>\d+) issues=(?P<issues>\d+) "
    r"kinds=(?P<kinds>\S+) out=(?P<out>.+)$"
)
_SPLIT_OK = re.compile(
    r"^OK format=(?P<format>\S+) part1=(?P<part1>\d+) part2=(?P<part2>\d+) "
    r"cut_offset=(?P<cut>-?\d+) issues=(?P<issues>\d+) kinds=(?P<kinds>\S+) "
    r"p1=(?P<p1>.+) p2=(?P<p2>.+)$"
)


@dataclass(frozen=True)
class MergeOutcome:
    """One finished tools-binary merge, as reported on its result line."""

    output_path: str
    output_format: str
    cue_count: int
    parse_issue_count: int
    parse_issue_kinds: list[str]


@dataclass(frozen=True)
class SplitOutcome:
    """One finished tools-binary split, as reported on its result line."""

    part1_path: str
    part2_path: str
    output_format: str
    part1_cues: int
    part2_cues: int
    cut_offset_ms: int
    parse_issue_count: int
    parse_issue_kinds: list[str]


def _kinds(text: str) -> list[str]:
    return [] if text == "-" else text.split(",")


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


def _run_tools(args: list[str]) -> Optional[str]:
    """Run the tools binary once; its stdout, or None on any failure."""
    tools = find_tools()
    if tools is None:
        return None
    try:
        completed = subprocess.run(
            [str(tools), *args],
            capture_output=True,
            text=True,
            timeout=MERGE_SPLIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("tools binary unavailable (%s); falling back to Python", exc)
        return None
    if completed.returncode != 0:
        logger.warning(
            "tools run failed (exit %s); falling back to Python",
            completed.returncode,
        )
        return None
    return completed.stdout


def run_merge_files(
    input_paths: list[str], output_path: Optional[str]
) -> Optional[MergeOutcome]:
    """Merge subtitle files with the tools binary; None means Python does it.

    A typed refusal from the port (an ``ERROR`` result line) also
    lands here as None: the Python service raises the identical
    error itself, so the refusal surface stays single-sourced.
    """
    stdout = _run_tools(["merge", output_path or "-", *input_paths])
    if stdout is None:
        return None
    match = _MERGE_OK.match(stdout.strip())
    if match is None:
        logger.warning("tools merge output unparsable; falling back to Python")
        return None
    return MergeOutcome(
        output_path=match["out"],
        output_format=match["format"],
        cue_count=int(match["cues"]),
        parse_issue_count=int(match["issues"]),
        parse_issue_kinds=_kinds(match["kinds"]),
    )


def run_split_file(
    input_path: str,
    *,
    at_ms: Optional[int],
    cue_count: Optional[int],
    part1_path: Optional[str],
    part2_path: Optional[str],
) -> Optional[SplitOutcome]:
    """Split one subtitle file with the tools binary; None means Python.

    Exactly one cut must be given, as in the Python service; the
    same single-sourced refusal discipline as ``run_merge_files``
    applies to the port's ``ERROR`` lines.
    """
    if (at_ms is None) == (cue_count is None):
        return None
    if at_ms is not None:
        args = ["split", "at-ms", input_path, str(at_ms)]
    else:
        args = ["split", "count", input_path, str(cue_count)]
    args += [part1_path or "-", part2_path or "-"]
    stdout = _run_tools(args)
    if stdout is None:
        return None
    match = _SPLIT_OK.match(stdout.strip())
    if match is None:
        logger.warning("tools split output unparsable; falling back to Python")
        return None
    return SplitOutcome(
        part1_path=match["p1"],
        part2_path=match["p2"],
        output_format=match["format"],
        part1_cues=int(match["part1"]),
        part2_cues=int(match["part2"]),
        cut_offset_ms=int(match["cut"]),
        parse_issue_count=int(match["issues"]),
        parse_issue_kinds=_kinds(match["kinds"]),
    )
