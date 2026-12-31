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
