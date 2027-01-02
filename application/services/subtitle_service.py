import concurrent.futures
import os
import re
import threading
import time
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable, List, Optional, Tuple

from ..logging_setup import get_logger
from . import ass_utils, timestamps, translation_polish
from .engine_client import WIRED_FORMATS, run_engine_job
from .subtitle_analytics import (
    ContentMetrics,
    ProcessingMetrics,
    QualityMetrics,
    SubtitleAnalytics,
    SubtitleAnalyticsService,
    TimingMetrics,
)
from .subtitle_qa import QAFinding, QAReport, QARules, SubtitleQA
from .tools_client import run_retime_cues
from .translation_models import TranslationMetrics
from .translation_service import TranslationService

logger = get_logger("subtitles")

_SRT_TIMING_RE = re.compile(
    rf"({timestamps.SRT_TIMESTAMP_PATTERN})\s*-->\s*"
    rf"({timestamps.SRT_TIMESTAMP_PATTERN})"
)
_VTT_TIMING_RE = re.compile(
    rf"({timestamps.VTT_TIMESTAMP_PATTERN})\s*-->\s*"
    rf"({timestamps.VTT_TIMESTAMP_PATTERN})"
)
_ASS_DIALOGUE_RE = re.compile(
    r"^Dialogue:[ \t]*[^,]*,"  # layer
    r"([^,]*),([^,]*),([^,]*),"  # start, end, style
    r"([^,]*),([^,]*),([^,]*),([^,]*),([^,]*),"  # name, margins, effect
    r"(.*)$",
    re.IGNORECASE,
)


def _combine_patterns(patterns: List[re.Pattern]) -> re.Pattern:
    """Fold several compiled patterns into one alternation (same semantics).

    ``any(pattern.fullmatch(text))`` and ``any(pattern.search(text))`` are exact
    logical ORs, so a single alternation returns the same verdict with one regex
    call instead of one call per pattern. ``(?i)`` is module-global when written
    at the start of a source pattern, so each branch that carries it is wrapped
    in a scoped ``(?i:...)`` group to keep its flags local to that branch.
    """
    branches = []
    for pattern in patterns:
        source = pattern.pattern
        if source.startswith("(?i)"):
            branches.append(f"(?i:{source[4:]})")
        else:
            branches.append(f"(?:{source})")
    return re.compile("|".join(branches))


def read_subtitle_file(file_path: str) -> str:
    """Read a subtitle file with encoding detection (BOM and common fallbacks)."""
    with open(file_path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1252")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")


#: Largest local subtitle file the desktop GUI will read into memory. A
#: feature-length subtitle is well under 1 MB and the API caps uploads at
#: 5 MB (``application/api/deps.py``); local files skip the upload, so the
#: desktop limit sits above the API cap while still stopping inputs that
#: are not really subtitles.
MAX_LOCAL_SUBTITLE_BYTES = 25 * 1024 * 1024


class SubtitleFileTooLargeError(ValueError):
    """A local subtitle file exceeds :data:`MAX_LOCAL_SUBTITLE_BYTES`."""

    def __init__(self, file_path: str, size_bytes: int, limit_bytes: int) -> None:
        super().__init__(
            f"{file_path} is {size_bytes} bytes, over the {limit_bytes}-byte limit"
        )
        self.file_path = file_path
        self.size_bytes = size_bytes
        self.limit_bytes = limit_bytes


def ensure_local_subtitle_size(file_path: str) -> None:
    """Raise :class:`SubtitleFileTooLargeError` for an oversized local file."""
    size = os.path.getsize(file_path)
    if size > MAX_LOCAL_SUBTITLE_BYTES:
        raise SubtitleFileTooLargeError(file_path, size, MAX_LOCAL_SUBTITLE_BYTES)


def ms_to_srt_time(ms: int) -> str:
    ms = max(0, int(ms))
    hours = ms // 3600000
    ms %= 3600000
    minutes = ms // 60000
    ms %= 60000
    seconds = ms // 1000
    milliseconds = ms % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"


def ms_to_vtt_time(ms: int) -> str:
    ms = max(0, int(ms))
    hours = ms // 3600000
    ms %= 3600000
    minutes = ms // 60000
    ms %= 60000
    seconds = ms // 1000
    milliseconds = ms % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{milliseconds:03d}"


def ms_to_ass_time(ms: int) -> str:
    """Format milliseconds as ``H:MM:SS.cc``.

    Delegates to :func:`ass_utils.ass_time` so the exporter and the burn-in
    path share one rounding policy (ASS stores centiseconds, so the value is
    rounded, never floored).
    """
    return ass_utils.ass_time(ms)


class SubtitleCancelledError(Exception):
    """Cooperative cancellation of a long subtitle operation.

    Raised by :meth:`SubtitleService.translate_subtitles` when the caller's
    ``cancel_event`` fires. Callers (GUI workers, the media pipeline) treat it
    as a normal, expected outcome: the current provider call is allowed to
    finish, no further cues are started, and no partial result is published.
    """


#: One structural problem found while parsing. Parsers never drop a block
#: silently: every skipped or repaired block produces one of these.
@dataclass
class ParseIssue:
    kind: str
    reason: str
    line: Optional[int] = None
    snippet: str = ""

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "reason": self.reason,
            "line": self.line,
            "snippet": self.snippet,
        }


def parse_timestamp_to_ms(time_str: str) -> int:
    """Convert ``HH:MM:SS,mmm`` / ``MM:SS.mmm`` to milliseconds.

    Thin re-export of the shared grammar in :mod:`.timestamps`, which is the
    single source of truth: the parser and QA validate with the same
    functions, so their grammars cannot silently diverge again (deep-audit
    D4). A well-formed timestamp returns an ``int``; anything else raises
    :class:`ValueError`.
    """
    return timestamps.parse_timestamp_to_ms(time_str)


def parse_scale_factor(text: str) -> Fraction:
    """Parse an exact decimal scale factor such as ``"1.0427083"``.

    The factor stays a rational so retiming arithmetic is exact: no
    float ever enters a timestamp. Non-positive or unparseable input
    raises :class:`ValueError`.
    """
    try:
        factor = Fraction(str(text).strip())
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"invalid scale factor: {text!r}") from exc
    if factor <= 0:
        raise ValueError(f"the scale factor must be positive: {text!r}")
    return factor


def fps_conversion_factor(source_fps: str, target_fps: str) -> Fraction:
    """Exact scale factor converting timings from one framerate to another.

    Fps values are exact decimals (``"23.976"`` means 23.976 itself),
    so the factor is the exact ratio of the two rates.
    """
    return parse_scale_factor(target_fps) / parse_scale_factor(source_fps)


def _retimed_ms(ms: int, shift_ms: int, scale: Optional[Fraction]) -> int:
    """One retimed timestamp: scaled half-up, then shifted, clamped at zero."""
    if scale is not None:
        ms = (2 * ms * scale.numerator + scale.denominator) // (2 * scale.denominator)
    return max(0, ms + shift_ms)


