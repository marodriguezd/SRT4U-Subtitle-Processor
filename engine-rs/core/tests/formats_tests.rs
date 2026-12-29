//! Ported from `engine/core/formats_tests.blood`.
//! Fixture parity against the real Python SubtitleService outputs
//! (expected_python.json): parse, clean and re-format of the frozen
//! fixtures tests/fixtures/sample.srt and sample.vtt.

use srt4u_engine_core::cleaner::{clean, Cleaner};
use srt4u_engine_core::formats;
use srt4u_engine_core::model::Cue;

fn cue(index: u64, start_ms: i64, end_ms: i64, text: &str) -> Cue {
    Cue::new(index, start_ms, end_ms, text)
}

fn cue_extra(index: u64, start_ms: i64, end_ms: i64, text: &str, extra: &str) -> Cue {
    let mut c = cue(index, start_ms, end_ms, text);
    c.extra = extra.to_string();
    c
}

fn cue_style(index: u64, start_ms: i64, end_ms: i64, text: &str, style: &str) -> Cue {
    let mut c = cue(index, start_ms, end_ms, text);
    c.style = style.to_string();
    c
}

#[test]
fn formats_sample_srt_parity() {
    let timing = formats::Timing::new();
    let content = "1\n00:00:01,200 --> 00:00:04,500\nSubtitled by AnimeFansubPro\nhttps://t.me/fansub_official\n\n2\n00:00:05,100 --> 00:00:08,300\n<i>Good morning, detective.</i>\nDid you inspect the crime scene?\n\n3\n00:00:09,000 --> 00:00:11,500\n♪ Suspenseful dramatic music ♪\n\n4\n00:00:12,400 --> 00:00:15,800\nYes, we found fingerprints on the window.\nVisit us at www.subtitlesfree.org for more.\n\n5\n00:00:16,200 --> 00:00:19,000\n<b>We need to hurry</b> before it starts raining.\n";
    let (items, _) = formats::parse_srt(&timing, content);
    assert_eq!(items.len(), 5);
    assert_eq!(
        items[0],
        cue(1, 1200, 4500, "Subtitled by AnimeFansubPro\nhttps://t.me/fansub_official")
    );
    assert_eq!(
        items[1],
        cue(2, 5100, 8300, "<i>Good morning, detective.</i>\nDid you inspect the crime scene?")
    );
    assert_eq!(
        items[2],
        cue(3, 9000, 11500, "♪ Suspenseful dramatic music ♪")
    );
    assert_eq!(
        items[3],
        cue(4, 12400, 15800, "Yes, we found fingerprints on the window.\nVisit us at www.subtitlesfree.org for more.")
    );
    assert_eq!(
        items[4],
        cue(5, 16200, 19000, "<b>We need to hurry</b> before it starts raining.")
    );
    let cleaner = Cleaner::new();
    let (cleaned, total, deleted) = clean(&cleaner, &items);
    assert_eq!(total, 8);
    assert_eq!(deleted, 4);
    assert_eq!(cleaned.len(), 3);
    assert_eq!(
        cleaned[0],
        cue(1, 5100, 8300, "<i>Good morning, detective.</i>\nDid you inspect the crime scene?")
    );
    assert_eq!(
        cleaned[1],
        cue(2, 12400, 15800, "Yes, we found fingerprints on the window.")
    );
    assert_eq!(
        cleaned[2],
        cue(3, 16200, 19000, "<b>We need to hurry</b> before it starts raining.")
    );
    assert_eq!(
        formats::format_srt(&cleaned),
        "1\n00:00:05,100 --> 00:00:08,300\n<i>Good morning, detective.</i>\nDid you inspect the crime scene?\n\n2\n00:00:12,400 --> 00:00:15,800\nYes, we found fingerprints on the window.\n\n3\n00:00:16,200 --> 00:00:19,000\n<b>We need to hurry</b> before it starts raining.\n"
    );
}

