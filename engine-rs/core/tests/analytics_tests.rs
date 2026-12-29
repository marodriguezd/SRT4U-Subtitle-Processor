//! Ported from `engine/core/analytics_tests.blood`.

use std::collections::HashMap;

use srt4u_engine_core::analytics::{analyze, Analytics};
use srt4u_engine_core::model::Cue;
use srt4u_engine_core::qa::{fmt_f64, Engine, Rules};

fn ana_cues_of(spec: &[(u64, i64, i64, &str)]) -> Vec<Cue> {
    spec.iter()
        .map(|&(index, start_ms, end_ms, text)| Cue::new(index, start_ms, end_ms, text))
        .collect()
}

fn render_rule_counts(counts: &HashMap<String, u64>) -> String {
    let mut names: Vec<&String> = counts.keys().collect();
    names.sort();
    names
        .iter()
        .map(|name| format!("{}={}", name, counts[*name]))
        .collect::<Vec<_>>()
        .join(";")
}

#[allow(clippy::too_many_arguments)]
fn run(
    items: &[Cue],
    file_format: &str,
    source: Option<&str>,
    processing_time_seconds: f64,
    lines_removed: u64,
    translation_failures: u64,
) -> Analytics {
    analyze(
        &Engine::new(),
        items,
        &Rules::default(),
        file_format,
        source,
        processing_time_seconds,
        lines_removed,
        translation_failures,
    )
}

#[test]
fn analytics_case_empty() {
    let items = ana_cues_of(&[]);
    let result = run(&items, "", None, 0.0, 0, 0);
    let c = &result.content;
    assert_eq!(c.subtitle_count, 0);
    assert_eq!(c.total_words, 0);
    assert_eq!(c.total_characters, 0);
    assert_eq!(fmt_f64(c.average_characters_per_subtitle), "0.0");
    assert_eq!(c.max_characters_per_subtitle, 0);
    assert_eq!(fmt_f64(c.average_words_per_subtitle), "0.0");
    assert_eq!(c.line_count, 0);
    assert_eq!(fmt_f64(c.average_lines_per_subtitle), "0.0");
    assert_eq!(c.empty_subtitles, 0);
    assert_eq!(c.duplicate_subtitles, 0);
    let t = &result.timing;
    assert_eq!(t.total_duration_ms, 0);
    assert_eq!(fmt_f64(t.average_cps), "0.0");
    assert_eq!(fmt_f64(t.max_cps), "0.0");
    assert_eq!(fmt_f64(t.min_cps), "0.0");
    assert_eq!(t.overlapping_subtitles, 0);
    assert_eq!(t.too_short_subtitles, 0);
    assert_eq!(t.too_long_subtitles, 0);
    assert_eq!(t.cps_violations, 0);
    let q = &result.quality;
    assert_eq!(q.line_length_violations, 0);
    assert_eq!(q.errors, 0);
    assert_eq!(q.warnings, 0);
    assert_eq!(q.infos, 0);
    assert_eq!(render_rule_counts(&q.rule_counts), "");
    assert_eq!(fmt_f64(result.processing.processing_time_seconds), "0.0");
    assert_eq!(result.processing.lines_removed, 0);
    assert_eq!(result.processing.translation_failures, 0);
}

#[test]
fn analytics_case_basic() {
    let items = ana_cues_of(&[
        (1, 0, 2000, "Hello world"),
        (2, 3000, 5000, "Second cue here"),
    ]);
    let result = run(&items, "", None, 0.0, 0, 0);
    let c = &result.content;
    assert_eq!(c.subtitle_count, 2);
    assert_eq!(c.total_words, 5);
    assert_eq!(c.total_characters, 26);
    assert_eq!(fmt_f64(c.average_characters_per_subtitle), "13.0");
    assert_eq!(c.max_characters_per_subtitle, 15);
    assert_eq!(fmt_f64(c.average_words_per_subtitle), "2.5");
    assert_eq!(c.line_count, 2);
    assert_eq!(fmt_f64(c.average_lines_per_subtitle), "1.0");
    assert_eq!(c.empty_subtitles, 0);
    assert_eq!(c.duplicate_subtitles, 0);
    let t = &result.timing;
    assert_eq!(t.total_duration_ms, 5000);
    assert_eq!(fmt_f64(t.average_cps), "6.5");
    assert_eq!(fmt_f64(t.max_cps), "7.5");
    assert_eq!(fmt_f64(t.min_cps), "5.5");
    assert_eq!(t.overlapping_subtitles, 0);
    assert_eq!(t.too_short_subtitles, 0);
    assert_eq!(t.too_long_subtitles, 0);
    assert_eq!(t.cps_violations, 0);
    let q = &result.quality;
    assert_eq!(q.line_length_violations, 0);
    assert_eq!(q.errors, 0);
    assert_eq!(q.warnings, 0);
    assert_eq!(q.infos, 0);
    assert_eq!(render_rule_counts(&q.rule_counts), "");
    assert_eq!(fmt_f64(result.processing.processing_time_seconds), "0.0");
}

