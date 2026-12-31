#!/usr/bin/env python3
"""D3 merge/split spike harness: parity battery + benchmark vs the oracle.

The oracle is the D3 Python service (merge_split_service.py). Its root
is taken from SRT4U_ORACLE_ROOT, defaulting to the D3 worktree; after
the piece merges, re-run with the main checkout as the root to
re-verify parity against the merged Python.

Run:  python3.14 harness.py [--bench]
Writes parity_d3.json next to this file; exit 1 on any failure.
"""

from __future__ import annotations

import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORACLE_ROOT = Path(
    os.environ.get("SRT4U_ORACLE_ROOT", str(Path.home() / "workspace" / "SRT4U-d3"))
)
sys.path.insert(0, str(ORACLE_ROOT))

from application.services.merge_split_service import (  # noqa: E402
    MergeSplitError,
    MergeSplitService,
    parse_split_time,
)
from application.services.subtitle_service import SubtitleService  # noqa: E402

BIN = HERE / "d3merge"
FAILURES: list[str] = []

SAMPLE_A = (
    "1\n00:00:01,000 --> 00:00:02,500\nHello there.\n\n"
    "2\n00:00:03,000 --> 00:00:04,000\nSecond line here.\n"
)
SAMPLE_B = (
    "1\n00:00:00,500 --> 00:00:01,500\nBee one.\n\n"
    "2\n00:00:02,000 --> 00:00:03,250\nBee two.\n"
)
SAMPLE_C = "1\n00:00:01,000 --> 00:00:02,000\nCee one.\n"
VTT_A = (
    "WEBVTT\n\n"
    "1\n00:00:01.000 --> 00:00:02.500\nHello there.\n\n"
    "2\n00:00:03.000 --> 00:00:04.000\nSecond line here.\n"
)
VTT_B = "WEBVTT\n\n1\n00:00:00.500 --> 00:00:01.500\nBee one.\n"
UNORDERED = (
    "1\n00:00:03,000 --> 00:00:04,000\nLate cue.\n\n"
    "2\n00:00:01,000 --> 00:00:02,000\nEarly cue.\n"
)
WITH_REVERSED = (
    "1\n00:00:01,000 --> 00:00:02,000\nGood one.\n\n"
    "2\n00:00:03,000 --> 00:00:02,500\nReversed cue.\n\n"
    "3\n00:00:04,000 --> 00:00:05,000\nGood two.\n"
)
ALL_REVERSED = "1\n00:00:03,000 --> 00:00:02,500\nOnly reversed.\n"
SAME_START = (
    "1\n00:00:01,000 --> 00:00:02,000\nSame start one.\n\n"
    "2\n00:00:01,000 --> 00:00:03,000\nSame start two.\n"
)
VTT_FANCY = (
    "WEBVTT - fancy header\n\n"
    "NOTE this is a note\n00:00:09.000 --> 00:00:10.000 not a cue\n\n"
    "cue-identifier-1\n00:00:01.000 --> 00:00:02.500 line:80% align:middle\n"
    "Styled text.\n\n"
    "2\n01:30.500 --> 02:00.000\nHourless cue.\n"
)
OVERLAP = (
    "1\n00:00:00,000 --> 00:00:05,000\nLong cue.\n\n"
    "2\n00:00:04,000 --> 00:00:06,000\nOverlapping cue.\n"
)


def kinds_csv(kinds: list[str]) -> str:
    return ",".join(kinds) if kinds else "-"


def oracle_merge(inputs: list[str], output: str | None) -> tuple[str, dict[str, bytes]]:
    service = MergeSplitService()
    try:
        result = service.merge(inputs, output_path=output)
    except MergeSplitError as exc:
        return f"ERROR {exc.error_type} {exc}", {}
    line = (
        f"OK format={result.output_format} cues={result.cue_count} "
        f"issues={result.parse_issue_count} kinds={kinds_csv(result.parse_issue_kinds)} "
        f"out={result.output_path}"
    )
    data = {result.output_path: Path(result.output_path).read_bytes()}
    Path(result.output_path).unlink()
    return line, data


