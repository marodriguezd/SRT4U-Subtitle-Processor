//! Timestamp grammar shared by the parsers and QA, ported from the Blood
//! `core.timestamps`: one strict clock grammar plus per-format variants.

/// A timestamp string that does not fit the shared clock grammar.
#[derive(Clone, Debug, PartialEq)]
pub struct BadTimestamp {
    pub text: String,
}

fn all_digits(s: &str) -> bool {
    !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit())
}

fn digits_value(s: &str) -> u64 {
    s.bytes().fold(0u64, |v, b| v * 10 + (b - b'0') as u64)
}

fn component(s: &str, max_len: usize, original: &str) -> Result<u64, BadTimestamp> {
    if !all_digits(s) || (max_len > 0 && s.len() > max_len) {
        return Err(BadTimestamp {
            text: original.to_string(),
        });
    }
    Ok(digits_value(s))
}

fn clock_to_ms(
    hours: u64,
    minutes: u64,
    seconds: u64,
    original: &str,
) -> Result<i64, BadTimestamp> {
    if minutes > 59 || seconds > 59 {
        return Err(BadTimestamp {
            text: original.to_string(),
        });
    }
    Ok(((hours * 3600 + minutes * 60 + seconds) * 1000) as i64)
}

fn fraction_ms(fraction: &str, original: &str) -> Result<i64, BadTimestamp> {
    if fraction.is_empty() {
        return Ok(0);
    }
    if fraction.len() > 3 || !all_digits(fraction) {
        return Err(BadTimestamp {
            text: original.to_string(),
        });
    }
    let padded = match fraction.len() {
        1 => format!("{fraction}00"),
        2 => format!("{fraction}0"),
        _ => fraction.to_string(),
    };
    Ok(digits_value(&padded) as i64)
}

/// The strict shared grammar: `HH:MM:SS,mmm` or `MM:SS.mmm`, erring on bad input.
pub fn parse_to_ms(text: &str) -> Result<i64, BadTimestamp> {
    let normalized = text.trim().replace(',', ".");
    if normalized.is_empty() {
        return Err(BadTimestamp {
            text: text.to_string(),
        });
    }
    let parts: Vec<&str> = normalized.split(':').collect();
    if parts.len() != 2 && parts.len() != 3 {
        return Err(BadTimestamp {
            text: text.to_string(),
        });
    }
    let (hours_raw, minutes_raw, seconds_raw) = if parts.len() == 3 {
        (parts[0], parts[1], parts[2])
    } else {
        ("0", parts[0], parts[1])
    };
    let hours = component(hours_raw, 0, text)?;
    let minutes = component(minutes_raw, 2, text)?;
    let (whole, fraction) = split_fraction(seconds_raw);
    let seconds = component(whole, 2, text)?;
    Ok(clock_to_ms(hours, minutes, seconds, text)? + fraction_ms(fraction, text)?)
}

/// Split `SS[.frac]` into whole seconds and fraction text.
fn split_fraction(seconds_raw: &str) -> (&str, &str) {
    match seconds_raw.find('.') {
        Some(dot) => (&seconds_raw[..dot], &seconds_raw[dot + 1..]),
        None => (seconds_raw, ""),
    }
}

fn fraction_extra(fraction: &str) -> u64 {
    match fraction.len() {
        1 => digits_value(fraction) * 100,
        2 => digits_value(fraction) * 10,
        _ => digits_value(fraction),
    }
}

/// SRT clock with optional fraction; `None` when invalid.
pub fn srt_to_ms(text: &str) -> Option<i64> {
    let trimmed = text.trim();
    let parts: Vec<&str> = trimmed.split(':').collect();
    if parts.len() != 3 {
        return None;
    }
    let (hours_raw, minutes_raw) = (parts[0], parts[1]);
    // The SRT separator may be "," or "."; normalise before splitting.
    let seconds_part = parts[2].replace(',', ".");
    let (whole, fraction) = split_fraction(&seconds_part);
    if !all_digits(hours_raw) || !all_digits(minutes_raw) || minutes_raw.len() > 2 {
        return None;
    }
    if !all_digits(whole) || whole.len() > 2 {
        return None;
    }
    if !fraction.is_empty() && (fraction.len() > 3 || !all_digits(fraction)) {
        return None;
    }
    let minutes = digits_value(minutes_raw);
    let seconds = digits_value(whole);
    if minutes > 59 || seconds > 59 {
        return None;
    }
    let base = (digits_value(hours_raw) * 3600 + minutes * 60 + seconds) * 1000;
    let extra = if fraction.is_empty() {
        0
    } else {
        fraction_extra(fraction)
    };
    Some((base + extra) as i64)
}

