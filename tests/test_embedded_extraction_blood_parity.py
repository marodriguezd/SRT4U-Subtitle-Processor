"""Permanent parity certification for the Blood embedded-extraction port.

The port in ``engine/extract``, driven through the companion tools
binary's ``extract`` subcommand, must stay byte-for-byte identical
to the Python oracle in ``embedded_subtitle_service``: this battery
is the spike harness of 2026-12-31 promoted to a living test, so a
future change on either side that breaks parity fails the suite.
It covers probe parsing over captured ``ffmpeg -i`` output,
extraction argv construction (the oracle stubbed the way the
product's own tests stub it; the port in stub mode) and real
end-to-end extraction over generated containers with the system
FFmpeg and, when locatable, the bundled static FFmpeg 7.0.2 —
including the AAC priming container whose negative start is the
golden +23 ms case.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

import application.services.embedded_subtitle_service as embedded_module
from application.services.embedded_subtitle_service import (
    EmbeddedProbe,
    EmbeddedSubtitleError,
    EmbeddedSubtitleService,
    EmbeddedTrack,
    parse_probe_stderr,
)
from application.services.subtitle_service import SubtitleService

TOOLS_DIR = Path(__file__).resolve().parents[1] / "engine" / "tools"
_BINARY_NAME = "tools.exe" if sys.platform.startswith("win") else "tools"
BINARY = TOOLS_DIR / _BINARY_NAME

FFMPEG_SYS = shutil.which("ffmpeg")
# The static FFmpeg the app bundles (7.0.2): locatable through the
# environment, else the local extraction the spike used.
FFMPEG_STATIC = os.environ.get("SRT4U_TEST_FFMPEG_STATIC") or str(
    Path.home() / "workspace" / ".tmp-srt4u" / "_MEI0000bf01IwqFaZ" / "ffmpeg"
)


def _find_blood() -> str | None:
    found = shutil.which("blood")
    if found:
        return found
    candidate = Path.home() / ".blood" / "bin" / "blood"
    return str(candidate) if candidate.exists() else None


@pytest.fixture(scope="module")
def tools_binary() -> Path:
    """The built tools binary, building it from source when only Blood is present."""
    if not BINARY.is_file():
        blood = _find_blood()
        if blood is None:
            pytest.skip("tools binary not built and no Blood toolchain found")
        subprocess.run(
            [blood, "build", "--release"],
            cwd=TOOLS_DIR,
            check=True,
            capture_output=True,
            timeout=600,
        )
    if not BINARY.is_file():
        pytest.skip("tools binary not built")
    return BINARY


@pytest.fixture(scope="module", autouse=True)
def _oracle_stays_python() -> Iterator[None]:
    """Pin the oracle to pure Python for the whole battery.

    The service delegates to the tools binary whenever one is
    present, which would make the differential sections compare
    the binary against itself; a nonexistent override keeps the
    oracle honest, and the oracle helpers assert the flag stayed
    down on every call.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
        yield


def run_tools(binary: Path, *args: str) -> bytes:
    proc = subprocess.run(
        [str(binary), "extract", *args],
        capture_output=True,
        check=False,
        timeout=900,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    return proc.stdout


MKV_STDERR = """\
Input #0, matroska,webm, from 'multi.mkv':
  Metadata:
    ENCODER         : Lavf63.16.100
  Duration: 00:00:04.02, start: 0.000000, bitrate: 106 kb/s
  Stream #0:0: Video: h264 (High), yuv420p(tv, progressive), 320x240, 10 fps
  Stream #0:1: Audio: aac (LC), 44100 Hz, mono, fltp
  Stream #0:2(spa): Subtitle: subrip (srt) (default)
    Metadata:
      title           : Spanish (Main)
      DURATION        : 00:00:03.000000000
  Stream #0:3(eng): Subtitle: ass (ssa)
    Metadata:
      DURATION        : 00:00:03.000000000
"""

MP4_STDERR = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'clip.mp4':
  Duration: 00:00:04.00, start: 0.000000, bitrate: 35 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), 31 kb/s
  Stream #0:1[0x2](spa): Subtitle: mov_text (tx3g / 0x67337874), 0 kb/s (default)
