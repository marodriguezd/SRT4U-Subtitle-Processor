"""The companion tools client: fallback discipline and wired parity.

The tools binary is an optimization, never a requirement. These
tests pin both halves of that contract: without a binary the Python
reference computes everything, and with one the wired result is
identical — including at the port's declared domain frontier, where
the binary refuses and the Python bignum path answers.
"""

import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from application.services import tools_client
from application.services.merge_split_service import MergeSplitService
from application.services.subtitle_service import SubtitleItem, SubtitleService

TOOLS_DIR = Path(__file__).resolve().parents[1] / "engine" / "tools"
_BINARY_NAME = "tools.exe" if sys.platform.startswith("win") else "tools"
BUILT_BINARY = TOOLS_DIR / _BINARY_NAME


@pytest.fixture(scope="module")
def tools_binary() -> Path | None:
    """The shipped tools binary, or the workspace build of it."""
    shipped = tools_client.find_tools()
    if shipped is not None:
        return shipped
    if not BUILT_BINARY.is_file():
        blood = shutil.which("blood")
        if blood is None:
            candidate = Path.home() / ".blood" / "bin" / "blood"
            blood = str(candidate) if candidate.exists() else None
        if blood is None:
            return None
        subprocess.run(
            [blood, "build", "--release"],
            cwd=TOOLS_DIR,
            check=True,
            capture_output=True,
            timeout=600,
        )
    return BUILT_BINARY if BUILT_BINARY.is_file() else None


def _item(start: int, end: int) -> SubtitleItem:
    return SubtitleItem(index=1, start_ms=start, end_ms=end, text="cue")


def _times(items: list[SubtitleItem]) -> list[tuple[int, int]]:
    return [(item.start_ms, item.end_ms) for item in items]