def oracle_split(
    source: str,
    *,
    at_ms: int | None = None,
    cue_count: int | None = None,
    part1: str | None = None,
    part2: str | None = None,
) -> tuple[str, dict[str, bytes]]:
    service = MergeSplitService()
    try:
        result = service.split(
            source, at_ms=at_ms, cue_count=cue_count,
            part1_path=part1, part2_path=part2,
        )
    except MergeSplitError as exc:
        return f"ERROR {exc.error_type} {exc}", {}
    line = (
        f"OK format={result.output_format} part1={result.part1_cues} "
        f"part2={result.part2_cues} cut_offset={result.cut_offset_ms} "
        f"issues={result.parse_issue_count} kinds={kinds_csv(result.parse_issue_kinds)} "
        f"p1={result.part1_path} p2={result.part2_path}"
    )
    data = {
        result.part1_path: Path(result.part1_path).read_bytes(),
        result.part2_path: Path(result.part2_path).read_bytes(),
    }
    Path(result.part1_path).unlink()
    Path(result.part2_path).unlink()
    return line, data


def oracle_split_at_string(
    source: str, text: str, part1: str | None, part2: str | None
) -> tuple[str, dict[str, bytes]]:
    try:
        at_ms = parse_split_time(text)
    except ValueError:
        return "ERROR invalid_split_time", {}
    return oracle_split(source, at_ms=at_ms, part1=part1, part2=part2)


def run_port(*args: str, cwd: Path) -> str:
    proc = subprocess.run(
        [str(BIN), *args], capture_output=True, text=True, cwd=str(cwd), check=False
    )
    if proc.returncode != 0:
        return f"<exit {proc.returncode}: {proc.stderr.strip()[:160]}>"
    return proc.stdout.strip()


def port_outputs(paths: list[str]) -> dict[str, bytes]:
    data = {}
    for path in paths:
        data[path] = Path(path).read_bytes()
        Path(path).unlink()
    return data


def compare(name: str, oracle: tuple[str, dict[str, bytes]],
            port_line: str, port_data: dict[str, bytes]) -> None:
    o_line, o_data = oracle
    if port_line != o_line:
        FAILURES.append(f"{name}: line got {port_line!r} want {o_line!r}")
        return
    if port_data != o_data:
        keys = set(port_data) | set(o_data)
        diff = [k for k in keys if port_data.get(k) != o_data.get(k)]
        FAILURES.append(f"{name}: output bytes differ for {diff}")


def merge_case(name: str, files: dict[str, bytes], inputs: list[str],
               output: str | None, tmp: Path) -> None:
    for fname, content in files.items():
        (tmp / fname).write_bytes(content)
    in_paths = [str(tmp / i) for i in inputs]
    out_path = str(tmp / output) if output else None
    oracle = oracle_merge(in_paths, out_path)
    args = ["merge", out_path if out_path else "-"] + in_paths
    line = run_port(*args, cwd=tmp)
    data = port_outputs([oracle[0].rsplit("out=", 1)[1]]) if line.startswith("OK") else {}
    compare(name, oracle, line, data)


def split_case(name: str, files: dict[str, bytes], source: str, port_args: list[str],
               oracle_kwargs: dict, tmp: Path, *, at_string: str | None = None) -> None:
    for fname, content in files.items():
        (tmp / fname).write_bytes(content)
    src = str(tmp / source)
    oracle_kwargs = dict(oracle_kwargs)
    for key in ("part1", "part2"):
        value = oracle_kwargs.get(key)
        if value == "SELF":
            oracle_kwargs[key] = src
        elif isinstance(value, str) and value.startswith("TMP/"):
            oracle_kwargs[key] = str(tmp / value[4:])
    if at_string is not None:
        p1 = oracle_kwargs.get("part1")
        p2 = oracle_kwargs.get("part2")
        oracle = oracle_split_at_string(src, at_string, p1, p2)
    else:
        oracle = oracle_split(src, **oracle_kwargs)
    args = [a.replace("{src}", src).replace("{tmp}", str(tmp)) for a in port_args]
    line = run_port(*args, cwd=tmp)
    data = {}
    if line.startswith("OK"):
        parts = line.rsplit("p1=", 1)[1].split(" p2=")
        data = port_outputs([parts[0], parts[1]])
    compare(name, oracle, line, data)


