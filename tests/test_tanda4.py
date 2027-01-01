"""Regression tests for the pipeline fixes (audit tanda 4).

- ``MediaPipeline.run`` honours its contract: an unexpected stage
  exception comes back as a failed result, never as a raised exception.
- The transcribe page applies the availability verdict to its start
  button (the Cohere check itself runs inline: it is a platform probe).
"""

from application.services.media_pipeline import MediaPipeline, PipelineConfig
from application.ui.main_window import MainWindow

CLEAN_SRT = "1\n00:00:01,000 --> 00:00:02,000\nHello world\n"


def test_pipeline_run_wraps_unexpected_stage_exceptions(tmp_path, monkeypatch):
    source = tmp_path / "in.srt"
    source.write_text(CLEAN_SRT, encoding="utf-8")
    pipeline = MediaPipeline()

    def _boom(self, config, result, items):
        raise ValueError("secret detail from deep inside")

    monkeypatch.setattr(MediaPipeline, "_stage_clean", _boom)
    config = PipelineConfig(
        input_media=str(source),
        output_subtitle=str(tmp_path / "out.srt"),
        clean_enabled=True,
        qa_enabled=False,
    )
    result = pipeline.run(config)
    assert result.success is False
    assert result.failed_stage == "cleaning"
    (error,) = result.errors
    assert error["stage"] == "cleaning"
    assert error["error_type"] == "internal_error"
    assert "secret detail" not in error["message"]
    stage = next(s for s in result.stages if s.name == "cleaning")
    assert stage.status == "failed"


def test_transcribe_page_applies_availability(qtbot, qapp):
    window = MainWindow()
    qtbot.addWidget(window)
    window._on_transcribe_availability(False)
    assert not window.btn_start_transcribe.isEnabled()
    window._on_transcribe_availability(True)
    assert window.btn_start_transcribe.isEnabled()
