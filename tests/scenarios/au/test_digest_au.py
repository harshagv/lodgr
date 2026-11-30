"""Compliance Watchdog daily digest for an Australian CPA practice (M1).

Golden: au-calendar-2026 (expected/digest_2026-10-26.json). Interface: see
tests/scenarios/in/test_digest_in.py.
"""

from __future__ import annotations

from tests.acceptance_support import Harness, check_digest_against_golden, golden, load_json


def test_australia_digest_lists_overdue_and_due_within_3_days(harness: Harness) -> None:
    """Golden: au-calendar-2026 (expected/digest_2026-10-26.json). Source: CLAUDE.md agent table
    (urgent alerts for anything due within 3 days or overdue). A second firm's client with an
    overdue monthly BAS must not appear."""
    clients = load_json(golden("au-calendar-2026") / "clients.json")["clients"]
    jarrah_profile = next(c["profile"] for c in clients if c["id"] == "au-cal-jarrah")
    check_digest_against_golden(harness, "au-calendar-2026", "digest_2026-10-26.json", jarrah_profile)