/// WebVTT clock with mandatory `.` fraction and optional hours; `None` when invalid.
pub fn vtt_to_ms(text: &str) -> Option<i64> {
    let trimmed = text.trim();
    let parts: Vec<&str> = trimmed.split(':').collect();
    if parts.len() != 2 && parts.len() != 3 {
        return None;
    }
    let (hours_raw, minutes_raw, seconds_part) = if parts.len() == 3 {
        (parts[0], parts[1], parts[2])
    } else {
        ("0", parts[0], parts[1])
    };
    let (whole, fraction) = split_fraction(seconds_part);
    if fraction.is_empty() {
        return None;
    }
    if !all_digits(hours_raw) || !all_digits(minutes_raw) || minutes_raw.len() > 2 {
        return None;
    }
    if !all_digits(whole) || whole.len() > 2 || fraction.len() > 3 || !all_digits(fraction) {
        return None;
    }
    let minutes = digits_value(minutes_raw);
    let seconds = digits_value(whole);
    if minutes > 59 || seconds > 59 {
        return None;
    }
    let base = (digits_value(hours_raw) * 3600 + minutes * 60 + seconds) * 1000;
    Some((base + fraction_extra(fraction)) as i64)
}

/// ASS clock `H:MM:SS.cc` (centiseconds, 1-2 digits); `None` when invalid.
pub fn ass_to_ms(text: &str) -> Option<i64> {
    let trimmed = text.trim();
    let parts: Vec<&str> = trimmed.split(':').collect();
    if parts.len() != 3 {
        return None;
    }
    let (hours_raw, minutes_raw) = (parts[0], parts[1]);
    let (whole, fraction) = split_fraction(parts[2]);
    if fraction.is_empty() || fraction.len() > 2 || !all_digits(fraction) {
        return None;
    }
    if !all_digits(hours_raw) || !all_digits(minutes_raw) || minutes_raw.len() > 2 {
        return None;
    }
    if !all_digits(whole) || whole.len() > 2 {
        return None;
    }
    let minutes = digits_value(minutes_raw);
    let seconds = digits_value(whole);
    if minutes > 59 || seconds > 59 {
        return None;
    }
    let base = (digits_value(hours_raw) * 3600 + minutes * 60 + seconds) * 1000;
    let cs = if fraction.len() == 1 {
        digits_value(fraction) * 10
    } else {
        digits_value(fraction)
    };
    Some((base + cs * 10) as i64)
}

fn clamp_ms(ms: i64) -> u64 {
    if ms < 0 {
        0
    } else {
        ms as u64
    }
}

/// Format milliseconds as an SRT clock `HH:MM:SS,mmm`.
pub fn ms_to_srt(ms: i64) -> String {
    let rest = clamp_ms(ms);
    format!(
        "{:02}:{:02}:{:02},{:03}",
        rest / 3_600_000,
        (rest % 3_600_000) / 60_000,
        (rest % 60_000) / 1000,
        rest % 1000
    )
}

/// Format milliseconds as a WebVTT clock `HH:MM:SS.mmm`.
pub fn ms_to_vtt(ms: i64) -> String {
    let rest = clamp_ms(ms);
    format!(
        "{:02}:{:02}:{:02}.{:03}",
        rest / 3_600_000,
        (rest % 3_600_000) / 60_000,
        (rest % 60_000) / 1000,
        rest % 1000
    )
}

/// Format milliseconds as an ASS clock `H:MM:SS.cc`, rounding to centiseconds.
pub fn ms_to_ass(ms: i64) -> String {
    let clamped = clamp_ms(ms);
    let total_cs = (clamped + 5) / 10;
    format!(
        "{}:{:02}:{:02}.{:02}",
        total_cs / 360_000,
        (total_cs / 6000) % 60,
        (total_cs / 100) % 60,
        total_cs % 100
    )
}
