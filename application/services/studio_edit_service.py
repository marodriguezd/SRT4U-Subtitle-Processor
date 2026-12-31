"""Studio cue-time editing and find/replace (audit piece D4).

Pure logic over the Studio session's cue list: set one cue's start
and end, nudge a cue by a signed offset, and literal find/replace
over the cue texts. An edit that would break the cue order — an end
at or before its start, a start before zero, or a cue overlapping a
neighbour — is a typed refusal (:class:`StudioEditError`): nothing is
applied and nothing is silently adjusted or reordered.

Case-insensitive search folds with one shared table on both
implementations: ASCII ``A-Z`` and U+00C0..U+00DE except U+00D7
(multiplication sign) fold to their lowercase pair. The Blood port
folds the same ranges at the byte level, so "case-insensitive"
means exactly the same thing on both sides.

Both operations delegate to the companion tools binary when one is
present (``tools_client``); the Python below is the reference and
the fallback, with byte-for-byte parity between the two.
"""

from dataclasses import dataclass
from typing import List, Optional, Tuple

from .subtitle_service import SubtitleItem
from .tools_client import (
    run_edit_nudge,
    run_edit_times,
    run_find_matches,
    run_find_next,
    run_replace_all_texts,
    run_replace_at_text,
)


class StudioEditError(Exception):
    """Typed Studio edit failure; ``error_type`` is the stable category."""

    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type


@dataclass(frozen=True)
class CueMatch:
    """One literal match: cue position plus code-point span in its text."""

    cue_index: int
    offset: int
    length: int


def _fold(text: str) -> str:
    """Fold case with the shared table declared in the module header."""
    chars = []
    for char in text:
        code = ord(char)
        if 0x41 <= code <= 0x5A or (0xC0 <= code <= 0xDE and code != 0xD7):
            chars.append(chr(code + 0x20))
        else:
            chars.append(char)
    return "".join(chars)


def _validate_times(
    items: List[SubtitleItem], index: int, start_ms: int, end_ms: int
) -> None:
    """Raise the typed refusal an edit with these times deserves, if any.

    The check order is part of the contract: both implementations
    judge an edit by intrinsic shape first, then position, then the
    previous neighbour, then the next one.
    """
    if index < 0 or index >= len(items):
        raise StudioEditError("index_out_of_range", f"no cue at position {index}")
    if end_ms <= start_ms:
        raise StudioEditError("end_not_after_start", "the end must be after the start")
    if start_ms < 0:
        raise StudioEditError("negative_time", "a cue cannot start before zero")
    if index > 0 and start_ms < items[index - 1].end_ms:
        raise StudioEditError(
            "overlaps_previous", "the cue would overlap the previous cue"
        )
    if index < len(items) - 1 and end_ms > items[index + 1].start_ms:
        raise StudioEditError("overlaps_next", "the cue would overlap the next cue")


def _copy_with_times(item: SubtitleItem, start_ms: int, end_ms: int) -> SubtitleItem:
    return SubtitleItem(
        index=item.index,
        start_ms=start_ms,
        end_ms=end_ms,
        text=item.text,
        style=item.style,
        extra=item.extra,
    )


def set_cue_times(
    items: List[SubtitleItem], index: int, start_ms: int, end_ms: int
) -> SubtitleItem:
    """A copy of cue ``index`` moved to the given times, or a refusal."""
    _validate_times(items, index, start_ms, end_ms)
    return _copy_with_times(items[index], start_ms, end_ms)


def nudge_cue(items: List[SubtitleItem], index: int, delta_ms: int) -> SubtitleItem:
    """A copy of cue ``index`` shifted by ``delta_ms``, or a refusal."""
    if index < 0 or index >= len(items):
        raise StudioEditError("index_out_of_range", f"no cue at position {index}")
    item = items[index]
    return set_cue_times(items, index, item.start_ms + delta_ms, item.end_ms + delta_ms)


def _matches_in_text(
    text: str, needle: str, case_sensitive: bool
) -> List[Tuple[int, int]]:
    """Non-overlapping (offset, length) spans of ``needle`` in ``text``."""
    if not needle:
        return []
    haystack = text if case_sensitive else _fold(text)
    target = needle if case_sensitive else _fold(needle)
    spans: List[Tuple[int, int]] = []
    position = haystack.find(target)
    while position != -1:
        spans.append((position, len(target)))
        position = haystack.find(target, position + len(target))
    return spans


def find_matches(
    items: List[SubtitleItem], query: str, case_sensitive: bool = True
) -> List[CueMatch]:
    """Every literal match of ``query`` across the cue texts, in order."""
    matches: List[CueMatch] = []
    for cue_index, item in enumerate(items):
        for offset, length in _matches_in_text(item.text, query, case_sensitive):
            matches.append(CueMatch(cue_index, offset, length))
    return matches


def find_next(
    items: List[SubtitleItem],
    query: str,
    case_sensitive: bool = True,
    after_cue: int = 0,
    after_offset: int = 0,
) -> Optional[CueMatch]:
    """The first match at or after the cursor, wrapping to the first."""
    matches = find_matches(items, query, case_sensitive)
    for match in matches:
        if (match.cue_index, match.offset) >= (after_cue, after_offset):
            return match
    return matches[0] if matches else None


