//! Parsers and renderers for SRT, WebVTT, ASS and plain text, ported from
//! the Blood `core.formats`: line-walking parsers over the shared timing
//! matchers, and byte-shaped renderers.

use std::collections::HashMap;

use crate::ass;
use crate::matchers;
use crate::model::Cue;
use crate::textx;
use crate::timestamps;

/// The timing matchers, grouped like the Blood `formats.Timing` handle.
/// The Rust matchers are hand-written scanners, so construction is free.
pub struct Timing;

impl Timing {
    pub fn new() -> Timing {
        Timing
    }
}

impl Default for Timing {
    fn default() -> Self {
        Self::new()
    }
}

fn safe_timestamps(start_raw: &str, end_raw: &str) -> Option<(i64, i64)> {
    let start = timestamps::parse_to_ms(start_raw).ok()?;
    let end = timestamps::parse_to_ms(end_raw).ok()?;
    if end < start {
        return None;
    }
    Some((start, end))
}

fn all_digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

fn strip_newlines(s: &str) -> &str {
    s.trim_matches('\n')
}

/// Parse SRT content by walking lines, like the Python `_parse_srt`.
/// Returns the cues and the number of structural issues found.
pub fn parse_srt(_t: &Timing, content: &str) -> (Vec<Cue>, u64) {
    let lines: Vec<&str> = content.lines().collect();
    let total = lines.len();
    let mut items: Vec<Cue> = Vec::new();
    let mut issues: u64 = 0;
    let mut index: u64 = 0;
    let mut pos: usize = 0;
    let mut first_timing: usize = total + 1;
    while pos < total {
        let line = lines[pos];
        let Some((start_raw, end_raw, _)) = t_groups_srt(line) else {
            pos += 1;
            continue;
        };
        if first_timing == total + 1 {
            first_timing = pos;
        }
        pos += 1;
        let mut text_lines: Vec<&str> = Vec::new();
        while pos < total {
            let candidate = lines[pos];
            if t_groups_srt(candidate).is_some() {
                break;
            }
            if all_digits(candidate.trim()) {
                let mut look = pos + 1;
                while look < total && lines[look].trim().is_empty() {
                    look += 1;
                }
                if look < total && t_groups_srt(lines[look]).is_some() {
                    break;
                }
            }
            text_lines.push(candidate);
            pos += 1;
        }
        let Some((start_ms, end_ms)) = safe_timestamps(&start_raw, &end_raw) else {
            issues += 1;
            continue;
        };
        let text = strip_newlines(&text_lines.join("\n")).to_string();
        if text.trim().is_empty() {
            issues += 1;
            continue;
        }
        index += 1;
        items.push(Cue::new(index, start_ms, end_ms, &text));
    }
    if first_timing <= total {
        for candidate_line in lines.iter().take(first_timing) {
            let candidate = candidate_line.trim();
            if !candidate.is_empty() && !all_digits(candidate) {
                issues += 1;
            }
        }
    }
    (items, issues)
}

fn t_groups_srt(line: &str) -> Option<(String, String, usize)> {
    matchers::timing_groups(line, false)
}

fn t_groups_vtt(line: &str) -> Option<(String, String, usize)> {
    matchers::timing_groups(line, true)
}

fn is_block_header(line: &str, word: &str) -> bool {
    line == word
        || line.starts_with(&format!("{word} "))
        || line.starts_with(&format!("{word}\t"))
}

/// Parse WebVTT content, like the Python `_parse_vtt`.
/// Returns the cues and the number of structural issues found.
pub fn parse_vtt(_t: &Timing, content: &str) -> (Vec<Cue>, u64) {
    let lines: Vec<&str> = content.lines().collect();
    let total = lines.len();
    let mut items: Vec<Cue> = Vec::new();
    let mut issues: u64 = 0;
    let mut curr: u64 = 1;
    let mut i: usize = 0;
    while i < total {
        let mut line = lines[i].trim().to_string();
        if line.is_empty() {
            i += 1;
            continue;
        }
        if is_block_header(&line, "NOTE")
            || is_block_header(&line, "STYLE")
            || is_block_header(&line, "REGION")
        {
            i += 1;
            while i < total && !lines[i].trim().is_empty() {
                i += 1;
            }
            continue;
        }
        if line == "WEBVTT" || line.starts_with("WEBVTT ") || line.starts_with("WEBVTT\t") {
            i += 1;
            continue;
        }
        let mut found = t_groups_vtt(&line);
        if found.is_none() && i + 1 < total {
            let next = lines[i + 1].trim().to_string();
            let found_next = t_groups_vtt(&next);
            if found_next.is_some() {
                found = found_next;
                line = next;
                i += 1;
            }
        }
        let Some((start_raw, end_raw, match_end)) = found else {
            i += 1;
            continue;
        };
        let after = line[match_end..].trim().to_string();
        let extra = after;
        let mut text_lines: Vec<String> = Vec::new();
        i += 1;
        while i < total && !lines[i].trim().is_empty() {
            let raw = lines[i];
            if t_groups_vtt(raw).is_some() {
                break;
            }
            text_lines.push(raw.trim().to_string());
            i += 1;
        }
        let Some((start_ms, end_ms)) = safe_timestamps(&start_raw, &end_raw) else {
            issues += 1;
            continue;
        };
        let text = text_lines.join("\n");
        if text.trim().is_empty() {
            issues += 1;
            continue;
        }
        let mut cue = Cue::new(curr, start_ms, end_ms, &text);
        cue.extra = extra;
        items.push(cue);
        curr += 1;
    }
    (items, issues)
}

