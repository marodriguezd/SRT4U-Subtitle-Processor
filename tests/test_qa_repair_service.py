"""Battery for the QA repair oracle (audit piece D5).

The Blood tools binary is forced off here: these tests pin the pure
Python reference implementation that the port must match byte for byte.
"""

import pytest

from application.services.qa_repair_service import (
    QARepairError,
    QARepairService,
)
from application.services.subtitle_service import SubtitleItem


@pytest.fixture(autouse=True)
def _oracle_only(monkeypatch):
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")


def _items(*specs):
    return [
        SubtitleItem(index=index, start_ms=start, end_ms=end, text=text)
        for index, start, end, text in specs
    ]


def _skipped(result, rule):
    return [skip for skip in result.skipped if skip.rule == rule]


def test_overlap_trims_the_earlier_cue():
    service = QARepairService()
    result = service.repair_items(
        _items((1, 1000, 3000, "First."), (2, 2500, 4000, "Second."))
    )
    assert [(i.start_ms, i.end_ms) for i in result.items] == [
        (1000, 2500),
        (2500, 4000),
    ]
    assert len(result.actions) == 1
    action = result.actions[0]
    assert (action.rule, action.kind) == ("overlap", "trim_end")
    assert action.detail == {"old_end": 3000, "new_end": 2500, "overlaps_with": 2}
    assert not _skipped(result, "overlap")
    assert service.last_tools_used is False


def test_overlap_chain_trims_each_earlier_cue():
    result = QARepairService().repair_items(
        _items(
            (1, 0, 5000, "One."),
            (2, 2000, 6000, "Two."),
            (3, 4000, 9000, "Three."),
        )
    )
    assert [(i.start_ms, i.end_ms) for i in result.items] == [
        (0, 2000),
        (2000, 4000),
        (4000, 9000),
    ]
    assert [a.kind for a in result.actions] == ["trim_end", "trim_end"]


def test_simultaneous_start_is_reported_not_repaired():
    result = QARepairService().repair_items(
        _items((1, 1000, 3000, "Long."), (2, 1000, 2000, "Short."))
    )
    assert [(i.start_ms, i.end_ms) for i in result.items] == [
        (1000, 3000),
        (1000, 2000),
    ]
    assert result.actions == []
    reasons = {skip.reason for skip in _skipped(result, "overlap")}
    assert reasons == {"simultaneous_start"}


def test_empty_cue_is_removed_and_the_rest_renumbered():
    result = QARepairService().repair_items(
        _items(
            (1, 1000, 2000, "Hello."),
            (2, 2500, 3500, "<i></i>"),
            (3, 4000, 5000, "World."),
        )
    )
    assert [item.index for item in result.items] == [1, 2]
    assert [item.text for item in result.items] == ["Hello.", "World."]
    assert [a.kind for a in result.actions] == ["remove_cue", "renumber"]


def test_nbsp_only_cue_counts_as_empty():
    result = QARepairService().repair_items(
        _items((1, 1000, 2000, "\u00a0"), (2, 2500, 3500, "Text."))
    )
    assert [item.text for item in result.items] == ["Text."]


def test_zero_duration_cue_is_extended_to_the_minimum():
    result = QARepairService().repair_items(_items((1, 1000, 1000, "Stuck.")))
    assert [(i.start_ms, i.end_ms) for i in result.items] == [(1000, 2000)]
    action = result.actions[0]
    assert action.kind == "fix_interval"
    assert action.detail == {
        "old_start": 1000,
        "old_end": 1000,
        "new_start": 1000,
        "new_end": 2000,
    }


def test_negative_start_is_clamped_to_zero():
    result = QARepairService().repair_items(_items((1, -500, -100, "Early.")))
    assert [(i.start_ms, i.end_ms) for i in result.items] == [(0, 1000)]


def test_interval_fix_refused_when_it_would_overlap_next():
    result = QARepairService().repair_items(
        _items((1, 1000, 1000, "Stuck."), (2, 1500, 2500, "Next."))
    )
    assert [(i.start_ms, i.end_ms) for i in result.items] == [
        (1000, 1000),
        (1500, 2500),
    ]
    assert result.actions == []
    skips = _skipped(result, "invalid_timecode")
    assert [skip.reason for skip in skips] == ["would_overlap_next"]


