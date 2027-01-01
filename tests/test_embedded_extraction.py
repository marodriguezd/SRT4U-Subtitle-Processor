"""Embedded subtitle extraction (D2): probe, extract, CLI and GUI.

Text tracks come out of the container untouched (stream copy when the
native format is a product format); image tracks (PGS, VobSub) are
detected and named but never extracted — they would need OCR, which is
a separate piece. Fixtures are tiny containers generated with FFmpeg
in tmp_path; image tracks cannot be synthesized from text, so they are
covered at the parser level with captured ``ffmpeg -i`` output.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from _waits import _pump_until

from application.services.embedded_subtitle_service import (
    COPYABLE_CODECS,
    OUTPUT_FORMATS,
    EmbeddedProbe,
    EmbeddedSubtitleError,
    EmbeddedSubtitleService,
    EmbeddedTrack,
    parse_probe_stderr,
)
from application.services.subtitle_service import SubtitleService

FFMPEG = shutil.which("ffmpeg")
requires_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not available")
WAIT = 15.0


@pytest.fixture(autouse=True)
def _oracle_only(monkeypatch):
    # The service delegates to the tools binary when one is present
    # (CI builds it into assets/engine); these tests pin the oracle.
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")


SRT_ES = (
    "1\n00:00:01,000 --> 00:00:02,500\nHola mundo.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSegunda línea.\n"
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


def _run_ffmpeg(*args: str) -> None:
    result = subprocess.run(
        [FFMPEG or "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture(scope="module")
def multi_track_mkv(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("embedded")
    es_srt = folder / "es.srt"
    es_srt.write_text(SRT_ES, encoding="utf-8")
    en_ass = folder / "en.ass"
    en_ass.write_text(ASS_EN, encoding="utf-8")
    target = folder / "multi.mkv"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=4:size=320x240:rate=10",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=4",
        "-i",
        str(es_srt),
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
        str(target),
    )
    return target


SRT_EN = (
    "1\n00:00:01,000 --> 00:00:02,500\nHello world.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSecond line.\n"
)


@pytest.fixture(scope="module")
def second_default_mkv(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("embedded_second_default")
    es_srt = folder / "es.srt"
    es_srt.write_text(SRT_ES, encoding="utf-8")
    en_srt = folder / "en.srt"
    en_srt.write_text(SRT_EN, encoding="utf-8")
    target = folder / "second.mkv"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=4:size=320x240:rate=10",
        "-i",
        str(es_srt),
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
        str(target),
    )
    return target


@pytest.fixture(scope="module")
def no_track_mp4(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("embedded_plain")
    target = folder / "plain.mp4"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=2:size=320x240:rate=10",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(target),
    )
    return target


def _cue_tuples(items):
    return [(item.start_ms, item.end_ms, item.text) for item in items]


# Probe parsing (pure)


def test_parse_mkv_stderr_reads_language_title_and_default():
    probe = parse_probe_stderr(MKV_STDERR)
    assert [track.codec for track in probe.tracks] == ["subrip", "ass"]
    first, second = probe.tracks
    assert first.stream_index == 2
    assert first.language == "spa"
    assert first.title == "Spanish (Main)"
    assert first.is_default is True
    assert first.kind == "text"
    assert first.native_format == "srt"
    assert second.language == "eng"
    assert second.is_default is False
    assert probe.default_text_track() is first


def test_parse_mp4_stderr_handles_stream_ids_and_mov_text():
    probe = parse_probe_stderr(MP4_STDERR)
    assert len(probe.tracks) == 1
    track = probe.tracks[0]
    assert track.stream_index == 1
    assert track.codec == "mov_text"
    assert track.language == "spa"
    assert track.is_default is True
    assert track.native_format == "srt"


def test_parse_stderr_classifies_image_tracks_without_hiding_them():
    probe = parse_probe_stderr(PGS_STDERR)
    assert [track.kind for track in probe.tracks] == ["image", "image"]
    assert probe.text_tracks == []
    assert probe.image_tracks == probe.tracks
    assert probe.unsupported_tracks == []
    assert probe.default_text_track() is None


def test_parse_stderr_default_can_be_the_second_text_track():
    probe = parse_probe_stderr(SECOND_DEFAULT_STDERR)
    assert [track.is_default for track in probe.tracks] == [False, True]
    default = probe.default_text_track()
    assert default is not None
    assert default.language == "eng"
    assert default is probe.tracks[1]


def test_parse_stderr_reads_codecs_ffmpeg_decodes_from_text():
    probe = parse_probe_stderr(DECODED_TEXT_STDERR)
    assert [track.codec for track in probe.tracks] == [
        "dvb_teletext",
        "eia_608",
        "stl",
        "tx3g",
    ]
    assert all(track.kind == "text" for track in probe.tracks)
    assert all(track.native_format == "srt" for track in probe.tracks)
    assert probe.unsupported_tracks == []


TEXT_CODEC_STDERR = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'legacy.mov':
  Duration: 00:00:04.00, start: 0.000000, bitrate: 35 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), 31 kb/s
  Stream #0:1[0x2](spa): Subtitle: text (text / 0x74786574) (default)
"""


