"""Compliance Watchdog: per-client statutory calendar from the India pack (M1).

Golden: in-calendar-2026. Rule sources: the `source` of each rule under packs/in/ (CBIC rule 61,
rule 80, Notification 83/2020-CT; Income-tax Act 1961 s.139, Income-tax Act 2025 ss.263, 408, 63;
Income-tax Rules 2026 rr.218, 219; Income-tax Rules 1962 r.31A).

Interface (``calendar.build_requested`` {client_id, as_of, horizon_days} -> AgentResult):

- Client facts come from ``PUT /api/clients/{id}/profile`` (see acceptance_support.Harness).
- ``data["calendar"]``: entries ``{rule_id, form, period, due_date, status, source, pack_version,
  verified}``. ``period`` is ``"<first day>/<last day>"`` (ISO dates); ``due_date`` is ISO;
  ``source`` is the governing rule version's source URL; ``pack_version`` is
  ``app.rules_engine.load_pack(...).version`` for the client's jurisdiction; ``verified`` is true
  only when that rule version has ``verified_on``. Sorted by (due_date, rule_id, period).
- Window: every obligation with ``as_of - 30 days <= due_date <= as_of + horizon_days``. Periods are
  calendar months, calendar quarters, or 12-month years ending in ``year_end_month``; the governing
  version is the one in effect on the period's last day. Due keys: packs/README.md.
- ``status``: ``lodged`` when the profile's ``lodged`` list holds {rule_id, period}; otherwise
  ``overdue`` if due_date < as_of, ``due_soon`` if due_date <= as_of + 3 days, else ``upcoming``.
- A rule that cannot be evaluated because a profile fact is absent is never guessed: outcome is
  ``unknown`` and ``missing`` lists ``"profile.<key>"``; entries that are known are still listed.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.rules_engine import load_pack
from tests.acceptance_support import (
    CALENDAR_KEYS,
    ROOT,
    Harness,
    build_calendar,
    calendar_entries,
    check_calendar_against_golden,
    expected_files,
    golden,
    load_json,
    project,
    seed_golden_firm,
)

DATASET = "in-calendar-2026"


@pytest.mark.parametrize("expected_name", expected_files(DATASET, "calendar_*.json"))
def test_india_calendar_matches_golden(harness: Harness, expected_name: str) -> None:
    """Golden: in-calendar-2026 (expected/<file>). Sources: packs/in rule files.

    Covers monthly vs QRMP filers, the 22nd/24th-day GSTR-3B state groups, PMT-06 in months 1-2
    only, GSTR-9 exemption, TDS deposit and Form 138/140, advance tax regular vs presumptive,
    lodged items, the 30-day overdue boundary (20 Nov 2026 as of 20 Dec), due today (due_soon),
    an empty calendar, and an unknown GST scheme reported as missing.
    """
    check_calendar_against_golden(harness, DATASET, expected_name)


def test_itr_due_date_follows_finance_act_2026_not_31_july(harness: Harness) -> None:
    """Golden: in-calendar-2026 (in-cal-sahyadri). Source:
    https://wm.incometaxindia.gov.in/w/section-139-93 (Explanation 2, substituted w.e.f. 1-3-2026,
    Table Sl. No. 3: non-audit business, 31st August).

    FY 2025-26 began under the old 31 July date but ends after the amendment, so its return is due
    31 August 2026; a calendar showing 31 July 2026 uses the superseded version.
    """
    tenant_id, _ = seed_golden_firm(harness, DATASET)
    task = build_calendar(harness, tenant_id, "in-cal-sahyadri", "2026-07-20", 45)
    itr = [e for e in calendar_entries(task) if e.get("rule_id") == "in.it.itr.non_audit_business.due"]
    assert [e.get("due_date") for e in itr] == ["2026-08-31"]


def test_calendar_entries_cite_rule_source_and_pack_version(harness: Harness) -> None:
    """Golden: in-calendar-2026 (in-cal-kaveri). Source: CLAUDE.md non-negotiable 3 (deadlines come
    from versioned rule packs with source links) and packs/README.md (pack version = SHA-256).

    Each entry names the source URL of the rule version that governs its period, the pack version,
    and is marked unverified because no rule has verified_on yet (demo only).
    """
    pack = load_pack(ROOT / "packs", "in")
    tenant_id, _ = seed_golden_firm(harness, DATASET)
    entries = calendar_entries(build_calendar(harness, tenant_id, "in-cal-kaveri", "2026-12-20", 45))
    assert entries, "in-cal-kaveri has obligations in this window"
    for entry in entries:
        period_end = date.fromisoformat(str(entry["period"]).split("/")[1])
        versions = [r for r in pack.rules if r.id == entry["rule_id"] and r.in_effect(period_end)]
        assert len(versions) == 1, entry
        assert entry.get("source") == versions[0].source
        assert entry.get("pack_version") == pack.version
        assert entry.get("verified") is False


def test_calendar_is_sorted_by_due_date_then_rule_id(harness: Harness) -> None:
    """Golden: in-calendar-2026 (in-cal-kaveri). Source: CLAUDE.md (Compliance Watchdog builds a
    per-client statutory calendar). Order is part of the interface so the digest and UI agree."""
    tenant_id, _ = seed_golden_firm(harness, DATASET)
    entries = calendar_entries(build_calendar(harness, tenant_id, "in-cal-kaveri", "2026-12-20", 45))
    keys = [(e.get("due_date"), e.get("rule_id"), e.get("period")) for e in entries]
    assert keys == sorted(keys)
    assert len(keys) == 11


# -- ISS-0022: profile facts are typed by what the packs' applies_if compare them with -------------
#
# Interface (contract chosen by Team 1 for ISS-0022): ``PUT /api/clients/{id}/profile`` refuses
# (**422**, the response body naming the key) a fact whose JSON type differs from the type of the
# values that the active pack of the client's jurisdiction compares it with in ``applies_if``: a
# boolean key (tds_deductor, gst_registered, employer, ...) must be ``true``/``false``, a string key
# (gst_scheme, itr_category, principal_place_of_business_state, where a rule lists several
# accepted strings) must be one string. A refused PUT stores nothing: the previous profile stays.
# Keys no rule compares (tally_bank_ledger, lodged, ...) are typed as before.

MISTYPED = {
    "string_for_boolean": ("tds_deductor", "true"),
    "number_for_boolean": ("gst_registered", 1),
    "boolean_for_string": ("gst_scheme", True),
    "list_for_string": ("principal_place_of_business_state", ["Karnataka"]),
}


@pytest.mark.parametrize("case", sorted(MISTYPED))
def test_profile_fact_of_the_wrong_type_is_refused_not_ignored(harness: Harness, case: str) -> None:
    """Golden: in-calendar-2026 (in-cal-kaveri; expected/calendar_kaveri_2026-12-20.json). Sources:
    packs/in applies_if (e.g. packs/in/income_tax/tds_deposit_2026_rules.yaml ``tds_deductor:
    true``, packs/in/gst/gstr3b_monthly.yaml ``gst_registered: true, gst_scheme: monthly``) and
    CLAUDE.md non-negotiables 3 and 5: a deadline is never dropped because a fact was stored as
    the wrong type (the string "true" never equals the boolean true). The mistyped PUT is 422 and
    names the key; the client's earlier, correctly typed profile is kept, so the calendar still
    equals the golden one (TDS deposit, Form 138/140, GSTR-1/3B all present)."""
    tenant_id, dataset = seed_golden_firm(harness, DATASET)
    kaveri = next(c for c in dataset["clients"] if c["id"] == "in-cal-kaveri")
    key, value = MISTYPED[case]
    r = harness.put_profile(tenant_id, "in-cal-kaveri", {**kaveri["profile"], key: value})
    assert r.status_code == 422, f"{key}={value!r} was accepted ({r.status_code}): {r.text[:200]}"
    assert key in r.text, f"the 422 must name the key {key}: {r.text[:300]}"
    want = load_json(golden(DATASET) / "expected" / "calendar_kaveri_2026-12-20.json")
    task = build_calendar(harness, tenant_id, "in-cal-kaveri", want["as_of"], want["horizon_days"])
    assert task["outcome"] == want["outcome"], task["summary"]
    assert [project(e, CALENDAR_KEYS) for e in calendar_entries(task)] == want["calendar"]


def test_correctly_typed_profile_and_keys_no_rule_reads_are_accepted(harness: Harness) -> None:
    """Golden: in-calendar-2026 (in-cal-kaveri). Source: tests/README.md (client facts go through
    ``PUT /api/clients/{id}/profile``) and the ISS-0022 contract above: typing applies only to keys
    the pack compares, so the golden profile plus a free-text fact no rule reads
    (``tally_bank_ledger``, used by M2 reconciliation) is still 200 and stored as sent. Control
    for test_profile_fact_of_the_wrong_type_is_refused_not_ignored (a fix must not refuse more)."""
    tenant_id, dataset = seed_golden_firm(harness, DATASET)
    kaveri = next(c for c in dataset["clients"] if c["id"] == "in-cal-kaveri")
    profile = {**kaveri["profile"], "tally_bank_ledger": "ZZZ Bank Current Account"}
    r = harness.put_profile(tenant_id, "in-cal-kaveri", profile)
    assert r.status_code == 200, r.text[:300]
    assert r.json()["profile"] == profile


# -- ISS-0043: a mistyped fact already stored is unknown, never "does not apply" -------------------
#
# Contract (packs/README.md "applies_if", amended by Team 1 for ISS-0043): a stored profile value
# whose JSON type is not one any applies_if in the client's jurisdiction pack compares that key with
# (tds_deductor: "true" where every rule compares it with true/false) is unknown, exactly like an
# absent or null fact: an obligation that depends on it is not listed, the calendar outcome is
# ``unknown``, and ``missing`` names ``profile.<key>`` (the existing marker for absent facts). A key
# with a known, mismatching value still makes the rule not apply; keys no rule reads are never
# reported. The PUT refuses such a value (ISS-0022), so the row is written with
# Harness.store_profile_row: no API can store it today, but a row written before 2d7f898, or before
# a pack change altered a key's type, looks exactly like this.

KAVERI_TDS_RULES = {
    "in.it.tds.deposit.due",
    "in.it.tds.statement.non_salary.due",
    "in.it.tds.statement.salary.due",
}


def test_stored_mistyped_profile_fact_is_reported_not_dropped(harness: Harness) -> None:
    """Golden: in-calendar-2026 (in-cal-kaveri; expected/calendar_kaveri_2026-12-20.json). Sources:
    https://wm.incometaxindia.gov.in/web/guest/w/rule-218-1 (rule 218(2): TDS deposit by the 7th of
    the next month; pack rule in.it.tds.deposit.due, ``applies_if: {tds_deductor: true}``) and
    https://wm.incometaxindia.gov.in/web/guest/w/rule-219-1 (Forms 138/140 quarterly statements,
    ``applies_if`` on tds_deductor); packs/README.md "applies_if" (ISS-0043 contract above);
    CLAUDE.md non-negotiables 3 and 5 (deadlines come from the packs; unknown means unknown).

    Kaveri is a TDS deductor. Its stored row holds tds_deductor as the string "true" (as a row
    written before the ISS-0022 PUT check would) plus a fact no rule reads with an odd type. The
    TDS deposit and the Form 138/140 statements cannot be judged, so they are reported, not
    dropped: outcome ``unknown`` and ``missing == ["profile.tds_deductor"]`` exactly (the
    unread key is not reported). Control: every obligation that depends only on correctly typed
    facts (GSTR-1/3B, GSTR-9, advance tax) is listed exactly as in the golden calendar. The
    firm's digest names the same client and key, so the urgent list's gap is visible too.

    Fails on main 3213b3e because app/rules_engine/obligation.py applies() compares "true" !=
    True and treats the rule as not applying: outcome ``ok``, missing empty, TDS entries silently
    absent.
    """
    tenant_id, dataset = seed_golden_firm(harness, DATASET)
    kaveri = next(c for c in dataset["clients"] if c["id"] == "in-cal-kaveri")
    stored = {**kaveri["profile"], "tds_deductor": "true", "tally_bank_ledger": 12345}
    harness.store_profile_row(tenant_id, "in-cal-kaveri", stored)
    want = load_json(golden(DATASET) / "expected" / "calendar_kaveri_2026-12-20.json")

    task = build_calendar(harness, tenant_id, "in-cal-kaveri", want["as_of"], want["horizon_days"])

    missing = (task["result"] or {}).get("missing")
    assert missing == ["profile.tds_deductor"], (
        f"a mistyped stored fact must be reported as unknown, got missing={missing!r}, "
        f"outcome={task['outcome']!r}, summary={task['summary']!r}"
    )
    assert task["outcome"] == "unknown", task["summary"]
    known = [e for e in want["calendar"] if e["rule_id"] not in KAVERI_TDS_RULES]
    assert len(known) == 7, "the control keeps the seven non-TDS golden entries"
    assert [project(e, CALENDAR_KEYS) for e in calendar_entries(task)] == known

    digest = harness.run_task(tenant_id, "digest.requested", {"as_of": want["as_of"]})
    digest_missing = (digest["result"] or {}).get("missing", [])
    assert any("in-cal-kaveri" in m and "profile.tds_deductor" in m for m in digest_missing), (
        f"the digest must name in-cal-kaveri and profile.tds_deductor: {digest_missing!r}"
    )
    assert digest["outcome"] == "unknown", digest["summary"]


def test_stored_profile_row_with_correct_types_gives_the_golden_calendar(harness: Harness) -> None:
    """Golden: in-calendar-2026 (in-cal-kaveri; expected/calendar_kaveri_2026-12-20.json). Sources:
    as test_stored_mistyped_profile_fact_is_reported_not_dropped (rules 218(2) and 219 via the pack
    rules' ``source``). Control for that test: the same directly stored row with tds_deductor as
    the boolean true (and the same unread key) is read like a PUT profile, so the golden calendar
    comes back unchanged with outcome ``ok``. This proves the seeding path, so the mistyped test
    fails only because of the type."""
    tenant_id, dataset = seed_golden_firm(harness, DATASET)
    kaveri = next(c for c in dataset["clients"] if c["id"] == "in-cal-kaveri")
    harness.store_profile_row(tenant_id, "in-cal-kaveri", {**kaveri["profile"], "tally_bank_ledger": 12345})
    want = load_json(golden(DATASET) / "expected" / "calendar_kaveri_2026-12-20.json")
    task = build_calendar(harness, tenant_id, "in-cal-kaveri", want["as_of"], want["horizon_days"])
    assert task["outcome"] == "ok", task["summary"]
    assert (task["result"] or {}).get("missing", []) == []
    assert [project(e, CALENDAR_KEYS) for e in calendar_entries(task)] == want["calendar"]
