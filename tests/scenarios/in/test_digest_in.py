"""Compliance Watchdog daily digest for an Indian CA firm (M1).

Golden: in-calendar-2026 (expected/digest_2026-12-20.json).

Interface (``digest.requested`` {as_of} for the calling firm -> AgentResult):
- ``data["urgent"]``: every calendar entry of the firm's clients (same window and statuses as
  ``calendar.build_requested``) whose status is ``overdue`` or ``due_soon`` (due within 3 days),
  each with ``client_id``; lodged items are excluded. Sorted by (due_date, client_id, rule_id).
- Only the calling firm's clients appear (tenancy).
- Clients whose facts are missing (no profile, or a fact a rule needs) are named in ``missing``
  (each item contains the client id) and the outcome is ``unknown``; their known items still count.
"""

from __future__ import annotations

from tests.acceptance_support import Harness, check_digest_against_golden, golden, load_json


def test_india_digest_lists_overdue_and_due_within_3_days(harness: Harness) -> None:
    """Golden: in-calendar-2026 (expected/digest_2026-12-20.json). Source: CLAUDE.md agent table
    (Compliance Watchdog: daily digest plus urgent alerts for anything due within 3 days or
    overdue). A second firm's overdue client must not appear."""
    clients = load_json(golden("in-calendar-2026") / "clients.json")["clients"]
    kaveri_profile = next(c["profile"] for c in clients if c["id"] == "in-cal-kaveri")
    check_digest_against_golden(harness, "in-calendar-2026", "digest_2026-12-20.json", kaveri_profile)