def test_parse_stderr_text_codec_converts_to_srt_never_txt():
    probe = parse_probe_stderr(TEXT_CODEC_STDERR)
    assert len(probe.tracks) == 1
    track = probe.tracks[0]
    assert track.codec == "text"
    assert track.kind == "text"
    # FFmpeg has no text muxer: the declared native outcome is an SRT
    # conversion, and no surface may offer txt as an output format.
    assert track.native_format == "srt"
    assert "text" not in COPYABLE_CODECS
    assert "txt" not in OUTPUT_FORMATS


def test_parse_stderr_without_subtitle_streams_is_empty():
    probe = parse_probe_stderr(NO_SUBS_STDERR)
    assert probe.tracks == []


NEGATIVE_START_STDERR = """\
Input #0, matroska,webm, from 'primed.mkv':
  Duration: 00:00:04.02, start: -0.023000, bitrate: 106 kb/s
  Stream #0:0: Video: h264 (High), yuv420p(tv, progressive), 320x240, 10 fps
  Stream #0:1(spa): Subtitle: subrip (srt) (default)
"""


def test_parse_stderr_reads_a_negative_container_start():
    probe = parse_probe_stderr(NEGATIVE_START_STDERR)
    assert probe.container_start_seconds == pytest.approx(-0.023)


def test_parse_stderr_container_start_defaults_to_zero():
    assert parse_probe_stderr(MKV_STDERR).container_start_seconds == 0.0
    assert parse_probe_stderr("").container_start_seconds == 0.0


def test_describe_names_codec_language_title_and_default():
    track = EmbeddedTrack(
        stream_index=2,
        codec="subrip",
        language="spa",
        title="Spanish (Main)",
        is_default=True,
    )
    assert track.describe() == 'subrip · spa · "Spanish (Main)" · default'


# Service over generated containers


@requires_ffmpeg
def test_probe_tracks_on_a_real_container(multi_track_mkv):
    probe = EmbeddedSubtitleService().probe_tracks(str(multi_track_mkv))
    assert [track.codec for track in probe.text_tracks] == ["subrip", "ass"]
    default = probe.default_text_track()
    assert default is not None
    assert default.language == "spa"
    assert default.title == "Spanish (Main)"


@requires_ffmpeg
def test_extract_default_track_copies_the_native_srt(multi_track_mkv, tmp_path):
    target = tmp_path / "copy.mkv"
    shutil.copy(multi_track_mkv, target)
    result = EmbeddedSubtitleService().extract(str(target))
    assert result.lossless is True
    assert result.output_format == "srt"
    assert result.output_path == str(tmp_path / "copy_extracted_0.srt")
    content = Path(result.output_path).read_text(encoding="utf-8")
    items = SubtitleService().parse_subtitles(content, "srt")
    assert _cue_tuples(items) == [
        (1000, 2500, "Hola mundo."),
        (3000, 4000, "Segunda línea."),
    ]


@requires_ffmpeg
def test_extract_ass_track_keeps_the_ass_document(multi_track_mkv, tmp_path):
    target = tmp_path / "copy.mkv"
    shutil.copy(multi_track_mkv, target)
    service = EmbeddedSubtitleService()
    ass_track = service.probe_tracks(str(target)).text_tracks[1]
    result = service.extract(str(target), track=ass_track)
    assert result.output_path.endswith("_extracted_1.ass")
    content = Path(result.output_path).read_text(encoding="utf-8")
    assert "[Events]" in content
    assert "Hello world." in content
    assert "Dialogue: 0,0:00:01.00,0:00:02.50" in content