def battery_merge(tmp: Path) -> int:
    a = SAMPLE_A.encode()
    b = SAMPLE_B.encode()
    cases = 0

    def run(name, files, inputs, output=None):
        nonlocal cases
        merge_case(name, files, inputs, output, tmp)
        cases += 1

    run("merge A+B default", {"a.srt": a, "b.srt": b}, ["a.srt", "b.srt"])
    run("merge A+B explicit", {"a.srt": a, "b.srt": b}, ["a.srt", "b.srt"], "out.srt")
    run("merge A+B+C", {"a.srt": a, "b.srt": b, "c.srt": SAMPLE_C.encode()},
        ["a.srt", "b.srt", "c.srt"])
    run("merge B+A", {"a.srt": a, "b.srt": b}, ["b.srt", "a.srt"])
    run("merge VTT", {"a.vtt": VTT_A.encode(), "b.vtt": VTT_B.encode()}, ["a.vtt", "b.vtt"])
    run("merge mixed", {"a.srt": a, "b.vtt": VTT_B.encode()}, ["a.srt", "b.vtt"])
    run("merge ass", {"a.srt": a, "x.ass": b"[Script Info]\nTitle: x\n\n[Events]\n"},
        ["a.srt", "x.ass"])
    run("merge txt", {"a.srt": a, "x.txt": "just some prose\nwith two lines\n".encode()},
        ["a.srt", "x.txt"])
    run("merge missing", {"a.srt": a}, ["a.srt", "ghost.srt"])
    run("merge single", {"a.srt": a}, ["a.srt"])
    run("merge overwrite input", {"a.srt": a, "b.srt": b}, ["a.srt", "b.srt"], "b.srt")
    run("merge broken", {"a.srt": a, "bad.srt": "this is not a subtitle file\n".encode()},
        ["a.srt", "bad.srt"])
    run("merge empty contributor",
        {"a.srt": a, "e.srt": b"", "b.srt": b}, ["a.srt", "e.srt", "b.srt"])
    run("merge unordered", {"a.srt": UNORDERED.encode(), "b.srt": b}, ["b.srt", "a.srt"])
    run("merge same start", {"a.srt": SAME_START.encode(), "b.srt": b}, ["a.srt", "b.srt"])
    run("merge reversed issues", {"a.srt": WITH_REVERSED.encode(), "c.srt": SAMPLE_C.encode()},
        ["a.srt", "c.srt"])
    run("merge all-reversed second", {"a.srt": a, "r.srt": ALL_REVERSED.encode()},
        ["a.srt", "r.srt"])
    run("merge extensionless vtt", {"m1": VTT_A.encode(), "m2": VTT_B.encode()}, ["m1", "m2"])
    run("merge sniffed srt", {"m1.data": a, "m2.data": b}, ["m1.data", "m2.data"])
    run("merge utf8 bom", {"a.srt": b"\xef\xbb\xbf" + a, "b.srt": b}, ["a.srt", "b.srt"])
    run("merge utf16le bom",
        {"a.srt": b"\xff\xfe" + SAMPLE_A.encode("utf-16-le"), "b.srt": b},
        ["a.srt", "b.srt"])
    run("merge cp1252",
        {"a.srt": "1\n00:00:01,000 --> 00:00:02,500\n\x93Hola\x94 caf\xe9.\n".encode("latin-1"),
         "b.srt": b}, ["a.srt", "b.srt"])
    run("merge crlf", {"a.srt": SAMPLE_A.replace("\n", "\r\n").encode(), "b.srt": b},
        ["a.srt", "b.srt"])
    run("merge invalid utf8 ff",
        {"a.srt": b"1\n00:00:01,000 --> 00:00:02,500\nBad \xff byte.\n", "b.srt": b},
        ["a.srt", "b.srt"])
    run("merge truncated utf8 seq",
        {"a.srt": b"1\n00:00:01,000 --> 00:00:02,500\nCut \xe2\x82 here.\n", "b.srt": b},
        ["a.srt", "b.srt"])
    run("merge vtt fancy", {"a.vtt": VTT_FANCY.encode(), "b.vtt": VTT_B.encode()},
        ["a.vtt", "b.vtt"])
    run("merge empty vtt contributor",
        {"a.vtt": VTT_A.encode(), "e.vtt": b"WEBVTT\n", "b.vtt": VTT_B.encode()},
        ["a.vtt", "e.vtt", "b.vtt"])
    return cases


