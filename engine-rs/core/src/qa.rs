//! QA validation, ported from the Blood `core.qa`: the cue rules, the
//! source-structure checks and the report shape. The Blood build's eight
//! regex matchers are hand-written scanners here, with the same match
//! semantics (leftmost, greedy, alternation in pattern order).

use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap, HashSet};

use crate::matchers;
use crate::model::Cue;
use crate::textx;
use crate::timestamps;

/// Configurable QA thresholds; values equal to a limit are accepted.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rules {
    pub max_cps: f64,
    pub max_characters_per_line: u64,
    pub max_lines: u64,
    pub min_duration_ms: i64,
    pub max_duration_ms: i64,
}

impl Default for Rules {
    fn default() -> Self {
        Rules {
            max_cps: 20.0,
            max_characters_per_line: 42,
            max_lines: 2,
            min_duration_ms: 1000,
            max_duration_ms: 7000,
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct BadRules {
    pub reason: String,
}

impl Rules {
    /// Build rules with the Python `QARules.__post_init__` validation.
    pub fn checked(
        max_cps: f64,
        max_characters_per_line: u64,
        max_lines: u64,
        min_duration_ms: i64,
        max_duration_ms: i64,
    ) -> Result<Rules, BadRules> {
        let bad = |reason: &str| BadRules {
            reason: reason.to_string(),
        };
        if max_cps <= 0.0 || max_cps.is_nan() {
            return Err(bad("max_cps must be a finite number greater than zero"));
        }
        if max_characters_per_line == 0 {
            return Err(bad("max_characters_per_line must be greater than zero"));
        }
        if max_lines == 0 {
            return Err(bad("max_lines must be greater than zero"));
        }
        if min_duration_ms < 0 {
            return Err(bad("min_duration_ms cannot be negative"));
        }
        if max_duration_ms <= 0 {
            return Err(bad("max_duration_ms must be greater than zero"));
        }
        if min_duration_ms > max_duration_ms {
            return Err(bad("min_duration_ms cannot exceed max_duration_ms"));
        }
        Ok(Rules {
            max_cps,
            max_characters_per_line,
            max_lines,
            min_duration_ms,
            max_duration_ms,
        })
    }
}

/// One QA finding. `meta` is the canonical metadata rendering (sorted
/// `key=value` pairs) that deduplication and parity checks compare.
#[derive(Clone, Debug, PartialEq)]
pub struct Finding {
    pub severity: String,
    pub rule: String,
    pub subtitle_index: Option<i64>,
    pub message: String,
    pub meta: String,
}

/// The QA report: the findings plus the standard counters.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Report {
    pub findings: Vec<Finding>,
}

impl Report {
    pub fn error_count(&self) -> u64 {
        count_severity(self, "error")
    }

    pub fn warning_count(&self) -> u64 {
        count_severity(self, "warning")
    }

    pub fn info_count(&self) -> u64 {
        count_severity(self, "info")
    }

    pub fn passed(&self) -> bool {
        self.error_count() == 0
    }

    pub fn strict_passed(&self) -> bool {
        self.error_count() == 0 && self.warning_count() == 0
    }
}

fn count_severity(r: &Report, severity: &str) -> u64 {
    r.findings.iter().filter(|f| f.severity == severity).count() as u64
}

/// Render a float the way Python's `repr` renders the values QA stores:
/// integral values keep `.0`, others use up to three decimals.
pub fn fmt_f64(x: f64) -> String {
    let neg = x < 0.0;
    let ax = if neg { 0.0 - x } else { x };
    let scaled = (ax * 1000.0 + 0.5) as u64;
    let whole = scaled / 1000;
    let frac = scaled % 1000;
    let sign = if neg { "-" } else { "" };
    if frac == 0 {
        return format!("{sign}{whole}.0");
    }
    let d1 = frac / 100;
    let d2 = (frac % 100) / 10;
    let d3 = frac % 10;
    let mut digits = format!("{d1}");
    if d2 != 0 || d3 != 0 {
        digits.push_str(&d2.to_string());
    }
    if d3 != 0 {
        digits.push_str(&d3.to_string());
    }
    format!("{sign}{whole}.{digits}")
}

/// Round to three decimals like Python's `round(x, 3)` on report values.
pub fn round3(x: f64) -> f64 {
    ((x * 1000.0 + 0.5) as u64) as f64 / 1000.0
}

fn finding(
    severity: &str,
    rule: &str,
    index: Option<i64>,
    message: &str,
    meta: String,
) -> Finding {
    Finding {
        severity: severity.to_string(),
        rule: rule.to_string(),
        subtitle_index: index,
        message: message.to_string(),
        meta,
    }
}

fn some_index(item: &Cue) -> Option<i64> {
    Some(item.index as i64)
}

/// The QA matcher handle; the Rust matchers are hand-written scanners,
/// so construction is free.
pub struct Engine;

impl Engine {
    pub fn new() -> Engine {
        Engine
    }
}

impl Default for Engine {
    fn default() -> Self {
        Self::new()
    }
}

// ---------------------------------------------------------------------------
// Hand-written tag matchers (the Blood Engine's regex set).

const TAG_NAMES: [&str; 12] = [
    "b", "i", "u", "s", "strike", "em", "strong", "font", "br", "ruby", "rt", "c",
];

fn starts_ci(text: &str, pos: usize, name: &str) -> bool {
    let b = text.as_bytes();
    let nb = name.as_bytes();
    pos + nb.len() <= b.len()
        && b[pos..pos + nb.len()]
            .iter()
            .zip(nb.iter())
            .all(|(a, c)| a.eq_ignore_ascii_case(c))
}

fn is_ws_at(text: &str, pos: usize) -> bool {
    text[pos..]
        .chars()
        .next()
        .map(char::is_whitespace)
        .unwrap_or(false)
}

fn char_len_at(text: &str, pos: usize) -> usize {
    text[pos..].chars().next().map(char::len_utf8).unwrap_or(0)
}

/// One formatting-tag match at `pos`: the HTML-ish branch or the ASS
/// block branch, in the pattern's alternation order.
fn formatting_tag_at(text: &str, pos: usize) -> Option<usize> {
    let b = text.as_bytes();
    if pos < b.len() && b[pos] == b'<' {
        let mut p = pos + 1;
        if p < b.len() && b[p] == b'/' {
            p += 1;
        }
        for name in TAG_NAMES {
            if !starts_ci(text, p, name) {
                continue;
            }
            let mut r = p + name.len();
            if r < b.len() && is_ws_at(text, r) {
                r += char_len_at(text, r);
                while r < b.len() && b[r] != b'<' && b[r] != b'>' {
                    r += 1;
                }
            }
            if r < b.len() && b[r] == b'/' {
                r += 1;
            }
            if r < b.len() && b[r] == b'>' {
                return Some(r + 1);
            }
        }
    }
    if pos < b.len() && b[pos] == b'{' && pos + 1 < b.len() && b[pos + 1] == b'\\' {
        let mut r = pos + 2;
        while r < b.len() && b[r] != b'}' {
            r += 1;
        }
        if r < b.len() {
            return Some(r + 1);
        }
    }
    None
}

fn find_all_formatting(text: &str) -> Vec<(usize, usize)> {
    let mut spans = Vec::new();
    let mut pos = 0;
    while pos < text.len() {
        if let Some(end) = formatting_tag_at(text, pos) {
            spans.push((pos, end));
            pos = end;
        } else {
            pos += 1;
        }
    }
    spans
}

fn remove_formatting(text: &str) -> String {
    let spans = find_all_formatting(text);
    if spans.is_empty() {
        return text.to_string();
    }
    let mut out = String::new();
    let mut pos = 0;
    for (lo, hi) in spans {
        if lo > pos {
            out.push_str(&text[pos..lo]);
        }
        pos = hi;
    }
    if pos < text.len() {
        out.push_str(&text[pos..]);
    }
    out
}

fn matched_formatting(text: &str) -> Vec<String> {
    find_all_formatting(text)
        .iter()
        .map(|&(lo, hi)| text[lo..hi].to_string())
        .collect()
}

/// Remove the formatting tags QA ignores for readability (Python
/// `SubtitleQA.visible_text`).
pub fn visible_text(_e: &Engine, text: &str) -> String {
    remove_formatting(text)
}

struct HtmlTagMatch {
    end: usize,
    closing: bool,
    name: String,
    self_closing: bool,
}

fn html_tag_at(text: &str, start: usize) -> Option<HtmlTagMatch> {
    let b = text.as_bytes();
    if start >= b.len() || b[start] != b'<' {
        return None;
    }
    let mut p = start + 1;
    let mut closing = false;
    if p < b.len() && b[p] == b'/' {
        closing = true;
        p += 1;
    }
    for name in TAG_NAMES {
        if !starts_ci(text, p, name) {
            continue;
        }
        let q = p + name.len();
        let mut r = q;
        let mut self_closing = false;
        if r < b.len() && is_ws_at(text, r) {
            // The attribute run is greedy: it stops only at '>' or the end,
            // so a '/' inside it belongs to the run, never to group 3.
            r += char_len_at(text, r);
            while r < b.len() && b[r] != b'>' {
                r += 1;
            }
        } else if r < b.len() && b[r] == b'/' {
            if r + 1 < b.len() && b[r + 1] == b'>' {
                self_closing = true;
                r += 1;
            } else {
                continue;
            }
        }
        if r < b.len() && b[r] == b'>' {
            return Some(HtmlTagMatch {
                end: r + 1,
                closing,
                name: text[p..q].to_string(),
                self_closing,
            });
        }
    }
    None
}

fn captures_at_html(text: &str, pos: usize) -> Option<HtmlTagMatch> {
    let b = text.as_bytes();
    let mut start = pos;
    while start < b.len() {
        if b[start] == b'<' {
            if let Some(m) = html_tag_at(text, start) {
                return Some(m);
            }
        }
        start += 1;
    }
    None
}

/// `\{\\[^}]*\}` spans (the ASS block matcher on its own).
fn find_all_ass_blocks(text: &str) -> Vec<(usize, usize)> {
    let b = text.as_bytes();
    let mut spans = Vec::new();
    let mut pos = 0;
    while pos < b.len() {
        if b[pos] == b'{' && pos + 1 < b.len() && b[pos + 1] == b'\\' {
            let mut r = pos + 2;
            while r < b.len() && b[r] != b'}' {
                r += 1;
            }
            if r < b.len() {
                spans.push((pos, r + 1));
                pos = r + 1;
                continue;
            }
        }
        pos += 1;
    }
    spans
}

fn remove_ass_blocks(text: &str) -> String {
    let spans = find_all_ass_blocks(text);
    if spans.is_empty() {
        return text.to_string();
    }
    let mut out = String::new();
    let mut pos = 0;
    for (lo, hi) in spans {
        if lo > pos {
            out.push_str(&text[pos..lo]);
        }
        pos = hi;
    }
    if pos < text.len() {
        out.push_str(&text[pos..]);
    }
    out
}

/// `\{\\` occurrences (the ASS open-brace matcher).
fn count_ass_open(text: &str) -> u64 {
    let b = text.as_bytes();
    let mut count = 0;
    let mut pos = 0;
    while pos + 1 < b.len() {
        if b[pos] == b'{' && b[pos + 1] == b'\\' {
            count += 1;
            pos += 2;
        } else {
            pos += 1;
        }
    }
    count
}

/// `\\[a-zA-Z][^}]*\}` occurrences (the ASS close-brace matcher).
fn count_ass_close(text: &str) -> u64 {
    let b = text.as_bytes();
    let mut count = 0;
    let mut pos = 0;
    while pos < b.len() {
        if b[pos] == b'\\' && pos + 1 < b.len() && b[pos + 1].is_ascii_alphabetic() {
            let mut r = pos + 2;
            while r < b.len() && b[r] != b'}' {
                r += 1;
            }
            if r < b.len() {
                count += 1;
                pos = r + 1;
                continue;
            }
        }
        pos += 1;
    }
    count
}

/// The incomplete-tag matcher: a tag start that runs to the end of the
/// text without its closing '>'.
fn has_incomplete_html(text: &str) -> bool {
    let b = text.as_bytes();
    for start in 0..b.len() {
        if b[start] != b'<' {
            continue;
        }
        let mut p = start + 1;
        if p < b.len() && b[p] == b'/' {
            p += 1;
        }
        for name in TAG_NAMES {
            if !starts_ci(text, p, name) {
                continue;
            }
            let rest = &text[p + name.len()..];
            if rest.is_empty() {
                return true;
            }
            // The optional tail is one whitespace then any non-angle run.
            let mut chars = rest.chars();
            if let Some(first) = chars.next() {
                if first.is_whitespace() && !rest.contains('<') && !rest.contains('>') {
                    return true;
                }
            }
        }
    }
    false
}

// ---------------------------------------------------------------------------
// Cue rules (the Python DEFAULT_RULES, in order).

fn rule_cue_index(items: &[Cue], out: &mut Vec<Finding>) {
    let mut first_by_index: HashMap<i64, u64> = HashMap::new();
    for (pos, item) in items.iter().enumerate() {
        let position = pos as u64 + 1;
        let index = item.index as i64;
        if item.index == 0 {
            out.push(finding(
                "error",
                "invalid_index",
                Some(0),
                "The cue index must be a positive integer.",
                String::new(),
            ));
        } else if let Some(first) = first_by_index.get(&index) {
            out.push(finding(
                "error",
                "duplicate_index",
                Some(index),
                "The cue index is duplicated.",
                format!("first_position={}", first + 1),
            ));
        } else {
            first_by_index.insert(index, position - 1);
        }
    }
}

fn rule_timing(items: &[Cue], out: &mut Vec<Finding>) {
    let mut entries: Vec<(i64, i64, usize)> = items
        .iter()
        .enumerate()
        .map(|(i, item)| (item.start_ms, item.end_ms, i))
        .collect();
    entries.sort_by_key(|e| (e.0, e.1, e.2));
    let order: Vec<usize> = entries.iter().map(|e| e.2).collect();
    // Min-heap on (end_ms, position), like the Blood hand-written heap.
    let mut heap: BinaryHeap<Reverse<(i64, usize)>> = BinaryHeap::new();
    let mut active: HashSet<usize> = HashSet::new();
    let mut partners: HashMap<usize, usize> = HashMap::new();
    for position in order {
        let item = &items[position];
        while let Some(&Reverse(top)) = heap.peek() {
            if top.0 > item.start_ms {
                break;
            }
            let expired = heap.pop().unwrap().0;
            active.remove(&expired.1);
        }
        if item.start_ms < 0 || item.end_ms <= item.start_ms {
            out.push(finding(
                "error",
                "invalid_timecode",
                some_index(item),
                "The cue has an invalid time interval.",
                format!("end_ms={};start_ms={}", item.end_ms, item.start_ms),
            ));
            continue;
        }
        if !active.is_empty() {
            let partner = heap.peek().unwrap().0 .1;
            partners.entry(position).or_insert(partner);
            partners.entry(partner).or_insert(position);
        }
        active.insert(position);
        heap.push(Reverse((item.end_ms, position)));
    }
    let mut positions: Vec<usize> = partners.keys().copied().collect();
    positions.sort_unstable();
    for position in positions {
        let item = &items[position];
        let other = &items[partners[&position]];
        out.push(finding(
            "warning",
            "overlap",
            some_index(item),
            "The cue interval overlaps another subtitle.",
            format!("overlaps_with=[{}]", other.index),
        ));
    }
}

fn rule_cue_order(items: &[Cue], out: &mut Vec<Finding>) {
    let mut have_previous = false;
    let mut previous_start: i64 = 0;
    for item in items {
        if item.start_ms < 0 || item.end_ms <= item.start_ms {
            continue;
        }
        if have_previous && item.start_ms < previous_start {
            out.push(finding(
                "info",
                "non_monotonic_order",
                some_index(item),
                "The cue is out of temporal order.",
                format!(
                    "previous_start_ms={};start_ms={}",
                    previous_start, item.start_ms
                ),
            ));
        }
        have_previous = true;
        previous_start = item.start_ms;
    }
}

fn rule_content(e: &Engine, items: &[Cue], rules: &Rules, out: &mut Vec<Finding>) {
    let mut first_by_text: HashMap<String, i64> = HashMap::new();
    for item in items {
        let visible = visible_text(e, &item.text);
        let lines: Vec<&str> = visible.lines().collect();
        let normalized = textx::casefold(&textx::collapse_whitespace(&visible));
        let prior = first_by_text.get(&normalized).copied();
        if normalized.is_empty() {
            out.push(finding(
                "warning",
                "empty_subtitle",
                some_index(item),
                "The cue contains no visible text.",
                String::new(),
            ));
        } else if let Some(first) = prior {
            out.push(finding(
                "warning",
                "duplicate_subtitle",
                some_index(item),
                "The cue text is duplicated.",
                format!("first_subtitle_index={first}"),
            ));
        } else {
            first_by_text.insert(normalized.clone(), item.index as i64);
        }
        if lines.len() as u64 > rules.max_lines {
            out.push(finding(
                "warning",
                "too_many_lines",
                some_index(item),
                "The cue exceeds the configured maximum number of lines.",
                format!(
                    "line_count={};maximum_lines={}",
                    lines.len(),
                    rules.max_lines
                ),
            ));
        }
        for (li, line) in lines.iter().enumerate() {
            let line_number = li as u64 + 1;
            if line.trim().is_empty() {
                out.push(finding(
                    "warning",
                    "empty_line",
                    some_index(item),
                    "The cue contains an empty line.",
                    format!("line_number={line_number}"),
                ));
            }
            let characters = textx::char_len(line);
            if characters > rules.max_characters_per_line {
                out.push(finding(
                    "warning",
                    "line_too_long",
                    some_index(item),
                    "The line exceeds the configured maximum number of characters.",
                    format!(
                        "characters={};line_number={};maximum_characters={}",
                        characters, line_number, rules.max_characters_per_line
                    ),
                ));
            }
        }
        let duration = item.end_ms - item.start_ms;
        if item.start_ms < 0 || duration <= 0 {
            continue;
        }
        if duration < rules.min_duration_ms {
            out.push(finding(
                "warning",
                "duration_too_short",
                some_index(item),
                "The cue duration is below the configured minimum.",
                format!(
                    "duration_ms={};minimum_ms={}",
                    duration, rules.min_duration_ms
                ),
            ));
        }
        if duration > rules.max_duration_ms {
            out.push(finding(
                "warning",
                "duration_too_long",
                some_index(item),
                "The cue duration exceeds the configured maximum.",
                format!(
                    "duration_ms={};maximum_ms={}",
                    duration, rules.max_duration_ms
                ),
            ));
        }
        if !normalized.is_empty() {
            let chars_total: u64 = lines.iter().map(|line| textx::char_len(line)).sum();
            let cps = chars_total as f64 / (duration as f64 / 1000.0);
            if cps > rules.max_cps {
                out.push(finding(
                    "warning",
                    "cps_exceeded",
                    some_index(item),
                    "The reading speed exceeds the configured maximum CPS.",
                    format!(
                        "cps={};maximum_cps={}",
                        fmt_f64(round3(cps)),
                        fmt_f64(rules.max_cps)
                    ),
                ));
            }
        }
    }
}

fn rule_formatting(_e: &Engine, items: &[Cue], out: &mut Vec<Finding>) {
    for item in items {
        let mut stack: Vec<String> = Vec::new();
        let mut depth: usize = 0;
        let mut broke = false;
        let mut pos = 0;
        while let Some(m) = captures_at_html(&item.text, pos) {
            pos = if m.end > pos { m.end } else { pos + 1 };
            let name = textx::casefold(&m.name);
            if name == "br"
                || name == "hr"
                || name == "img"
                || name == "meta"
                || name == "link"
                || m.self_closing
            {
                continue;
            }
            if m.closing {
                if depth == 0 || stack[depth - 1] != name {
                    out.push(finding(
                        "warning",
                        "malformed_formatting_tag",
                        some_index(item),
                        "The cue's HTML tags are not balanced.",
                        String::new(),
                    ));
                    broke = true;
                    break;
                }
                depth -= 1;
            } else {
                if depth < stack.len() {
                    stack[depth] = name.clone();
                } else {
                    stack.push(name.clone());
                }
                depth += 1;
            }
        }
        if !broke && depth > 0 {
            out.push(finding(
                "warning",
                "malformed_formatting_tag",
                some_index(item),
                "The cue contains unclosed HTML tags.",
                String::new(),
            ));
        }
        let residual = remove_ass_blocks(&item.text);
        let unmatched_open = count_ass_open(&residual);
        let unmatched_close = count_ass_close(&residual);
        if unmatched_open > 0 || unmatched_close > 0 {
            out.push(finding(
                "warning",
                "malformed_formatting_tag",
                some_index(item),
                "The ASS style tags of the cue have unbalanced braces.",
                String::new(),
            ));
        }
        if has_incomplete_html(&item.text) && !item.text.ends_with('>') {
            out.push(finding(
                "warning",
                "malformed_formatting_tag",
                some_index(item),
                "The cue contains an incomplete HTML tag.",
                String::new(),
            ));
        }
    }
}

// ---------------------------------------------------------------------------
// Source-structure validation and the validate() entry point.

fn split_blocks_vtt(content: &str) -> Vec<Vec<String>> {
    let mut blocks: Vec<Vec<String>> = Vec::new();
    let mut current: Vec<String> = Vec::new();
    for raw in content.lines() {
        if raw.trim().is_empty() {
            if !current.is_empty() {
                blocks.push(std::mem::take(&mut current));
            }
        } else {
            current.push(raw.to_string());
        }
    }
    if !current.is_empty() {
        blocks.push(current);
    }
    blocks
}

fn split_blocks_srt(content: &str) -> Vec<Vec<String>> {
    let lines: Vec<&str> = content.lines().collect();
    let mut blocks: Vec<Vec<String>> = Vec::new();
    let mut current: Vec<String> = Vec::new();
    let mut i = 0;
    while i < lines.len() {
        let raw = lines[i];
        if raw.trim().is_empty() {
            // A blank run is a boundary only when the next non-blank line is
            // a bare cue number that is not the content's last line.
            let mut look = i;
            while look < lines.len() && lines[look].trim().is_empty() {
                look += 1;
            }
            let next = if look < lines.len() {
                lines[look].trim()
            } else {
                ""
            };
            let digits = !next.is_empty() && all_ascii_digits(next);
            if digits && look + 1 < lines.len() && !current.is_empty() {
                blocks.push(std::mem::take(&mut current));
            }
            i = look;
            continue;
        }
        current.push(raw.to_string());
        i += 1;
    }
    if !current.is_empty() {
        blocks.push(current);
    }
    blocks
}

fn all_ascii_digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

fn digits_to_i64(s: &str) -> i64 {
    s.bytes().fold(0i64, |v, b| v * 10 + (b - b'0') as i64)
}

fn validate_timed_blocks(
    _e: &Engine,
    content: &str,
    file_format: &str,
    out: &mut Vec<Finding>,
    parsed_items: &[Cue],
) {
    if file_format == "vtt" {
        let lead = strip_leading(content);
        let lowered = textx::lower(&lead);
        let header_ok = lowered == "webvtt"
            || lowered.starts_with("webvtt ")
            || lowered.starts_with("webvtt\t")
            || lowered.starts_with("webvtt\n")
            || lowered.starts_with("webvtt\r");
        if !header_ok {
            out.push(finding(
                "error",
                "invalid_format",
                None,
                "The WEBVTT header is missing.",
                String::new(),
            ));
        }
    }
    if content.trim().is_empty() {
        return;
    }
    let trimmed_content = content.trim();
    let blocks = if file_format == "srt" {
        split_blocks_srt(trimmed_content)
    } else {
        split_blocks_vtt(trimmed_content)
    };
    let vtt = file_format == "vtt";
    // Intervals the parser itself produced with end <= start, counted so a
    // source finding can be suppressed when the parser already dropped it.
    let mut bad_intervals: Vec<(i64, i64, u64)> = Vec::new();
    for item in parsed_items {
        if item.end_ms <= item.start_ms {
            let mut found = false;
            for entry in bad_intervals.iter_mut() {
                if entry.0 == item.start_ms && entry.1 == item.end_ms {
                    entry.2 += 1;
                    found = true;
                    break;
                }
            }
            if !found {
                bad_intervals.push((item.start_ms, item.end_ms, 1));
            }
        }
    }
    let mut declared_indices: HashMap<i64, u64> = HashMap::new();
    let mut cue_number: u64 = 0;
    for block in &blocks {
        let lines: Vec<&str> = block
            .iter()
            .map(|raw| raw.trim())
            .filter(|s| !s.is_empty())
            .collect();
        if lines.is_empty() {
            continue;
        }
        let mut start_at: usize = 0;
        if vtt {
            let first = lines[0];
            let upper = upper_ascii(first);
            if upper == "WEBVTT"
                || upper.starts_with("WEBVTT ")
                || upper.starts_with("WEBVTT\t")
            {
                start_at = 1;
                if lines.len() <= 1 {
                    continue;
                }
            }
            let head = upper_ascii(lines[start_at]);
            if head == "NOTE"
                || head.starts_with("NOTE ")
                || head.starts_with("NOTE\t")
                || head == "STYLE"
                || head.starts_with("STYLE ")
                || head.starts_with("STYLE\t")
                || head == "REGION"
                || head.starts_with("REGION ")
                || head.starts_with("REGION\t")
            {
                continue;
            }
            if !lines[start_at].contains("-->")
                && lines.len() - start_at > 1
                && lines[start_at + 1].contains("-->")
            {
                start_at += 1;
            }
        }
        cue_number += 1;
        if !vtt {
            let first = lines[start_at];
            if !all_ascii_digits(first) {
                out.push(finding(
                    "error",
                    "invalid_index",
                    Some(cue_number as i64),
                    "The SRT cue has no numeric index.",
                    String::new(),
                ));
            } else {
                let declared = digits_to_i64(first);
                if declared <= 0 {
                    out.push(finding(
                        "error",
                        "invalid_index",
                        Some(cue_number as i64),
                        "The SRT cue index must be positive.",
                        format!("declared_index={declared}"),
                    ));
                } else if let Some(first_position) = declared_indices.get(&declared) {
                    out.push(finding(
                        "error",
                        "duplicate_index",
                        Some(cue_number as i64),
                        "The SRT cue index is duplicated.",
                        format!(
                            "declared_index={};first_position={}",
                            declared, first_position
                        ),
                    ));
                } else {
                    declared_indices.insert(declared, cue_number);
                    if declared != cue_number as i64 {
                        out.push(finding(
                            "warning",
                            "invalid_format",
                            Some(cue_number as i64),
                            "SRT numbering is not consecutive from one.",
                            format!(
                                "declared_index={};expected_index={}",
                                declared, cue_number
                            ),
                        ));
                    }
                }
            }
        }
        let mut time_line_index: usize = 0;
        let mut have_time_line = false;
        for (li, line) in lines.iter().enumerate().skip(start_at) {
            if line.contains("-->") {
                time_line_index = li;
                have_time_line = true;
                break;
            }
        }
        if !have_time_line {
            if !vtt {
                out.push(finding(
                    "error",
                    "invalid_timecode",
                    Some(cue_number as i64),
                    "The block does not contain a valid timecode line.",
                    String::new(),
                ));
            } else {
                out.push(finding(
                    "warning",
                    "invalid_format",
                    Some(cue_number as i64),
                    "The block does not contain a valid timecode line.",
                    String::new(),
                ));
            }
            continue;
        }
        let time_line = lines[time_line_index];
        let caps = matchers::timing_line_groups(time_line, vtt);
        let mut valid = false;
        let mut interval: (i64, i64) = (0, 0);
        if let Some((g1, g2)) = &caps {
            let start = if vtt {
                timestamps::vtt_to_ms(g1)
            } else {
                timestamps::srt_to_ms(g1)
            };
            let end = if vtt {
                timestamps::vtt_to_ms(g2)
            } else {
                timestamps::srt_to_ms(g2)
            };
            if let (Some(s), Some(en)) = (start, end) {
                interval = (s, en);
                valid = en > s;
            }
        }
        if !valid {
            let mut suppressed = false;
            if caps.is_some() && !vtt && interval != (0, 0) {
                for entry in bad_intervals.iter_mut() {
                    if entry.0 == interval.0 && entry.1 == interval.1 && entry.2 > 0 {
                        entry.2 -= 1;
                        suppressed = true;
                        break;
                    }
                }
            }
            if !suppressed {
                out.push(finding(
                    "error",
                    "invalid_timecode",
                    Some(cue_number as i64),
                    "The file's timecode line could not be parsed.",
                    String::new(),
                ));
            }
            continue;
        }
        if time_line_index + 1 >= lines.len() {
            out.push(finding(
                "warning",
                "empty_subtitle",
                Some(cue_number as i64),
                "The timecode block contains no text.",
                String::new(),
            ));
        }
    }
}

fn strip_leading(content: &str) -> String {
    let b = content.as_bytes();
    let mut i = 0;
    while i < b.len() {
        let byte = b[i];
        if byte == b' ' || byte == b'\t' || byte == b'\r' || byte == b'\n' {
            i += 1;
            continue;
        }
        // UTF-8 BOM (EF BB BF)
        if byte == 0xEF && i + 2 < b.len() && b[i + 1] == 0xBB && b[i + 2] == 0xBF {
            i += 3;
            continue;
        }
        break;
    }
    content[i..].to_string()
}

fn upper_ascii(s: &str) -> String {
    // Non-ASCII input passes through unchanged, as in the Blood helper:
    // only pure-ASCII heads are ever compared.
    if s.is_ascii() {
        s.to_ascii_uppercase()
    } else {
        s.to_string()
    }
}

fn validate_ass_source(_e: &Engine, content: &str, out: &mut Vec<Finding>) {
    let lowered = textx::casefold(content);
    if !lowered.contains("[events]") || !lowered.contains("[script info]") {
        out.push(finding(
            "error",
            "invalid_format",
            None,
            "The ASS/SSA file does not contain the required basic sections.",
            String::new(),
        ));
    }
    let mut dialogue_number: u64 = 0;
    for raw in content.lines() {
        let line = raw.trim();
        if !textx::casefold(line).starts_with("dialogue:") {
            continue;
        }
        dialogue_number += 1;
        let commas = line.bytes().filter(|&b| b == b',').count() as u64;
        if commas < 9 {
            out.push(finding(
                "error",
                "invalid_format",
                Some(dialogue_number as i64),
                "The ASS/SSA Dialogue line does not have the expected fields.",
                String::new(),
            ));
            continue;
        }
        let timing = matchers::ass_dialogue_timing(line);
        let bad = match timing {
            Some((start, end)) => end <= start,
            None => true,
        };
        if bad {
            out.push(finding(
                "error",
                "invalid_timecode",
                Some(dialogue_number as i64),
                "The ASS/SSA Dialogue line contains invalid timecodes.",
                String::new(),
            ));
        }
    }
}

fn validate_reference_tags(
    _e: &Engine,
    reference_items: &[Cue],
    items: &[Cue],
    out: &mut Vec<Finding>,
) {
    let mut by_index: HashMap<i64, String> = HashMap::new();
    for item in items {
        by_index.insert(item.index as i64, item.text.clone());
    }
    for original in reference_items {
        let expected = matched_formatting(&original.text);
        if expected.is_empty() {
            continue;
        }
        let actual: Vec<String> = match by_index.get(&(original.index as i64)) {
            Some(text) => matched_formatting(text),
            None => Vec::new(),
        };
        let mut expected_sorted = expected.clone();
        expected_sorted.sort();
        let mut actual_sorted = actual.clone();
        actual_sorted.sort();
        if expected_sorted != actual_sorted {
            out.push(finding(
                "warning",
                "formatting_tag_mismatch",
                Some(original.index as i64),
                "Format tags do not match the reference cue.",
                format!(
                    "actual_tags={};expected_tags={}",
                    render_str_list(&actual),
                    render_str_list(&expected)
                ),
            ));
        }
    }
}

fn render_str_list(values: &[String]) -> String {
    let mut out = String::from("[");
    for (i, value) in values.iter().enumerate() {
        if i > 0 {
            out.push_str(", ");
        }
        out.push_str(&format!("\"{value}\""));
    }
    out.push(']');
    out
}

/// Deduplicate findings on (severity, rule, index, metadata), keeping the
/// first occurrence, and wrap them in a report.
pub fn deduplicate(findings: Vec<Finding>) -> Report {
    let mut unique: Vec<Finding> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for f in findings {
        let index_part = match f.subtitle_index {
            Some(v) => v.to_string(),
            None => "none".to_string(),
        };
        let key = format!("{}|{}|{}|{}", f.severity, f.rule, index_part, f.meta);
        if !seen.contains(&key) {
            seen.insert(key);
            unique.push(f);
        }
    }
    Report { findings: unique }
}

/// Run the full QA validation, like the Python `SubtitleQA.validate`.
pub fn validate(
    e: &Engine,
    items: &[Cue],
    rules: &Rules,
    file_format: &str,
    source_content: Option<&str>,
    reference_items: Option<&[Cue]>,
) -> Report {
    let mut findings: Vec<Finding> = Vec::new();
    rule_cue_index(items, &mut findings);
    rule_timing(items, &mut findings);
    rule_cue_order(items, &mut findings);
    rule_content(e, items, rules, &mut findings);
    rule_formatting(e, items, &mut findings);
    if let Some(content) = source_content {
        if content.trim().is_empty() {
            findings.push(finding(
                "warning",
                "empty_file",
                None,
                "The file contains no subtitles.",
                String::new(),
            ));
        }
        if !file_format.is_empty() {
            let format = textx::lower(file_format);
            if format == "srt" || format == "vtt" {
                validate_timed_blocks(e, content, &format, &mut findings, items);
            } else if format == "ass" || format == "ssa" {
                validate_ass_source(e, content, &mut findings);
            }
        }
    }
    if let Some(reference) = reference_items {
        validate_reference_tags(e, reference, items, &mut findings);
    }
    deduplicate(findings)
}
