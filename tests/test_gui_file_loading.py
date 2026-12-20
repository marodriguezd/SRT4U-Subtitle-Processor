"""Regression tests for audit A1: GUI file loading off the UI thread.

The two workers' ``run()`` is invoked directly on the test thread, the
same deterministic pattern as ``tests/test_gui_process_worker.py``:
signals connect to plain callables and emissions are synchronous.
"""

import os

import pytest

from application.services.i18n_service import t
from application.services.subtitle_service import (
    MAX_LOCAL_SUBTITLE_BYTES,
    SubtitleFileTooLargeError,
    SubtitleService,
    ensure_local_subtitle_size,
)
from application.ui.main_window import (
    FormatConversionWorker,
    MainWindow,
    SubtitleLoadWorker,
)
from application.ui.message_boxes import ThemedMessageBox

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
SAMPLE_SRT = os.path.join(FIXTURES_DIR, "sample.srt")


def _oversized_file(tmp_path) -> str:
    """A sparse file one byte over the cap: right size, no real content."""
    path = tmp_path / "huge.srt"
    with open(path, "wb") as f:
        f.truncate(MAX_LOCAL_SUBTITLE_BYTES + 1)
    return str(path)


def _signals(worker):
    seen = {"completed": [], "failed": []}
    worker.completed.connect(seen["completed"].append)
    worker.failed.connect(seen["failed"].append)
    return seen


def test_size_cap_accepts_a_normal_file():
    ensure_local_subtitle_size(SAMPLE_SRT)


def test_size_cap_rejects_an_oversized_file(tmp_path):
    path = _oversized_file(tmp_path)
    with pytest.raises(SubtitleFileTooLargeError) as excinfo:
        ensure_local_subtitle_size(path)
    assert excinfo.value.size_bytes == MAX_LOCAL_SUBTITLE_BYTES + 1
    assert excinfo.value.limit_bytes == MAX_LOCAL_SUBTITLE_BYTES


def test_load_worker_parses_and_deep_copies():
    worker = SubtitleLoadWorker(SubtitleService(), SAMPLE_SRT, "srt")
    seen = _signals(worker)
    worker.run()
    assert seen["failed"] == []
    ((path, items, edited_items),) = seen["completed"]
    assert path == SAMPLE_SRT
    assert len(items) > 0
    assert edited_items is not items
    assert edited_items[0] is not items[0]
    assert edited_items[0].text == items[0].text


def test_load_worker_reports_oversized_file(tmp_path):
    worker = SubtitleLoadWorker(SubtitleService(), _oversized_file(tmp_path), "srt")
    seen = _signals(worker)
    worker.run()
    assert seen["completed"] == []
    (exc,) = seen["failed"]
    assert isinstance(exc, SubtitleFileTooLargeError)


def test_conversion_worker_writes_the_output(tmp_path):
    source = str(tmp_path / "clip.srt")
    with open(SAMPLE_SRT, encoding="utf-8") as f:
        content = f.read()
    with open(source, "w", encoding="utf-8") as f:
        f.write(content)
    out_path = str(tmp_path / "clip_processed.vtt")
    worker = FormatConversionWorker(SubtitleService(), source, "vtt", out_path)
    seen = _signals(worker)
    worker.run()
    assert seen["failed"] == []
    assert seen["completed"] == [out_path]
    assert os.path.getsize(out_path) > 0


def test_conversion_worker_reports_oversized_file(tmp_path):
    out_path = str(tmp_path / "huge_processed.vtt")
    worker = FormatConversionWorker(
        SubtitleService(), _oversized_file(tmp_path), "vtt", out_path
    )
    seen = _signals(worker)
    worker.run()
    assert seen["completed"] == []
    (exc,) = seen["failed"]
    assert isinstance(exc, SubtitleFileTooLargeError)
    assert not os.path.exists(out_path)


def test_conversion_slot_shows_the_too_large_message(
    qtbot, qapp, tmp_path, monkeypatch
):
    shown = {}
    monkeypatch.setattr(
        ThemedMessageBox,
        "critical",
        lambda parent, title, text, *a, **k: shown.update(title=title, text=text),
    )
    win = MainWindow()
    qtbot.addWidget(win)
    win.current_subtitle_path = _oversized_file(tmp_path)
    win._run_format_conversion()
    assert win._io_worker.wait(15000)
    qapp.processEvents()
    assert shown["title"] == t("alert.file_too_large_title")
    assert "25" in shown["text"]
    assert not os.path.exists(str(tmp_path / "huge_processed.srt"))
