//! Content, timing, quality and processing metrics, ported from the
//! Blood `core.analytics` (Python `SubtitleAnalyticsService.analyze`).

use std::collections::{HashMap, HashSet};

use crate::model::Cue;
use crate::qa;
use crate::textx;

/// Content metrics (Python `ContentMetrics`).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Content {
    pub subtitle_count: u64,
    pub total_words: u64,
    pub total_characters: u64,
    pub average_characters_per_subtitle: f64,
    pub max_characters_per_subtitle: u64,
    pub average_words_per_subtitle: f64,
    pub line_count: u64,
    pub average_lines_per_subtitle: f64,
    pub empty_subtitles: u64,
    pub duplicate_subtitles: u64,
}

/// Timing metrics (Python `TimingMetrics`).
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Timing {
    pub total_duration_ms: i64,
    pub average_cps: f64,
    pub max_cps: f64,
    pub min_cps: f64,
    pub overlapping_subtitles: u64,
    pub too_short_subtitles: u64,
    pub too_long_subtitles: u64,
    pub cps_violations: u64,
}

/// Quality metrics (Python `QualityMetrics`).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Quality {
    pub line_length_violations: u64,
    pub errors: u64,
    pub warnings: u64,
    pub infos: u64,
    pub rule_counts: HashMap<String, u64>,
}

/// Processing metrics (Python `ProcessingMetrics`).
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Processing {
    pub processing_time_seconds: f64,
    pub lines_removed: u64,
    pub translation_failures: u64,
}

/// The full analytics bundle (Python `SubtitleAnalytics`).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Analytics {
    pub content: Content,
    pub timing: Timing,
    pub quality: Quality,
    pub processing: Processing,
}

fn average3(total: u64, count: u64) -> f64 {
    if count == 0 {
        0.0
    } else {
        qa::round3(total as f64 / count as f64)
    }
}

fn duplicate_count(normalized_texts: &[String]) -> u64 {
    let mut seen: HashSet<&str> = HashSet::new();
    let mut duplicates: u64 = 0;
    for text in normalized_texts {
        if text.is_empty() {
            continue;
        }
        if seen.contains(text.as_str()) {
            duplicates += 1;
        } else {
            seen.insert(text.as_str());
        }
    }
    duplicates
}

