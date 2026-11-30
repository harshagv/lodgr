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
    Harness,
    build_calendar,
    calendar_entries,
    check_calendar_against_golden,
    expected_files,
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
