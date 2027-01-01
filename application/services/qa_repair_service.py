"""Deterministic QA repair: apply only the fixes with one correct answer.

The QA report names what is wrong; this service fixes the findings whose
repair is fully determined by the rules themselves and reports the rest
untouched, each with the reason no unique fix exists. The repair logic
lives in the Blood companion tools binary when it is available; the pure
Python implementation here is the readable reference and the fallback.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import tools_client
from .merge_split_service import ensure_local_subtitle_size, read_subtitle_file
from .subtitle_qa import QAFinding, QAReport, QARules, SubtitleQA
from .subtitle_service import SubtitleItem, SubtitleService
from .timestamps import (
    ass_dialogue_timing_to_ms,
    srt_timestamp_to_ms,
    vtt_timestamp_to_ms,
)

logger = logging.getLogger(__name__)

# QA rules whose finding has exactly one correct repair.
SAFE_RULES = frozenset(
    {
        "invalid_index",
        "duplicate_index",
        "empty_subtitle",
        "invalid_timecode",
        "overlap",
    }
)

# Why a finding is reported without being repaired.
REPORT_ONLY_REASONS: Dict[str, str] = {
    "non_monotonic_order": "reordering_is_a_choice",
    "duration_too_short": "advisory_threshold",
    "duration_too_long": "advisory_threshold",
    "cps_exceeded": "advisory_threshold",
    "too_many_lines": "layout_is_editorial",
    "line_too_long": "layout_is_editorial",
    "empty_line": "line_not_identifiable",
    "duplicate_subtitle": "repetition_may_be_intentional",
    "malformed_formatting_tag": "markup_intent_unknowable",
    "formatting_tag_mismatch": "markup_intent_unknowable",
    "invalid_format": "source_structure",
    "empty_file": "no_cues_to_repair",
}

# A safe-rule finding can survive only through its guard; name that guard.
_GUARD_FALLBACK_REASONS: Dict[str, str] = {"overlap": "simultaneous_start"}

# Source validation reports findings the cue model never carries; repairs
# work on cues, so those are accounted with this reason, never repaired.
SOURCE_LEVEL_REASON = "source_block_not_in_cues"

_INDEX_RULES = frozenset({"invalid_index", "duplicate_index"})

# Parse issues that mean the block at that line never became a cue.
_DROP_ISSUE_KINDS = frozenset(
    {"empty_cue", "reversed_timing", "invalid_timestamp", "malformed_dialogue"}
)

# Every rule name the QA can emit; anything else is a caller error.
KNOWN_RULES = SAFE_RULES | frozenset(REPORT_ONLY_REASONS)


class QARepairError(Exception):
    """Typed refusal raised by the QA repair service."""

    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type


@dataclass
class RepairAction:
    """One repair that was applied, against the original cue list."""

    rule: str
    kind: str
    position: Optional[int]
    subtitle_index: Optional[int]
    detail: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule": self.rule,
            "kind": self.kind,
            "position": self.position,
            "subtitle_index": self.subtitle_index,
            "detail": dict(self.detail),
        }


@dataclass
class RepairSkip:
    """A safe fix that was considered and refused by a guard."""

    rule: str
    position: int
    subtitle_index: int
    reason: str


@dataclass
class SkippedFinding:
    """A finding still present after repair, with the reason it stays."""

    rule: str
    subtitle_index: Optional[int]
    reason: str
    message: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule": self.rule,
            "subtitle_index": self.subtitle_index,
            "reason": self.reason,
            "message": self.message,
        }


@dataclass
class QARepairResult:
    """Repaired cues plus the audit trail of what happened to each finding."""

    items: List[SubtitleItem]
    actions: List[RepairAction]
    skipped: List[SkippedFinding]
    report_after: QAReport
    duration_ms: int = 0

    @property
    def repaired_count(self) -> int:
        return len(self.actions)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "actions": [action.to_dict() for action in self.actions],
            "skipped": [skip.to_dict() for skip in self.skipped],
            "report_after": self.report_after.to_dict(),
            "duration_ms": self.duration_ms,
        }


@dataclass
class FileRepairResult:
    """A file-level repair: the new file written next to the untouched input."""

    input_path: str
    output_path: str
    output_format: str
    items: List[SubtitleItem]
    actions: List[RepairAction]
    skipped: List[SkippedFinding]
    report_before: QAReport
    report_after: QAReport
    dropped_blocks: List[Dict[str, Any]] = field(default_factory=list)
    duration_ms: int = 0

    @property
    def repaired_count(self) -> int:
        return len(self.actions)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "input_path": self.input_path,
            "output_path": self.output_path,
            "output_format": self.output_format,
            "actions": [action.to_dict() for action in self.actions],
            "skipped": [skip.to_dict() for skip in self.skipped],
            "report_before": self.report_before.to_dict(),
            "report_after": self.report_after.to_dict(),
            "dropped_blocks": [dict(block) for block in self.dropped_blocks],
            "duration_ms": self.duration_ms,
        }


@dataclass
class _SourceBlock:
    """One block the source validator counted, with its parsed fate."""

    interval: Optional[Tuple[int, int]]
    became_cue: bool


def _copy(item: SubtitleItem) -> SubtitleItem:
    return SubtitleItem(
        index=item.index,
        start_ms=item.start_ms,
        end_ms=item.end_ms,
        text=item.text,
        style=item.style,
        extra=item.extra,
    )


def _is_empty_cue(item: SubtitleItem) -> bool:
    # A cue is empty when no visible text survives tag stripping.
    return not SubtitleQA.visible_text(item.text).split()


def _is_invalid_interval(item: SubtitleItem) -> bool:
    return item.start_ms < 0 or item.end_ms <= item.start_ms


def _previous_alive(removed: Sequence[bool], position: int) -> Optional[int]:
    for candidate in range(position - 1, -1, -1):
        if not removed[candidate]:
            return candidate
    return None


def _next_alive(removed: Sequence[bool], position: int) -> Optional[int]:
    for candidate in range(position + 1, len(removed)):
        if not removed[candidate]:
            return candidate
    return None


def _try_remove_empty(
    work: List[SubtitleItem], removed: List[bool], position: int
) -> Optional[RepairAction]:
    item = work[position]
    if not _is_empty_cue(item):
        return None
    removed[position] = True
    return RepairAction(
        "empty_subtitle", "remove_cue", position, item.index, {"index": item.index}
    )


def _try_fix_interval(
    work: List[SubtitleItem],
    removed: List[bool],
    position: int,
    rules: QARules,
) -> Tuple[Optional[RepairAction], Optional[RepairSkip]]:
    item = work[position]
    if not _is_invalid_interval(item):
        return None, None
    # Correct only the broken coordinate: a negative start is forced to 0;
    # the end is a chosen convention, start + the rules' minimum duration.
    new_start = max(0, item.start_ms)
    new_end = item.end_ms
    if new_end <= new_start:
        new_end = new_start + max(rules.min_duration_ms, 1)
    previous = _previous_alive(removed, position)
    if previous is not None and new_start < work[previous].end_ms:
        return None, RepairSkip(
            "invalid_timecode", position, item.index, "would_overlap_previous"
        )
    following = _next_alive(removed, position)
    if following is not None and new_end > work[following].start_ms:
        return None, RepairSkip(
            "invalid_timecode", position, item.index, "would_overlap_next"
        )
    work[position] = SubtitleItem(
        index=item.index,
        start_ms=new_start,
        end_ms=new_end,
        text=item.text,
        style=item.style,
        extra=item.extra,
    )
    action = RepairAction(
        "invalid_timecode",
        "fix_interval",
        position,
        item.index,
        {
            "old_start": item.start_ms,
            "old_end": item.end_ms,
            "new_start": new_start,
            "new_end": new_end,
        },
    )
    return action, None


def _sweep_overlaps(
    work: List[SubtitleItem],
    removed: List[bool],
    only_position: Optional[int] = None,
) -> Tuple[List[RepairAction], List[RepairSkip]]:
    """Trim each earlier cue at the next cue's start, in QA timing order.

    The cue that starts owns the instant (the D3 doctrine), so the earlier
    cue always yields. Two cues starting together have no owner: that pair
    is reported, never guessed.
    """
    order = sorted(
        (
            position
            for position in range(len(work))
            if not removed[position] and not _is_invalid_interval(work[position])
        ),
        key=lambda p: (work[p].start_ms, work[p].end_ms, p),
    )
    actions: List[RepairAction] = []
    skips: List[RepairSkip] = []
    keeper: Optional[int] = None
    for position in order:
        if keeper is None:
            keeper = position
            continue
        current = work[position]
        holder = work[keeper]
        if current.start_ms >= holder.end_ms:
            keeper = position
            continue
        if holder.start_ms == current.start_ms:
            if only_position is None or only_position in (keeper, position):
                skips.append(
                    RepairSkip("overlap", position, current.index, "simultaneous_start")
                )
            if current.end_ms > holder.end_ms:
                keeper = position
            continue
        if only_position is None or only_position in (keeper, position):
            actions.append(
                RepairAction(
                    "overlap",
                    "trim_end",
                    keeper,
                    holder.index,
                    {
                        "old_end": holder.end_ms,
                        "new_end": current.start_ms,
                        "overlaps_with": current.index,
                    },
                )
            )
            work[keeper] = SubtitleItem(
                index=holder.index,
                start_ms=holder.start_ms,
                end_ms=current.start_ms,
                text=holder.text,
                style=holder.style,
                extra=holder.extra,
            )
        keeper = position
    return actions, skips


def _try_renumber(
    work: List[SubtitleItem], removed: List[bool]
) -> Optional[RepairAction]:
    alive = [p for p in range(len(work)) if not removed[p]]
    indices = [work[p].index for p in alive]
    well_formed = all(
        isinstance(index, int) and not isinstance(index, bool) for index in indices
    )
    if well_formed and indices == list(range(1, len(alive) + 1)):
        return None
    # The index is positional metadata: its correct value is the position.
    for number, position in enumerate(alive, start=1):
        item = work[position]
        work[position] = SubtitleItem(
            index=number,
            start_ms=item.start_ms,
            end_ms=item.end_ms,
            text=item.text,
            style=item.style,
            extra=item.extra,
        )
    return RepairAction("renumber", "renumber", None, None, {"count": len(alive)})


def _finish(work: List[SubtitleItem], removed: List[bool]) -> List[SubtitleItem]:
    return [work[p] for p in range(len(work)) if not removed[p]]


def plan_repairs(
    items: Sequence[SubtitleItem],
    rules: QARules,
    only_rules: Optional[Set[str]] = None,
) -> Tuple[List[SubtitleItem], List[RepairAction], List[RepairSkip]]:
    """Apply every safe repair, in a fixed pass order: remove, fix, trim, renumber."""
    work = [_copy(item) for item in items]
    removed = [False] * len(work)
    actions: List[RepairAction] = []
    skips: List[RepairSkip] = []

    def wanted(rule: str) -> bool:
        return only_rules is None or rule in only_rules

    if wanted("empty_subtitle"):
        for position in range(len(work)):
            action = _try_remove_empty(work, removed, position)
            if action is not None:
                actions.append(action)
    if wanted("invalid_timecode"):
        for position in range(len(work)):
            if removed[position]:
                continue
            action, skip = _try_fix_interval(work, removed, position, rules)
            if action is not None:
                actions.append(action)
            if skip is not None:
                skips.append(skip)
    if wanted("overlap"):
        sweep_actions, sweep_skips = _sweep_overlaps(work, removed)
        actions.extend(sweep_actions)
        skips.extend(sweep_skips)
    if only_rules is None or only_rules & (_INDEX_RULES | {"invalid_format"}):
        action = _try_renumber(work, removed)
        if action is not None:
            actions.append(action)
    return _finish(work, removed), actions, skips


def plan_one_repair(
    items: Sequence[SubtitleItem],
    rules: QARules,
    rule: str,
    position: int,
) -> Tuple[List[SubtitleItem], List[RepairAction], List[RepairSkip]]:
    """Apply the single safe repair behind one finding at one position."""
    work = [_copy(item) for item in items]
    removed = [False] * len(work)
    if rule in _INDEX_RULES:
        action = _try_renumber(work, removed)
        return _finish(work, removed), ([action] if action else []), []
    if rule == "empty_subtitle":
        action = _try_remove_empty(work, removed, position)
        return _finish(work, removed), ([action] if action else []), []
    if rule == "invalid_timecode":
        action, skip = _try_fix_interval(work, removed, position, rules)
        return (
            _finish(work, removed),
            ([action] if action else []),
            ([skip] if skip else []),
        )
    if rule == "overlap":
        actions, skips = _sweep_overlaps(work, removed, only_position=position)
        return _finish(work, removed), actions, skips
    return _finish(work, removed), [], []


def reason_for(finding: QAFinding) -> str:
    """The standing reason a finding is reported instead of repaired."""
    if finding.rule in REPORT_ONLY_REASONS:
        return REPORT_ONLY_REASONS[finding.rule]
    return _GUARD_FALLBACK_REASONS.get(finding.rule, "no_unique_fix")


def finding_key(finding: QAFinding) -> Tuple[str, str, Optional[int], str]:
    """Finding identity, matching the key QA deduplication itself uses."""
    metadata_key = (
        json.dumps(finding.metadata, sort_keys=True, ensure_ascii=False)
        if finding.metadata
        else ""
    )
    return (finding.severity, finding.rule, finding.subtitle_index, metadata_key)


# The block separators are the validator's own, so the enumeration below
# counts blocks exactly as ``SubtitleQA._validate_timed_blocks`` does.
_SRT_BLOCK_SEPARATOR = re.compile(r"\r?\n\s*\r?\n(?=\s*\d+\s*(?:\r?\n))")
_VTT_BLOCK_SEPARATOR = re.compile(r"\r?\n\s*\r?\n")


def _timed_source_blocks(
    content: str, file_format: str, dropped_lines: Set[int]
) -> Dict[int, _SourceBlock]:
    """Counted SRT/VTT blocks by validator ordinal, with each block's fate.

    A block became a cue when its timecode line carries a parsed interval
    and the parser recorded no drop issue at that line; the parse issues
    are the ground truth, so absorbed or dropped blocks never qualify.
    """
    stripped = content.strip()
    if not stripped:
        return {}
    original_lines = content.splitlines()
    lead = next(
        (i for i, line in enumerate(original_lines) if line.strip()),
        0,
    )
    line_starts: List[int] = []
    offset = 0
    for chunk in stripped.splitlines(keepends=True):
        line_starts.append(offset)
        offset += len(chunk)

    def original_line(char_offset: int) -> int:
        return lead + bisect_right(line_starts, char_offset)

    separator = _SRT_BLOCK_SEPARATOR if file_format == "srt" else _VTT_BLOCK_SEPARATOR
    pattern = (
        SubtitleQA._SRT_TIMESTAMP if file_format == "srt" else SubtitleQA._VTT_TIMESTAMP
    )
    convert = srt_timestamp_to_ms if file_format == "srt" else vtt_timestamp_to_ms
    spans: List[Tuple[int, str]] = []
    start = 0
    for match in separator.finditer(stripped):
        spans.append((start, stripped[start : match.start()]))
        start = match.end()
    spans.append((start, stripped[start:]))

    blocks: Dict[int, _SourceBlock] = {}
    ordinal = 0
    for block_start, block_text in spans:
        entries: List[Tuple[str, int]] = []
        position = block_start
        for raw_line in block_text.splitlines(keepends=True):
            text = raw_line.strip()
            if text:
                entries.append((text, original_line(position)))
            position += len(raw_line)
        if not entries:
            continue
        texts = [text for text, _ in entries]
        if file_format == "vtt":
            first = texts[0].upper()
            if first == "WEBVTT" or first.startswith(("WEBVTT ", "WEBVTT\t")):
                # The header may share its block with the first cue.
                entries = entries[1:]
                texts = texts[1:]
                if not entries:
                    continue
                first = texts[0].upper()
            if (
                first == "NOTE"
                or first.startswith(("NOTE ", "NOTE\t"))
                or first == "STYLE"
                or first.startswith(("STYLE ", "STYLE\t"))
                or first == "REGION"
                or first.startswith(("REGION ", "REGION\t"))
            ):
                continue
            if "-->" not in texts[0] and len(texts) > 1 and "-->" in texts[1]:
                entries = entries[1:]
                texts = texts[1:]
        ordinal += 1
        time_entry = next((entry for entry in entries if "-->" in entry[0]), None)
        if time_entry is None:
            blocks[ordinal] = _SourceBlock(None, False)
            continue
        interval: Optional[Tuple[int, int]] = None
        time_match = pattern.fullmatch(time_entry[0])
        if time_match:
            start_ms = convert(time_match.group(1))
            end_ms = convert(time_match.group(2))
            if start_ms is not None and end_ms is not None:
                interval = (start_ms, end_ms)
        became_cue = interval is not None and time_entry[1] not in dropped_lines
        blocks[ordinal] = _SourceBlock(interval, became_cue)
    return blocks


def _ass_source_blocks(
    content: str, dropped_lines: Set[int]
) -> Dict[int, _SourceBlock]:
    """Counted ASS Dialogue lines by validator ordinal, with each one's fate."""
    blocks: Dict[int, _SourceBlock] = {}
    ordinal = 0
    for line_number, raw_line in enumerate(content.splitlines(), start=1):
        line = raw_line.strip()
        if not line.casefold().startswith("dialogue:"):
            continue
        ordinal += 1
        if len(line.split(",", 9)) != 10:
            blocks[ordinal] = _SourceBlock(None, False)
            continue
        interval = ass_dialogue_timing_to_ms(line)
        became_cue = interval is not None and line_number not in dropped_lines
        blocks[ordinal] = _SourceBlock(interval, became_cue)
    return blocks


