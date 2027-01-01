"""Extraction of subtitle tracks embedded in video containers.

Probing parses ``ffmpeg -i`` stderr (the only binary the product bundles
and resolves, via ``VideoBurnerService.get_ffmpeg_path``); extraction maps
one subtitle stream out with FFmpeg, stream-copied when the target format
is the track's native one. Image-based tracks (PGS, VobSub, DVB) are
detected and named but never extracted: they would need OCR.

A container whose earliest timestamp is negative (audio priming, e.g. an
AAC track starting at -23 ms) makes some FFmpeg versions shift every
extracted cue by that amount; the service cancels the shift so cues keep
their authored timestamps on any FFmpeg version.

Both operations delegate to the companion tools binary when one is
present (``tools_client``); the Python below is the reference and
the fallback, with byte-for-byte parity between the two.
"""

import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import List, Optional

from ..logging_setup import get_logger
from .tools_client import run_extract_track, run_probe_tracks
from .transcription_service import VIDEO_EXTENSIONS
from .video_burner_service import VideoBurnerService

logger = get_logger("embedded_subtitles")

# Text codecs FFmpeg converts without OCR, mapped to their lossless
# product format: codec -> (extension, encoder used when converting).
TEXT_TRACK_FORMATS = {
    "subrip": ("srt", "subrip"),
    "srt": ("srt", "subrip"),
    "ass": ("ass", "ass"),
    "ssa": ("ass", "ass"),
    "webvtt": ("vtt", "webvtt"),
    # FFmpeg has no text muxer, so the ``text`` codec converts to SRT
    # (declared conversion, like mov_text) instead of a native .txt.
    "text": ("srt", "subrip"),
    "mov_text": ("srt", "subrip"),
    "tx3g": ("srt", "subrip"),
    "hdmv_text_subtitle": ("srt", "subrip"),
    # Decoded from text by FFmpeg itself (closed captions, teletext,
    # Spruce): conversion to SRT, never stream-copyable, never OCR.
    "eia_608": ("srt", "subrip"),
    "dvb_teletext": ("srt", "subrip"),
    "stl": ("srt", "subrip"),
    "mpl2": ("srt", "subrip"),
    "sami": ("srt", "subrip"),
    "microdvd": ("srt", "subrip"),
    "subviewer": ("srt", "subrip"),
    "subviewer1": ("srt", "subrip"),
}

# Bitmap codecs: extraction would need OCR, a separate future piece.
IMAGE_CODECS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}

# Codecs whose packets a product container accepts verbatim (stream copy).
COPYABLE_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt"}

# Product formats a track can be forced into: format -> (extension, encoder).
OUTPUT_FORMATS = {
    "srt": ("srt", "subrip"),
    "vtt": ("vtt", "webvtt"),
    "ass": ("ass", "ass"),
}

_PROBE_TIMEOUT_S = 15
_EXTRACT_TIMEOUT_S = 600

_STREAM_RE = re.compile(
    r"^\s*Stream #(\d+):(\d+)(?:\[0x[0-9a-fA-F]+\])?"
    r"(?:\(([^)]+)\))?:\s*(\w+):\s*([^\s(,]+)(.*)$"
)
_TITLE_RE = re.compile(r"^\s+title\s+:\s+(.+?)\s*$")
_START_RE = re.compile(r"Duration: [^,\n]*, start: (-?\d+(?:\.\d+)?)")


class EmbeddedSubtitleError(Exception):
    """Typed extraction failure; ``error_type`` is the stable category."""

    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type


@dataclass
class EmbeddedTrack:
    """One subtitle stream found inside a container."""

    stream_index: int
    codec: str
    language: Optional[str] = None
    title: Optional[str] = None
    is_default: bool = False
    is_forced: bool = False

    @property
    def kind(self) -> str:
        """``text`` (extractable), ``image`` (needs OCR) or ``unsupported``."""
        if self.codec in TEXT_TRACK_FORMATS:
            return "text"
        if self.codec in IMAGE_CODECS:
            return "image"
        return "unsupported"

    @property
    def native_format(self) -> Optional[str]:
        """Lossless product format for this codec, or None if not text."""
        entry = TEXT_TRACK_FORMATS.get(self.codec)
        return entry[0] if entry is not None else None

    def describe(self) -> str:
        parts = [self.codec]
        if self.language:
            parts.append(self.language)
        if self.title:
            parts.append(f'"{self.title}"')
        if self.is_default:
            parts.append("default")
        if self.is_forced:
            parts.append("forced")
        return " · ".join(parts)


