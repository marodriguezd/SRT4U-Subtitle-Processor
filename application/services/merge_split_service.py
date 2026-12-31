"""Merging and splitting of subtitle files (audit piece D3).

Merge appends each file where the previous one ends: the cues of every
following file shift by the end of the last cue before them, with no gap
and no prompt. Split cuts by time or by cue count; a cue straddling the
cut stays whole in the first part, and the second part is re-based by
the end of the last cue of the first, so merging the two parts restores
the original file exactly.

All times are integer milliseconds: no float ever enters a timestamp.
Only SRT and WebVTT are served; ASS/TXT input is a typed refusal, never
a silent conversion.

Precondition: an input's cues must be ordered by start time. Both
operations read "last cue" and "straddling" by position, so an
unordered file is a typed refusal (``cues_out_of_order``), never
silently sorted. Blocks the parser drops (a cue whose end precedes its
start, for example) are counted on the result, never lost silently.

Both operations delegate to the companion tools binary when one is
present (``tools_client``); the Python below is the reference and
the fallback, with byte-for-byte parity between the two.
"""

import os
import re
import time
from dataclasses import dataclass, field
from fractions import Fraction
from typing import List, Optional, Tuple

from .subtitle_service import (
    ParseIssue,
    SubtitleFileTooLargeError,
    SubtitleItem,
    SubtitleService,
    ensure_local_subtitle_size,
    parse_timestamp_to_ms,
    read_subtitle_file,
)
from .tools_client import run_merge_files, run_split_file

#: Formats this piece serves; anything else is a typed refusal.
SUPPORTED_FORMATS = ("srt", "vtt")

#: Plain seconds for a split point: digits, optional fraction of 1-3.
_PLAIN_SECONDS = re.compile(r"^\d+(?:\.\d{1,3})?$")


class MergeSplitError(Exception):
    """Typed merge/split failure; ``error_type`` is the stable category."""

    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type


def parse_split_time(text: str) -> int:
    """Parse a split point: a shared-grammar clock or plain seconds.

    ``"00:01:30.500"`` and ``"01:30,500"`` go through the house grammar;
    a bare number is an exact count of seconds (``"90.5"`` is 90500 ms).
    Sub-millisecond precision and negative values raise ``ValueError``.
    """
    candidate = str(text).strip()
    if not candidate:
        raise ValueError("empty split time")
    if ":" in candidate:
        return parse_timestamp_to_ms(candidate)
    if not _PLAIN_SECONDS.match(candidate):
        raise ValueError(f"invalid split time: {text!r}")
    try:
        seconds = Fraction(candidate)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"invalid split time: {text!r}") from exc
    milliseconds = seconds * 1000
    if milliseconds.denominator != 1:
        raise ValueError(f"split time is finer than one millisecond: {text!r}")
    if milliseconds < 0:
        raise ValueError(f"split time cannot be negative: {text!r}")
    return int(milliseconds)


@dataclass
class MergeResult:
    """One finished merge: the inputs that fed it and the cue count."""

    input_paths: List[str]
    output_path: str
    output_format: str
    cue_count: int
    parse_issue_count: int = 0
    parse_issue_kinds: List[str] = field(default_factory=list)
    duration_ms: int = 0

    def to_dict(self) -> dict:
        return {
            "input_paths": self.input_paths,
            "output_path": self.output_path,
            "output_format": self.output_format,
            "cue_count": self.cue_count,
            "parse_issue_count": self.parse_issue_count,
            "parse_issue_kinds": self.parse_issue_kinds,
            "duration_ms": self.duration_ms,
        }


@dataclass
class SplitResult:
    """One finished split: both parts, their cue counts and the re-base."""

    input_path: str
    part1_path: str
    part2_path: str
    output_format: str
    part1_cues: int
    part2_cues: int
    cut_offset_ms: int
    parse_issue_count: int = 0
    parse_issue_kinds: List[str] = field(default_factory=list)
    duration_ms: int = 0

    def to_dict(self) -> dict:
        return {
            "input_path": self.input_path,
            "part1_path": self.part1_path,
            "part2_path": self.part2_path,
            "output_format": self.output_format,
            "part1_cues": self.part1_cues,
            "part2_cues": self.part2_cues,
            "cut_offset_ms": self.cut_offset_ms,
            "parse_issue_count": self.parse_issue_count,
            "parse_issue_kinds": self.parse_issue_kinds,
            "duration_ms": self.duration_ms,
        }


