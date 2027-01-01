"""Pre-ASR routing: Silero silence map, language windows, coverage rescue.

Pure timeline logic for the Cohere chain (no Qt, no subprocess): the
provider runs the pinned CrispASR binary's VAD as a separate stage and
parses its speech segments from the log; this module turns that map into
routing windows of at most 35 s (the engine's internal chunk, where one
language is guaranteed), finds speech the engine discarded inside a
committed window, and merges per-language runs for annotation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

# The engine commits to one language per internal chunk (<= 35 s by its
# own log), so routing windows never span more than that.
WINDOW_CAP_MS = 35_000

# A speech segment at least this long with no decoded word on it was
# discarded by the engine, not breathed: it earns a rescue decode.
RESCUE_MIN_SPEECH_MS = 800

# Beyond a handful of alternations, sub-window mixing becomes likely;
# the result warns instead of letting lost inserts pass unnoticed (M-5).
OSCILLATION_SWITCH_THRESHOLD = 4

_VAD_SEGMENT = re.compile(
    r"VAD segment\s+\d+:\s*start\s*=\s*([0-9]+(?:\.[0-9]+)?)"
    r",?\s*end\s*=\s*([0-9]+(?:\.[0-9]+)?)"
)
_VAD_COUNT = re.compile(r"Final speech segments after filtering:\s*(\d+)")


@dataclass(frozen=True)
class SpeechSegment:
    """One span of speech from the VAD silence map."""

    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class RoutingWindow:
    """One decode unit: consecutive speech inside a single language span."""

    start_ms: int
    end_ms: int


def parse_vad_segments(stderr_text: str) -> List[SpeechSegment]:
    """Speech segments from a separate CrispASR ``--vad`` run's log.

    The count line and the segment lines must agree: a run whose output
    cannot be read whole is an error, never an empty map in silence.
    """
    parsed: List[SpeechSegment] = []
    for match in _VAD_SEGMENT.finditer(stderr_text):
        start_ms = int(round(float(match.group(1)) * 1000))
        end_ms = int(round(float(match.group(2)) * 1000))
        parsed.append(SpeechSegment(start_ms, end_ms))
    count_match = _VAD_COUNT.search(stderr_text)
    if count_match is None:
        raise ValueError("VAD output carried no final segment count")
    declared = int(count_match.group(1))
    if declared != len(parsed):
        raise ValueError(
            f"VAD declared {declared} speech segments but {len(parsed)} could be parsed"
        )
    # Degenerate lines count toward the agreement above but carry no
    # speech: they are dropped only after the count has been verified.
    segments = [segment for segment in parsed if segment.end_ms > segment.start_ms]
    segments.sort(key=lambda segment: segment.start_ms)
    return segments


def build_routing_windows(
    speech: Sequence[SpeechSegment],
    duration_ms: int,
    *,
    cap_ms: int = WINDOW_CAP_MS,
) -> List[RoutingWindow]:
    """Group consecutive speech into windows whose span stays <= cap.

    Every boundary falls in the silence between two speech segments. A
    lone segment longer than the cap stays whole: there is no silence
    inside it to cut at, so it is the smallest honest unit.
    """
    windows: List[RoutingWindow] = []
    start: Optional[int] = None
    end: Optional[int] = None
    for segment in speech:
        seg_start = max(0, segment.start_ms)
        seg_end = (
            min(segment.end_ms, duration_ms) if duration_ms > 0 else segment.end_ms
        )
        if seg_end <= seg_start:
            continue
        if start is None:
            start, end = seg_start, seg_end
            continue
        assert end is not None
        if seg_end - start <= cap_ms:
            end = seg_end
        else:
            windows.append(RoutingWindow(start, end))
            start, end = seg_start, seg_end
    if start is not None and end is not None:
        windows.append(RoutingWindow(start, end))
    return windows


def uncovered_speech(
    speech: Sequence[SpeechSegment],
    word_spans: Sequence[Tuple[int, int]],
    *,
    min_ms: int = RESCUE_MIN_SPEECH_MS,
) -> List[SpeechSegment]:
    """Speech segments no decoded word overlaps: the engine dropped them.

    Foreign-language inserts inside a committed window vanish exactly
    this way (measured in the hot-words study), so each one is decoded
    again on its own instead of being lost.
    """
    uncovered: List[SpeechSegment] = []
    for segment in speech:
        if segment.end_ms - segment.start_ms < min_ms:
            continue
        covered = any(
            word_start < segment.end_ms and word_end > segment.start_ms
            for word_start, word_end in word_spans
        )
        if not covered:
            uncovered.append(segment)
    return uncovered
