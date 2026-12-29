//! Text helpers mirroring the Blood `core.textx` contract: Python string
//! behaviour over the Latin scripts SRT4U sees.

/// Number of Unicode code points (Python `len` on a string).
pub fn char_len(s: &str) -> u64 {
    s.chars().count() as u64
}

fn fold(s: &str, expand_sz: bool) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        let cp = c as u32;
        if c.is_ascii_uppercase() || ((0xC0..=0xDE).contains(&cp) && cp != 0xD7) {
            out.push(char::from_u32(cp + 32).unwrap_or(c));
        } else if expand_sz && cp == 0xDF {
            out.push_str("ss");
        } else {
            out.push(c);
        }
    }
    out
}

/// Case folding with the Blood coverage: ASCII and Latin-1 capitals fold,
/// and ß expands like Python's `casefold`.
pub fn casefold(s: &str) -> String {
    fold(s, true)
}

/// Lowercase with the same coverage as `casefold` but ß kept (Python `lower`).
pub fn lower(s: &str) -> String {
    fold(s, false)
}

fn is_collapse_ws(c: char) -> bool {
    matches!(
        c,
        ' ' | '\t' | '\n' | '\r' | '\u{0B}' | '\u{0C}' | '\u{85}' | '\u{A0}'
    )
}

/// Split on runs of whitespace and rejoin with single spaces (Python
/// `" ".join(text.split())` with the Blood whitespace set).
pub fn collapse_whitespace(s: &str) -> String {
    let mut parts: Vec<&str> = Vec::new();
    let mut start: Option<usize> = None;
    for (i, c) in s.char_indices() {
        if is_collapse_ws(c) {
            if let Some(b) = start.take() {
                parts.push(&s[b..i]);
            }
        } else if start.is_none() {
            start = Some(i);
        }
    }
    if let Some(b) = start {
        parts.push(&s[b..]);
    }
    parts.join(" ")
}

/// Split into whitespace-separated words (Python `text.split()`).
pub fn words(s: &str) -> Vec<String> {
    let collapsed = collapse_whitespace(s);
    if collapsed.is_empty() {
        Vec::new()
    } else {
        collapsed.split(' ').map(str::to_string).collect()
    }
}