@requires_ffmpeg
def test_extract_forced_format_converts_and_declares_it(multi_track_mkv, tmp_path):
    target = tmp_path / "copy.mkv"
    shutil.copy(multi_track_mkv, target)
    service = EmbeddedSubtitleService()
    ass_track = service.probe_tracks(str(target)).text_tracks[1]
    result = service.extract(str(target), track=ass_track, output_format="srt")
    assert result.lossless is False
    assert result.output_format == "srt"
    content = Path(result.output_path).read_text(encoding="utf-8")
    items = SubtitleService().parse_subtitles(content, "srt")
    # The subrip encoder keeps the ASS font size as <font> tags; the
    # dialogue itself must survive the conversion.
    assert len(items) == 2
    assert "Hello world." in items[0].text
    assert "Second line." in items[1].text
    assert [(item.start_ms, item.end_ms) for item in items] == [
        (1000, 2500),
        (3000, 4000),
    ]


@requires_ffmpeg
def test_extract_single_text_track_uses_the_plain_default_name(tmp_path):
    source = tmp_path / "only.srt"
    source.write_text(SRT_ES, encoding="utf-8")
    target = tmp_path / "single.mp4"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=4:size=320x240:rate=10",
        "-i",
        str(source),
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
        str(target),
    )
    result = EmbeddedSubtitleService().extract(str(target))
    assert result.output_path == str(tmp_path / "single_extracted.srt")
    assert result.lossless is False
    items = SubtitleService().parse_subtitles(
        Path(result.output_path).read_text(encoding="utf-8"), "srt"
    )
    assert _cue_tuples(items)[0] == (1000, 2500, "Hola mundo.")


@requires_ffmpeg
def test_extract_prefers_the_default_when_it_is_the_second_track(
    second_default_mkv, tmp_path
):
    target = tmp_path / "copy.mkv"
    shutil.copy(second_default_mkv, target)
    service = EmbeddedSubtitleService()
    probe = service.probe_tracks(str(target))
    assert [track.is_default for track in probe.text_tracks] == [False, True]
    result = service.extract(str(target))
    assert result.track == probe.text_tracks[1]
    assert result.track.language == "eng"
    assert result.output_path == str(tmp_path / "copy_extracted_1.srt")
    items = SubtitleService().parse_subtitles(
        Path(result.output_path).read_text(encoding="utf-8"), "srt"
    )
    assert _cue_tuples(items)[0] == (1000, 2500, "Hello world.")


@requires_ffmpeg
def test_extract_without_any_track_is_a_typed_error(no_track_mp4):
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        EmbeddedSubtitleService().extract(str(no_track_mp4))
    assert excinfo.value.error_type == "no_subtitle_tracks"


def test_extract_image_only_container_names_the_image_tracks(monkeypatch, tmp_path):
    service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG or "ffmpeg")
    fake = EmbeddedProbe(
        tracks=[
            EmbeddedTrack(stream_index=2, codec="hdmv_pgs_subtitle", language="eng")
        ]
    )
    monkeypatch.setattr(service, "probe_tracks", lambda _path: fake)
    media = tmp_path / "bluray.mkv"
    media.write_bytes(b"placeholder")
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        service.extract(str(media))
    assert excinfo.value.error_type == "no_text_tracks"
    assert "hdmv_pgs_subtitle" in str(excinfo.value)
    assert "OCR" in str(excinfo.value)


def test_extract_unsupported_only_container_never_blames_ocr(monkeypatch, tmp_path):
    service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG or "ffmpeg")
    fake = EmbeddedProbe(
        tracks=[EmbeddedTrack(stream_index=2, codec="arib_caption", language="jpn")]
    )
    monkeypatch.setattr(service, "probe_tracks", lambda _path: fake)
    media = tmp_path / "broadcast.mkv"
    media.write_bytes(b"placeholder")
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        service.extract(str(media))
    assert excinfo.value.error_type == "no_text_tracks"
    message = str(excinfo.value)
    assert "arib_caption" in message
    assert "OCR" not in message


