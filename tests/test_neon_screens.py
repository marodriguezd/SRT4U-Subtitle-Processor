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
