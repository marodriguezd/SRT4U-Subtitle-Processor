"""Merge and split (D3): end-to-end appending and two-way cutting.

Expected values are computed by hand from the decided rules: a merged
file starts where the previous one ends (its last cue's end), a cue
straddling a time cut stays whole in the first part, and the second
part is re-based by the end of the last cue of the first, so merging
the parts restores the original file exactly.
"""

import json
from pathlib import Path

import pytest
from _waits import _pump_until

from application.services.merge_split_service import (
    MergeSplitError,
    MergeSplitService,
    parse_split_time,
)
from application.services.subtitle_service import SubtitleService

WAIT = 15.0

SAMPLE_A = (
    "1\n00:00:01,000 --> 00:00:02,500\nHello there.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSecond line here.\n"
)
SAMPLE_B = (
    "1\n00:00:00,500 --> 00:00:01,500\nBee one.\n\n"
    "2\n00:00:02,000 --> 00:00:03,250\nBee two.\n"
)
SAMPLE_C = "1\n00:00:01,000 --> 00:00:02,000\nCee one.\n"
VTT_A = (
    "WEBVTT\n\n"
    "1\n00:00:01.000 --> 00:00:02.500\nHello there.\n\n"
    "2\n00:00:03.000 --> 00:00:04.000\nSecond line here.\n"
)
VTT_B = "WEBVTT\n\n1\n00:00:00.500 --> 00:00:01.500\nBee one.\n"
UNORDERED = (
    "1\n00:00:03,000 --> 00:00:04,000\nLate cue.\n\n"
    "2\n00:00:01,000 --> 00:00:02,000\nEarly cue.\n"
)
WITH_REVERSED = (
    "1\n00:00:01,000 --> 00:00:02,000\nGood one.\n\n"
    "2\n00:00:03,000 --> 00:00:02,500\nReversed cue.\n\n"
    "3\n00:00:04,000 --> 00:00:05,000\nGood two.\n"
)
SAME_START = (
    "1\n00:00:01,000 --> 00:00:02,000\nSame start one.\n\n"
    "2\n00:00:01,000 --> 00:00:03,000\nSame start two.\n"
)


def _write(tmp_path, name, content):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def _tuples(path, fmt):
    service = SubtitleService()
    items = service.parse_subtitles(path.read_text(encoding="utf-8"), fmt)
    return [(item.start_ms, item.end_ms, item.text) for item in items]


# Service: merge


def test_merge_shifts_the_second_file_by_the_end_of_the_first(tmp_path):
    first = _write(tmp_path, "a.srt", SAMPLE_A)
    second = _write(tmp_path, "b.srt", SAMPLE_B)
    result = MergeSplitService().merge([str(first), str(second)])
    assert result.output_path == str(tmp_path / "a_merged.srt")
    assert result.cue_count == 4
    assert _tuples(Path(result.output_path), "srt") == [
        (1000, 2500, "Hello there."),
        (3000, 4000, "Second line here."),
        (4500, 5500, "Bee one."),
        (6000, 7250, "Bee two."),
    ]


def test_merge_chains_three_files_end_to_end(tmp_path):
    paths = [
        str(_write(tmp_path, name, content))
        for name, content in (
            ("a.srt", SAMPLE_A),
            ("b.srt", SAMPLE_B),
            ("c.srt", SAMPLE_C),
        )
    ]
    result = MergeSplitService().merge(paths)
    # B lands after A's end (4000); C after B's merged end (4000+3250).
    assert _tuples(Path(result.output_path), "srt")[-1] == (8250, 9250, "Cee one.")


def test_merge_keeps_the_user_given_order(tmp_path):
    first = _write(tmp_path, "a.srt", SAMPLE_A)
    second = _write(tmp_path, "b.srt", SAMPLE_B)
    result = MergeSplitService().merge([str(second), str(first)])
    tuples = _tuples(Path(result.output_path), "srt")
    assert tuples[0] == (500, 1500, "Bee one.")
    # A now starts where B ends (3250): 1000+3250, 2500+3250.
    assert tuples[2] == (4250, 5750, "Hello there.")


