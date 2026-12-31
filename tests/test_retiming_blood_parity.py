"""Permanent parity certification for the Blood retiming port.

The port in ``engine/retime``, driven through the companion tools
binary's ``retime`` subcommand, must stay byte-for-byte identical
to the Python oracle in ``subtitle_service``: this battery is the
spike harness of 2026-12-31 promoted to a living test, so a future
change on either side that breaks parity fails the suite.
"""

import random
import shutil
import subprocess
import sys
from collections.abc import Iterator
from fractions import Fraction
from pathlib import Path

import pytest

from application.services.subtitle_service import (
    SubtitleItem,
    SubtitleService,
    fps_conversion_factor,
    parse_scale_factor,
)

TOOLS_DIR = Path(__file__).resolve().parents[1] / "engine" / "tools"
_BINARY_NAME = "tools.exe" if sys.platform.startswith("win") else "tools"
BINARY = TOOLS_DIR / _BINARY_NAME


def _find_blood() -> str | None:
    found = shutil.which("blood")
    if found:
        return found
    candidate = Path.home() / ".blood" / "bin" / "blood"
    return str(candidate) if candidate.exists() else None


@pytest.fixture(scope="module")
def retime_binary() -> Path:
    """The built port, building it from source when only Blood is present."""
    if not BINARY.is_file():
        blood = _find_blood()
        if blood is None:
            pytest.skip("tools binary not built and no Blood toolchain found")
        subprocess.run(
            [blood, "build", "--release"],
            cwd=TOOLS_DIR,
            check=True,
            capture_output=True,
            timeout=600,
        )
    if not BINARY.is_file():
        pytest.skip("retiming binary not built")
    return BINARY