def _assemble_result(
    items_after: List[SubtitleItem],
    actions: List[RepairAction],
    guard_skips: List[RepairSkip],
    rules: QARules,
    removed_positions: Set[int],
    duration_ms: int,
) -> QARepairResult:
    report_after = SubtitleQA(rules).validate(items_after)
    position_by_index: Dict[int, int] = {}
    for position, item in enumerate(items_after):
        position_by_index.setdefault(item.index, position)
    guard_reasons: Dict[Tuple[str, int], str] = {}
    for skip in guard_skips:
        shifted = skip.position - sum(
            1 for gone in removed_positions if gone < skip.position
        )
        guard_reasons.setdefault((skip.rule, shifted), skip.reason)
    skipped: List[SkippedFinding] = []
    for finding in report_after.findings:
        after_position = (
            position_by_index.get(finding.subtitle_index)
            if finding.subtitle_index is not None
            else None
        )
        reason = None
        if after_position is not None:
            reason = guard_reasons.get((finding.rule, after_position))
        if reason is None:
            reason = reason_for(finding)
        skipped.append(
            SkippedFinding(
                finding.rule, finding.subtitle_index, reason, finding.message
            )
        )
    return QARepairResult(
        items=items_after,
        actions=actions,
        skipped=skipped,
        report_after=report_after,
        duration_ms=duration_ms,
    )