def test_merge_supports_webvtt(tmp_path):
    first = _write(tmp_path, "a.vtt", VTT_A)
    second = _write(tmp_path, "b.vtt", VTT_B)
    result = MergeSplitService().merge([str(first), str(second)])
    assert result.output_format == "vtt"
    content = Path(result.output_path).read_text(encoding="utf-8")
    assert content.startswith("WEBVTT")
    assert _tuples(Path(result.output_path), "vtt")[-1] == (4500, 5500, "Bee one.")


def test_merge_rejects_mixed_formats(tmp_path):
    first = _write(tmp_path, "a.srt", SAMPLE_A)
    second = _write(tmp_path, "b.vtt", VTT_B)
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().merge([str(first), str(second)])
    assert excinfo.value.error_type == "mixed_formats"


def test_merge_rejects_ass_and_txt_inputs(tmp_path):
    ass = _write(tmp_path, "a.ass", "[Script Info]\nTitle: x\n\n[Events]\n")
    txt = _write(tmp_path, "b.txt", "just some prose\nwith two lines\n")
    srt = _write(tmp_path, "c.srt", SAMPLE_A)
    for bad in (ass, txt):
        with pytest.raises(MergeSplitError) as excinfo:
            MergeSplitService().merge([str(srt), str(bad)])
        assert excinfo.value.error_type == "unsupported_format"


def test_merge_rejects_a_missing_file_and_a_single_input(tmp_path):
    first = _write(tmp_path, "a.srt", SAMPLE_A)
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().merge([str(first), str(tmp_path / "ghost.srt")])
    assert excinfo.value.error_type == "invalid_file"
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().merge([str(first)])
    assert excinfo.value.error_type == "too_few_inputs"


def test_merge_never_overwrites_an_input(tmp_path):
    first = _write(tmp_path, "a.srt", SAMPLE_A)
    second = _write(tmp_path, "b.srt", SAMPLE_B)
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().merge([str(first), str(second)], output_path=str(second))
    assert excinfo.value.error_type == "invalid_output"


def test_merge_rejects_a_file_with_no_readable_cues(tmp_path):
    first = _write(tmp_path, "a.srt", SAMPLE_A)
    broken = _write(tmp_path, "broken.srt", "this is not a subtitle file\n")
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().merge([str(first), str(broken)])
    assert excinfo.value.error_type == "no_cues_found"


def test_merge_treats_an_empty_file_as_a_no_op_contributor(tmp_path):
    first = _write(tmp_path, "a.srt", SAMPLE_A)
    empty = _write(tmp_path, "empty.srt", "")
    second = _write(tmp_path, "b.srt", SAMPLE_B)
    result = MergeSplitService().merge([str(first), str(empty), str(second)])
    assert result.cue_count == 4
    assert _tuples(Path(result.output_path), "srt")[2] == (4500, 5500, "Bee one.")


# Service: ordering precondition and dropped cues


def test_merge_rejects_cues_out_of_order(tmp_path):
    bad = _write(tmp_path, "bad.srt", UNORDERED)
    good = _write(tmp_path, "b.srt", SAMPLE_B)
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().merge([str(good), str(bad)])
    assert excinfo.value.error_type == "cues_out_of_order"


def test_split_by_time_rejects_cues_out_of_order(tmp_path):
    bad = _write(tmp_path, "bad.srt", UNORDERED)
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().split(str(bad), at_ms=2500)
    assert excinfo.value.error_type == "cues_out_of_order"


def test_split_by_count_rejects_cues_out_of_order(tmp_path):
    bad = _write(tmp_path, "bad.srt", UNORDERED)
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().split(str(bad), cue_count=1)
    assert excinfo.value.error_type == "cues_out_of_order"


def test_merge_accepts_cues_sharing_a_start(tmp_path):
    first = _write(tmp_path, "a.srt", SAME_START)
    second = _write(tmp_path, "b.srt", SAMPLE_B)
    result = MergeSplitService().merge([str(first), str(second)])
    assert result.cue_count == 4