def _shifted(item: SubtitleItem, offset_ms: int) -> SubtitleItem:
    """A copy of one cue moved by ``offset_ms`` (text and style kept)."""
    return SubtitleItem(
        index=item.index,
        start_ms=item.start_ms + offset_ms,
        end_ms=item.end_ms + offset_ms,
        text=item.text,
        style=item.style,
        extra=item.extra,
    )


class MergeSplitService:
    """Merge and split operations over subtitle files on disk."""

    def __init__(self, subtitle_service: Optional[SubtitleService] = None) -> None:
        self._subtitles = subtitle_service or SubtitleService()
        self.last_tools_used: bool = False

    def merge(
        self, input_paths: List[str], output_path: Optional[str] = None
    ) -> MergeResult:
        """Append each file where the previous one ends, into one file."""
        started = time.perf_counter()
        self.last_tools_used = False
        outcome = run_merge_files(input_paths, output_path)
        if outcome is not None:
            self.last_tools_used = True
            return MergeResult(
                input_paths=list(input_paths),
                output_path=outcome.output_path,
                output_format=outcome.output_format,
                cue_count=outcome.cue_count,
                parse_issue_count=outcome.parse_issue_count,
                parse_issue_kinds=outcome.parse_issue_kinds,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        if len(input_paths) < 2:
            raise MergeSplitError(
                "too_few_inputs", "merging needs at least two input files"
            )
        loaded = [self._load(path) for path in input_paths]
        formats = {fmt for _items, fmt, _issues in loaded}
        if len(formats) > 1:
            raise MergeSplitError(
                "mixed_formats",
                "all inputs must share one format "
                f"(found: {', '.join(sorted(formats))})",
            )
        output_format = loaded[0][1]
        destination = output_path or self._default_merge_output(
            input_paths[0], output_format
        )
        self._reject_overwrite(destination, input_paths)
        merged: List[SubtitleItem] = []
        offset_ms = 0
        for items, _fmt, _issues in loaded:
            merged.extend(_shifted(item, offset_ms) for item in items)
            if items:
                offset_ms += items[-1].end_ms
        content = self._subtitles.format_output(merged, output_format)
        self._subtitles.write_output_file(destination, content)
        all_issues = [issue for _i, _f, issues in loaded for issue in issues]
        return MergeResult(
            input_paths=list(input_paths),
            output_path=destination,
            output_format=output_format,
            cue_count=len(merged),
            parse_issue_count=len(all_issues),
            parse_issue_kinds=sorted({issue.kind for issue in all_issues}),
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    def split(
        self,
        input_path: str,
        *,
        at_ms: Optional[int] = None,
        cue_count: Optional[int] = None,
        part1_path: Optional[str] = None,
        part2_path: Optional[str] = None,
    ) -> SplitResult:
        """Cut one file into two parts, by time or by cue count.

        Exactly one cut must be given. The second part is re-based by
        the end of the last cue of the first (zero when the first part
        is empty), the exact offset a merge would reapply.
        """
        started = time.perf_counter()
        self.last_tools_used = False
        if (at_ms is None) == (cue_count is None):
            raise MergeSplitError(
                "invalid_split_point", "give exactly one cut: a time or a cue count"
            )
        if at_ms is not None and at_ms < 0:
            raise MergeSplitError(
                "invalid_split_point", "the split time cannot be negative"
            )
        outcome = run_split_file(
            input_path,
            at_ms=at_ms,
            cue_count=cue_count,
            part1_path=part1_path,
            part2_path=part2_path,
        )
        if outcome is not None:
            self.last_tools_used = True
            return SplitResult(
                input_path=input_path,
                part1_path=outcome.part1_path,
                part2_path=outcome.part2_path,
                output_format=outcome.output_format,
                part1_cues=outcome.part1_cues,
                part2_cues=outcome.part2_cues,
                cut_offset_ms=outcome.cut_offset_ms,
                parse_issue_count=outcome.parse_issue_count,
                parse_issue_kinds=outcome.parse_issue_kinds,
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        items, output_format, issues = self._load(input_path)
        index = self._split_index(items, at_ms, cue_count)
        first = items[:index]
        cut_offset_ms = first[-1].end_ms if first else 0
        second = [_shifted(item, -cut_offset_ms) for item in items[index:]]
        base, _ext = os.path.splitext(input_path)
        destination1 = part1_path or f"{base}_part1.{output_format}"
        destination2 = part2_path or f"{base}_part2.{output_format}"
        self._reject_overwrite(destination1, [input_path, destination2])
        self._reject_overwrite(destination2, [input_path])
        self._subtitles.write_output_file(
            destination1, self._subtitles.format_output(first, output_format)
        )
        self._subtitles.write_output_file(
            destination2, self._subtitles.format_output(second, output_format)
        )
        return SplitResult(
            input_path=input_path,
            part1_path=destination1,
            part2_path=destination2,
            output_format=output_format,
            part1_cues=len(first),
            part2_cues=len(second),
            cut_offset_ms=cut_offset_ms,
            parse_issue_count=len(issues),
            parse_issue_kinds=sorted({issue.kind for issue in issues}),
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    @staticmethod
    def _split_index(
        items: List[SubtitleItem],
        at_ms: Optional[int],
        cue_count: Optional[int],
    ) -> int:
        """First index of the second part, for the requested cut."""
        if cue_count is not None:
            if not 1 <= cue_count < len(items):
                raise MergeSplitError(
                    "invalid_split_count",
                    f"the first part must hold between 1 and {len(items) - 1} "
                    f"cues (asked for {cue_count} of {len(items)})",
                )
            return cue_count
        # A cue belongs to the first part when it starts before the cut,
        # so a cue straddling the cut stays whole in the first part.
        index = 0
        while index < len(items) and items[index].start_ms < (at_ms or 0):
            index += 1
        return index

    def _load(self, path: str) -> Tuple[List[SubtitleItem], str, List[ParseIssue]]:
        """Read and parse one input, with every refusal typed."""
        if not path or not os.path.isfile(path):
            raise MergeSplitError(
                "invalid_file", f"subtitle file not found: {path or '(empty)'}"
            )
        try:
            ensure_local_subtitle_size(path)
            content = read_subtitle_file(path)
        except SubtitleFileTooLargeError as exc:
            raise MergeSplitError("file_too_large", str(exc)) from exc
        except OSError as exc:
            raise MergeSplitError(
                "invalid_file", f"subtitle file could not be read: {path}"
            ) from exc
        detected = self._subtitles.detect_format(content, path)
        if detected not in SUPPORTED_FORMATS:
            raise MergeSplitError(
                "unsupported_format",
                f"merge and split serve SRT and WebVTT files; "
                f"{os.path.basename(path)} is {detected}",
            )
        items = self._subtitles.parse_subtitles(content, detected)
        issues = list(self._subtitles.last_parse_issues)
        if not items and content.strip() and issues:
            raise MergeSplitError(
                "no_cues_found",
                f"no subtitle cues could be read from {os.path.basename(path)}",
            )
        previous_start: Optional[int] = None
        for item in items:
            if previous_start is not None and item.start_ms < previous_start:
                raise MergeSplitError(
                    "cues_out_of_order",
                    f"the cues of {os.path.basename(path)} are not ordered "
                    "by start time",
                )
            previous_start = item.start_ms
        return items, detected, issues

    @staticmethod
    def _default_merge_output(first_input: str, output_format: str) -> str:
        base, _ext = os.path.splitext(first_input)
        return f"{base}_merged.{output_format}"

    @staticmethod
    def _reject_overwrite(destination: str, inputs: List[str]) -> None:
        target = os.path.normcase(os.path.realpath(destination))
        for path in inputs:
            if target == os.path.normcase(os.path.realpath(path)):
                raise MergeSplitError(
                    "invalid_output", "the output cannot overwrite an input file"
                )
