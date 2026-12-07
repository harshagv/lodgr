"""Compliance Watchdog: per-client statutory calendar from the Australia pack (M1).

Golden: au-calendar-2026. Rule sources: the `source` of each rule under packs/au/ (ATO pages for
BAS due dates, the BAS agent lodgment program 2026-27, quarterly super to 30 June 2026, Payday
Super, monthly PAYG instalments, TPAR, FBT and individual returns).

Interface: as in tests/scenarios/in/test_calendar_in.py. In addition:
- ``weekend_roll: next_business_day`` moves a Saturday/Sunday due date to the Monday after.
- A rule with ``replaces: <rule id>`` (the agent lodgment program) drops that rule's entry for the
  same period, decided before the window is applied (the digest's 3-day window must not bring
  back the replaced 28 October date); outside the program's periods the standard entry stays.
- Event rules (STP pay events, Payday Super) produce no calendar entries yet: the profile records
  no paydays.
"""

from __future__ import annotations

from datetime import date

import pytest

from tests.acceptance_support import (
    CALENDAR_KEYS,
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

DATASET = "au-calendar-2026"


@pytest.mark.parametrize("expected_name", expected_files(DATASET, "calendar_*.json"))
def test_australia_calendar_matches_golden(harness: Harness, expected_name: str) -> None:
    """Golden: au-calendar-2026 (expected/<file>). Sources: packs/au rule files.

    Covers quarterly vs monthly BAS, agent-program dates replacing the standard quarterly date,
    the weekend roll (21 Nov 2026 -> 23 Nov; 31 Oct 2026 -> 2 Nov), employer vs non-employer, the
    last quarterly super guarantee period, TPAR, FBT via agent, IAS for a non-GST entity, the
    due_soon boundary (exactly 3 days vs 4 days), and an unrecorded BAS cycle reported missing.
    """
    check_calendar_against_golden(harness, DATASET, expected_name)


def test_no_quarterly_super_for_earnings_paid_from_1_july_2026(harness: Harness) -> None:
    """Golden: au-calendar-2026 (au-cal-banksia, an employer). Sources:
    https://www.ato.gov.au/businesses-and-organisations/super-for-employers/quarterly-super-to-30-june-2026/paying-super-contributions/super-payment-due-dates
    ("only for employee earnings paid up to 30 June 2026") and
    https://www.ato.gov.au/businesses-and-organisations/super-for-employers/paying-super-on-payday/payment-deadlines-for-payday-super

    Under the old rules the July-September 2026 quarter would be due 28 October 2026; under Payday
    Super there is no quarterly obligation for it at all.
    """
    tenant_id, _ = seed_golden_firm(harness, DATASET)
    entries = calendar_entries(build_calendar(harness, tenant_id, "au-cal-banksia", "2026-10-26", 120))
    quarterly_super = [e for e in entries if e.get("rule_id") == "au.super.sg.quarterly.due"]
    late_periods = [
        e for e in quarterly_super if date.fromisoformat(str(e["period"]).split("/")[1]) > date(2026, 6, 30)
    ]
    assert late_periods == []
    assert all(e.get("due_date") != "2026-10-28" for e in quarterly_super)


def test_agent_program_date_replaces_standard_quarterly_bas(harness: Harness) -> None:
    """Golden: au-calendar-2026 (au-cal-banksia lodges through a registered agent). Source:
    https://www.ato.gov.au/tax-and-super-professionals/for-tax-professionals/prepare-and-lodge/bas-agent-lodgment-program-2026-27
    (Quarter 1, 2026-27: original 28 October 2026, agent concession 25 November 2026).

    The client gets one BAS entry for July-September 2026, due 25 November 2026, not two.
    """
    tenant_id, _ = seed_golden_firm(harness, DATASET)
    entries = calendar_entries(build_calendar(harness, tenant_id, "au-cal-banksia", "2026-10-26", 45))
    bas = [e for e in entries if e.get("form") == "BAS" and e.get("period") == "2026-07-01/2026-09-30"]
    assert [(e.get("rule_id"), e.get("due_date")) for e in bas] == [
        ("au.gst.bas.quarterly.agent_concession.due", "2026-11-25")
    ]


def test_stored_mistyped_profile_fact_is_reported_not_dropped_au(harness: Harness) -> None:
    """Golden: au-calendar-2026 (au-cal-wattle; expected/calendar_wattle_2026-08-20.json). Sources:
    https://www.ato.gov.au/businesses-and-organisations/preparing-lodging-and-paying/reports-and-returns/taxable-payments-annual-report/lodge-your-tpar
    (TPAR due 28 August; pack rule au.tpar.annual.due, ``applies_if: {tpar_required: true}``),
    packs/README.md "applies_if" (ISS-0043 contract, see tests/scenarios/in/test_calendar_in.py)
    and CLAUDE.md non-negotiable 5 (unknown means unknown).

    Wattle must lodge a TPAR. Its stored row (written directly with Harness.store_profile_row, as
    the PUT now refuses it) holds tpar_required as the string "true". The TPAR for FY 2025-26 (due
    28 August 2026) cannot be judged, so the outcome is ``unknown`` and ``missing ==
    ["profile.tpar_required"]``, never a silent drop. Control: the quarterly BAS (correctly typed
    gst_registered and bas_cycle) is listed exactly as in the golden calendar.

    Fails on main 3213b3e: applies() compares "true" != True, so TPAR "does not apply".
    """
    tenant_id, dataset = seed_golden_firm(harness, DATASET)
    wattle = next(c for c in dataset["clients"] if c["id"] == "au-cal-wattle")
    harness.store_profile_row(tenant_id, "au-cal-wattle", {**wattle["profile"], "tpar_required": "true"})
    want = load_json(golden(DATASET) / "expected" / "calendar_wattle_2026-08-20.json")

    task = build_calendar(harness, tenant_id, "au-cal-wattle", want["as_of"], want["horizon_days"])

    missing = (task["result"] or {}).get("missing")
    assert missing == ["profile.tpar_required"], (
        f"a mistyped stored fact must be reported as unknown, got missing={missing!r}, "
        f"outcome={task['outcome']!r}, summary={task['summary']!r}"
    )
    assert task["outcome"] == "unknown", task["summary"]
    known = [e for e in want["calendar"] if e["rule_id"] != "au.tpar.annual.due"]
    assert [e["rule_id"] for e in known] == ["au.gst.bas.quarterly.due"]
    assert [project(e, CALENDAR_KEYS) for e in calendar_entries(task)] == known
