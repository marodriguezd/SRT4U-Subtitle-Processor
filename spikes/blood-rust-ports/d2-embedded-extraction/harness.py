#!/usr/bin/env python3
"""D2 embedded-extraction spike harness: parity battery + benchmark.

The oracle is the product's embedded_subtitle_service.py from this
checkout (D2 is merged). Three batteries: probe parsing over captured
ffmpeg stderr, extraction argv construction (Python side stubbed the
way the product's own tests stub it; port side in stub mode), and
real end-to-end extraction over generated containers with both the
system FFmpeg 9.1 and the bundled static 7.0.2 — including the AAC
priming container whose negative start is the golden +23 ms case.

Run:  python3.14 harness.py [--bench]
Writes parity_d2.json next to this file; exit 1 on any failure.
"""

from __future__ import annotations

import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
sys.path.insert(0, str(REPO_ROOT))

import application.services.embedded_subtitle_service as embedded_module  # noqa: E402
from application.services.embedded_subtitle_service import (  # noqa: E402
    EmbeddedProbe,
    EmbeddedSubtitleError,
    EmbeddedSubtitleService,
    EmbeddedTrack,
    parse_probe_stderr,
)
from application.services.subtitle_service import SubtitleService  # noqa: E402

BIN = HERE / "d2extract"
FFMPEG_SYS = shutil.which("ffmpeg") or "ffmpeg"
FFMPEG_STATIC = str(
    Path.home() / "workspace" / ".tmp-srt4u" / "_MEI0000bf01IwqFaZ" / "ffmpeg"
)
FAILURES: list[str] = []
NOTES: list[str] = []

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
  Stream #0:0: Video: h264 (High), yuv420p, 320x240, 10 fps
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


def render_probe(probe: EmbeddedProbe) -> str:
    lines = [f"start={probe.container_start_seconds!r}"]
    text_count = image_count = unsupported_count = 0
    for track in probe.tracks:
        kind = track.kind
        if kind == "text":
            text_count += 1
        elif kind == "image":
            image_count += 1
        else:
            unsupported_count += 1
        lines.append(
            f"track {track.stream_index} codec={track.codec} "
            f"lang={track.language or '-'} title={track.title or '-'} "
            f"default={1 if track.is_default else 0} "
            f"forced={1 if track.is_forced else 0} kind={kind} "
            f"native={track.native_format or '-'} describe={track.describe()}"
        )
    default = probe.default_text_track()
    lines.append(
        f"counts text={text_count} image={image_count} "
        f"unsupported={unsupported_count} "
        f"default_text={default.stream_index if default else '-'}"
    )
    return "\n".join(lines) + "\n"