def battery_split(tmp: Path) -> int:
    a = SAMPLE_A.encode()
    cases = 0

    def run(name, files, source, port_args, kwargs, at_string=None):
        nonlocal cases
        split_case(name, files, source, port_args, kwargs, tmp, at_string=at_string)
        cases += 1

    run("split count 1", {"movie.srt": a}, "movie.srt",
        ["split-count", "{src}", "1", "-", "-"], {"cue_count": 1})
    for bad in (0, -1, 2, 3):
        run(f"split count {bad}", {"movie.srt": a}, "movie.srt",
            ["split-count", "{src}", str(bad), "-", "-"], {"cue_count": bad})
    run("split time straddle", {"movie.srt": a}, "movie.srt",
        ["split-at-ms", "{src}", "3500", "-", "-"], {"at_ms": 3500})
    run("split time 3000", {"movie.srt": a}, "movie.srt",
        ["split-at-ms", "{src}", "3000", "-", "-"], {"at_ms": 3000})
    run("split time 500 empty part1", {"movie.srt": a}, "movie.srt",
        ["split-at-ms", "{src}", "500", "-", "-"], {"at_ms": 500})
    run("split time 60000 empty part2", {"movie.srt": a}, "movie.srt",
        ["split-at-ms", "{src}", "60000", "-", "-"], {"at_ms": 60000})
    run("split vtt time", {"movie.vtt": VTT_A.encode()}, "movie.vtt",
        ["split-at-ms", "{src}", "3000", "-", "-"], {"at_ms": 3000})
    run("split none", {"movie.srt": a}, "movie.srt", ["split-none", "{src}"], {})
    run("split both", {"movie.srt": a}, "movie.srt",
        ["split-both", "{src}", "1000", "1"], {"at_ms": 1000, "cue_count": 1})
    run("split at negative", {"movie.srt": a}, "movie.srt",
        ["split-at-ms", "{src}", "-5", "-", "-"], {"at_ms": -5})
    run("split part1 is input", {"movie.srt": a}, "movie.srt",
        ["split-count", "{src}", "1", "{src}", "-"], {"cue_count": 1, "part1": "SELF"})
    run("split identical parts", {"movie.srt": a}, "movie.srt",
        ["split-count", "{src}", "1", "{tmp}/only.srt", "{tmp}/only.srt"],
        {"cue_count": 1, "part1": "TMP/only.srt", "part2": "TMP/only.srt"})
    run("split unordered time", {"movie.srt": UNORDERED.encode()}, "movie.srt",
        ["split-at-ms", "{src}", "2500", "-", "-"], {"at_ms": 2500})
    run("split unordered count", {"movie.srt": UNORDERED.encode()}, "movie.srt",
        ["split-count", "{src}", "1", "-", "-"], {"cue_count": 1})
    run("split reversed issues", {"movie.srt": WITH_REVERSED.encode()}, "movie.srt",
        ["split-count", "{src}", "1", "-", "-"], {"cue_count": 1})
    run("split empty vtt time", {"movie.vtt": b"WEBVTT\n"}, "movie.vtt",
        ["split-at-ms", "{src}", "3000", "-", "-"], {"at_ms": 3000})
    run("split empty vtt count", {"movie.vtt": b"WEBVTT\n"}, "movie.vtt",
        ["split-count", "{src}", "1", "-", "-"], {"cue_count": 1})
    run("split overlap negative rebase", {"movie.srt": OVERLAP.encode()}, "movie.srt",
        ["split-at-ms", "{src}", "4000", "-", "-"], {"at_ms": 4000})
    run("split at string clock", {"movie.srt": a}, "movie.srt",
        ["split-at", "{src}", "00:00:03,000", "-", "-"], {}, at_string="00:00:03,000")
    run("split at string bad", {"movie.srt": a}, "movie.srt",
        ["split-at", "{src}", "whenever", "-", "-"], {}, at_string="whenever")
    run("split at string bad clock", {"movie.srt": a}, "movie.srt",
        ["split-at", "{src}", "1:99:00", "-", "-"], {}, at_string="1:99:00")
    # Round trips: split, then merge the parts; both implementations
    # must produce byte-identical files at every step.
    for at in (1, 1000, 2500, 3000, 3500, 4000, 999999):
        (tmp / "movie.srt").write_bytes(a)
        src = str(tmp / "movie.srt")
        oracle = oracle_split(src, at_ms=at)
        line = run_port("split-at-ms", src, str(at), "-", "-", cwd=tmp)
        data = {}
        if line.startswith("OK"):
            parts = line.rsplit("p1=", 1)[1].split(" p2=")
            data = {p: Path(p).read_bytes() for p in parts}
            oracle_data = oracle[1]
            if data != oracle_data:
                FAILURES.append(f"round trip at={at}: split bytes differ")
            p1, p2 = parts
            o_line, o_data = oracle_merge([p1, p2], None)
            m_line = run_port("merge", "-", p1, p2, cwd=tmp)
            m_data = port_outputs([o_line.rsplit("out=", 1)[1]]) if m_line.startswith("OK") else {}
            compare(f"round trip merge at={at}", (o_line, o_data), m_line, m_data)
            for p in (p1, p2):
                if Path(p).exists():
                    Path(p).unlink()
        else:
            compare(f"round trip split at={at}", oracle, line, data)
        cases += 1
    return cases


