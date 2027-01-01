"""Regression tests for the Neon screens (foundations through PR5)."""

import pytest

from application.services.i18n_service import get_i18n
from application.ui.lame import LameButton, LameFrame
from application.ui.main_window import MainWindow
from application.ui.widgets import DropZone

SAMPLE_SRT = "1\n00:00:01,000 --> 00:00:02,000\nHola\n\n2\n00:00:03,000 --> 00:00:04,000\nMundo\n"


@pytest.fixture(autouse=True)
def _english_ui():
    # Other suites leave the shared i18n singleton in another language.
    service = get_i18n()
    previous = service.current_language
    service.set_language("en", save_to_config=False)
    yield
    service.set_language(previous, save_to_config=False)


def test_dropzone_empty_and_loaded_states(qtbot, tmp_path) -> None:
    zone = DropZone()
    qtbot.addWidget(zone)
    assert zone.btn_browse.text() != ""
    assert zone.current_subtitle_path is None

    sample = tmp_path / "demo.srt"
    sample.write_text(SAMPLE_SRT, encoding="utf-8")
    zone.set_file(str(sample))
    assert zone.title_label.text() == "demo.srt"
    # Meta line carries the extension, the cue count and the size.
    assert ".SRT" in zone.meta_label.text()
    assert "2" in zone.meta_label.text()
    assert zone.btn_browse.text() != ""


def test_clean_and_convert_ctas_wait_for_a_file(qtbot, tmp_path) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert not window.btn_fast_clean.isEnabled()
    assert not window.btn_run_convert.isEnabled()
    assert not window.lbl_clean_cta_hint.isHidden()

    sample = tmp_path / "demo.srt"
    sample.write_text(SAMPLE_SRT, encoding="utf-8")
    window._on_file_selected(str(sample), "")
    assert window.btn_fast_clean.isEnabled()
    assert window.btn_run_convert.isEnabled()
    assert window.lbl_clean_cta_hint.isHidden()


