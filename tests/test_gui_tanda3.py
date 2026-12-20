"""Regression tests for the GUI threading/dialog fixes (audit tanda 3).

- The burn-in modal cannot close while its worker runs, and cancelling
  the burn worker never blocks the GUI thread on the FFmpeg process.
- The batch page exposes Cancel, and a stale cancel flag cannot eat
  the first Start click.
- Fast clean runs with the same progress modal as the main flow.
- Flow modals are released (deleted) when their flow terminates.
"""

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QTableWidgetItem

from application.services.video_burner_service import BurnInOptions, BurnInWorker
from application.ui import main_window as main_window_module
from application.ui.burn_in_dialog import BurnInProgressModal
from application.ui.main_window import MainWindow


class _FakeProcess:
    def __init__(self):
        self.terminated = False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        raise AssertionError("cancel() must not wait on the process")


def test_burn_worker_cancel_never_waits_on_the_process():
    worker = BurnInWorker("video.mp4", "out.mp4", [], BurnInOptions())
    process = _FakeProcess()
    worker._process = process
    worker.cancel()
    assert worker._is_cancelled is True
    assert process.terminated is True


class _FakeBurnWorker:
    def __init__(self):
        self.running = True
        self.cancel_calls = 0

    def isRunning(self):  # noqa: N802 - Qt naming
        return self.running

    def cancel(self):
        self.cancel_calls += 1


def test_burn_modal_cannot_close_while_worker_runs(qtbot, qapp, monkeypatch):
    monkeypatch.setattr(
        BurnInProgressModal, "_start_worker", lambda self, *a, **k: None
    )
    modal = BurnInProgressModal("video.mp4", "out.mp4", [], BurnInOptions())
    qtbot.addWidget(modal)
    worker = _FakeBurnWorker()
    modal.worker = worker
    modal.show()

    modal.reject()
    assert worker.cancel_calls == 1
    assert modal.isVisible()

    assert modal.close() is False
    assert modal.isVisible()

    worker.running = False
    modal.reject()
    assert not modal.isVisible()


class _StubBatchWorker(QThread):
    row_started = pyqtSignal(int)
    row_finished = pyqtSignal(int, object, object)
    completed = pyqtSignal(bool)
    instances = []

    def __init__(self, *args, **kwargs):
        super().__init__()
        _StubBatchWorker.instances.append(self)

    def start(self):
        pass


def test_batch_cancel_button_and_stale_flag(qtbot, qapp, monkeypatch, tmp_path):
    _StubBatchWorker.instances = []
    monkeypatch.setattr(main_window_module, "BatchWorker", _StubBatchWorker)
    window = MainWindow()
    qtbot.addWidget(window)
    subtitle = tmp_path / "a.srt"
    subtitle.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
    window.batch_table.setRowCount(1)
    window.batch_table.setItem(0, 0, QTableWidgetItem(str(subtitle)))

    assert not window.btn_cancel_batch.isEnabled()
    # A cancel pressed while idle (or left by a refused window close)
    # must not swallow the next Start click.
    window._batch_cancelled = True
    window._run_batch_processing()
    assert _StubBatchWorker.instances
    assert window._batch_running is True
    assert window.btn_cancel_batch.isEnabled()
    assert not window.btn_start_batch.isEnabled()

    window.btn_cancel_batch.click()
    assert window._batch_cancel_event.is_set()

    window._on_batch_completed(True)
    assert window.btn_cancel_batch.isEnabled() is False
    assert window.btn_start_batch.isEnabled()


class _StubProcessWorker(QThread):
    step_updated = pyqtSignal(str, object)
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()
    instances = []

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.kwargs = kwargs
        _StubProcessWorker.instances.append(self)

    def start(self):
        pass


def test_fast_clean_uses_the_progress_modal(qtbot, qapp, monkeypatch, tmp_path):
    _StubProcessWorker.instances = []
    monkeypatch.setattr(main_window_module, "ProcessWorker", _StubProcessWorker)
    window = MainWindow()
    qtbot.addWidget(window)
    subtitle = tmp_path / "a.srt"
    subtitle.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
    window.current_subtitle_path = str(subtitle)

    window._start_fast_clean()
    (worker,) = _StubProcessWorker.instances
    assert worker.kwargs["do_clean"] is True
    assert getattr(window, "modal", None) is not None

    worker.cancelled.emit()
    assert window.modal is None


def test_fast_clean_missing_file_warns_without_modal(qtbot, qapp, tmp_path):
    window = MainWindow()
    qtbot.addWidget(window)
    window.current_subtitle_path = str(tmp_path / "gone.srt")
    window._start_fast_clean()
    assert getattr(window, "modal", None) is None
    assert getattr(window, "worker", None) is None or not window.worker.isRunning()


class _FakeModal:
    def __init__(self):
        self.accepted = False
        self.rejected = False
        self.deleted = False

    def isVisible(self):  # noqa: N802 - Qt naming
        return True

    def accept(self):
        self.accepted = True

    def reject(self):
        self.rejected = True

    def deleteLater(self):  # noqa: N802 - Qt naming
        self.deleted = True


def test_terminal_handlers_release_their_modals(qtbot, qapp):
    window = MainWindow()
    qtbot.addWidget(window)

    transcribe_modal = _FakeModal()
    window.transcribe_modal = transcribe_modal
    window.transcribe_cancelled = False
    window._on_transcribe_failed("boom")
    assert transcribe_modal.rejected and transcribe_modal.deleted
    assert window.transcribe_modal is None

    pipeline_modal = _FakeModal()
    window.pipeline_modal = pipeline_modal
    window.pipeline_cancelled = False
    window._on_pipeline_failed("boom")
    assert pipeline_modal.rejected and pipeline_modal.deleted
    assert window.pipeline_modal is None

    process_modal = _FakeModal()
    window.modal = process_modal
    window._on_processing_cancelled()
    assert process_modal.rejected and process_modal.deleted
    assert window.modal is None