@pytest.fixture(scope="module", autouse=True)
def _oracle_stays_python() -> Iterator[None]:
    """Pin the oracle to pure Python for the whole battery.

    The service delegates to the tools binary whenever one is
    present, which would make the cues and file sections compare
    the binary against itself; a nonexistent override keeps the
    oracle honest, and the oracle helpers assert the flag stayed
    down on every call.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")
        yield


def _run_port(binary: Path, *args: str, stdin: str = "") -> str:
    proc = subprocess.run(
        [str(binary), "retime", *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if proc.returncode != 0:
        return f"<exit {proc.returncode}: {proc.stderr.strip()[:120]}>"
    return proc.stdout


def _assert_parity(failures: list[str]) -> None:
    assert failures == [], f"{len(failures)} parity failures: " + "; ".join(
        failures[:10]
    )


def _oracle_factor(text: str) -> str:
    try:
        factor = parse_scale_factor(text)
    except ValueError:
        return "ERROR"
    return f"OK {factor.numerator} {factor.denominator}"


def test_factor_parity(retime_binary: Path) -> None:
    cases = [
        "1.0427083",
        "2",
        "0",
        "-1.5",
        "abc",
        "",
        "23.976",
        "25",
        "1_0",
        "1e3",
        "1E-3",
        ".5",
        "5.",
        "+2",
        "3/2",
        " 3 / 2 ",
        "0x10",
        "inf",
        "nan",
        "1_000.5",
        "1..5",
        "--2",
        "2/",
        "/2",
        "2/0",
        "1_0.5_5",
        "1e1_0",
        "0.5e-2",
        "  2  ",
        "2,5",
        "1/2/3",
        "-0",
        "0.0",
        "0007",
        "7_",
        "1.5/2",
        "3/-2",
        "3/+2",
        ".5/2",
        "1e2/2",
        "1_0/2_0",
        "5.e3",
        ".",
        "1e",
        "1e+",
        "0.5/",
        "3 / -2",
        "1__0",
        "1_.5",
        "1._5",
        "0.1",
        "10",
        "0.25",
        "3125/2997",
        "0.0000000000000000001",
    ]
    failures = []
    for text in cases:
        got = _run_port(retime_binary, "factor", text).strip()
        want = _oracle_factor(text)
        if got != want:
            failures.append(f"factor {text!r}: got {got!r} want {want!r}")
    _assert_parity(failures)


def test_fps_factor_parity(retime_binary: Path) -> None:
    cases = [
        ("23.976", "25"),
        ("25", "23.976"),
        ("0", "25"),
        ("25", "0"),
        ("24", "23.976"),
        ("30", "29.97"),
        ("59.94", "23.976"),
        ("abc", "25"),
        ("25", "abc"),
        ("24000/1001", "25"),
        ("1e2", "25"),
        ("23.976", "23.976"),
        ("25", "25"),
    ]
    failures = []
    for source, target in cases:
        got = _run_port(retime_binary, "fpsfactor", source, target).strip()
        try:
            factor = fps_conversion_factor(source, target)
            want = f"OK {factor.numerator} {factor.denominator}"
        except ValueError:
            want = "ERROR"
        if got != want:
            failures.append(f"fps {source}->{target}: got {got!r} want {want!r}")
    _assert_parity(failures)


def _oracle_cues(items: list[tuple[int, int]], shift: int, scale: str | None) -> str:
    service = SubtitleService()
    factor = None if scale is None else Fraction(scale)
    objs = [
        SubtitleItem(index=i + 1, start_ms=s, end_ms=e, text="cue")
        for i, (s, e) in enumerate(items)
    ]
    try:
        out = service.retime_subtitles(objs, shift_ms=shift, scale=factor)
    except ValueError:
        return "ERROR\n"
    assert service.last_tools_used is False
    return "".join(f"{it.start_ms} {it.end_ms}\n" for it in out)


def _port_cues(
    binary: Path, items: list[tuple[int, int]], shift: int, scale: str | None
) -> str:
    stdin = "".join(f"{s} {e}\n" for s, e in items)
    return _run_port(
        binary,
        "cues",
        str(shift),
        scale if scale is not None else "none",
        stdin=stdin,
    )


def test_cues_parity(retime_binary: Path) -> None:
    failures = []

    def run_case(
        name: str, items: list[tuple[int, int]], shift: int, scale: str | None
    ) -> None:
        got = _port_cues(retime_binary, items, shift, scale)
        want = _oracle_cues(items, shift, scale)
        if got != want:
            failures.append(f"{name}: got {got!r} want {want!r}")

    golden = [
        ("shift +500", [(1000, 2500), (3000, 4000)], 500, None),
        ("shift -500", [(1000, 2500), (3000, 4000)], -500, None),
        ("clamp (300,900) -500", [(300, 900)], -500, None),
        ("clamp (100,400) -500 -> (0,1)", [(100, 400)], -500, None),
        ("zero duration shift", [(500, 500)], -100, None),
        ("scale 2", [(1000, 2500)], 0, "2"),
        ("scale 1/2 half-up", [(1001, 2501)], 0, "1/2"),
        ("scale 1/10 collapse", [(1000, 1001)], 0, "1/10"),
        ("shift in scaled timeline", [(1000, 2000)], 100, "2"),
        ("fps 3125/2997", [(23976, 47952)], 0, "3125/2997"),
        ("fps 2997/3125", [(25000, 50000)], 0, "2997/3125"),
        ("scale zero rejected", [(0, 1)], 0, "0"),
        ("scale negative rejected", [(0, 1)], 0, "-1/2"),
    ]
    for name, items, shift, scale in golden:
        run_case(f"cues golden {name}", items, shift, scale)
    # Round trips through both implementations, compared at the end.
    base = [(1234, 5678), (9000, 10500)]
    mid = _port_cues(retime_binary, base, 1234, None)
    mid_items = [tuple(map(int, ln.split())) for ln in mid.strip().split("\n")]
    run_case("cues round trip shift", mid_items, -1234, None)
    base2 = [(1000, 2500), (3000, 4000)]
    mid2 = _port_cues(retime_binary, base2, 0, "2")
    mid2_items = [tuple(map(int, ln.split())) for ln in mid2.strip().split("\n")]
    run_case("cues round trip scale", mid2_items, 0, "1/2")
    # Randomized differential battery (fixed seed: deterministic).
    rng = random.Random(20261231)
    scale_pool = [
        "2",
        "1/2",
        "0.5",
        "1.0427083",
        "3125/2997",
        "2997/3125",
        "0.1",
        "3/7",
        "25/24",
        "1.001",
        "0.999",
        "7",
        "1/3",
        "0.000001",
        "1000",
        "123456.789012345678",
        "0.0009765625",
        "59.94",
        "23.976",
    ]
    for combo in range(300):
        scale = rng.choice(scale_pool)
        shift = rng.randint(-100000, 100000)
        items = []
        for _ in range(40):
            start = rng.randint(0, 10**8)
            items.append((start, start + rng.randint(0, 10000)))
        run_case(f"cues random {combo}", items, shift, scale)
    # Negative starts sit inside the function's arithmetic domain.
    for combo in range(30):
        scale = rng.choice(scale_pool)
        shift = rng.randint(-5000, 5000)
        items = []
        for _ in range(20):
            start = rng.randint(-100000, 100000)
            items.append((start, start + rng.randint(0, 5000)))
        run_case(f"cues random signed {combo}", items, shift, scale)
    run_case(
        "cues wide",
        [(1000000, 2000000), (10**12, 10**12 + 999)],
        0,
        "123456.789012345678",
    )
    _assert_parity(failures)


_SAMPLE_SRT = (
    "1\n00:00:01,000 --> 00:00:02,500\nHello there.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSecond line here.\n"
)


def _oracle_file(content: str, shift: int, scale: str | None, tmp: Path) -> bytes:
    src = tmp / "in.srt"
    src.write_text(content, encoding="utf-8")
    factor = None if scale is None else Fraction(scale)
    service = SubtitleService()
    result = service.process_subtitles(
        str(src), do_clean=False, shift_ms=shift, scale_factor=factor
    )
    assert result.success
    assert service.last_tools_used is False
    return result.output_content.encode("utf-8")


def _port_file(
    binary: Path, content: str, shift: int, scale: str | None, tmp: Path
) -> bytes:
    src = tmp / "in.srt"
    out = tmp / "out.srt"
    src.write_bytes(content.encode("utf-8"))
    if out.exists():
        out.unlink()
    proc = subprocess.run(
        [
            str(binary),
            "retime",
            "apply",
            str(src),
            str(out),
            str(shift),
            scale if scale is not None else "none",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if proc.returncode != 0 or not out.exists():
        return f"<exit {proc.returncode}: {proc.stderr.strip()[:120]}>".encode()
    return out.read_bytes()


def _generated_file(rng: random.Random, cues: int) -> str:
    blocks = []
    t = 0
    for i in range(cues):
        start = t + rng.randint(0, 5000)
        end = start + rng.randint(200, 4000)
        t = end
        h1, rem = divmod(start, 3600000)
        m1, rem = divmod(rem, 60000)
        s1, ms1 = divmod(rem, 1000)
        h2, rem = divmod(end, 3600000)
        m2, rem = divmod(rem, 60000)
        s2, ms2 = divmod(rem, 1000)
        text = f"Cue {i + 1} — señal ♪ texto"
        if i % 7 == 3:
            text += "\nsegunda línea del cue"
        blocks.append(
            f"{i + 1}\n{h1:02d}:{m1:02d}:{s1:02d},{ms1:03d} --> "
            f"{h2:02d}:{m2:02d}:{s2:02d},{ms2:03d}\n{text}\n"
        )
    return "\n".join(blocks) + "\n"


def test_file_parity(retime_binary: Path, tmp_path: Path) -> None:
    cases = [
        ("golden shift 1500", _SAMPLE_SRT, 1500, None),
        ("golden shift 250", _SAMPLE_SRT, 250, None),
        ("golden shift+scale", _SAMPLE_SRT, 1500, "2"),
        (
            "golden fps file",
            "1\n00:00:23,976 --> 00:00:47,952\nHello there.\n",
            0,
            "3125/2997",
        ),
        ("preamble junk", "NOTES about this file\n\n" + _SAMPLE_SRT, 100, None),
        (
            "reversed cue dropped",
            "1\n00:00:05,000 --> 00:00:04,000\nBackwards.\n\n"
            "2\n00:00:06,000 --> 00:00:07,000\nForward.\n",
            0,
            "2",
        ),
        (
            "empty-text cue dropped",
            "1\n00:00:01,000 --> 00:00:02,000\n\n"
            "2\n00:00:03,000 --> 00:00:04,000\nReal.\n",
            -500,
            None,
        ),
        (
            "multi-paragraph cue",
            "1\n00:00:01,000 --> 00:00:04,000\nFirst para.\n\nstill same cue\n\n"
            "2\n00:00:05,000 --> 00:00:06,000\nNext.\n",
            250,
            None,
        ),
        (
            "past 100 hours",
            "1\n101:00:00,000 --> 101:00:01,500\nFar future.\n",
            1000,
            "1/2",
        ),
        (
            "no trailing newline",
            "1\n00:00:01,000 --> 00:00:02,500\nHello there.",
            500,
            None,
        ),
    ]
    rng = random.Random(777)
    for n in (1, 3, 17, 250):
        cases.append(
            (
                f"generated {n} cues",
                _generated_file(rng, n),
                rng.randint(-2000, 2000),
                rng.choice(["2", "1/2", "3125/2997", "0.5"]),
            )
        )
    failures = []
    for name, content, shift, scale in cases:
        port_dir = tmp_path / "port"
        oracle_dir = tmp_path / "oracle"
        port_dir.mkdir(exist_ok=True)
        oracle_dir.mkdir(exist_ok=True)
        got = _port_file(retime_binary, content, shift, scale, port_dir)
        want = _oracle_file(content, shift, scale, oracle_dir)
        if got != want:
            failures.append(
                f"file {name}: bytes differ (port {len(got)} B, oracle {len(want)} B)"
            )
    _assert_parity(failures)


def test_declared_boundaries(retime_binary: Path) -> None:
    """The port's declared domain edges refuse typed, never silently differ.

    Literals whose digit runs exceed u64 before reduction, and results
    outside the i64 timestamp range, are refused with ERROR while the
    bignum oracle accepts them: the frontier the spike declared,
    pinned here so widening it later is a deliberate act.
    """
    for text in ["1e100", "1e20", "9" * 30, "0.00000000000000000001"]:
        got = _run_port(retime_binary, "factor", text).strip()
        assert _oracle_factor(text).startswith("OK"), text
        assert got == "ERROR", text
    items = [(2**62, 2**62)]
    assert _oracle_cues(items, 0, "2").startswith("9223372036854775808")
    assert _port_cues(retime_binary, items, 0, "2") == "ERROR\n"