@dataclass
class EmbeddedProbe:
    """All subtitle streams of one container, in container order."""

    tracks: List[EmbeddedTrack] = field(default_factory=list)
    # The container start FFmpeg reports; negative means audio priming.
    container_start_seconds: float = 0.0

    @property
    def text_tracks(self) -> List[EmbeddedTrack]:
        return [track for track in self.tracks if track.kind == "text"]

    @property
    def image_tracks(self) -> List[EmbeddedTrack]:
        return [track for track in self.tracks if track.kind == "image"]

    @property
    def unsupported_tracks(self) -> List[EmbeddedTrack]:
        return [track for track in self.tracks if track.kind == "unsupported"]

    def default_text_track(self) -> Optional[EmbeddedTrack]:
        """The container's default text track, else the first text track."""
        text = self.text_tracks
        for track in text:
            if track.is_default:
                return track
        return text[0] if text else None


@dataclass
class ExtractionResult:
    """One finished extraction; ``lossless`` marks a stream copy."""

    input_path: str
    output_path: str
    track: EmbeddedTrack
    output_format: str
    lossless: bool
    image_tracks: List[EmbeddedTrack] = field(default_factory=list)
    unsupported_tracks: List[EmbeddedTrack] = field(default_factory=list)
    duration_ms: int = 0

    def to_dict(self) -> dict:
        return {
            "input_path": self.input_path,
            "output_path": self.output_path,
            "track": {
                "stream_index": self.track.stream_index,
                "codec": self.track.codec,
                "language": self.track.language,
                "title": self.track.title,
                "is_default": self.track.is_default,
                "is_forced": self.track.is_forced,
            },
            "output_format": self.output_format,
            "lossless": self.lossless,
            "image_tracks": [track.describe() for track in self.image_tracks],
            "unsupported_tracks": [
                track.describe() for track in self.unsupported_tracks
            ],
            "duration_ms": self.duration_ms,
        }


def parse_probe_stderr(stderr_text: str) -> EmbeddedProbe:
    """Parse the subtitle streams out of ``ffmpeg -i`` stderr text."""
    start_match = _START_RE.search(stderr_text)
    container_start = float(start_match.group(1)) if start_match else 0.0
    tracks: List[EmbeddedTrack] = []
    current: Optional[EmbeddedTrack] = None
    in_metadata = False
    for line in stderr_text.splitlines():
        match = _STREAM_RE.match(line)
        if match:
            current = None
            in_metadata = False
            if match.group(4) != "Subtitle":
                continue
            rest = match.group(6) or ""
            current = EmbeddedTrack(
                stream_index=int(match.group(2)),
                codec=match.group(5).lower(),
                language=(match.group(3) or "").strip() or None,
                is_default="(default)" in rest,
                is_forced="(forced)" in rest,
            )
            tracks.append(current)
            continue
        if current is None:
            continue
        if line.strip() == "Metadata:":
            in_metadata = True
            continue
        if in_metadata and current.title is None:
            title_match = _TITLE_RE.match(line)
            if title_match:
                current.title = title_match.group(1)
    return EmbeddedProbe(tracks=tracks, container_start_seconds=container_start)


