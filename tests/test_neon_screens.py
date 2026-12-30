"""Regression tests for the Neon Home/Clean/Convert screens."""

from application.ui.main_window import MainWindow
from application.ui.widgets import DropZone

SAMPLE_SRT = "1\n00:00:01,000 --> 00:00:02,000\nHola\n\n2\n00:00:03,000 --> 00:00:04,000\nMundo\n"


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
    assert window.cb_transcribe_model.currentData() == "small"
    assert window.cb_transcribe_model.currentText() == "Small"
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
