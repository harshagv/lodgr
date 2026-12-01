"""Compliance Watchdog internals: period enumeration, window, replaces, status, unknown facts, and
the tenant-scoped reader it gets its clients through. Rules here are synthetic (no pack values)."""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.agents import AgentContext
from app.agents.watchdog import WatchdogAgent, build_calendar, periods, status
from app.config import Mode, Settings
from app.models import ClientProfile, Task
from app.orchestrator import Orchestrator
from app.queue import enqueue
from app.rules_engine import Rule, RulePack
from app.schemas import Outcome
from app.task_types import CalendarBuildRequested, DigestRequested, HealthCheckRequested
from app.tenant_data import TenantReader

SOURCE = "https://example.invalid/rule"


def rule(rule_id: str, frequency: str, due: dict[str, Any], **extra: Any) -> Rule:
    return Rule.model_validate(
        {
            "id": rule_id,
            "jurisdiction": "in",
            "form": rule_id.split(".")[1].upper(),
            "frequency": frequency,
            "due": due,
            "effective_from": extra.pop("effective_from", date(2020, 1, 1)),
            "source": SOURCE,
            "fixtures": "tests/rules/in/x.yaml",
            **extra,
        }
    )


def pack(*rules: Rule) -> RulePack:
    return RulePack(
        jurisdiction="in", version="v1", rules=tuple(sorted(rules, key=lambda r: (r.id, r.effective_from)))
    )


MONTHLY = rule("in.monthly.due", "monthly", {"months_after_period_end": 1, "day": 20})
QUARTERLY = rule("in.quarterly.due", "quarterly", {"months_after_period_end": 1, "day": 28})
ANNUAL = rule("in.annual.due", "annual", {"year_end_month": 3, "months_after_period_end": 9, "day": 31})
EVENT = rule("in.event.due", "event", {"event": "payday", "days_after_event": 0})


def ends(found: list[tuple[date, date]]) -> list[str]:
    return [f"{a.isoformat()}/{b.isoformat()}" for a, b in found]


# -- period enumeration ---------------------------------------------------------------------------


def test_monthly_periods_cover_every_due_date_that_can_land_in_the_window() -> None:
    found = ends(list(periods([MONTHLY], date(2026, 11, 20), date(2027, 1, 4))))
    # Oct (due 20 Nov) through Dec (due 20 Jan); one extra month at each end is harmless.
    assert "2026-10-01/2026-10-31" in found and "2026-12-01/2026-12-31" in found
    assert all(end.split("/")[0].endswith("-01") for end in found)


def test_quarterly_and_annual_periods_are_whole_aligned_periods() -> None:
    quarters = ends(list(periods([QUARTERLY], date(2026, 10, 1), date(2027, 2, 1))))
    assert quarters == ["2026-07-01/2026-09-30", "2026-10-01/2026-12-31"]
    years = ends(list(periods([ANNUAL], date(2026, 12, 1), date(2027, 1, 31))))
    assert years == ["2025-04-01/2026-03-31"]


def test_event_rules_have_no_periods() -> None:
    assert list(periods([EVENT], date(2026, 1, 1), date(2027, 1, 1))) == []


def test_periods_skip_months_no_version_governs() -> None:
    late = rule(
        "in.monthly.due",
        "monthly",
        {"months_after_period_end": 1, "day": 20},
        effective_from=date(2026, 11, 1),
    )
    assert ends(list(periods([late], date(2026, 11, 1), date(2027, 1, 31)))) == [
        "2026-11-01/2026-11-30",
        "2026-12-01/2026-12-31",
    ]


def test_replacing_rule_periods_reach_back_as_far_as_the_rule_it_replaces() -> None:
    program = rule(
        "in.program.due",
        "quarterly",
        {"fixed_dates": {"2026-09-30": "2026-11-25"}, "replaces": "in.quarterly.due"},
    )
    window = (date(2026, 9, 26), date(2026, 10, 29))
    assert "2026-07-01/2026-09-30" not in ends(list(periods([program], *window)))
    assert "2026-07-01/2026-09-30" in ends(list(periods([program], *window, replaced=[QUARTERLY])))


# -- status ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("due", "lodged", "expected"),
    [
        (date(2026, 10, 25), False, "overdue"),
        (date(2026, 10, 26), False, "due_soon"),
        (date(2026, 10, 29), False, "due_soon"),
        (date(2026, 10, 30), False, "upcoming"),
        (date(2026, 10, 25), True, "lodged"),
    ],
)
def test_status(due: date, lodged: bool, expected: str) -> None:
    assert status(due, date(2026, 10, 26), lodged=lodged) == expected


# -- build_calendar -------------------------------------------------------------------------------


def rows(cal: Any) -> list[tuple[str, str, str, str]]:
    return sorted((e["due_date"], e["rule_id"], e["period"], e["status"]) for e in cal.entries)


