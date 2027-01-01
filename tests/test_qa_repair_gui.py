"""GUI battery for the QA repair section on the Completed page (D5).

Drives the real MainWindow offscreen: the findings rows under the QA
card, the per-finding Repair buttons, the repair-all button and the
refusal dialog. The repair runs on its worker thread, awaited here.
"""

import pytest
from PyQt6.QtWidgets import QLabel, QPushButton

from application.ui import main_window as main_window_module
from application.ui.main_window import MainWindow

OVERLAP_SRT = (
    "1\n00:00:01,000 --> 00:00:03,000\nFirst line here.\n\n"
    "2\n00:00:02,500 --> 00:00:04,000\nSecond line here.\n"
)

TWO_PAIRS_SRT = (
    "1\n00:00:01,000 --> 00:00:03,000\nA one.\n\n"
    "2\n00:00:02,500 --> 00:00:04,000\nA two.\n\n"
    "3\n00:00:05,000 --> 00:00:08,000\nB one.\n\n"
    "4\n00:00:07,000 --> 00:00:09,000\nB two.\n"
)

LAYOUT_SRT = "1\n00:00:01,000 --> 00:00:03,000\nOne.\nTwo.\nThree.\n"

EMPTY_BLOCK_SRT = (
    "1\n00:00:01,000 --> 00:00:02,000\nOne.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\n\n"
    "3\n00:00:05,000 --> 00:00:06,000\nThree.\n"
)

SOURCE_AND_OVERLAP_SRT = (
    "1\n00:00:01,000 --> 00:00:03,000\nFirst line here.\n\n"
    "2\n00:00:02,500 --> 00:00:04,000\nSecond line here.\n\n"
    "3\n00:00:05,000 --> 00:00:06,000\n\n"
    "4\n00:00:07,000 --> 00:00:08,000\nFourth line here.\n"
)


@pytest.fixture
def window(qtbot, qapp):
    win = MainWindow()
    qtbot.addWidget(win)
    win.i18n.set_language("en", save_to_config=False)
    win.show()
    qapp.processEvents()
    yield win
    win.close()
    qapp.processEvents()


@pytest.fixture
def warnings(monkeypatch):
    """Record warning dialogs instead of showing them."""
    shown = []
    monkeypatch.setattr(
        main_window_module.ThemedMessageBox,
        "warning",
        lambda *args, **kwargs: shown.append(args[1:]),
    )
    return shown


def _feed(window, tmp_path, name, content):
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")
    window.saved_output_path = str(source)
    window._refresh_qa_findings()
    return source


def _rows(window):
    layout = window.qa_findings_layout
    return [layout.itemAt(i).widget() for i in range(layout.count())]


def _row_labels(row):
    return [label.text() for label in row.findChildren(QLabel)]


def _row_button(row):
    buttons = row.findChildren(QPushButton)
    return buttons[0] if buttons else None


def _await_repair(window, qapp):
    worker = window._repair_worker
    assert worker.wait(10000)
    qapp.processEvents()


def test_findings_rows_offer_repairs_and_reasons(window, tmp_path):
    _feed(window, tmp_path, "movie.srt", OVERLAP_SRT)
    rows = _rows(window)
    assert len(rows) == 2
    for row in rows:
        assert _row_button(row) is not None
    assert window.btn_repair_all.isEnabled()


def test_report_only_row_shows_its_reason_without_a_button(window, tmp_path):
    _feed(window, tmp_path, "movie.srt", LAYOUT_SRT)
    rows = _rows(window)
    assert len(rows) == 1
    assert _row_button(rows[0]) is None
    assert "Not repaired: reflowing text is editorial work." in _row_labels(rows[0])
    assert not window.btn_repair_all.isEnabled()


def test_repair_all_writes_the_repaired_file_and_refreshes(window, tmp_path, qapp):
    source = _feed(window, tmp_path, "movie.srt", OVERLAP_SRT)
    window.btn_repair_all.click()
    _await_repair(window, qapp)
    repaired = tmp_path / "movie_repaired.srt"
    assert repaired.is_file()
    assert window.qa_context_path == str(repaired)
    assert window.saved_output_path == str(repaired)
    assert "1 repairs applied" in window.lbl_repair_status.text()
    rows = _rows(window)
    assert len(rows) == 1
    assert isinstance(rows[0], QLabel)
    assert rows[0].text() == "No findings: nothing to repair."
    assert not window.btn_repair_all.isEnabled()
    assert source.read_text(encoding="utf-8") == OVERLAP_SRT


def test_repair_one_fixes_only_that_finding(window, tmp_path, qapp):
    _feed(window, tmp_path, "movie.srt", TWO_PAIRS_SRT)
    target = None
    for row in _rows(window):
        if "Cue 4" in _row_labels(row):
            target = _row_button(row)
    assert target is not None
    target.click()
    _await_repair(window, qapp)
    repaired = (tmp_path / "movie_repaired.srt").read_text(encoding="utf-8")
    assert "00:00:03,000" in repaired
    assert "00:00:07,000" in repaired
    remaining = [label for row in _rows(window) for label in _row_labels(row)]
    assert "Cue 1" in remaining
    assert "Cue 4" not in remaining


def test_set_completed_qa_feeds_the_findings_section(window, tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(OVERLAP_SRT, encoding="utf-8")
    window.saved_output_path = str(source)
    window._set_completed_qa(0, 2, 12.5, 1)
    assert len(_rows(window)) == 2
    assert window.qa_context_path == str(source)


def test_source_level_row_shows_its_reason_without_a_button(window, tmp_path):
    _feed(window, tmp_path, "movie.srt", EMPTY_BLOCK_SRT)
    rows = _rows(window)
    assert len(rows) == 1
    assert _row_button(rows[0]) is None
    assert (
        "Not repaired: the block never becomes a cue, and repairs work on cues."
        in _row_labels(rows[0])
    )


def test_source_row_has_no_button_beside_item_level_rows(window, tmp_path):
    _feed(window, tmp_path, "movie.srt", SOURCE_AND_OVERLAP_SRT)
    rows = _rows(window)
    assert len(rows) == 3
    source_rows = [
        row for row in rows if "contains no text" in " ".join(_row_labels(row))
    ]
    assert len(source_rows) == 1
    assert _row_button(source_rows[0]) is None
    for row in rows:
        if row is not source_rows[0]:
            assert _row_button(row) is not None


def test_failed_repair_surfaces_the_refusal(window, tmp_path, qapp, warnings):
    _feed(window, tmp_path, "movie.srt", OVERLAP_SRT)
    window.qa_context_path = str(tmp_path / "absent.srt")
    window._start_qa_repair(None)
    _await_repair(window, qapp)
    assert len(warnings) == 1
    title, message = warnings[0]
    assert title == "Repair not applied"
    assert message == "The file could not be read."
