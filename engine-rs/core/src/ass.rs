//! ASS style definitions and document assembly, ported from the Blood
//! `core.ass`: styles are recovered in canonical field order and a full
//! document is rebuilt around the events.

use std::collections::HashMap;

use crate::textx;
use crate::timestamps;

pub const STYLE_FORMAT: &str = "Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding";
pub const FALLBACK_STYLE_BODY: &str = "Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,2,10,10,10,1";
pub const DEFAULT_STYLE_NAME: &str = "Default";

/// Render one cue text as an ASS event body (the canonical transformation).
pub fn to_ass_text(text: &str) -> String {
    let rendered = text.replace('{', "\\{").replace('}', "\\}");
    let tagged = rendered
        .replace("<i>", "{\\i1}")
        .replace("</i>", "{\\i0}")
        .replace("<b>", "{\\b1}")
        .replace("</b>", "{\\b0}")
        .replace("<u>", "{\\u1}")
        .replace("</u>", "{\\u0}");
    tagged
        .replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\n', "\\N")
}

/// A style name must be usable as a bare field inside a Dialogue line.
pub fn is_safe_style_name(name: &str) -> bool {
    !name.is_empty() && !name.contains(',') && !name.contains('\n') && !name.contains('\r')
}

fn canonical_fields() -> Vec<String> {
    STYLE_FORMAT.split(',').map(|f| f.trim().to_string()).collect()
}

fn lowered_all(fields: &[String]) -> Vec<String> {
    fields.iter().map(|f| textx::lower(f)).collect()
}

fn remap_style_body(body: &str, source_fields: &[String]) -> String {
    let canonical = canonical_fields();
    if lowered_all(source_fields) == lowered_all(&canonical) {
        return body.to_string();
    }
    let fallback_values: Vec<&str> = FALLBACK_STYLE_BODY.split(',').collect();
    let body_values: Vec<&str> = body.split(',').collect();
    let mut out: Vec<String> = Vec::new();
    let mut ci = 1usize;
    while ci < canonical.len() {
        let wanted = textx::lower(&canonical[ci]);
        let mut value = String::new();
        let mut found = false;
        // No break on a match: a duplicated field name resolves to its
        // last value, like the dict the Python legacy builds.
        let mut si = 1usize;
        while si < source_fields.len() {
            if textx::lower(source_fields[si].trim()) == wanted {
                if si - 1 < body_values.len() {
                    value = body_values[si - 1].trim().to_string();
                    found = true;
                }
            }
            si += 1;
        }
        if !found && ci - 1 < fallback_values.len() {
            value = fallback_values[ci - 1].trim().to_string();
        }
        out.push(value);
        ci += 1;
    }
    out.join(",")
}

/// Recover {style name: definition body} from an ASS/SSA document, in the
/// canonical field order regardless of the source's own `Format:` line.
pub fn parse_style_definitions(content: &str) -> HashMap<String, String> {
    let mut definitions: HashMap<String, String> = HashMap::new();
    let mut in_styles = false;
    let mut source_fields = canonical_fields();
    for raw_line in content.lines() {
        let line = raw_line.trim();
        if line.is_empty() {
            continue;
        }
        if line.starts_with('[') {
            let lowered = textx::lower(line);
            in_styles =
                lowered == "[v4+ styles]" || lowered == "[v4 styles]" || lowered == "[styles]";
            source_fields = canonical_fields();
            continue;
        }
        if !in_styles {
            continue;
        }
        let Some(colon) = line.find(':') else { continue };
        let key = textx::lower(line[..colon].trim());
        let value = line[colon + 1..].trim();
        if key == "format" {
            let fields: Vec<String> = value.split(',').map(|f| f.trim().to_string()).collect();
            if !fields.is_empty() && textx::lower(&fields[0]) == "name" {
                source_fields = fields;
            }
            continue;
        }
        if key != "style" && key != "styleext" {
            continue;
        }
        let Some(comma) = value.find(',') else { continue };
        let name = value[..comma].trim();
        let body = &value[comma + 1..];
        if !is_safe_style_name(name) || body.trim().is_empty() {
            continue;
        }
        definitions.insert(
            name.to_string(),
            remap_style_body(body.trim(), &source_fields),
        );
    }
    definitions
}

/// Return definitions for every referenced style, never omitting one.
pub fn collect_style_definitions(
    styles: &[String],
    known: &HashMap<String, String>,
) -> HashMap<String, String> {
    let mut resolved: HashMap<String, String> = HashMap::new();
    for raw_name in styles {
        let name = if raw_name.is_empty() {
            DEFAULT_STYLE_NAME
        } else {
            raw_name.as_str()
        };
        let safe = if is_safe_style_name(name) {
            name
        } else {
            DEFAULT_STYLE_NAME
        };
        if resolved.contains_key(safe) {
            continue;
        }
        let body = known.get(safe).map(String::as_str).unwrap_or("");
        resolved.insert(
            safe.to_string(),
            if body.is_empty() {
                FALLBACK_STYLE_BODY.to_string()
            } else {
                body.to_string()
            },
        );
    }
    if !resolved.contains_key(DEFAULT_STYLE_NAME) {
        resolved.insert(
            DEFAULT_STYLE_NAME.to_string(),
            FALLBACK_STYLE_BODY.to_string(),
        );
    }
    resolved
}

/// Assemble a complete ASS document from (start_ms, end_ms, body) events.
pub fn build_ass_document(
    events: &[(i64, i64, String)],
    style_definitions: &HashMap<String, String>,
    title: &str,
    event_styles: &[String],
) -> String {
    let mut definitions: HashMap<String, String> = HashMap::new();
    for (name, body) in style_definitions {
        if is_safe_style_name(name) && !body.trim().is_empty() {
            definitions.insert(name.clone(), body.trim().to_string());
        }
    }
    if !definitions.contains_key(DEFAULT_STYLE_NAME) {
        definitions.insert(
            DEFAULT_STYLE_NAME.to_string(),
            FALLBACK_STYLE_BODY.to_string(),
        );
    }
    let mut styles: Vec<String> = Vec::new();
    for raw_name in event_styles {
        let name = if raw_name.is_empty() {
            DEFAULT_STYLE_NAME
        } else {
            raw_name.as_str()
        };
        let safe = if !is_safe_style_name(name) || !definitions.contains_key(name) {
            DEFAULT_STYLE_NAME
        } else {
            name
        };
        styles.push(safe.to_string());
    }
    while styles.len() < events.len() {
        styles.push(DEFAULT_STYLE_NAME.to_string());
    }
    let mut names: Vec<&String> = definitions.keys().collect();
    names.sort();
    let style_lines: Vec<String> = names
        .iter()
        .map(|name| format!("Style: {},{}", name, definitions[*name]))
        .collect();
    let mut out = format!(
        "[Script Info]\nTitle: {title}\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\nYCbCr Matrix: TV.601\n\n[V4+ Styles]\nFormat: {STYLE_FORMAT}\n{}\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n",
        style_lines.join("\n")
    );
    for (i, (start_ms, end_ms, body)) in events.iter().enumerate() {
        let style = styles.get(i).map(String::as_str).unwrap_or(DEFAULT_STYLE_NAME);
        out.push_str(&format!(
            "Dialogue: 0,{},{},{},,0,0,0,,{}\n",
            timestamps::ms_to_ass(*start_ms),
            timestamps::ms_to_ass(*end_ms),
            style,
            body
        ));
    }
    if events.is_empty() {
        // The Python builder joins event lines and appends "\n", so an
        // event-less document still ends with one blank line.
        out.push('\n');
    }
    out
}