"""

PGS_STDERR = """\
Input #0, matroska,webm, from 'bluray.mkv':
  Duration: 00:01:00.00, start: 0.000000, bitrate: 8000 kb/s
  Stream #0:0: Video: h264 (High), yuv420p, 1920x1080, 24 fps
  Stream #0:1(eng): Audio: ac3, 48000 Hz, 5.1
  Stream #0:2(eng): Subtitle: hdmv_pgs_subtitle (pgssub), 1920x1080 (default)
  Stream #0:3(spa): Subtitle: dvd_subtitle (dvdsub), 720x576
"""

NO_SUBS_STDERR = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'plain.mp4':
  Duration: 00:00:02.00, start: 0.000000, bitrate: 40 kb/s
  Stream #0:0: Video: h264 (High), yuv420p(tv, progressive), 320x240, 10 fps
  Stream #0:1: Audio: aac (LC), 44100 Hz, mono, fltp
"""

SECOND_DEFAULT_STDERR = """\
Input #0, matroska,webm, from 'second.mkv':
  Duration: 00:00:04.02, start: 0.000000, bitrate: 106 kb/s
  Stream #0:0: Video: h264 (High), yuv420p(tv, progressive), 320x240, 10 fps
  Stream #0:1(spa): Subtitle: subrip (srt)
  Stream #0:2(eng): Subtitle: subrip (srt) (default)
"""

DECODED_TEXT_STDERR = """\
Input #0, matroska,webm, from 'broadcast.mkv':
  Duration: 00:01:00.00, start: 0.000000, bitrate: 800 kb/s
  Stream #0:0: Video: h264 (High), yuv420p, 720x576, 25 fps
  Stream #0:1(spa): Subtitle: dvb_teletext
  Stream #0:2(eng): Subtitle: eia_608
  Stream #0:3(eng): Subtitle: stl
  Stream #0:4(spa): Subtitle: tx3g
"""

TEXT_CODEC_STDERR = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'legacy.mov':
  Duration: 00:00:04.00, start: 0.000000, bitrate: 35 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), 31 kb/s
  Stream #0:1[0x2](spa): Subtitle: text (text / 0x74786574) (default)
"""

NEGATIVE_START_STDERR = """\
Input #0, matroska,webm, from 'primed.mkv':
  Duration: 00:00:04.02, start: -0.023000, bitrate: 106 kb/s
  Stream #0:0: Video: h264 (High), yuv420p(tv, progressive), 320x240, 10 fps
  Stream #0:1(spa): Subtitle: subrip (srt) (default)
"""

FORCED_STDERR = """\
Input #0, matroska,webm, from 'forced.mkv':
  Duration: 00:00:04.02, start: 0.000000, bitrate: 106 kb/s
  Stream #0:1(eng): Subtitle: subrip (srt) (forced)
  Stream #0:2(spa): Subtitle: webvtt (default) (forced)
"""

UNKNOWN_STDERR = """\
Input #0, matroska,webm, from 'broadcast.mkv':
  Duration: 00:01:00.00, start: 0.000000, bitrate: 800 kb/s
  Stream #0:2(jpn): Subtitle: arib_caption (default)
"""

MIXED_STDERR = """\
Input #0, matroska,webm, from 'mixed.mkv':
  Duration: 00:01:00.00, start: -1.500000, bitrate: 800 kb/s
  Stream #0:1(eng): Subtitle: hdmv_pgs_subtitle (pgssub)
  Stream #0:2(jpn): Subtitle: arib_caption
  Stream #0:3(spa): Subtitle: mov_text
    Metadata:
      title           : Movistar+
