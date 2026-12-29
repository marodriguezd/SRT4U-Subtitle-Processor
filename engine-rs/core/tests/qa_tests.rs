//! Ported from `engine/core/qa_tests.blood`.

use srt4u_engine_core::model::Cue;
use srt4u_engine_core::qa::{validate, Engine, Report, Rules};

fn render_findings(report: &Report) -> Vec<String> {
    report
        .findings
        .iter()
        .map(|f| {
            let idx = f.subtitle_index.unwrap_or(-1);
            format!("{}|{}|{}|{}", f.severity, f.rule, idx, f.meta)
        })
        .collect()
}

fn cues_of(spec: &[(u64, i64, i64, &str)]) -> Vec<Cue> {
    spec.iter()
        .map(|&(index, start_ms, end_ms, text)| Cue::new(index, start_ms, end_ms, text))
        .collect()
}

fn run(
    items: &[Cue],
    rules: &Rules,
    file_format: &str,
    source: Option<&str>,
    reference: Option<&[Cue]>,
) -> Report {
    validate(&Engine::new(), items, rules, file_format, source, reference)
}

fn check(report: &Report, errors: u64, warnings: u64, infos: u64, expected: &[&str]) {
    assert_eq!(report.error_count(), errors, "errors");
    assert_eq!(report.warning_count(), warnings, "warnings");
    assert_eq!(report.info_count(), infos, "infos");
    let expected: Vec<String> = expected.iter().map(|s| s.to_string()).collect();
    assert_eq!(render_findings(report), expected);
}