def battery_paths(tmp: Path) -> int:
    """Path-identity cases from the fresh-critique round: the oracle
    compares outputs and inputs through os.path.realpath, so relative/
    absolute mixes and symlinks that name an input must refuse on both
    sides — and the guarded input bytes must survive the port's run."""
    cases = 0
    real = tmp / "real"
    real.mkdir()
    (tmp / "sub").mkdir()
    a_bytes = SAMPLE_A.encode()
    b_bytes = SAMPLE_B.encode()
    (real / "a.srt").write_bytes(a_bytes)
    (real / "b.srt").write_bytes(b_bytes)
    (tmp / "a.srt").write_bytes(a_bytes)
    (tmp / "b.srt").write_bytes(b_bytes)
    os.symlink(real, tmp / "linkdir")
    os.symlink(real / "a.srt", tmp / "linkfile.srt")
    abs_a = str(real / "a.srt")
    abs_b = str(real / "b.srt")
    tmp_a = str(tmp / "a.srt")
    tmp_b = str(tmp / "b.srt")

    def guard(path: str, want: bytes, *, link: bool = False) -> None:
        if Path(path).read_bytes() != want:
            FAILURES.append(f"paths: guarded input changed on disk: {path}")
        if link and not os.path.islink(path):
            FAILURES.append(f"paths: symlink replaced: {path}")

    def merge_in(name, cwd, inputs, output, guarded=None, *, link=False):
        nonlocal cases
        old = os.getcwd()
        os.chdir(cwd)
        try:
            oracle = oracle_merge(inputs, output)
        finally:
            os.chdir(old)
        line = run_port("merge", output if output else "-", *inputs, cwd=cwd)
        data = port_outputs([oracle[0].rsplit("out=", 1)[1]]) if line.startswith("OK") else {}
        compare(name, oracle, line, data)
        if guarded is not None:
            guard(guarded[0], guarded[1], link=link)
        cases += 1

    def split_in(name, cwd, source, kwargs, port_args, guarded=None):
        nonlocal cases
        old = os.getcwd()
        os.chdir(cwd)
        try:
            oracle = oracle_split(source, **kwargs)
        finally:
            os.chdir(old)
        args = [a.replace("{src}", source) for a in port_args]
        line = run_port(*args, cwd=cwd)
        data = {}
        if line.startswith("OK"):
            parts = line.rsplit("p1=", 1)[1].split(" p2=")
            data = port_outputs([parts[0], parts[1]])
        compare(name, oracle, line, data)
        if guarded is not None:
            guard(*guarded)
        cases += 1

    merge_in("paths merge rel output names abs input", real,
             [abs_a, abs_b], "a.srt", guarded=(abs_a, a_bytes))
    merge_in("paths merge symlink output", tmp,
             [abs_a, abs_b], str(tmp / "linkfile.srt"),
             guarded=(str(tmp / "linkfile.srt"), a_bytes), link=True)
    merge_in("paths merge output through linkdir", tmp,
             [abs_a, abs_b], str(tmp / "linkdir" / "out.srt"))
    merge_in("paths merge dotdot output", tmp,
             [tmp_a, tmp_b], "sub/../a.srt", guarded=(tmp_a, a_bytes))
    merge_in("paths merge dot-slash output", tmp,
             [tmp_a, tmp_b], "./a.srt", guarded=(tmp_a, a_bytes))
    merge_in("paths merge double-slash output", tmp,
             [tmp_a, tmp_b], f"{tmp}//a.srt", guarded=(tmp_a, a_bytes))

    split_in("paths split part1 rel names input", real, abs_a,
             {"cue_count": 1, "part1": "a.srt"},
             ["split-count", "{src}", "1", "a.srt", "-"],
             guarded=(abs_a, a_bytes))
    split_in("paths split part1 rel equals part2 abs", real, abs_a,
             {"cue_count": 1, "part1": "out.srt", "part2": str(real / "out.srt")},
             ["split-count", "{src}", "1", "out.srt", str(real / "out.srt")])
    split_in("paths split part2 symlink to input", tmp, abs_a,
             {"cue_count": 1, "part2": str(tmp / "linkfile.srt")},
             ["split-count", "{src}", "1", "-", str(tmp / "linkfile.srt")],
             guarded=(abs_a, a_bytes))
    split_in("paths split parts through linkdir", tmp, abs_a,
             {"cue_count": 1, "part1": str(tmp / "linkdir" / "p1.srt"),
              "part2": str(tmp / "linkdir" / "p2.srt")},
             ["split-count", "{src}", "1", str(tmp / "linkdir" / "p1.srt"),
              str(tmp / "linkdir" / "p2.srt")])
    return cases


