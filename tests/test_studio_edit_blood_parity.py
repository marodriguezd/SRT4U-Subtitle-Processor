"""Parity battery: the Python oracle vs the Blood D4 edit port.

Like the D1/D3 batteries: the oracle side runs the pure Python
functions with the tools binary hidden, so the service cannot
delegate and the comparison cannot be circular; the port side
drives the real ``srt4u-tools`` binary (built on demand) through
the same wire protocol the client uses. A lying binary (right
shape, wrong numbers) must fail this battery.
"""

from __future__ import annotations

import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ENGINE_DIR = REPO_ROOT / "engine"
BLOOD = Path.home() / ".blood" / "bin" / "blood"

from application.services import studio_edit_service as oracle  # noqa: E402
from application.services.studio_edit_service import (  # noqa: E402
    CueMatch,
    StudioEditError,
    StudioEditService,
    find_matches,
    find_next,
    nudge_cue,
    replace_all,
    replace_match,
    set_cue_times,
)
from application.services.subtitle_service import SubtitleItem  # noqa: E402

TEXTS = ["Hello world.", "Second cue here.", "Hello again, world."]
PAIRS = [(1000, 2000), (2500, 4000), (4500, 6000)]


@pytest.fixture(scope="module")
def tools_binary() -> Path:
    candidates = [
        REPO_ROOT / "assets" / "engine" / "srt4u-tools",
        ENGINE_DIR / "tools" / "tools",
    ]
    for candidate in candidates:
        if candidate.exists() and os.access(candidate, os.X_OK):
            return candidate
    if not BLOOD.exists():
        pytest.skip("Blood toolchain not installed")
    result = subprocess.run(
        [str(BLOOD), "build", "--release"],
        cwd=ENGINE_DIR / "tools",
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    built = ENGINE_DIR / "tools" / "tools"
    assert built.exists()
    return built


@pytest.fixture(autouse=True)
def _oracle_stays_python(monkeypatch: pytest.MonkeyPatch) -> None:
    # Hide every tools binary so the oracle can never delegate.
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")


def _items(pairs: list[tuple[int, int]], texts: list[str] | None = None) -> list:
    return [
        SubtitleItem(
            index=i + 1,
            start_ms=start,
            end_ms=end,
            text="" if texts is None else texts[i],
        )
        for i, (start, end) in enumerate(pairs)
    ]


def _text_items(texts: list[str]) -> list:
    pairs = [(i * 2000, i * 2000 + 1000) for i in range(len(texts))]
    return _items(pairs, texts)


def _run(binary: Path, args: list[str], payload: bytes) -> tuple[int, bytes]:
    proc = subprocess.run(
        [str(binary), *args],
        input=payload,
        capture_output=True,
        timeout=120,
    )
    return proc.returncode, proc.stdout


def _frame(texts: list[str]) -> bytes:
    out = b""
    for text in texts:
        data = text.encode("utf-8")
        out += f"{len(data)}\n".encode("ascii") + data
    return out


def _unframe(data: bytes, count: int) -> list[str]:
    texts: list[str] = []
    pos = 0
    for _ in range(count):
        newline = data.index(b"\n", pos)
        size = int(data[pos:newline])
        pos = newline + 1
        texts.append(data[pos : pos + size].decode("utf-8"))
        pos += size
    return texts


def _pairs_text(pairs: list[tuple[int, int]]) -> str:
    return "".join(f"{s} {e}\n" for s, e in pairs)


def _oracle_times(
    pairs: list[tuple[int, int]], index: int, start: int, end: int
) -> str:
    items = _items(pairs)
    try:
        moved = set_cue_times(items, index, start, end)
    except StudioEditError as exc:
        return f"ERROR {exc.error_type}\n"
    updated = list(pairs)
    updated[index] = (moved.start_ms, moved.end_ms)
    return "OK\n" + _pairs_text(updated)


def _oracle_nudge(pairs: list[tuple[int, int]], index: int, delta: int) -> str:
    items = _items(pairs)
    try:
        moved = nudge_cue(items, index, delta)
    except StudioEditError as exc:
        return f"ERROR {exc.error_type}\n"
    updated = list(pairs)
    updated[index] = (moved.start_ms, moved.end_ms)
    return "OK\n" + _pairs_text(updated)


def _port_times(
    binary: Path, mode: str, pairs: list[tuple[int, int]], args: list[str]
) -> str:
    payload = _pairs_text(pairs).encode("utf-8")
    rc, out = _run(binary, ["edit", mode, *args], payload)
    assert rc == 0
    return out.decode("utf-8")


def test_times_parity(tools_binary: Path) -> None:
    cases = [
        (1, 2600, 3900),
        (1, 2000, 4500),
        (0, 1500, 1500),
        (0, 1800, 1200),
        (0, -100, 900),
        (1, 1999, 3900),
        (1, 2600, 4501),
        (3, 0, 1),
        (-1, 0, 1),
        (2, 4600, 7000),
        (0, 0, 1),
    ]
    for index, start, end in cases:
        expected = _oracle_times(PAIRS, index, start, end)
        got = _port_times(
            tools_binary, "times", PAIRS, [str(index), str(start), str(end)]
        )
        assert got == expected, (index, start, end)


def test_times_parity_single_cue(tools_binary: Path) -> None:
    pairs = [(500, 1500)]
    for index, start, end in [(0, 600, 1400), (0, 500, 500), (0, -1, 10), (1, 0, 1)]:
        expected = _oracle_times(pairs, index, start, end)
        got = _port_times(
            tools_binary, "times", pairs, [str(index), str(start), str(end)]
        )
        assert got == expected, (index, start, end)


def test_nudge_parity(tools_binary: Path) -> None:
    for index, delta in [
        (1, 100),
        (1, -100),
        (1, 501),
        (1, -501),
        (0, -1001),
        (1, 500),
    ]:
        expected = _oracle_nudge(PAIRS, index, delta)
        got = _port_times(tools_binary, "nudge", PAIRS, [str(index), str(delta)])
        assert got == expected, (index, delta)


def test_times_parity_random(tools_binary: Path) -> None:
    rng = random.Random(20261231)
    for _ in range(60):
        count = rng.randint(1, 6)
        pairs = []
        cursor = 0
        for _i in range(count):
            start = cursor + rng.randint(0, 3000)
            end = start + rng.randint(1, 3000)
            pairs.append((start, end))
            cursor = end
        index = rng.randint(-1, count)
        new_start = rng.randint(-500, 20000)
        new_end = new_start + rng.randint(-500, 5000)
        expected = _oracle_times(pairs, index, new_start, new_end)
        got = _port_times(
            tools_binary,
            "times",
            pairs,
            [str(index), str(new_start), str(new_end)],
        )
        assert got == expected, (pairs, index, new_start, new_end)


def _oracle_findall(texts: list[str], query: str, case_sensitive: bool) -> str:
    matches = find_matches(_text_items(texts), query, case_sensitive)
    lines = "".join(f"M {m.cue_index} {m.offset} {m.length}\n" for m in matches)
    return lines + f"END {len(matches)}\n"


def _port_findall(
    binary: Path, texts: list[str], query: str, case_sensitive: bool
) -> str:
    payload = query.encode("utf-8") + b"\n" + f"{len(texts)}\n".encode() + _frame(texts)
    rc, out = _run(
        binary, ["edit", "findall", "cs" if case_sensitive else "ci"], payload
    )
    assert rc == 0
    return out.decode("utf-8")


def test_findall_parity(tools_binary: Path) -> None:
    cases = [
        (TEXTS, "Hello", True),
        (TEXTS, "hello", True),
        (TEXTS, "hello", False),
        (TEXTS, "", True),
        (TEXTS, "absent", False),
        (["Élève À la carte", "élève"], "ÉLÈVE", False),
        (["Élève À la carte"], "à", False),
        (["2×3 and 2x3"], "×", False),
        (["aaaa"], "aa", True),
        (["aaa"], "aa", True),
        (["Line one\nLine two"], "Line", True),
        ([], "Hello", True),
        (["", "x"], "x", True),
    ]
    for texts, query, case_sensitive in cases:
        expected = _oracle_findall(texts, query, case_sensitive)
        got = _port_findall(tools_binary, texts, query, case_sensitive)
        assert got == expected, (texts, query, case_sensitive)


def test_findall_parity_random(tools_binary: Path) -> None:
    rng = random.Random(4242)
    alphabet = "abABéÉ "
    for _ in range(40):
        texts = [
            "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
            for _ in range(rng.randint(1, 4))
        ]
        query = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 3)))
        case_sensitive = rng.random() < 0.5
        expected = _oracle_findall(texts, query, case_sensitive)
        got = _port_findall(tools_binary, texts, query, case_sensitive)
        assert got == expected, (texts, query, case_sensitive)