def replace_match(items: List[SubtitleItem], match: CueMatch, replacement: str) -> str:
    """The new text of the matched cue with that one span replaced."""
    if match.cue_index < 0 or match.cue_index >= len(items):
        raise StudioEditError(
            "index_out_of_range", f"no cue at position {match.cue_index}"
        )
    text = items[match.cue_index].text
    end = match.offset + match.length
    if match.offset < 0 or match.length < 0 or end > len(text):
        raise StudioEditError(
            "match_out_of_range", "the match no longer fits the cue text"
        )
    return text[: match.offset] + replacement + text[end:]


def replace_all(
    items: List[SubtitleItem],
    query: str,
    replacement: str,
    case_sensitive: bool = True,
) -> Tuple[List[SubtitleItem], int]:
    """Copies of every cue with all matches replaced, plus the count."""
    if not query:
        raise StudioEditError("empty_query", "type the text to find first")
    replaced: List[SubtitleItem] = []
    total = 0
    for item in items:
        spans = _matches_in_text(item.text, query, case_sensitive)
        if not spans:
            replaced.append(_copy_with_text(item, item.text))
            continue
        total += len(spans)
        parts: List[str] = []
        cursor = 0
        for offset, length in spans:
            parts.append(item.text[cursor:offset])
            parts.append(replacement)
            cursor = offset + length
        parts.append(item.text[cursor:])
        replaced.append(_copy_with_text(item, "".join(parts)))
    return replaced, total


def _copy_with_text(item: SubtitleItem, text: str) -> SubtitleItem:
    return SubtitleItem(
        index=item.index,
        start_ms=item.start_ms,
        end_ms=item.end_ms,
        text=text,
        style=item.style,
        extra=item.extra,
    )


class StudioEditService:
    """Studio edit operations, delegating to the tools binary when present."""

    def __init__(self) -> None:
        self.last_tools_used: bool = False

    def set_cue_times(
        self, items: List[SubtitleItem], index: int, start_ms: int, end_ms: int
    ) -> SubtitleItem:
        """Set one cue's times; a typed refusal applies nothing."""
        self.last_tools_used = False
        pairs = [(item.start_ms, item.end_ms) for item in items]
        outcome = run_edit_times(pairs, index, start_ms, end_ms)
        if outcome is not None:
            self.last_tools_used = True
            return _copy_with_times(items[index], outcome[0], outcome[1])
        return set_cue_times(items, index, start_ms, end_ms)

    def nudge_cue(
        self, items: List[SubtitleItem], index: int, delta_ms: int
    ) -> SubtitleItem:
        """Shift one cue by ``delta_ms``; a typed refusal applies nothing."""
        self.last_tools_used = False
        pairs = [(item.start_ms, item.end_ms) for item in items]
        outcome = run_edit_nudge(pairs, index, delta_ms)
        if outcome is not None:
            self.last_tools_used = True
            return _copy_with_times(items[index], outcome[0], outcome[1])
        return nudge_cue(items, index, delta_ms)

    def find_matches(
        self, items: List[SubtitleItem], query: str, case_sensitive: bool = True
    ) -> List[CueMatch]:
        """Every literal match of ``query`` across the cue texts."""
        self.last_tools_used = False
        texts = [item.text for item in items]
        outcome = run_find_matches(texts, query, case_sensitive)
        if outcome is not None:
            self.last_tools_used = True
            return [CueMatch(cue, offset, length) for cue, offset, length in outcome]
        return find_matches(items, query, case_sensitive)

    def find_next(
        self,
        items: List[SubtitleItem],
        query: str,
        case_sensitive: bool = True,
        after_cue: int = 0,
        after_offset: int = 0,
    ) -> Optional[CueMatch]:
        """The first match at or after the cursor, wrapping to the first."""
        self.last_tools_used = False
        texts = [item.text for item in items]
        outcome = run_find_next(texts, query, case_sensitive, after_cue, after_offset)
        if outcome is not None:
            self.last_tools_used = True
            if not outcome:
                return None
            cue, offset, length = outcome[0]
            return CueMatch(cue, offset, length)
        return find_next(items, query, case_sensitive, after_cue, after_offset)

    def replace_match(
        self, items: List[SubtitleItem], match: CueMatch, replacement: str
    ) -> str:
        """The matched cue's new text with that one span replaced."""
        self.last_tools_used = False
        if 0 <= match.cue_index < len(items):
            outcome = run_replace_at_text(
                items[match.cue_index].text,
                match.offset,
                match.length,
                replacement,
            )
            if outcome is not None:
                self.last_tools_used = True
                return outcome
        return replace_match(items, match, replacement)

    def replace_all(
        self,
        items: List[SubtitleItem],
        query: str,
        replacement: str,
        case_sensitive: bool = True,
    ) -> Tuple[List[SubtitleItem], int]:
        """All cues with every match replaced, plus the total count."""
        self.last_tools_used = False
        if not query:
            raise StudioEditError("empty_query", "type the text to find first")
        texts = [item.text for item in items]
        outcome = run_replace_all_texts(texts, query, replacement, case_sensitive)
        if outcome is not None:
            self.last_tools_used = True
            new_texts, total = outcome
            return (
                [
                    _copy_with_text(item, text)
                    for item, text in zip(items, new_texts, strict=True)
                ],
                total,
            )
        return replace_all(items, query, replacement, case_sensitive)
