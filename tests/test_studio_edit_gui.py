"""GUI battery for the Studio cue editing surface (audit piece D4).

Drives the real MainWindow offscreen: the per-cue time fields and
nudge buttons on a materialized card, and the find/replace panel.
Refusals must surface as the house warning dialog and apply
nothing; the dialog is recorded, never shown.
"""

import copy

import pytest

from application.services.subtitle_service import SubtitleItem
from application.ui import main_window as main_window_module
from application.ui.main_window import MainWindow

SPECS = [
    (1000, 2000, "Hello world."),
    (2500, 4000, "Second cue here."),
    (4500, 6000, "Hello again, world."),
]


@pytest.fixture
def window(qtbot, qapp):
    win = MainWindow()
    qtbot.addWidget(win)
    win.i18n.set_language("en", save_to_config=False)
    items = [
        SubtitleItem(index=i + 1, start_ms=start, end_ms=end, text=text)
        for i, (start, end, text) in enumerate(SPECS)
    ]
    win.diff_viewer.load_subtitles(items, copy.deepcopy(items))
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


def _times(win, position):
    item = win.diff_viewer.processed_items[position]
    return item.start_ms, item.end_ms


def test_card_time_fields_apply_a_valid_edit(window, warnings):
    card = window.diff_viewer.card_at(1)
    card.start_edit.setText("00:00:02,600")
    card.end_edit.setText("00:00:03,900")
    card._on_time_fields_finished()
    assert _times(window, 1) == (2600, 3900)
    assert card.start_edit.text() == "00:00:02,600"
    assert card.end_edit.text() == "00:00:03,900"
    assert warnings == []


def test_card_time_edit_overlapping_next_is_refused(window, warnings):
    card = window.diff_viewer.card_at(1)
    card.end_edit.setText("00:00:04,501")
    card._on_time_fields_finished()
    assert _times(window, 1) == (2500, 4000)
    assert card.end_edit.text() == "00:00:04,000"
    assert len(warnings) == 1
    title, message = warnings[0]
    assert title == "Edit not applied"
    assert message == "The cue would overlap the next cue."


def test_card_time_edit_end_not_after_start_is_refused(window, warnings):
    card = window.diff_viewer.card_at(0)
    card.end_edit.setText("00:00:01,000")
    card._on_time_fields_finished()
    assert _times(window, 0) == (1000, 2000)
    assert len(warnings) == 1
    assert warnings[0][1] == "The end must be after the start."


def test_card_time_field_with_bad_format_is_refused(window, warnings):
    card = window.diff_viewer.card_at(0)
    card.start_edit.setText("not a time")
    card._on_time_fields_finished()
    assert _times(window, 0) == (1000, 2000)
    assert card.start_edit.text() == "00:00:01,000"
    assert len(warnings) == 1
    assert warnings[0][1] == "Type the time as HH:MM:SS,mmm."


def test_card_nudge_buttons_move_the_cue(window, warnings):
    card = window.diff_viewer.card_at(1)
    card.btn_nudge_fwd.click()
    assert _times(window, 1) == (2600, 4100)
    card.btn_nudge_back.click()
    card.btn_nudge_back.click()
    assert _times(window, 1) == (2400, 3900)
    assert warnings == []


def test_card_nudge_into_neighbour_is_refused(window, warnings):
    card = window.diff_viewer.card_at(1)
    card.nudge_requested.emit(501)
    assert _times(window, 1) == (2500, 4000)
    assert len(warnings) == 1
    assert warnings[0][1] == "The cue would overlap the next cue."


def test_find_next_selects_the_match(window):
    window.studio_find_input.setText("Hello")
    window._on_find_next()
    match = window._current_match
    assert match is not None
    assert (match.cue_index, match.offset, match.length) == (0, 0, 5)
    assert window.lbl_find_feedback.text() == "2 matches"
    card = window.diff_viewer.card_at(0)
    assert card.edit_text.textCursor().selectedText() == "Hello"
    window._on_find_next()
    match = window._current_match
    assert match is not None
    assert (match.cue_index, match.offset) == (2, 0)


def test_find_next_without_matches_reports_none(window):
    window.studio_find_input.setText("absent")
    window._on_find_next()
    assert window._current_match is None
    assert window.lbl_find_feedback.text() == "No matches"


def test_find_next_with_empty_query_shows_the_hint(window):
    window._on_find_next()
    assert window.lbl_find_feedback.text() == "Type the text to find first."


def test_replace_current_replaces_and_advances(window):
    window.studio_find_input.setText("Hello")
    window.studio_replace_input.setText("Bye")
    window._on_find_next()
    window._on_replace_current()
    assert window.diff_viewer.processed_items[0].text == "Bye world."
    card = window.diff_viewer.card_at(0)
    assert card.edit_text.toPlainText() == "Bye world."
    match = window._current_match
    assert match is not None
    assert (match.cue_index, match.offset) == (2, 0)


def test_replace_current_without_prior_find_still_replaces(window):
    window.studio_find_input.setText("world")
    window.studio_replace_input.setText("there")
    window._on_replace_current()
    assert window.diff_viewer.processed_items[0].text == "Hello there."


def test_replace_all_reports_the_count(window):
    window.studio_find_input.setText("world")
    window.studio_replace_input.setText("there")
    window._on_replace_all()
    assert window.lbl_find_feedback.text() == "2 replaced"
    texts = [item.text for item in window.diff_viewer.processed_items]
    assert texts == ["Hello there.", "Second cue here.", "Hello again, there."]


def test_replace_all_respects_the_case_toggle(window):
    window.studio_find_input.setText("hello")
    window.studio_replace_input.setText("bye")
    window._on_replace_all()
    assert window.lbl_find_feedback.text() == "2 replaced"
    window.tgl_find_case.setChecked(True)
    window.studio_find_input.setText("World")
    window._on_replace_all()
    assert window.lbl_find_feedback.text() == "0 replaced"


def test_replace_all_with_empty_query_shows_the_hint(window, warnings):
    window._on_replace_all()
    assert window.lbl_find_feedback.text() == "Type the text to find first."
    assert warnings == []
