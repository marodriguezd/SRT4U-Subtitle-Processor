"""CLI battery for QA repair (audit piece D5): the ``qa`` repair flags.

The repair runs through the real CLI in a subprocess; the repaired
file lands next to the input, the input is never modified, and the
exit code follows the after-repair report.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

OVERLAP_SRT = (
    "1\n00:00:01,000 --> 00:00:03,000\nFirst line here.\n\n"
    "2\n00:00:02,500 --> 00:00:04,000\nSecond line here.\n"
)

ZERO_DURATION_SRT = "1\n00:00:01,000 --> 00:00:01,000\nZero length.\n"

TWO_PAIRS_SRT = (
    "1\n00:00:01,000 --> 00:00:03,000\nA one.\n\n"
    "2\n00:00:02,500 --> 00:00:04,000\nA two.\n\n"
    "3\n00:00:05,000 --> 00:00:08,000\nB one.\n\n"
    "4\n00:00:07,000 --> 00:00:09,000\nB two.\n"
)

LAYOUT_SRT = "1\n00:00:01,000 --> 00:00:03,000\nOne.\nTwo.\nThree.\n"


def run_cli(*args, config_home):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    env["XDG_CONFIG_HOME"] = str(config_home)
    return subprocess.run(
        [sys.executable, "-m", "application.cli", "qa", *map(str, args)],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _write(tmp_path, name, content):
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")
    return source


def test_qa_repair_writes_the_repaired_file_and_reports(tmp_path):
    source = _write(tmp_path, "movie.srt", OVERLAP_SRT)
    before = source.read_bytes()
    result = run_cli(source, "--repair", config_home=tmp_path)
    assert result.returncode == 0
    assert source.read_bytes() == before
    repaired = tmp_path / "movie_repaired.srt"
    assert repaired.is_file()
    assert "00:00:02,500" in repaired.read_text(encoding="utf-8")
    assert "Repair: wrote" in result.stdout
    assert "REPAIRED [overlap] cue 1: trim_end" in result.stdout
    assert "QA after repair: passed" in result.stdout


def test_qa_repair_json_payload_carries_both_reports(tmp_path):
    source = _write(tmp_path, "movie.srt", OVERLAP_SRT)
    result = run_cli(source, "--repair", "--json", config_home=tmp_path)
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["warning_count"] > 0
    assert payload["qa_after"]["warning_count"] == 0
    assert payload["repair"]["actions"][0]["kind"] == "trim_end"
    assert payload["repair"]["output_path"].endswith("movie_repaired.srt")


def test_qa_repair_exit_code_follows_the_after_report(tmp_path):
    source = _write(tmp_path, "movie.srt", ZERO_DURATION_SRT)
    plain = run_cli(source, config_home=tmp_path)
    assert plain.returncode == 1
    repaired = run_cli(source, "--repair", config_home=tmp_path)
    assert repaired.returncode == 0


def test_qa_repair_rule_restricts_what_is_applied(tmp_path):
    source = _write(tmp_path, "movie.srt", OVERLAP_SRT)
    result = run_cli(
        source, "--repair-rule", "too_many_lines", "--json", config_home=tmp_path
    )
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert payload["repair"]["actions"] == []
    assert any(
        finding["rule"] == "overlap" for finding in payload["qa_after"]["findings"]
    )


def test_qa_repair_finding_applies_a_single_finding(tmp_path):
    source = _write(tmp_path, "movie.srt", TWO_PAIRS_SRT)
    result = run_cli(
        source, "--repair-finding", "overlap", "4", "--json", config_home=tmp_path
    )
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    assert len(payload["repair"]["actions"]) == 1
    repaired = (tmp_path / "movie_repaired.srt").read_text(encoding="utf-8")
    assert "00:00:03,000" in repaired
    assert "00:00:07,000" in repaired


def test_qa_repair_finding_report_only_is_named_with_its_reason(tmp_path):
    source = _write(tmp_path, "movie.srt", LAYOUT_SRT)
    result = run_cli(
        source, "--repair-finding", "too_many_lines", "1", config_home=tmp_path
    )
    assert result.returncode == 0
    assert "NOT REPAIRED [too_many_lines] cue 1: layout_is_editorial" in result.stdout


def test_qa_repair_finding_for_a_missing_cue_is_refused(tmp_path):
    source = _write(tmp_path, "movie.srt", OVERLAP_SRT)
    result = run_cli(source, "--repair-finding", "overlap", "99", config_home=tmp_path)
    assert result.returncode == 2
    assert "finding_not_found" in result.stderr


def test_qa_repair_unknown_rule_is_refused(tmp_path):
    source = _write(tmp_path, "movie.srt", OVERLAP_SRT)
    result = run_cli(source, "--repair-rule", "bogus", config_home=tmp_path)
    assert result.returncode == 2
    assert "unknown_rule" in result.stderr


def test_qa_repair_finding_with_a_bad_index_is_refused(tmp_path):
    source = _write(tmp_path, "movie.srt", OVERLAP_SRT)
    result = run_cli(source, "--repair-finding", "overlap", "x", config_home=tmp_path)
    assert result.returncode == 2
    assert "numeric cue index" in result.stderr


def test_plain_qa_writes_no_repaired_file(tmp_path):
    source = _write(tmp_path, "movie.srt", OVERLAP_SRT)
    result = run_cli(source, config_home=tmp_path)
    assert result.returncode == 0
    assert not (tmp_path / "movie_repaired.srt").exists()


EMPTY_BLOCK_SRT = (
    "1\n00:00:01,000 --> 00:00:02,000\nOne.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\n\n"
    "3\n00:00:05,000 --> 00:00:06,000\nThree.\n"
)

REVERSED_SRT = (
    "1\n00:00:03,000 --> 00:00:01,000\nBackwards cue.\n\n"
    "2\n00:00:05,000 --> 00:00:06,500\nKept cue.\n"
)


def test_qa_repair_finding_for_a_source_block_is_named_with_its_reason(tmp_path):
    source = _write(tmp_path, "movie.srt", EMPTY_BLOCK_SRT)
    result = run_cli(
        source, "--repair-finding", "empty_subtitle", "2", config_home=tmp_path
    )
    assert result.returncode == 0
    assert (
        "NOT REPAIRED [empty_subtitle] cue 2: source_block_not_in_cues" in result.stdout
    )


def test_qa_repair_human_report_lists_dropped_blocks(tmp_path):
    source = _write(tmp_path, "movie.srt", REVERSED_SRT)
    result = run_cli(source, "--repair", config_home=tmp_path)
    assert result.returncode == 0
    assert "DROPPED [reversed_timing] line 2:" in result.stdout
    assert "precedes the start" in result.stdout
