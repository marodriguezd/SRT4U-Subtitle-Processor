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
REPAIR_TIMEOUT_SECONDS = 600
# The port caps its own ffmpeg probe at 15 s; the client cap only
# guards against a hung binary.
EXTRACT_PROBE_TIMEOUT_SECONDS = 60
# Probe (15 s) plus extraction (600 s), as capped inside the port.
EXTRACT_TIMEOUT_SECONDS = 700
# Studio edits run on the interactive GUI path, so their cap is far
# below the batch tools': a hung binary must never freeze the editor.
EDIT_TIMEOUT_SECONDS = 30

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


@dataclass(frozen=True)
class ToolsTrack:
    """One embedded track as reported by the tools binary's probe."""

    stream_index: int
    codec: str
    language: Optional[str]
    title: Optional[str]
    is_default: bool
    is_forced: bool


@dataclass(frozen=True)
class ToolsProbe:
    """One finished tools-binary probe of a media container."""

    tracks: list[ToolsTrack]
    container_start_seconds: float


@dataclass(frozen=True)
class ToolsExtractOutcome:
    """One finished tools-binary extraction, from its result line."""

    output_path: str
    output_format: str
    lossless: bool
    stream_index: int
    codec: str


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
    if not Path(match["out"]).is_file():
        logger.warning("tools merge reported a missing output; falling back to Python")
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
    if not Path(match["p1"]).is_file() or not Path(match["p2"]).is_file():
        logger.warning("tools split reported a missing output; falling back to Python")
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


_START_TEXT = re.compile(r"^-?\d+(\.\d+)?$")

_EXTRACT_OK = re.compile(
    r"^OK out=(?P<out>.+) format=(?P<format>\S+) lossless=(?P<lossless>[01]) "
    r"track=(?P<track>\d+) codec=(?P<codec>\S+) image=(?P<image>.+) "
    r"unsupported=(?P<unsupported>.+)$"
)


def _read_wire_line(data: bytes, cursor: int) -> Optional[tuple[bytes, int]]:
    """One newline-terminated line at ``cursor``; (line, cursor) or None."""
    newline = data.find(b"\n", cursor)
    if newline == -1:
        return None
    return data[cursor:newline], newline + 1


def _read_wire_text(data: bytes, cursor: int) -> Optional[tuple[str, int]]:
    """One framed text at ``cursor``: a byte-count line, then the bytes."""
    read = _read_wire_line(data, cursor)
    if read is None:
        return None
    raw, cursor = read
    try:
        size = int(raw)
    except ValueError:
        return None
    end = cursor + size
    if size < 0 or end > len(data):
        return None
    try:
        return data[cursor:end].decode("utf-8"), end
    except UnicodeDecodeError:
        return None


def _parse_tools_probe(stdout: bytes) -> Optional[ToolsProbe]:
    """Parse the probe wire format; None when the output is off-shape."""
    if not stdout.startswith(b"OK\n"):
        return None
    cursor = 3
    read = _read_wire_line(stdout, cursor)
    if read is None:
        return None
    raw, cursor = read
    if not raw.startswith(b"START "):
        return None
    try:
        start_text = raw[6:].decode("ascii")
    except UnicodeDecodeError:
        return None
    if _START_TEXT.match(start_text) is None:
        return None
    read = _read_wire_line(stdout, cursor)
    if read is None:
        return None
    raw, cursor = read
    try:
        count = int(raw)
    except ValueError:
        return None
    if count < 0:
        return None
    tracks: list[ToolsTrack] = []
    for _ in range(count):
        read = _read_wire_line(stdout, cursor)
        if read is None:
            return None
        raw, cursor = read
        parts = raw.split(b" ")
        if len(parts) != 5 or parts[0] != b"T":
            return None
        if parts[3] not in (b"0", b"1") or parts[4] not in (b"0", b"1"):
            return None
        try:
            stream_index = int(parts[1])
            codec = parts[2].decode("ascii")
        except ValueError, UnicodeDecodeError:
            return None
        framed = _read_wire_text(stdout, cursor)
        if framed is None:
            return None
        language, cursor = framed
        framed = _read_wire_text(stdout, cursor)
        if framed is None:
            return None
        title, cursor = framed
        tracks.append(
            ToolsTrack(
                stream_index=stream_index,
                codec=codec,
                language=language or None,
                title=title or None,
                is_default=parts[3] == b"1",
                is_forced=parts[4] == b"1",
            )
        )
    if cursor != len(stdout):
        return None
    return ToolsProbe(tracks=tracks, container_start_seconds=float(start_text))