def test_interval_fix_refused_when_it_would_overlap_previous():
    result = QARepairService().repair_items(
        _items((1, 500, 2000, "Previous."), (2, 1500, 1500, "Stuck."))
    )
    assert result.actions == []
    skips = _skipped(result, "invalid_timecode")
    assert [skip.reason for skip in skips] == ["would_overlap_previous"]


def test_duplicate_and_gapped_indices_are_renumbered():
    result = QARepairService().repair_items(
        _items(
            (1, 1000, 2000, "One."),
            (1, 2500, 3500, "Two."),
            (4, 4000, 5000, "Three."),
        )
    )
    assert [item.index for item in result.items] == [1, 2, 3]
    assert [a.kind for a in result.actions] == ["renumber"]
    assert result.actions[0].detail == {"count": 3}


def test_well_formed_indices_are_left_alone():
    result = QARepairService().repair_items(
        _items((1, 1000, 2000, "One."), (2, 2500, 3500, "Two."))
    )
    assert result.actions == []
    assert result.skipped == []


def test_report_only_findings_carry_their_reasons():
    result = QARepairService().repair_items(
        _items(
            (1, 1000, 20000, "Line one.\nLine two.\nLine three."),
            (2, 21000, 23000, "Line one.\nLine two.\nLine three."),
        )
    )
    assert result.actions == []
    reasons = {(skip.rule, skip.reason) for skip in result.skipped}
    assert ("too_many_lines", "layout_is_editorial") in reasons
    assert ("duration_too_long", "advisory_threshold") in reasons
    assert ("duplicate_subtitle", "repetition_may_be_intentional") in reasons


def test_non_monotonic_order_is_never_reordered():
    result = QARepairService().repair_items(
        _items((1, 5000, 6000, "Later first."), (2, 1000, 2000, "Earlier second."))
    )
    assert [item.index for item in result.items] == [1, 2]
    assert result.actions == []
    skips = _skipped(result, "non_monotonic_order")
    assert [skip.reason for skip in skips] == ["reordering_is_a_choice"]


def test_only_rules_restricts_the_passes():
    result = QARepairService().repair_items(
        _items((5, 1000, 3000, ""), (9, 2500, 4000, "Second.")),
        only_rules={"overlap"},
    )
    # The empty cue stays (its rule was not selected) and indices stay.
    assert [item.index for item in result.items] == [5, 9]
    assert [(i.start_ms, i.end_ms) for i in result.items] == [
        (1000, 2500),
        (2500, 4000),
    ]


def test_input_items_are_never_mutated():
    items = _items((1, 1000, 3000, "First."), (2, 2500, 4000, "Second."))
    QARepairService().repair_items(items)
    assert [(i.start_ms, i.end_ms) for i in items] == [(1000, 3000), (2500, 4000)]


def test_repair_one_overlap_fixes_only_that_pair():
    items = _items(
        (1, 1000, 3000, "A one."),
        (2, 2500, 4000, "A two."),
        (3, 5000, 8000, "B one."),
        (4, 7000, 9000, "B two."),
    )
    result = QARepairService().repair_one(items, "overlap", 4)
    assert [(i.start_ms, i.end_ms) for i in result.items] == [
        (1000, 3000),
        (2500, 4000),
        (5000, 7000),
        (7000, 9000),
    ]
    assert len(result.actions) == 1


def test_repair_one_report_only_returns_the_reason():
    items = _items((1, 1000, 3000, "One.\nTwo.\nThree."))
    result = QARepairService().repair_one(items, "too_many_lines", 1)
    assert result.actions == []
    assert [(s.rule, s.reason) for s in result.skipped] == [
        ("too_many_lines", "layout_is_editorial")
    ]


def test_repair_one_missing_cue_raises():
    with pytest.raises(QARepairError) as excinfo:
        QARepairService().repair_one(_items((1, 1000, 2000, "One.")), "overlap", 9)
    assert excinfo.value.error_type == "finding_not_found"


