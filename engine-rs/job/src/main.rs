//! The production engine entry point: one job per invocation.
//! Usage: srt4u-engine <job.json> — the job spec is the flat v1
//! contract parsed by `spec`; the engine reads the input file,
//! computes in a single process (block cleaning with the
//! hand-written matchers), writes the output file and a JSON report.
//! Exit codes: 0 ok, 2 bad job spec, 1 runtime failure.

use std::collections::HashMap;
use std::io::Write;
use std::time::Instant;

use srt4u_engine_core::analytics;
use srt4u_engine_core::formats;
use srt4u_engine_core::handmatch;
use srt4u_engine_core::model::Cue;
use srt4u_engine_core::qa;
use srt4u_engine_job::spec::{parse_spec, Spec};

fn out_line(s: &str) {
    let mut stdout = std::io::stdout().lock();
    let _ = stdout.write_all(s.as_bytes());
}

fn json_escape(s: &str) -> String {
    // Byte-wise, like the Blood job: bytes >= 128 pass through untouched.
    let mut out: Vec<u8> = Vec::with_capacity(s.len());
    for &b in s.as_bytes() {
        match b {
            34 => out.extend_from_slice(b"\\\""),
            92 => out.extend_from_slice(b"\\\\"),
            10 => out.extend_from_slice(b"\\n"),
            13 => out.extend_from_slice(b"\\r"),
            9 => out.extend_from_slice(b"\\t"),
            // Other control bytes become a plain space, as in the Blood job.
            0..=31 => out.push(b' '),
            _ => out.push(b),
        }
    }
    String::from_utf8(out).unwrap_or_default()
}

fn clean_block(block: &[Cue]) -> (Vec<Cue>, u64, u64) {
    let mut kept: Vec<Cue> = Vec::new();
    let mut total: u64 = 0;
    let mut deleted: u64 = 0;
    for item in block {
        let (cue, t, d) = handmatch::clean_one_hand(item);
        total += t;
        deleted += d;
        if let Some(c) = cue {
            kept.push(c);
        }
    }
    (kept, total, deleted)
}

fn line_count(items: &[Cue]) -> u64 {
    let mut total: u64 = 0;
    for item in items {
        let lines: u64 = 1 + item.text.bytes().filter(|&b| b == 10).count() as u64;
        total += lines;
    }
    total
}

fn findings_json(report: &qa::Report) -> String {
    // Parts joined once at the end: repeated concatenation of a
    // growing string is quadratic and dominated the whole job.
    let mut parts: Vec<String> = Vec::new();
    for f in &report.findings {
        let idx = match f.subtitle_index {
            Some(v) => v.to_string(),
            None => "null".to_string(),
        };
        parts.push(format!(
            "{{\"severity\":\"{}\",\"rule\":\"{}\",\"subtitle_index\":{},\"message\":\"{}\",\"meta\":\"{}\"}}",
            json_escape(&f.severity),
            json_escape(&f.rule),
            idx,
            json_escape(&f.message),
            json_escape(&f.meta)
        ));
    }
    parts.join(",")
}

fn main() {
    std::process::exit(work() as i32);
}

fn work() -> u8 {
    match run() {
        Ok(code) => code,
        Err(e) => {
            eprintln!("error: {e}");
            1
        }
    }
}

