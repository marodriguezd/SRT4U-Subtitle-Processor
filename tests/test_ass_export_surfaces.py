"""D7: pipeline and standalone transcription export ASS on every surface.

The structural guarantee under test: the ASS that leaves the pipeline or
the transcription service is byte-identical to ``SubtitleService``'s
``format_output`` for the same items — there is no second ASS writer.
"""

from pathlib import Path

import pytest
from _waits import _wait_job
from fastapi.testclient import TestClient

from application.api.app import create_app
from application.api.jobs import JobManager
from application.services.media_pipeline import (
    MediaPipeline,
    PipelineConfig,
    PipelineConfigError,
)
from application.services.subtitle_service import SubtitleService
from application.services.transcription_cohere import MODEL_ID
from application.services.transcription_models import (
    TranscriptionMetrics,
    TranscriptionResult,
    TranscriptionSegment,
)
from application.services.transcription_providers import TranscriptionError
from application.services.transcription_service import TranscriptionService

SAMPLE_SRT = (
    "1\n00:00:00,000 --> 00:00:01,500\nHello world\n\n"
    "2\n00:00:02,000 --> 00:00:03,500\nSecond line\n"
)


@pytest.fixture
def api_client():
    app = create_app(job_manager=JobManager(max_workers=2))
    with TestClient(app) as test_client:
        yield test_client


def _expected(fmt: str) -> str:
    service = SubtitleService()
    items = service.parse_subtitles(SAMPLE_SRT, "srt")
    return service.format_output(items, fmt)


def _transcription_result() -> TranscriptionResult:
    segments = [
        TranscriptionSegment(1, 0, 1500, "hola mundo"),
        TranscriptionSegment(2, 2000, 3500, "segunda línea"),
    ]
    return TranscriptionResult(
        segments=segments,
        language="es",
        duration_ms=4000,
        model="fake",
        processing_time_ms=2000,
        metrics=TranscriptionMetrics.build(
            provider="fake",
            model="fake",
            source_language="es",
            segments=segments,
            media_duration_ms=4000,
            processing_duration_ms=2000,
        ),
    )


def test_pipeline_config_accepts_ass_and_rejects_unknown(tmp_path):
    src = tmp_path / "in.srt"
    src.write_text(SAMPLE_SRT, encoding="utf-8")
    config = PipelineConfig(input_media=str(src), output_format="ass")
    assert config.validate() is config
    with pytest.raises(PipelineConfigError) as exc_info:
        PipelineConfig(input_media=str(src), output_format="docx").validate()
    assert "(use srt, vtt or ass)" in str(exc_info.value)


def test_pipeline_export_ass_is_format_output(tmp_path):
    src = tmp_path / "in.srt"
    src.write_text(SAMPLE_SRT, encoding="utf-8")
    out = tmp_path / "out.ass"
    config = PipelineConfig(
        input_media=str(src),
        output_subtitle=str(out),
        clean_enabled=False,
        qa_enabled=False,
        output_format="ass",
    )
    result = MediaPipeline().run(config)
    assert result.success
    content = out.read_text(encoding="utf-8")
    assert content == _expected("ass")
    assert content.startswith("[Script Info]")
    # Decision 2-A: the exported ASS never carries a PlayRes block.
    assert "PlayRes" not in content


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_pipeline_srt_vtt_output_unchanged(tmp_path, fmt):
    src = tmp_path / "in.srt"
    src.write_text(SAMPLE_SRT, encoding="utf-8")
    out = tmp_path / f"out.{fmt}"
    config = PipelineConfig(
        input_media=str(src),
        output_subtitle=str(out),
        clean_enabled=False,
        qa_enabled=False,
        output_format=fmt,
    )
    result = MediaPipeline().run(config)
    assert result.success
    assert out.read_text(encoding="utf-8") == _expected(fmt)


def test_transcription_render_ass_is_format_output():
    result = _transcription_result()
    service = TranscriptionService()
    rendered = service.render(result, "ass")
    expected = SubtitleService().format_output(result.to_subtitle_items(), "ass")
    assert rendered == expected
    assert rendered.startswith("[Script Info]")
    assert "PlayRes" not in rendered
    with pytest.raises(TranscriptionError):
        service.render(result, "docx")


