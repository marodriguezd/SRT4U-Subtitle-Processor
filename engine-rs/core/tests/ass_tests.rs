//! Ported from `engine/core/ass_tests.blood`.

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