def battery_parsetime() -> int:
    good = {
        "00:01:30.500": 90500, "01:30,500": 90500, "90": 90000, "90.5": 90500,
        "0": 0, "0.001": 1, "1:30": 90000, "00:01:30.": 90000, " 90.5 ": 90500,
        "90.050": 90050, "2:00:00.000": 7200000, "00:00:00.001": 1,
        "100": 100000, "0.000": 0,
    }
    bad = ["", "abc", "-5", "0.0001", "1:99:00", "1/2", "1e3", "1_0", "+90",
           "1e-3", ".5", "90.", "1:2:3:4", "12:34:56.7890", "90.0001", "1 :30"]
    n = 0
    for text, want_ms in good.items():
        try:
            got_ms = parse_split_time(text)
        except ValueError:
            got_ms = None
        if got_ms != want_ms:
            FAILURES.append(f"oracle sanity parsetime {text!r}: {got_ms} != {want_ms}")
        line = run_port("parsetime", text, cwd=HERE)
        want = f"OK {want_ms}"
        if line != want:
            FAILURES.append(f"parsetime {text!r}: got {line!r} want {want!r}")
        n += 1
    for text in bad:
        try:
            parse_split_time(text)
            FAILURES.append(f"oracle sanity parsetime bad {text!r}: accepted")
        except ValueError:
            pass
        line = run_port("parsetime", text, cwd=HERE)
        if line != "ERROR":
            FAILURES.append(f"parsetime bad {text!r}: got {line!r} want 'ERROR'")
        n += 1
    return n