def test_extract_explicit_unsupported_track_never_blames_ocr(monkeypatch, tmp_path):
    service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG or "ffmpeg")
    track = EmbeddedTrack(stream_index=2, codec="arib_caption", language="jpn")
    fake = EmbeddedProbe(tracks=[track])
    monkeypatch.setattr(service, "probe_tracks", lambda _path: fake)
    media = tmp_path / "broadcast.mkv"
    media.write_bytes(b"placeholder")
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        service.extract(str(media), track=track)
    assert excinfo.value.error_type == "no_text_tracks"
    message = str(excinfo.value)
    assert "arib_caption" in message
    assert "OCR" not in message


def _capture_extraction_cmd(monkeypatch, tmp_path, container_start, codec="subrip"):
    """Run extract() against a stubbed subprocess and capture the argv."""
    from types import SimpleNamespace

    import application.services.embedded_subtitle_service as embedded_module

    service = EmbeddedSubtitleService(ffmpeg_path="ffmpeg")
    track = EmbeddedTrack(stream_index=2, codec=codec, is_default=True)
    fake_probe = EmbeddedProbe(tracks=[track], container_start_seconds=container_start)
    monkeypatch.setattr(service, "probe_tracks", lambda _path: fake_probe)
    captured = {}

    def fake_run(cmd, **_kwargs):
        captured["cmd"] = cmd
        Path(cmd[-1]).write_text("stub\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    stub = SimpleNamespace(
        run=fake_run,
        PIPE=subprocess.PIPE,
        DEVNULL=subprocess.DEVNULL,
        TimeoutExpired=subprocess.TimeoutExpired,
    )
    monkeypatch.setattr(embedded_module, "subprocess", stub)
    media = tmp_path / "clip.mkv"
    media.write_bytes(b"placeholder")
    result = service.extract(str(media))
    return captured["cmd"], result


def test_extraction_cancels_a_negative_container_start(monkeypatch, tmp_path):
    cmd, result = _capture_extraction_cmd(monkeypatch, tmp_path, -0.023)
    assert result.lossless is True
    flag = cmd.index("-output_ts_offset")
    assert cmd[flag + 1] == "-0.023000"


@pytest.mark.parametrize("start", [0.0, 5.0])
def test_extraction_adds_no_offset_for_non_negative_starts(
    monkeypatch, tmp_path, start
):
    cmd, _result = _capture_extraction_cmd(monkeypatch, tmp_path, start)
    assert "-output_ts_offset" not in cmd


def test_extraction_converts_a_text_codec_track_to_srt(monkeypatch, tmp_path):
    cmd, result = _capture_extraction_cmd(monkeypatch, tmp_path, 0.0, codec="text")
    assert result.output_format == "srt"
    assert result.lossless is False
    assert result.output_path.endswith("_extracted.srt")
    codec_flag = cmd.index("-c:s")
    assert cmd[codec_flag + 1] == "subrip"


def test_probe_rejects_missing_and_non_media_files(tmp_path):
    service = EmbeddedSubtitleService(ffmpeg_path=FFMPEG or "ffmpeg")
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        service.probe_tracks(str(tmp_path / "missing.mkv"))
    assert excinfo.value.error_type == "invalid_file"
    bogus = tmp_path / "bogus.mkv"
    bogus.write_text("not a media file\n", encoding="utf-8")
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        service.probe_tracks(str(bogus))
    assert excinfo.value.error_type == "invalid_file"
    subtitle = tmp_path / "loose.srt"
    subtitle.write_text(SRT_ES, encoding="utf-8")
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        service.probe_tracks(str(subtitle))
    assert excinfo.value.error_type == "invalid_file"


@requires_ffmpeg
def test_extract_never_overwrites_the_input(multi_track_mkv, tmp_path):
    target = tmp_path / "copy.mkv"
    shutil.copy(multi_track_mkv, target)
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        EmbeddedSubtitleService().extract(str(target), output_path=str(target))
    assert excinfo.value.error_type == "invalid_output"


@requires_ffmpeg
def test_extract_rejects_an_unknown_output_format(multi_track_mkv):
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        EmbeddedSubtitleService().extract(str(multi_track_mkv), output_format="docx")
    assert excinfo.value.error_type == "invalid_format"