def test_cli_choices_include_ass():
    from application import cli

    parser = cli._build_parser()
    args = parser.parse_args(["pipeline", "in.srt", "--format", "ass"])
    assert args.target_format == "ass"
    args = parser.parse_args(["transcribe", "in.mp4", "--format", "ass"])
    assert args.target_format == "ass"
    with pytest.raises(SystemExit):
        parser.parse_args(["pipeline", "in.srt", "--format", "docx"])


def test_cli_pipeline_output_help_uses_format_placeholder():
    from application import cli

    parser = cli._build_parser()
    subparsers = next(
        action
        for action in parser._actions
        if isinstance(getattr(action, "choices", None), dict)
    )
    pipeline_parser = subparsers.choices["pipeline"]
    output_action = next(
        action
        for action in pipeline_parser._actions
        if "--output" in action.option_strings
    )
    # The default output suffix follows --format, so the help names the placeholder.
    assert "*_pipeline.<format>" in output_action.help
    assert "srt/vtt" not in output_action.help


def test_cli_pipeline_writes_ass(tmp_path):
    from application import cli

    src = tmp_path / "in.srt"
    src.write_text(SAMPLE_SRT, encoding="utf-8")
    out = tmp_path / "out.ass"
    code = cli.main(
        [
            "pipeline",
            str(src),
            "--format",
            "ass",
            "-o",
            str(out),
            "--no-clean",
            "--no-history",
        ]
    )
    assert code == 0
    content = out.read_text(encoding="utf-8")
    assert content.startswith("[Script Info]")
    assert content == _expected("ass")


def test_api_pipeline_ass_job(api_client):
    response = api_client.post(
        "/api/v1/pipeline",
        files={"file": ("in.srt", SAMPLE_SRT, "text/plain")},
        data={"clean": "false", "output_format": "ass"},
    )
    assert response.status_code == 202
    job = _wait_job(api_client, response.json()["job_id"])
    assert job["status"] == "completed"
    assert job["result"]["success"] is True
    assert job["result"]["output_content"] == _expected("ass")


def test_api_pipeline_rejects_unknown_format(api_client):
    response = api_client.post(
        "/api/v1/pipeline",
        files={"file": ("in.srt", SAMPLE_SRT, "text/plain")},
        data={"output_format": "docx"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "output_format must be srt, vtt or ass"


def test_api_transcribe_accepts_ass_and_rejects_unknown(api_client):
    accepted = api_client.post(
        "/api/v1/transcribe",
        files={"file": ("clip.mp4", b"x", "video/mp4")},
        data={"model": MODEL_ID, "output_format": "ass"},
    )
    assert accepted.status_code == 202
    rejected = api_client.post(
        "/api/v1/transcribe",
        files={"file": ("clip.mp4", b"x", "video/mp4")},
        data={"model": MODEL_ID, "output_format": "docx"},
    )
    assert rejected.status_code == 422
    assert rejected.json()["detail"] == "output_format must be srt, vtt or ass"


def test_gui_format_combos_offer_ass(qtbot):
    from application.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    for combo in (win.cb_transcribe_format, win.cb_pipeline_format):
        assert [combo.itemData(i) for i in range(combo.count())] == [
            "srt",
            "vtt",
            "ass",
        ]


def test_gui_transcribe_completion_writes_ass(qtbot, tmp_path):
    from application.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"\x00fake")
    win.current_media_path = str(media)
    win.cb_transcribe_format.setCurrentIndex(2)
    result = _transcription_result()
    win._on_transcribe_completed(result)
    assert win.saved_output_path.endswith("_transcribed.ass")
    content = Path(win.saved_output_path).read_text(encoding="utf-8")
    assert content == TranscriptionService().render(result, "ass")


def test_gui_language_refresh_labels_ass_item(qtbot):
    from application.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    original = win.i18n.current_language
    try:
        win._apply_language_choice("en")
        expected = "Advanced SubStation Subtitle"
        assert win.cb_transcribe_format.itemText(2) == expected
        assert win.cb_pipeline_format.itemText(2) == expected
    finally:
        win._apply_language_choice(original)