"""

UTF8_TITLE_STDERR = MKV_STDERR.replace(
    "title           : Spanish (Main)",
    "title           : Edición especial · 4K",
)

PARSE_FIXTURES = {
    "mkv": MKV_STDERR,
    "mp4": MP4_STDERR,
    "pgs": PGS_STDERR,
    "no_subs": NO_SUBS_STDERR,
    "second_default": SECOND_DEFAULT_STDERR,
    "decoded_text": DECODED_TEXT_STDERR,
    "text_codec": TEXT_CODEC_STDERR,
    "negative_start": NEGATIVE_START_STDERR,
    "forced": FORCED_STDERR,
    "unknown": UNKNOWN_STDERR,
    "mixed": MIXED_STDERR,
    "empty": "",
    "garbage": "not ffmpeg output at all\njust lines\n",
    "crlf": MKV_STDERR.replace("\n", "\r\n"),
    "utf8_title": UTF8_TITLE_STDERR,
    # Python splitlines() also breaks at these eight characters; a
    # title carrying one is truncated there by the oracle.
    **{
        f"splitlines_title_{ord(ch):04x}": MKV_STDERR.replace(
            "title           : Spanish (Main)", f"title           : Foo{ch}Bar"
        )
        for ch in "\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
    },
}


def _frame(text: str) -> bytes:
    data = text.encode("utf-8")
    return f"{len(data)}\n".encode("ascii") + data


def render_probe_wire(probe: EmbeddedProbe) -> bytes:
    """The oracle probe in the tools binary's wire format."""
    parts = [
        f"OK\nSTART {probe.container_start_seconds!r}\n{len(probe.tracks)}\n".encode()
    ]
    for track in probe.tracks:
        parts.append(
            f"T {track.stream_index} {track.codec} "
            f"{1 if track.is_default else 0} {1 if track.is_forced else 0}\n".encode()
        )
        parts.append(_frame(track.language or ""))
        parts.append(_frame(track.title or ""))
    return b"".join(parts)


@pytest.mark.parametrize("name", sorted(PARSE_FIXTURES))
def test_parse_parity(tools_binary: Path, tmp_path: Path, name: str) -> None:
    fixture = tmp_path / f"{name}.txt"
    fixture.write_text(PARSE_FIXTURES[name], encoding="utf-8")
    got = run_tools(tools_binary, "parse", str(fixture))
    want = render_probe_wire(parse_probe_stderr(PARSE_FIXTURES[name]))
    assert got == want


def render_result(result, probe: EmbeddedProbe) -> str:
    image = ", ".join(t.describe() for t in probe.image_tracks)
    unsupported = ", ".join(t.describe() for t in probe.unsupported_tracks)
    return (
        f"OK out={result.output_path} format={result.output_format} "
        f"lossless={1 if result.lossless else 0} "
        f"track={result.track.stream_index} codec={result.track.codec} "
        f"image={image or '-'} unsupported={unsupported or '-'}"
    )