#[test]
fn formats_sample_vtt_parity() {
    let timing = formats::Timing::new();
    let content = "WEBVTT - Sample File for SRT4U Tests\n\nNOTE\nThis is a test file for SRT4U processor\n\n1\n00:00:02.100 --> 00:00:05.300 line:80%\nWelcome to the conference.\nDownloaded from YTS.MX official releases\n\n2\n00:00:06.000 --> 00:00:09.250\nToday we are going to talk about artificial intelligence.\n\n3\n00:00:10.500 --> 00:00:13.800\nJoin our Telegram group: https://t.me/tech_news\nThe future of machine learning is here.\n\n4\n00:00:15.000 --> 00:00:18.400\nAre there any questions from the audience?\n";
    let (items, _) = formats::parse_vtt(&timing, content);
    assert_eq!(items.len(), 4);
    assert_eq!(
        items[0],
        cue_extra(1, 2100, 5300, "Welcome to the conference.\nDownloaded from YTS.MX official releases", "line:80%")
    );
    assert_eq!(
        items[1],
        cue(2, 6000, 9250, "Today we are going to talk about artificial intelligence.")
    );
    assert_eq!(
        items[2],
        cue(3, 10500, 13800, "Join our Telegram group: https://t.me/tech_news\nThe future of machine learning is here.")
    );
    assert_eq!(
        items[3],
        cue(4, 15000, 18400, "Are there any questions from the audience?")
    );
    let cleaner = Cleaner::new();
    let (cleaned, total, deleted) = clean(&cleaner, &items);
    assert_eq!(total, 6);
    assert_eq!(deleted, 2);
    assert_eq!(cleaned.len(), 4);
    assert_eq!(
        cleaned[0],
        cue_extra(1, 2100, 5300, "Welcome to the conference.", "line:80%")
    );
    assert_eq!(
        cleaned[1],
        cue(2, 6000, 9250, "Today we are going to talk about artificial intelligence.")
    );
    assert_eq!(
        cleaned[2],
        cue(3, 10500, 13800, "The future of machine learning is here.")
    );
    assert_eq!(
        cleaned[3],
        cue(4, 15000, 18400, "Are there any questions from the audience?")
    );
    assert_eq!(
        formats::format_vtt(&cleaned),
        "WEBVTT\n\n1\n00:00:02.100 --> 00:00:05.300 line:80%\nWelcome to the conference.\n\n2\n00:00:06.000 --> 00:00:09.250\nToday we are going to talk about artificial intelligence.\n\n3\n00:00:10.500 --> 00:00:13.800\nThe future of machine learning is here.\n\n4\n00:00:15.000 --> 00:00:18.400\nAre there any questions from the audience?\n"
    );
}