def gen_srt(rng: random.Random, cues: int, *, issues: bool = False) -> str:
    blocks = []
    t = 0
    for i in range(cues):
        start = t + rng.randint(0, 4000)
        end = start + rng.randint(0, 4000)
        t = start + rng.randint(0, 2000)
        if issues and i % 11 == 5:
            end = start - 1  # reversed: the parser drops it, both sides
        h1, rem = divmod(start, 3600000)
        m1, rem = divmod(rem, 60000)
        s1, ms1 = divmod(rem, 1000)
        h2, rem = divmod(max(end, 0), 3600000)
        m2, rem = divmod(rem, 60000)
        s2, ms2 = divmod(rem, 1000)
        text = f"Cue {i + 1} señal ♪"
        if i % 6 == 2:
            text += "\nsegunda línea"
        blocks.append(
            f"{i + 1}\n{h1:02d}:{m1:02d}:{s1:02d},{ms1:03d} --> "
            f"{h2:02d}:{m2:02d}:{s2:02d},{ms2:03d}\n{text}\n"
        )
    return "\n".join(blocks) + "\n"


def gen_vtt(rng: random.Random, cues: int) -> str:
    parts = ["WEBVTT\n"]
    t = 0
    for i in range(cues):
        start = t + rng.randint(0, 4000)
        end = start + rng.randint(200, 4000)
        t = end
        def fmt(ms: int) -> str:
            h, rem = divmod(ms, 3600000)
            m, rem = divmod(rem, 60000)
            s, msr = divmod(rem, 1000)
            if h:
                return f"{h:02d}:{m:02d}:{s:02d}.{msr:03d}"
            return f"{m:02d}:{s:02d}.{msr:03d}"
        extra = " line:80%" if i % 5 == 1 else ""
        ident = f"cue-{i + 1}\n" if i % 3 == 0 else ""
        parts.append(f"{ident}{fmt(start)} --> {fmt(end)}{extra}\nText {i + 1}\n")
        if i % 7 == 3:
            parts.append("NOTE a note block\nwith a second line\n")
    return "\n".join(parts) + "\n"


def battery_random(tmp: Path) -> int:
    rng = random.Random(20261231)
    n = 0
    for trial in range(90):
        fmt = rng.choice(["srt", "vtt"])
        files = {}
        names = []
        for k in range(rng.choice([2, 2, 3])):
            name = f"f{k}.{fmt}"
            if fmt == "srt":
                content = gen_srt(rng, rng.randint(0, 30), issues=True)
            else:
                content = gen_vtt(rng, rng.randint(0, 30))
            files[name] = content.encode()
            names.append(name)
        merge_case(f"random merge {trial}", files, names, None, tmp)
        n += 1
    for trial in range(60):
        fmt = rng.choice(["srt", "vtt"])
        if fmt == "srt":
            content = gen_srt(rng, rng.randint(1, 40), issues=True).encode()
        else:
            content = gen_vtt(rng, rng.randint(1, 40)).encode()
        name = f"one.{fmt}"
        mode = rng.choice(["time", "count"])
        if mode == "time":
            at = rng.randint(0, 120000)
            split_case(f"random split time {trial}", {name: content}, name,
                       ["split-at-ms", "{src}", str(at), "-", "-"], {"at_ms": at}, tmp)
        else:
            count = rng.randint(-1, 45)
            split_case(f"random split count {trial}", {name: content}, name,
                       ["split-count", "{src}", str(count), "-", "-"],
                       {"cue_count": count}, tmp)
        n += 1
    return n


def fix_self_paths(tmp: Path) -> None:
    """The 'split part1 is input' case needs the real source path in the
    oracle kwargs; handled inline in battery_split via placeholders."""
    pass