def test_window_is_as_of_minus_30_to_as_of_plus_horizon() -> None:
    p = pack(MONTHLY)
    # 20 Oct is exactly as_of - 30; 20 Dec is exactly as_of + 30.
    cal = build_calendar(p, {}, date(2026, 11, 19), 31, production=False)
    assert [r[0] for r in rows(cal)] == ["2026-10-20", "2026-11-20", "2026-12-20"]
    # One day later, 20 Oct is as_of - 31 and drops out; 20 Dec is still as_of + 30.
    cal = build_calendar(p, {}, date(2026, 11, 20), 30, production=False)
    assert [r[0] for r in rows(cal)] == ["2026-11-20", "2026-12-20"]
    cal = build_calendar(p, {}, date(2026, 11, 20), 29, production=False)
    assert [r[0] for r in rows(cal)] == ["2026-11-20"]


def test_entries_carry_lineage_and_lodged_status() -> None:
    profile = {"lodged": [{"rule_id": "in.monthly.due", "period": "2026-10-01/2026-10-31"}]}
    cal = build_calendar(pack(MONTHLY), profile, date(2026, 11, 25), 1, production=False)
    assert cal.entries == [
        {
            "rule_id": "in.monthly.due",
            "form": "MONTHLY",
            "period": "2026-10-01/2026-10-31",
            "due_date": "2026-11-20",
            "status": "lodged",
            "source": SOURCE,
            "pack_version": "v1",
            "verified": False,
        }
    ]
    assert cal.missing == set()


PROGRAM = rule(
    "in.program.due",
    "quarterly",
    {"fixed_dates": {"2026-09-30": "2026-11-25"}, "replaces": "in.quarterly.due"},
    applies_if={"via_agent": True},
)


def test_replaces_is_decided_before_the_window() -> None:
    # Standard Q3 date 28 Oct is in this 3-day window; the program's 25 Nov is not. Neither shows.
    cal = build_calendar(
        pack(QUARTERLY, PROGRAM), {"via_agent": True}, date(2026, 10, 26), 3, production=False
    )
    assert rows(cal) == []
    cal = build_calendar(
        pack(QUARTERLY, PROGRAM), {"via_agent": True}, date(2026, 10, 26), 45, production=False
    )
    assert rows(cal) == [("2026-11-25", "in.program.due", "2026-07-01/2026-09-30", "upcoming")]


def test_periods_outside_the_program_keep_the_standard_date() -> None:
    cal = build_calendar(
        pack(QUARTERLY, PROGRAM), {"via_agent": True}, date(2026, 7, 20), 20, production=False
    )
    assert rows(cal) == [("2026-07-28", "in.quarterly.due", "2026-04-01/2026-06-30", "upcoming")]


def test_rule_not_applying_to_the_profile_does_not_replace() -> None:
    cal = build_calendar(
        pack(QUARTERLY, PROGRAM), {"via_agent": False}, date(2026, 10, 26), 3, production=False
    )
    assert rows(cal) == [("2026-10-28", "in.quarterly.due", "2026-07-01/2026-09-30", "due_soon")]


GATED = rule(
    "in.gated.due", "monthly", {"months_after_period_end": 1, "day": 20}, applies_if={"scheme": "monthly"}
)


def test_missing_fact_is_reported_not_guessed() -> None:
    cal = build_calendar(pack(GATED, MONTHLY), {}, date(2026, 11, 20), 10, production=False)
    assert {r[1] for r in rows(cal)} == {"in.monthly.due"}
    assert cal.missing == {"profile.scheme"}


def test_missing_fact_outside_the_window_is_not_reported() -> None:
    old = rule(
        "in.gated.due",
        "monthly",
        {"months_after_period_end": 1, "day": 20},
        applies_if={"scheme": "monthly"},
        effective_to=date(2025, 12, 31),
    )
    cal = build_calendar(pack(old), {}, date(2026, 11, 20), 10, production=False)
    assert (cal.entries, cal.missing) == ([], set())


def test_unknown_replacing_rule_is_reported_when_it_may_replace_a_listed_entry() -> None:
    cal = build_calendar(pack(QUARTERLY, PROGRAM), {}, date(2026, 10, 26), 3, production=False)
    # The standard date stays listed (the earlier, conservative date) and the gap is named.
    assert rows(cal) == [("2026-10-28", "in.quarterly.due", "2026-07-01/2026-09-30", "due_soon")]
    assert cal.missing == {"profile.via_agent"}


def test_no_profile_at_all_is_reported() -> None:
    cal = build_calendar(pack(GATED), None, date(2026, 11, 20), 10, production=False)
    assert cal.missing == {"profile", "profile.scheme"}


# -- tenant-scoped reader -------------------------------------------------------------------------


def put_profile(
    factory: sessionmaker[Session], client_id: str, tenant_id: str, facts: dict[str, Any]
) -> None:
    with factory.begin() as s:
        s.add(ClientProfile(client_id=client_id, tenant_id=tenant_id, facts=facts))