#[test]
fn formats_sample_ass_parity() {
    let timing = formats::Timing::new();
    let content = "[Script Info]\nTitle: Test ASS Subtitle\nScriptType: v4.00+\nWrapStyle: 0\nPlayResX: 1920\nPlayResY: 1080\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: Default,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,2,2,20,20,20,1\nStyle: TopStyle,Arial,42,&H0000FFFF,&H000000FF,&H00000000,&H80000000,0,-1,0,0,100,100,0,0,1,2,2,8,20,20,20,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:01.00,0:00:03.50,Default,,0,0,0,,Subtítulos sincronizados por FansubZone - https://t.me/fansub\nDialogue: 0,0:00:04.20,0:00:07.80,Default,,0,0,0,,Look at the mountains in the distance!\\NThey are completely covered in snow.\nDialogue: 0,0:00:08.50,0:00:11.20,TopStyle,,0,0,0,,{\\an8}We should reach the camp before sunset.\nDialogue: 0,0:00:12.00,0:00:14.30,Default,,0,0,0,,Check your equipment one last time.\n";
    let (items, _, styles) = formats::parse_ass(&timing, content);
    assert_eq!(items.len(), 4);
    assert_eq!(
        items[0],
        cue(1, 1000, 3500, "Subtítulos sincronizados por FansubZone - https://t.me/fansub")
    );
    assert_eq!(
        items[1],
        cue(2, 4200, 7800, "Look at the mountains in the distance!\nThey are completely covered in snow.")
    );
    assert_eq!(
        items[2],
        cue_style(3, 8500, 11200, "{\\an8}We should reach the camp before sunset.", "TopStyle")
    );
    assert_eq!(
        items[3],
        cue(4, 12000, 14300, "Check your equipment one last time.")
    );
    assert_eq!(
        styles.get("Default").map(String::as_str),
        Some("Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,2,2,20,20,20,1")
    );
    assert_eq!(
        styles.get("TopStyle").map(String::as_str),
        Some("Arial,42,&H0000FFFF,&H000000FF,&H00000000,&H80000000,0,-1,0,0,100,100,0,0,1,2,2,8,20,20,20,1")
    );
    let cleaner = Cleaner::new();
    let (cleaned, total, deleted) = clean(&cleaner, &items);
    assert_eq!(total, 5);
    assert_eq!(deleted, 1);
    assert_eq!(cleaned.len(), 3);
    assert_eq!(
        cleaned[0],
        cue(1, 4200, 7800, "Look at the mountains in the distance!\nThey are completely covered in snow.")
    );
    assert_eq!(
        cleaned[1],
        cue_style(2, 8500, 11200, "{\\an8}We should reach the camp before sunset.", "TopStyle")
    );
    assert_eq!(
        cleaned[2],
        cue(3, 12000, 14300, "Check your equipment one last time.")
    );
    assert_eq!(
        formats::format_ass(&cleaned, &styles),
        "[Script Info]\nTitle: SRT4U Exported Subtitles\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\nYCbCr Matrix: TV.601\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: Default,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,2,2,20,20,20,1\nStyle: TopStyle,Arial,42,&H0000FFFF,&H000000FF,&H00000000,&H80000000,0,-1,0,0,100,100,0,0,1,2,2,8,20,20,20,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:04.20,0:00:07.80,Default,,0,0,0,,Look at the mountains in the distance!\\NThey are completely covered in snow.\nDialogue: 0,0:00:08.50,0:00:11.20,TopStyle,,0,0,0,,\\{\\an8\\}We should reach the camp before sunset.\nDialogue: 0,0:00:12.00,0:00:14.30,Default,,0,0,0,,Check your equipment one last time.\n"
    );
}

#[test]
fn formats_sample_txt_parity() {
    let content = "Hello and welcome to the show.\nToday we have a very special guest.\nPlease give a warm round of applause!\nThank you all for being here tonight.\n";
    let items = formats::parse_txt(content);
    assert_eq!(items.len(), 4);
    assert_eq!(items[0], cue(1, 0, 2000, "Hello and welcome to the show."));
    assert_eq!(items[1], cue(2, 2500, 4600, "Today we have a very special guest."));
    assert_eq!(items[2], cue(3, 5100, 7320, "Please give a warm round of applause!"));
    assert_eq!(items[3], cue(4, 7820, 10040, "Thank you all for being here tonight."));
    let cleaner = Cleaner::new();
    let (cleaned, total, deleted) = clean(&cleaner, &items);
    assert_eq!(total, 4);
    assert_eq!(deleted, 0);
    assert_eq!(cleaned.len(), 4);
    assert_eq!(cleaned[0], cue(1, 0, 2000, "Hello and welcome to the show."));
    assert_eq!(cleaned[1], cue(2, 2500, 4600, "Today we have a very special guest."));
    assert_eq!(cleaned[2], cue(3, 5100, 7320, "Please give a warm round of applause!"));
    assert_eq!(cleaned[3], cue(4, 7820, 10040, "Thank you all for being here tonight."));
    assert_eq!(
        formats::format_txt(&cleaned),
        "Hello and welcome to the show.\nToday we have a very special guest.\nPlease give a warm round of applause!\nThank you all for being here tonight.\n"
    );
}

#[test]
fn formats_ass_parse_unescapes_braces() {
    let timing = formats::Timing::new();
    let content = "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,A literal \\{brace\\} here\nDialogue: 0,0:00:04.00,0:00:06.00,Default,,0,0,0,,Backslash then brace \\\\{ here\n";
    let (items, issues, _) = formats::parse_ass(&timing, content);
    assert_eq!(issues, 0);
    assert_eq!(items.len(), 2);
    assert_eq!(items[0], cue(1, 1000, 3000, "A literal {brace} here"));
    assert_eq!(items[1], cue(2, 4000, 6000, "Backslash then brace \\{ here"));
}