def oracle_argv(
    probe: EmbeddedProbe,
    media: str,
    track: EmbeddedTrack | None,
    output_format: str | None,
    output_path: str | None,
) -> str:
    """The product tests' technique: stub probe_tracks and subprocess."""
    service = EmbeddedSubtitleService(ffmpeg_path="ffmpeg")
    service.probe_tracks = lambda _path: probe  # type: ignore[method-assign]
    captured: dict[str, list[str]] = {}

    def fake_run(cmd, **_kwargs):
        captured["cmd"] = list(cmd)
        Path(cmd[-1]).write_text("stub\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    stub = SimpleNamespace(
        run=fake_run,
        PIPE=subprocess.PIPE,
        DEVNULL=subprocess.DEVNULL,
        TimeoutExpired=subprocess.TimeoutExpired,
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(embedded_module, "subprocess", stub)
        try:
            result = service.extract(
                media,
                track=track,
                output_path=output_path,
                output_format=output_format,
            )
        except EmbeddedSubtitleError as exc:
            message = str(exc)
            line = f"ERROR {exc.error_type}" + (f" {message}" if message else "")
            return line + "\n"
    out_file = Path(result.output_path)
    if out_file.exists():
        out_file.unlink()
    lines = [f"ARGV {arg}" for arg in captured["cmd"]]
    lines.append(render_result(result, probe))
    return "\n".join(lines) + "\n"


def argv_case(
    binary: Path,
    tmp_path: Path,
    stderr_text: str,
    track_sel: int,
    output_format: str | None,
) -> tuple[str, str]:
    # The oracle probe is parsed from the very stderr the port gets,
    # so both sides decide over identical input.
    probe = parse_probe_stderr(stderr_text)
    track_obj = None
    if track_sel >= 0:
        track_obj = next(t for t in probe.tracks if t.stream_index == track_sel)
    media = str(tmp_path / "clip.mkv")
    Path(media).write_bytes(b"placeholder")
    oracle = oracle_argv(probe, media, track_obj, output_format, None)
    fixture = tmp_path / "probe_stderr.txt"
    fixture.write_text(stderr_text, encoding="utf-8")
    got = run_tools(
        binary,
        "stub",
        "ffmpeg",
        media,
        str(fixture),
        str(track_sel),
        output_format if output_format is not None else "-",
        "-",
    ).decode("utf-8")
    return got, oracle


def _start_variant(start: float) -> str:
    return NEGATIVE_START_STDERR.replace("-0.023000", f"{start:.6f}")


ARGV_CASES = {
    "start negative": (_start_variant(-0.023), -1, None),
    "start zero": (_start_variant(0.0), -1, None),
    "start positive": (_start_variant(5.0), -1, None),
    "start negative 1.5": (_start_variant(-1.5), -1, None),
    "text codec converts": (TEXT_CODEC_STDERR, -1, None),
    "ass native copy": (MKV_STDERR, 3, None),
    "ass forced srt": (MKV_STDERR, 3, "srt"),
    "subrip forced vtt": (MKV_STDERR, 2, "vtt"),
    "subrip explicit srt": (MKV_STDERR, 2, "srt"),
    "subrip dot format": (MKV_STDERR, 2, ".srt"),
    "bad format": (MKV_STDERR, 2, "docx"),
    "empty format": (MKV_STDERR, 2, ""),
    "txt format": (MKV_STDERR, 2, "txt"),
    "image only": (PGS_STDERR, -1, None),
    "unsupported only": (UNKNOWN_STDERR, -1, None),
    "explicit unsupported": (UNKNOWN_STDERR, 2, None),
    "mixed no text": (MIXED_STDERR, -1, None),
}


@pytest.mark.parametrize("name", sorted(ARGV_CASES))
def test_argv_parity(tools_binary: Path, tmp_path: Path, name: str) -> None:
    stderr_text, track_sel, output_format = ARGV_CASES[name]
    got, oracle = argv_case(
        tools_binary, tmp_path, stderr_text, track_sel, output_format
    )
    assert got == oracle


def test_priming_offset_seven_decimal_start_deviation(
    tools_binary: Path, tmp_path: Path
) -> None:
    # Accepted deviation: at seven decimals the port rounds the decimal
    # text half-up and the oracle the binary double; real FFmpeg prints six.
    stderr_text = NEGATIVE_START_STDERR.replace("-0.023000", "-3.1415925")
    got, oracle = argv_case(tools_binary, tmp_path, stderr_text, -1, None)
    got_lines = got.splitlines()
    oracle_lines = oracle.splitlines()
    offset = got_lines.index("ARGV -output_ts_offset")
    assert oracle_lines[offset] == "ARGV -output_ts_offset"
    assert got_lines[offset + 1] == "ARGV -3.141593"
    assert oracle_lines[offset + 1] == "ARGV -3.141592"
    assert got_lines[: offset + 1] == oracle_lines[: offset + 1]
    assert got_lines[offset + 2 :] == oracle_lines[offset + 2 :]


SRT_ES = (
    "1\n00:00:01,000 --> 00:00:02,500\nHola mundo.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSegunda línea.\n"
)
SRT_EN = (
    "1\n00:00:01,000 --> 00:00:02,500\nHello world.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSecond line.\n"
)
ASS_EN = (
    "[Script Info]\nTitle: English track\nScriptType: v4.00+\n\n"
    "[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
    "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
    "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
    "Alignment, MarginL, MarginR, MarginV, Encoding\n"
    "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,"
    "&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n\n"
    "[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
    "MarginV, Effect, Text\n"
    "Dialogue: 0,0:00:01.00,0:00:02.50,Default,,0,0,0,,Hello world.\n"
    "Dialogue: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,,Second line.\n"
)


def _ffmpeg_run(ffmpeg: str, *args: str) -> None:
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture(scope="module")
def containers(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    if FFMPEG_SYS is None:
        pytest.skip("ffmpeg is not available")
    tmp = tmp_path_factory.mktemp("containers")
    es = tmp / "es.srt"
    es.write_text(SRT_ES, encoding="utf-8")
    en_srt = tmp / "en.srt"
    en_srt.write_text(SRT_EN, encoding="utf-8")
    en_ass = tmp / "en.ass"
    en_ass.write_text(ASS_EN, encoding="utf-8")
    multi = tmp / "multi.mkv"
    _ffmpeg_run(
        FFMPEG_SYS,
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=4:size=320x240:rate=10",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=4",
        "-i",
        str(es),
        "-i",
        str(en_ass),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2",
        "-map",
        "3",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-c:s",
        "copy",
        "-metadata:s:s:0",
        "language=spa",
        "-metadata:s:s:0",
        "title=Spanish (Main)",
        "-disposition:s:0",
        "default",
        "-metadata:s:s:1",
        "language=eng",
        str(multi),
    )
    second = tmp / "second.mkv"
    _ffmpeg_run(
        FFMPEG_SYS,
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=4:size=320x240:rate=10",
        "-i",
        str(es),
        "-i",
        str(en_srt),
        "-map",
        "0:v",
        "-map",
        "1",
        "-map",
        "2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:s",
        "copy",
        "-metadata:s:s:0",
        "language=spa",
        "-metadata:s:s:1",
        "language=eng",
        "-disposition:s:0",
        "0",
        "-disposition:s:1",
        "default",
        str(second),
    )
    single = tmp / "single.mp4"
    _ffmpeg_run(
        FFMPEG_SYS,
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=4:size=320x240:rate=10",
        "-i",
        str(es),
        "-map",
        "0:v",
        "-map",
        "1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:s",
        "mov_text",
        "-metadata:s:s:0",
        "language=spa",
        str(single),
    )
    plain = tmp / "plain.mp4"
    _ffmpeg_run(
        FFMPEG_SYS,
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=2:size=320x240:rate=10",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(plain),
    )
    # The priming container: AAC audio remuxed in, so the shipped
    # static FFmpeg 7.0.2 reports a negative container start.
    audio = tmp / "audio.m4a"
    _ffmpeg_run(
        FFMPEG_SYS,
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=4",
        "-c:a",
        "aac",
        str(audio),
    )
    primed = tmp / "primed.mkv"
    _ffmpeg_run(
        FFMPEG_SYS,
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=4:size=320x240:rate=10",
        "-i",
        str(audio),
        "-i",
        str(es),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        "-c:s",
        "copy",
        str(primed),
    )
    return {
        "multi": multi,
        "second": second,
        "single": single,
        "plain": plain,
        "primed": primed,
        "es": es,
    }


def oracle_extract(
    ffmpeg: str,
    media: str,
    track: EmbeddedTrack | None,
    output_format: str | None,
    output_path: str | None,
) -> tuple[str, dict[str, bytes]]:
    service = EmbeddedSubtitleService(ffmpeg_path=ffmpeg)
    try:
        result = service.extract(
            media,
            track=track,
            output_path=output_path,
            output_format=output_format,
        )
    except EmbeddedSubtitleError as exc:
        message = str(exc)
        line = f"ERROR {exc.error_type}" + (f" {message}" if message else "")
        return line, {}
    assert service.last_tools_used is False
    probe = service.probe_tracks(media)
    assert service.last_tools_used is False
    data = {result.output_path: Path(result.output_path).read_bytes()}
    Path(result.output_path).unlink()
    return render_result(result, probe), data


def real_case(
    binary: Path,
    tmp_path: Path,
    name: str,
    ffmpeg: str,
    media_path: Path,
    track_sel: int,
    output_format: str | None,
) -> str | None:
    """Run one extraction through both sides on copies; a diff or None."""
    outcomes = []
    for label in ("oracle", "port"):
        work = tmp_path / f"{name}-{label}"
        work.mkdir()
        media = work / media_path.name
        shutil.copy(media_path, media)
        if label == "oracle":
            service = EmbeddedSubtitleService(ffmpeg_path=ffmpeg)
            track_obj = None
            if track_sel >= 0:
                probe = service.probe_tracks(str(media))
                track_obj = next(t for t in probe.tracks if t.stream_index == track_sel)
            line, data = oracle_extract(
                ffmpeg, str(media), track_obj, output_format, None
            )
        else:
            got = run_tools(
                binary,
                "run",
                ffmpeg,
                str(media),
                str(track_sel),
                output_format if output_format is not None else "-",
                "-",
            ).decode("utf-8")
            line = got.strip().split("\n")[-1]
            data = {}
            if line.startswith("OK"):
                out_path = line.split("out=", 1)[1].split(" format=", 1)[0]
                data[out_path] = Path(out_path).read_bytes()
                Path(out_path).unlink()
        outcomes.append((line, data))
    (o_line, o_data), (p_line, p_data) = outcomes
    o_line = o_line.replace(str(tmp_path / f"{name}-oracle"), "WORK")
    p_line = p_line.replace(str(tmp_path / f"{name}-port"), "WORK")
    o_bytes = {Path(k).name: v for k, v in o_data.items()}
    p_bytes = {Path(k).name: v for k, v in p_data.items()}
    if o_line != p_line:
        return f"real {name}: line got {p_line!r} want {o_line!r}"
    if o_bytes != p_bytes:
        return f"real {name}: output bytes differ"
    return None


REAL_CASES = (
    ("multi default", "multi", -1, None),
    ("multi ass", "multi", 3, None),
    ("multi ass to srt", "multi", 3, "srt"),
    ("second default", "second", -1, None),
    ("single mov_text", "single", -1, None),
    ("plain no tracks", "plain", -1, None),
    ("multi bad format", "multi", -1, "docx"),
    ("multi txt format", "multi", -1, "txt"),
)


def _run_real_cases(
    binary: Path,
    tmp_path: Path,
    containers: dict[str, Path],
    ffmpeg: str,
    tag: str,
) -> list[str]:
    failures = []
    for name, key, track_sel, output_format in REAL_CASES:
        diff = real_case(
            binary,
            tmp_path,
            f"{name} {tag}",
            ffmpeg,
            containers[key],
            track_sel,
            output_format,
        )
        if diff is not None:
            failures.append(diff)
    return failures


def test_real_extraction_system_ffmpeg(
    tools_binary: Path, tmp_path: Path, containers: dict[str, Path]
) -> None:
    assert FFMPEG_SYS is not None
    failures = _run_real_cases(tools_binary, tmp_path, containers, FFMPEG_SYS, "sys")
    diff = real_case(
        tools_binary,
        tmp_path,
        "primed sys",
        FFMPEG_SYS,
        containers["primed"],
        -1,
        None,
    )
    if diff is not None:
        failures.append(diff)
    # Overwrite-the-input refusal (explicit output path), both sides.
    lines = {}
    for label in ("oracle", "port"):
        work = tmp_path / f"overwrite-{label}"
        work.mkdir()
        media = work / "copy.mkv"
        shutil.copy(containers["multi"], media)
        if label == "oracle":
            line, _ = oracle_extract(FFMPEG_SYS, str(media), None, None, str(media))
        else:
            got = run_tools(
                tools_binary, "run", FFMPEG_SYS, str(media), "-1", "-", str(media)
            ).decode("utf-8")
            line = got.strip().split("\n")[-1]
        lines[label] = line
    if lines["oracle"] != lines["port"]:
        failures.append(
            f"real overwrite: got {lines['port']!r} want {lines['oracle']!r}"
        )
    # An output naming the input through a symlink is the same refusal
    # (the port resolves paths like the oracle's realpath).
    for label in ("oracle", "port"):
        work = tmp_path / f"symlink-{label}"
        work.mkdir()
        media = work / "copy.mkv"
        shutil.copy(containers["multi"], media)
        link = work / "alias.mkv"
        link.symlink_to(media)
        if label == "oracle":
            line, _ = oracle_extract(FFMPEG_SYS, str(media), None, None, str(link))
        else:
            got = run_tools(
                tools_binary, "run", FFMPEG_SYS, str(media), "-1", "-", str(link)
            ).decode("utf-8")
            line = got.strip().split("\n")[-1]
        lines[label] = line
    if lines["oracle"] != lines["port"]:
        failures.append(
            f"real symlink overwrite: got {lines['port']!r} want {lines['oracle']!r}"
        )
    assert media.read_bytes() == containers["multi"].read_bytes()
    # Probe-level refusals, compared on the full error line.
    bogus = tmp_path / "bogus.mkv"
    bogus.write_text("not a media file\n", encoding="utf-8")
    for name, target in (
        ("missing", str(tmp_path / "ghost.mkv")),
        ("bogus", str(bogus)),
        ("loose srt", str(containers["es"])),
    ):
        service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
        try:
            service.probe_tracks(target)
            oracle_line = "OK"
        except EmbeddedSubtitleError as exc:
            oracle_line = f"ERROR {exc.error_type} {exc}"
        assert service.last_tools_used is False
        got = run_tools(tools_binary, "probe", FFMPEG_SYS, target).decode("utf-8")
        got_line = got.strip().split("\n")[-1]
        if got_line != oracle_line:
            failures.append(f"probe {name}: got {got_line!r} want {oracle_line!r}")
    # Input refusals compared on the full error line, via run mode.
    (tmp_path / "dir.mkv").mkdir()
    (tmp_path / "plaindir").mkdir()
    for name, target in (
        ("missing file", str(tmp_path / "ghost.mkv")),
        ("missing bad extension", str(tmp_path / "ghost.xyz")),
        ("directory with extension", str(tmp_path / "dir.mkv")),
        ("directory plain", str(tmp_path / "plaindir")),
        ("bogus media", str(bogus)),
        ("loose srt", str(containers["es"])),
    ):
        line, _ = oracle_extract(FFMPEG_SYS, target, None, None, None)
        got = run_tools(tools_binary, "run", FFMPEG_SYS, target, "-1", "-", "-").decode(
            "utf-8"
        )
        got_line = got.strip().split("\n")[-1]
        if got_line != line:
            failures.append(f"refusal {name}: got {got_line!r} want {line!r}")
    assert failures == []


@pytest.mark.skipif(
    not Path(FFMPEG_STATIC).is_file(), reason="static FFmpeg 7.0.2 not available"
)
def test_real_extraction_static_ffmpeg(
    tools_binary: Path, tmp_path: Path, containers: dict[str, Path]
) -> None:
    failures = _run_real_cases(
        tools_binary, tmp_path, containers, FFMPEG_STATIC, "static"
    )
    assert failures == []


@pytest.mark.skipif(
    not Path(FFMPEG_STATIC).is_file(), reason="static FFmpeg 7.0.2 not available"
)
def test_priming_golden_static_ffmpeg(
    tools_binary: Path, tmp_path: Path, containers: dict[str, Path]
) -> None:
    probe = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_STATIC).probe_tracks(
        str(containers["primed"])
    )
    if probe.container_start_seconds >= 0:
        pytest.skip("primed container start is not negative under the static ffmpeg")
    diff = real_case(
        tools_binary,
        tmp_path,
        "primed golden",
        FFMPEG_STATIC,
        containers["primed"],
        -1,
        None,
    )
    assert diff is None
    # Sanity: without the offset, 7.0.2 really shifts the cues.
    raw_out = tmp_path / "raw_shifted.srt"
    subprocess.run(
        [
            FFMPEG_STATIC,
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-i",
            str(containers["primed"]),
            "-map",
            "0:2",
            "-c:s",
            "copy",
            str(raw_out),
        ],
        capture_output=True,
        check=True,
    )
    items = SubtitleService().parse_subtitles(
        raw_out.read_text(encoding="utf-8"), "srt"
    )
    assert items and items[0].start_ms == 1023


def _probe_key(probe: EmbeddedProbe) -> tuple:
    return (
        probe.container_start_seconds,
        [
            (
                t.stream_index,
                t.codec,
                t.language,
                t.title,
                t.is_default,
                t.is_forced,
            )
            for t in probe.tracks
        ],
    )


def test_service_delegates_probe_and_extract(
    tools_binary: Path,
    tmp_path: Path,
    containers: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert FFMPEG_SYS is not None
    monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
    media = tmp_path / "clip.mkv"
    shutil.copy(containers["multi"], media)
    delegated = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
    oracle = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
    with pytest.MonkeyPatch.context() as pin:
        pin.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
        want_probe = oracle.probe_tracks(str(media))
    got_probe = delegated.probe_tracks(str(media))
    assert delegated.last_tools_used is True
    assert _probe_key(got_probe) == _probe_key(want_probe)

    oracle_out = tmp_path / "oracle.srt"
    with pytest.MonkeyPatch.context() as pin:
        pin.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
        want = oracle.extract(str(media), output_path=str(oracle_out))
    got = delegated.extract(str(media))
    assert delegated.last_tools_used is True
    # Two text tracks in the container: the default name carries
    # the chosen track's ordinal suffix.
    assert got.output_path == str(tmp_path / "clip_extracted_0.srt")
    assert Path(got.output_path).read_bytes() == oracle_out.read_bytes()
    assert (got.output_format, got.lossless, got.track.stream_index) == (
        want.output_format,
        want.lossless,
        want.track.stream_index,
    )

    ass_track = next(t for t in want_probe.tracks if t.stream_index == 3)
    got_ass = delegated.extract(str(media), track=ass_track, output_format="srt")
    assert delegated.last_tools_used is True
    oracle_ass_out = tmp_path / "oracle_ass.srt"
    with pytest.MonkeyPatch.context() as pin:
        pin.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
        oracle.extract(
            str(media),
            track=ass_track,
            output_format="srt",
            output_path=str(oracle_ass_out),
        )
    assert Path(got_ass.output_path).read_bytes() == oracle_ass_out.read_bytes()


def test_service_delegation_keeps_the_overwrite_refusal(
    tools_binary: Path,
    tmp_path: Path,
    containers: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The output names the input through a relative path after a
    # chdir: the binary refuses, and the Python refusal surfaces.
    assert FFMPEG_SYS is not None
    monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
    media = tmp_path / "clip.mkv"
    shutil.copy(containers["multi"], media)
    monkeypatch.chdir(tmp_path)
    service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        service.extract(str(media), output_path="clip.mkv")
    assert excinfo.value.error_type == "invalid_output"
    assert service.last_tools_used is False
    assert media.read_bytes() == containers["multi"].read_bytes()


def test_service_empty_format_is_invalid_with_and_without_tools(
    tools_binary: Path,
    tmp_path: Path,
    containers: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An empty format is a request the oracle refuses; delegation
    # must refuse it identically instead of reading it as native.
    assert FFMPEG_SYS is not None
    monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
    media = tmp_path / "clip.mkv"
    shutil.copy(containers["multi"], media)
    delegated = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
    with pytest.raises(EmbeddedSubtitleError) as delegated_exc:
        delegated.extract(str(media), output_format="")
    assert delegated.last_tools_used is False
    oracle = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
    with pytest.MonkeyPatch.context() as pin:
        pin.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
        with pytest.raises(EmbeddedSubtitleError) as oracle_exc:
            oracle.extract(str(media), output_format="")
    assert delegated_exc.value.error_type == oracle_exc.value.error_type
    assert str(delegated_exc.value) == str(oracle_exc.value)


def _write_fake_tools(tmp_path: Path, body: str) -> Path:
    fake = tmp_path / "fake_tools.py"
    fake.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    fake.chmod(0o755)
    return fake


def test_service_falls_back_on_garbage_tools_output(
    tmp_path: Path, containers: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert FFMPEG_SYS is not None
    fake = _write_fake_tools(tmp_path, "print('not a tools protocol at all')\n")
    monkeypatch.setenv("SRT4U_TOOLS", str(fake))
    media = tmp_path / "clip.mkv"
    shutil.copy(containers["multi"], media)
    service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
    probe = service.probe_tracks(str(media))
    assert service.last_tools_used is False
    assert [t.stream_index for t in probe.tracks] == [2, 3]
    result = service.extract(str(media))
    assert service.last_tools_used is False
    assert Path(result.output_path).is_file()


def test_service_falls_back_on_nonzero_tools_exit(
    tmp_path: Path, containers: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert FFMPEG_SYS is not None
    fake = _write_fake_tools(tmp_path, "raise SystemExit(3)\n")
    monkeypatch.setenv("SRT4U_TOOLS", str(fake))
    media = tmp_path / "clip.mkv"
    shutil.copy(containers["multi"], media)
    service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
    result = service.extract(str(media))
    assert service.last_tools_used is False
    assert Path(result.output_path).is_file()


def test_service_falls_back_when_declared_output_is_missing(
    tools_binary: Path,
    tmp_path: Path,
    containers: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The fake answers probe honestly but its run result line names
    # an output it never wrote: the client must distrust it.
    assert FFMPEG_SYS is not None
    body = (
        "import subprocess, sys\n"
        f"REAL = {str(tools_binary)!r}\n"
        "args = sys.argv[1:]\n"
        "if args[:2] == ['extract', 'run']:\n"
        "    print('OK out=/nonexistent/never_written.srt format=srt "
        "lossless=1 track=2 codec=subrip image=- unsupported=-')\n"
        "else:\n"
        "    raise SystemExit(subprocess.run([REAL, *args]).returncode)\n"
    )
    fake = _write_fake_tools(tmp_path, body)
    monkeypatch.setenv("SRT4U_TOOLS", str(fake))
    media = tmp_path / "clip.mkv"
    shutil.copy(containers["multi"], media)
    service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
    result = service.extract(str(media))
    assert service.last_tools_used is False
    assert Path(result.output_path).is_file()
    assert result.output_path == str(tmp_path / "clip_extracted_0.srt")