@dataclass
class SubtitleItem:
    index: int
    start_ms: int
    end_ms: int
    text: str
    style: str = "Default"
    extra: str = ""

    def get_srt_time(self) -> str:
        return f"{ms_to_srt_time(self.start_ms)} --> {ms_to_srt_time(self.end_ms)}"

    def get_vtt_time(self) -> str:
        return f"{ms_to_vtt_time(self.start_ms)} --> {ms_to_vtt_time(self.end_ms)}"


@dataclass
class ProcessingStats:
    total_lines: int = 0
    deleted_lines: int = 0
    processed_items_count: int = 0
    elapsed_time: float = 0.0
    # Cues the translation engine could not translate (retaining original source text)
    translation_failures: int = 0
    # Cues the parser could not consume (invalid timestamp, malformed event)
    parse_issues: int = 0


@dataclass
class ProcessingResult:
    stats: ProcessingStats
    original_items: List[SubtitleItem] = field(default_factory=list)
    processed_items: List[SubtitleItem] = field(default_factory=list)
    output_content: str = ""
    analytics: Optional[SubtitleAnalytics] = None
    qa_report: Optional[QAReport] = None
    translation_metrics: Optional[TranslationMetrics] = None
    #: ``True`` only when a complete, usable output was produced (L2), so
    #: history never records a failed run as successful.
    success: bool = True
    #: Structural problems found while parsing (skipped/repaired blocks).
    parse_issues: List[ParseIssue] = field(default_factory=list)


@dataclass
class _CueTranslation:
    """Complete, self-contained outcome of translating one cue.

    Workers return this instead of mutating shared lists, which is what makes
    metric attribution independent of thread scheduling (deep-audit H2).
    """

    position: int
    item: SubtitleItem
    metrics: Optional[TranslationMetrics]
    failed: bool
    error_type: Optional[str]
    fallback_error_type: Optional[str]
    providers_used: List[str]
    cancelled: bool = False