#[test]
fn analytics_case_mixed() {
    let items = ana_cues_of(&[
        (1, 0, 2000, "Hello world"),
        (2, 1500, 3000, "Overlap and duplicate"),
        (3, 3000, 5000, "hello   WORLD"),
        (4, 6000, 6100, ""),
        (5, 7000, 20000, "A very long cue that keeps going and going"),
    ]);
    let result = run(&items, "", None, 0.0, 0, 0);
    let c = &result.content;
    assert_eq!(c.subtitle_count, 5);
    assert_eq!(c.total_words, 16);
    assert_eq!(c.total_characters, 87);
    assert_eq!(fmt_f64(c.average_characters_per_subtitle), "17.4");
    assert_eq!(c.max_characters_per_subtitle, 42);
    assert_eq!(fmt_f64(c.average_words_per_subtitle), "3.2");
    assert_eq!(c.line_count, 4);
    assert_eq!(fmt_f64(c.average_lines_per_subtitle), "0.8");
    assert_eq!(c.empty_subtitles, 1);
    assert_eq!(c.duplicate_subtitles, 1);
    let t = &result.timing;
    assert_eq!(t.total_duration_ms, 20000);
    assert_eq!(fmt_f64(t.average_cps), "7.308");
    assert_eq!(fmt_f64(t.max_cps), "14.0");
    assert_eq!(fmt_f64(t.min_cps), "3.231");
    assert_eq!(t.overlapping_subtitles, 2);
    assert_eq!(t.too_short_subtitles, 1);
    assert_eq!(t.too_long_subtitles, 1);
    assert_eq!(t.cps_violations, 0);
    let q = &result.quality;
    assert_eq!(q.line_length_violations, 0);
    assert_eq!(q.errors, 0);
    assert_eq!(q.warnings, 6);
    assert_eq!(q.infos, 0);
    assert_eq!(
        render_rule_counts(&q.rule_counts),
        "duplicate_subtitle=1;duration_too_long=1;duration_too_short=1;empty_subtitle=1;overlap=2"
    );
}

#[test]
fn analytics_case_tags() {
    let items = ana_cues_of(&[
        (1, 0, 2000, "<i>Italic</i> and {\\b1}bold{\\b0}"),
        (2, 3000, 4000, "Plain"),
    ]);
    let result = run(&items, "", None, 0.0, 0, 0);
    let c = &result.content;
    assert_eq!(c.subtitle_count, 2);
    assert_eq!(c.total_words, 4);
    assert_eq!(c.total_characters, 20);
    assert_eq!(fmt_f64(c.average_characters_per_subtitle), "10.0");
    assert_eq!(c.max_characters_per_subtitle, 15);
    assert_eq!(fmt_f64(c.average_words_per_subtitle), "2.0");
    assert_eq!(c.line_count, 2);
    assert_eq!(fmt_f64(c.average_lines_per_subtitle), "1.0");
    assert_eq!(c.empty_subtitles, 0);
    assert_eq!(c.duplicate_subtitles, 0);
    let t = &result.timing;
    assert_eq!(t.total_duration_ms, 4000);
    assert_eq!(fmt_f64(t.average_cps), "6.25");
    assert_eq!(fmt_f64(t.max_cps), "7.5");
    assert_eq!(fmt_f64(t.min_cps), "5.0");
    assert_eq!(t.overlapping_subtitles, 0);
    assert_eq!(t.too_short_subtitles, 0);
    assert_eq!(t.too_long_subtitles, 0);
    assert_eq!(t.cps_violations, 0);
    let q = &result.quality;
    assert_eq!(q.errors, 0);
    assert_eq!(q.warnings, 0);
    assert_eq!(q.infos, 0);
    assert_eq!(render_rule_counts(&q.rule_counts), "");
}

