"""Post-stage contract tests (P3): reconciliation, digits, segmentation.

The seam property is certified against the long-form study's failure
(duplicated words at the touches): zone ownership by the later unit,
the cross-unit duplicate guard, and the adversarial touches — a word
centered exactly on the boundary, a rescue spilling past its span, a
language change glued to the seam, digits in the two measured cases.
"""

from typing import List, Optional, Tuple

from application.services.transcription_cohere import (
    RoutedUnit,
    assemble_routed_units,
    parse_ojf_words,
)
from application.services.transcription_post import (
    PostUnit,
    PostWord,
    assemble_units,
    format_word_digits,
    reconcile_units,
)


def _word(start: int, end: int, text: str) -> PostWord:
    return PostWord(start, end, text)


def _unit(
    start: int, end: int, language: Optional[str], words: List[PostWord]
) -> PostUnit:
    return PostUnit(start, end, language, tuple(words))


def _texts(words: List[PostWord]) -> List[str]:
    return [word.text for word in words]


def test_zone_ownership_later_unit_wins() -> None:
    earlier = _unit(
        0,
        60_000,
        "en",
        [
            _word(100, 900, "Alpha"),
            _word(54_500, 55_500, "edge"),
            _word(59_000, 59_500, "stale"),
        ],
    )
    later = _unit(55_000, 70_000, "en", [_word(59_000, 59_600, "Gamma")])
    # "edge" is centered exactly on the later unit's start: the zone
    # belongs to the later unit, so both earlier copies in it are dropped.
    assert _texts(reconcile_units([earlier, later])) == ["Alpha", "Gamma"]


def test_zone_ownership_one_later_word_supersedes_all_earlier_in_zone() -> None:
    earlier = _unit(
        0,
        60_000,
        "en",
        [
            _word(100, 900, "Alpha"),
            _word(56_000, 56_400, "casa"),
            _word(58_000, 58_400, "perdida"),
        ],
    )
    later = _unit(55_000, 70_000, "en", [_word(57_000, 57_400, "hogar")])
    # The later unit is an alternative decoding of the zone: its one
    # centered word supersedes both of the earlier unit's words there.
    assert _texts(reconcile_units([earlier, later])) == ["Alpha", "hogar"]


def test_zone_ownership_empty_later_copy_keeps_earlier_words() -> None:
    earlier = _unit(
        0, 60_000, "en", [_word(100, 900, "Alpha"), _word(59_000, 59_500, "stale")]
    )
    later = _unit(55_000, 70_000, "en", [_word(65_000, 65_600, "late")])
    assert _texts(reconcile_units([earlier, later])) == ["Alpha", "stale", "late"]


def test_duplicate_guard_drops_the_spilling_guest_copy() -> None:
    window = _unit(
        0,
        20_000,
        "es",
        [_word(5_000, 5_400, "ven"), _word(12_050, 12_400, "hola")],
    )
    rescue = _unit(
        10_000,
        12_000,
        "es",
        [_word(10_000, 11_000, "mira"), _word(11_800, 12_300, "hola")],
    )
    # The rescue's "hola" is timed past its own span and duplicates the
    # window's home copy: the guest copy is the one that goes.
    assert _texts(reconcile_units([window, rescue])) == ["ven", "mira", "hola"]


def test_duplicate_guard_keeps_divergent_texts() -> None:
    window = _unit(0, 20_000, "es", [_word(12_050, 12_400, "hola")])
    rescue = _unit(10_000, 12_000, "es", [_word(11_800, 12_300, "ola")])
    assert _texts(reconcile_units([window, rescue])) == ["ola", "hola"]


def test_duplicate_guard_ignores_repetitions_inside_one_unit() -> None:
    unit = _unit(
        0, 20_000, "es", [_word(1_000, 1_400, "mira"), _word(1_200, 1_600, "mira")]
    )
    assert _texts(reconcile_units([unit])) == ["mira", "mira"]


def test_reconciled_stream_is_time_ordered_with_units_out_of_order() -> None:
    later = _unit(55_000, 70_000, "en", [_word(59_000, 59_600, "Gamma")])
    earlier = _unit(0, 60_000, "en", [_word(100, 900, "Alpha")])
    stream = reconcile_units([later, earlier])
    assert _texts(stream) == ["Alpha", "Gamma"]
    assert [word.start_ms for word in stream] == sorted(
        word.start_ms for word in stream
    )


def test_decimal_separator_is_localized_only_when_unambiguous() -> None:
    assert format_word_digits("2.5", "es") == "2,5"
    assert format_word_digits("2,5", "en") == "2.5"
    assert format_word_digits("2.5.", "es") == "2,5."
    assert format_word_digits("2.5", "fr") == "2,5"
    assert format_word_digits("2,5", "de") == "2,5"
    assert format_word_digits("2.5", None) == "2.5"
    assert format_word_digits("2.5", "ja") == "2.5"


