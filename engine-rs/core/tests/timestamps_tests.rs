//! Ported from `engine/core/timestamps_tests.blood`.

use srt4u_engine_core::timestamps::*;

#[test]
fn parse_to_ms_valid() {
    assert_eq!(parse_to_ms("00:00:01,500"), Ok(1500));
    assert_eq!(parse_to_ms("01:02:03.250"), Ok(3723250));
    assert_eq!(parse_to_ms("02:03.5"), Ok(123500));
    assert_eq!(parse_to_ms("00:00:12."), Ok(12000));
    assert_eq!(parse_to_ms("100:00:00,000"), Ok(360000000));
    assert_eq!(parse_to_ms(" 00:00:02,000 "), Ok(2000));
}

#[test]
fn parse_to_ms_rejects() {
    let bad = [
        "",
        "abc",
        "00:61:00.000",
        "00:00:61.000",
        "00:00:01,2345",
        "1:2:3:4",
        "00:00:0a.000",
    ];
    for text in bad {
        assert!(parse_to_ms(text).is_err(), "expected rejection: {text:?}");
    }
}

#[test]
fn srt_to_ms_cases() {
    assert_eq!(srt_to_ms("00:00:01,500"), Some(1500));
    assert_eq!(srt_to_ms("00:00:01"), Some(1000));
    assert_eq!(srt_to_ms("00:00:01.5"), Some(1500));
    assert_eq!(srt_to_ms("00:00:61,000"), None);
    assert_eq!(srt_to_ms("00:00:01,2345"), None);
    assert_eq!(srt_to_ms("garbage"), None);
}

#[test]
fn vtt_to_ms_cases() {
    assert_eq!(vtt_to_ms("00:01.500"), Some(1500));
    assert_eq!(vtt_to_ms("00:00:01.500"), Some(1500));
    assert_eq!(vtt_to_ms("1:02:03.250"), Some(3723250));
    assert_eq!(vtt_to_ms("00:01"), None);
    assert_eq!(vtt_to_ms("00:00:01,500"), None);
}

#[test]
fn ass_to_ms_cases() {
    assert_eq!(ass_to_ms("0:00:01.50"), Some(1500));
    assert_eq!(ass_to_ms("0:00:01.5"), Some(1500));
    assert_eq!(ass_to_ms("0:00:01.05"), Some(1050));
    assert_eq!(ass_to_ms("0:00:01.500"), None);
    assert_eq!(ass_to_ms("0:00:01"), None);
}

#[test]
fn formatters() {
    assert_eq!(ms_to_srt(1500), "00:00:01,500");
    assert_eq!(ms_to_srt(360000000), "100:00:00,000");
    assert_eq!(ms_to_srt(-5), "00:00:00,000");
    assert_eq!(ms_to_vtt(1500), "00:00:01.500");
    assert_eq!(ms_to_ass(999), "0:00:01.00");
    assert_eq!(ms_to_ass(59999), "0:01:00.00");
    assert_eq!(ms_to_ass(1500), "0:00:01.50");
    assert_eq!(ms_to_ass(0), "0:00:00.00");
}
