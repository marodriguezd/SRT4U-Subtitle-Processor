//! Ported from `engine/core/ass_tests.blood`.

use std::collections::HashMap;

use srt4u_engine_core::ass::*;

#[test]
fn ass_to_ass_text() {
    assert_eq!(to_ass_text("Hola"), "Hola");
    assert_eq!(to_ass_text("<i>Good morning</i>"), "{\\i1}Good morning{\\i0}");
    assert_eq!(to_ass_text("a{b}c"), "a\\{b\\}c");
    assert_eq!(to_ass_text("uno\ndos"), "uno\\Ndos");
    assert_eq!(
        to_ass_text("<b>x</b> y <u>z</u>"),
        "{\\b1}x{\\b0} y {\\u1}z{\\u0}"
    );
}

#[test]
fn ass_safe_style_name() {
    assert!(is_safe_style_name("Default"));
    assert!(!is_safe_style_name("Con,coma"));
    assert!(!is_safe_style_name(""));
}

#[test]
fn ass_style_remap_duplicated_field_keeps_last_value() {
    let content = "[V4+ Styles]\nFormat: Name, Fontname, Fontname, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: Dup,First,Second,33,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,2,10,10,10,1\n";
    let definitions = parse_style_definitions(content);
    assert_eq!(
        definitions.get("Dup").map(String::as_str),
        Some("Second,20,33,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,2,10,10,10")
    );
}

#[test]
fn ass_document_without_events_ends_with_a_blank_line() {
    let doc = build_ass_document(&[], &HashMap::new(), "SRT4U Exported Subtitles", &[]);
    assert_eq!(
        doc,
        "[Script Info]\nTitle: SRT4U Exported Subtitles\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\nYCbCr Matrix: TV.601\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,2,10,10,10,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n\n"
    );
}
