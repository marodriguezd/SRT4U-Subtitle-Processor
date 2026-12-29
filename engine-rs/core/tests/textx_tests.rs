//! Ported from `engine/core/textx_tests.blood`.

use srt4u_engine_core::textx::*;

#[test]
fn textx_helpers() {
    assert_eq!(char_len("♪ música"), 8);
    assert_eq!(char_len(""), 0);
    assert_eq!(casefold("STRASSE ß"), "strasse ss");
    assert_eq!(casefold("ÁRBOL"), "árbol");
    assert_eq!(lower("ÁRBOL"), "árbol");
    assert_eq!(collapse_whitespace("  a  b\tc\nd "), "a b c d");
    assert_eq!(words("uno  dos").len(), 2);
}
