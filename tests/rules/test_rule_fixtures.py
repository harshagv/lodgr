"""Rule fixtures: every pack rule has a well-formed fixture, and the rules engine computes exactly
the due dates the fixtures state.

Sources: each fixture file cites the official source of its rules (the same URL as the rules'
``source``); due-key meanings are in packs/README.md ("Due keys" and "Rule fixtures").

Interface needed from the rules engine (``app.rules_engine.RulePack``)::

    pack.obligation(rule_id, *, period_start=None, period_end=None, event_date=None,
                    profile=None, production=False) -> Obligation | None

- The governing version is the one whose [effective_from, effective_to] contains ``period_end``
  (``event_date`` for event rules). None in effect -> raises ``app.rules_engine.RuleNotFound``.
- ``profile=None`` skips ``applies_if``. With a profile, each ``applies_if`` key is checked: a key
  with a known value that does not match (equality; membership when the rule's value is a list)
  means the rule does not apply -> returns ``None``. Otherwise, if any key is unknown (absent, null,
  or of a JSON type no ``applies_if`` in the pack compares that key with: packs/README.md
  "applies_if", ISS-0043), raises an exception carrying ``fields`` (those keys), e.g.
  ``MissingProfileData``; it never guesses.
- Returns ``None`` when the rule yields nothing for that period (``period_months``, ``fixed_dates``).
- An ``Obligation`` has ``rule_id``, ``form`` (of the governing version), ``due_date``
  (``datetime.date``), ``effective_from`` (of the governing version), ``replaces`` (str | None),
  ``source`` and ``verified``.
"""

from __future__ import annotations

import functools
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import yaml

from app.rules_engine import RuleNotFound, RulePack, load_pack
from tests.acceptance_support import ROOT

PACKS = ROOT / "packs"
README = (PACKS / "README.md").read_text(encoding="utf-8")
DUE_KEYS = {
    "months_after_period_end",
    "day",
    "exceptions",
    "period_months",
    "year_end_month",
    "weekend_roll",
    "fixed_dates",
    "replaces",
    "event",
    "days_after_event",
    "business_days_after_event",
}
OUTCOME_KEYS = {"due_date", "none", "in_effect", "missing"}


@functools.cache
def pack(jurisdiction: str) -> RulePack:
    return load_pack(PACKS, jurisdiction)


def obligation_rules(jurisdiction: str) -> list[Any]:
    """Rules that create an obligation (they have a ``due`` block). Computation rules (no ``due``;
    M3, packs/README.md "Computation rules") are checked by tests/rules/test_computation_rules.py."""
    return [r for r in pack(jurisdiction).rules if r.due]


def fixture_files() -> list[Path]:
    paths = {ROOT / r.fixtures for j in ("in", "au") for r in obligation_rules(j)}
    return sorted(paths)


def load_cases() -> list[tuple[str, dict[str, Any]]]:
    cases = []
    for path in fixture_files():
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        jurisdiction = path.parent.name
        for i, case in enumerate(doc["cases"]):
            cases.append((f"{jurisdiction}/{path.stem}#{i}", {**case, "_jurisdiction": jurisdiction}))
    return cases


CASES = load_cases()


def test_every_rule_has_a_well_formed_fixture() -> None:
    """Source: packs/README.md (fixtures field) and agents/team1.md (a fixture for every rule with
    edge cases). Checks the fixture files themselves, not the engine."""
    covered: set[str] = set()
    for path in fixture_files():
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        jurisdiction = path.parent.name
        assert isinstance(doc.get("rules"), list) and doc["rules"], path
        owned = {r.id for r in obligation_rules(jurisdiction) if ROOT / r.fixtures == path}
        assert set(doc["rules"]) == owned, f"{path}: rules list must match the rules pointing at it"
        assert doc.get("cases"), path
        for case in doc["cases"]:
            where = f"{path.name}: {case.get('name')}"
            assert case.get("name") and case.get("rule_id") in doc["rules"], where
            assert ("period" in case) != ("event_date" in case), where
            if "period" in case:
                start, end = case["period"]
                assert isinstance(start, date) and isinstance(end, date) and start <= end, where
            outcome = OUTCOME_KEYS & set(case["expect"])
            assert len(outcome) == 1, f"{where}: expect needs exactly one of {sorted(OUTCOME_KEYS)}"
            covered.add(case["rule_id"])
    all_ids = {r.id for j in ("in", "au") for r in obligation_rules(j)}
    assert covered == all_ids, f"rules without a fixture case: {sorted(all_ids - covered)}"


