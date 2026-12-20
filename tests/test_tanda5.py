"""Regression tests for the leftover fixes (audit tanda 5).

- The whole-line spam matcher is keyed by pattern content, not count.
- The pipeline burn stage runs the one shared implementation
  (``BurnInWorker``) and forwards the configured quality preset.
- Exporting the edited subtitles reports write failures instead of
  raising through the GUI.
"""

import re
import threading
import time
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QThread, pyqtSignal

from application.services import video_burner_service
from application.services.media_pipeline import (
    MediaPipeline,
    PipelineConfig,
    PipelineResult,
    PipelineStageError,
    run_burn_in_sync,
)
from application.services.subtitle_service import SubtitleItem, SubtitleService
from application.services.transcription_providers import TranscriptionCancelledError
from application.ui import main_window as main_window_module
from application.ui.main_window import MainWindow


def test_spam_matcher_rebuilds_on_same_length_replacement():
    service = SubtitleService()
    service.spam_patterns = [re.compile(r"spamword")]
    assert service.is_spam_line("spamword")
    service.spam_patterns = [re.compile(r"otherword")]
    assert not service.is_spam_line("spamword")
    assert service.is_spam_line("otherword")


def test_stage_burn_forwards_the_configured_quality():
    seen = {}

    def _runner(
        video, items, output, *, progress_callback=None, cancel_event=None, quality=None
    ):
        seen["quality"] = quality
        return output

    pipeline = MediaPipeline(burn_runner=_runner)
    config = PipelineConfig(
        input_media="clip.mp4",
        output_video="out.mp4",
        burn_in_enabled=True,
        burn_quality="fast",
    )
    result = PipelineResult()
    pipeline._stage_burn(config, result, [], lambda *a: None, None)
    assert seen["quality"] == "fast"
    assert result.output_video == "out.mp4"


class _FakeBurnWorker(QThread):
    progress_updated = pyqtSignal(float, str, str)
    finished_success = pyqtSignal(str)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()
    instances = []
    behaviour = "success"

    def __init__(self, video_path, output_path, items, options, parent=None):
        super().__init__(parent)
        self.options = options
        self.output_path = output_path
        self._release = threading.Event()
        _FakeBurnWorker.instances.append(self)

    def run(self):
        self.progress_updated.emit(50.0, "1.0x", "00:01")
        if self.behaviour == "success":
            self.finished_success.emit(self.output_path)
        elif self.behaviour == "fail":
            self.failed.emit("some worker failure")
        elif self.behaviour == "block":
            self._release.wait(10)
            self.cancelled.emit()
        else:
            self.cancelled.emit()

    def cancel(self):
        self._release.set()


@pytest.fixture
def fake_burn_worker(monkeypatch, tmp_path):
    _FakeBurnWorker.instances = []
    _FakeBurnWorker.behaviour = "success"
    monkeypatch.setattr(video_burner_service, "BurnInWorker", _FakeBurnWorker)
    monkeypatch.setattr(
        video_burner_service.VideoBurnerService, "get_ffmpeg_path", lambda: "ffmpeg"
    )
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00fake")
    return str(video), str(tmp_path / "out.mp4")


def test_sync_burn_drives_the_shared_worker(fake_burn_worker):
    video, output = fake_burn_worker
    ratios = []
    returned = run_burn_in_sync(
        video, [], output, progress_callback=ratios.append, quality="fast"
    )
    assert returned == output
    (worker,) = _FakeBurnWorker.instances
    assert worker.options.quality_preset == "fast"
    assert ratios == [{"ratio": 0.5}, {"ratio": 1.0}]


def test_sync_burn_maps_worker_failure_and_cancellation(fake_burn_worker):
    video, output = fake_burn_worker
    _FakeBurnWorker.behaviour = "fail"
    with pytest.raises(PipelineStageError):
        run_burn_in_sync(video, [], output)
    _FakeBurnWorker.behaviour = "cancelled"
    with pytest.raises(TranscriptionCancelledError):
        run_burn_in_sync(video, [], output)


def test_sync_burn_honours_a_late_cancel_event(fake_burn_worker):
    """A cancel arriving after the watcher's first poll must still land."""
    video, output = fake_burn_worker
    _FakeBurnWorker.behaviour = "block"
    cancel_event = threading.Event()
    threading.Timer(0.4, cancel_event.set).start()
    started = time.monotonic()
    with pytest.raises(TranscriptionCancelledError):
        run_burn_in_sync(video, [], output, cancel_event=cancel_event)
    assert time.monotonic() - started < 5


def test_export_result_file_reports_write_failures(qtbot, qapp, monkeypatch, tmp_path):
    window = MainWindow()
    qtbot.addWidget(window)
    item = SubtitleItem(index=1, start_ms=0, end_ms=1000, text="Hi")
    window.last_result = SimpleNamespace(processed_items=[item])
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    bad_path = str(blocker / "out.srt")
    monkeypatch.setattr(main_window_module, "ask_save_file", lambda *a, **k: bad_path)
    window.saved_output_path = None
    window._export_result_file()
    assert window.saved_output_path is None
