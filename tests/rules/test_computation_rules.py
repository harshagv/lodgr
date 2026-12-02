"""Computation rules (M3): pack rules with no due date that fix how a return figure is computed
(GSTR-3B tables, BAS labels, BAS rounding). Each has a ``kind: computation`` fixture whose cases
pin which version governs a period; the figures themselves are pinned by the golden datasets
in-gstr3b-2026-09 and au-bas-2026q1.

Sources: packs/README.md ("Computation rules"); each fixture file cites its official source
(https://tutorial.gst.gov.in/userguide/returns/GSTR3B.htm for GSTR-3B,
https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas
for BAS). Non-negotiable 3: tax figures come from deterministic, versioned rule packs.

Interface used (already in the rules engine): ``RulePack.active(rule_id, on, production=False)``
returns the version in effect on ``on`` (the period's last day) or raises ``RuleNotFound``.
"""

from __future__ import annotations

import functools
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.rules_engine import RuleNotFound, RulePack, load_pack
from tests.acceptance_support import ROOT

PACKS = ROOT / "packs"
EXPECTED_IDS = {
    "in": {
        "in.gst.gstr3b.table_3_1_a",
        "in.gst.gstr3b.table_3_1_b",
        "in.gst.gstr3b.table_3_1_c",
        "in.gst.gstr3b.table_3_1_e",
        "in.gst.gstr3b.table_4_a_5",
    },
    "au": {"au.gst.bas.label_g1", "au.gst.bas.label_1a", "au.gst.bas.label_1b", "au.gst.bas.whole_dollars"},
}


@functools.cache
def pack(jurisdiction: str) -> RulePack:
    return load_pack(PACKS, jurisdiction)


def computation_rules(jurisdiction: str) -> list[Any]:
    return [r for r in pack(jurisdiction).rules if not r.due]


def load(path: Path) -> dict[str, Any]:
    doc: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return doc


def cases() -> list[tuple[str, dict[str, Any]]]:
    out = []
    for j in ("in", "au"):
        for path in sorted({ROOT / r.fixtures for r in computation_rules(j)}):
            for i, case in enumerate(load(path)["cases"]):
                out.append((f"{j}/{path.stem}#{i}", {**case, "_jurisdiction": j}))
    return out


CASES = cases()


@pytest.mark.parametrize("jurisdiction", ["in", "au"])
def test_m3_computation_rules_exist(jurisdiction: str) -> None:
    """Source: packs/README.md ("Computation rules") and the rule files' sources. The first M3
    pass drafts GSTR-3B Tables 3.1(a), (b), (c), (e) and 4(A)(5), and BAS labels G1, 1A and 1B
    rounded down to whole dollars; each figure cites one of these rule ids."""
    assert {r.id for r in computation_rules(jurisdiction)} >= EXPECTED_IDS[jurisdiction]


def test_every_computation_rule_has_a_computation_fixture() -> None:
    """Source: packs/README.md (``fixtures`` must exist; computation fixtures carry ``kind:
    computation``). The fixture's ``rules`` list matches the rules pointing at it, and every case
    names one of them, a whole period and exactly ``in_effect``."""
    covered: set[str] = set()
    for j in ("in", "au"):
        for path in sorted({ROOT / r.fixtures for r in computation_rules(j)}):
            doc = load(path)
            assert doc.get("kind") == "computation", path
            owned = {r.id for r in pack(j).rules if ROOT / r.fixtures == path}
            assert set(doc["rules"]) == owned, path
            for case in doc["cases"]:
                where = f"{path.name}: {case.get('name')}"
                assert case.get("name") and case.get("rule_id") in doc["rules"], where
                start, end = case["period"]
                assert isinstance(start, date) and isinstance(end, date) and start <= end, where
                assert isinstance(case["expect"].get("in_effect"), bool), where
                covered.add(case["rule_id"])
    all_ids = {r.id for j in ("in", "au") for r in computation_rules(j)}
    assert covered == all_ids


def test_every_computation_version_is_exercised() -> None:
    """Source: agents/team1.md (effective-date boundaries). Each version has an ``in_effect: true``
    case whose period ends inside its range, and the rule has an ``in_effect: false`` case before
    its first version (unchecked periods are never guessed)."""
    for j in ("in", "au"):
        for rule in computation_rules(j):
            mine = [c for _, c in CASES if c["rule_id"] == rule.id]
            assert any(c["expect"]["in_effect"] and rule.in_effect(c["period"][1]) for c in mine), rule.id
            assert any(not c["expect"]["in_effect"] for c in mine), rule.id


def test_computation_rules_have_no_due_or_conditions() -> None:
    """Source: packs/README.md ("Computation rules": no ``due`` block, so the calendar never lists
    them; no ``applies_if`` in this pass, the facts a figure needs are named by the draft)."""
    for j in ("in", "au"):
        for rule in computation_rules(j):
            assert rule.due == {} and rule.applies_if == {}, rule.id
            assert rule.form in {"GSTR-3B", "BAS"}, rule.id


@pytest.mark.parametrize("case", [c for _, c in CASES], ids=[i for i, _ in CASES])
def test_rules_engine_picks_the_governing_version(case: dict[str, Any]) -> None:
    """Source: the fixture file's cited source. The version in effect on the period's last day
    governs (packs/README.md "Periods and versions"); none -> RuleNotFound."""
    rule_pack = pack(case["_jurisdiction"])
    on = case["period"][1]
    expect = case["expect"]
    if not expect["in_effect"]:
        with pytest.raises(RuleNotFound):
            rule_pack.active(case["rule_id"], on, production=False)
        return
    rule = rule_pack.active(case["rule_id"], on, production=False)
    if "version_effective_from" in expect:
        assert rule.effective_from == expect["version_effective_from"]
    if "form" in expect:
        assert rule.form == expect["form"]
