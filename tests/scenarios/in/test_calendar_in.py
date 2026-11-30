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
    ROOT,
    Harness,
    build_calendar,
    calendar_entries,
    check_calendar_against_golden,
    expected_files,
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
