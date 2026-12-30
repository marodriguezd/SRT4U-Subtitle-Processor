"""Retiming (D1): shift, scale and framerate conversion of cue times.

Expected values are computed by hand from the documented rules: exact
rational scaling rounded half-up, the shift expressed in the scaled
timeline, times clamped at zero (never a dropped cue) and a collapsed
positive duration keeping 1 ms.
"""

import json
import os
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest
from _waits import _pump_until

from application.services.subtitle_service import (
    SubtitleItem,
    SubtitleService,
    fps_conversion_factor,
    parse_scale_factor,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RESULT_PAGE = 6
WAIT = 15.0

SAMPLE_SRT = (
    "1\n00:00:01,000 --> 00:00:02,500\nHello there.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSecond line here.\n"
)


def _item(start: int, end: int, text: str = "cue") -> SubtitleItem:
    return SubtitleItem(index=1, start_ms=start, end_ms=end, text=text)


def _times(items):
    return [(item.start_ms, item.end_ms) for item in items]


def test_shift_moves_every_cue_by_the_signed_offset():
    service = SubtitleService()
    items = [_item(1000, 2500), _item(3000, 4000)]
    assert _times(service.retime_subtitles(items, shift_ms=500)) == [
        (1500, 3000),
        (3500, 4500),
    ]
    assert _times(service.retime_subtitles(items, shift_ms=-500)) == [
        (500, 2000),
        (2500, 3500),
    ]


def test_shift_round_trip_returns_the_original_times():
    service = SubtitleService()
    items = [_item(1234, 5678), _item(9000, 10500)]
    shifted = service.retime_subtitles(items, shift_ms=1234)
    assert _times(service.retime_subtitles(shifted, shift_ms=-1234)) == _times(items)


def test_shift_before_zero_clamps_at_zero_and_never_drops_the_cue():
    service = SubtitleService()
    assert _times(service.retime_subtitles([_item(300, 900)], shift_ms=-500)) == [
        (0, 400)
    ]
    assert _times(service.retime_subtitles([_item(100, 400)], shift_ms=-500)) == [
        (0, 1)
    ]


def test_zero_duration_cue_keeps_its_shape_under_a_shift():
    service = SubtitleService()
    assert _times(service.retime_subtitles([_item(500, 500)], shift_ms=-100)) == [
        (400, 400)
    ]


def test_scale_multiplies_times_with_half_up_rounding():
    service = SubtitleService()
    assert _times(
        service.retime_subtitles([_item(1000, 2500)], scale=Fraction(2, 1))
    ) == [(2000, 5000)]
    # 1001/2 = 500.5 and 2501/2 = 1250.5 round up, never to even.
    assert _times(
        service.retime_subtitles([_item(1001, 2501)], scale=Fraction(1, 2))
    ) == [(501, 1251)]


def test_scale_round_trip_with_reciprocal_factors_is_exact():
    service = SubtitleService()
    items = [_item(1000, 2500), _item(3000, 4000)]
    scaled = service.retime_subtitles(items, scale=Fraction(2, 1))
    assert _times(service.retime_subtitles(scaled, scale=Fraction(1, 2))) == _times(
        items
    )


def test_scale_collapsing_a_positive_duration_keeps_one_millisecond():
    service = SubtitleService()
    assert _times(
        service.retime_subtitles([_item(1000, 1001)], scale=Fraction(1, 10))
    ) == [(100, 101)]


def test_shift_is_expressed_in_the_scaled_timeline():
    service = SubtitleService()
    assert _times(
        service.retime_subtitles(
            [_item(1000, 2000)], shift_ms=100, scale=Fraction(2, 1)
        )
    ) == [(2100, 4100)]


def test_retime_rejects_a_non_positive_scale():
    service = SubtitleService()
    with pytest.raises(ValueError):
        service.retime_subtitles([_item(0, 1)], scale=Fraction(0, 1))
    with pytest.raises(ValueError):
        service.retime_subtitles([_item(0, 1)], scale=Fraction(-1, 2))


def test_parse_scale_factor_is_exact_and_validated():
    assert parse_scale_factor("1.0427083") == Fraction(10427083, 10000000)
    assert parse_scale_factor("2") == Fraction(2, 1)
    for bad in ("0", "-1.5", "abc", ""):
        with pytest.raises(ValueError):
            parse_scale_factor(bad)


def test_fps_conversion_23976_to_25_uses_the_exact_decimal_ratio():
    factor = fps_conversion_factor("23.976", "25")
    assert factor == Fraction(3125, 2997)
    service = SubtitleService()
    # 23976 ms at 23.976 fps is exactly 25000 ms at 25 fps.
    assert _times(service.retime_subtitles([_item(23976, 47952)], scale=factor)) == [
        (25000, 50000)
    ]


def test_fps_conversion_25_to_23976_is_the_exact_inverse():
    factor = fps_conversion_factor("25", "23.976")
    assert factor == Fraction(2997, 3125)
    service = SubtitleService()
    assert _times(service.retime_subtitles([_item(25000, 50000)], scale=factor)) == [
        (23976, 47952)
    ]
    with pytest.raises(ValueError):
        fps_conversion_factor("0", "25")


def test_process_applies_retiming_and_skips_the_engine(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(SAMPLE_SRT, encoding="utf-8")
    service = SubtitleService()
    result = service.process_subtitles(
        str(source), do_clean=False, shift_ms=1500, scale_factor=Fraction(2, 1)
    )
    assert result.success
    assert service.last_engine_used is False
    assert "00:00:03,500 --> 00:00:06,500" in result.output_content
    assert "00:00:07,500 --> 00:00:09,500" in result.output_content


def test_process_without_retiming_keeps_the_original_times(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(SAMPLE_SRT, encoding="utf-8")
    result = SubtitleService().process_subtitles(str(source), do_clean=False)
    assert result.success
    assert "00:00:01,000 --> 00:00:02,500" in result.output_content


def _run_cli(tmp_path, *args):
    env = os.environ.copy()
    env["XDG_CONFIG_HOME"] = str(tmp_path / "config")
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    return subprocess.run(
        [sys.executable, "-m", "application.cli", "process", *map(str, args)],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_shift_ms_retimes_the_output_file(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(SAMPLE_SRT, encoding="utf-8")
    output = tmp_path / "out.srt"
    result = _run_cli(tmp_path, source, "--output", output, "--shift-ms", "1500")
    assert result.returncode == 0, result.stderr
    content = output.read_text(encoding="utf-8")
    assert "00:00:02,500 --> 00:00:04,000" in content
    assert "00:00:04,500 --> 00:00:05,500" in content


def test_cli_fps_conversion_retimes_the_output_file(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(
        "1\n00:00:23,976 --> 00:00:47,952\nHello there.\n", encoding="utf-8"
    )
    output = tmp_path / "out.srt"
    result = _run_cli(
        tmp_path,
        source,
        "--output",
        output,
        "--fps-from",
        "23.976",
        "--fps-to",
        "25",
    )
    assert result.returncode == 0, result.stderr
    assert "00:00:25,000 --> 00:00:50,000" in output.read_text(encoding="utf-8")


def test_cli_preset_accepts_retiming_options(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(SAMPLE_SRT, encoding="utf-8")
    preset = tmp_path / "preset.json"
    preset.write_text(json.dumps({"shift_ms": 250}), encoding="utf-8")
    output = tmp_path / "out.srt"
    result = _run_cli(tmp_path, source, "--output", output, "--config", preset)
    assert result.returncode == 0, result.stderr
    assert "00:00:01,250 --> 00:00:02,750" in output.read_text(encoding="utf-8")


def test_cli_rejects_conflicting_or_incomplete_retiming_options(tmp_path):
    import application.cli as cli

    source = tmp_path / "movie.srt"
    source.write_text(SAMPLE_SRT, encoding="utf-8")
    for extra in (
        ["--scale", "2", "--fps-from", "23.976", "--fps-to", "25"],
        ["--fps-from", "23.976"],
        ["--scale", "0"],
        ["--scale", "abc"],
    ):
        with pytest.raises(SystemExit):
            cli.main(["process", str(source), *extra])


@pytest.fixture
def window(qtbot, qapp):
    from application.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qapp.processEvents()
    yield win
    worker = getattr(win, "worker", None)
    if worker is not None and worker.isRunning():
        if hasattr(worker, "cancel"):
            worker.cancel()
        worker.wait(int(WAIT * 1000))
    win.close()
    qapp.processEvents()


@pytest.fixture
def gui_warnings(monkeypatch):
    from application.ui import main_window as main_window_module

    shown = []
    monkeypatch.setattr(
        main_window_module.ThemedMessageBox,
        "warning",
        lambda *args, **kwargs: shown.append(args[1:]),
    )
    return shown


def test_gui_retime_mode_switch_shows_only_the_active_row(window):
    window._switch_page(3)
    assert window.cb_retime_mode.currentData() == "fps"
    assert window.retime_rows["fps"].isVisible()
    assert not window.retime_rows["shift"].isVisible()
    index = window.cb_retime_mode.findData("shift")
    window.cb_retime_mode.setCurrentIndex(index)
    assert window.retime_rows["shift"].isVisible()
    assert not window.retime_rows["fps"].isVisible()


def test_gui_retiming_writes_the_shifted_output(window, qapp, tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(SAMPLE_SRT, encoding="utf-8")
    window._on_file_selected(str(source), "")
    window.cb_retime_mode.setCurrentIndex(window.cb_retime_mode.findData("shift"))
    window.retime_fields["shift_ms"].setText("1500")

    window._run_retiming()

    expected = tmp_path / "movie_processed.srt"
    assert _pump_until(qapp, lambda: window.stack.currentIndex() == RESULT_PAGE)
    assert expected.exists()
    content = expected.read_text(encoding="utf-8")
    assert "00:00:02,500 --> 00:00:04,000" in content
    assert "00:00:04,500 --> 00:00:05,500" in content


def test_gui_retiming_with_invalid_values_warns_and_starts_no_worker(
    window, gui_warnings, tmp_path
):
    from application.services.i18n_service import t

    source = tmp_path / "movie.srt"
    source.write_text(SAMPLE_SRT, encoding="utf-8")
    window._on_file_selected(str(source), "")
    window.cb_retime_mode.setCurrentIndex(window.cb_retime_mode.findData("scale"))
    window.retime_fields["scale"].setText("abc")
    window._run_retiming()
    assert len(gui_warnings) == 1
    assert gui_warnings[0][0] == t("retime.invalid_title")
    assert getattr(window, "worker", None) is None