class SubtitleService:
    """Core subtitle processing engine for SRT, VTT, ASS, SSA, and TXT formats."""

    #: Two tiers (H1): whole-line ``fullmatch`` removes a bare "www.city.com"
    #: but not "I went to..."; credit phrases allow a short lead-in.
    WHOLE_LINE_SPAM_PATTERNS = [
        # Attribution / credit lines.
        r"(?i)^[\[\(]?\s*subtitled?\s+by\b.*",
        r"(?i)^[\[\(]?\s*subtitulad[oa]s?\s+(?:por|de)\b.*",
        r"(?i)^[\[\(]?\s*subt[ií]tulos\s+(?:por|de|sincronizad[oa]s?\s+por)\b.*",
        r"(?i)^[\[\(]?\s*traducci[oó]n\s+(?:de|por)\b.*",
        r"(?i)^[\[\(]?\s*ripped\s+by\b.*",
        r"(?i)^[\[\(]?\s*encoded\s+by\b.*",
        r"(?i)^[\[\(]?\s*sync(?:ed|hronized|hronizado|hronizad[oa]s?)\s+by\b.*",
        r"(?i)^[\[\(]?\s*(?:downloaded|descargad[oa]o?)\s+from\b.*",
        r"(?i)^[\[\(]?\s*descargad[oa]s?\s+de\b.*",
        r"(?i)^[\[\(]?\s*release\s*:\s*\S+.*",
        r"(?i)^[\[\(]?\s*uploads?\s+(?:by|from)\b.*",
        r"(?i)^[\[\(]?\s*subtitled?\s+by\s*:.*",
        # Bare links: the line is nothing but the link.
        r"(?i)^https?://\S+$",
        r"(?i)^www\.[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}$",
        r"(?i)^t\.me/[a-zA-Z0-9_\-]+$",
        r"(?i)^joinchat/[a-zA-Z0-9_\-]+$",
        r"(?i)^telegram:?\s*@\w+$",
        # Bare release-site tags, e.g. a cue that is only "YTS.MX".
        r"(?i)^(?:yts|rarbg|yify|opensubtitles|addic7ed|subscene)"
        r"[\w.\-]*(?:\.(?:com|org|net|mx|to|ru|me|io|ly))?$",
        # Music / sound placeholders (descriptions, not lyrics).
        r"[-~]?♪\s*(?:[^\n♪♫]*\b(?:music|música|soundtrack|theme|song)\b[^\n♪♫]*)?♪[-~]?",
        r"^♪+$",
        r"^♫+$",
        # Site taglines.
        r"(?i)^we\s*compress\s*knowledge\s*for\s*you!?$",
    ]

    #: Bracketed music tokens are spam anywhere in the line, not only as the
    #: whole line: this is the Blood engine's semantics (decision 2026-12-29).
    BRACKET_MUSIC_PATTERNS = [
        r"(?i)\[[^\]]*music[^\]]*\]",
        r"(?i)\([^\)]*music[^\)]*\)",
    ]

    #: Promotional spam needs the call to action at line start: "Visit us at
    #: www.site.org" is removed, "I visited https://..." is kept.
    PROMOTIONAL_VERBS = (
        r"visit|download|watch|stream|get|grab|click|support|rate|join|"
        r"order|follow|subscribe|suscrib"
    )
    #: Something that identifies *where* the content comes from.
    SOURCE_REFERENCE = (
        r"https?://\S+|www\.[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}|"
        r"t\.me/\S+|telegram|\b(?:yts|rarbg|yify|opensubtitles|addic7ed|"
        r"subscene)\b"
    )
    PROMOTIONAL_PATTERNS = [
        rf"(?i)^(?:please\s+|por\s+favor\s+)?(?:{PROMOTIONAL_VERBS})\b.*"
        rf"(?:{SOURCE_REFERENCE}).*",
        rf"(?i)^(?:please\s+)?(?:available|descarga(?:r|lo)?|disponible)\b"
        rf".*(?:{SOURCE_REFERENCE}).*",
        r"(?i)^(?:watch|stream)\s+(?:this|online|now|free)\b.*\b(?:free|online|hd|movie|film|episode|season)\b.*",
        r"(?i)^full\s+(?:movie|episode|season)\s+(?:available|watch|download|here|at|stream)\b.*",
    ]

    #: Explicit advertising with no link at all.
    ADVERTISEMENT_PATTERNS = [
        r"(?i)^(?:your|our)\s+(?:free\s+)?(?:subtitles?|subs)\s+"
        r"(?:are\s+)?(?:available|provided|offered)\b.*",
        r"(?i)^donate\s+(?:to\s+)?(?:our|this)\s+project\b.*",
        r"(?i)^support\s+(?:our|this)\s+(?:channel|project|subs)\b.*",
        r"(?i)^rate\s+(?:this|our)\s+(?:movie|film|episode|video)\b.*",
    ]

    def __init__(
        self,
        translation_service: Optional[TranslationService] = None,
        batch_size: int = 50,
        qa_rules: Optional[QARules] = None,
    ) -> None:
        self.translation_service = translation_service or TranslationService()
        self.batch_size = batch_size
        self.qa_service = SubtitleQA(qa_rules)
        self.analytics_service = SubtitleAnalyticsService(qa_rules)
        self.last_engine_used: bool = False
        self.last_tools_used: bool = False
        self.last_translation_metrics: Optional[TranslationMetrics] = None
        self.last_polish_report: Optional[translation_polish.PolishReport] = None
        self._last_translation_started_at: Optional[float] = None
        self.last_translation_failures = 0
        self.spam_patterns = [re.compile(p) for p in self.WHOLE_LINE_SPAM_PATTERNS]
        self.bracket_music_patterns = [
            re.compile(p) for p in self.BRACKET_MUSIC_PATTERNS
        ]
        self.promotional_patterns = [re.compile(p) for p in self.PROMOTIONAL_PATTERNS]
        self.advertisement_patterns = [
            re.compile(p) for p in self.ADVERTISEMENT_PATTERNS
        ]
        #: Cache keyed by pattern content: ``spam_patterns`` is public and
        #: may be replaced, so the compiled matcher tracks the exact
        #: patterns (source and flags) it was built from.
        self._spam_matcher: Optional[Tuple[Tuple[Tuple[str, int], ...], re.Pattern]] = (
            None
        )
        #: Structural problems found by the last parse. Never silently empty.
        self.last_parse_issues: List[ParseIssue] = []
        #: Style definitions recovered by the last ASS parse, so a round trip
        #: can preserve them instead of emitting undefined style references.
        self._last_ass_styles: dict = {}
        cpu_threads = os.cpu_count() or 4
        self.max_workers = max(1, round(cpu_threads * 0.8))

    def detect_format(self, content: str, file_path: Optional[str] = None) -> str:
        if file_path:
            ext = os.path.splitext(file_path)[1].lower()
            if ext in [".srt", ".vtt", ".ass", ".ssa", ".txt"]:
                return "ass" if ext in [".ass", ".ssa"] else ext.lstrip(".")

        stripped = (content or "").lstrip("\ufeff").strip()
        if stripped.startswith("WEBVTT"):
            return "vtt"
        if "[Script Info]" in content or "[Events]" in content:
            return "ass"
        if "\n00:" in content or "\n1\n00:" in content or " --> " in content:
            return "srt"
        return "txt"

    def parse_subtitles(
        self, content: str, file_format: str = "srt"
    ) -> List[SubtitleItem]:
        content = (content or "").lstrip("\ufeff")
        format_lower = file_format.lower()
        self.last_parse_issues = []
        self._last_ass_styles = {}
        if format_lower == "vtt":
            items = self._parse_vtt(content)
        elif format_lower in ["ass", "ssa"]:
            items = self._parse_ass(content)
        elif format_lower == "txt":
            items = self._parse_txt(content)
        else:
            items = self._parse_srt(content)
        if not items and not self.last_parse_issues and content.strip():
            # A file with text but no readable cue is not an empty success:
            # record it, unless the container is valid (WebVTT/ASS), just empty.
            stripped = content.strip()
            looks_structured = (
                format_lower == "vtt" and stripped.startswith("WEBVTT")
            ) or (
                format_lower in ("ass", "ssa")
                and ("[Events]" in content or "[Script Info]" in content)
            )
            if not looks_structured:
                first_line = next(
                    (line.strip() for line in content.splitlines() if line.strip()),
                    "",
                )
                self._add_issue(
                    "no_cues_found",
                    "no subtitle cues could be read from the file",
                    1,
                    first_line,
                )
        return items

    def _add_issue(
        self, kind: str, reason: str, line: Optional[int] = None, snippet: str = ""
    ) -> None:
        """Record a block that could not be used, so nothing is lost silently."""
        self.last_parse_issues.append(
            ParseIssue(
                kind=kind,
                reason=reason,
                line=line,
                snippet=snippet[:120],
            )
        )

    def _safe_timestamps(
        self,
        start_raw: str,
        end_raw: str,
        line: Optional[int] = None,
        snippet: str = "",
    ) -> Optional[Tuple[int, int]]:
        """Parse a cue's timestamps, reporting instead of guessing."""
        try:
            start_ms = parse_timestamp_to_ms(start_raw)
            end_ms = parse_timestamp_to_ms(end_raw)
        except ValueError as exc:
            self._add_issue(
                "invalid_timestamp", str(exc), line, f"{start_raw} --> {end_raw}"
            )
            return None
        if end_ms < start_ms:
            self._add_issue(
                "reversed_timing",
                f"the end ({end_ms} ms) precedes the start ({start_ms} ms)",
                line,
                f"{start_raw} --> {end_raw}",
            )
            return None
        return start_ms, end_ms

    def _parse_srt(self, content: str) -> List[SubtitleItem]:
        """Parse SRT by walking lines, not by splitting on blank lines.

        Splitting on blank lines silently truncated any cue that contained an
        internal blank line and then discarded the remainder as an orphan
        block. Here a cue starts at its timestamp line and runs until the next
        timestamp line, so multi-paragraph cues survive intact.
        """
        items: List[SubtitleItem] = []
        lines = (content or "").splitlines()
        # Hours are unbounded for >99h media (L5); this is the shared grammar
        # regex QA uses (D4), called directly to save one frame per line (A6).
        search_timing = _SRT_TIMING_RE.search

        index = 0
        position = 0
        total = len(lines)
        first_timing_line = None
        while position < total:
            match = search_timing(lines[position])
            if match is None:
                position += 1
                continue
            if first_timing_line is None:
                first_timing_line = position
            start_line = position
            timings = self._safe_timestamps(
                match.group(1), match.group(2), start_line + 1, lines[start_line]
            )
            position += 1
            text_lines: List[str] = []
            while position < total and search_timing(lines[position]) is None:
                candidate = lines[position]
                # A bare number immediately followed by the next cue's timecode
                # is that cue's index, not dialogue. Stop before it.
                if candidate.strip().isdigit():
                    lookahead = position + 1
                    while lookahead < total and not lines[lookahead].strip():
                        lookahead += 1
                    if lookahead < total and search_timing(lines[lookahead]):
                        break
                text_lines.append(candidate)
                position += 1
            if timings is None:
                # Already recorded by ``_safe_timestamps``; do not double-count.
                continue
            start_ms, end_ms = timings
            text = "\n".join(text_lines).strip("\n")
            if not text.strip():
                self._add_issue(
                    "empty_cue",
                    "the cue contains no text",
                    start_line + 1,
                    lines[start_line],
                )
                continue
            index += 1
            items.append(
                SubtitleItem(index=index, start_ms=start_ms, end_ms=end_ms, text=text)
            )

        # Text before the first timecode belongs to no cue: report it instead of
        # dropping it silently (a bare cue number is not lost content).
        if first_timing_line is not None and first_timing_line > 0:
            for offset in range(first_timing_line):
                candidate = lines[offset].strip()
                if candidate and not candidate.isdigit():
                    self._add_issue(
                        "unattached_text",
                        "text precedes the first timecode",
                        offset + 1,
                        lines[offset],
                    )
        return items

    def _parse_vtt(self, content: str) -> List[SubtitleItem]:
        lines = (content or "").splitlines()
        items: List[SubtitleItem] = []
        ts_regex = _VTT_TIMING_RE

        curr_idx = 1
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if not line:
                i += 1
                continue
            # D3: NOTE/STYLE/REGION run until the next blank line; skipping only
            # the header turned a NOTE timecode into a phantom cue.
            if (
                line == "NOTE"
                or line.startswith(("NOTE ", "NOTE\t"))
                or line == "STYLE"
                or line.startswith(("STYLE ", "STYLE\t"))
                or line == "REGION"
                or line.startswith(("REGION ", "REGION\t"))
            ):
                i += 1
                while i < len(lines) and lines[i].strip():
                    i += 1
                continue

            if (
                line == "WEBVTT"
                or line.startswith("WEBVTT ")
                or line.startswith("WEBVTT\t")
            ):
                i += 1  # header line only; the file body is still cues
                continue

            match = ts_regex.search(line)
            extra = ""
            if not match and i + 1 < len(lines):
                match = ts_regex.search(lines[i + 1].strip())
                if match:
                    line = lines[i + 1].strip()
                    i += 1

            if match:
                time_line_full = line
                timing_line = i
                after_match = time_line_full[match.end() :].strip()
                if after_match:
                    extra = after_match

                text_lines = []
                i += 1
                while i < len(lines) and lines[i].strip():
                    if ts_regex.search(lines[i]):
                        break
                    text_lines.append(lines[i].strip())
                    i += 1

                timings = self._safe_timestamps(
                    match.group(1), match.group(2), timing_line + 1, time_line_full
                )
                text = "\n".join(text_lines)
                if timings is None:
                    # Already recorded by ``_safe_timestamps``; do not double-count.
                    continue
                start_ms, end_ms = timings
                if not text.strip():
                    self._add_issue(
                        "empty_cue",
                        "cue has no text",
                        timing_line + 1,
                        time_line_full,
                    )
                    continue
                items.append(
                    SubtitleItem(
                        index=curr_idx,
                        start_ms=start_ms,
                        end_ms=end_ms,
                        text=text,
                        extra=extra,
                    )
                )
                curr_idx += 1
            else:
                i += 1
        return items

    def _parse_ass(self, content: str) -> List[SubtitleItem]:
        items: List[SubtitleItem] = []
        # One case-insensitive regex decides both "is this dialogue" and "what
        # are its fields"; the old case-sensitive guard dropped "dialogue:".
        dialogue_regex = _ASS_DIALOGUE_RE
        self._last_ass_styles = ass_utils.parse_style_definitions(content)
        curr_idx = 1
        for number, line in enumerate((content or "").splitlines(), start=1):
            line_str = line.strip()
            if not line_str:
                continue
            lowered = line_str.lower()
            if lowered.startswith("comment:") or lowered.startswith("picture:"):
                continue
            if not lowered.startswith("dialogue:"):
                continue

            match = dialogue_regex.match(line_str)
            if not match:
                self._add_issue(
                    "malformed_dialogue",
                    "Dialogue line with an incorrect number of fields",
                    number,
                    line_str,
                )
                continue
            start_str, end_str, style = (
                match.group(1).strip(),
                match.group(2).strip(),
                match.group(3).strip(),
            )
            raw_text = match.group(9)
            timings = self._safe_timestamps(start_str, end_str, number, line_str)
            if timings is None:
                continue
            start_ms, end_ms = timings
            if style and not ass_utils.is_safe_style_name(style):
                self._add_issue(
                    "unsafe_style_name",
                    f"style name {style!r} is not usable",
                    number,
                    line_str,
                )
                style = ass_utils.DEFAULT_STYLE_NAME
            # \{ and \} are the format's own escapes (to_ass_text emits
            # them), so parse must undo them or a round trip drifts.
            text = (
                raw_text.replace(r"\N", "\n")
                .replace(r"\n", "\n")
                .replace(r"\{", "{")
                .replace(r"\}", "}")
            )
            if not text.strip():
                self._add_issue(
                    "empty_cue", "the event contains no text", number, line_str
                )
                continue
            items.append(
                SubtitleItem(
                    index=curr_idx,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    text=text,
                    style=style or ass_utils.DEFAULT_STYLE_NAME,
                )
            )
            curr_idx += 1
        return items

    def _parse_txt(self, content: str) -> List[SubtitleItem]:
        items: List[SubtitleItem] = []
        curr_ms = 0
        curr_idx = 1
        for line in content.splitlines():
            text = line.strip()
            if not text:
                continue
            duration = max(2000, len(text) * 60)
            items.append(
                SubtitleItem(
                    index=curr_idx,
                    start_ms=curr_ms,
                    end_ms=curr_ms + duration,
                    text=text,
                )
            )
            curr_ms += duration + 500
            curr_idx += 1
        return items

    def analyze_subtitles(
        self,
        items: List[SubtitleItem],
        *,
        file_format: Optional[str] = None,
        source_content: Optional[str] = None,
        processing_time_seconds: float = 0.0,
        lines_removed: int = 0,
        translation_failures: int = 0,
        reference_items: Optional[List[SubtitleItem]] = None,
    ) -> Tuple[SubtitleAnalytics, QAReport]:
        """Return reusable analytics and deterministic QA for already-parsed cues."""
        report = self.qa_service.validate(
            items, file_format, source_content, reference_items
        )
        analytics = self.analytics_service.analyze(
            items,
            file_format=file_format,
            source_content=source_content,
            processing_time_seconds=processing_time_seconds,
            lines_removed=lines_removed,
            translation_failures=translation_failures,
            qa_report=report,
        )
        return analytics, report

    def qa_subtitles(
        self,
        items: List[SubtitleItem],
        *,
        file_format: Optional[str] = None,
        source_content: Optional[str] = None,
        reference_items: Optional[List[SubtitleItem]] = None,
    ) -> QAReport:
        """Run only QA on parsed cues, independently of analytics and presentation."""
        return self.qa_service.validate(
            items, file_format, source_content, reference_items
        )

    def qa_file(self, file_path: str) -> QAReport:
        """Read and parse one subtitle file, returning its standalone QA report."""
        content = read_subtitle_file(file_path)
        file_format = self.detect_format(content, file_path)
        items = self.parse_subtitles(content, file_format)
        return self.qa_subtitles(items, file_format=file_format, source_content=content)

    def analyze_file(self, file_path: str) -> Tuple[SubtitleAnalytics, QAReport]:
        """Read, detect, and parse a subtitle file once before returning analytics and QA."""
        content = read_subtitle_file(file_path)
        file_format = self.detect_format(content, file_path)
        items = self.parse_subtitles(content, file_format)
        return self.analyze_subtitles(
            items, file_format=file_format, source_content=content
        )

    def _whole_line_spam_matcher(self) -> re.Pattern:
        """Whole-line spam alternation, rebuilt when ``spam_patterns`` changes."""
        # The key is the pattern content, not the count: a same-length
        # replacement of the list must not inherit the old matcher.
        key = tuple((pattern.pattern, pattern.flags) for pattern in self.spam_patterns)
        cached = self._spam_matcher
        if cached is not None and cached[0] == key:
            return cached[1]
        matcher = _combine_patterns(self.spam_patterns)
        self._spam_matcher = (key, matcher)
        return matcher

    def is_spam_line(self, line: str) -> bool:
        """Classify one subtitle line as spam.

        A line is removed only when the whole line is spam, when it carries a
        bracketed music token anywhere, or when it opens with a call to action
        and names a source. The whole-line group runs as one compiled
        alternation (M-4); the other groups keep per-pattern ``search`` loops,
        measured faster than one alternation.
        """
        stripped = (line or "").strip()
        if not stripped:
            return False
        if self._whole_line_spam_matcher().fullmatch(stripped):
            return True
        if any(p.search(stripped) for p in self.bracket_music_patterns):
            return True
        if any(pattern.search(stripped) for pattern in self.promotional_patterns):
            return True
        if any(pattern.search(stripped) for pattern in self.advertisement_patterns):
            return True
        return False

    def retime_subtitles(
        self,
        items: List[SubtitleItem],
        shift_ms: int = 0,
        scale: Optional[Fraction] = None,
    ) -> List[SubtitleItem]:
        """Shift and/or scale every cue time; text, style and order are kept.

        Scaling applies first, in exact rational arithmetic rounded
        half-up to whole milliseconds, and the shift is expressed in
        the scaled timeline. No cue is dropped and no time goes
        negative: a cue shifted before zero starts at 0, the same
        clamp the renderers apply, and a positive duration the
        transform collapses keeps 1 ms, the smallest duration QA
        accepts as valid.
        """
        if scale is not None and scale <= 0:
            raise ValueError("the scale factor must be positive")
        self.last_tools_used = False
        pairs = run_retime_cues(
            [(item.start_ms, item.end_ms) for item in items], shift_ms, scale
        )
        if pairs is not None:
            self.last_tools_used = True
            return [
                SubtitleItem(
                    index=item.index,
                    start_ms=start,
                    end_ms=end,
                    text=item.text,
                    style=item.style,
                    extra=item.extra,
                )
                for item, (start, end) in zip(items, pairs, strict=True)
            ]
        retimed: List[SubtitleItem] = []
        for item in items:
            start = _retimed_ms(item.start_ms, shift_ms, scale)
            end = _retimed_ms(item.end_ms, shift_ms, scale)
            if item.end_ms > item.start_ms and end <= start:
                end = start + 1
            retimed.append(
                SubtitleItem(
                    index=item.index,
                    start_ms=start,
                    end_ms=end,
                    text=item.text,
                    style=item.style,
                    extra=item.extra,
                )
            )
        return retimed

    def clean_subtitles(
        self, items: List[SubtitleItem]
    ) -> Tuple[List[SubtitleItem], int, int]:
        cleaned_items: List[SubtitleItem] = []
        total_lines = 0
        deleted_lines = 0

        for item in items:
            lines = item.text.split("\n")
            kept_lines = []
            for line in lines:
                total_lines += 1
                if not line.strip():
                    continue
                if self.is_spam_line(line):
                    deleted_lines += 1
                    logger.debug("Spam line removed: %s", line.strip()[:80])
                    continue
                kept_lines.append(line.strip())

            if kept_lines:
                item_cleaned = SubtitleItem(
                    index=len(cleaned_items) + 1,
                    start_ms=item.start_ms,
                    end_ms=item.end_ms,
                    text="\n".join(kept_lines),
                    style=item.style,
                    extra=item.extra,
                )
                cleaned_items.append(item_cleaned)
            elif item.text.strip():
                logger.debug(
                    "Cue %s removed entirely (all its lines were spam)",
                    item.index,
                )

        return cleaned_items, total_lines, deleted_lines

    def translate_subtitles(
        self,
        items: List[SubtitleItem],
        target_language: str,
        source_language: str = "auto",
        engine: str = "marian",
        parallel: bool = True,
        progress_callback: Optional[Callable[[str, object], None]] = None,
        cancel_event: Optional["threading.Event"] = None,
    ) -> List[SubtitleItem]:
        """Translate cues, preserving order and per-cue metric attribution.

        Concurrency contract (H2): each worker returns a complete
        :class:`_CueTranslation` record and the coordinator rebuilds the order,
        so metrics cannot depend on thread completion order. Cancellation (H3)
        is cooperative: no new cue starts, the pool shuts down cleanly and
        :class:`SubtitleCancelledError` replaces any partial result.
        """
        total_items = len(items)
        self._last_translation_started_at = time.perf_counter()
        self.last_translation_failures = 0
        self.last_translation_metrics = None
        self.last_polish_report = None
        if total_items == 0:
            self.last_translation_metrics = TranslationMetrics.aggregate(
                [],
                source_language=source_language,
                target_language=target_language,
                number_of_cues=0,
                characters_input=0,
                characters_output=0,
                words_input=0,
                words_output=0,
                duration_ms=0,
                success=True,
                requested_provider=engine,
            )
            return []

        def cancelled() -> bool:
            return cancel_event is not None and cancel_event.is_set()

        if cancelled():
            raise SubtitleCancelledError("translation cancelled")

        def translate_single_item(idx: int, item: SubtitleItem) -> "_CueTranslation":
            original_text = item.text.strip()
            if not original_text:
                return _CueTranslation(
                    position=idx,
                    item=item,
                    metrics=None,
                    failed=False,
                    error_type=None,
                    fallback_error_type=None,
                    providers_used=[],
                )
            if cancelled():
                return _CueTranslation(
                    position=idx,
                    item=item,
                    metrics=None,
                    failed=False,
                    error_type=None,
                    fallback_error_type=None,
                    providers_used=[],
                    cancelled=True,
                )

            try:
                if hasattr(self.translation_service, "clear_last_result"):
                    self.translation_service.clear_last_result()
                translated_text = self.translation_service.translate_text(
                    text=original_text,
                    target_language=target_language,
                    source_language=source_language,
                    engine=engine,
                )
                last_result = getattr(self.translation_service, "last_result", None)
                engine_error = getattr(self.translation_service, "last_error", None)
                if last_result is not None:
                    metric = last_result.metrics
                else:
                    metric = TranslationMetrics.for_text(
                        provider=engine,
                        model=None,
                        source_language=source_language,
                        target_language=target_language,
                        source_text=original_text,
                        translated_text=translated_text,
                        duration_ms=0,
                        success=engine_error is None,
                        error_type="unknown" if engine_error else None,
                        requested_provider=engine,
                        providers_used=[engine],
                        error_message="unknown" if engine_error else None,
                    )
                if engine_error:
                    # Mutate only this thread's own object; no shared lookup.
                    metric.success = False
                    if not metric.error_type:
                        metric.error_type = "unknown"
                    logger.warning(
                        "Provider '%s' could not translate cue %s: error_type=%s",
                        engine,
                        item.index,
                        metric.error_type,
                    )
                new_item = SubtitleItem(
                    index=item.index,
                    start_ms=item.start_ms,
                    end_ms=item.end_ms,
                    text=translated_text,
                    style=item.style,
                    extra=item.extra,
                )
                return _CueTranslation(
                    position=idx,
                    item=new_item,
                    metrics=metric,
                    failed=bool(engine_error),
                    error_type=metric.error_type if engine_error else None,
                    fallback_error_type=metric.fallback_error_type,
                    providers_used=list(metric.providers_used or [metric.provider]),
                )
            except SubtitleCancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Exception while translating cue %s with provider '%s' (%s)",
                    item.index,
                    engine,
                    type(exc).__name__,
                )
                return _CueTranslation(
                    position=idx,
                    item=item,
                    metrics=TranslationMetrics.for_text(
                        provider=engine,
                        model=None,
                        source_language=source_language,
                        target_language=target_language,
                        source_text=original_text,
                        translated_text=original_text,
                        duration_ms=0,
                        success=False,
                        error_type="unknown",
                        requested_provider=engine,
                        providers_used=[engine],
                        error_message=None,
                    ),
                    failed=True,
                    error_type="unknown",
                    fallback_error_type=None,
                    providers_used=[engine],
                )

        records: List[Optional[_CueTranslation]] = [None] * total_items
        completed = 0
        cancelled_early = False

        supports_groups = getattr(self.translation_service, "supports_groups", None)
        if supports_groups is not None and supports_groups(engine):
            records, cancelled_early = self._translate_records_grouped(
                items,
                target_language=target_language,
                source_language=source_language,
                engine=engine,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
        elif parallel:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=self.max_workers
            ) as executor:
                future_to_idx = {}
                for i, item in enumerate(items):
                    if cancelled():
                        cancelled_early = True
                        break
                    future_to_idx[executor.submit(translate_single_item, i, item)] = i
                for future in concurrent.futures.as_completed(future_to_idx):
                    try:
                        record = future.result()
                    except concurrent.futures.CancelledError:
                        cancelled_early = True
                        break
                    records[record.position] = record
                    completed += 1
                    if progress_callback:
                        progress_callback("step_translating", (completed, total_items))
                    if cancelled():
                        cancelled_early = True
                        for f in future_to_idx:
                            f.cancel()
                        break
        else:
            for i, item in enumerate(items):
                if cancelled():
                    cancelled_early = True
                    break
                record = translate_single_item(i, item)
                records[record.position] = record
                completed += 1
                if progress_callback:
                    progress_callback("step_translating", (completed, total_items))

        if cancelled_early or any(
            record is not None and record.cancelled for record in records
        ):
            # Leave no partial state: the next job must not read a half-finished result.
            self.last_translation_failures = 0
            self.last_translation_metrics = None
            raise SubtitleCancelledError("translation cancelled")

        # Deterministic reconstruction: input order, never completion order.
        ordered: List[_CueTranslation] = [r for r in records if r is not None]
        polish_report = self._polish_records(
            ordered,
            items,
            source_language=source_language,
            target_language=target_language,
            engine=engine,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
        )
        translation_metrics = [r.metrics for r in ordered if r.metrics is not None]
        failed_records = [r for r in ordered if r.failed]

        self.last_translation_failures = len(failed_records)
        providers_used = list(
            dict.fromkeys(
                provider for record in ordered for provider in record.providers_used
            )
        )
        # One strip per cue (A5); counters accumulate in a single loop.
        input_texts = [text for text in (item.text.strip() for item in items) if text]
        output_texts = [
            text for text in (record.item.text.strip() for record in ordered) if text
        ]
        characters_input = words_input = 0
        for text in input_texts:
            characters_input += len(text)
            words_input += len(text.split())
        characters_output = words_output = 0
        for text in output_texts:
            characters_output += len(text)
            words_output += len(text.split())
        failed = bool(failed_records)
        self.last_translation_metrics = TranslationMetrics.aggregate(
            translation_metrics,
            source_language=source_language,
            target_language=target_language,
            number_of_cues=len(input_texts),
            characters_input=characters_input,
            characters_output=characters_output,
            words_input=words_input,
            words_output=words_output,
            duration_ms=(
                int((time.perf_counter() - self._last_translation_started_at) * 1000)
                if self._last_translation_started_at is not None
                else None
            ),
            success=not failed,
            requested_provider=engine,
            providers_used=providers_used,
            # Deterministic: the first failure in *cue* order, not completion order.
            error_type=failed_records[0].error_type if failed_records else None,
            error_message=None,
            fallback_error_type=next(
                (
                    record.fallback_error_type
                    for record in ordered
                    if record.fallback_error_type
                ),
                None,
            ),
        )
        if polish_report is not None:
            aggregate = self.last_translation_metrics
            aggregate.polish_applied = polish_report.status == "applied"
            aggregate.polish_model = polish_report.model
            aggregate.polish_backend = polish_report.backend
            aggregate.polish_cues = polish_report.polished_cues
            aggregate.polish_notice = polish_report.notice
        if failed_records:
            logger.warning(
                "Incomplete translation: %s of %s cues keep the original text (error_type=%s)",
                self.last_translation_failures,
                total_items,
                failed_records[0].error_type or "unknown",
            )

        return [record.item for record in ordered]

    def _polish_records(
        self,
        ordered: List["_CueTranslation"],
        items: List[SubtitleItem],
        *,
        source_language: str,
        target_language: str,
        engine: str,
        progress_callback: Optional[Callable[[str, object], None]],
        cancel_event: Optional["threading.Event"],
    ) -> Optional[translation_polish.PolishReport]:
        """Run the optional Qwen polish layer over the translated records.

        Returns the layer's report, or None when the layer is not active.
        The layer's own failures never raise: they are declared in the
        report and the Marian texts stay. Only caller cancellation
        propagates, as SubtitleCancelledError, per the caller contract.
        """
        config_service = getattr(self.translation_service, "config_service", None)
        if config_service is None:
            return None
        try:
            enabled = bool(config_service.get("polish_enabled", False))
        except Exception:  # noqa: BLE001
            enabled = False
        if not enabled:
            return None
        eligible = [
            record
            for record in ordered
            if not record.failed and record.item.text.strip()
        ]
        if engine.casefold() != "marian":
            if not eligible:
                return None
            self.last_polish_report = translation_polish.PolishReport(
                status="skipped",
                total_cues=len(eligible),
                notice=(
                    "Register polish is only available over the local Marian "
                    "route; the selected provider's output was kept unpolished."
                ),
            )
            return self.last_polish_report
        if not eligible:
            return None
        sources = [items[record.position].text.strip() for record in eligible]
        drafts = [record.item.text for record in eligible]
        service = translation_polish.QwenPolishService(config_service)
        try:
            polished, report = service.polish(
                sources,
                drafts,
                source_language,
                target_language,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
        except translation_polish.PolishCancelledError:
            raise SubtitleCancelledError("translation cancelled") from None
        for record, text in zip(eligible, polished, strict=True):
            if text != record.item.text:
                record.item = SubtitleItem(
                    index=record.item.index,
                    start_ms=record.item.start_ms,
                    end_ms=record.item.end_ms,
                    text=text,
                    style=record.item.style,
                    extra=record.item.extra,
                )
        self.last_polish_report = report
        return report

    # Cues per batch call on the group path: bounds the cancellation
    # latency while staying far above sentence-unit scale.
    _GROUP_CHUNK = 64

    def _translate_records_grouped(
        self,
        items: List[SubtitleItem],
        *,
        target_language: str,
        source_language: str,
        engine: str,
        progress_callback: Optional[Callable[[str, object], None]],
        cancel_event: Optional["threading.Event"],
    ) -> tuple[List[Optional["_CueTranslation"]], bool]:
        """Group path: a group-capable provider translates the file in chunks.

        Records keep the per-cue shape of the per-cue path (one metric per
        cue, failures keep the original text), so the shared aggregation
        tail of :meth:`translate_subtitles` applies unchanged.
        """
        records: List[Optional[_CueTranslation]] = [None] * len(items)
        positions: List[int] = []
        for index, item in enumerate(items):
            if item.text.strip():
                positions.append(index)
            else:
                records[index] = _CueTranslation(
                    position=index,
                    item=item,
                    metrics=None,
                    failed=False,
                    error_type=None,
                    fallback_error_type=None,
                    providers_used=[],
                )
        completed = 0
        cancelled_early = False
        for start in range(0, len(positions), self._GROUP_CHUNK):
            if cancel_event is not None and cancel_event.is_set():
                cancelled_early = True
                break
            chunk = positions[start : start + self._GROUP_CHUNK]
            texts = [items[index].text.strip() for index in chunk]
            results = self.translation_service.translate_batch(
                texts,
                target_language=target_language,
                source_language=source_language,
                provider=engine,
                progress_callback=progress_callback,
            )
            for position, result in zip(chunk, results, strict=True):
                metric = result.metrics
                failed = not metric.success
                source_item = items[position]
                records[position] = _CueTranslation(
                    position=position,
                    item=SubtitleItem(
                        index=source_item.index,
                        start_ms=source_item.start_ms,
                        end_ms=source_item.end_ms,
                        text=result.text,
                        style=source_item.style,
                        extra=source_item.extra,
                    ),
                    metrics=metric,
                    failed=failed,
                    error_type=metric.error_type if failed else None,
                    fallback_error_type=metric.fallback_error_type,
                    providers_used=list(metric.providers_used or [metric.provider]),
                )
            completed += len(chunk)
            if progress_callback:
                progress_callback("step_translating", (completed, len(positions)))
        return records, cancelled_early

    def format_output(
        self,
        items: List[SubtitleItem],
        target_format: str = "srt",
        *,
        ass_styles: Optional[dict] = None,
    ) -> str:
        """Render cues in one of the supported formats.

        ``ass_styles`` optionally supplies style name -> definition body for
        ``ass``/``ssa`` output; it defaults to the definitions recovered by the
        last ASS parse. SRT/VTT/TXT ignore it.
        """
        fmt = target_format.lower().lstrip(".")
        if fmt == "vtt":
            return self._format_vtt(items)
        if fmt in ["ass", "ssa"]:
            return self._format_ass(items, styles=ass_styles)
        if fmt == "txt":
            return self._format_txt(items)
        return self._format_srt(items)

    def _format_srt(self, items: List[SubtitleItem]) -> str:
        blocks = []
        for idx, item in enumerate(items, 1):
            blocks.append(f"{idx}\n{item.get_srt_time()}\n{item.text}\n")
        return "\n".join(blocks).strip() + "\n"

    def _format_vtt(self, items: List[SubtitleItem]) -> str:
        """Render WebVTT.

        ``SubtitleItem.extra`` carries the cue settings that followed the
        timestamp (``line:80% align:middle``). WebVTT can express them, so they
        are preserved here; SRT has no field for them and dropping them is an
        expected, documented loss, not a silent corruption.
        """
        lines = ["WEBVTT\n"]
        for idx, item in enumerate(items, 1):
            cue_line = item.get_vtt_time()
            if item.extra:
                cue_line += f" {item.extra}"
            lines.append(f"{idx}\n{cue_line}\n{item.text}\n")
        return "\n".join(lines).strip() + "\n"

    def _format_ass(
        self, items: List[SubtitleItem], styles: Optional[dict] = None
    ) -> str:
        """Render ASS using the shared rendering contract.

        Text goes through :func:`ass_utils.to_ass_text`, the exact same
        transformation the burn-in path uses, so exporting to ``.ass`` and
        burning into a video can never disagree about the same cue. Every style
        referenced by an event is declared in the header, using the real
        definition when the source document provided one.
        """
        known = styles if styles is not None else self._last_ass_styles
        used_styles = [item.style or ass_utils.DEFAULT_STYLE_NAME for item in items]
        definitions = ass_utils.collect_style_definitions(used_styles, known or {})
        events = []
        for item in items:
            events.append(
                (item.start_ms, item.end_ms, ass_utils.to_ass_text(item.text))
            )
        # D2: per-cue styles travel with each event; ``build_ass_document``
        # falls back to Default for an undefined style.
        return ass_utils.build_ass_document(
            events,
            definitions,
            title="SRT4U Exported Subtitles",
            event_styles=used_styles,
        )

    def _format_txt(self, items: List[SubtitleItem]) -> str:
        return "\n".join(item.text for item in items).strip() + "\n"

    def process_subtitles(
        self,
        file_path: str,
        do_clean: bool = True,
        do_translate: bool = False,
        target_language: Optional[str] = None,
        source_language: str = "auto",
        engine: str = "marian",
        target_format: Optional[str] = None,
        parallel: bool = True,
        shift_ms: int = 0,
        scale_factor: Optional[Fraction] = None,
        progress_callback: Optional[Callable[[str, object], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ProcessingResult:
        def check_cancelled() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise SubtitleCancelledError("processing cancelled")

        check_cancelled()
        start_time = time.time()

        if progress_callback:
            progress_callback("step_reading", True)

        content = read_subtitle_file(file_path)
        check_cancelled()

        source_format = self.detect_format(content, file_path)
        out_format = target_format or source_format

        if progress_callback:
            progress_callback("step_analyzing", True)

        original_items = self.parse_subtitles(content, source_format)
        parse_issues = list(self.last_parse_issues)
        if parse_issues:
            logger.warning(
                "The parser could not use %s block(s) of the file: %s",
                len(parse_issues),
                ", ".join(sorted({issue.kind for issue in parse_issues})),
            )
        current_items = list(original_items)
        total_original_lines = sum(len(it.text.split("\n")) for it in original_items)
        deleted_lines_count = 0
        check_cancelled()

        # The engine contract has no retiming step, so a retimed job
        # never takes the engine path, like a translated one.
        retiming = shift_ms != 0 or (scale_factor is not None and scale_factor != 1)
        self.last_engine_used = False
        if (
            not do_translate
            and not retiming
            and not parse_issues
            and source_format in WIRED_FORMATS
        ):
            engine_result = self._try_engine_path(
                file_path=file_path,
                source_format=source_format,
                out_format=out_format,
                do_clean=do_clean,
                original_items=original_items,
                start_time=start_time,
                progress_callback=progress_callback,
                check_cancelled=check_cancelled,
            )
            if engine_result is not None:
                return engine_result

        if retiming:
            current_items = self.retime_subtitles(
                current_items, shift_ms=shift_ms, scale=scale_factor
            )
            check_cancelled()

        if do_clean:
            if progress_callback:
                progress_callback("step_cleaning", True)
            current_items, total_original_lines, deleted_lines_count = (
                self.clean_subtitles(current_items)
            )
            check_cancelled()

        translation_failures = 0
        if do_translate and target_language:
            if progress_callback:
                progress_callback("step_translating", (0, len(current_items)))
            current_items = self.translate_subtitles(
                items=current_items,
                target_language=target_language,
                source_language=source_language,
                engine=engine,
                parallel=parallel,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
            )
            translation_failures = self.last_translation_failures
            check_cancelled()

        if progress_callback:
            progress_callback("step_formatting", True)

        output_content = self.format_output(current_items, out_format)
        check_cancelled()

        if progress_callback:
            progress_callback("step_saving", True)

        analytics, qa_report = self.analyze_subtitles(
            current_items,
            file_format=out_format,
            source_content=output_content,
            lines_removed=deleted_lines_count,
            translation_failures=translation_failures,
            reference_items=original_items if do_translate else None,
        )
        elapsed = time.time() - start_time
        stats = ProcessingStats(
            total_lines=total_original_lines,
            deleted_lines=deleted_lines_count,
            processed_items_count=len(current_items),
            elapsed_time=round(elapsed, 2),
            translation_failures=translation_failures,
            parse_issues=len(parse_issues),
        )
        analytics.processing.processing_time_seconds = round(elapsed, 3)

        return ProcessingResult(
            stats=stats,
            original_items=original_items,
            processed_items=current_items,
            output_content=output_content,
            analytics=analytics,
            qa_report=qa_report,
            translation_metrics=self.last_translation_metrics if do_translate else None,
            success=bool(current_items) or (not original_items and not parse_issues),
            parse_issues=parse_issues,
        )

    def _try_engine_path(
        self,
        *,
        file_path: str,
        source_format: str,
        out_format: str,
        do_clean: bool,
        original_items: List[SubtitleItem],
        start_time: float,
        progress_callback: Optional[Callable[[str, object], None]],
        check_cancelled: Callable[[], None],
    ) -> Optional[ProcessingResult]:
        """Compute one no-translation job with the native engine.

        Returns None on any mismatch or failure, leaving the caller on
        the Python path, which is the reference implementation and the
        parity oracle. Findings arrive without their Python metadata
        dicts (contract v1 carries the message only); counts, rules
        and severities are identical.
        """
        if progress_callback and do_clean:
            progress_callback("step_cleaning", True)
        job = run_engine_job(
            input_path=file_path,
            input_format=source_format,
            clean=do_clean,
            target_format=out_format,
            qa=True,
            analytics=True,
        )
        check_cancelled()
        if job is None:
            return None
        processed_items = self.parse_subtitles(job.output_content, out_format)
        if self.last_parse_issues:
            return None
        if progress_callback:
            progress_callback("step_formatting", True)
            progress_callback("step_saving", True)
        report = job.report
        findings = [
            QAFinding(
                severity=str(finding["severity"]),
                rule=str(finding["rule"]),
                subtitle_index=finding["subtitle_index"],
                message=str(finding["message"]),
                metadata={},
            )
            for finding in report["qa"]["findings"]
        ]
        qa_report = QAReport(findings=findings)
        raw = report["analytics"]
        intervals = sorted(
            (item.start_ms, item.end_ms)
            for item in processed_items
            if item.start_ms >= 0 and item.end_ms > item.start_ms
        )
        sum_cue_ms = sum(end - start for start, end in intervals)
        positive_gaps = [
            nxt[0] - prev[1]
            for prev, nxt in zip(intervals, intervals[1:], strict=False)
            if nxt[0] - prev[1] > 0
        ]
        tag_bad = {
            f.subtitle_index
            for f in findings
            if f.rule in ("malformed_formatting_tag", "formatting_tag_mismatch")
            and f.subtitle_index is not None
        }
        cue_total = len(processed_items)
        rule_counts: dict = {}
        for finding in findings:
            rule_counts[finding.rule] = rule_counts.get(finding.rule, 0) + 1
        elapsed = time.time() - start_time
        analytics = SubtitleAnalytics(
            content=ContentMetrics(
                subtitle_count=int(raw["content"]["subtitle_count"]),
                total_words=int(raw["content"]["total_words"]),
                total_characters=int(raw["content"]["total_characters"]),
                average_characters_per_subtitle=float(
                    raw["content"]["average_characters_per_subtitle"]
                ),
                max_characters_per_subtitle=int(
                    raw["content"]["max_characters_per_subtitle"]
                ),
                average_words_per_subtitle=float(
                    raw["content"]["average_words_per_subtitle"]
                ),
                line_count=int(raw["content"]["line_count"]),
                average_lines_per_subtitle=float(
                    raw["content"]["average_lines_per_subtitle"]
                ),
                empty_subtitles=int(raw["content"]["empty_subtitles"]),
                duplicate_subtitles=int(raw["content"]["duplicate_subtitles"]),
            ),
            timing=TimingMetrics(
                total_duration_ms=int(raw["timing"]["total_duration_ms"]),
                sum_cue_duration_ms=sum_cue_ms,
                min_gap_ms=min(positive_gaps, default=0),
                average_cps=float(raw["timing"]["average_cps"]),
                max_cps=float(raw["timing"]["maximum_cps"]),
                min_cps=float(raw["timing"]["min_cps"]),
                overlapping_subtitles=int(raw["timing"]["overlapping_subtitles"]),
                too_short_subtitles=int(raw["timing"]["too_short_subtitles"]),
                too_long_subtitles=int(raw["timing"]["too_long_subtitles"]),
                cps_violations=int(raw["timing"]["cps_violations"]),
            ),
            quality=QualityMetrics(
                line_length_violations=int(raw["quality"]["line_length_violations"]),
                tags_valid_percent=(
                    round(100.0 * (cue_total - len(tag_bad)) / cue_total, 1)
                    if cue_total
                    else 100.0
                ),
                tags_invalid_cues=len(tag_bad),
                errors=int(raw["quality"]["errors"]),
                warnings=int(raw["quality"]["warnings"]),
                infos=int(raw["quality"]["infos"]),
                rule_counts=rule_counts,
            ),
            processing=ProcessingMetrics(
                processing_time_seconds=round(elapsed, 3),
                lines_removed=int(report["deleted_lines"]),
                translation_failures=0,
            ),
        )
        stats = ProcessingStats(
            total_lines=int(report["total_lines"]),
            deleted_lines=int(report["deleted_lines"]),
            processed_items_count=len(processed_items),
            elapsed_time=round(elapsed, 2),
            translation_failures=0,
            parse_issues=0,
        )
        self.last_engine_used = True
        return ProcessingResult(
            stats=stats,
            original_items=original_items,
            processed_items=processed_items,
            output_content=job.output_content,
            analytics=analytics,
            qa_report=qa_report,
            translation_metrics=None,
            success=bool(processed_items) or not original_items,
            parse_issues=[],
        )

    def write_output_file(self, path: str, content: str) -> None:
        """Write rendered subtitles to ``path`` without ever truncating it first.

        Deep-audit L9: the previous code opened the destination directly, so an
        interrupted export destroyed the user's previous good file. The content
        now lands in a sibling temporary file and is renamed into place.
        """
        from .atomic_write import atomic_write_text

        atomic_write_text(path, content, encoding="utf-8")