def run_probe_tracks(ffmpeg_path: str, media_path: str) -> Optional[ToolsProbe]:
    """Probe a container's tracks with the tools binary; None means Python.

    A typed refusal from the port (an ``ERROR`` line) also lands
    here as None: the Python service raises the identical error
    itself, so the refusal surface stays single-sourced.
    """
    stdout = _run_tools_bytes(
        ["extract", "probe", ffmpeg_path, media_path],
        b"",
        timeout=EXTRACT_PROBE_TIMEOUT_SECONDS,
    )
    if stdout is None:
        return None
    if stdout.startswith(b"ERROR"):
        return None
    probe = _parse_tools_probe(stdout)
    if probe is None:
        logger.warning("tools extract probe output unparsable; falling back to Python")
    return probe


def run_extract_track(
    ffmpeg_path: str,
    media_path: str,
    stream_index: Optional[int],
    output_format: Optional[str],
    output_path: Optional[str],
) -> Optional[ToolsExtractOutcome]:
    """Extract one embedded track with the tools binary; None means Python.

    The same single-sourced refusal discipline as ``run_probe_tracks``
    applies to the port's ``ERROR`` result lines.
    """
    args = [
        "extract",
        "run",
        ffmpeg_path,
        media_path,
        str(stream_index) if stream_index is not None else "-1",
        output_format if output_format is not None else "-",
        output_path or "-",
    ]
    stdout = _run_tools_bytes(args, b"", timeout=EXTRACT_TIMEOUT_SECONDS)
    if stdout is None:
        return None
    try:
        text = stdout.decode("utf-8")
    except UnicodeDecodeError:
        logger.warning("tools extract output unparsable; falling back to Python")
        return None
    result_line: Optional[str] = None
    for line in text.splitlines():
        if line.startswith("OK ") or line.startswith("ERROR"):
            result_line = line
    if result_line is None:
        logger.warning("tools extract output unparsable; falling back to Python")
        return None
    if result_line.startswith("ERROR"):
        return None
    match = _EXTRACT_OK.match(result_line)
    if match is None:
        logger.warning("tools extract output unparsable; falling back to Python")
        return None
    if not Path(match["out"]).is_file():
        logger.warning(
            "tools extract reported a missing output; falling back to Python"
        )
        return None
    return ToolsExtractOutcome(
        output_path=match["out"],
        output_format=match["format"],
        lossless=match["lossless"] == "1",
        stream_index=int(match["track"]),
        codec=match["codec"],
    )