/// The ASS dialogue matcher: nine comma-separated fields after
/// `Dialogue:`, the last one taking the rest of the line.
fn ass_dialogue_groups(line: &str) -> Option<[String; 9]> {
    let b = line.as_bytes();
    if line.len() < 9 || !line[..9].eq_ignore_ascii_case("Dialogue:") {
        return None;
    }
    let mut pos = 9;
    while pos < b.len() && (b[pos] == b' ' || b[pos] == b'\t') {
        pos += 1;
    }
    let mut groups: [String; 9] = Default::default();
    // The uncaptured layer field ends at the first comma.
    let mut start = line[pos..].find(',')? + pos + 1;
    for slot in groups.iter_mut().take(8) {
        let comma = line[start..].find(',')? + start;
        *slot = line[start..comma].to_string();
        start = comma + 1;
    }
    // The ninth group takes the rest of the line, commas included.
    groups[8] = line[start..].to_string();
    Some(groups)
}

/// Parse ASS/SSA content, like the Python `_parse_ass`. Returns the cues,
/// the issue count and the style definitions recovered from the document.
pub fn parse_ass(_t: &Timing, content: &str) -> (Vec<Cue>, u64, HashMap<String, String>) {
    let styles = ass::parse_style_definitions(content);
    let mut items: Vec<Cue> = Vec::new();
    let mut issues: u64 = 0;
    let mut curr: u64 = 1;
    for raw_line in content.lines() {
        let line = raw_line.trim();
        if line.is_empty() {
            continue;
        }
        let lowered = textx::lower(line);
        if lowered.starts_with("comment:") || lowered.starts_with("picture:") {
            continue;
        }
        if !lowered.starts_with("dialogue:") {
            continue;
        }
        let Some(groups) = ass_dialogue_groups(line) else {
            issues += 1;
            continue;
        };
        let start_raw = groups[0].trim();
        let end_raw = groups[1].trim();
        let style_raw = groups[2].trim();
        let raw_text = &groups[8];
        let Some((start_ms, end_ms)) = safe_timestamps(start_raw, end_raw) else {
            issues += 1;
            continue;
        };
        let mut style = style_raw.to_string();
        if !style.is_empty() && !ass::is_safe_style_name(&style) {
            issues += 1;
            style = ass::DEFAULT_STYLE_NAME.to_string();
        }
        let text = raw_text
            .replace("\\N", "\n")
            .replace("\\n", "\n")
            .replace("\\{", "{")
            .replace("\\}", "}");
        if text.trim().is_empty() {
            issues += 1;
            continue;
        }
        let mut cue = Cue::new(
            curr,
            start_ms,
            end_ms,
            &text,
        );
        cue.style = if style.is_empty() {
            ass::DEFAULT_STYLE_NAME.to_string()
        } else {
            style
        };
        items.push(cue);
        curr += 1;
    }
    (items, issues, styles)
}

/// Parse plain-text content, like the Python `_parse_txt`: each non-blank
/// line becomes a cue whose duration scales with its length.
pub fn parse_txt(content: &str) -> Vec<Cue> {
    let mut items: Vec<Cue> = Vec::new();
    let mut curr_ms: i64 = 0;
    let mut curr: u64 = 1;
    for raw_line in content.lines() {
        let text = raw_line.trim();
        if text.is_empty() {
            continue;
        }
        let by_length = textx::char_len(text) as i64 * 60;
        let duration = if by_length > 2000 { by_length } else { 2000 };
        items.push(Cue::new(curr, curr_ms, curr_ms + duration, text));
        curr_ms += duration + 500;
        curr += 1;
    }
    items
}

/// Render cues as ASS through the shared rendering contract, like the
/// Python `_format_ass` with the styles of the last parsed document.
pub fn format_ass(items: &[Cue], known: &HashMap<String, String>) -> String {
    let used: Vec<String> = items
        .iter()
        .map(|item| {
            if item.style.is_empty() {
                ass::DEFAULT_STYLE_NAME.to_string()
            } else {
                item.style.clone()
            }
        })
        .collect();
    let definitions = ass::collect_style_definitions(&used, known);
    let events: Vec<(i64, i64, String)> = items
        .iter()
        .map(|item| (item.start_ms, item.end_ms, ass::to_ass_text(&item.text)))
        .collect();
    ass::build_ass_document(&events, &definitions, "SRT4U Exported Subtitles", &used)
}

/// Render cues as plain text, like the Python `_format_txt`.
pub fn format_txt(items: &[Cue]) -> String {
    let texts: Vec<&str> = items.iter().map(|item| item.text.as_str()).collect();
    format!("{}\n", texts.join("\n").trim())
}

/// Render cues as SRT, byte-shaped like the Python `_format_srt`.
pub fn format_srt(items: &[Cue]) -> String {
    let mut blocks: Vec<String> = Vec::new();
    for (i, item) in items.iter().enumerate() {
        blocks.push(format!(
            "{}\n{} --> {}\n{}\n",
            i + 1,
            timestamps::ms_to_srt(item.start_ms),
            timestamps::ms_to_srt(item.end_ms),
            item.text
        ));
    }
    format!("{}\n", blocks.join("\n").trim())
}

/// Render cues as WebVTT, byte-shaped like the Python `_format_vtt`.
pub fn format_vtt(items: &[Cue]) -> String {
    let mut blocks: Vec<String> = vec!["WEBVTT\n".to_string()];
    for (i, item) in items.iter().enumerate() {
        let cue_line = format!(
            "{} --> {}",
            timestamps::ms_to_vtt(item.start_ms),
            timestamps::ms_to_vtt(item.end_ms)
        );
        let with_extra = if item.extra.is_empty() {
            cue_line
        } else {
            format!("{cue_line} {}", item.extra)
        };
        blocks.push(format!("{}\n{}\n{}\n", i + 1, with_extra, item.text));
    }
    format!("{}\n", blocks.join("\n").trim())
}