def _actions_from_tuples(
    raw: Sequence[Tuple[str, int, str, Dict[str, int]]],
    items: Sequence[SubtitleItem],
) -> List[RepairAction]:
    actions = []
    for rule, position, kind, detail in raw:
        if kind == "renumber":
            actions.append(RepairAction(rule, kind, None, None, dict(detail)))
            continue
        subtitle_index = items[position].index if 0 <= position < len(items) else None
        actions.append(RepairAction(rule, kind, position, subtitle_index, dict(detail)))
    return actions


class QARepairService:
    """QA repair over subtitle cues and files, delegating to the tools binary."""

    def __init__(self, subtitle_service: Optional[SubtitleService] = None) -> None:
        self._subtitles = subtitle_service or SubtitleService()
        self.last_tools_used = False

    def repair_items(
        self,
        items: Sequence[SubtitleItem],
        *,
        rules: Optional[QARules] = None,
        only_rules: Optional[Set[str]] = None,
    ) -> QARepairResult:
        """Repair every safe finding in a cue list (or only the named rules)."""
        active_rules = rules or QARules()
        if only_rules is not None and not set(only_rules) <= KNOWN_RULES:
            unknown = sorted(set(only_rules) - KNOWN_RULES)
            raise QARepairError(
                "unknown_rule", f"no QA rule named {unknown[0]!r} can be repaired"
            )
        started = time.perf_counter()
        outcome = self._via_tools(items, active_rules, only_rules, None)
        if outcome is not None:
            new_items, actions, guard_skips = outcome
            self.last_tools_used = True
        else:
            new_items, actions, guard_skips = plan_repairs(
                items, active_rules, only_rules
            )
            self.last_tools_used = False
        removed = {
            action.position
            for action in actions
            if action.kind == "remove_cue" and action.position is not None
        }
        return _assemble_result(
            new_items,
            actions,
            guard_skips,
            active_rules,
            removed,
            int((time.perf_counter() - started) * 1000),
        )

    def repair_one(
        self,
        items: Sequence[SubtitleItem],
        rule: str,
        subtitle_index: int,
        *,
        rules: Optional[QARules] = None,
    ) -> QARepairResult:
        """Repair the single finding named by rule and cue index."""
        active_rules = rules or QARules()
        started = time.perf_counter()
        if rule in REPORT_ONLY_REASONS:
            # Nothing is applied; the answer is the finding with its reason.
            report = SubtitleQA(active_rules).validate(items)
            for finding in report.findings:
                if finding.rule == rule and finding.subtitle_index == subtitle_index:
                    self.last_tools_used = False
                    return QARepairResult(
                        items=[_copy(item) for item in items],
                        actions=[],
                        skipped=[
                            SkippedFinding(
                                rule,
                                subtitle_index,
                                REPORT_ONLY_REASONS[rule],
                                finding.message,
                            )
                        ],
                        report_after=report,
                        duration_ms=int((time.perf_counter() - started) * 1000),
                    )
            raise QARepairError(
                "finding_not_found",
                f"cue {subtitle_index} has no {rule} finding to repair",
            )
        if rule not in SAFE_RULES:
            raise QARepairError(
                "unknown_rule", f"no QA rule named {rule!r} can be repaired"
            )
        positions = [p for p, item in enumerate(items) if item.index == subtitle_index]
        if not positions:
            raise QARepairError(
                "finding_not_found",
                f"no cue carries the index {subtitle_index}",
            )
        for position in positions:
            outcome = self._via_tools(items, active_rules, None, (rule, position))
            if outcome is not None:
                new_items, actions, guard_skips = outcome
                self.last_tools_used = True
            else:
                new_items, actions, guard_skips = plan_one_repair(
                    items, active_rules, rule, position
                )
                self.last_tools_used = False
            if actions or guard_skips:
                removed = {
                    action.position
                    for action in actions
                    if action.kind == "remove_cue" and action.position is not None
                }
                return _assemble_result(
                    new_items,
                    actions,
                    guard_skips,
                    active_rules,
                    removed,
                    int((time.perf_counter() - started) * 1000),
                )
        raise QARepairError(
            "finding_not_found",
            f"cue {subtitle_index} has no {rule} finding to repair",
        )

    @staticmethod
    def _source_findings(
        items: Sequence[SubtitleItem], report_before: QAReport, rules: QARules
    ) -> List[QAFinding]:
        """Findings of the file report that the cue model never carried."""
        item_keys: Counter[Tuple[str, str, Optional[int], str]] = Counter(
            finding_key(finding)
            for finding in SubtitleQA(rules).validate(items).findings
        )
        source: List[QAFinding] = []
        for finding in report_before.findings:
            key = finding_key(finding)
            if item_keys[key] > 0:
                item_keys[key] -= 1
            else:
                source.append(finding)
        return source

    def _source_twin_pairs(
        self,
        content: str,
        file_format: str,
        items: Sequence[SubtitleItem],
        report_before: QAReport,
        rules: QARules,
        dropped_lines: Set[int],
    ) -> Dict[Tuple[str, str, Optional[int], str], QAFinding]:
        """Pair each source finding that twins a cue finding with that finding.

        Source findings are indexed by block ordinal and cue findings by
        cue ordinal, and dropped or absorbed blocks pull the two spaces
        apart, so an index match proves nothing. A source finding twins
        a cue finding only when its own block demonstrably became a cue:
        its timecode parsed to a zero-length interval (the one invalid
        interval a parser keeps) and no drop issue was recorded at its
        line. Candidate blocks consume cue findings in file order, so a
        twin whose own finding the validator suppressed still consumes
        its cue finding and cannot shift another block's pairing.
        """
        if file_format in {"srt", "vtt"}:
            blocks = _timed_source_blocks(content, file_format, dropped_lines)
        elif file_format in {"ass", "ssa"}:
            blocks = _ass_source_blocks(content, dropped_lines)
        else:
            return {}
        source_keys = {
            finding_key(finding)
            for finding in self._source_findings(items, report_before, rules)
            if finding.rule == "invalid_timecode"
        }
        if not source_keys:
            return {}
        position_by_index = {item.index: p for p, item in enumerate(items)}
        cue_by_interval: Dict[Tuple[int, int], List[QAFinding]] = {}
        for finding in SubtitleQA(rules).validate(items).findings:
            if finding.rule != "invalid_timecode" or not finding.metadata:
                continue
            interval = (finding.metadata["start_ms"], finding.metadata["end_ms"])
            cue_by_interval.setdefault(interval, []).append(finding)

        def cue_position(finding: QAFinding) -> int:
            if finding.subtitle_index is None:
                return len(items)
            return position_by_index.get(finding.subtitle_index, len(items))

        for group in cue_by_interval.values():
            group.sort(key=cue_position)
        block_twin: Dict[int, QAFinding] = {}
        for ordinal in sorted(blocks):
            block = blocks[ordinal]
            if block.interval is None or not block.became_cue:
                continue
            if block.interval[0] != block.interval[1]:
                continue
            candidates = cue_by_interval.get(block.interval)
            if candidates:
                block_twin[ordinal] = candidates.pop(0)
        pairs: Dict[Tuple[str, str, Optional[int], str], QAFinding] = {}
        for finding in self._source_findings(items, report_before, rules):
            subtitle_index = finding.subtitle_index
            if finding.rule != "invalid_timecode" or subtitle_index is None:
                continue
            key = finding_key(finding)
            twin = block_twin.get(subtitle_index)
            if key in source_keys and twin is not None:
                pairs[key] = twin
        return pairs

    def _reconcile_source_skips(
        self,
        items: Sequence[SubtitleItem],
        report_before: QAReport,
        actions: Sequence[RepairAction],
        skipped: List[SkippedFinding],
        rules: QARules,
        twins: Dict[Tuple[str, str, Optional[int], str], QAFinding],
    ) -> List[SkippedFinding]:
        """Account every source-level finding the cue passes never touched.

        Without this, a finding that only source validation can see (an
        empty block, an unparseable timecode, a numbering gap the render
        normalizes away) vanishes from the result with no trace. Coverage
        by an action is granted only through a proven twin pairing: a
        source finding whose block became the very cue an action repaired
        is covered by that action, and one whose twin's fix a guard
        refused is accounted with the guard's own reason.
        """
        covered = {(skip.rule, skip.subtitle_index) for skip in skipped}
        skip_reasons = {
            (skip.rule, skip.subtitle_index): skip.reason for skip in skipped
        }
        repaired = {
            (action.rule, action.subtitle_index)
            for action in actions
            if action.subtitle_index is not None
        }
        reconciled = list(skipped)
        for finding in self._source_findings(items, report_before, rules):
            twin = twins.get(finding_key(finding))
            if twin is not None:
                twin_marker = (twin.rule, twin.subtitle_index)
                if twin_marker in repaired:
                    continue
                twin_reason = skip_reasons.get(twin_marker)
                if twin_reason is not None:
                    if (finding.rule, finding.subtitle_index) == twin_marker:
                        continue
                    marker = (finding.rule, finding.subtitle_index)
                    if marker not in covered:
                        covered.add(marker)
                        reconciled.append(
                            SkippedFinding(
                                finding.rule,
                                finding.subtitle_index,
                                twin_reason,
                                finding.message,
                            )
                        )
                    continue
            marker = (finding.rule, finding.subtitle_index)
            if marker in covered:
                continue
            covered.add(marker)
            reason = REPORT_ONLY_REASONS.get(finding.rule, SOURCE_LEVEL_REASON)
            reconciled.append(
                SkippedFinding(
                    finding.rule, finding.subtitle_index, reason, finding.message
                )
            )
        return reconciled

    def _repair_one_in_file(
        self,
        items: Sequence[SubtitleItem],
        report_before: QAReport,
        only_finding: Tuple[str, int],
        rules: QARules,
        started: float,
        twins: Dict[Tuple[str, str, Optional[int], str], QAFinding],
    ) -> QARepairResult:
        """Repair one finding of a file report, source-level ones included.

        A finding the report shows but the cue model does not carry is
        answered with its finding and its reason, never with a false
        ``finding_not_found``; anything else defers to ``repair_one``.
        A source finding with a proven twin is repaired through its cue.
        """
        rule, subtitle_index = only_finding
        item_report = SubtitleQA(rules).validate(items)
        in_items = any(
            finding.rule == rule and finding.subtitle_index == subtitle_index
            for finding in item_report.findings
        )
        if not in_items:
            for finding in report_before.findings:
                if finding.rule == rule and finding.subtitle_index == subtitle_index:
                    twin = twins.get(finding_key(finding))
                    if twin is not None and twin.subtitle_index is not None:
                        return self.repair_one(
                            items, twin.rule, twin.subtitle_index, rules=rules
                        )
                    result = _assemble_result(
                        [_copy(item) for item in items],
                        [],
                        [],
                        rules,
                        set(),
                        int((time.perf_counter() - started) * 1000),
                    )
                    result.skipped.append(
                        SkippedFinding(
                            rule,
                            subtitle_index,
                            REPORT_ONLY_REASONS.get(rule, SOURCE_LEVEL_REASON),
                            finding.message,
                        )
                    )
                    self.last_tools_used = False
                    return result
        return self.repair_one(items, rule, subtitle_index, rules=rules)

    def source_finding_keys(
        self, path: str
    ) -> Set[Tuple[str, str, Optional[int], str]]:
        """Identity keys of the findings that live only in a file's source."""
        try:
            content = read_subtitle_file(path)
        except OSError:
            return set()
        fmt = self._subtitles.detect_format(content, path)
        items = self._subtitles.parse_subtitles(content, fmt)
        report = self._subtitles.qa_subtitles(
            items, file_format=fmt, source_content=content
        )
        return {
            finding_key(finding)
            for finding in self._source_findings(
                items, report, self._subtitles.qa_service.rules
            )
        }

    def repair_file(
        self,
        path: str,
        *,
        rules: Optional[QARules] = None,
        output_path: Optional[str] = None,
        only_rules: Optional[Set[str]] = None,
        only_finding: Optional[Tuple[str, int]] = None,
    ) -> FileRepairResult:
        """Repair a subtitle file into ``<name>_repaired.<fmt>`` beside it.

        The input file is never modified; the repaired file is rendered by
        the product's own writers from the repaired cue model.
        """
        started = time.perf_counter()
        active_rules = rules or QARules()
        items, fmt, content = self._load(path)
        report_before = self._subtitles.qa_file(path)
        parse_issues = list(self._subtitles.last_parse_issues)
        dropped_blocks = [
            {"kind": issue.kind, "reason": issue.reason, "line": issue.line}
            for issue in parse_issues
        ]
        dropped_lines = {
            issue.line
            for issue in parse_issues
            if issue.kind in _DROP_ISSUE_KINDS and issue.line is not None
        }
        twins = self._source_twin_pairs(
            content, fmt, items, report_before, active_rules, dropped_lines
        )
        if only_finding is not None:
            result = self._repair_one_in_file(
                items, report_before, only_finding, active_rules, started, twins
            )
        else:
            result = self.repair_items(items, rules=rules, only_rules=only_rules)
        destination = output_path or self._default_output_path(path, fmt)
        if os.path.realpath(destination) == os.path.realpath(path):
            raise QARepairError(
                "invalid_output", "the repaired file cannot replace its input"
            )
        self._subtitles.write_output_file(
            destination, self._subtitles.format_output(result.items, fmt)
        )
        report_after = self._subtitles.qa_file(destination)
        skipped = self._reconcile_source_skips(
            items, report_before, result.actions, result.skipped, active_rules, twins
        )
        return FileRepairResult(
            input_path=path,
            output_path=destination,
            output_format=fmt,
            items=result.items,
            actions=result.actions,
            skipped=skipped,
            report_before=report_before,
            report_after=report_after,
            dropped_blocks=dropped_blocks,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    def _load(self, path: str) -> Tuple[List[SubtitleItem], str, str]:
        if not os.path.isfile(path):
            raise QARepairError("invalid_file", f"file not found: {path}")
        ensure_local_subtitle_size(path)
        try:
            content = read_subtitle_file(path)
        except OSError as exc:
            raise QARepairError("invalid_file", str(exc)) from exc
        fmt = self._subtitles.detect_format(content, path)
        items = self._subtitles.parse_subtitles(content, fmt)
        if not items:
            if self._subtitles.last_parse_issues:
                raise QARepairError(
                    "no_cues_found", "no subtitle cues could be read from the file"
                )
            raise QARepairError("empty_file", "the file holds no subtitle cues")
        return items, fmt, content

    @staticmethod
    def _default_output_path(path: str, fmt: str) -> str:
        directory = os.path.dirname(os.path.abspath(path))
        stem = os.path.splitext(os.path.basename(path))[0]
        return os.path.join(directory, f"{stem}_repaired.{fmt}")

    def _via_tools(
        self,
        items: Sequence[SubtitleItem],
        rules: QARules,
        only_rules: Optional[Set[str]],
        target: Optional[Tuple[str, int]],
    ) -> Optional[Tuple[List[SubtitleItem], List[RepairAction], List[RepairSkip]]]:
        # The wire carries plain integers; anything else stays with Python.
        for item in items:
            for value in (item.index, item.start_ms, item.end_ms):
                if not isinstance(value, int) or isinstance(value, bool):
                    return None
        cues = [(item.index, item.start_ms, item.end_ms, item.text) for item in items]
        outcome = tools_client.run_repair(
            cues,
            min_duration_ms=rules.min_duration_ms,
            only_rules=only_rules,
            target=target,
        )
        if outcome is None:
            return None
        raw_cues, raw_actions, raw_skips = outcome
        actions = _actions_from_tuples(raw_actions, items)
        removed = {
            action.position
            for action in actions
            if action.kind == "remove_cue" and action.position is not None
        }
        survivors = [
            item for position, item in enumerate(items) if position not in removed
        ]
        if len(survivors) != len(raw_cues):
            return None
        new_items: List[SubtitleItem] = []
        for original, (index, start_ms, end_ms, text) in zip(
            survivors, raw_cues, strict=True
        ):
            # Repairs never change a cue's text or the cue order, so each
            # wire cue is one survivor; its style and extra ride along.
            if text != original.text:
                return None
            new_items.append(
                SubtitleItem(
                    index=index,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    text=text,
                    style=original.style,
                    extra=original.extra,
                )
            )
        guard_skips = [
            RepairSkip(
                rule,
                position,
                items[position].index if 0 <= position < len(items) else 0,
                reason,
            )
            for rule, position, reason in raw_skips
        ]
        return new_items, actions, guard_skips
