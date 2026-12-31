"""Pure-logic battery for the Studio edit service (audit piece D4).

The module pins the tools binary away, so every call lands on the
Python implementation: this is the oracle the Blood port is
certified against, exercised here on its own terms.
"""

import pytest

from application.services.studio_edit_service import (
    CueMatch,
    StudioEditError,
    StudioEditService,
    find_matches,
    find_next,
    nudge_cue,
    replace_all,
    replace_match,
    set_cue_times,
)
from application.services.subtitle_service import SubtitleItem


@pytest.fixture(autouse=True)
def _no_tools_binary(monkeypatch):
    """Keep the service on its Python path for the whole module."""
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")


def _items(*specs):
    return [
        SubtitleItem(index=i + 1, start_ms=start, end_ms=end, text=text)
        for i, (start, end, text) in enumerate(specs)
    ]


def _three():
    return _items(
        (1000, 2000, "Hello world."),
        (2500, 4000, "Second cue here."),
        (4500, 6000, "Hello again, world."),
    )


def _error_type(fn, *args, **kwargs):
    with pytest.raises(StudioEditError) as caught:
        fn(*args, **kwargs)
    return caught.value.error_type


# set_cue_times


def test_set_times_moves_one_cue_and_keeps_the_rest():
    items = _three()
    moved = set_cue_times(items, 1, 2600, 3900)
    assert (moved.start_ms, moved.end_ms) == (2600, 3900)
    assert moved.text == "Second cue here."
    assert (items[1].start_ms, items[1].end_ms) == (2500, 4000)


def test_set_times_touching_neighbours_is_allowed():
    items = _three()
    moved = set_cue_times(items, 1, 2000, 4500)
    assert (moved.start_ms, moved.end_ms) == (2000, 4500)


def test_set_times_end_equal_start_is_refused():
    assert _error_type(set_cue_times, _three(), 0, 1500, 1500) == "end_not_after_start"


def test_set_times_end_before_start_is_refused():
    assert _error_type(set_cue_times, _three(), 0, 1800, 1200) == "end_not_after_start"


def test_set_times_negative_start_is_refused():
    assert _error_type(set_cue_times, _three(), 0, -100, 900) == "negative_time"


def test_set_times_overlapping_previous_is_refused():
    assert _error_type(set_cue_times, _three(), 1, 1999, 3900) == "overlaps_previous"


def test_set_times_overlapping_next_is_refused():
    assert _error_type(set_cue_times, _three(), 1, 2600, 4501) == "overlaps_next"


def test_set_times_on_the_only_cue_has_no_neighbours():
    items = _items((1000, 2000, "Alone."))
    moved = set_cue_times(items, 0, 0, 500)
    assert (moved.start_ms, moved.end_ms) == (0, 500)


def test_set_times_first_and_last_cue_edges():
    items = _three()
    assert set_cue_times(items, 0, 0, 2500).start_ms == 0
    assert set_cue_times(items, 2, 4000, 999999).end_ms == 999999
    assert _error_type(set_cue_times, items, 0, 500, 2501) == "overlaps_next"
    assert _error_type(set_cue_times, items, 2, 3999, 5000) == "overlaps_previous"


def test_set_times_index_out_of_range():
    assert _error_type(set_cue_times, _three(), 3, 0, 1) == "index_out_of_range"
    assert _error_type(set_cue_times, _three(), -1, 0, 1) == "index_out_of_range"
    assert _error_type(set_cue_times, [], 0, 0, 1) == "index_out_of_range"


def test_refusal_leaves_the_items_untouched():
    items = _three()
    _error_type(set_cue_times, items, 1, 100, 4600)
    assert [(i.start_ms, i.end_ms) for i in items] == [
        (1000, 2000),
        (2500, 4000),
        (4500, 6000),
    ]


# nudge_cue


def test_nudge_moves_both_ends_by_the_delta():
    items = _three()
    moved = nudge_cue(items, 1, 100)
    assert (moved.start_ms, moved.end_ms) == (2600, 4100)
    moved = nudge_cue(items, 1, -100)
    assert (moved.start_ms, moved.end_ms) == (2400, 3900)


def test_nudge_that_steps_on_a_neighbour_is_refused():
    items = _three()
    assert _error_type(nudge_cue, items, 1, 501) == "overlaps_next"
    assert _error_type(nudge_cue, items, 1, -501) == "overlaps_previous"


def test_nudge_before_zero_is_refused():
    assert _error_type(nudge_cue, _three(), 0, -1001) == "negative_time"


def test_nudge_exactly_to_a_neighbour_edge_is_allowed():
    items = _three()
    moved = nudge_cue(items, 1, 500)
    assert moved.end_ms == 4500
    moved = nudge_cue(items, 1, -500)
    assert moved.start_ms == 2000


# find


def test_find_matches_reports_cue_offset_and_length():
    matches = find_matches(_three(), "Hello")
    assert matches == [CueMatch(0, 0, 5), CueMatch(2, 0, 5)]


def test_find_matches_is_case_sensitive_by_default():
    assert find_matches(_three(), "hello") == []
    assert find_matches(_three(), "hello", case_sensitive=False) == [
        CueMatch(0, 0, 5),
        CueMatch(2, 0, 5),
    ]