#[test]
fn qa_case_invalid_and_empty() {
    let items = cues_of(&[(1, 1000, 1000, ""), (2, 0, 500, "short")]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(
        &report,
        1,
        2,
        0,
        &[
            "error|invalid_timecode|1|end_ms=1000;start_ms=1000",
            "warning|empty_subtitle|1|",
            "warning|duration_too_short|2|duration_ms=500;minimum_ms=1000",
        ],
    );
}

#[test]
fn qa_case_overlap_touching() {
    let items = cues_of(&[
        (1, 0, 2000, "first"),
        (2, 1500, 3000, "second"),
        (3, 3000, 4000, "third"),
    ]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(
        &report,
        0,
        2,
        0,
        &[
            "warning|overlap|1|overlaps_with=[2]",
            "warning|overlap|2|overlaps_with=[1]",
        ],
    );
}

#[test]
fn qa_case_overlap_1ms() {
    let items = cues_of(&[
        (1, 0, 1001, "first"),
        (2, 1000, 2000, "overlap"),
        (3, 2000, 3000, "touching"),
    ]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(
        &report,
        0,
        2,
        0,
        &[
            "warning|overlap|1|overlaps_with=[2]",
            "warning|overlap|2|overlaps_with=[1]",
        ],
    );
}

#[test]
fn qa_case_long_cps_lines() {
    let items = cues_of(&[(4, 0, 4000, "this line is much too long")]);
    let rules = Rules::checked(5.0, 10, 2, 1000, 3000).unwrap();
    let report = run(&items, &rules, "", None, None);
    check(
        &report,
        0,
        3,
        0,
        &[
            "warning|line_too_long|4|characters=26;line_number=1;maximum_characters=10",
            "warning|duration_too_long|4|duration_ms=4000;maximum_ms=3000",
            "warning|cps_exceeded|4|cps=6.5;maximum_cps=5.0",
        ],
    );
}

#[test]
fn qa_case_boundaries() {
    let items = cues_of(&[(1, 0, 1000, "12345"), (2, 2000, 4000, "12345")]);
    let rules = Rules::checked(5.0, 5, 2, 1000, 2000).unwrap();
    let report = run(&items, &rules, "", None, None);
    check(
        &report,
        0,
        1,
        0,
        &["warning|duplicate_subtitle|2|first_subtitle_index=1"],
    );
}

#[test]
fn qa_case_line_bounds_exact() {
    let items = cues_of(&[(1, 0, 5000, "12345\n67890")]);
    let rules = Rules::checked(100.0, 5, 2, 1000, 7000).unwrap();
    let report = run(&items, &rules, "", None, None);
    check(&report, 0, 0, 0, &[]);
}

#[test]
fn qa_case_line_bounds_over() {
    let items = cues_of(&[(1, 0, 5000, "123456\nline\nthird")]);
    let rules = Rules::checked(100.0, 5, 2, 1000, 7000).unwrap();
    let report = run(&items, &rules, "", None, None);
    check(
        &report,
        0,
        2,
        0,
        &[
            "warning|too_many_lines|1|line_count=3;maximum_lines=2",
            "warning|line_too_long|1|characters=6;line_number=1;maximum_characters=5",
        ],
    );
}

#[test]
fn qa_case_dup_text() {
    let items = cues_of(&[
        (1, 0, 2000, "Hello world"),
        (2, 3000, 5000, " hello   WORLD "),
    ]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(
        &report,
        0,
        1,
        0,
        &["warning|duplicate_subtitle|2|first_subtitle_index=1"],
    );
}

#[test]
fn qa_case_empty_lines_malformed() {
    let items = cues_of(&[(1, 0, 2000, ""), (2, 3000, 5000, "<i>unclosed\n\ntext")]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(
        &report,
        0,
        4,
        0,
        &[
            "warning|empty_subtitle|1|",
            "warning|too_many_lines|2|line_count=3;maximum_lines=2",
            "warning|empty_line|2|line_number=2",
            "warning|malformed_formatting_tag|2|",
        ],
    );
}

#[test]
fn qa_case_non_monotonic() {
    let items = cues_of(&[(1, 2000, 3000, "later"), (2, 0, 1000, "earlier")]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(
        &report,
        0,
        0,
        1,
        &["info|non_monotonic_order|2|previous_start_ms=2000;start_ms=0"],
    );
}

#[test]
fn qa_case_dup_invalid_idx() {
    let items = cues_of(&[
        (0, 0, 2000, "zero"),
        (2, 2000, 4000, "first"),
        (2, 4000, 6000, "second"),
    ]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(
        &report,
        2,
        0,
        0,
        &[
            "error|invalid_index|0|",
            "error|duplicate_index|2|first_position=2",
        ],
    );
}

#[test]
fn qa_case_source_vtt_no_header() {
    let items = cues_of(&[]);
    let report = run(
        &items,
        &Rules::default(),
        "vtt",
        Some("00:00.000 --> 00:01.000\nMissing header\n"),
        None,
    );
    check(&report, 1, 0, 0, &["error|invalid_format|-1|"]);
}

#[test]
fn qa_case_source_srt_sequence() {
    let items = cues_of(&[]);
    let report = run(
        &items,
        &Rules::default(),
        "srt",
        Some("3\n00:00:01,000 --> 00:00:02,000\nHello\n"),
        None,
    );
    check(
        &report,
        0,
        1,
        0,
        &["warning|invalid_format|1|declared_index=3;expected_index=1"],
    );
}

#[test]
fn qa_case_source_srt_dup() {
    let items = cues_of(&[]);
    let report = run(
        &items,
        &Rules::default(),
        "srt",
        Some("1\n00:00:00,000 --> 00:00:02,000\nfirst\n\n1\n00:00:02,000 --> 00:00:04,000\nsecond\n"),
        None,
    );
    check(
        &report,
        1,
        0,
        0,
        &["error|duplicate_index|2|declared_index=1;first_position=1"],
    );
}

#[test]
fn qa_case_reference_tags() {
    let items = cues_of(&[(1, 0, 2000, "Hola")]);
    let reference = cues_of(&[(1, 0, 2000, "<i>Hello</i>")]);
    let report = run(&items, &Rules::default(), "", None, Some(&reference));
    check(
        &report,
        0,
        1,
        0,
        &["warning|formatting_tag_mismatch|1|actual_tags=[];expected_tags=[\"<i>\", \"</i>\"]"],
    );
}

#[test]
fn qa_case_ass_braces_valid() {
    let items = cues_of(&[(1, 0, 2000, "Text {literal} {\\i1}italic{\\i0}")]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(&report, 0, 0, 0, &[]);
}

#[test]
fn qa_case_ass_braces_bad() {
    let items = cues_of(&[(1, 0, 2000, "{\\i1 incomplete")]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(&report, 0, 1, 0, &["warning|malformed_formatting_tag|1|"]);
}

#[test]
fn qa_case_inline_html() {
    let items = cues_of(&[(1, 0, 2000, "Use <tag> as a word")]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(&report, 0, 0, 0, &[]);
}

#[test]
fn qa_case_empty_file() {
    let items = cues_of(&[]);
    let report = run(&items, &Rules::default(), "srt", Some(""), None);
    check(&report, 0, 1, 0, &["warning|empty_file|-1|"]);
}

#[test]
fn qa_case_ass_source_bad_timing() {
    let items = cues_of(&[]);
    let report = run(
        &items,
        &Rules::default(),
        "ass",
        Some("[Script Info]\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:99:01.00,0:00:03.00,Default,,0,0,0,,PRIVATE SUBTITLE SECRET\n"),
        None,
    );
    check(&report, 1, 0, 0, &["error|invalid_timecode|1|"]);
}

#[test]
fn qa_case_raw_srt_omitted() {
    let items = cues_of(&[]);
    let report = run(
        &items,
        &Rules::default(),
        "srt",
        Some("1\n00:00:02,000 --> 00:00:01,000\nBad time\n\n2\nmalformed\ntext\n"),
        None,
    );
    check(
        &report,
        2,
        0,
        0,
        &[
            "error|invalid_timecode|1|",
            "error|invalid_timecode|2|",
        ],
    );
}

#[test]
fn qa_case_service_qa_short() {
    let items = cues_of(&[(1, 0, 500, "Short")]);
    let report = run(
        &items,
        &Rules::default(),
        "srt",
        Some("1\n00:00:00,000 --> 00:00:00,500\nShort\n"),
        None,
    );
    check(
        &report,
        0,
        1,
        0,
        &["warning|duration_too_short|1|duration_ms=500;minimum_ms=1000"],
    );
}

#[test]
fn qa_case_many_overlaps() {
    let items = cues_of(&[
        (1, 0, 10000, "cue 1"),
        (2, 0, 10000, "cue 2"),
        (3, 0, 10000, "cue 3"),
        (4, 0, 10000, "cue 4"),
        (5, 0, 10000, "cue 5"),
        (6, 0, 10000, "cue 6"),
        (7, 0, 10000, "cue 7"),
        (8, 0, 10000, "cue 8"),
        (9, 0, 10000, "cue 9"),
        (10, 0, 10000, "cue 10"),
        (11, 0, 10000, "cue 11"),
        (12, 0, 10000, "cue 12"),
    ]);
    let report = run(&items, &Rules::default(), "", None, None);
    check(
        &report,
        0,
        24,
        0,
        &[
            "warning|overlap|1|overlaps_with=[2]",
            "warning|overlap|2|overlaps_with=[1]",
            "warning|overlap|3|overlaps_with=[1]",
            "warning|overlap|4|overlaps_with=[1]",
            "warning|overlap|5|overlaps_with=[1]",
            "warning|overlap|6|overlaps_with=[1]",
            "warning|overlap|7|overlaps_with=[1]",
            "warning|overlap|8|overlaps_with=[1]",
            "warning|overlap|9|overlaps_with=[1]",
            "warning|overlap|10|overlaps_with=[1]",
            "warning|overlap|11|overlaps_with=[1]",
            "warning|overlap|12|overlaps_with=[1]",
            "warning|duration_too_long|1|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|2|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|3|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|4|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|5|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|6|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|7|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|8|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|9|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|10|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|11|duration_ms=10000;maximum_ms=7000",
            "warning|duration_too_long|12|duration_ms=10000;maximum_ms=7000",
        ],
    );
}
