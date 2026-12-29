"""The native engine client: fallback discipline and wired parity.

The engine is an optimization, never a requirement. These tests pin
both halves of that contract: without a binary the Python reference
computes everything, and with one the wired result is identical.
"""

import os

import pytest

from application.services import engine_client
from application.services.subtitle_service import SubtitleService

FIXTURE_SRT = "tests/fixtures/sample.srt"


def test_find_engine_honours_missing_override(monkeypatch):
    monkeypatch.setenv("SRT4U_ENGINE", "/nonexistent/srt4u-engine")
    assert engine_client.find_engine() is None


def test_run_job_without_binary_returns_none(monkeypatch, tmp_path):
    monkeypatch.setenv("SRT4U_ENGINE", "/nonexistent/srt4u-engine")
    result = engine_client.run_engine_job(
        input_path=FIXTURE_SRT,
        input_format="srt",
        clean=True,
        target_format="srt",
        qa=True,
        analytics=True,
    )
    assert result is None


def test_service_falls_back_when_engine_missing(monkeypatch):
    monkeypatch.setenv("SRT4U_ENGINE", "/nonexistent/srt4u-engine")
    service = SubtitleService()
    result = service.process_subtitles(FIXTURE_SRT, do_clean=True)
    assert service.last_engine_used is False
    assert result.success
    assert result.output_content


@pytest.mark.skipif(
    engine_client.find_engine() is None, reason="engine binary not built"
)
def test_wired_engine_matches_python_reference():
    service_engine = SubtitleService()
    via_engine = service_engine.process_subtitles(FIXTURE_SRT, do_clean=True)
    assert service_engine.last_engine_used is True

    os.environ["SRT4U_ENGINE"] = "/nonexistent/srt4u-engine"
    try:
        service_python = SubtitleService()
        via_python = service_python.process_subtitles(FIXTURE_SRT, do_clean=True)
    finally:
        del os.environ["SRT4U_ENGINE"]
    assert service_python.last_engine_used is False

    assert via_engine.output_content == via_python.output_content
    assert via_engine.stats.total_lines == via_python.stats.total_lines
    assert via_engine.stats.deleted_lines == via_python.stats.deleted_lines
    assert [
        (f.severity, f.rule, f.subtitle_index, f.message)
        for f in via_engine.qa_report.findings
    ] == [
        (f.severity, f.rule, f.subtitle_index, f.message)
        for f in via_python.qa_report.findings
    ]
    engine_analytics = via_engine.analytics.to_dict()
    python_analytics = via_python.analytics.to_dict()
    engine_analytics["processing"]["processing_time_seconds"] = 0.0
    python_analytics["processing"]["processing_time_seconds"] = 0.0
    assert engine_analytics == python_analytics


@pytest.mark.skipif(
    engine_client.find_engine() is None, reason="engine binary not built"
)
def test_wired_engine_matches_python_reference_on_ass():
    fixture = "tests/fixtures/sample.ass"
    service_engine = SubtitleService()
    via_engine = service_engine.process_subtitles(fixture, do_clean=True)
    assert service_engine.last_engine_used is True

    os.environ["SRT4U_ENGINE"] = "/nonexistent/srt4u-engine"
    try:
        service_python = SubtitleService()
        via_python = service_python.process_subtitles(fixture, do_clean=True)
    finally:
        del os.environ["SRT4U_ENGINE"]
    assert service_python.last_engine_used is False

    assert via_engine.output_content == via_python.output_content
    assert [
        (i.start_ms, i.end_ms, i.text, i.style) for i in via_engine.processed_items
    ] == [(i.start_ms, i.end_ms, i.text, i.style) for i in via_python.processed_items]
    assert via_engine.stats.total_lines == via_python.stats.total_lines
    assert via_engine.stats.deleted_lines == via_python.stats.deleted_lines