def run_port(*args: str) -> str:
    proc = subprocess.run(
        [str(BIN), *args], capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        return f"<exit {proc.returncode}: {proc.stderr.strip()[:160]}>"
    return proc.stdout


def battery_parse(tmp: Path) -> int:
    fixtures = {
        "mkv": MKV_STDERR, "mp4": MP4_STDERR, "pgs": PGS_STDERR,
        "no_subs": NO_SUBS_STDERR, "second_default": SECOND_DEFAULT_STDERR,
        "decoded_text": DECODED_TEXT_STDERR, "text_codec": TEXT_CODEC_STDERR,
        "negative_start": NEGATIVE_START_STDERR, "forced": FORCED_STDERR,
        "unknown": UNKNOWN_STDERR, "mixed": MIXED_STDERR,
        "empty": "", "garbage": "not ffmpeg output at all\njust lines\n",
        "crlf": MKV_STDERR.replace("\n", "\r\n"),
    }
    for name, text in fixtures.items():
        fixture = tmp / f"{name}.txt"
        fixture.write_text(text, encoding="utf-8")
        got = run_port("parse", str(fixture))
        want = render_probe(parse_probe_stderr(text))
        if got != want:
            FAILURES.append(f"parse {name}:\n got: {got!r}\nwant: {want!r}")
    return len(fixtures)


def oracle_argv(probe: EmbeddedProbe, media: str, track: EmbeddedTrack | None,
                output_format: str | None, output_path: str | None,
                tmp: Path) -> tuple[str, dict[str, bytes]]:
    """The product tests' technique: stub probe_tracks and subprocess."""
    service = EmbeddedSubtitleService(ffmpeg_path="ffmpeg")
    service.probe_tracks = lambda _path: probe  # type: ignore[method-assign]
    captured: dict[str, list[str]] = {}

    def fake_run(cmd, **_kwargs):
        captured["cmd"] = list(cmd)
        Path(cmd[-1]).write_text("stub\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    stub = SimpleNamespace(
        run=fake_run, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL,
        TimeoutExpired=subprocess.TimeoutExpired,
    )
    original = embedded_module.subprocess
    embedded_module.subprocess = stub  # type: ignore[assignment]
    try:
        result = service.extract(
            media, track=track, output_path=output_path,
            output_format=output_format,
        )
    except EmbeddedSubtitleError as exc:
        message = str(exc)
        line = f"ERROR {exc.error_type}" + (f" {message}" if message else "")
        return line, {}
    finally:
        embedded_module.subprocess = original  # type: ignore[assignment]
    data = {}
    out_file = Path(result.output_path)
    if out_file.exists():
        data[result.output_path] = out_file.read_bytes()
        out_file.unlink()
    lines = [f"ARGV {arg}" for arg in captured["cmd"]]
    lines.append(render_result(result, probe))
    return "\n".join(lines) + "\n", data


def render_result(result, probe: EmbeddedProbe) -> str:
    image = ", ".join(t.describe() for t in probe.image_tracks)
    unsupported = ", ".join(t.describe() for t in probe.unsupported_tracks)
    return (
        f"OK out={result.output_path} format={result.output_format} "
        f"lossless={1 if result.lossless else 0} "
        f"track={result.track.stream_index} codec={result.track.codec} "
        f"image={image or '-'} unsupported={unsupported or '-'}"
    )


def argv_case(name: str, stderr_text: str, track_sel: int,
              output_format: str | None, tmp: Path) -> None:
    # The oracle probe is parsed from the very stderr the port gets,
    # so both sides decide over identical input.
    probe = parse_probe_stderr(stderr_text)
    track_obj = None
    if track_sel >= 0:
        track_obj = next(
            t for t in probe.tracks if t.stream_index == track_sel
        )
    media = str(tmp / "clip.mkv")
    Path(media).write_bytes(b"placeholder")
    oracle, _ = oracle_argv(probe, media, track_obj, output_format, None, tmp)
    fixture = tmp / "probe_stderr.txt"
    fixture.write_text(stderr_text, encoding="utf-8")
    got = run_port(
        "extract-stub", "ffmpeg", media, str(fixture), str(track_sel),
        output_format if output_format is not None else "-", "-",
    )
    if got.rstrip("\n") != oracle.rstrip("\n"):
        FAILURES.append(f"argv {name}:\n got: {got!r}\nwant: {oracle!r}")


def battery_argv(tmp: Path) -> int:
    n = 0
    for start, label in ((-0.023, "negative"), (0.0, "zero"), (5.0, "positive"),
                         (-1.5, "negative 1.5")):
        text = NEGATIVE_START_STDERR.replace("-0.023000", f"{start:.6f}")
        argv_case(f"start {label}", text, -1, None, tmp)
        n += 1
    argv_case("text codec converts", TEXT_CODEC_STDERR, -1, None, tmp)
    argv_case("ass native copy", MKV_STDERR, 3, None, tmp)
    argv_case("ass forced srt", MKV_STDERR, 3, "srt", tmp)
    argv_case("subrip forced vtt", MKV_STDERR, 2, "vtt", tmp)
    argv_case("subrip explicit srt", MKV_STDERR, 2, "srt", tmp)
    argv_case("subrip dot format", MKV_STDERR, 2, ".srt", tmp)
    argv_case("bad format", MKV_STDERR, 2, "docx", tmp)
    argv_case("txt format", MKV_STDERR, 2, "txt", tmp)
    n += 8
    argv_case("image only", PGS_STDERR, -1, None, tmp)
    argv_case("unsupported only", UNKNOWN_STDERR, -1, None, tmp)
    argv_case("explicit unsupported", UNKNOWN_STDERR, 2, None, tmp)
    argv_case("mixed no text", MIXED_STDERR, -1, None, tmp)
    n += 4
    return n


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


def ffmpeg_run(ffmpeg: str, *args: str) -> None:
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr


def build_containers(tmp: Path) -> dict[str, Path]:
    es = tmp / "es.srt"
    es.write_text(SRT_ES, encoding="utf-8")
    en_srt = tmp / "en.srt"
    en_srt.write_text(SRT_EN, encoding="utf-8")
    en_ass = tmp / "en.ass"
    en_ass.write_text(ASS_EN, encoding="utf-8")
    multi = tmp / "multi.mkv"
    ffmpeg_run(
        FFMPEG_SYS, "-f", "lavfi", "-i", "testsrc=duration=4:size=320x240:rate=10",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
        "-i", str(es), "-i", str(en_ass),
        "-map", "0:v", "-map", "1:a", "-map", "2", "-map", "3",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-c:s", "copy",
        "-metadata:s:s:0", "language=spa", "-metadata:s:s:0", "title=Spanish (Main)",
        "-disposition:s:0", "default", "-metadata:s:s:1", "language=eng",
        str(multi),
    )
    second = tmp / "second.mkv"
    ffmpeg_run(
        FFMPEG_SYS, "-f", "lavfi", "-i", "testsrc=duration=4:size=320x240:rate=10",
        "-i", str(es), "-i", str(en_srt),
        "-map", "0:v", "-map", "1", "-map", "2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:s", "copy",
        "-metadata:s:s:0", "language=spa", "-metadata:s:s:1", "language=eng",
        "-disposition:s:0", "0", "-disposition:s:1", "default",
        str(second),
    )
    single = tmp / "single.mp4"
    ffmpeg_run(
        FFMPEG_SYS, "-f", "lavfi", "-i", "testsrc=duration=4:size=320x240:rate=10",
        "-i", str(es), "-map", "0:v", "-map", "1",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:s", "mov_text",
        "-metadata:s:s:0", "language=spa", str(single),
    )
    plain = tmp / "plain.mp4"
    ffmpeg_run(
        FFMPEG_SYS, "-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=10",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(plain),
    )
    # The priming container: AAC audio remuxed in, so the shipped
    # static FFmpeg 7.0.2 reports a negative container start.
    audio = tmp / "audio.m4a"
    ffmpeg_run(FFMPEG_SYS, "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
               "-c:a", "aac", str(audio))
    primed = tmp / "primed.mkv"
    ffmpeg_run(
        FFMPEG_SYS, "-f", "lavfi", "-i", "testsrc=duration=4:size=320x240:rate=10",
        "-i", str(audio), "-i", str(es),
        "-map", "0:v", "-map", "1:a", "-map", "2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "copy", "-c:s", "copy",
        str(primed),
    )
    return {"multi": multi, "second": second, "single": single,
            "plain": plain, "primed": primed}


def oracle_extract(ffmpeg: str, media: str, track: EmbeddedTrack | None,
                   output_format: str | None, output_path: str | None,
                   ) -> tuple[str, dict[str, bytes]]:
    service = EmbeddedSubtitleService(ffmpeg_path=ffmpeg)
    try:
        result = service.extract(
            media, track=track, output_path=output_path,
            output_format=output_format,
        )
    except EmbeddedSubtitleError as exc:
        message = str(exc)
        line = f"ERROR {exc.error_type}" + (f" {message}" if message else "")
        return line, {}
    probe = service.probe_tracks(media)
    data = {result.output_path: Path(result.output_path).read_bytes()}
    Path(result.output_path).unlink()
    return render_result(result, probe), data


def real_case(name: str, ffmpeg: str, media_path: Path,
              track_sel: int, output_format: str | None,
              tmp: Path) -> None:
    """Run the same extraction through both implementations on copies."""
    outcomes = []
    for label in ("oracle", "port"):
        work = tmp / f"{name}-{label}"
        work.mkdir()
        media = work / media_path.name
        shutil.copy(media_path, media)
        if label == "oracle":
            service = EmbeddedSubtitleService(ffmpeg_path=ffmpeg)
            track_obj = None
            if track_sel >= 0:
                probe = service.probe_tracks(str(media))
                track_obj = next(
                    t for t in probe.tracks if t.stream_index == track_sel
                )
            line, data = oracle_extract(
                ffmpeg, str(media), track_obj, output_format, None
            )
            # oracle_extract re-probes; paths already absolute & equal.
            outcomes.append((line, data))
        else:
            got = run_port(
                "extract", ffmpeg, str(media), str(track_sel),
                output_format if output_format is not None else "-", "-",
            )
            lines = got.strip().split("\n")
            line = lines[-1]
            data = {}
            if line.startswith("OK"):
                out_path = line.split("out=", 1)[1].split(" format=", 1)[0]
                data[out_path] = Path(out_path).read_bytes()
                Path(out_path).unlink()
            outcomes.append((line, data))
    (o_line, o_data), (p_line, p_data) = outcomes
    # Each side ran in its own directory; canonicalize it away and
    # compare output bytes by file name.
    o_line = o_line.replace(str(tmp / f"{name}-oracle"), "WORK")
    p_line = p_line.replace(str(tmp / f"{name}-port"), "WORK")
    o_bytes = {Path(k).name: v for k, v in o_data.items()}
    p_bytes = {Path(k).name: v for k, v in p_data.items()}
    if o_line != p_line:
        FAILURES.append(f"real {name}: line got {p_line!r} want {o_line!r}")
    elif o_bytes != p_bytes:
        FAILURES.append(f"real {name}: output bytes differ")


def battery_real(tmp: Path) -> int:
    containers = build_containers(tmp)
    n = 0
    for ffmpeg, tag in ((FFMPEG_SYS, "sys"), (FFMPEG_STATIC, "static")):
        if not Path(ffmpeg).exists():
            NOTES.append(f"ffmpeg {tag} not available: {ffmpeg}")
            continue
        real_case(f"multi default {tag}", ffmpeg, containers["multi"], -1, None, tmp)
        real_case(f"multi ass {tag}", ffmpeg, containers["multi"], 3, None, tmp)
        real_case(f"multi ass to srt {tag}", ffmpeg, containers["multi"], 3, "srt", tmp)
        real_case(f"second default {tag}", ffmpeg, containers["second"], -1, None, tmp)
        real_case(f"single mov_text {tag}", ffmpeg, containers["single"], -1, None, tmp)
        real_case(f"plain no tracks {tag}", ffmpeg, containers["plain"], -1, None, tmp)
        real_case(f"multi bad format {tag}", ffmpeg, containers["multi"], -1, "docx", tmp)
        real_case(f"multi txt format {tag}", ffmpeg, containers["multi"], -1, "txt", tmp)
        n += 8
    # Overwrite-the-input refusal (explicit output path).
    for label in ("oracle", "port"):
        work = tmp / f"overwrite-{label}"
        work.mkdir()
        media = work / "copy.mkv"
        shutil.copy(containers["multi"], media)
        if label == "oracle":
            line, _ = oracle_extract(FFMPEG_SYS, str(media), None, None, str(media))
            got_line = line
        else:
            got = run_port("extract", FFMPEG_SYS, str(media), "-1", "-",
                           str(media))
            got_line = got.strip().split("\n")[-1]
        if label == "oracle":
            overwrite_oracle = got_line
        elif got_line != overwrite_oracle:
            FAILURES.append(
                f"real overwrite: got {got_line!r} want {overwrite_oracle!r}"
            )
    n += 1
    # Probe-level refusals.
    for name, target in (
        ("missing", str(tmp / "ghost.mkv")),
        ("bogus", str(tmp / "bogus.mkv")),
        ("loose srt", str(tmp / "es.srt")),
    ):
        if name == "bogus":
            Path(target).write_text("not a media file\n", encoding="utf-8")
        service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG_SYS)
        try:
            service.probe_tracks(target)
            oracle_line = "OK"
        except EmbeddedSubtitleError as exc:
            oracle_line = f"ERROR {exc.error_type}"
        got = run_port("probe", FFMPEG_SYS, target).strip().split("\n")[-1]
        got_line = got if got.startswith("ERROR") else "OK"
        if got_line != oracle_line:
            FAILURES.append(f"probe {name}: got {got_line!r} want {oracle_line!r}")
        n += 1
    # Input refusals compared on the full error line, via extract on
    # both sides. The probe-mode block above only sees the error
    # type (the spike CLI's probe mode prints no message), but the
    # message is GUI surface and part of parity: the fresh critic
    # caught the missing-file branch diverging here (the oracle's
    # isfile check and its "media file not found" wording were not
    # ported). The bogus and loose-srt cases widen two of the
    # type-only probe cases to full lines.
    Path(tmp / "bogus.mkv").write_text("not a media file\n", encoding="utf-8")
    (tmp / "dir.mkv").mkdir()
    (tmp / "plaindir").mkdir()
    for name, target in (
        ("missing file", str(tmp / "ghost.mkv")),
        ("missing bad extension", str(tmp / "ghost.xyz")),
        ("directory with extension", str(tmp / "dir.mkv")),
        ("directory plain", str(tmp / "plaindir")),
        ("bogus media", str(tmp / "bogus.mkv")),
        ("loose srt", str(tmp / "es.srt")),
    ):
        line, _ = oracle_extract(FFMPEG_SYS, target, None, None, None)
        got = run_port("extract", FFMPEG_SYS, target, "-1", "-", "-")
        got_line = got.strip().split("\n")[-1]
        if got_line != line:
            FAILURES.append(f"refusal {name}: got {got_line!r} want {line!r}")
        n += 1
    # The golden priming case, with the shipped static FFmpeg.
    if Path(FFMPEG_STATIC).exists():
        probe = EmbeddedSubtitleService(
            ffmpeg_path=FFMPEG_STATIC
        ).probe_tracks(str(containers["primed"]))
        if probe.container_start_seconds < 0:
            real_case("primed golden", FFMPEG_STATIC, containers["primed"],
                      -1, None, tmp)
            n += 1
            # Sanity: without the offset, 7.0.2 really shifts the cues.
            raw_out = tmp / "raw_shifted.srt"
            subprocess.run(
                [FFMPEG_STATIC, "-hide_banner", "-v", "error", "-y",
                 "-i", str(containers["primed"]), "-map", "0:2",
                 "-c:s", "copy", str(raw_out)],
                capture_output=True, check=True,
            )
            items = SubtitleService().parse_subtitles(
                raw_out.read_text(encoding="utf-8"), "srt"
            )
            if not items or items[0].start_ms != 1023:
                NOTES.append(
                    "counterfactual check: raw 7.0.2 extraction starts at "
                    f"{items[0].start_ms if items else 'none'} ms, expected 1023"
                )
        else:
            NOTES.append(
                "primed container start is not negative under the static "
                f"ffmpeg (got {probe.container_start_seconds}); golden case "
                "reduced to the argv battery"
            )
    return n