def bench() -> dict:
    rng = random.Random(31337)
    contents = [gen_srt(rng, 20000) for _ in range(3)]
    service = SubtitleService()
    parsed = [service.parse_subtitles(c, "srt") for c in contents]
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        paths = []
        for i, content in enumerate(contents):
            p = tmp / f"big{i}.srt"
            p.write_text(content, encoding="utf-8")
            paths.append(str(p))
        proc = subprocess.run(
            [str(BIN), "benchmerge", "9", *paths],
            capture_output=True, text=True, check=True,
        )
        blood = proc.stdout.strip()
        blood_ns = int(blood.split()[0].split("=")[1])
        blood_probe = int(blood.split()[2].split("=")[1])

        from application.services.merge_split_service import _shifted

        durations = []
        probe = None
        for _ in range(9):
            t0 = time.perf_counter_ns()
            merged = []
            offset = 0
            for items in parsed:
                merged.extend(_shifted(it, offset) for it in items)
                if items:
                    offset += items[-1].end_ms
            rendered = service.format_output(merged, "srt")
            durations.append(time.perf_counter_ns() - t0)
            probe = merged[0].start_ms + merged[-1].end_ms + len(merged)
        py_ns = int(statistics.median(durations))
        assert probe == blood_probe, (probe, blood_probe)
        # Split core.
        big = tmp / "big.srt"
        big.write_text(gen_srt(random.Random(777), 40000), encoding="utf-8")
        proc = subprocess.run(
            [str(BIN), "benchsplit", "9", str(big), "20000"],
            capture_output=True, text=True, check=True,
        )
        blood_s = proc.stdout.strip()
        blood_s_ns = int(blood_s.split()[0].split("=")[1])
        blood_s_probe = int(blood_s.split()[2].split("=")[1])
        items = service.parse_subtitles(big.read_text(encoding="utf-8"), "srt")
        durations = []
        s_probe = None
        for _ in range(9):
            t0 = time.perf_counter_ns()
            first, rest = items[:20000], items[20000:]
            cut = first[-1].end_ms if first else 0
            second = [_shifted(it, -cut) for it in rest]
            r1 = service.format_output(first, "srt")
            r2 = service.format_output(second, "srt")
            durations.append(time.perf_counter_ns() - t0)
            s_probe = cut + len(second)
        py_s_ns = int(statistics.median(durations))
        assert s_probe == blood_s_probe, (s_probe, blood_s_probe)
        # Wall clock, full service (IO + parse + transform + write).
        def wall_port() -> float:
            t0 = time.perf_counter()
            subprocess.run([str(BIN), "merge", str(tmp / "w.srt"), *paths],
                           check=True, capture_output=True)
            return time.perf_counter() - t0

        driver = tmp / "driver.py"
        driver.write_text(
            "import sys\n"
            f"sys.path.insert(0, {str(ORACLE_ROOT)!r})\n"
            "from application.services.merge_split_service import MergeSplitService\n"
            f"MergeSplitService().merge({paths!r}, output_path={str(tmp / 'w2.srt')!r})\n",
            encoding="utf-8",
        )

        def wall_python() -> float:
            t0 = time.perf_counter()
            subprocess.run([sys.executable, str(driver)], check=True, capture_output=True)
            return time.perf_counter() - t0

        port_walls = sorted(wall_port() for _ in range(7))
        py_walls = sorted(wall_python() for _ in range(7))
        return {
            "merge_core_cues": 60000,
            "merge_core_blood_median_ms": round(blood_ns / 1e6, 3),
            "merge_core_python_median_ms": round(py_ns / 1e6, 3),
            "split_core_cues": 40000,
            "split_core_blood_median_ms": round(blood_s_ns / 1e6, 3),
            "split_core_python_median_ms": round(py_s_ns / 1e6, 3),
            "merge_wall_blood_median_s": round(port_walls[3], 3),
            "merge_wall_python_median_s": round(py_walls[3], 3),
        }


def main() -> int:
    if not BIN.exists():
        print(f"port binary missing: {BIN} (run: blood build --release)")
        return 2
    # Patch the two placeholder cases in battery_split before running:
    # they need concrete paths, resolved there against the temp dir.
    counts = {}
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        counts["merge"] = battery_merge(tmp)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        counts["split"] = battery_split(tmp)
    with tempfile.TemporaryDirectory() as td:
        counts["paths"] = battery_paths(Path(td))
    counts["parsetime"] = battery_parsetime()
    with tempfile.TemporaryDirectory() as td:
        counts["random"] = battery_random(Path(td))
    report = {"oracle_root": str(ORACLE_ROOT), "counts": counts, "failures": FAILURES}
    if "--bench" in sys.argv:
        report["bench"] = bench()
    (HERE / "parity_d3.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(counts, indent=2))
    if FAILURES:
        for line in FAILURES[:25]:
            print(f"FAIL: {line}")
        print(f"{len(FAILURES)} parity failures")
        return 1
    print("D3 parity: all cases byte-identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