#[test]
fn analytics_case_processing() {
    let items = ana_cues_of(&[(1, 0, 2000, "One")]);
    let result = run(&items, "", None, 1.23456, 7, 2);
    let c = &result.content;
    assert_eq!(c.subtitle_count, 1);
    assert_eq!(c.total_words, 1);
    assert_eq!(c.total_characters, 3);
    assert_eq!(fmt_f64(c.average_characters_per_subtitle), "3.0");
    assert_eq!(c.max_characters_per_subtitle, 3);
    assert_eq!(fmt_f64(c.average_words_per_subtitle), "1.0");
    assert_eq!(c.line_count, 1);
    assert_eq!(fmt_f64(c.average_lines_per_subtitle), "1.0");
    let t = &result.timing;
    assert_eq!(t.total_duration_ms, 2000);
    assert_eq!(fmt_f64(t.average_cps), "1.5");
    assert_eq!(fmt_f64(t.max_cps), "1.5");
    assert_eq!(fmt_f64(t.min_cps), "1.5");
    assert_eq!(fmt_f64(result.processing.processing_time_seconds), "1.235");
    assert_eq!(result.processing.lines_removed, 7);
    assert_eq!(result.processing.translation_failures, 2);
}

#[test]
fn analytics_case_fixture_srt() {
    let items = ana_cues_of(&[
        (1, 1200, 4500, "Subtitled by AnimeFansubPro\nhttps://t.me/fansub_official"),
        (2, 5100, 8300, "<i>Good morning, detective.</i>\nDid you inspect the crime scene?"),
        (3, 9000, 11500, "♪ Suspenseful dramatic music ♪"),
        (4, 12400, 15800, "Yes, we found fingerprints on the window.\nVisit us at www.subtitlesfree.org for more."),
        (5, 16200, 19000, "<b>We need to hurry</b> before it starts raining."),
    ]);
    let source = "1\n00:00:01,200 --> 00:00:04,500\nSubtitled by AnimeFansubPro\nhttps://t.me/fansub_official\n\n2\n00:00:05,100 --> 00:00:08,300\n<i>Good morning, detective.</i>\nDid you inspect the crime scene?\n\n3\n00:00:09,000 --> 00:00:11,500\n♪ Suspenseful dramatic music ♪\n\n4\n00:00:12,400 --> 00:00:15,800\nYes, we found fingerprints on the window.\nVisit us at www.subtitlesfree.org for more.\n\n5\n00:00:16,200 --> 00:00:19,000\n<b>We need to hurry</b> before it starts raining.\n";
    let result = run(&items, "srt", Some(source), 0.0, 0, 0);
    let c = &result.content;
    assert_eq!(c.subtitle_count, 5);
    assert_eq!(c.total_words, 39);
    assert_eq!(c.total_characters, 267);
    assert_eq!(fmt_f64(c.average_characters_per_subtitle), "53.4");
    assert_eq!(c.max_characters_per_subtitle, 84);
    assert_eq!(fmt_f64(c.average_words_per_subtitle), "7.8");
    assert_eq!(c.line_count, 8);
    assert_eq!(fmt_f64(c.average_lines_per_subtitle), "1.6");
    assert_eq!(c.empty_subtitles, 0);
    assert_eq!(c.duplicate_subtitles, 0);
    let t = &result.timing;
    assert_eq!(t.total_duration_ms, 17800);
    assert_eq!(fmt_f64(t.average_cps), "17.175");
    assert_eq!(fmt_f64(t.max_cps), "24.706");
    assert_eq!(fmt_f64(t.min_cps), "12.0");
    assert_eq!(t.overlapping_subtitles, 0);
    assert_eq!(t.too_short_subtitles, 0);
    assert_eq!(t.too_long_subtitles, 0);
    assert_eq!(t.cps_violations, 1);
    let q = &result.quality;
    assert_eq!(q.line_length_violations, 1);
    assert_eq!(q.errors, 0);
    assert_eq!(q.warnings, 2);
    assert_eq!(q.infos, 0);
    assert_eq!(render_rule_counts(&q.rule_counts), "cps_exceeded=1;line_too_long=1");
}