fn run() -> Result<u8, Box<dyn std::error::Error>> {
    let t_start = Instant::now();
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() {
        out_line("usage: srt4u-engine <job.json>\n");
        return Ok(2);
    }
    let spec_text = std::fs::read_to_string(&args[0])?;
    let Some(spec) = parse_spec(&spec_text) else {
        out_line("{\"error\": \"invalid job spec\"}\n");
        return Ok(2);
    };
    let Spec {
        input_path,
        input_format,
        clean,
        target_format,
        qa: want_qa,
        analytics: want_analytics,
        output_path,
        report_path,
    } = spec;
    let target = if target_format.is_empty() {
        input_format.clone()
    } else {
        target_format.clone()
    };
    let format_ok = matches!(input_format.as_str(), "srt" | "vtt" | "ass" | "txt");
    let target_ok = matches!(target.as_str(), "srt" | "vtt" | "ass" | "txt");
    if !format_ok || !target_ok {
        out_line("{\"error\": \"unknown format\"}\n");
        return Ok(2);
    }
    if input_path.is_empty() || output_path.is_empty() || report_path.is_empty() {
        out_line("{\"error\": \"missing paths\"}\n");
        return Ok(2);
    }
    let content = std::fs::read_to_string(&input_path)?;
    let timing = formats::Timing::new();
    let mut known: HashMap<String, String> = HashMap::new();
    let items: Vec<Cue> = match input_format.as_str() {
        "srt" => formats::parse_srt(&timing, &content).0,
        "vtt" => formats::parse_vtt(&timing, &content).0,
        "ass" => {
            let (parsed, _, styles) = formats::parse_ass(&timing, &content);
            known = styles;
            parsed
        }
        _ => formats::parse_txt(&content),
    };
    let cues_in = items.len();
    let mut total_lines = line_count(&items);
    let mut deleted_lines: u64 = 0;
    let out_items: Vec<Cue> = if clean {
        // Block pipeline like the Blood job's par_map: contiguous block
        // groups clean in parallel, results recompose in order.
        let workers = std::thread::available_parallelism()
            .map(|n| n.get())
            .unwrap_or(1);
        let results: Vec<(Vec<Cue>, u64, u64)> = if workers <= 1 || items.len() <= 5000 {
            items.chunks(5000).map(clean_block).collect()
        } else {
            let group = items.len().div_ceil(workers);
            let slices: Vec<&[Cue]> = items.chunks(group).collect();
            std::thread::scope(|scope| {
                let handles: Vec<_> = slices
                    .iter()
                    .map(|slice| {
                        scope.spawn(move || {
                            slice.chunks(5000).map(clean_block).collect::<Vec<_>>()
                        })
                    })
                    .collect();
                let mut out = Vec::new();
                for handle in handles {
                    out.extend(handle.join().map_err(|_| "clean worker panicked")?);
                }
                Ok::<_, Box<dyn std::error::Error>>(out)
            })?
        };
        let mut recomposed: Vec<Cue> = Vec::new();
        let mut total: u64 = 0;
        for (kept, t, d) in results {
            total += t;
            deleted_lines += d;
            for cue in kept {
                let mut cue = cue;
                cue.index = recomposed.len() as u64 + 1;
                recomposed.push(cue);
            }
        }
        total_lines = total;
        recomposed
    } else {
        items
    };
    let text = match target.as_str() {
        "srt" => formats::format_srt(&out_items),
        "vtt" => formats::format_vtt(&out_items),
        "ass" => formats::format_ass(&out_items, &known),
        _ => formats::format_txt(&out_items),
    };
    std::fs::write(&output_path, &text)?;
    let elapsed_ms = t_start.elapsed().as_millis() as u64;
    let elapsed_s = elapsed_ms as f64 / 1000.0;
    // QA and analytics share one engine instance when either is on.
    let mut qa_json = String::new();
    let mut analytics_json = String::new();
    if want_qa || want_analytics {
        let engine = qa::Engine::new();
        let rules = qa::Rules::default();
        if want_qa {
            // The Python path validates with the rendered output as the
            // source content; the job does the same or empty_file drifts.
            let report = qa::validate(
                &engine,
                &out_items,
                &rules,
                &target,
                Some(&text),
                None,
            );
            let errors = report.error_count();
            let warnings = report.warning_count();
            qa_json = format!(
                "\"qa\": {{\"errors\": {}, \"warnings\": {}, \"findings\": [{}]}}",
                errors,
                warnings,
                findings_json(&report)
            );
        }
        if want_analytics {
            let a = analytics::analyze(
                &engine,
                &out_items,
                &rules,
                &target,
                Some(&text),
                elapsed_s,
                deleted_lines,
                0,
            );
            let c = &a.content;
            let tm = &a.timing;
            let q = &a.quality;
            analytics_json = format!(
                "\"analytics\": {{\"content\": {{\"subtitle_count\": {}, \"total_words\": {}, \"total_characters\": {}, \"average_characters_per_subtitle\": {}, \"max_characters_per_subtitle\": {}, \"average_words_per_subtitle\": {}, \"line_count\": {}, \"average_lines_per_subtitle\": {}, \"empty_subtitles\": {}, \"duplicate_subtitles\": {}}}, \"timing\": {{\"total_duration_ms\": {}, \"average_cps\": {}, \"maximum_cps\": {}, \"min_cps\": {}, \"overlapping_subtitles\": {}, \"too_short_subtitles\": {}, \"too_long_subtitles\": {}, \"cps_violations\": {}}}, \"quality\": {{\"errors\": {}, \"warnings\": {}, \"infos\": {}, \"line_length_violations\": {}}}}}",
                c.subtitle_count,
                c.total_words,
                c.total_characters,
                c.average_characters_per_subtitle,
                c.max_characters_per_subtitle,
                c.average_words_per_subtitle,
                c.line_count,
                c.average_lines_per_subtitle,
                c.empty_subtitles,
                c.duplicate_subtitles,
                tm.total_duration_ms,
                tm.average_cps,
                tm.max_cps,
                tm.min_cps,
                tm.overlapping_subtitles,
                tm.too_short_subtitles,
                tm.too_long_subtitles,
                tm.cps_violations,
                q.errors,
                q.warnings,
                q.infos,
                q.line_length_violations
            );
        }
    }
    let mut extras = String::new();
    if !qa_json.is_empty() {
        extras = format!(", {qa_json}");
    }
    if !analytics_json.is_empty() {
        extras = format!("{extras}, {analytics_json}");
    }
    let total_ms = t_start.elapsed().as_millis() as u64;
    let report = format!(
        "{{\"cues_in\": {}, \"cues_out\": {}, \"total_lines\": {}, \"deleted_lines\": {}, \"elapsed_ms\": {}{}}}",
        cues_in,
        out_items.len(),
        total_lines,
        deleted_lines,
        total_ms,
        extras
    );
    std::fs::write(&report_path, report)?;
    out_line(&format!(
        "cues_in={} cues_out={} deleted={} total_ms={}\n",
        cues_in,
        out_items.len(),
        deleted_lines,
        total_ms
    ));
    Ok(0)
}
