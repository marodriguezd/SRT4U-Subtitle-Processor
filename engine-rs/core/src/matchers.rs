//! Hand-written timing-line matchers standing in for the Blood regex
//! package's compiled patterns. Candidate order follows the regex
//! engine's own preference (greedy fields first, backtracking after),
//! so the first full match found here is the one the regex would give.

fn digit_run(b: &[u8], pos: usize) -> usize {
    let mut end = pos;
    while end < b.len() && b[end].is_ascii_digit() {
        end += 1;
    }
    end - pos
}

fn digits_i64(s: &str) -> i64 {
    s.bytes().fold(0i64, |v, b| v * 10 + (b - b'0') as i64)
}

/// End positions (the terminator's index) for a `\d{1,2}` field at `pos`
/// whose next byte must satisfy `term`, longest first.
fn field_ends(b: &[u8], pos: usize, term: impl Fn(u8) -> bool) -> Vec<usize> {
    let run = digit_run(b, pos);
    let mut out = Vec::new();
    for len in [2usize, 1] {
        if run >= len && pos + len < b.len() && term(b[pos + len]) {
            out.push(pos + len);
        }
    }
    out
}

/// End positions for a `\d{1,max}` fraction at `pos`, longest first.
fn fraction_ends(b: &[u8], pos: usize, max: usize) -> Vec<usize> {
    let run = digit_run(b, pos);
    (1..=max)
        .rev()
        .filter(|&len| run >= len)
        .map(|len| pos + len)
        .collect()
}

/// The position just past an hours field (`\d{1,}` plus its colon).
fn hours_end(b: &[u8], pos: usize) -> Option<usize> {
    let run = digit_run(b, pos);
    if run >= 1 && pos + run < b.len() && b[pos + run] == b':' {
        Some(pos + run)
    } else {
        None
    }
}

fn skip_ws(s: &str, mut pos: usize) -> usize {
    while let Some(c) = s[pos..].chars().next() {
        if !c.is_whitespace() {
            break;
        }
        pos += c.len_utf8();
    }
    pos
}

/// Candidate end positions for one timestamp starting at `pos`, in regex
/// preference order. SRT grammar: `H:MM:SS[,.]frac`; VTT tries the
/// with-hours form before the bare `MM:SS.frac` form.
fn ts_candidates(s: &str, pos: usize, vtt: bool) -> Vec<usize> {
    let b = s.as_bytes();
    let mut out = Vec::new();
    // The with-hours form is tried first; VTT also allows the bare form.
    let mut starts: Vec<Option<usize>> = Vec::new();
    if let Some(h_end) = hours_end(b, pos) {
        starts.push(Some(h_end));
    }
    if vtt {
        starts.push(None);
    }
    for start in starts {
        let minutes_at = match start {
            Some(h_end) => h_end + 1,
            None => pos,
        };
        for m_end in field_ends(b, minutes_at, |c| c == b':') {
            for s_end in field_ends(b, m_end + 1, |c| {
                if vtt {
                    c == b'.'
                } else {
                    c == b',' || c == b'.'
                }
            }) {
                out.extend(fraction_ends(b, s_end + 1, 3));
            }
        }
    }
    out
}

/// One timing-line match: (group 1 text, group 2 text, match end byte).
/// Search semantics, like the Blood `regex.Matcher.captures` on a line.
pub fn timing_groups(line: &str, vtt: bool) -> Option<(String, String, usize)> {
    let b = line.as_bytes();
    for start in 0..b.len() {
        if !b[start].is_ascii_digit() {
            continue;
        }
        for end1 in ts_candidates(line, start, vtt) {
            let arrow = skip_ws(line, end1);
            if line[arrow..].starts_with("-->") {
                let start2 = skip_ws(line, arrow + 3);
                if let Some(&end2) = ts_candidates(line, start2, vtt).first() {
                    return Some((
                        line[start..end1].to_string(),
                        line[start2..end2].to_string(),
                        end2,
                    ));
                }
            }
        }
    }
    None
}

/// The anchored QA line patterns `^(TS)\s*-->\s*(TS)(?:\s+.*)?$`:
/// the two timestamp texts when the whole line fits.
pub fn timing_line_groups(line: &str, vtt: bool) -> Option<(String, String)> {
    for end1 in ts_candidates(line, 0, vtt) {
        let arrow = skip_ws(line, end1);
        if line[arrow..].starts_with("-->") {
            let start2 = skip_ws(line, arrow + 3);
            for end2 in ts_candidates(line, start2, vtt) {
                let rest = &line[end2..];
                if rest.is_empty()
                    || rest.chars().next().map(char::is_whitespace).unwrap_or(false)
                {
                    return Some((
                        line[..end1].to_string(),
                        line[start2..end2].to_string(),
                    ));
                }
            }
        }
    }
    None
}

/// One ASS timestamp match at `pos`: (end, hours, minutes, seconds,
/// fraction value, fraction digits), in regex preference order.
fn ass_ts_candidates(s: &str, pos: usize) -> Vec<(usize, i64, i64, i64, i64, usize)> {
    let b = s.as_bytes();
    let mut out = Vec::new();
    let Some(h_end) = hours_end(b, pos) else {
        return out;
    };
    let hours = digits_i64(&s[pos..h_end]);
    for m_end in field_ends(b, h_end + 1, |c| c == b':') {
        let minutes = digits_i64(&s[h_end + 1..m_end]);
        for s_end in field_ends(b, m_end + 1, |c| c == b'.') {
            let seconds = digits_i64(&s[m_end + 1..s_end]);
            for f_end in fraction_ends(b, s_end + 1, 2) {
                let fraction = digits_i64(&s[s_end + 1..f_end]);
                out.push((f_end, hours, minutes, seconds, fraction, f_end - s_end - 1));
            }
        }
    }
    out
}

/// The Blood QA `ass_dialogue_timing`: the first `(TS),(TS),` match in
/// the line, converted to milliseconds; `None` when there is no match or
/// a component is out of range (the Blood post-match validation).
pub fn ass_dialogue_timing(line: &str) -> Option<(i64, i64)> {
    let b = line.as_bytes();
    for start in 0..b.len() {
        if !b[start].is_ascii_digit() {
            continue;
        }
        for (end1, h1, m1, s1, f1, fl1) in ass_ts_candidates(line, start) {
            if end1 >= b.len() || b[end1] != b',' {
                continue;
            }
            for (end2, h2, m2, s2, f2, fl2) in ass_ts_candidates(line, end1 + 1) {
                if end2 >= b.len() || b[end2] != b',' {
                    continue;
                }
                if m1 > 59 || s1 > 59 || m2 > 59 || s2 > 59 {
                    return None;
                }
                let cs1 = if fl1 == 1 { f1 * 10 } else { f1 };
                let cs2 = if fl2 == 1 { f2 * 10 } else { f2 };
                let start_ms = (h1 * 3600 + m1 * 60 + s1) * 1000 + cs1 * 10;
                let end_ms = (h2 * 3600 + m2 * 60 + s2) * 1000 + cs2 * 10;
                return Some((start_ms, end_ms));
            }
        }
    }
    None
}