def bench() -> dict:
    lines = []
    for i in range(300):
        lines.append(
            f"  Stream #0:{i}(spa): Subtitle: subrip (srt)"
            + (" (default)" if i == 0 else "")
        )
        if i == 0:
            lines.append("    Metadata:\n      title           : Track Zero")
    big = (
        "Input #0, matroska,webm, from 'big.mkv':\n"
        "  Duration: 00:01:00.00, start: -0.023000, bitrate: 800 kb/s\n"
        + "\n".join(lines) + "\n"
    )
    with tempfile.TemporaryDirectory() as td:
        fixture = Path(td) / "big.txt"
        fixture.write_text(big, encoding="utf-8")
        proc = subprocess.run(
            [str(BIN), "benchparse", str(fixture), "25"],
            capture_output=True, text=True, check=True,
        )
        blood_ns = int(proc.stdout.strip().split()[0].split("=")[1])
        durations = []
        for _ in range(25):
            t0 = time.perf_counter_ns()
            probe = parse_probe_stderr(big)
            durations.append(time.perf_counter_ns() - t0)
        assert len(probe.tracks) == 300
        py_ns = int(statistics.median(durations))
        return {
            "parse_streams": 300,
            "parse_blood_median_ms": round(blood_ns / 1e6, 3),
            "parse_python_median_ms": round(py_ns / 1e6, 3),
        }


def main() -> int:
    if not BIN.exists():
        print(f"port binary missing: {BIN} (run: blood build --release)")
        return 2
    counts = {}
    with tempfile.TemporaryDirectory() as td:
        counts["parse"] = battery_parse(Path(td))
    with tempfile.TemporaryDirectory() as td:
        counts["argv"] = battery_argv(Path(td))
    with tempfile.TemporaryDirectory() as td:
        counts["real"] = battery_real(Path(td))
    report = {"counts": counts, "failures": FAILURES, "notes": NOTES}
    if "--bench" in sys.argv:
        report["bench"] = bench()
    (HERE / "parity_d2.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(counts, indent=2))
    for note in NOTES:
        print(f"note: {note}")
    if FAILURES:
        for line in FAILURES[:25]:
            print(f"FAIL: {line}")
        print(f"{len(FAILURES)} parity failures")
        return 1
    print("D2 parity: all cases byte-identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