def test_repair_one_unknown_rule_raises():
    with pytest.raises(QARepairError) as excinfo:
        QARepairService().repair_one(_items((1, 1000, 2000, "One.")), "bogus", 1)
    assert excinfo.value.error_type == "unknown_rule"


def test_only_rules_with_an_unknown_rule_raises():
    with pytest.raises(QARepairError) as excinfo:
        QARepairService().repair_items(
            _items((1, 1000, 2000, "One.")), only_rules={"bogus"}
        )
    assert excinfo.value.error_type == "unknown_rule"


def test_result_dict_shape():
    result = QARepairService().repair_items(
        _items((1, 1000, 3000, "First."), (2, 2500, 4000, "Second."))
    )
    payload = result.to_dict()
    assert payload["actions"][0]["kind"] == "trim_end"
    assert payload["report_after"]["passed"] is True
    assert set(payload) == {"actions", "skipped", "report_after", "duration_ms"}


SRT_WITH_ISSUES = """1
00:00:01,000 --> 00:00:03,000
First line here.

2
00:00:02,500 --> 00:00:04,000
Second line here.

3
00:00:05,000 --> 00:00:06,000

4
00:00:07,000 --> 00:00:08,000
Fourth line here.
"""


def test_repair_file_writes_beside_the_original(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(SRT_WITH_ISSUES, encoding="utf-8")
    before = source.read_bytes()
    result = QARepairService().repair_file(str(source))
    assert result.output_path == str(tmp_path / "movie_repaired.srt")
    assert source.read_bytes() == before
    assert result.report_before.error_count + result.report_before.warning_count > 0
    assert result.report_after.error_count == 0
    assert [a.kind for a in result.actions] == ["trim_end"]
    # The textless block never became a cue: the parser dropped it.
    assert [block["kind"] for block in result.dropped_blocks] == ["empty_cue"]
    repaired = (tmp_path / "movie_repaired.srt").read_text(encoding="utf-8")
    assert "00:00:02,500" in repaired


def test_repair_file_refuses_to_replace_its_input(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(SRT_WITH_ISSUES, encoding="utf-8")
    with pytest.raises(QARepairError) as excinfo:
        QARepairService().repair_file(str(source), output_path=str(source))
    assert excinfo.value.error_type == "invalid_output"


def test_repair_file_missing_input_raises(tmp_path):
    with pytest.raises(QARepairError) as excinfo:
        QARepairService().repair_file(str(tmp_path / "absent.srt"))
    assert excinfo.value.error_type == "invalid_file"


def test_repair_file_reports_blocks_the_parser_dropped(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(
        "1\n00:00:03,000 --> 00:00:01,000\nBackwards cue.\n\n"
        "2\n00:00:05,000 --> 00:00:06,500\nKept cue.\n",
        encoding="utf-8",
    )
    result = QARepairService().repair_file(str(source))
    assert [block["kind"] for block in result.dropped_blocks] == ["reversed_timing"]
    assert [item.text for item in result.items] == ["Kept cue."]


def test_repair_file_fixes_a_zero_duration_cue(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(
        "1\n00:00:01,000 --> 00:00:01,000\nZero length.\n",
        encoding="utf-8",
    )
    result = QARepairService().repair_file(str(source))
    assert [(i.start_ms, i.end_ms) for i in result.items] == [(1000, 2000)]


MIXED_SOURCE_SRT = """1
00:00:01,000 --> 00:00:03,000
One.
Two.
Three.

2
00:00:04,000 --> 00:00:05,000

3
not a timecode
Absorbed by the cue above.

4
00:00:09,000 --> 00:00:08,000
Backwards.

5
00:00:10,000 --> 00:00:12,000
Last one.
"""

GAP_SRT = """1
00:00:01,000 --> 00:00:02,000
One.

2
00:00:03,000 --> 00:00:04,000
Two.

4
00:00:05,000 --> 00:00:06,000
Four.
"""

ZERO_DURATION_SRT = """1
00:00:01,000 --> 00:00:02,000
One.

2
00:00:03,000 --> 00:00:03,000
Zero length.
"""

ZERO_DURATION_VTT = """WEBVTT

00:00:01.000 --> 00:00:02.000
One.

00:00:03.000 --> 00:00:03.000
Zero length.
"""

ZERO_DURATION_GUARDED_VTT = """WEBVTT

00:00:00.000 --> 00:00:05.000
One.

00:00:03.000 --> 00:00:03.000
Zero length.
"""

ZERO_DURATION_ASS = """[Script Info]
Title: Zero duration
ScriptType: v4.00+

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,20,&H00FFFFFF,&H0000FFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,One.
Dialogue: 0,0:00:03.00,0:00:03.00,Default,,0,0,0,,Zero length.
"""


def _accounted_keys(result):
    keys = {(action.rule, action.subtitle_index) for action in result.actions}
    keys |= {(skip.rule, skip.subtitle_index) for skip in result.skipped}
    return keys


def test_repair_file_accounts_for_every_source_finding(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(MIXED_SOURCE_SRT, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    before = {(f.rule, f.subtitle_index) for f in result.report_before.findings}
    assert before  # the fixture really exercises the accounting
    assert before <= _accounted_keys(result)
    triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
    assert ("empty_subtitle", 2, "source_block_not_in_cues") in triples
    assert ("invalid_timecode", 3, "source_block_not_in_cues") in triples
    assert ("invalid_timecode", 4, "source_block_not_in_cues") in triples
    assert [block["kind"] for block in result.dropped_blocks] == ["reversed_timing"]


def test_repair_file_accounts_for_the_numbering_gap(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(GAP_SRT, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    assert result.actions == []
    assert {(f.rule, f.subtitle_index) for f in result.report_before.findings} == {
        ("invalid_format", 3)
    }
    assert {(s.rule, s.subtitle_index, s.reason) for s in result.skipped} == {
        ("invalid_format", 3, "source_structure")
    }
    assert result.report_after.findings == []


def test_repair_file_vtt_zero_duration_twin_is_covered_by_the_fix(tmp_path):
    source = tmp_path / "movie.vtt"
    source.write_text(ZERO_DURATION_VTT, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    twins = [f for f in result.report_before.findings if f.rule == "invalid_timecode"]
    assert len(twins) == 2  # the cue finding and its source-level twin
    assert [(a.rule, a.kind, a.subtitle_index) for a in result.actions] == [
        ("invalid_timecode", "fix_interval", 2)
    ]
    assert _skipped(result, "invalid_timecode") == []
    before = {(f.rule, f.subtitle_index) for f in result.report_before.findings}
    assert before <= _accounted_keys(result)


def test_repair_file_ass_zero_duration_twin_is_covered_by_the_fix(tmp_path):
    source = tmp_path / "movie.ass"
    source.write_text(ZERO_DURATION_ASS, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    twins = [f for f in result.report_before.findings if f.rule == "invalid_timecode"]
    assert len(twins) == 2  # the cue finding and its source-level twin
    assert [(a.rule, a.kind, a.subtitle_index) for a in result.actions] == [
        ("invalid_timecode", "fix_interval", 2)
    ]
    assert _skipped(result, "invalid_timecode") == []
    before = {(f.rule, f.subtitle_index) for f in result.report_before.findings}
    assert before <= _accounted_keys(result)


def test_repair_file_srt_zero_duration_has_no_source_twin(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(ZERO_DURATION_SRT, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    findings = [
        f for f in result.report_before.findings if f.rule == "invalid_timecode"
    ]
    assert len(findings) == 1  # SRT source validation suppresses the twin
    assert [(a.rule, a.kind, a.subtitle_index) for a in result.actions] == [
        ("invalid_timecode", "fix_interval", 2)
    ]
    assert _skipped(result, "invalid_timecode") == []


def test_repair_file_vtt_zero_duration_guarded_fix_reports_the_guard_once(tmp_path):
    source = tmp_path / "movie.vtt"
    source.write_text(ZERO_DURATION_GUARDED_VTT, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    assert result.actions == []
    triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
    assert triples == {("invalid_timecode", 2, "would_overlap_previous")}
    before = {(f.rule, f.subtitle_index) for f in result.report_before.findings}
    assert before <= _accounted_keys(result)


def test_repair_file_one_source_finding_answers_with_its_reason(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(MIXED_SOURCE_SRT, encoding="utf-8")
    service = QARepairService()
    for rule, index in (("empty_subtitle", 2), ("invalid_timecode", 3)):
        result = service.repair_file(str(source), only_finding=(rule, index))
        assert result.actions == []
        triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
        assert (rule, index, "source_block_not_in_cues") in triples


def test_repair_file_one_gap_finding_answers_with_its_reason(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(GAP_SRT, encoding="utf-8")
    result = QARepairService().repair_file(
        str(source), only_finding=("invalid_format", 3)
    )
    assert result.actions == []
    assert {(s.rule, s.subtitle_index, s.reason) for s in result.skipped} == {
        ("invalid_format", 3, "source_structure")
    }


def test_repair_file_one_absent_finding_still_raises(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(SRT_WITH_ISSUES, encoding="utf-8")
    service = QARepairService()
    with pytest.raises(QARepairError) as excinfo:
        service.repair_file(str(source), only_finding=("overlap", 99))
    assert excinfo.value.error_type == "finding_not_found"
    with pytest.raises(QARepairError) as excinfo:
        service.repair_file(str(source), only_finding=("bogus", 1))
    assert excinfo.value.error_type == "unknown_rule"


MIXED_ZERO_SRT = """1
00:00:01,000 --> 00:00:03,000
One.
Two.
Three.

2
00:00:04,000 --> 00:00:05,000

3
not a timecode
Absorbed by the cue above.

4
00:00:09,000 --> 00:00:08,000
Backwards.

5
00:00:10,000 --> 00:00:10,000
Zero length.
"""

DROPPED_THEN_ZERO_VTT = """WEBVTT

00:00:05.000 --> 00:00:04.000
Backwards.

00:00:03.000 --> 00:00:03.000
Zero length.
"""

DROPPED_GUARDED_ZERO_VTT = """WEBVTT

00:00:09.000 --> 00:00:08.000
Backwards.

00:00:00.000 --> 00:00:05.000
Wide.

00:00:03.000 --> 00:00:03.000
Zero length.
"""

SUPPRESSED_ORDER_SRT = """1
00:00:05,000 --> 00:00:05,000

2
00:00:05,000 --> 00:00:05,000
First.

3
00:00:05,000 --> 00:00:05,000
Second.
"""


def _ass_with_dialogues(*dialogues):
    header = ZERO_DURATION_ASS.split("Dialogue:")[0]
    return header + "".join(f"Dialogue: {line}\n" for line in dialogues)


DROPPED_THEN_ZERO_ASS = _ass_with_dialogues(
    "0,0:00:05.00,0:00:04.00,Default,,0,0,0,,Backwards.",
    "0,0:00:03.00,0:00:03.00,Default,,0,0,0,,Zero length.",
)

EMPTY_THEN_ZERO_ASS = _ass_with_dialogues(
    "0,0:00:03.00,0:00:03.00,Default,,0,0,0,,",
    "0,0:00:03.00,0:00:03.00,Default,,0,0,0,,Zero length.",
)


def test_repair_file_srt_garbage_finding_is_not_swallowed_by_a_collision(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(MIXED_ZERO_SRT, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    # The zero cue (block 5, cue 3) is repaired; the garbage block's own
    # finding (block 3) only collides with that action by ordinal.
    assert [(a.rule, a.kind, a.subtitle_index) for a in result.actions] == [
        ("invalid_timecode", "fix_interval", 3)
    ]
    triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
    assert ("invalid_timecode", 3, "source_block_not_in_cues") in triples
    assert ("invalid_timecode", 4, "source_block_not_in_cues") in triples
    assert ("empty_subtitle", 2, "source_block_not_in_cues") in triples
    before = {(f.rule, f.subtitle_index) for f in result.report_before.findings}
    assert before <= _accounted_keys(result)


def test_repair_file_vtt_twin_after_a_dropped_block_is_covered(tmp_path):
    source = tmp_path / "movie.vtt"
    source.write_text(DROPPED_THEN_ZERO_VTT, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    # The dropped block shifts the spaces: the twin is block 2 but cue 1.
    assert [(a.rule, a.kind, a.subtitle_index) for a in result.actions] == [
        ("invalid_timecode", "fix_interval", 1)
    ]
    triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
    assert triples == {("invalid_timecode", 1, "source_block_not_in_cues")}
    assert [(i.start_ms, i.end_ms) for i in result.items] == [(3000, 4000)]


def test_repair_file_ass_twin_after_a_dropped_dialogue_is_covered(tmp_path):
    source = tmp_path / "movie.ass"
    source.write_text(DROPPED_THEN_ZERO_ASS, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    assert [(a.rule, a.kind, a.subtitle_index) for a in result.actions] == [
        ("invalid_timecode", "fix_interval", 1)
    ]
    triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
    assert triples == {("invalid_timecode", 1, "source_block_not_in_cues")}
    assert [(i.start_ms, i.end_ms) for i in result.items] == [(3000, 4000)]


def test_repair_file_vtt_guarded_twin_after_a_drop_keeps_the_guard_reason(tmp_path):
    source = tmp_path / "movie.vtt"
    source.write_text(DROPPED_GUARDED_ZERO_VTT, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    assert result.actions == []
    triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
    assert triples == {
        ("invalid_timecode", 1, "source_block_not_in_cues"),
        ("invalid_timecode", 2, "would_overlap_previous"),
        ("invalid_timecode", 3, "would_overlap_previous"),
    }


def test_repair_file_srt_suppression_order_pairs_the_right_twin(tmp_path):
    source = tmp_path / "movie.srt"
    source.write_text(SUPPRESSED_ORDER_SRT, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    # Only block 3's source finding survives SRT suppression; its twin is
    # cue 2, the one cue whose fix went through (cue 1 was guard-refused).
    assert [(a.rule, a.kind, a.subtitle_index) for a in result.actions] == [
        ("invalid_timecode", "fix_interval", 2)
    ]
    triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
    assert triples == {("invalid_timecode", 1, "would_overlap_next")}
    before = {(f.rule, f.subtitle_index) for f in result.report_before.findings}
    assert before == {
        ("invalid_timecode", 1),
        ("invalid_timecode", 2),
        ("invalid_timecode", 3),
    }


def test_repair_file_ass_empty_dialogue_does_not_steal_the_twin(tmp_path):
    source = tmp_path / "movie.ass"
    source.write_text(EMPTY_THEN_ZERO_ASS, encoding="utf-8")
    result = QARepairService().repair_file(str(source))
    assert [(a.rule, a.kind, a.subtitle_index) for a in result.actions] == [
        ("invalid_timecode", "fix_interval", 1)
    ]
    triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
    assert triples == {("invalid_timecode", 1, "source_block_not_in_cues")}
    assert [(i.start_ms, i.end_ms) for i in result.items] == [(3000, 4000)]


def test_repair_file_one_misaligned_twin_repairs_through_its_cue(tmp_path):
    source = tmp_path / "movie.vtt"
    source.write_text(DROPPED_THEN_ZERO_VTT, encoding="utf-8")
    result = QARepairService().repair_file(
        str(source), only_finding=("invalid_timecode", 2)
    )
    assert [(a.rule, a.kind, a.subtitle_index) for a in result.actions] == [
        ("invalid_timecode", "fix_interval", 1)
    ]
    assert [(i.start_ms, i.end_ms) for i in result.items] == [(3000, 4000)]
    triples = {(s.rule, s.subtitle_index, s.reason) for s in result.skipped}
    assert ("invalid_timecode", 2, "source_block_not_in_cues") not in triples
    assert ("invalid_timecode", 1, "source_block_not_in_cues") in triples
