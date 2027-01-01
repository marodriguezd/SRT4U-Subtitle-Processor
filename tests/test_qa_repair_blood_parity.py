"""Parity battery for the QA repair Blood port (audit piece D5).

The port (the ``repair`` subcommand of the tools binary) must agree
with the pure Python oracle in ``qa_repair_service`` on every cue,
action and guard skip. The oracle side calls the plan functions
directly, so it can never delegate by accident; the port side goes
through the real wire protocol of ``tools_client.run_repair``.
"""

import os
import random
import subprocess
from pathlib import Path

import pytest

from application.services import tools_client
from application.services.qa_repair_service import (
    QARepairService,
    plan_one_repair,
    plan_repairs,
)
from application.services.subtitle_qa import QARules
from application.services.subtitle_service import SubtitleItem

ROOT = Path(__file__).resolve().parents[1]
RULES = QARules()


@pytest.fixture(scope="module")
def tools_binary():
    override = os.environ.get("SRT4U_TOOLS")
    if override and Path(override).is_file():
        return Path(override)
    bundled = ROOT / "assets" / "engine" / "srt4u-tools"
    if bundled.is_file():
        return bundled
    built = ROOT / "engine" / "tools" / "tools"
    if built.is_file():
        return built
    blood = Path.home() / ".blood" / "bin" / "blood"
    if not blood.is_file():
        pytest.skip("no tools binary and no Blood toolchain to build one")
    subprocess.run(
        [str(blood), "pkg", "lock"], cwd=ROOT / "engine" / "tools", check=True
    )
    subprocess.run(
        [str(blood), "build", "--release"], cwd=ROOT / "engine" / "tools", check=True
    )
    if not built.is_file():
        pytest.skip("the Blood tools build produced no binary")
    return built


@pytest.fixture(autouse=True)
def _oracle_stays_python(monkeypatch):
    monkeypatch.setenv("SRT4U_TOOLS", "/nonexistent/srt4u-tools")


def _items(specs):
    return [
        SubtitleItem(index=index, start_ms=start, end_ms=end, text=text)
        for index, start, end, text in specs
    ]


def _norm_cues(items):
    return [(item.index, item.start_ms, item.end_ms, item.text) for item in items]


def _norm_actions(actions):
    return [
        (
            action.rule,
            -1 if action.kind == "renumber" else action.position,
            action.kind,
            action.detail,
        )
        for action in actions
    ]


def _norm_skips(skips):
    return [(skip.rule, skip.position, skip.reason) for skip in skips]


def _oracle_all(specs, only_rules=None):
    items, actions, skips = plan_repairs(_items(specs), RULES, only_rules)
    return _norm_cues(items), _norm_actions(actions), _norm_skips(skips)


def _oracle_one(specs, rule, position):
    items, actions, skips = plan_one_repair(_items(specs), RULES, rule, position)
    return _norm_cues(items), _norm_actions(actions), _norm_skips(skips)


def _port_all(tools_binary, monkeypatch, specs, only_rules=None):
    monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
    outcome = tools_client.run_repair(
        list(specs),
        min_duration_ms=RULES.min_duration_ms,
        only_rules=only_rules,
        target=None,
    )
    assert outcome is not None
    return outcome


def _port_one(tools_binary, monkeypatch, specs, rule, position):
    monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
    outcome = tools_client.run_repair(
        list(specs),
        min_duration_ms=RULES.min_duration_ms,
        only_rules=None,
        target=(rule, position),
    )
    assert outcome is not None
    return outcome


FIXED_ALL = [
    [(1, 1000, 3000, "First."), (2, 2500, 4000, "Second.")],
    [(1, 0, 5000, "One."), (2, 2000, 6000, "Two."), (3, 4000, 9000, "Three.")],
    [(1, 1000, 3000, "Long."), (2, 1000, 2000, "Short.")],
    [(1, 1000, 2000, "Hello."), (2, 2500, 3500, "<i></i>"), (3, 4000, 5000, "World.")],
    [(1, 1000, 1000, "Stuck.")],
    [(1, -500, -100, "Early.")],
    [(1, 1000, 1000, "Stuck."), (2, 1500, 2500, "Next.")],
    [(1, 500, 2000, "Previous."), (2, 1500, 1500, "Stuck.")],
    [(1, 1000, 1000, "Stuck."), (2, -500, -100, "Early.")],
    [(1, 1000, 2000, "One."), (1, 2500, 3500, "Two."), (4, 4000, 5000, "Three.")],
    [(1, 1000, 2000, "One."), (2, 2500, 3500, "Two.")],
    [(7, 3000, 2500, "Backwards and late."), (3, 100, 200, "Early bird.")],
]

FIXED_ONE = [
    ("overlap", 3),
    ("overlap", 0),
    ("empty_subtitle", 1),
    ("invalid_timecode", 0),
    ("invalid_index", 2),
    ("duplicate_index", 0),
    ("overlap", 1),
    ("empty_subtitle", 5),
]

