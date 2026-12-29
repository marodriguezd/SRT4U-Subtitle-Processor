//! Restricted flat-JSON reader for the engine job contract (v1), ported
//! from the Blood `job.spec`. The contract is one object with string and
//! boolean values only; anything else is rejected.

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Spec {
    pub input_path: String,
    pub input_format: String,
    pub clean: bool,
    pub target_format: String,
    pub qa: bool,
    pub analytics: bool,
    pub output_path: String,
    pub report_path: String,
}

fn is_space(b: u8) -> bool {
    b == 32 || b == 9 || b == 10 || b == 13
}

fn skip_spaces(text: &[u8], i: usize) -> usize {
    let mut pos = i;
    while pos < text.len() && is_space(text[pos]) {
        pos += 1;
    }
    pos
}

// Reads a JSON string starting at the opening quote; returns the
// decoded bytes and the position just past the closing quote, or
// (None, i) when the text at i is not a well-formed string.
fn read_string(text: &[u8], i: usize) -> (Option<Vec<u8>>, usize) {
    if i >= text.len() || text[i] != 34 {
        return (None, i);
    }
    let mut out: Vec<u8> = Vec::new();
    let mut pos = i + 1;
    while pos < text.len() {
        let b = text[pos];
        if b == 34 {
            return (Some(out), pos + 1);
        }
        if b == 92 {
            if pos + 1 >= text.len() {
                return (None, pos);
            }
            let esc = text[pos + 1];
            match esc {
                110 => out.push(b'\n'),
                116 => out.push(b'\t'),
                114 => out.push(b'\r'),
                // Covers \", \\, \/ and any other escaped byte literally.
                _ => out.push(esc),
            }
            pos += 2;
        } else {
            out.push(b);
            pos += 1;
        }
    }
    (None, pos)
}

fn starts_with(text: &[u8], pos: usize, word: &[u8]) -> bool {
    pos + word.len() <= text.len() && &text[pos..pos + word.len()] == word
}

fn bytes_to_string(bytes: Vec<u8>) -> String {
    String::from_utf8(bytes)
        .unwrap_or_else(|e| String::from_utf8_lossy(e.as_bytes()).into_owned())
}

/// Parses a v1 job spec; returns None on any malformed input.
pub fn parse_spec(text: &str) -> Option<Spec> {
    let text = text.as_bytes();
    let mut spec = Spec::default();
    let i = skip_spaces(text, 0);
    if i >= text.len() || text[i] != 123 {
        return None;
    }
    let mut pos = i + 1;
    loop {
        pos = skip_spaces(text, pos);
        if pos < text.len() && text[pos] == 125 {
            return Some(spec);
        }
        let (key_opt, after_key) = read_string(text, pos);
        let key = bytes_to_string(key_opt?);
        pos = skip_spaces(text, after_key);
        if pos >= text.len() || text[pos] != 58 {
            return None;
        }
        pos = skip_spaces(text, pos + 1);
        if pos < text.len() && text[pos] == 34 {
            let (value_opt, after_value) = read_string(text, pos);
            let value = bytes_to_string(value_opt?);
            match key.as_str() {
                "input_path" => spec.input_path = value,
                "input_format" => spec.input_format = value,
                "target_format" => spec.target_format = value,
                "output_path" => spec.output_path = value,
                "report_path" => spec.report_path = value,
                _ => {}
            }
            pos = after_value;
        } else if starts_with(text, pos, b"true") {
            match key.as_str() {
                "clean" => spec.clean = true,
                "qa" => spec.qa = true,
                "analytics" => spec.analytics = true,
                _ => {}
            }
            pos += 4;
        } else if starts_with(text, pos, b"false") {
            pos += 5;
        } else {
            return None;
        }
        pos = skip_spaces(text, pos);
        if pos < text.len() && text[pos] == 44 {
            pos += 1;
        } else if pos < text.len() && text[pos] == 125 {
            return Some(spec);
        } else {
            return None;
        }
    }
}
