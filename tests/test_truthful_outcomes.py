"""Regression tests for the audit's three "silent lie" findings (tanda 1).

- A subtitle file with text but no readable cue must not report success.
- An ASS round trip must not scramble style fields when the source file
  declares a different ``Format:`` order.
- ``srt4u benchmark`` must exit non-zero when any run failed.
"""

import argparse
from types import SimpleNamespace

from application.cli import _run_benchmark
from application.services import ass_utils
from application.services.subtitle_service import SubtitleService

GARBAGE = "This is not a subtitle file.\nJust prose, no timecodes at all.\n"


def test_garbage_srt_records_a_no_cues_issue():
    service = SubtitleService()
    items = service.parse_subtitles(GARBAGE, "srt")
    assert items == []
    assert [issue.kind for issue in service.last_parse_issues] == ["no_cues_found"]


def test_structurally_valid_vtt_without_cues_records_no_issue():
    # Header + an unterminated NOTE block: a real WebVTT file whose cues
    # are legitimately absent (the D3 behaviour), not an unreadable file.
    service = SubtitleService()
    vtt = "WEBVTT\n\nNOTE\nmulti line\n00:00:00.500 --> 00:00:00.600\nbody\n"
    assert service.parse_subtitles(vtt, "vtt") == []
    assert service.last_parse_issues == []


def test_garbage_vtt_without_header_records_the_issue():
    service = SubtitleService()
    assert service.parse_subtitles(GARBAGE, "vtt") == []
    assert [issue.kind for issue in service.last_parse_issues] == ["no_cues_found"]


def test_empty_content_records_no_issue():
    service = SubtitleService()
    assert service.parse_subtitles("", "srt") == []
    assert service.last_parse_issues == []
    assert service.parse_subtitles("  \n\n", "srt") == []
    assert service.last_parse_issues == []


def test_garbage_file_does_not_report_success(tmp_path):
    path = tmp_path / "garbage.srt"
    path.write_text(GARBAGE, encoding="utf-8")
    result = SubtitleService().process_subtitles(
        file_path=str(path), do_clean=False, do_translate=False
    )
    assert result.success is False
    assert [issue.kind for issue in result.parse_issues] == ["no_cues_found"]


def test_empty_file_still_reports_success(tmp_path):
    path = tmp_path / "empty.srt"
    path.write_text("", encoding="utf-8")
    result = SubtitleService().process_subtitles(
        file_path=str(path), do_clean=False, do_translate=False
    )
    assert result.success is True
    assert result.parse_issues == []


REORDERED_ASS = """[Script Info]
Title: Reordered styles
ScriptType: v4.00+

[V4+ Styles]
Format: Name, Fontname, Fontsize, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding, PrimaryColour, SecondaryColour, OutlineColour, BackColour
Style: Default,Arial,28,-1,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1,&H0000FFFF,&H000000FF,&H00000000,&H00000000

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Hello
"""


def test_ass_style_fields_survive_a_reordered_format_line():
    definitions = ass_utils.parse_style_definitions(REORDERED_ASS)
    body = definitions["Default"]
    fields = [field.strip() for field in ass_utils.STYLE_FORMAT.split(",")]
    values = dict(zip(fields[1:], body.split(","), strict=True))
    assert values["Fontname"] == "Arial"
    assert values["Fontsize"] == "28"
    assert values["Bold"] == "-1"
    assert values["PrimaryColour"] == "&H0000FFFF"
    assert values["SecondaryColour"] == "&H000000FF"
    assert values["Alignment"] == "2"


def test_ass_canonical_format_round_trips_unchanged():
    content = (
        "[V4+ Styles]\n"
        f"Format: {ass_utils.STYLE_FORMAT}\n"
        f"Style: Default,{ass_utils.FALLBACK_STYLE_BODY}\n"
    )
    definitions = ass_utils.parse_style_definitions(content)
    assert definitions["Default"] == ass_utils.FALLBACK_STYLE_BODY


def _benchmark_args() -> argparse.Namespace:
    return argparse.Namespace(
        providers="google",
        runs=1,
        max_retries=0,
        dataset="unused.json",
        source_language="en",
        target_language="es",
        include_texts=False,
        no_fallback=True,
        output=None,
        output_csv=None,
        store=False,
        db=None,
    )


def _run_benchmark_with(monkeypatch, run_successes):
    import application.services.translation_benchmark as benchmark_module

    report = SimpleNamespace(
        runs=[SimpleNamespace(success=ok) for ok in run_successes],
        dataset_size=1,
        benchmark_id="bench-test",
        to_json=lambda: "{}",
        to_csv=lambda: "",
    )

    class _FakeBenchmark:
        def __init__(self, config, translation_service=None):
            pass

        def run(self, cues):
            return report

    monkeypatch.setattr(benchmark_module, "TranslationBenchmark", _FakeBenchmark)
    monkeypatch.setattr(
        benchmark_module, "load_benchmark_dataset", lambda path: {"cues": ["cue"]}
    )
    parser = argparse.ArgumentParser()
    return _run_benchmark(_benchmark_args(), parser)


def test_benchmark_exit_code_is_zero_when_all_runs_succeed(monkeypatch):
    assert _run_benchmark_with(monkeypatch, [True, True]) == 0


def test_benchmark_exit_code_is_one_when_a_run_failed(monkeypatch):
    assert _run_benchmark_with(monkeypatch, [True, False]) == 1