class EmbeddedSubtitleService:
    """Probe and extraction operations over one FFmpeg binary."""

    def __init__(self, ffmpeg_path: Optional[str] = None) -> None:
        self._ffmpeg_path = ffmpeg_path
        # Whether the last probe/extract ran on the tools binary;
        # the parity battery pins it down on the oracle side.
        self.last_tools_used: bool = False

    def _ffmpeg(self) -> str:
        if self._ffmpeg_path is None:
            self._ffmpeg_path = VideoBurnerService.get_ffmpeg_path()
        if not self._ffmpeg_path:
            raise EmbeddedSubtitleError(
                "ffmpeg_unavailable", "FFmpeg is not available on the system"
            )
        return self._ffmpeg_path

    def probe_tracks(self, media_path: str) -> EmbeddedProbe:
        """List the subtitle tracks of a video container."""
        self._validate_input(media_path)
        self.last_tools_used = False
        probed = run_probe_tracks(self._ffmpeg(), media_path)
        if probed is not None:
            self.last_tools_used = True
            return EmbeddedProbe(
                tracks=[
                    EmbeddedTrack(
                        stream_index=track.stream_index,
                        codec=track.codec,
                        language=track.language,
                        title=track.title,
                        is_default=track.is_default,
                        is_forced=track.is_forced,
                    )
                    for track in probed.tracks
                ],
                container_start_seconds=probed.container_start_seconds,
            )
        try:
            res = subprocess.run(
                [self._ffmpeg(), "-hide_banner", "-i", media_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=_PROBE_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            raise EmbeddedSubtitleError(
                "probe_failed", "FFmpeg took too long to probe the file"
            ) from None
        except OSError:
            raise EmbeddedSubtitleError(
                "ffmpeg_unavailable", "FFmpeg could not be executed"
            ) from None
        stderr_text = res.stderr or ""
        if "Input #0" not in stderr_text:
            raise EmbeddedSubtitleError(
                "invalid_file", "FFmpeg could not read the file as media"
            )
        return parse_probe_stderr(stderr_text)

    def extract(
        self,
        media_path: str,
        *,
        track: Optional[EmbeddedTrack] = None,
        output_path: Optional[str] = None,
        output_format: Optional[str] = None,
    ) -> ExtractionResult:
        """Extract one text track to a standalone subtitle file.

        With no track given, the container's default text track is used
        (else the first); the chosen track is named in the result.
        """
        started = time.perf_counter()
        probe = self.probe_tracks(media_path)
        self.last_tools_used = False
        outcome = run_extract_track(
            self._ffmpeg(),
            media_path,
            track.stream_index if track is not None else None,
            output_format,
            output_path,
        )
        if outcome is not None:
            delegated = next(
                (t for t in probe.tracks if t.stream_index == outcome.stream_index),
                None,
            )
            if (
                delegated is not None
                and delegated.codec == outcome.codec
                and (output_path is None or outcome.output_path == output_path)
            ):
                self.last_tools_used = True
                return ExtractionResult(
                    input_path=media_path,
                    output_path=outcome.output_path,
                    track=delegated,
                    output_format=outcome.output_format,
                    lossless=outcome.lossless,
                    image_tracks=probe.image_tracks,
                    unsupported_tracks=probe.unsupported_tracks,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
        chosen = track or probe.default_text_track()
        if not probe.tracks:
            raise EmbeddedSubtitleError(
                "no_subtitle_tracks",
                "the file contains no embedded subtitle tracks",
            )
        if chosen is None:
            raise EmbeddedSubtitleError("no_text_tracks", self._no_text_message(probe))
        if chosen.kind == "image":
            raise EmbeddedSubtitleError(
                "no_text_tracks",
                f"track {chosen.describe()} is not a text track; "
                "extracting it requires OCR",
            )
        if chosen.kind != "text":
            raise EmbeddedSubtitleError(
                "no_text_tracks",
                f"track {chosen.describe()} is not a text track; "
                "its codec cannot be extracted yet",
            )
        fmt, encoder, lossless = self._resolve_output(chosen, output_format)
        destination = output_path or self._default_output(
            media_path, chosen, probe, fmt
        )
        if os.path.normcase(os.path.realpath(destination)) == os.path.normcase(
            os.path.realpath(media_path)
        ):
            raise EmbeddedSubtitleError(
                "invalid_output", "the output cannot overwrite the input file"
            )
        self._run_extraction(media_path, chosen, destination, encoder, lossless, probe)
        return ExtractionResult(
            input_path=media_path,
            output_path=destination,
            track=chosen,
            output_format=fmt,
            lossless=lossless,
            image_tracks=probe.image_tracks,
            unsupported_tracks=probe.unsupported_tracks,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    @staticmethod
    def _no_text_message(probe: EmbeddedProbe) -> str:
        """Name each non-text group with its own reason, never a blanket OCR."""
        image = ", ".join(t.describe() for t in probe.image_tracks)
        unsupported = ", ".join(t.describe() for t in probe.unsupported_tracks)
        if image and unsupported:
            return (
                "no extractable text tracks: the image-based ones "
                f"({image}) require OCR and the others ({unsupported}) "
                "use codecs that cannot be extracted yet"
            )
        if unsupported:
            return (
                "only subtitle tracks with unsupported codecs were found "
                f"({unsupported}); those codecs cannot be extracted yet"
            )
        return (
            "only image-based subtitle tracks were found "
            f"({image}); extracting those requires OCR"
        )

    @staticmethod
    def _validate_input(media_path: str) -> None:
        if not media_path or not os.path.isfile(media_path):
            raise EmbeddedSubtitleError(
                "invalid_file", f"media file not found: {media_path or '(empty)'}"
            )
        suffix = os.path.splitext(media_path)[1].lower()
        if suffix not in VIDEO_EXTENSIONS:
            raise EmbeddedSubtitleError(
                "invalid_file",
                f"unsupported container: {suffix or '(no extension)'} "
                f"(supported: {', '.join(sorted(VIDEO_EXTENSIONS))})",
            )

    @staticmethod
    def _resolve_output(track: EmbeddedTrack, output_format: Optional[str]) -> tuple:
        """Return (format, encoder, lossless) for one track and request."""
        native_ext, native_encoder = TEXT_TRACK_FORMATS[track.codec]
        if output_format is None:
            return native_ext, native_encoder, track.codec in COPYABLE_CODECS
        fmt = output_format.lower().lstrip(".")
        if fmt not in OUTPUT_FORMATS:
            raise EmbeddedSubtitleError(
                "invalid_format",
                f"unsupported output format: {output_format} "
                f"(use {', '.join(sorted(OUTPUT_FORMATS))} or native)",
            )
        ext, encoder = OUTPUT_FORMATS[fmt]
        lossless = (
            track.codec in COPYABLE_CODECS
            and ext == native_ext
            and encoder == native_encoder
        )
        return ext, encoder, lossless

    @staticmethod
    def _default_output(
        media_path: str,
        track: EmbeddedTrack,
        probe: EmbeddedProbe,
        fmt: str,
    ) -> str:
        base, _ = os.path.splitext(media_path)
        if len(probe.text_tracks) > 1:
            ordinal = probe.text_tracks.index(track)
            return f"{base}_extracted_{ordinal}.{fmt}"
        return f"{base}_extracted.{fmt}"

    def _run_extraction(
        self,
        media_path: str,
        track: EmbeddedTrack,
        destination: str,
        encoder: str,
        lossless: bool,
        probe: EmbeddedProbe,
    ) -> None:
        codec_arg = "copy" if lossless else encoder
        cmd = [
            self._ffmpeg(),
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-i",
            media_path,
            "-map",
            f"0:{track.stream_index}",
            "-c:s",
            codec_arg,
        ]
        if probe.container_start_seconds < 0:
            # A negative start is audio priming, not timeline: FFmpeg
            # would shift every cue by it, so cancel the shift here.
            cmd += [
                "-output_ts_offset",
                f"{probe.container_start_seconds:.6f}",
            ]
        cmd.append(destination)
        try:
            res = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                timeout=_EXTRACT_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            raise EmbeddedSubtitleError(
                "extraction_failed", "FFmpeg took too long to extract the track"
            ) from None
        except OSError:
            raise EmbeddedSubtitleError(
                "ffmpeg_unavailable", "FFmpeg could not be executed"
            ) from None
        if (
            res.returncode != 0
            or not os.path.isfile(destination)
            or os.path.getsize(destination) == 0
        ):
            try:
                os.unlink(destination)
            except OSError:
                pass
            logger.error("Embedded extraction failed for stream %s", track.stream_index)
            raise EmbeddedSubtitleError(
                "extraction_failed", "FFmpeg could not extract the chosen track"
            )