@requires_ffmpeg
def test_extract_rejects_the_retired_txt_output_format(multi_track_mkv):
    with pytest.raises(EmbeddedSubtitleError) as excinfo:
        EmbeddedSubtitleService().extract(str(multi_track_mkv), output_format="txt")
    assert excinfo.value.error_type == "invalid_format"


# CLI


@requires_ffmpeg
def test_cli_list_prints_every_track(multi_track_mkv, capsys):
    import application.cli as cli

    assert cli.main(["extract", str(multi_track_mkv), "--list"]) == 0
    out = capsys.readouterr().out
    assert "[0] stream" in out
    assert "subrip" in out
    assert "ass" in out
    assert "Spanish (Main)" in out


@requires_ffmpeg
def test_cli_list_stats_json_is_structured(multi_track_mkv, capsys):
    import application.cli as cli

    rc = cli.main(["extract", str(multi_track_mkv), "--list", "--stats-json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert [track["codec"] for track in payload["tracks"]] == ["subrip", "ass"]
    assert payload["tracks"][0]["title"] == "Spanish (Main)"


@requires_ffmpeg
def test_cli_extracts_the_default_track(multi_track_mkv, tmp_path, capsys):
    import application.cli as cli

    target = tmp_path / "copy.mkv"
    shutil.copy(multi_track_mkv, target)
    rc = cli.main(["extract", str(target), "--no-history"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "OK " in captured.out
    assert "container default" in captured.err
    output = tmp_path / "copy_extracted_0.srt"
    assert output.exists()


@requires_ffmpeg
def test_cli_extracts_the_chosen_track_and_format(multi_track_mkv, tmp_path, capsys):
    import application.cli as cli

    target = tmp_path / "copy.mkv"
    shutil.copy(multi_track_mkv, target)
    output = tmp_path / "chosen.srt"
    rc = cli.main(
        [
            "extract",
            str(target),
            "--track",
            "1",
            "--format",
            "srt",
            "--output",
            str(output),
            "--no-history",
        ]
    )
    assert rc == 0
    capsys.readouterr()
    items = SubtitleService().parse_subtitles(output.read_text(encoding="utf-8"), "srt")
    assert len(items) == 2
    assert "Hello world." in items[0].text
    assert "Second line." in items[1].text


def test_cli_rejects_txt_as_an_invalid_format_choice(multi_track_mkv, capsys):
    import application.cli as cli

    # argparse refuses the retired choice (exit 2) before any extraction
    # is attempted; it must not surface as an extraction failure.
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["extract", str(multi_track_mkv), "--format", "txt"])
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


@requires_ffmpeg
def test_cli_rejects_an_out_of_range_track(multi_track_mkv, capsys):
    import application.cli as cli

    rc = cli.main(["extract", str(multi_track_mkv), "--track", "9", "--no-history"])
    assert rc == 2
    assert "does not exist" in capsys.readouterr().err


@requires_ffmpeg
def test_cli_reports_a_container_without_tracks(no_track_mp4, capsys):
    import application.cli as cli

    rc = cli.main(["extract", str(no_track_mp4), "--no-history"])
    assert rc == 2
    assert "no_subtitle_tracks" in capsys.readouterr().err


@requires_ffmpeg
def test_cli_records_the_extraction_in_history(multi_track_mkv, tmp_path, capsys):
    import application.cli as cli

    target = tmp_path / "copy.mkv"
    shutil.copy(multi_track_mkv, target)
    db_path = tmp_path / "history.db"
    rc = cli.main(["extract", str(target), "--db", str(db_path)])
    assert rc == 0
    capsys.readouterr()
    from application.services.history_store import HistoryStore

    with HistoryStore(db_path) as store:
        rows = store.recent_runs(limit=5, operation="extraction")
    assert len(rows) == 1
    assert rows[0]["success"] == 1
    assert rows[0]["provider"] == "ffmpeg"


# GUI (Convert page card)


@pytest.fixture
def window(qtbot, qapp):
    from application.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qapp.processEvents()
    yield win
    io_worker = getattr(win, "_io_worker", None)
    if io_worker is not None and io_worker.isRunning():
        io_worker.wait(int(WAIT * 1000))
    win.close()
    qapp.processEvents()


@pytest.fixture
def gui_boxes(monkeypatch):
    from application.ui import main_window as main_window_module

    shown = {"warning": [], "information": [], "critical": []}
    for name in shown:
        monkeypatch.setattr(
            main_window_module.ThemedMessageBox,
            name,
            lambda *args, _name=name, **kwargs: shown[_name].append(args[1:]),
        )
    return shown


def test_gui_extract_format_combo_offers_no_txt(window):
    values = [
        window.cb_extract_format.itemData(index)
        for index in range(window.cb_extract_format.count())
    ]
    assert values == ["", "srt", "vtt", "ass"]


@requires_ffmpeg
def test_gui_probe_populates_the_track_combo(
    window, gui_boxes, qapp, monkeypatch, multi_track_mkv
):
    from application.ui import main_window as main_window_module

    monkeypatch.setattr(
        main_window_module,
        "ask_open_file",
        lambda *args, **kwargs: str(multi_track_mkv),
    )
    window._choose_extract_file()
    assert _pump_until(qapp, lambda: window.cb_extract_track.count() == 2)
    assert gui_boxes["warning"] == []
    assert window.cb_extract_track.currentData() == 2
    assert window.cb_extract_track.isEnabled()
    assert window.btn_run_extract.isEnabled()


@requires_ffmpeg
def test_gui_extract_writes_the_output_file(
    window, gui_boxes, qapp, monkeypatch, multi_track_mkv, tmp_path
):
    from application.ui import main_window as main_window_module

    target = tmp_path / "gui.mkv"
    shutil.copy(multi_track_mkv, target)
    monkeypatch.setattr(
        main_window_module,
        "ask_open_file",
        lambda *args, **kwargs: str(target),
    )
    window._choose_extract_file()
    assert _pump_until(qapp, lambda: window.extract_probe is not None)
    window._run_extract()
    assert _pump_until(qapp, lambda: bool(gui_boxes["information"]))
    assert gui_boxes["critical"] == []
    output = tmp_path / "gui_extracted_0.srt"
    assert output.exists()
    assert window.saved_output_path == str(output)


def test_gui_image_only_probe_warns_and_keeps_the_cta_disabled(
    window, gui_boxes, qapp, monkeypatch, tmp_path
):
    from application.services.i18n_service import t
    from application.ui import main_window as main_window_module

    media = tmp_path / "bluray.mkv"
    media.write_bytes(b"placeholder")
    fake = EmbeddedProbe(
        tracks=[
            EmbeddedTrack(stream_index=2, codec="hdmv_pgs_subtitle", language="eng")
        ]
    )
    monkeypatch.setattr(window.embedded_service, "probe_tracks", lambda _path: fake)
    monkeypatch.setattr(
        main_window_module,
        "ask_open_file",
        lambda *args, **kwargs: str(media),
    )
    window._choose_extract_file()
    assert _pump_until(qapp, lambda: bool(gui_boxes["warning"]))
    assert not window.btn_run_extract.isEnabled()
    assert not window.lbl_extract_image_note.isHidden()
    warnings = gui_boxes["warning"]
    assert warnings and warnings[0][1] == t("extract.image_only_desc")


@requires_ffmpeg
def test_gui_extract_declares_the_conversion_on_success(
    window, gui_boxes, qapp, monkeypatch, tmp_path
):
    from application.services.i18n_service import t
    from application.ui import main_window as main_window_module

    source = tmp_path / "only.srt"
    source.write_text(SRT_ES, encoding="utf-8")
    target = tmp_path / "single.mp4"
    _run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=4:size=320x240:rate=10",
        "-i",
        str(source),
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
        str(target),
    )
    monkeypatch.setattr(
        main_window_module,
        "ask_open_file",
        lambda *args, **kwargs: str(target),
    )
    window._choose_extract_file()
    assert _pump_until(qapp, lambda: window.extract_probe is not None)
    window._run_extract()
    assert _pump_until(qapp, lambda: bool(gui_boxes["information"]))
    assert gui_boxes["critical"] == []
    output = tmp_path / "single_extracted.srt"
    assert output.exists()
    info = gui_boxes["information"]
    assert info and info[0][1] == t("extract.success_converted", path=str(output))