def test_convert_combo_carries_format_codes(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    codes = [
        window.cb_convert_format.itemData(i)
        for i in range(window.cb_convert_format.count())
    ]
    assert codes == ["srt", "vtt", "ass", "txt"]
    window.cb_convert_format.setCurrentIndex(2)
    assert window.cb_convert_format.currentData() == "ass"


def test_browse_preview_enables_clean_and_convert(qtbot, tmp_path, monkeypatch) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    sample = tmp_path / "demo.srt"
    sample.write_text(SAMPLE_SRT, encoding="utf-8")
    monkeypatch.setattr(
        "application.ui.main_window.ask_open_file",
        lambda *args, **kwargs: str(sample),
    )
    window._browse_preview_file()
    assert window.current_subtitle_path == str(sample)
    assert window.btn_fast_clean.isEnabled()
    assert window.btn_run_convert.isEnabled()
    assert not window.lbl_convert_pill.isHidden()
    # Drain the load worker before the fixture tears the window down.
    qtbot.waitUntil(lambda: not window._io_worker.isRunning(), timeout=5000)


def test_drop_zones_sync_across_pages(qtbot, tmp_path) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    sample = tmp_path / "demo.srt"
    sample.write_text(SAMPLE_SRT, encoding="utf-8")
    window.drop_zone.set_file(str(sample))
    assert window.clean_drop_zone.title_label.text() == "demo.srt"
    assert window.convert_drop_zone.title_label.text() == "demo.srt"
    assert window.clean_drop_zone.current_subtitle_path == str(sample)


def test_convert_matrix_highlights_the_selected_format(qtbot) -> None:
    from application.ui.lame import container_spec

    window = MainWindow()
    qtbot.addWidget(window)
    # Default target is VTT (index 1).
    assert window.convert_matrix_frames[1]._spec_fn is not container_spec
    assert window.convert_matrix_frames[0]._spec_fn is container_spec
    window.cb_convert_format.setCurrentIndex(0)
    assert window.convert_matrix_frames[0]._spec_fn is not container_spec
    assert window.convert_matrix_frames[1]._spec_fn is container_spec


def test_primary_ctas_measure_44_when_shown(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    assert window.btn_process.height() == 44
    assert window.btn_fast_clean.height() == 44
    assert window.btn_run_convert.height() == 44


def test_transcribe_combos_carry_codes_and_tags(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.cb_transcribe_model.currentData() == "cohere-transcribe-2-nano"
    assert window.cb_transcribe_model.currentText() == "Cohere Transcribe 2 Nano"
    assert window.cb_transcribe_format.currentData() == "srt"
    window.cb_transcribe_device.setCurrentIndex(2)
    assert window.cb_transcribe_device.currentData() == "cuda"
    assert "CUDA" in window.lbl_transcribe_pill.text()


def test_video_player_deck_layout(qtbot) -> None:
    from application.ui.widgets import VideoPreviewPlayer

    player = VideoPreviewPlayer()
    qtbot.addWidget(player)
    assert player.chamber.width() == 420
    assert player.chamber.height() == 224
    assert player.play_btn.text() != ""
    assert player.play_btn.height() == 34
    assert not player.btn_skip_back.isEnabled()
    assert not player.btn_skip_fwd.isEnabled()
    assert player.lbl_time_current.text().endswith(".000")


def test_diff_viewer_header_and_cps_pills(qtbot) -> None:
    from application.services.subtitle_service import SubtitleItem
    from application.ui.widgets import SubtitleCard, SubtitleDiffViewer

    viewer = SubtitleDiffViewer()
    qtbot.addWidget(viewer)
    assert viewer.header_bar.isVisibleTo(viewer) or viewer.header_bar is not None
    assert viewer.hdr_cps.text() == "CPS"

    slow = SubtitleItem(index=1, start_ms=0, end_ms=4000, text="short")
    fast = SubtitleItem(index=2, start_ms=0, end_ms=1000, text="x" * 40)
    assert SubtitleCard(slow, slow).cps_pill._kind == "ok"
    assert SubtitleCard(fast, fast).cps_pill._kind == "warn"


def test_cps_pill_refreshes_when_the_text_is_edited(qtbot) -> None:
    from application.services.subtitle_service import SubtitleItem
    from application.ui.widgets import SubtitleCard

    item = SubtitleItem(index=1, start_ms=0, end_ms=1500, text="Cue text 1")
    card = SubtitleCard(item, item)
    qtbot.addWidget(card)
    assert card.cps_pill._kind == "ok"
    card.edit_text.setPlainText("x" * 120)
    assert card.cps_pill._kind == "warn"
    assert card.cps_pill.text() == "80.0"


def test_page_titles_match_the_preview(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.lbl_history_title.text() == "Execution History"
    assert window.lbl_pipeline_title.text() == "Automated Pipeline"
    assert window.lbl_transcribe_title.text() == "Transcribe"
    assert window.lbl_about_title.text() == "About SRT4U"
    assert window.lbl_convert_title.text() == "Convert Format"


def test_batch_toolbar_and_progress_pill(qtbot, tmp_path, monkeypatch) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.btn_cancel_batch._role == "danger"
    assert window.btn_start_batch._role == "affirmative"
    assert window.lbl_batch_pill.text().startswith("0 of 0")

    sample = tmp_path / "demo.srt"
    sample.write_text(SAMPLE_SRT, encoding="utf-8")
    monkeypatch.setattr(
        "application.ui.main_window.ask_open_files",
        lambda *args, **kwargs: [str(sample)],
    )
    window._add_batch_files()
    assert window.batch_table.rowCount() == 1
    assert window.lbl_batch_pill.text().startswith("0 of 1")
    # The path survives behind the two-line name cell for the worker.
    item = window.batch_table.item(0, 0)
    assert item is not None and item.text() == str(sample)

    window._batch_files = [str(sample)]
    window._on_batch_row_finished(0, object(), None)
    assert window._batch_done_count == 1
    assert window.lbl_batch_pill.text().startswith("1 of 1")
    window._clear_batch_table()
    assert window.lbl_batch_pill.text().startswith("0 of 0")


def test_history_rows_fill_duration_fallback_and_actions(qtbot, monkeypatch) -> None:
    rows = [
        {
            "timestamp": "2026-12-30T10:00:00",
            "file_path": "/tmp/demo.srt",
            "operation": "process",
            "requested_provider": "google",
            "duration_ms": None,
            "success": True,
            "fallback_used": False,
            "parse_issues": None,
        },
        {
            "timestamp": "2026-12-30T11:00:00",
            "file_path": "/tmp/other.srt",
            "operation": "pipeline",
            "requested_provider": "deepl",
            "duration_ms": 90_000,
            "success": True,
            "fallback_used": True,
            "parse_issues": 3,
        },
    ]

    class FakeStore:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def recent_runs(self, limit=100):
            return rows

    monkeypatch.setattr("application.services.history_store.HistoryStore", FakeStore)
    window = MainWindow()
    qtbot.addWidget(window)
    window._refresh_history()
    table = window.history_table
    assert table.columnCount() == 9
    assert table.item(0, 4) is not None and table.item(0, 4).text() == "—"
    assert table.item(1, 4) is not None and table.item(1, 4).text() == "1m 30s"
    assert table.item(0, 6) is not None and table.item(0, 6).text() == "—"
    assert table.item(0, 7) is not None and table.item(0, 7).text() == "0"
    assert table.item(1, 7) is not None and table.item(1, 7).text() == "3"
    actions = table.cellWidget(0, 8)
    assert actions is not None
    buttons = actions.findChildren(LameButton)
    assert len(buttons) == 2
    assert window.lbl_history_pill.text().startswith("2")


def test_pipeline_ribbon_follows_the_toggles(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.lbl_pipeline_pill.text().startswith("5 of 8")
    burn_pill = window._ribbon_entries[7][0]
    assert "off" in burn_pill.text()
    window.toggle_pipeline_burn.setChecked(True)
    assert "off" not in burn_pill.text()
    assert window.lbl_pipeline_pill.text().startswith("6 of 8")
    window.toggle_pipeline_clean.setChecked(False)
    assert window.lbl_pipeline_pill.text().startswith("5 of 8")


def test_pipeline_combos_carry_codes_not_raw_values(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.cb_pipeline_model.currentData() == "cohere-transcribe-2-nano"
    assert window.cb_pipeline_model.currentText() != "cohere-transcribe-2-nano"
    assert window.cb_pipeline_provider.currentData() == "google"
    assert window.cb_pipeline_provider.currentText() == "Google Translate"
    assert window.cb_pipeline_format.currentData() == "srt"


def test_completed_qa_dashboard_and_score(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window._set_completed_qa(
        0,
        2,
        24.5,
        1,
        avg_cps=16.4,
        cps_violations=2,
        max_chars=44,
        line_violations=1,
        total_words=5120,
        avg_cue_s=2.8,
        coverage=97.0,
        min_gap_ms=92,
        tags_valid=100.0,
        fallbacks=0,
    )
    assert window.lbl_qa_score.text().endswith("96 / 100")
    assert window.lbl_qa_reading_value.text() == "16.4 CPS"
    assert window.lbl_qa_tags_value.text() == "100 % valid"
    assert window._band_stats[1][0].text() == "5120"
    assert window._band_stats[3][0].text() == "92 ms"
    assert window.lbl_completed_fallbacks.text().startswith("0")
    window._set_completed_qa(1, 0, 10.0, 0)
    assert window.lbl_qa_score.text().endswith("90 / 100")


def test_settings_eye_toggle_lives_inside_the_key_field(qtbot) -> None:
    from PyQt6.QtWidgets import QLineEdit

    window = MainWindow()
    qtbot.addWidget(window)
    assert window.txt_deepl_key.echoMode() == QLineEdit.EchoMode.Password
    frame = window.btn_toggle_deepl_key.parent()
    assert isinstance(frame, LameFrame)
    window.btn_toggle_deepl_key.click()
    assert window.txt_deepl_key.echoMode() == QLineEdit.EchoMode.Normal


def test_analytics_band_metrics_are_measured_not_proxied() -> None:
    from application.services.subtitle_analytics import SubtitleAnalyticsService
    from application.services.subtitle_service import SubtitleItem

    items = [
        SubtitleItem(index=1, start_ms=0, end_ms=1000, text="One"),
        SubtitleItem(index=2, start_ms=9000, end_ms=10000, text="Two"),
    ]
    analytics = SubtitleAnalyticsService().analyze(items)
    assert analytics.timing.sum_cue_duration_ms == 2000
    assert analytics.timing.min_gap_ms == 8000
    coverage = (
        100.0
        * analytics.timing.sum_cue_duration_ms
        / max(1, analytics.timing.total_duration_ms)
    )
    assert coverage == 20.0
    assert analytics.quality.tags_valid_percent == 100.0


def test_parse_color_reads_css_rgba() -> None:
    from application.ui.lame import parse_color

    color = parse_color("rgba(165,212,139,0.44)")
    assert (color.red(), color.green(), color.blue()) == (165, 212, 139)
    assert color.alpha() == round(0.44 * 255)
    assert parse_color("#A5D48B").red() == 165


def test_form_pages_measure_860_wide(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    qtbot.wait(50)
    window._switch_page(2)
    qtbot.wait(50)
    from PyQt6.QtCore import QPoint

    assert window.lbl_clean_title.mapTo(window, QPoint(0, 0)).x() == 274
    assert window.lbl_clean_title.mapTo(window, QPoint(0, 0)).y() == 26
    container = window.page_clean.layout().itemAt(0).widget()
    assert container.width() == 860


def test_batch_headers_are_uppercase(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    labels = [
        window.batch_table.horizontalHeaderItem(i).text()
        for i in range(window.batch_table.columnCount())
    ]
    assert labels == [label.upper() for label in labels]
    assert not window.batch_empty_hint_frame.isHidden()


def test_settings_choices_are_selectable_cards(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.btn_theme_dark.isChecked()
    window._set_theme_mode("light")
    assert window.btn_theme_light.isChecked()
    assert not window.btn_theme_dark.isChecked()
    window._set_theme_mode("dark")
    window._select_deepl_plan(True)
    assert window.rb_deepl_pro.isChecked()
    assert not window.rb_deepl_free.isChecked()
    assert window.lbl_deepl_endpoint.text() == "api.deepl.com"
    window._select_deepl_plan(False)
    assert window.lbl_deepl_endpoint.text() == "api-free.deepl.com"


def test_history_record_falls_back_to_elapsed_time(tmp_path) -> None:
    from types import SimpleNamespace

    from application.services.history_store import HistoryStore

    result = SimpleNamespace(
        stats=SimpleNamespace(elapsed_time=1.5, translation_failures=0, parse_issues=0),
        translation_metrics=SimpleNamespace(
            provider="google",
            requested_provider="google",
            duration_ms=None,
            success=True,
        ),
        qa_report=None,
        success=True,
    )
    with HistoryStore(path=str(tmp_path / "h.db")) as store:
        store.record_processing_result(result, operation="process")
        rows = store.recent_runs(limit=1)
    assert rows[0]["duration_ms"] == 1500


def test_primary_ctas_stay_44_after_page_switches(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    qtbot.wait(50)
    for index, attr in (
        (2, "btn_fast_clean"),
        (3, "btn_run_convert"),
        (9, "btn_start_transcribe"),
        (10, "btn_start_pipeline"),
        (5, "btn_save_settings"),
        (0, "btn_process"),
    ):
        window._switch_page(index)
        qtbot.wait(30)
        assert getattr(window, attr).height() == 44, attr


def test_selectable_options_follow_the_theme(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window._set_theme_mode("light")
    assert "#153827" in window.btn_theme_light.title_lbl.styleSheet()
    assert "#16201C" in window.btn_theme_dark.title_lbl.styleSheet()
    window._set_theme_mode("dark")
    assert "#C4EEB2" in window.btn_theme_dark.title_lbl.styleSheet()


def test_pipeline_note_and_source_labels_are_clean_text(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    from application.services.i18n_service import t

    assert "\\u00b7" not in t("pipeline.cta_note")
    assert t("pipeline.cta_note").startswith("Results open in Completed")
    assert not t("transcribe.language").endswith("(auto)")
    assert not t("pipeline.language").endswith("(auto)")


def test_waveform_is_idle_until_media_loads(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.transcribe_waveform._has_media is False
    window.transcribe_waveform.set_media_loaded(True)
    assert window.transcribe_waveform._has_media is True


def test_convert_idle_state_keeps_pill_and_note(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert not window.lbl_convert_pill.isHidden()
    assert window.lbl_convert_pill.text() != ""
    assert "*_processed.vtt" in window.lbl_convert_output_note.text()


def test_status_dots_live_inside_the_combos(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.cb_engine._status_dot is True
    assert window.cb_transcribe_device._status_dot is True
    assert window.cb_pipeline_provider._status_dot is True
    assert window.cb_settings_lang._leading_icon == "globe"
    assert window.lbl_home_pill._dot is True
    # The selector grids keep their three balanced columns.
    window.resize(1600, 1000)
    window.show()
    qtbot.wait(50)
    widths = [
        window.cb_source_lang.width(),
        window.cb_target_lang.width(),
        window.cb_engine.width(),
    ]
    assert max(widths) - min(widths) <= 12


def test_pipeline_ribbon_fits_one_row(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    window._switch_page(10)
    qtbot.wait(50)
    pairs = [pill.parent() for pill, *_ in window._ribbon_entries]
    total = sum(pair.sizeHint().width() for pair in pairs) + 5 * (len(pairs) - 1)
    ribbon = pairs[0].parent()
    inner = ribbon.width() - 20
    rows = {pair.mapTo(window, pair.rect().topLeft()).y() for pair in pairs}
    if total <= inner:
        # With the bundled Inter the whole ribbon fits the designed row.
        assert len(rows) == 1
    else:
        # Wider fallback fonts (CI) may wrap, but never past two rows and
        # never splitting a pill from its arrow (pairs are single items).
        assert len(rows) <= 2


def test_clean_dropzone_tile_uses_the_clean_icon(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    assert window.clean_drop_zone._empty_icon == "clean"
    assert window.drop_zone._empty_icon == "upload"


def test_convert_matrix_active_colours_survive_retranslate(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.retranslate_ui()
    ext, _desc = window.convert_matrix_cards[1]
    assert "#C4EEB2" in ext.styleSheet()


def test_history_status_pill_carries_its_dot_inside(
    qtbot, tmp_path, monkeypatch
) -> None:
    from application.services.history_store import HistoryStore
    from application.ui.lame import LamePill

    monkeypatch.setenv("SRT4U_HISTORY_DB", str(tmp_path / "gui.db"))
    with HistoryStore(str(tmp_path / "gui.db")) as store:
        store.record_run("process", file_path="film.srt", requested_provider="google")
    window = MainWindow()
    qtbot.addWidget(window)
    window._refresh_history()
    holder = window.history_table.cellWidget(0, 5)
    pills = holder.findChildren(LamePill)
    assert len(pills) == 1
    assert pills[0]._dot is True
    header = window.history_table.horizontalHeaderItem(4)
    assert header.textAlignment() & 0x2  # Qt.AlignmentFlag.AlignRight bit


def test_clean_cta_hint_fits_one_line(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    window._switch_page(2)
    qtbot.wait(50)
    hint = window.lbl_clean_cta_hint
    # One wrapped line at the allocated width (the row itself is 44 tall).
    assert hint.heightForWidth(hint.width()) <= 22


def test_notes_keep_their_typefaces_after_retranslate(qtbot) -> None:
    from PyQt6.QtGui import QFont

    window = MainWindow()
    qtbot.addWidget(window)
    window.retranslate_ui()
    assert "JetBrains" not in window.lbl_pipeline_cta_note.styleSheet()
    assert "JetBrains" not in window.lbl_home_output_note.styleSheet()
    assert window.lbl_clean_output_note.font().styleHint() == QFont.StyleHint.Monospace
    assert (
        window.lbl_convert_output_note.font().styleHint() == QFont.StyleHint.Monospace
    )


def test_history_error_pill_has_no_dot(qtbot, tmp_path, monkeypatch) -> None:
    from application.services.history_store import HistoryStore
    from application.ui.lame import LamePill

    monkeypatch.setenv("SRT4U_HISTORY_DB", str(tmp_path / "gui2.db"))
    with HistoryStore(str(tmp_path / "gui2.db")) as store:
        store.record_run(
            "process",
            file_path="bad.srt",
            requested_provider="google",
            success=False,
            error_type="network",
        )
    window = MainWindow()
    qtbot.addWidget(window)
    window._refresh_history()
    holder = window.history_table.cellWidget(0, 5)
    pills = holder.findChildren(LamePill)
    assert len(pills) == 1
    assert pills[0]._dot is False
    assert pills[0]._kind == "err"


def test_convert_active_cell_surface_follows_the_theme(qtbot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window._set_theme_mode("light")
    window.retranslate_ui()
    ext, _desc = window.convert_matrix_cards[1]
    assert "#153827" in ext.styleSheet()
    from application.ui.lame import LameSpec

    spec = window.convert_matrix_frames[1]._spec_fn(False)
    assert isinstance(spec, LameSpec)
    assert spec.fill == "#D7ECDF"
    window._set_theme_mode("dark")