def test_find_matches_folds_latin1_capitals():
    items = _items((0, 1000, "Élève À la carte"), (1500, 2000, "élève"))
    assert find_matches(items, "ÉLÈVE", case_sensitive=False) == [
        CueMatch(0, 0, 5),
        CueMatch(1, 0, 5),
    ]
    assert find_matches(items, "à", case_sensitive=False) == [CueMatch(0, 6, 1)]


def test_find_matches_does_not_fold_the_multiplication_sign():
    items = _items((0, 1000, "2×3 and 2x3"))
    assert find_matches(items, "×", case_sensitive=False) == [CueMatch(0, 1, 1)]


def test_find_matches_empty_query_finds_nothing():
    assert find_matches(_three(), "") == []
    assert find_matches(_three(), "", case_sensitive=False) == []


def test_find_matches_no_results():
    assert find_matches(_three(), "absent") == []
    assert find_matches([], "Hello") == []


def test_find_matches_are_non_overlapping():
    items = _items((0, 1000, "aaaa"))
    assert find_matches(items, "aa") == [CueMatch(0, 0, 2), CueMatch(0, 2, 2)]
    items = _items((0, 1000, "aaa"))
    assert find_matches(items, "aa") == [CueMatch(0, 0, 2)]


def test_find_next_advances_and_wraps():
    items = _three()
    first = find_next(items, "Hello")
    assert first == CueMatch(0, 0, 5)
    second = find_next(items, "Hello", after_cue=0, after_offset=5)
    assert second == CueMatch(2, 0, 5)
    wrapped = find_next(items, "Hello", after_cue=2, after_offset=5)
    assert wrapped == CueMatch(0, 0, 5)


def test_find_next_without_matches_is_none():
    assert find_next(_three(), "absent") is None
    assert find_next([], "Hello") is None


# replace


def test_replace_match_splices_one_span():
    items = _three()
    match = find_matches(items, "world")[0]
    assert replace_match(items, match, "there") == "Hello there."
    assert items[0].text == "Hello world."


def test_replace_match_out_of_range_is_refused():
    items = _three()
    stale = CueMatch(0, 40, 5)
    assert _error_type(replace_match, items, stale, "x") == "match_out_of_range"
    gone = CueMatch(9, 0, 1)
    assert _error_type(replace_match, items, gone, "x") == "index_out_of_range"


def test_replace_one_by_one_advances_through_the_cues():
    items = _items((0, 1000, "one cat"), (1500, 2000, "two cats"), (2500, 3000, "cat"))
    cursor = (0, 0)
    seen = []
    for _ in range(3):
        match = find_next(items, "cat", after_cue=cursor[0], after_offset=cursor[1])
        assert match is not None
        new_text = replace_match(items, match, "dog")
        items[match.cue_index] = SubtitleItem(
            index=items[match.cue_index].index,
            start_ms=items[match.cue_index].start_ms,
            end_ms=items[match.cue_index].end_ms,
            text=new_text,
        )
        seen.append(new_text)
        cursor = (match.cue_index, match.offset + len("dog"))
    assert seen == ["one dog", "two dogs", "dog"]
    assert find_next(items, "cat", after_cue=cursor[0], after_offset=cursor[1]) is None


def test_replace_all_replaces_every_match_and_counts():
    items = _three()
    replaced, total = replace_all(items, "world", "there")
    assert total == 2
    assert [i.text for i in replaced] == [
        "Hello there.",
        "Second cue here.",
        "Hello again, there.",
    ]
    assert items[0].text == "Hello world."


def test_replace_all_case_insensitive_keeps_surrounding_case():
    items = _items((0, 1000, "Hello HELLO hello"))
    replaced, total = replace_all(items, "hello", "bye", case_sensitive=False)
    assert total == 3
    assert replaced[0].text == "bye bye bye"


def test_replace_all_without_matches_counts_zero():
    replaced, total = replace_all(_three(), "absent", "x")
    assert total == 0
    assert [i.text for i in replaced] == [i.text for i in _three()]


def test_replace_all_empty_query_is_refused():
    assert _error_type(replace_all, _three(), "", "x") == "empty_query"


def test_replace_all_empty_replacement_deletes():
    replaced, total = replace_all(_three(), "Hello ", "")
    assert total == 2
    assert replaced[0].text == "world."
    assert replaced[2].text == "again, world."


# The delegating service, pinned to Python


def test_service_uses_python_and_reports_it():
    service = StudioEditService()
    items = _three()
    moved = service.set_cue_times(items, 1, 2600, 3900)
    assert service.last_tools_used is False
    assert (moved.start_ms, moved.end_ms) == (2600, 3900)
    assert service.find_matches(items, "Hello") == [
        CueMatch(0, 0, 5),
        CueMatch(2, 0, 5),
    ]
    assert service.last_tools_used is False
    replaced, total = service.replace_all(items, "world", "there")
    assert (total, service.last_tools_used) == (2, False)
    assert replaced[0].text == "Hello there."


def test_service_refusals_match_the_pure_functions():
    service = StudioEditService()
    items = _three()
    assert (
        _error_type(service.set_cue_times, items, 1, 100, 4600) == "overlaps_previous"
    )
    assert _error_type(service.nudge_cue, items, 0, -5000) == "negative_time"
    assert _error_type(service.replace_all, items, "", "x") == "empty_query"