/// Compute analytics over cues with an already-produced QA report, like
/// the Python analyze when `qa_report` is passed.
#[allow(clippy::too_many_arguments)]
pub fn analyze_with_report(
    e: &qa::Engine,
    items: &[Cue],
    report: &qa::Report,
    processing_time_seconds: f64,
    lines_removed: u64,
    translation_failures: u64,
) -> Analytics {
    let mut character_counts: Vec<u64> = Vec::new();
    let mut word_counts: Vec<u64> = Vec::new();
    let mut line_counts: Vec<u64> = Vec::new();
    let mut normalized_texts: Vec<String> = Vec::new();
    let mut empty_subtitles: u64 = 0;
    let mut have_span = false;
    let mut min_start: i64 = 0;
    let mut max_end: i64 = 0;
    let mut cps_values: Vec<f64> = Vec::new();
    for item in items {
        if item.text.trim().is_empty() {
            empty_subtitles += 1;
        }
        line_counts.push(if item.text.is_empty() {
            0
        } else {
            item.text.lines().count() as u64
        });
        let visible = qa::visible_text(e, &item.text);
        let chars: u64 = visible.lines().map(textx::char_len).sum();
        character_counts.push(chars);
        word_counts.push(textx::words(&visible).len() as u64);
        normalized_texts.push(textx::casefold(&textx::collapse_whitespace(&visible)));
        if item.start_ms >= 0 && item.end_ms > item.start_ms {
            if !have_span || item.start_ms < min_start {
                min_start = item.start_ms;
            }
            if !have_span || item.end_ms > max_end {
                max_end = item.end_ms;
            }
            have_span = true;
            if chars > 0 {
                let duration = item.end_ms - item.start_ms;
                cps_values.push(chars as f64 / (duration as f64 / 1000.0));
            }
        }
    }
    let cue_count = items.len() as u64;
    let total_characters: u64 = character_counts.iter().sum();
    let total_words: u64 = word_counts.iter().sum();
    let total_lines: u64 = line_counts.iter().sum();
    let max_characters: u64 = character_counts.iter().copied().max().unwrap_or(0);
    let content = Content {
        subtitle_count: cue_count,
        total_words,
        total_characters,
        average_characters_per_subtitle: average3(total_characters, cue_count),
        max_characters_per_subtitle: max_characters,
        average_words_per_subtitle: average3(total_words, cue_count),
        line_count: total_lines,
        average_lines_per_subtitle: average3(total_lines, cue_count),
        empty_subtitles,
        duplicate_subtitles: duplicate_count(&normalized_texts),
    };
    let duration_span = if have_span { max_end - min_start } else { 0 };
    let mut rule_counts: HashMap<String, u64> = HashMap::new();
    let mut overlap_indices: HashSet<i64> = HashSet::new();
    let mut short_indices: HashSet<i64> = HashSet::new();
    let mut long_indices: HashSet<i64> = HashSet::new();
    let mut cps_indices: HashSet<i64> = HashSet::new();
    let mut line_indices: HashSet<i64> = HashSet::new();
    for f in &report.findings {
        *rule_counts.entry(f.rule.clone()).or_insert(0) += 1;
        if let Some(index) = f.subtitle_index {
            match f.rule.as_str() {
                "overlap" => {
                    overlap_indices.insert(index);
                }
                "duration_too_short" => {
                    short_indices.insert(index);
                }
                "duration_too_long" => {
                    long_indices.insert(index);
                }
                "cps_exceeded" => {
                    cps_indices.insert(index);
                }
                "line_too_long" => {
                    line_indices.insert(index);
                }
                _ => {}
            }
        }
    }
    let mut cps_total: f64 = 0.0;
    let mut cps_max: f64 = 0.0;
    let mut cps_min: f64 = 0.0;
    for value in &cps_values {
        cps_total += value;
        if *value > cps_max {
            cps_max = *value;
        }
        if cps_min == 0.0 || *value < cps_min {
            cps_min = *value;
        }
    }
    let timing = Timing {
        total_duration_ms: if duration_span > 0 { duration_span } else { 0 },
        average_cps: if cps_values.is_empty() {
            0.0
        } else {
            qa::round3(cps_total / cps_values.len() as f64)
        },
        max_cps: if cps_values.is_empty() {
            0.0
        } else {
            qa::round3(cps_max)
        },
        min_cps: if cps_values.is_empty() {
            0.0
        } else {
            qa::round3(cps_min)
        },
        overlapping_subtitles: overlap_indices.len() as u64,
        too_short_subtitles: short_indices.len() as u64,
        too_long_subtitles: long_indices.len() as u64,
        cps_violations: cps_indices.len() as u64,
    };
    let quality = Quality {
        line_length_violations: line_indices.len() as u64,
        errors: report.error_count(),
        warnings: report.warning_count(),
        infos: report.info_count(),
        rule_counts,
    };
    let processing = Processing {
        processing_time_seconds: qa::round3(if processing_time_seconds > 0.0 {
            processing_time_seconds
        } else {
            0.0
        }),
        lines_removed,
        translation_failures,
    };
    Analytics {
        content,
        timing,
        quality,
        processing,
    }
}

/// Compute analytics, running QA first when no report is supplied.
#[allow(clippy::too_many_arguments)]
pub fn analyze(
    e: &qa::Engine,
    items: &[Cue],
    rules: &qa::Rules,
    file_format: &str,
    source_content: Option<&str>,
    processing_time_seconds: f64,
    lines_removed: u64,
    translation_failures: u64,
) -> Analytics {
    let report = qa::validate(e, items, rules, file_format, source_content, None);
    analyze_with_report(
        e,
        items,
        &report,
        processing_time_seconds,
        lines_removed,
        translation_failures,
    )
}
