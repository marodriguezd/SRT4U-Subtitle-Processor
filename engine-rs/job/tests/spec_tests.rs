//! Ported from `engine/job/spec_tests.blood`.
//! Tests for the v1 job-spec reader: the full contract, defaults,
//! escapes, and rejection of anything outside the flat dialect.

use srt4u_engine_job::spec::{parse_spec, Spec};

fn must(text: &str) -> Spec {
    parse_spec(text).unwrap_or(Spec {
        input_path: "<none>".to_string(),
        ..Default::default()
    })
}

fn rejected(text: &str) -> bool {
    parse_spec(text).is_none()
}

#[test]
fn full_spec_parses() {
    let s = must("{\"input_path\": \"in.srt\", \"input_format\": \"srt\", \"clean\": true, \"target_format\": \"vtt\", \"qa\": true, \"analytics\": false, \"output_path\": \"out.vtt\", \"report_path\": \"rep.json\"}");
    assert_eq!(s.input_path, "in.srt");
    assert_eq!(s.input_format, "srt");
    assert!(s.clean);
    assert_eq!(s.target_format, "vtt");
    assert!(s.qa);
    assert!(!s.analytics);
    assert_eq!(s.output_path, "out.vtt");
    assert_eq!(s.report_path, "rep.json");
}

#[test]
fn missing_keys_default() {
    let s = must("{\"input_path\": \"a.srt\"}");
    assert_eq!(s.input_path, "a.srt");
    assert!(!s.clean);
    assert_eq!(s.target_format, "");
    assert!(!s.qa);
}

#[test]
fn empty_object_parses() {
    assert_eq!(must("{}").input_path, "");
    assert_eq!(must("  {  }  ").input_path, "");
}

#[test]
fn escaped_characters_decode() {
    let s = must("{\"input_path\": \"C:\\\\tmp\\\\a\\nb.srt\"}");
    assert_eq!(s.input_path, "C:\\tmp\\a\nb.srt");
}

#[test]
fn malformed_specs_are_rejected() {
    assert!(rejected(""));
    assert!(rejected("[]"));
    assert!(rejected("{\"a\": 1}"));
    assert!(rejected("{\"a\": {}}"));
    assert!(rejected("{\"a\" \"b\"}"));
    assert!(rejected("{\"a\": \"b\""));
    assert!(rejected("{\"a\": tru}"));
}