def test_merge_reports_the_cues_the_parser_dropped(tmp_path):
    first = _write(tmp_path, "a.srt", WITH_REVERSED)
    second = _write(tmp_path, "c.srt", SAMPLE_C)
    result = MergeSplitService().merge([str(first), str(second)])
    assert result.cue_count == 3
    assert result.parse_issue_count == 1
    assert result.parse_issue_kinds == ["reversed_timing"]


def test_split_reports_the_cues_the_parser_dropped(tmp_path):
    source = _write(tmp_path, "movie.srt", WITH_REVERSED)
    result = MergeSplitService().split(str(source), cue_count=1)
    assert (result.part1_cues, result.part2_cues) == (1, 1)
    assert result.parse_issue_count == 1
    assert result.parse_issue_kinds == ["reversed_timing"]


def test_clean_inputs_report_no_parse_issues(tmp_path):
    first = _write(tmp_path, "a.srt", SAMPLE_A)
    second = _write(tmp_path, "b.srt", SAMPLE_B)
    result = MergeSplitService().merge([str(first), str(second)])
    assert result.parse_issue_count == 0
    assert result.parse_issue_kinds == []


# Service: split by cue count


def test_split_by_count_rebases_the_second_part(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    merged = MergeSplitService().merge(
        [str(source), str(_write(tmp_path, "b.srt", SAMPLE_B))]
    )
    result = MergeSplitService().split(merged.output_path, cue_count=3)
    assert (result.part1_cues, result.part2_cues) == (3, 1)
    # The re-base is the end of the first part's last cue (5500).
    assert result.cut_offset_ms == 5500
    assert _tuples(Path(result.part2_path), "srt") == [(500, 1750, "Bee two.")]


def test_split_by_count_round_trips_through_merge(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    original = _tuples(source, "srt")
    for count in (1,):
        result = MergeSplitService().split(str(source), cue_count=count)
        merged = MergeSplitService().merge([result.part1_path, result.part2_path])
        assert _tuples(Path(merged.output_path), "srt") == original


def test_split_by_count_rejects_out_of_range_counts(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    for bad in (0, -1, 2, 3):
        with pytest.raises(MergeSplitError) as excinfo:
            MergeSplitService().split(str(source), cue_count=bad)
        assert excinfo.value.error_type == "invalid_split_count"


# Service: split by time


def test_split_by_time_keeps_the_straddling_cue_whole_in_part_one(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    # 3500 falls inside the second cue (3000-4000): it stays whole in
    # part one, so the split is between cue 2 and nothing else.
    result = MergeSplitService().split(str(source), at_ms=3500)
    assert (result.part1_cues, result.part2_cues) == (2, 0)
    assert _tuples(Path(result.part1_path), "srt") == _tuples(source, "srt")


def test_split_by_time_rebases_by_the_end_of_part_one(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    result = MergeSplitService().split(str(source), at_ms=3000)
    assert (result.part1_cues, result.part2_cues) == (1, 1)
    # Cut offset is the end of part one's last cue (2500), not 3000.
    assert result.cut_offset_ms == 2500
    assert _tuples(Path(result.part2_path), "srt") == [(500, 1500, "Second line here.")]


def test_split_by_time_round_trips_through_merge(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    original = _tuples(source, "srt")
    for at_ms in (1, 1000, 2500, 3000, 3500, 4000, 999999):
        result = MergeSplitService().split(str(source), at_ms=at_ms)
        merged = MergeSplitService().merge([result.part1_path, result.part2_path])
        assert _tuples(Path(merged.output_path), "srt") == original, at_ms


def test_split_by_time_before_the_first_cue_leaves_part_one_empty(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    result = MergeSplitService().split(str(source), at_ms=500)
    assert (result.part1_cues, result.part2_cues) == (0, 2)
    assert result.cut_offset_ms == 0
    assert _tuples(Path(result.part2_path), "srt") == _tuples(source, "srt")
    assert Path(result.part1_path).read_text(encoding="utf-8").strip() == ""


def test_split_by_time_after_the_last_cue_leaves_part_two_empty(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    result = MergeSplitService().split(str(source), at_ms=60000)
    assert (result.part1_cues, result.part2_cues) == (2, 0)
    assert _tuples(Path(result.part1_path), "srt") == _tuples(source, "srt")


def test_split_by_time_supports_webvtt_and_round_trips(tmp_path):
    source = _write(tmp_path, "movie.vtt", VTT_A)
    original = _tuples(source, "vtt")
    result = MergeSplitService().split(str(source), at_ms=3000)
    assert result.output_format == "vtt"
    assert Path(result.part1_path).read_text(encoding="utf-8").startswith("WEBVTT")
    merged = MergeSplitService().merge([result.part1_path, result.part2_path])
    assert _tuples(Path(merged.output_path), "vtt") == original


def test_split_requires_exactly_one_cut(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().split(str(source))
    assert excinfo.value.error_type == "invalid_split_point"
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().split(str(source), at_ms=1000, cue_count=1)
    assert excinfo.value.error_type == "invalid_split_point"
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().split(str(source), at_ms=-5)
    assert excinfo.value.error_type == "invalid_split_point"


def test_split_never_overwrites_the_input(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().split(str(source), cue_count=1, part1_path=str(source))
    assert excinfo.value.error_type == "invalid_output"


def test_split_rejects_identical_part_paths(tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    same = str(tmp_path / "only.srt")
    with pytest.raises(MergeSplitError) as excinfo:
        MergeSplitService().split(
            str(source), cue_count=1, part1_path=same, part2_path=same
        )
    assert excinfo.value.error_type == "invalid_output"


def test_parse_split_time_accepts_clocks_and_plain_seconds():
    assert parse_split_time("00:01:30.500") == 90500
    assert parse_split_time("01:30,500") == 90500
    assert parse_split_time("90") == 90000
    assert parse_split_time("90.5") == 90500
    assert parse_split_time("0") == 0
    for bad in ("", "abc", "-5", "0.0001", "1:99:00"):
        with pytest.raises(ValueError):
            parse_split_time(bad)


def test_parse_split_time_rejects_non_plain_second_forms():
    for bad in ("1/2", "1e3", "1_0", "+90", "1e-3", ".5", "90."):
        with pytest.raises(ValueError):
            parse_split_time(bad)
    assert parse_split_time("0.001") == 1


# CLI


def test_cli_merge_writes_the_output_and_records_history(tmp_path, capsys):
    import application.cli as cli

    first = _write(tmp_path, "a.srt", SAMPLE_A)
    second = _write(tmp_path, "b.srt", SAMPLE_B)
    db_path = tmp_path / "history.db"
    rc = cli.main(
        ["merge", str(first), str(second), "--db", str(db_path), "--stats-json"]
    )
    assert rc == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].startswith("OK ")
    payload = json.loads(lines[1])
    assert payload["cue_count"] == 4
    assert payload["output_format"] == "srt"
    from application.services.history_store import HistoryStore

    with HistoryStore(db_path) as store:
        rows = store.recent_runs(limit=5, operation="merge")
    assert len(rows) == 1
    assert rows[0]["success"] == 1


def test_cli_merge_rejects_mixed_formats_with_exit_2(tmp_path, capsys):
    import application.cli as cli

    first = _write(tmp_path, "a.srt", SAMPLE_A)
    second = _write(tmp_path, "b.vtt", VTT_B)
    rc = cli.main(["merge", str(first), str(second), "--no-history"])
    assert rc == 2
    assert "mixed_formats" in capsys.readouterr().err


def test_cli_merge_with_one_input_is_an_error(tmp_path, capsys):
    import application.cli as cli

    first = _write(tmp_path, "a.srt", SAMPLE_A)
    rc = cli.main(["merge", str(first), "--no-history"])
    assert rc == 2
    assert "too_few_inputs" in capsys.readouterr().err


def test_cli_split_by_time_and_by_count(tmp_path, capsys):
    import application.cli as cli

    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    rc = cli.main(["split", str(source), "--at", "00:00:03,000", "--no-history"])
    assert rc == 0
    capsys.readouterr()
    assert _tuples(tmp_path / "movie_part2.srt", "srt") == [
        (500, 1500, "Second line here.")
    ]
    out_dir = tmp_path / "elsewhere"
    out_dir.mkdir()
    rc = cli.main(
        [
            "split",
            str(source),
            "--count",
            "1",
            "--output-dir",
            str(out_dir),
            "--no-history",
            "--stats-json",
        ]
    )
    assert rc == 0
    lines = capsys.readouterr().out.strip().splitlines()
    payload = json.loads(lines[1])
    assert payload["part1_cues"] == 1
    assert payload["part1_path"] == str(out_dir / "movie_part1.srt")
    assert (out_dir / "movie_part2.srt").exists()


def test_cli_split_rejects_a_bad_time_and_an_out_of_range_count(tmp_path, capsys):
    import application.cli as cli

    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    rc = cli.main(["split", str(source), "--at", "whenever", "--no-history"])
    assert rc == 2
    assert "invalid split time" in capsys.readouterr().err
    rc = cli.main(["split", str(source), "--count", "2", "--no-history"])
    assert rc == 2
    assert "invalid_split_count" in capsys.readouterr().err


def test_cli_split_requires_a_cut(tmp_path):
    import application.cli as cli

    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    with pytest.raises(SystemExit):
        cli.main(["split", str(source), "--no-history"])


def test_cli_split_records_history(tmp_path, capsys):
    import application.cli as cli

    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    db_path = tmp_path / "history.db"
    rc = cli.main(["split", str(source), "--count", "1", "--db", str(db_path)])
    assert rc == 0
    capsys.readouterr()
    from application.services.history_store import HistoryStore

    with HistoryStore(db_path) as store:
        rows = store.recent_runs(limit=5, operation="split")
    assert len(rows) == 1
    assert rows[0]["success"] == 1
    assert rows[0]["number_of_cues"] == 2


def test_cli_merge_stats_json_reports_dropped_cues(tmp_path, capsys):
    import application.cli as cli

    first = _write(tmp_path, "a.srt", WITH_REVERSED)
    second = _write(tmp_path, "c.srt", SAMPLE_C)
    rc = cli.main(["merge", str(first), str(second), "--no-history", "--stats-json"])
    assert rc == 0
    lines = capsys.readouterr().out.strip().splitlines()
    payload = json.loads(lines[1])
    assert payload["cue_count"] == 3
    assert payload["parse_issue_count"] == 1
    assert payload["parse_issue_kinds"] == ["reversed_timing"]


def test_cli_split_with_a_bad_time_records_the_failure(tmp_path, capsys):
    import application.cli as cli

    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    db_path = tmp_path / "history.db"
    rc = cli.main(["split", str(source), "--at", "whenever", "--db", str(db_path)])
    assert rc == 2
    assert "invalid split time" in capsys.readouterr().err
    from application.services.history_store import HistoryStore

    with HistoryStore(db_path) as store:
        rows = store.recent_runs(limit=5, operation="split")
    assert len(rows) == 1
    assert rows[0]["success"] == 0
    assert rows[0]["error_type"] == "invalid_split_time"


# GUI (Convert page card)


@pytest.fixture
def window(qtbot, qapp):
    from application.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qapp.processEvents()
    yield win
    io_worker = getattr(win, "_io_worker", None)
    if io_worker is not None and io_worker.isRunning():
        io_worker.wait(int(WAIT * 1000))
    win.close()
    qapp.processEvents()


@pytest.fixture
def gui_boxes(monkeypatch):
    from application.ui import main_window as main_window_module

    shown = {"warning": [], "information": [], "critical": []}
    for name in shown:
        monkeypatch.setattr(
            main_window_module.ThemedMessageBox,
            name,
            lambda *args, _name=name, **kwargs: shown[_name].append(args[1:]),
        )
    return shown


def test_gui_mergesplit_mode_switch_shows_only_the_active_row(window):
    window._switch_page(3)
    assert window.cb_mergesplit_op.currentData() == "merge"
    assert window.mergesplit_rows["merge"].isVisible()
    assert not window.mergesplit_rows["split"].isVisible()
    index = window.cb_mergesplit_op.findData("split")
    window.cb_mergesplit_op.setCurrentIndex(index)
    assert window.mergesplit_rows["split"].isVisible()
    assert not window.mergesplit_rows["merge"].isVisible()
    assert window.cb_mergesplit_split_mode.currentData() == "time"
    assert window.mergesplit_split_rows["time"].isVisible()
    assert not window.mergesplit_split_rows["count"].isVisible()


def test_gui_merge_writes_the_merged_output(window, qapp, gui_boxes, tmp_path):
    first = _write(tmp_path, "a.srt", SAMPLE_A)
    second = _write(tmp_path, "b.srt", SAMPLE_B)
    window._on_file_selected(str(first), "")
    window._set_mergesplit_second(str(second))
    window._run_mergesplit()
    expected = tmp_path / "a_merged.srt"
    assert _pump_until(qapp, lambda: len(gui_boxes["information"]) == 1)
    assert _tuples(expected, "srt")[2] == (4500, 5500, "Bee one.")


def test_gui_split_by_count_writes_both_parts(window, qapp, gui_boxes, tmp_path):
    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    window._on_file_selected(str(source), "")
    window.cb_mergesplit_op.setCurrentIndex(window.cb_mergesplit_op.findData("split"))
    window.cb_mergesplit_split_mode.setCurrentIndex(
        window.cb_mergesplit_split_mode.findData("count")
    )
    window.field_mergesplit_count.setText("1")
    window._run_mergesplit()
    part2 = tmp_path / "movie_part2.srt"
    assert _pump_until(qapp, lambda: len(gui_boxes["information"]) == 1)
    assert _tuples(part2, "srt") == [(500, 1500, "Second line here.")]


def test_gui_split_with_an_invalid_count_warns_and_starts_no_worker(
    window, gui_boxes, tmp_path
):
    from application.services.i18n_service import t

    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    window._on_file_selected(str(source), "")
    window.cb_mergesplit_op.setCurrentIndex(window.cb_mergesplit_op.findData("split"))
    window.cb_mergesplit_split_mode.setCurrentIndex(
        window.cb_mergesplit_split_mode.findData("count")
    )
    window.field_mergesplit_count.setText("abc")
    window._run_mergesplit()
    assert len(gui_boxes["warning"]) == 1
    assert gui_boxes["warning"][0][0] == t("mergesplit.invalid_title")
    assert getattr(window, "_io_worker", None) is None


def test_gui_merge_notes_the_cues_the_parser_dropped(window, qapp, gui_boxes, tmp_path):
    from application.services.i18n_service import t

    first = _write(tmp_path, "a.srt", WITH_REVERSED)
    second = _write(tmp_path, "c.srt", SAMPLE_C)
    window._on_file_selected(str(first), "")
    window._set_mergesplit_second(str(second))
    window._run_mergesplit()
    assert _pump_until(qapp, lambda: len(gui_boxes["information"]) == 1)
    text = gui_boxes["information"][0][1]
    assert t("mergesplit.dropped_note", count=1, kinds="reversed_timing") in text


def test_gui_merge_without_a_second_file_warns(window, gui_boxes, tmp_path):
    from application.services.i18n_service import t

    source = _write(tmp_path, "movie.srt", SAMPLE_A)
    window._on_file_selected(str(source), "")
    window._run_mergesplit()
    assert len(gui_boxes["warning"]) == 1
    assert gui_boxes["warning"][0][1] == t("mergesplit.second_req_desc")
    assert getattr(window, "_io_worker", None) is None