def test_findnext_parity(tools_binary: Path) -> None:
    items = _text_items(TEXTS)
    cases = [(0, 0), (0, 5), (2, 5), (2, 0), (9, 0), (-1, 0), (1, 3)]
    for after_cue, after_offset in cases:
        match = find_next(items, "Hello", True, after_cue, after_offset)
        expected = (
            "NOMATCH\n"
            if match is None
            else f"M {match.cue_index} {match.offset} {match.length}\n"
        )
        payload = b"Hello\n" + f"{len(TEXTS)}\n".encode() + _frame(TEXTS)
        rc, out = _run(
            tools_binary,
            ["edit", "findnext", "cs", str(after_cue), str(after_offset)],
            payload,
        )
        assert rc == 0
        assert out.decode("utf-8") == expected, (after_cue, after_offset)


def test_findnext_parity_no_match(tools_binary: Path) -> None:
    payload = b"absent\n" + f"{len(TEXTS)}\n".encode() + _frame(TEXTS)
    rc, out = _run(tools_binary, ["edit", "findnext", "cs", "0", "0"], payload)
    assert rc == 0
    assert out == b"NOMATCH\n"


def _oracle_replace_all(
    texts: list[str], query: str, replacement: str, case_sensitive: bool
) -> tuple[str, list[str]]:
    try:
        new_items, total = replace_all(
            _text_items(texts), query, replacement, case_sensitive
        )
    except StudioEditError as exc:
        return f"ERROR {exc.error_type}", []
    return f"OK {total}", [item.text for item in new_items]