def test_every_version_is_exercised_by_a_fixture_case() -> None:
    """Source: agents/team1.md (effective-date boundaries, rules superseded mid-period). Each rule
    version has at least one dated case whose period end (or event date) falls in its range."""
    for j in ("in", "au"):
        for rule in obligation_rules(j):
            hits = []
            for _, case in CASES:
                if case["rule_id"] != rule.id or "due_date" not in case["expect"]:
                    continue
                on = case["period"][1] if "period" in case else case["event_date"]
                hits.append(rule.in_effect(on))
            assert any(hits), f"{rule.id} (effective {rule.effective_from}) has no dated case"


def test_due_keys_are_known_and_documented() -> None:
    """Source: packs/README.md ("Do not invent a new due key without a fixture that shows what it
    means"). Every key used is in the documented set and named in the README."""
    for j in ("in", "au"):
        for rule in pack(j).rules:
            assert set(rule.due) <= DUE_KEYS, f"{rule.id}: unknown due keys {set(rule.due) - DUE_KEYS}"
    for key in DUE_KEYS:
        assert f"`{key}`" in README, f"due key {key} is not documented in packs/README.md"


def test_rules_cite_official_sources_with_short_excerpts() -> None:
    """Source: agents/team1.md "Rule verification" (most specific official URL, checked_on, excerpt
    under 40 words, verified_on/verified_by left for a named human)."""
    official = {"in": (".gov.in",), "au": (".gov.au",)}
    for j in ("in", "au"):
        for rule in pack(j).rules:
            host = urlsplit(rule.source).netloc
            assert host.endswith(official[j]), f"{rule.id}: {host} is not an official {j} host"
            assert rule.checked_on is not None, rule.id
            assert rule.source_excerpt and len(rule.source_excerpt.split()) < 40, rule.id


@pytest.mark.parametrize("case", [c for _, c in CASES], ids=[i for i, _ in CASES])
def test_rules_engine_computes_fixture_due_date(case: dict[str, Any]) -> None:
    """Source: the fixture file's cited source (see its header) for this rule. The rules engine
    must reproduce the fixture exactly through RulePack.obligation (module docstring)."""
    rule_pack = pack(case["_jurisdiction"])
    assert hasattr(rule_pack, "obligation"), (
        "the rules engine needs RulePack.obligation(rule_id, period_start=, period_end=, event_date=,"
        " profile=, production=) to compute due dates (see tests/rules/test_rule_fixtures.py)"
    )
    kwargs: dict[str, Any] = {"production": False}
    if "period" in case:
        kwargs["period_start"], kwargs["period_end"] = case["period"]
    else:
        kwargs["event_date"] = case["event_date"]
    if "profile" in case:
        kwargs["profile"] = case["profile"]
    expect = case["expect"]

    if "in_effect" in expect:
        with pytest.raises(RuleNotFound):
            rule_pack.obligation(case["rule_id"], **kwargs)
        return

    if "missing" in expect:
        fields = None
        try:
            rule_pack.obligation(case["rule_id"], **kwargs)
        except RuleNotFound:
            raise
        except Exception as exc:  # noqa: BLE001 - the interface names the attribute, not the class
            fields = getattr(exc, "fields", None)
        assert fields is not None, "unknown (absent, null or mistyped) profile facts must raise with .fields"
        assert sorted(fields) == sorted(expect["missing"])
        return

    obligation = rule_pack.obligation(case["rule_id"], **kwargs)
    if expect.get("none"):
        assert obligation is None
        return
    assert obligation is not None
    assert obligation.rule_id == case["rule_id"]
    assert obligation.due_date == expect["due_date"]
    if "form" in expect:
        assert obligation.form == expect["form"]
    if "version_effective_from" in expect:
        assert obligation.effective_from == expect["version_effective_from"]
    if "replaces" in expect:
        assert obligation.replaces == expect["replaces"]