def test_thousands_groups_keep_the_engine_format() -> None:
    assert format_word_digits("2,500", "en") == "2,500"
    assert format_word_digits("2.500", "es") == "2.500"
    assert format_word_digits("100,000", "en") == "100,000"
    assert format_word_digits("1.234", "es") == "1.234"


def test_percent_is_spaced_only_in_spanish() -> None:
    assert format_word_digits("100%", "es") == "100 %"
    assert format_word_digits("100%.", "es") == "100 %."
    assert format_word_digits("100%", "en") == "100%"
    assert format_word_digits("2,5%", "es") == "2,5 %"
    assert format_word_digits("2,5%", "en") == "2.5%"


def test_unmeasured_digit_forms_stay_untouched() -> None:
    assert format_word_digits("abc", "es") == "abc"
    assert format_word_digits("10-12", "es") == "10-12"
    assert format_word_digits("3.", "es") == "3."


def test_measured_losses_are_not_invented_back() -> None:
    # The two recognition losses from the hot-words study stay as the
    # engine emitted them; the post formats, it does not recover.
    unit = _unit(
        0,
        9_000,
        "es",
        [
            _word(0, 400, "Cuesta"),
            _word(500, 700, "29"),
            _word(800, 1_000, "95"),
            _word(1_100, 1_600, "euros."),
        ],
    )
    segments = assemble_units([unit])
    assert [segment.text for segment in segments] == ["Cuesta 29 95 euros."]


def test_digits_flow_through_assembly_in_the_run_language() -> None:
    unit = _unit(
        0,
        9_000,
        "es",
        [
            _word(0, 300, "Son"),
            _word(400, 700, "2.5"),
            _word(800, 1_300, "kilos."),
        ],
    )
    segments = assemble_units([unit])
    assert [segment.text for segment in segments] == ["Son 2,5 kilos."]
    assert segments[0].language == "es"


def test_segmentation_breaks_on_sentence_end_and_pause() -> None:
    unit = _unit(
        0,
        9_000,
        "es",
        [
            _word(0, 400, "Hola."),
            _word(500, 900, "mundo"),
            _word(2_000, 2_400, "lejos"),
        ],
    )
    segments = assemble_units([unit])
    assert [segment.text for segment in segments] == ["Hola.", "mundo", "lejos"]


def test_segmentation_hard_breaks_at_the_span_ceiling() -> None:
    words = [_word(i * 1_000, i * 1_000 + 900, f"w{i}") for i in range(9)]
    segments = assemble_units([_unit(0, 9_000, "en", words)])
    assert [segment.text for segment in segments] == [
        "w0 w1 w2 w3 w4 w5 w6",
        "w7 w8",
    ]


def test_segmentation_prefers_the_clause_break_at_a_ceiling() -> None:
    words: List[PostWord] = []
    start = 0
    for text in (
        "aaaaaaaaaa",
        "aaaaaaaaaa",
        "aaaaaaaaaa",
        "aaaaaaaaaa",
        "bbbbbbbbbb,",
        "cccccccccc",
        "cccccccccc",
        "cccccccccc",
    ):
        words.append(_word(start, start + 400, text))
        start += 500
    segments = assemble_units([_unit(0, 4_000, "en", words)])
    # The char ceiling is hit at the last word; the break lands after
    # the comma word instead of mid-clause at the ceiling.
    assert [segment.text for segment in segments] == [
        "aaaaaaaaaa aaaaaaaaaa aaaaaaaaaa aaaaaaaaaa bbbbbbbbbb,",
        "cccccccccc cccccccccc cccccccccc",
    ]


def test_segments_never_cross_a_language_change() -> None:
    english = _unit(
        0, 5_000, "en", [_word(0, 400, "Hello"), _word(500, 1_000, "world.")]
    )
    spanish = _unit(
        5_000, 9_000, "es", [_word(5_000, 5_400, "Hola"), _word(5_500, 6_000, "mundo.")]
    )
    segments = assemble_units([english, spanish])
    assert [(segment.text, segment.language) for segment in segments] == [
        ("Hello world.", "en"),
        ("Hola mundo.", "es"),
    ]
    assert [segment.index for segment in segments] == [1, 2]


def _routed(
    start: int, end: int, language: str, words: List[Tuple[str, int, int]]
) -> RoutedUnit:
    payload = {
        "crispasr": {"language": language},
        "transcription": [
            {
                "words": [
                    {"text": text, "offsets": {"from": begin, "to": finish}}
                    for text, begin, finish in words
                ]
            }
        ],
    }
    parsed, _ = parse_ojf_words(payload)
    return (start, end, language, parsed)


def test_routed_assembly_drops_the_rescue_duplicate() -> None:
    window = _routed(0, 20_000, "es", [("ven", 5_000, 5_400), ("hola", 12_050, 12_400)])
    rescue = _routed(
        10_000, 12_000, "es", [("mira", 10_000, 11_000), ("hola", 11_800, 12_300)]
    )
    segments = assemble_routed_units([window, rescue])
    texts = [segment.text for segment in segments]
    assert sum(text.count("hola") for text in texts) == 1
    assert " ".join(texts).split() == ["ven", "mira", "hola"]