def test_find_tools_honours_missing_override(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
    assert tools_client.find_tools() is None


def test_run_retime_cues_without_binary_returns_none(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
    assert tools_client.run_retime_cues([(1000, 2000)], 500, None) is None


def test_service_falls_back_when_tools_missing(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
    service = SubtitleService()
    items = [_item(1000, 2500), _item(3000, 4000)]
    assert _times(service.retime_subtitles(items, shift_ms=500)) == [
        (1500, 3000),
        (3500, 4500),
    ]
    assert service.last_tools_used is False
    assert _times(service.retime_subtitles(items, scale=Fraction(3125, 2997))) == [
        (1043, 2607),
        (3128, 4171),
    ]
    assert service.last_tools_used is False


def test_non_positive_scale_is_rejected_before_any_binary(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
    service = SubtitleService()
    with pytest.raises(ValueError, match="must be positive"):
        service.retime_subtitles([_item(0, 1)], scale=Fraction(0))


def test_wired_retime_matches_python_reference(
    monkeypatch: pytest.MonkeyPatch, tools_binary: Path | None
):
    if tools_binary is None:
        pytest.skip("tools binary not built")
    cases = [
        ([(1000, 2500), (3000, 4000)], 500, None),
        ([(100, 400)], -500, None),
        ([(1001, 2501)], 0, Fraction(1, 2)),
        ([(23976, 47952)], 0, Fraction(3125, 2997)),
        ([(1000, 1001)], 0, Fraction(1, 10)),
    ]
    monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
    wired = SubtitleService()
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
    reference = SubtitleService()
    for pairs, shift, scale in cases:
        items = [_item(start, end) for start, end in pairs]
        monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
        got = _times(wired.retime_subtitles(items, shift_ms=shift, scale=scale))
        assert wired.last_tools_used is True
        monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
        want = _times(reference.retime_subtitles(items, shift_ms=shift, scale=scale))
        assert reference.last_tools_used is False
        assert got == want


def test_out_of_domain_result_falls_back_to_python(
    monkeypatch: pytest.MonkeyPatch, tools_binary: Path | None
):
    if tools_binary is None:
        pytest.skip("tools binary not built")
    monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
    service = SubtitleService()
    items = [_item(2**62, 2**62)]
    assert _times(service.retime_subtitles(items, scale=Fraction(2))) == [
        (2**63, 2**63)
    ]
    assert service.last_tools_used is False


def _fake_tools(tmp_path: Path, body: str) -> Path:
    fake = tmp_path / "srt4u-tools"
    fake.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    fake.chmod(0o755)
    return fake


def _assert_python_fallback(monkeypatch: pytest.MonkeyPatch, fake: Path) -> None:
    monkeypatch.setenv("SRT4U_TOOLS", str(fake))
    pairs = [(1000, 2500), (3000, 4000)]
    assert tools_client.run_retime_cues(pairs, 500, None) is None
    service = SubtitleService()
    items = [_item(start, end) for start, end in pairs]
    assert _times(service.retime_subtitles(items, shift_ms=500)) == [
        (1500, 3000),
        (3500, 4500),
    ]
    assert service.last_tools_used is False


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stub")
def test_service_falls_back_when_tools_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    # The stub prints the correct retime output before exiting 3, so
    # only the client's return-code guard can produce the fallback.
    _assert_python_fallback(
        monkeypatch,
        _fake_tools(tmp_path, "printf '1500 3000\\n3500 4500\\n'; exit 3"),
    )


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stub")
def test_service_falls_back_when_tools_output_is_corrupt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _assert_python_fallback(monkeypatch, _fake_tools(tmp_path, "echo 'banana split'"))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stub")
def test_service_falls_back_when_tools_cue_count_differs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    _assert_python_fallback(monkeypatch, _fake_tools(tmp_path, "echo '1500 3000'"))


SRT_A = (
    "1\n00:00:01,000 --> 00:00:02,000\nFirst A.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSecond A.\n"
)
SRT_B = "1\n00:00:01,500 --> 00:00:02,500\nFirst B.\n"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stub")
def test_merge_with_a_missing_reported_output_falls_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    # The stub claims success but never writes the file it names:
    # the client must disbelieve it and let Python do the merge.
    fake = _fake_tools(
        tmp_path,
        "echo 'OK format=srt cues=3 issues=0 kinds=- out=/nonexistent/merged.srt'",
    )
    monkeypatch.setenv("SRT4U_TOOLS", str(fake))
    first = tmp_path / "a.srt"
    first.write_text(SRT_A, encoding="utf-8")
    second = tmp_path / "b.srt"
    second.write_text(SRT_B, encoding="utf-8")
    assert tools_client.run_merge_files([str(first), str(second)], None) is None
    service = MergeSplitService()
    result = service.merge([str(first), str(second)])
    assert service.last_tools_used is False
    assert Path(result.output_path).is_file()
    assert result.cue_count == 3


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stub")
def test_split_with_missing_reported_outputs_falls_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    fake = _fake_tools(
        tmp_path,
        "echo 'OK format=srt part1=1 part2=1 cut_offset=2000 issues=0 "
        "kinds=- p1=/nonexistent/a_part1.srt p2=/nonexistent/a_part2.srt'",
    )
    monkeypatch.setenv("SRT4U_TOOLS", str(fake))
    source = tmp_path / "a.srt"
    source.write_text(SRT_A, encoding="utf-8")
    outcome = tools_client.run_split_file(
        str(source),
        at_ms=None,
        cue_count=1,
        part1_path=None,
        part2_path=None,
    )
    assert outcome is None
    service = MergeSplitService()
    result = service.split(str(source), cue_count=1)
    assert service.last_tools_used is False
    assert Path(result.part1_path).is_file()
    assert Path(result.part2_path).is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stub")
def test_run_repair_with_corrupt_output_returns_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    fake = _fake_tools(tmp_path, "echo 'banana repair'")
    monkeypatch.setenv("SRT4U_TOOLS", str(fake))
    cues = [(1, 1000, 3000, "First."), (2, 2500, 4000, "Second.")]
    assert (
        tools_client.run_repair(
            cues, min_duration_ms=1000, only_rules=None, target=None
        )
        is None
    )


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell stub")
def test_run_repair_with_a_typed_refusal_returns_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    fake = _fake_tools(tmp_path, "printf 'ERROR broken\\n'")
    monkeypatch.setenv("SRT4U_TOOLS", str(fake))
    cues = [(1, 1000, 3000, "First."), (2, 2500, 4000, "Second.")]
    assert (
        tools_client.run_repair(
            cues, min_duration_ms=1000, only_rules=None, target=None
        )
        is None
    )