def test_reader_sees_only_its_own_firm(factory: sessionmaker[Session]) -> None:
    put_profile(factory, "a-client", "firm-a", {"gst_registered": True})
    put_profile(factory, "b-client", "firm-b", {"gst_registered": False})
    reader = TenantReader(factory, "firm-a")
    assert [c.id for c in reader.clients()] == ["a-client"]
    assert reader.client("b-client") is None
    found = reader.client("a-client")
    assert found is not None and found.profile == {"gst_registered": True}
    assert [c.id for c in TenantReader(factory, "firm-b").clients()] == ["b-client"]


def test_reader_ignores_a_profile_row_filed_under_another_firm(factory: sessionmaker[Session]) -> None:
    put_profile(factory, "a-client", "firm-b", {"gst_registered": True})
    found = TenantReader(factory, "firm-a").client("a-client")
    assert found is not None and found.profile is None


# -- the agent ------------------------------------------------------------------------------------


def ctx(factory: sessionmaker[Session], settings: Settings, tenant_id: str = "firm-a") -> AgentContext:
    return AgentContext(tenant_id, "t1", settings, TenantReader(factory, tenant_id))


def test_calendar_for_another_firms_client_is_unknown(
    factory: sessionmaker[Session], settings: Settings
) -> None:
    payload = CalendarBuildRequested(client_id="b-client", as_of=date(2026, 10, 26))
    result = WatchdogAgent().handle(ctx(factory, settings), payload)
    assert (result.outcome, result.missing, result.data) == (Outcome.UNKNOWN, ["client"], {})


def test_calendar_with_no_profile_is_unknown_and_summary_has_no_ids(
    factory: sessionmaker[Session], settings: Settings
) -> None:
    payload = CalendarBuildRequested(client_id="a-client", as_of=date(2026, 12, 20))
    result = WatchdogAgent().handle(ctx(factory, settings), payload)
    assert result.outcome is Outcome.UNKNOWN
    assert "profile" in result.missing and "profile.gst_registered" in result.missing
    assert "a-client" not in result.summary


def test_production_refuses_unverified_rules(factory: sessionmaker[Session], settings: Settings) -> None:
    put_profile(factory, "a-client", "firm-a", {"gst_registered": True, "gst_scheme": "monthly"})
    production = dataclasses.replace(settings, mode=Mode.PRODUCTION)
    payload = CalendarBuildRequested(client_id="a-client", as_of=date(2026, 12, 20))
    result = WatchdogAgent().handle(ctx(factory, production), payload)
    assert result.outcome is Outcome.REFUSED
    assert "calendar" not in result.data


def test_rejects_other_payloads(factory: sessionmaker[Session], settings: Settings) -> None:
    with pytest.raises(TypeError):
        WatchdogAgent().handle(
            ctx(factory, settings),
            HealthCheckRequested.model_validate({"jurisdiction": "in", "identifiers": ["x"]}),
        )


def test_digest_through_the_queue_is_scoped_to_the_calling_firm(
    factory: sessionmaker[Session], settings: Settings
) -> None:
    complete = {
        "gst_registered": True,
        "gst_scheme": "monthly",
        "gstr9_exempt": True,
        "tds_deductor": False,
        "advance_tax_liable": False,
        "itr_category": "other",
        "tax_audit_required": False,
    }
    put_profile(factory, "a-client", "firm-a", complete)
    put_profile(factory, "b-client", "firm-b", {"gst_registered": True, "bas_cycle": "monthly"})
    with factory.begin() as s:
        task_id = enqueue(
            s, tenant_id="firm-a", task_type="digest.requested", payload={"as_of": "2026-12-20"}, actor="test"
        ).id
    Orchestrator(factory, settings, worker_id="w1").run_once()
    with factory() as s:
        task = s.get_one(Task, task_id)
    assert task.status == "done" and task.result is not None
    urgent = task.result["data"]["urgent"]
    assert [(e["client_id"], e["rule_id"], e["status"]) for e in urgent] == [
        ("a-client", "in.gst.gstr3b.monthly.due", "overdue"),  # Oct, due 20 Nov
        ("a-client", "in.gst.gstr1.monthly.due", "overdue"),  # Nov, due 11 Dec
        ("a-client", "in.gst.gstr3b.monthly.due", "due_soon"),  # Nov, due 20 Dec
    ]
    assert task.result["missing"] == []
    assert task.outcome == "ok"


def test_digest_names_clients_with_missing_facts(factory: sessionmaker[Session], settings: Settings) -> None:
    result = WatchdogAgent().handle(ctx(factory, settings), DigestRequested(as_of=date(2026, 12, 20)))
    assert result.outcome is Outcome.UNKNOWN
    assert result.missing and all(m.startswith("a-client: ") for m in result.missing)
    assert "a-client" not in result.summary