def test_replace_all_parity(tools_binary: Path) -> None:
    cases = [
        (TEXTS, "world", "there", True),
        (["Hello HELLO hello"], "hello", "bye", False),
        (["abc"], "absent", "x", True),
        (["abc"], "", "x", True),
        (["Hello world."], "o", "", True),
        (["Élève"], "É", "E", True),
        (["one two one"], "one", "three four", True),
    ]
    for texts, query, replacement, case_sensitive in cases:
        head, expected_texts = _oracle_replace_all(
            texts, query, replacement, case_sensitive
        )
        payload = (
            query.encode("utf-8")
            + b"\n"
            + replacement.encode("utf-8")
            + b"\n"
            + f"{len(texts)}\n".encode()
            + _frame(texts)
        )
        rc, out = _run(
            tools_binary,
            ["edit", "replace-all", "cs" if case_sensitive else "ci"],
            payload,
        )
        assert rc == 0
        first, _, rest = out.partition(b"\n")
        assert first.decode("utf-8") == head, (texts, query, replacement)
        if not head.startswith("ERROR"):
            assert _unframe(rest, len(texts)) == expected_texts


def _check_replace_at(
    binary: Path, text: str, offset: int, length: int, replacement: str
) -> None:
    items = _text_items([text])
    probe = CueMatch(cue_index=0, offset=offset, length=length)
    try:
        expected: str | None = replace_match(items, probe, replacement)
        expected_line = "OK"
    except StudioEditError as exc:
        expected = None
        expected_line = f"ERROR {exc.error_type}"
    payload = replacement.encode("utf-8") + b"\n1\n" + _frame([text])
    rc, out = _run(binary, ["edit", "replace-at", str(offset), str(length)], payload)
    assert rc == 0
    first, _, rest = out.partition(b"\n")
    assert first.decode("utf-8") == expected_line, (text, offset, length)
    if expected is not None:
        assert _unframe(rest, 1) == [expected], (text, offset, length)


def test_replace_at_parity(tools_binary: Path) -> None:
    cases = [
        ("Hello world.", 6, 5, "there"),
        ("Élève", 0, 5, "abc"),
        ("Élève", 5, 0, "!"),
        ("abc", 40, 5, "x"),
        ("abc", 2, 5, "x"),
        ("abc", 3, 0, "d"),
        ("", 0, 0, "x"),
        ("Élève", 0, 1, "X"),
        ("Élève", 1, 1, "X"),
        ("Élève", 2, 1, "X"),
        ("Élève", 1, 3, "X"),
        ("Canción bonita", 6, 3, "X"),
        ("😀abc", 1, 3, "X"),
        ("日本語", 1, 1, "X"),
    ]
    for text, offset, length, replacement in cases:
        _check_replace_at(tools_binary, text, offset, length, replacement)


def test_replace_at_parity_random(tools_binary: Path) -> None:
    rng = random.Random(777)
    alphabet = "abéÉó😀日 "
    for _ in range(60):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 16)))
        offset = rng.randint(0, len(text) + 2)
        length = rng.randint(0, len(text) + 2)
        replacement = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 4)))
        _check_replace_at(tools_binary, text, offset, length, replacement)


def test_service_delegates_to_binary_when_present(
    tools_binary: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
    items = _items(PAIRS, TEXTS)
    service = StudioEditService()
    moved = service.set_cue_times(items, 1, 2600, 3900)
    assert (moved.start_ms, moved.end_ms) == (2600, 3900)
    assert service.last_tools_used is True
    # A refusal travels back as the Python error: the client hides
    # the binary's ERROR line so Python stays the refusal source.
    with pytest.raises(StudioEditError) as excinfo:
        service.set_cue_times(items, 1, 2600, 4501)
    assert excinfo.value.error_type == "overlaps_next"
    assert service.find_matches(items, "hello", False)[0].cue_index == 0
    assert service.last_tools_used is True
    new_items, total = service.replace_all(items, "world", "there", True)
    assert total == 2
    assert new_items[0].text == "Hello there."
    assert oracle.StudioEditService is StudioEditService


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