ONE_SPECS = [
    (1, 1000, 3000, "A one."),
    (2, 2500, 4000, "A two."),
    (2, 5000, 8000, "B one."),
    (4, 7000, 9000, "B two."),
    (5, 9500, 9500, "Zero."),
    (6, 10000, 11000, ""),
]


@pytest.mark.parametrize("specs", FIXED_ALL)
def test_fixed_cases_match(tools_binary, monkeypatch, specs):
    assert _port_all(tools_binary, monkeypatch, specs) == _oracle_all(specs)


@pytest.mark.parametrize("specs", FIXED_ALL)
def test_fixed_cases_match_with_only_overlap(tools_binary, monkeypatch, specs):
    expected = _oracle_all(specs, only_rules={"overlap"})
    assert _port_all(tools_binary, monkeypatch, specs, {"overlap"}) == expected


@pytest.mark.parametrize("rule,position", FIXED_ONE)
def test_plan_one_cases_match(tools_binary, monkeypatch, rule, position):
    expected = _oracle_one(ONE_SPECS, rule, position)
    assert _port_one(tools_binary, monkeypatch, ONE_SPECS, rule, position) == expected


EMPTY_TEXTS = [
    "",
    "\u00a0",
    "\n\t",
    "<i></i>",
    "<br>",
    '<B class="x"> </B>',
    "</font>",
    "{\\an8}{\\pos(1,2)}",
    " ",
    "\u3000",
    "\u2003",
    "<i> </i>",
    '<font color="red"> </font>',
    "<ſ>",
    "<İ>",
    "<i >",
    "x",
    "<unknown>",
    "<i>x</i>",
    "{\\an8}word",
    "< font >",
    "<br/>",
    "<br />",
    "a < b",
    "{\\an8",
    "<i",
]


@pytest.mark.parametrize("text", EMPTY_TEXTS)
def test_emptiness_matches(tools_binary, monkeypatch, text):
    specs = [(1, 1000, 2000, text), (2, 3000, 4000, "Anchor.")]
    assert _port_all(tools_binary, monkeypatch, specs) == _oracle_all(specs)


_TEXT_POOL = [
    "Hello world.",
    "A second line of dialogue.",
    "",
    "\u00a0",
    "<i></i>",
    "<b>Bold claim.</b>",
    "{\\an8}Top text.",
    " ",
    "Canción bonita.",
    "日本語のテキスト",
    "Multi\nline\ntext.",
    "Repeated refrain.",
    "Repeated refrain.",
]

_RULE_POOL = ["empty_subtitle", "invalid_timecode", "overlap", "invalid_index"]


def _random_specs(rng):
    count = rng.randint(1, 9)
    specs = []
    for _ in range(count):
        index = rng.choice([1, 2, 3, 4, 5, 7, 10])
        start = rng.randint(-1000, 12000)
        end = start + rng.choice([-500, 0, 100, 500, 1000, 2500, 5000])
        specs.append((index, start, end, rng.choice(_TEXT_POOL)))
    return specs


def test_random_differential_all(tools_binary, monkeypatch):
    rng = random.Random(20261231)
    for _ in range(300):
        specs = _random_specs(rng)
        assert _port_all(tools_binary, monkeypatch, specs) == _oracle_all(specs)


def test_random_differential_restricted(tools_binary, monkeypatch):
    rng = random.Random(777)
    for _ in range(120):
        specs = _random_specs(rng)
        only = set(rng.sample(_RULE_POOL, rng.randint(1, 3)))
        expected = _oracle_all(specs, only_rules=only)
        assert _port_all(tools_binary, monkeypatch, specs, only) == expected


def test_random_differential_one(tools_binary, monkeypatch):
    rng = random.Random(4242)
    for _ in range(120):
        specs = _random_specs(rng)
        rule = rng.choice(_RULE_POOL)
        position = rng.randrange(len(specs))
        expected = _oracle_one(specs, rule, position)
        assert _port_one(tools_binary, monkeypatch, specs, rule, position) == expected


def test_service_delegates_and_matches_the_oracle(tools_binary, monkeypatch):
    specs = [
        (1, 1000, 3000, "First."),
        (2, 2500, 4000, "Second."),
        (3, 5000, 6000, "<i></i>"),
        (3, 7000, 7000, "Zero."),
    ]
    oracle = QARepairService().repair_items(_items(specs))
    monkeypatch.setenv("SRT4U_TOOLS", str(tools_binary))
    service = QARepairService()
    ported = service.repair_items(_items(specs))
    assert service.last_tools_used is True
    assert _norm_cues(ported.items) == _norm_cues(oracle.items)
    assert [a.to_dict() for a in ported.actions] == [
        a.to_dict() for a in oracle.actions
    ]
    assert [s.to_dict() for s in ported.skipped] == [
        s.to_dict() for s in oracle.skipped
    ]
    assert ported.report_after.to_dict() == oracle.report_after.to_dict()
