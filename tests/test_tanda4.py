"""Regression tests for the pipeline/Whisper fixes (audit tanda 4).

- ``MediaPipeline.run`` honours its contract: an unexpected stage
  exception comes back as a failed result, never as a raised exception.
- The Whisper provider loads its model once and reuses it across files.
- The Whisper availability probe runs on a worker thread, not the GUI.
"""

from application.services import transcription_whisper
from application.services.media_pipeline import MediaPipeline, PipelineConfig
from application.services.transcription_providers import TranscriptionConfig
from application.services.transcription_whisper import WhisperProvider
from application.ui.main_window import MainWindow, WhisperAvailabilityWorker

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


class _FakeInfo:
    language = "en"
    duration = 1.0


class _FakeModel:
    constructions = 0

    def __init__(self, model, **kwargs):
        _FakeModel.constructions += 1
        self.model = model

    def transcribe(self, media_path, **options):
        return iter([]), _FakeInfo()


def test_whisper_model_is_loaded_once_per_configuration(tmp_path, monkeypatch):
    _FakeModel.constructions = 0
    monkeypatch.setattr(
        transcription_whisper, "_load_faster_whisper", lambda: _FakeModel
    )
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"\x00fake")
    provider = WhisperProvider()
    config = TranscriptionConfig(model="tiny", device="cpu")

    provider.transcribe(str(media), config)
    provider.transcribe(str(media), config)
    assert _FakeModel.constructions == 1

    provider.transcribe(str(media), TranscriptionConfig(model="base", device="cpu"))
    assert _FakeModel.constructions == 2


class _StubTranscriptionService:
    def __init__(self, available):
        self._available = available

    def check_available(self, name):
        if not self._available:
            raise RuntimeError("backend missing")
        return name


def test_availability_worker_reports_both_outcomes(qapp):
    seen = []
    worker = WhisperAvailabilityWorker(_StubTranscriptionService(True))
    worker.availability.connect(seen.append)
    worker.run()
    assert seen == [True]

    seen = []
    worker = WhisperAvailabilityWorker(_StubTranscriptionService(False))
    worker.availability.connect(seen.append)
    worker.run()
    assert seen == [False]


def test_transcribe_page_applies_availability_off_thread(qtbot, qapp):
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.whisper_check_worker is not None
    window._on_transcribe_availability(False)
    assert not window.btn_start_transcribe.isEnabled()
    window._on_transcribe_availability(True)
    assert window.btn_start_transcribe.isEnabled()