#[test]
fn analytics_case_fixture_vtt() {
    let items = ana_cues_of(&[
        (1, 2100, 5300, "Welcome to the conference.\nDownloaded from YTS.MX official releases"),
        (2, 6000, 9250, "Today we are going to talk about artificial intelligence."),
        (3, 10500, 13800, "Join our Telegram group: https://t.me/tech_news\nThe future of machine learning is here."),
        (4, 15000, 18400, "Are there any questions from the audience?"),
    ]);
    let source = "WEBVTT - Sample File for SRT4U Tests\n\nNOTE\nThis is a test file for SRT4U processor\n\n1\n00:00:02.100 --> 00:00:05.300 line:80%\nWelcome to the conference.\nDownloaded from YTS.MX official releases\n\n2\n00:00:06.000 --> 00:00:09.250\nToday we are going to talk about artificial intelligence.\n\n3\n00:00:10.500 --> 00:00:13.800\nJoin our Telegram group: https://t.me/tech_news\nThe future of machine learning is here.\n\n4\n00:00:15.000 --> 00:00:18.400\nAre there any questions from the audience?\n";
    let result = run(&items, "vtt", Some(source), 0.0, 0, 0);
    let c = &result.content;
    assert_eq!(c.subtitle_count, 4);
    assert_eq!(c.total_words, 37);
    assert_eq!(c.total_characters, 251);
    assert_eq!(fmt_f64(c.average_characters_per_subtitle), "62.75");
    assert_eq!(c.max_characters_per_subtitle, 86);
    assert_eq!(fmt_f64(c.average_words_per_subtitle), "9.25");
    assert_eq!(c.line_count, 6);
    assert_eq!(fmt_f64(c.average_lines_per_subtitle), "1.5");
    assert_eq!(c.empty_subtitles, 0);
    assert_eq!(c.duplicate_subtitles, 0);
    let t = &result.timing;
    assert_eq!(t.total_duration_ms, 16300);
    assert_eq!(fmt_f64(t.average_cps), "19.144");
    assert_eq!(fmt_f64(t.max_cps), "26.061");
    assert_eq!(fmt_f64(t.min_cps), "12.353");
    assert_eq!(t.overlapping_subtitles, 0);
    assert_eq!(t.too_short_subtitles, 0);
    assert_eq!(t.too_long_subtitles, 0);
    assert_eq!(t.cps_violations, 2);
    let q = &result.quality;
    assert_eq!(q.line_length_violations, 2);
    assert_eq!(q.errors, 0);
    assert_eq!(q.warnings, 4);
    assert_eq!(q.infos, 0);
    assert_eq!(render_rule_counts(&q.rule_counts), "cps_exceeded=2;line_too_long=2");
}

#[test]
fn analytics_case_fixture_ass() {
    let items = ana_cues_of(&[
        (1, 1000, 3500, "Subtítulos sincronizados por FansubZone - https://t.me/fansub"),
        (2, 4200, 7800, "Look at the mountains in the distance!\nThey are completely covered in snow."),
        (3, 8500, 11200, "{\\an8}We should reach the camp before sunset."),
        (4, 12000, 14300, "Check your equipment one last time."),
    ]);
    let source = "[Script Info]\nTitle: Test ASS Subtitle\nScriptType: v4.00+\nWrapStyle: 0\nPlayResX: 1920\nPlayResY: 1080\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: Default,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,2,2,20,20,20,1\nStyle: TopStyle,Arial,42,&H0000FFFF,&H000000FF,&H00000000,&H80000000,0,-1,0,0,100,100,0,0,1,2,2,8,20,20,20,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:01.00,0:00:03.50,Default,,0,0,0,,Subtítulos sincronizados por FansubZone - https://t.me/fansub\nDialogue: 0,0:00:04.20,0:00:07.80,Default,,0,0,0,,Look at the mountains in the distance!\\NThey are completely covered in snow.\nDialogue: 0,0:00:08.50,0:00:11.20,TopStyle,,0,0,0,,{\\an8}We should reach the camp before sunset.\nDialogue: 0,0:00:12.00,0:00:14.30,Default,,0,0,0,,Check your equipment one last time.\n";
    let result = run(&items, "ass", Some(source), 0.0, 0, 0);
    let c = &result.content;
    assert_eq!(c.subtitle_count, 4);
    assert_eq!(c.total_words, 32);
    assert_eq!(c.total_characters, 209);
    assert_eq!(fmt_f64(c.average_characters_per_subtitle), "52.25");
    assert_eq!(c.max_characters_per_subtitle, 74);
    assert_eq!(fmt_f64(c.average_words_per_subtitle), "8.0");
    assert_eq!(c.line_count, 5);
    assert_eq!(fmt_f64(c.average_lines_per_subtitle), "1.25");
    assert_eq!(c.empty_subtitles, 0);
    assert_eq!(c.duplicate_subtitles, 0);
    let t = &result.timing;
    assert_eq!(t.total_duration_ms, 13300);
    assert_eq!(fmt_f64(t.average_cps), "18.654");
    assert_eq!(fmt_f64(t.max_cps), "24.4");
    assert_eq!(fmt_f64(t.min_cps), "14.444");
    assert_eq!(t.overlapping_subtitles, 0);
    assert_eq!(t.too_short_subtitles, 0);
    assert_eq!(t.too_long_subtitles, 0);
    assert_eq!(t.cps_violations, 2);
    let q = &result.quality;
    assert_eq!(q.line_length_violations, 1);
    assert_eq!(q.errors, 0);
    assert_eq!(q.warnings, 3);
    assert_eq!(q.infos, 0);
    assert_eq!(render_rule_counts(&q.rule_counts), "cps_exceeded=2;line_too_long=1");
}