def _run_tools_bytes(
    args: list[str], payload: bytes, timeout: int = EDIT_TIMEOUT_SECONDS
) -> Optional[bytes]:
    """Run the tools binary with a byte payload; its stdout or None."""
    tools = find_tools()
    if tools is None:
        return None
    try:
        completed = subprocess.run(
            [str(tools), *args],
            input=payload,
            capture_output=True,
            timeout=timeout,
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


def _edit_times_outcome(
    stdout: Optional[bytes], pairs: list[tuple[int, int]], index: int
) -> Optional[tuple[int, int]]:
    """The validated pair at ``index`` from an edit-times run, or None.

    A typed refusal from the port (an ``ERROR`` line) also lands
    here as None: the Python service raises the identical error
    itself, so the refusal surface stays single-sourced.
    """
    if stdout is None:
        return None
    try:
        lines = stdout.decode("ascii").splitlines()
    except UnicodeDecodeError:
        logger.warning("tools edit output unparsable; falling back to Python")
        return None
    if not lines or lines[0] != "OK" or len(lines) != len(pairs) + 1:
        if lines and lines[0].startswith("ERROR"):
            return None
        logger.warning("tools edit output unparsable; falling back to Python")
        return None
    try:
        parsed = []
        for line in lines[1:]:
            start_text, end_text = line.split()
            parsed.append((int(start_text), int(end_text)))
    except ValueError:
        logger.warning("tools edit output unparsable; falling back to Python")
        return None
    if index < 0 or index >= len(parsed):
        return None
    return parsed[index]


def run_edit_times(
    pairs: list[tuple[int, int]], index: int, start_ms: int, end_ms: int
) -> Optional[tuple[int, int]]:
    """Set one cue's times with the tools binary; None means Python does it."""
    if not pairs:
        return None
    stdin = "".join(f"{start} {end}\n" for start, end in pairs).encode("ascii")
    stdout = _run_tools_bytes(
        ["edit", "times", str(index), str(start_ms), str(end_ms)], stdin
    )
    return _edit_times_outcome(stdout, pairs, index)


def run_edit_nudge(
    pairs: list[tuple[int, int]], index: int, delta_ms: int
) -> Optional[tuple[int, int]]:
    """Nudge one cue with the tools binary; None means Python does it."""
    if not pairs:
        return None
    stdin = "".join(f"{start} {end}\n" for start, end in pairs).encode("ascii")
    stdout = _run_tools_bytes(["edit", "nudge", str(index), str(delta_ms)], stdin)
    return _edit_times_outcome(stdout, pairs, index)


def _frame_texts(texts: list[str]) -> bytes:
    """Frame cue texts: a byte-count line, then the exact UTF-8 bytes."""
    parts = []
    for text in texts:
        data = text.encode("utf-8")
        parts.append(f"{len(data)}\n".encode("ascii"))
        parts.append(data)
    return b"".join(parts)


def _unframe_texts(data: bytes, count: int) -> Optional[list[str]]:
    """Read ``count`` framed texts back; None when the frame is broken."""
    texts: list[str] = []
    cursor = 0
    for _ in range(count):
        newline = data.find(b"\n", cursor)
        if newline == -1:
            return None
        try:
            size = int(data[cursor:newline])
        except ValueError:
            return None
        start = newline + 1
        end = start + size
        if size < 0 or end > len(data):
            return None
        try:
            texts.append(data[start:end].decode("utf-8"))
        except UnicodeDecodeError:
            return None
        cursor = end
    return texts


def _case_word(case_sensitive: bool) -> str:
    return "cs" if case_sensitive else "ci"


def _parse_match_lines(lines: list[str]) -> Optional[list[tuple[int, int, int]]]:
    """Parse ``M`` match lines; None when any line does not parse."""
    matches: list[tuple[int, int, int]] = []
    for line in lines:
        parts = line.split()
        if len(parts) != 4 or parts[0] != "M":
            return None
        try:
            matches.append((int(parts[1]), int(parts[2]), int(parts[3])))
        except ValueError:
            return None
    return matches


def run_find_matches(
    texts: list[str], query: str, case_sensitive: bool
) -> Optional[list[tuple[int, int, int]]]:
    """All literal matches from the tools binary; None means Python."""
    if "\n" in query:
        # The wire protocol frames the query as one header line.
        return None
    payload = query.encode("utf-8") + b"\n"
    payload += f"{len(texts)}\n".encode("ascii") + _frame_texts(texts)
    stdout = _run_tools_bytes(["edit", "findall", _case_word(case_sensitive)], payload)
    if stdout is None:
        return None
    try:
        lines = stdout.decode("ascii").splitlines()
    except UnicodeDecodeError:
        logger.warning("tools find output unparsable; falling back to Python")
        return None
    if not lines or not lines[-1].startswith("END "):
        logger.warning("tools find output unparsable; falling back to Python")
        return None
    try:
        declared = int(lines[-1][4:])
    except ValueError:
        logger.warning("tools find output unparsable; falling back to Python")
        return None
    matches = _parse_match_lines(lines[:-1])
    if matches is None or len(matches) != declared:
        logger.warning("tools find output unparsable; falling back to Python")
        return None
    return matches


def run_find_next(
    texts: list[str],
    query: str,
    case_sensitive: bool,
    after_cue: int,
    after_offset: int,
) -> Optional[list[tuple[int, int, int]]]:
    """The next match from the tools binary: a list of zero or one.

    None means the caller falls back to Python; an empty list is
    the binary's own answer that there is no match anywhere.
    """
    if "\n" in query:
        return None
    payload = query.encode("utf-8") + b"\n"
    payload += f"{len(texts)}\n".encode("ascii") + _frame_texts(texts)
    stdout = _run_tools_bytes(
        [
            "edit",
            "findnext",
            _case_word(case_sensitive),
            str(after_cue),
            str(after_offset),
        ],
        payload,
    )
    if stdout is None:
        return None
    if stdout.strip() == b"NOMATCH":
        return []
    try:
        lines = stdout.decode("ascii").splitlines()
    except UnicodeDecodeError:
        logger.warning("tools find output unparsable; falling back to Python")
        return None
    matches = _parse_match_lines(lines)
    if matches is None or len(matches) != 1:
        logger.warning("tools find output unparsable; falling back to Python")
        return None
    return matches


def run_replace_all_texts(
    texts: list[str], query: str, replacement: str, case_sensitive: bool
) -> Optional[tuple[list[str], int]]:
    """Replace every match with the tools binary; None means Python."""
    if "\n" in query or "\n" in replacement:
        return None
    payload = query.encode("utf-8") + b"\n" + replacement.encode("utf-8") + b"\n"
    payload += f"{len(texts)}\n".encode("ascii") + _frame_texts(texts)
    stdout = _run_tools_bytes(
        ["edit", "replace-all", _case_word(case_sensitive)], payload
    )
    if stdout is None:
        return None
    newline = stdout.find(b"\n")
    if newline == -1:
        logger.warning("tools replace output unparsable; falling back to Python")
        return None
    head = stdout[:newline].split()
    if len(head) != 2 or head[0] != b"OK":
        if head and head[0] == b"ERROR":
            return None
        logger.warning("tools replace output unparsable; falling back to Python")
        return None
    try:
        total = int(head[1])
    except ValueError:
        logger.warning("tools replace output unparsable; falling back to Python")
        return None
    new_texts = _unframe_texts(stdout[newline + 1 :], len(texts))
    if new_texts is None:
        logger.warning("tools replace output unparsable; falling back to Python")
        return None
    return new_texts, total


def run_replace_at_text(
    text: str, offset: int, length: int, replacement: str
) -> Optional[str]:
    """Replace one span of one cue text; None means Python does it."""
    if "\n" in replacement:
        return None
    payload = replacement.encode("utf-8") + b"\n"
    payload += b"1\n" + _frame_texts([text])
    stdout = _run_tools_bytes(["edit", "replace-at", str(offset), str(length)], payload)
    if stdout is None:
        return None
    if stdout.startswith(b"ERROR"):
        return None
    if not stdout.startswith(b"OK\n"):
        logger.warning("tools replace output unparsable; falling back to Python")
        return None
    texts = _unframe_texts(stdout[3:], 1)
    if texts is None:
        logger.warning("tools replace output unparsable; falling back to Python")
        return None
    return texts[0]


_REPAIR_DETAIL_KEYS = {
    "remove_cue": ("index",),
    "fix_interval": ("old_start", "old_end", "new_start", "new_end"),
    "trim_end": ("old_end", "new_end", "overlaps_with"),
    "renumber": ("count",),
}

RepairOutcome = tuple[
    list[tuple[int, int, int, str]],
    list[tuple[str, int, str, dict[str, int]]],
    list[tuple[str, int, str]],
]


def _parse_repair_detail(kind: str, tokens: list[str]) -> Optional[dict[str, int]]:
    """Parse one repair action's detail pairs; None when the shape is off."""
    keys = _REPAIR_DETAIL_KEYS.get(kind)
    if keys is None or len(tokens) != len(keys):
        return None
    detail: dict[str, int] = {}
    for token, expected in zip(tokens, keys, strict=True):
        key, sep, value = token.partition("=")
        if not sep or key != expected:
            return None
        try:
            detail[key] = int(value)
        except ValueError:
            return None
    return detail


def _read_repair_cues(
    data: bytes, cursor: int, count: int
) -> Optional[tuple[list[tuple[int, int, int, str]], int]]:
    """Read ``count`` cue records (a times line plus a framed text)."""
    cues: list[tuple[int, int, int, str]] = []
    for _ in range(count):
        newline = data.find(b"\n", cursor)
        if newline == -1:
            return None
        try:
            index, start, end = (int(part) for part in data[cursor:newline].split())
        except ValueError:
            return None
        cursor = newline + 1
        newline = data.find(b"\n", cursor)
        if newline == -1:
            return None
        try:
            size = int(data[cursor:newline])
        except ValueError:
            return None
        start_at = newline + 1
        end_at = start_at + size
        if size < 0 or end_at > len(data):
            return None
        try:
            text = data[start_at:end_at].decode("utf-8")
        except UnicodeDecodeError:
            return None
        cues.append((index, start, end, text))
        cursor = end_at
    return cues, cursor


def run_repair(
    cues: list[tuple[int, int, int, str]],
    *,
    min_duration_ms: int,
    only_rules: Optional[set[str]],
    target: Optional[tuple[str, int]],
) -> Optional[RepairOutcome]:
    """Repair cues with the tools binary; None means Python computes.

    A typed refusal from the port (an ``ERROR`` line) also lands
    here as None: the Python service raises the identical error
    itself, so the refusal surface stays single-sourced.
    """
    if not cues:
        return None
    if target is not None:
        args = ["repair", "one", str(min_duration_ms), target[0], str(target[1])]
    elif only_rules is not None:
        rules = ",".join(sorted(only_rules)) or "-"
        args = ["repair", "some", str(min_duration_ms), rules]
    else:
        args = ["repair", "all", str(min_duration_ms)]
    parts = [f"{len(cues)}\n".encode("ascii")]
    for index, start, end, text in cues:
        parts.append(f"{index} {start} {end}\n".encode("ascii"))
        parts.append(_frame_texts([text]))
    stdout = _run_tools_bytes(args, b"".join(parts), timeout=REPAIR_TIMEOUT_SECONDS)
    if stdout is None:
        return None
    if stdout.startswith(b"ERROR"):
        return None
    if not stdout.startswith(b"OK\n"):
        logger.warning("tools repair output unparsable; falling back to Python")
        return None
    cursor = 3
    newline = stdout.find(b"\n", cursor)
    if newline == -1:
        logger.warning("tools repair output unparsable; falling back to Python")
        return None
    try:
        count = int(stdout[cursor:newline])
    except ValueError:
        logger.warning("tools repair output unparsable; falling back to Python")
        return None
    if count < 0 or count > len(cues):
        logger.warning("tools repair cue count mismatch; falling back to Python")
        return None
    read = _read_repair_cues(stdout, newline + 1, count)
    if read is None:
        logger.warning("tools repair output unparsable; falling back to Python")
        return None
    new_cues, cursor = read
    actions: list[tuple[str, int, str, dict[str, int]]] = []
    skips: list[tuple[str, int, str]] = []
    rest = stdout[cursor:]
    if rest:
        try:
            lines = rest.decode("ascii").splitlines()
        except UnicodeDecodeError:
            logger.warning("tools repair output unparsable; falling back to Python")
            return None
        for line in lines:
            tokens = line.split()
            if len(tokens) >= 4 and tokens[0] == "A":
                try:
                    position = int(tokens[2])
                except ValueError:
                    return None
                detail = _parse_repair_detail(tokens[3], tokens[4:])
                if detail is None:
                    return None
                if tokens[3] == "renumber":
                    if position != -1:
                        return None
                elif not 0 <= position < len(cues):
                    return None
                actions.append((tokens[1], position, tokens[3], detail))
            elif len(tokens) == 4 and tokens[0] == "S":
                try:
                    position = int(tokens[2])
                except ValueError:
                    return None
                if not 0 <= position < len(cues):
                    return None
                skips.append((tokens[1], position, tokens[3]))
            else:
                logger.warning("tools repair output unparsable; falling back to Python")
                return None
    return new_cues, actions, skips
