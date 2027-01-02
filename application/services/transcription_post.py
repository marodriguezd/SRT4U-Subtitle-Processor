"""Post stage for the Cohere chain: reconciliation, digits, segmentation.

Pure logic over the routed word stream (no Qt, no subprocess). Steps,
in order: reconcile the decoded units so every spoken word survives
exactly once where units touch, apply the hot-word correction layer
(P5) when one is given, localize digit formatting per word, and
segment each language run into cues with the sentence policy.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import List, Optional, Protocol, Sequence, Tuple

from .transcription_models import TranscriptionSegment


class WordCorrector(Protocol):
    """The hot-word correction layer the post can open with (P5)."""

    def correct_stream(self, words: List[PostWord]) -> List[PostWord]: ...


# Segmentation ceilings and pause break, the product's subtitle
# conventions (carried over from the interim P1 grouping).
MAX_SEGMENT_MS = 7000
MAX_SEGMENT_CHARS = 84
GAP_BREAK_MS = 700

_SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*$")
_CLAUSE_END = re.compile(r"[,;:][\"'”’)\]]*$")
_DECIMAL = re.compile(r"^(\d+)([.,])(\d{1,2})([.!?…\"'”’)\]]*)$")
_PERCENT = re.compile(r"^(\d+(?:[.,]\d{1,2})?)(%)([.!?…\"'”’)\]]*)$")

# Comma-decimal languages; en/zh take the point as the convention for
# the measured pair's point languages. Others keep the engine's format.
_DECIMAL_COMMA = frozenset({"es", "de", "fr", "it"})
_DECIMAL_POINT = frozenset({"en", "zh"})

# A duplicate can only hide among the last few kept words at a touch.
_DUP_LOOKBACK = 64


@dataclass(frozen=True)
class PostWord:
    """One decoded word on the routed timeline (millisecond times)."""

    start_ms: int
    end_ms: int
    text: str
    language: Optional[str] = None
    unit: int = 0


@dataclass(frozen=True)
class PostUnit:
    """One decoded span of the timeline: a routing window or a rescue."""

    start_ms: int
    end_ms: int
    language: Optional[str]
    words: Tuple[PostWord, ...]


def _center(word: PostWord) -> float:
    return (word.start_ms + word.end_ms) / 2


def _normalized(text: str) -> str:
    """Case-folded, punctuation-free form for duplicate comparison."""
    return "".join(
        char
        for char in text.casefold()
        if not unicodedata.category(char).startswith("P")
    ).strip()


def reconcile_units(units: Sequence[PostUnit]) -> List[PostWord]:
    """Merge decoded units into one stream, each spoken word kept once.

    Two rules at the touches. Zone ownership: where consecutive units
    overlap, the later unit owns the overlap zone and the earlier unit's
    words centered in it are dropped — but only when the later unit has
    words centered there too, so an empty later copy erases nothing.
    Duplicate guard: a word that repeats a kept word from another unit
    (same normalized text, spans overlapping by more than half the
    shorter span) is dropped; the copy centered inside its own unit's
    span is the one that stays, and ties go to the earlier unit.
    Both rules assume the units overlapping in a zone are alternative
    decodings of that same zone: a single later word centered in the
    zone supersedes every earlier word centered there.
    """
    ordered = sorted(units, key=lambda unit: (unit.start_ms, -unit.end_ms))
    stream: List[PostWord] = []
    for index, unit in enumerate(ordered):
        for word in unit.words:
            stream.append(
                PostWord(word.start_ms, word.end_ms, word.text, unit.language, index)
            )
    dropped: set[int] = set()
    for index, unit in enumerate(ordered[:-1]):
        zone_start = ordered[index + 1].start_ms
        zone_end = min(unit.end_ms, ordered[index + 1].end_ms)
        if zone_start >= zone_end:
            continue
        later_has = any(
            word.unit == index + 1 and zone_start <= _center(word) < zone_end
            for word in stream
        )
        if not later_has:
            continue
        dropped.update(
            position
            for position, word in enumerate(stream)
            if word.unit == index and zone_start <= _center(word) < zone_end
        )
    kept = [word for position, word in enumerate(stream) if position not in dropped]
    kept.sort(key=lambda word: (word.start_ms, word.end_ms))
    out: List[PostWord] = []
    for word in kept:
        losers: List[PostWord] = []
        beaten = False
        for prev in out[-_DUP_LOOKBACK:]:
            if prev.unit == word.unit or not _is_duplicate(prev, word):
                continue
            if _wins(word, prev, ordered):
                losers.append(prev)
            else:
                beaten = True
                break
        if beaten:
            continue
        for loser in losers:
            out.remove(loser)
        out.append(word)
    out.sort(key=lambda word: (word.start_ms, word.end_ms))
    return out


def _is_duplicate(first: PostWord, second: PostWord) -> bool:
    """Same spoken word twice: equal normalized text, heavy time overlap."""
    text = _normalized(first.text)
    if not text or text != _normalized(second.text):
        return False
    overlap = min(first.end_ms, second.end_ms) - max(first.start_ms, second.start_ms)
    shorter = min(
        first.end_ms - first.start_ms,
        second.end_ms - second.start_ms,
    )
    return overlap * 2 > shorter


def _wins(candidate: PostWord, kept: PostWord, units: Sequence[PostUnit]) -> bool:
    """Whether the candidate replaces the kept copy of the same word."""

    def home(word: PostWord) -> bool:
        unit = units[word.unit]
        return unit.start_ms <= _center(word) <= unit.end_ms

    candidate_home, kept_home = home(candidate), home(kept)
    if candidate_home != kept_home:
        return candidate_home
    return candidate.unit < kept.unit


def _localize_decimal(core: str, target: str) -> str:
    match = re.fullmatch(r"(\d+)([.,])(\d{1,2})", core)
    if match is None or match.group(2) == target:
        return core
    return f"{match.group(1)}{target}{match.group(3)}"


def format_word_digits(text: str, language: Optional[str]) -> str:
    """Localize one word's digit format where the reading is unambiguous.

    Only the decimal separator of a lone decimal token (one or two
    fraction digits) is localized; thousands groups keep the engine's
    form, and a percent sign is spaced only in Spanish. The post never
    invents a separator or a sign the engine did not emit: the measured
    losses («2 5», «29 95 euros») stay as they are, a declared limit.
    """
    if language in _DECIMAL_COMMA:
        target = ","
    elif language in _DECIMAL_POINT:
        target = "."
    else:
        return text
    percent = _PERCENT.match(text)
    if percent is not None:
        core = _localize_decimal(percent.group(1), target)
        gap = " " if language == "es" else ""
        return f"{core}{gap}%{percent.group(3)}"
    decimal = _DECIMAL.match(text)
    if decimal is not None:
        core = _localize_decimal(
            f"{decimal.group(1)}{decimal.group(2)}{decimal.group(3)}", target
        )
        return f"{core}{decimal.group(4)}"
    return text


def stream_groups(
    words: Sequence[PostWord],
) -> List[Tuple[Optional[str], int, int, int]]:
    """(language, start, end, word count) per maximal same-language run."""
    groups: List[Tuple[Optional[str], int, int, int]] = []
    for word in words:
        if groups and groups[-1][0] == word.language:
            language, start, end, count = groups[-1]
            groups[-1] = (language, start, max(end, word.end_ms), count + 1)
        else:
            groups.append((word.language, word.start_ms, word.end_ms, 1))
    return groups


def _segment_run(
    words: List[PostWord], language: Optional[str]
) -> List[TranscriptionSegment]:
    """Cues for one language run: sentence ends, pauses, ceilings.

    When a ceiling forces a break, the last clause punctuation inside
    the cue wins the break point if it leaves a substantial head, so
    forced cuts land on clause boundaries instead of mid-clause.
    """
    segments: List[TranscriptionSegment] = []
    current: List[PostWord] = []

    def flush() -> None:
        if not current:
            return
        text = " ".join(word.text for word in current).strip()
        if text:
            segments.append(
                TranscriptionSegment(
                    index=0,
                    start_ms=current[0].start_ms,
                    end_ms=max(word.end_ms for word in current),
                    text=text,
                    language=language,
                )
            )
        current.clear()

    def over_ceiling(extra: PostWord) -> bool:
        span = extra.end_ms - current[0].start_ms
        chars = sum(len(word.text) for word in current) + len(current) + len(extra.text)
        return span > MAX_SEGMENT_MS or chars > MAX_SEGMENT_CHARS

    for word in words:
        if current:
            if word.start_ms - current[-1].end_ms > GAP_BREAK_MS:
                flush()
            elif over_ceiling(word):
                cut = _clause_cut(current)
                if cut is None:
                    flush()
                else:
                    tail = current[cut:]
                    del current[cut:]
                    flush()
                    current.extend(tail)
                    if over_ceiling(word):
                        flush()
        current.append(word)
        if _SENTENCE_END.search(word.text):
            flush()
    flush()
    return segments


def _clause_cut(current: List[PostWord]) -> Optional[int]:
    """Split index after the last clause-ending word, or None.

    The head must reach at least half of a ceiling to be worth its own
    cue, and at least one word must remain for the tail.
    """
    for index in range(len(current) - 2, -1, -1):
        if not _CLAUSE_END.search(current[index].text):
            continue
        head = current[: index + 1]
        head_chars = sum(len(word.text) for word in head) + len(head) - 1
        head_span = head[-1].end_ms - head[0].start_ms
        if head_chars >= MAX_SEGMENT_CHARS // 2 or head_span >= MAX_SEGMENT_MS // 2:
            return index + 1
    return None


def assemble_units(
    units: Sequence[PostUnit], corrector: Optional[WordCorrector] = None
) -> List[TranscriptionSegment]:
    """The full post: reconcile, correct hot words, format, segment.

    Correction opens the transformations on the reconciled stream —
    the study prototype corrected the assembled stream too, and a
    per-unit pass could desynchronize the duplicate guard when one
    seam copy is corrected and its twin is not.
    """
    stream = reconcile_units(units)
    if corrector is not None:
        stream = corrector.correct_stream(stream)
    formatted = [
        PostWord(
            word.start_ms,
            word.end_ms,
            format_word_digits(word.text, word.language),
            word.language,
            word.unit,
        )
        for word in stream
    ]
    segments: List[TranscriptionSegment] = []
    run: List[PostWord] = []
    run_language: Optional[str] = None

    def flush() -> None:
        if run:
            segments.extend(_segment_run(run, run_language))
        run.clear()

    for word in formatted:
        if run and word.language != run_language:
            flush()
        run_language = word.language
        run.append(word)
    flush()
    segments.sort(key=lambda segment: (segment.start_ms, segment.end_ms))
    for position, segment in enumerate(segments, 1):
        segment.index = position
    return segments
