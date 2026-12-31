#!/usr/bin/env python3
"""D1 retiming spike harness: parity battery + benchmark vs the Python oracle.

The oracle is the product itself: parse_scale_factor /
fps_conversion_factor / SubtitleService.retime_subtitles /
process_subtitles from application/services/subtitle_service.py.
The port is the Blood binary built from this directory.

Run:  python3.14 harness.py [--bench]
Writes parity_d1.json next to this file; exit 1 on any in-domain failure.
"""

from __future__ import annotations

import json
import random
import statistics
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
sys.path.insert(0, str(REPO_ROOT))

from application.services.subtitle_service import (  # noqa: E402
    SubtitleItem,
    SubtitleService,
    fps_conversion_factor,
    parse_scale_factor,
)

BIN = HERE / "d1retime"
FAILURES: list[str] = []
BOUNDARY: list[str] = []


def check(name: str, got: str, want: str) -> None:
    if got != want:
        FAILURES.append(f"{name}: got {got!r} want {want!r}")


def run_port(*args: str, stdin: str = "") -> str:
    proc = subprocess.run(
        [str(BIN), *args], input=stdin, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        return f"<exit {proc.returncode}: {proc.stderr.strip()[:120]}>"
    return proc.stdout


def oracle_factor(text: str) -> str:
    try:
        f = parse_scale_factor(text)
    except ValueError:
        return "ERROR"
    return f"OK {f.numerator} {f.denominator}"


def battery_factors() -> int:
    cases = [
        # Golden cases from tests/test_retiming.py
        "1.0427083", "2", "0", "-1.5", "abc", "", "23.976", "25",
        # Grammar probes (verdicts probed against Fraction on 2026-12-31)
        "1_0", "1e3", "1E-3", ".5", "5.", "+2", "3/2", " 3 / 2 ", "0x10",
        "inf", "nan", "1_000.5", "1..5", "--2", "2/", "/2", "2/0",
        "1_0.5_5", "1e1_0", "0.5e-2", "  2  ", "2,5", "1/2/3", "-0", "0.0",
        "0007", "7_", "1.5/2", "3/-2", "3/+2", ".5/2", "1e2/2", "1_0/2_0",
        "5.e3", ".", "1e", "1e+", "0.5/", "3 / -2", "1__0", "1_.5", "1._5",
        "0.1", "10", "0.25", "3125/2997", "0.0000000000000000001",
    ]
    for text in cases:
        got = run_port("factor", text).strip()
        check(f"factor {text!r}", got, oracle_factor(text))
    # Boundary probes: Python's bignum accepts these; the port's u64
    # domain refuses them. Reported, not counted as parity failures.
    for text in ["1e100", "1e20", "9" * 30, "0.00000000000000000001"]:
        got = run_port("factor", text).strip()
        want = oracle_factor(text)
        if got != want:
            BOUNDARY.append(f"factor {text!r}: python {want}, port {got}")
    return len(cases)


def oracle_fps(source: str, target: str) -> str:
    try:
        f = fps_conversion_factor(source, target)
    except ValueError:
        return "ERROR"
    return f"OK {f.numerator} {f.denominator}"


def battery_fps() -> int:
    cases = [
        ("23.976", "25"), ("25", "23.976"), ("0", "25"), ("25", "0"),
        ("24", "23.976"), ("30", "29.97"), ("59.94", "23.976"),
        ("abc", "25"), ("25", "abc"), ("24000/1001", "25"), ("1e2", "25"),
        ("23.976", "23.976"), ("25", "25"),
    ]
    for source, target in cases:
        got = run_port("fpsfactor", source, target).strip()
        check(f"fps {source}->{target}", got, oracle_fps(source, target))
    return len(cases)


def oracle_cues(items: list[tuple[int, int]], shift: int, scale: str | None) -> str:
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
    return "".join(f"{it.start_ms} {it.end_ms}\n" for it in out)


def port_cues(items: list[tuple[int, int]], shift: int, scale: str | None) -> str:
    stdin = "".join(f"{s} {e}\n" for s, e in items)
    return run_port("cues", str(shift), scale if scale is not None else "none", stdin=stdin)


def run_cue_case(name: str, items, shift, scale) -> None:
    check(name, port_cues(items, shift, scale), oracle_cues(items, shift, scale))


def battery_cues() -> int:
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
        run_cue_case(f"cues golden {name}", items, shift, scale)
    # Round trips through both implementations, compared at the end.
    base = [(1234, 5678), (9000, 10500)]
    mid = port_cues(base, 1234, None)
    mid_items = [tuple(map(int, ln.split())) for ln in mid.strip().split("\n")]
    check("cues round trip shift", port_cues(mid_items, -1234, None),
          oracle_cues(base, 0, None))
    base2 = [(1000, 2500), (3000, 4000)]
    mid2 = port_cues(base2, 0, "2")
    mid2_items = [tuple(map(int, ln.split())) for ln in mid2.strip().split("\n")]
    check("cues round trip scale", port_cues(mid2_items, 0, "1/2"),
          oracle_cues(base2, 0, None))
    # Randomized differential battery (fixed seed: deterministic).
    rng = random.Random(20261231)
    scale_pool = [
        "2", "1/2", "0.5", "1.0427083", "3125/2997", "2997/3125", "0.1",
        "3/7", "25/24", "1.001", "0.999", "7", "1/3", "0.000001", "1000",
        "123456.789012345678", "0.0009765625", "59.94", "23.976",
    ]
    n = 0
    for combo in range(300):
        scale = rng.choice(scale_pool)
        shift = rng.randint(-100000, 100000)
        items = []
        for _ in range(40):
            start = rng.randint(0, 10**8)
            items.append((start, start + rng.randint(0, 10000)))
        run_cue_case(f"cues random {combo}", items, shift, scale)
        n += 1
    # Negative-start cues: outside the parser's reach but inside the
    # function's arithmetic domain (the signed path of the port).
    for combo in range(30):
        scale = rng.choice(scale_pool)
        shift = rng.randint(-5000, 5000)
        items = []
        for _ in range(20):
            start = rng.randint(-100000, 100000)
            items.append((start, start + rng.randint(0, 5000)))
        run_cue_case(f"cues random signed {combo}", items, shift, scale)
        n += 1
    # Wide-path stress: big ms with the big factor.
    run_cue_case(
        "cues wide", [(1000000, 2000000), (10**12, 10**12 + 999)],
        0, "123456.789012345678",
    )
    return len(golden) + 2 + n + 1


SAMPLE_SRT = (
    "1\n00:00:01,000 --> 00:00:02,500\nHello there.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSecond line here.\n"
)


def oracle_file(content: str, shift: int, scale: str | None, tmp: Path) -> bytes:
    src = tmp / "in.srt"
    src.write_text(content, encoding="utf-8")
    factor = None if scale is None else Fraction(scale)
    result = SubtitleService().process_subtitles(
        str(src), do_clean=False, shift_ms=shift, scale_factor=factor
    )
    assert result.success
    return result.output_content.encode("utf-8")


def port_file(content: str, shift: int, scale: str | None, tmp: Path) -> bytes:
    src = tmp / "in.srt"
    out = tmp / "out.srt"
    src.write_bytes(content.encode("utf-8"))
    if out.exists():
        out.unlink()
    proc = subprocess.run(
        [str(BIN), "apply", str(src), str(out), str(shift),
         scale if scale is not None else "none"],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0 or not out.exists():
        return f"<exit {proc.returncode}: {proc.stderr.strip()[:120]}>".encode()
    return out.read_bytes()


def generated_file(rng: random.Random, cues: int) -> str:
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


def battery_files(tmp: Path) -> int:
    cases = [
        ("golden shift 1500", SAMPLE_SRT, 1500, None),
        ("golden shift 250", SAMPLE_SRT, 250, None),
        ("golden shift+scale", SAMPLE_SRT, 1500, "2"),
        ("golden fps file", "1\n00:00:23,976 --> 00:00:47,952\nHello there.\n",
         0, "3125/2997"),
        ("preamble junk", "NOTES about this file\n\n" + SAMPLE_SRT, 100, None),
        ("reversed cue dropped",
         "1\n00:00:05,000 --> 00:00:04,000\nBackwards.\n\n"
         "2\n00:00:06,000 --> 00:00:07,000\nForward.\n", 0, "2"),
        ("empty-text cue dropped",
         "1\n00:00:01,000 --> 00:00:02,000\n\n"
         "2\n00:00:03,000 --> 00:00:04,000\nReal.\n", -500, None),
        ("multi-paragraph cue",
         "1\n00:00:01,000 --> 00:00:04,000\nFirst para.\n\nstill same cue\n\n"
         "2\n00:00:05,000 --> 00:00:06,000\nNext.\n", 250, None),
        ("past 100 hours",
         "1\n101:00:00,000 --> 101:00:01,500\nFar future.\n", 1000, "1/2"),
        ("no trailing newline",
         "1\n00:00:01,000 --> 00:00:02,500\nHello there.", 500, None),
    ]
    rng = random.Random(777)
    for n in (1, 3, 17, 250):
        cases.append((f"generated {n} cues", generated_file(rng, n),
                      rng.randint(-2000, 2000),
                      rng.choice(["2", "1/2", "3125/2997", "0.5"])))
    for name, content, shift, scale in cases:
        got = port_file(content, shift, scale, tmp)
        want = oracle_file(content, shift, scale, tmp)
        if got != want:
            FAILURES.append(f"file {name}: bytes differ "
                            f"(port {len(got)} B, oracle {len(want)} B)")
    return len(cases)


def bench() -> dict:
    rng = random.Random(4242)
    cues = []
    t = 0
    for _ in range(200000):
        start = t + rng.randint(0, 2000)
        end = start + rng.randint(200, 3000)
        t = end
        cues.append((start, end))
    shift, scale = 1234, "3125/2997"
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cue_file = tmp / "cues.txt"
        cue_file.write_text("".join(f"{s} {e}\n" for s, e in cues), encoding="utf-8")
        proc = subprocess.run(
            [str(BIN), "benchcues", str(cue_file), str(shift), scale, "9"],
            capture_output=True, text=True, check=True,
        )
        blood_line = proc.stdout.strip()
        blood_ns = int(blood_line.split()[0].split("=")[1])
        blood_checksum = int(blood_line.split()[2].split("=")[1])
        # Python oracle, in-process, same items.
        service = SubtitleService()
        items = [
            SubtitleItem(index=i + 1, start_ms=s, end_ms=e, text="cue")
            for i, (s, e) in enumerate(cues)
        ]
        factor = Fraction(scale)
        durations = []
        out_items = None
        for _ in range(9):
            t0 = time.perf_counter_ns()
            out_items = service.retime_subtitles(items, shift_ms=shift, scale=factor)
            durations.append(time.perf_counter_ns() - t0)
        py_ns = int(statistics.median(durations))
        py_checksum = sum(it.start_ms + it.end_ms for it in out_items)
        assert py_checksum == blood_checksum, (py_checksum, blood_checksum)
        # Wall clock, file to file, 20k cues.
        content = generated_file(random.Random(99), 20000)
        src = tmp / "big.srt"
        src.write_text(content, encoding="utf-8")

        def wall_port() -> float:
            t0 = time.perf_counter()
            subprocess.run(
                [str(BIN), "apply", str(src), str(tmp / "o.srt"), "1500", "2"],
                check=True, capture_output=True,
            )
            return time.perf_counter() - t0

        driver = tmp / "driver.py"
        driver.write_text(
            "import sys\n"
            f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
            "from fractions import Fraction\n"
            "from application.services.subtitle_service import SubtitleService\n"
            f"r = SubtitleService().process_subtitles({str(src)!r}, "
            "do_clean=False, shift_ms=1500, scale_factor=Fraction(2, 1))\n"
            "assert r.success\n",
            encoding="utf-8",
        )

        def wall_python() -> float:
            t0 = time.perf_counter()
            subprocess.run([sys.executable, str(driver)], check=True,
                           capture_output=True)
            return time.perf_counter() - t0

        port_walls = sorted(wall_port() for _ in range(7))
        py_walls = sorted(wall_python() for _ in range(7))
        return {
            "core_cues": len(cues),
            "core_blood_median_ms": round(blood_ns / 1e6, 3),
            "core_python_median_ms": round(py_ns / 1e6, 3),
            "core_checksum_equal": True,
            "wall_cues": 20000,
            "wall_blood_median_s": round(port_walls[3], 3),
            "wall_python_median_s": round(py_walls[3], 3),
        }


def main() -> int:
    if not BIN.exists():
        print(f"port binary missing: {BIN} (run: blood build --release)")
        return 2
    counts = {}
    counts["factors"] = battery_factors()
    counts["fps"] = battery_fps()
    counts["cues"] = battery_cues()
    with tempfile.TemporaryDirectory() as td:
        counts["files"] = battery_files(Path(td))
    report = {"counts": counts, "failures": FAILURES, "boundary": BOUNDARY}
    if "--bench" in sys.argv:
        report["bench"] = bench()
    (HERE / "parity_d1.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(counts, indent=2))
    for line in BOUNDARY:
        print(f"boundary: {line}")
    if FAILURES:
        for line in FAILURES[:20]:
            print(f"FAIL: {line}")
        print(f"{len(FAILURES)} parity failures")
        return 1
    print("D1 parity: all in-domain cases byte-identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
