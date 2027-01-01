from __future__ import annotations

import json
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from payloads import VALID_PAYLOADS
from sqlalchemy.orm import Session, sessionmaker

from app import audit, queue
from app.agents import AgentContext
from app.agents.health_check import (
    LOOKUP_TIMEOUT,
    HealthCheckAgent,
    LookupBudget,
    OutOfTime,
    month_bounds,
    month_index,
    period_of,
    unfiled_returns,
)
from app.config import Settings
from app.identifiers import gstin_check_char
from app.models import Task
from app.orchestrator import Orchestrator
from app.rules_engine import RulePack, load_pack
from app.schemas import AgentResult, Outcome
from app.task_types import DigestRequested, HealthCheckRequested
from app.tenant_data import TenantReader
from sim.server import create_sim_app

# Synthetic identifiers only (ZZZ PAN prefix, 9000000xx ABN tail).


def gstin(body14: str) -> str:
    return body14 + gstin_check_char(body14)


ACTIVE = gstin("29ZZZCK0101A1Z")
CANCELLED = gstin("29ZZZCK0102A1Z")
SUSPENDED = gstin("29ZZZCK0103A1Z")
ODD_STATUS = gstin("29ZZZCK0104A1Z")
NOT_FOUND = gstin("29ZZZCK0105A1Z")


def filing(ret: str, period: str, filed_on: str) -> dict[str, str]:
    return {"return": ret, "period": period, "filed_on": filed_on}


@pytest.fixture
def sim(tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Serve a synthetic dataset through ``httpx.get``; returns the list of URLs requested."""
    data = tmp_path / "sim"
    data.mkdir()
    gst = {
        ACTIVE: {"status": "Active", "filings": [filing("GSTR-3B", "2026-09", "2026-10-20")]},
        CANCELLED: {"status": "Cancelled", "filings": []},
        SUSPENDED: {"status": "Suspended", "filings": [filing("GSTR-1", "2026-08", "2026-09-12")]},
        ODD_STATUS: {"status": "Provisional", "filings": []},
    }
    abn = {
        "19900000021": {"abn_status": "Active"},
        "70900000023": {"abn_status": "Cancelled"},
    }
    (data / "gst_taxpayers.json").write_text(json.dumps(gst), encoding="utf-8")
    (data / "abn_records.json").write_text(json.dumps(abn), encoding="utf-8")
    client = TestClient(create_sim_app(data))
    requested: list[str] = []

    def get(url: str, **_: Any) -> httpx.Response:
        requested.append(url)
        return client.get(url.removeprefix(settings.sim_base_url))

    monkeypatch.setattr(httpx, "get", get)
    return requested


def context(settings: Settings) -> AgentContext:
    """The Health Check reads no firm rows, so its reader has no database behind it."""
    return AgentContext("firm-a", "t1", settings, TenantReader(sessionmaker(), "firm-a"))


def run(settings: Settings, jurisdiction: str, ids: list[str]) -> AgentResult:
    payload = HealthCheckRequested.model_validate({"jurisdiction": jurisdiction, "identifiers": ids})
    return HealthCheckAgent().handle(context(settings), payload)


def results(result: AgentResult) -> list[dict[str, Any]]:
    assert result.outcome is Outcome.OK
    return [{k: r[k] for k in ("identifier", "status", "late_filings")} for r in result.data["results"]]


def test_gst_status_mapping_and_input_order(settings: Settings, sim: list[str]) -> None:
    ids = [ODD_STATUS, CANCELLED, ACTIVE, SUSPENDED, NOT_FOUND]
    got = results(run(settings, "in", ids))
    assert [r["identifier"] for r in got] == ids
    assert [r["status"] for r in got] == ["unknown", "inactive", "active", "inactive", "unknown"]


def test_invalid_identifiers_are_never_looked_up(settings: Settings, sim: list[str]) -> None:
    bad_check = ACTIVE[:-1] + ("1" if ACTIVE[-1] == "0" else "0")
    ids = {"in": ["NOT-A-GSTIN", bad_check, "0" * 15], "au": ["51900000025", "12 345", "00 900 000 022"]}
    for jurisdiction, given in ids.items():
        assert results(run(settings, jurisdiction, given)) == [
            {"identifier": i, "status": "invalid", "late_filings": None} for i in given
        ]
    assert sim == []


def test_not_found_is_unknown_with_unknown_late_filings(settings: Settings, sim: list[str]) -> None:
    result = run(settings, "in", [NOT_FOUND])
    assert results(result) == [{"identifier": NOT_FOUND, "status": "unknown", "late_filings": None}]
    assert result.missing and "unknown" in result.missing[0]
    assert NOT_FOUND not in " ".join(result.missing) + result.summary


def test_late_filings_judged_against_pack_due_dates(settings: Settings, sim: list[str]) -> None:
    got = {
        r["identifier"]: r["late_filings"]
        for r in results(run(settings, "in", [ACTIVE, SUSPENDED, CANCELLED]))
    }
    assert got[ACTIVE] == []  # GSTR-3B filed on the 20th: on time
    assert got[SUSPENDED] == [
        {
            "return": "GSTR-1",
            "period": "2026-08",
            "due_date": "2026-09-11",
            "filed_on": "2026-09-12",
            "days_late": 1,
        }
    ]
    assert got[CANCELLED] == []


def test_lineage_records_pack_version_and_rules(settings: Settings, sim: list[str]) -> None:
    result = run(settings, "in", [ACTIVE, SUSPENDED, NOT_FOUND])
    pack = load_pack(settings.packs_dir, "in")
    assert result.data["rule_pack"] == {"jurisdiction": "in", "version": pack.version}
    rules = result.data["rules"]
    assert [r["rule_id"] for r in rules] == ["in.gst.gstr1.monthly.due", "in.gst.gstr3b.monthly.due"]
    assert all(r["source"].startswith("https://") and r["effective_from"] for r in rules)
    by_id = {r["identifier"]: r for r in result.data["results"]}
    assert by_id[ACTIVE]["rule_ids"] == ["in.gst.gstr3b.monthly.due"]
    assert by_id[ACTIVE]["simulated"] is True and by_id[ACTIVE]["registration_status"] == "Active"
    assert "rule_ids" not in by_id[NOT_FOUND]
    if not all(r["verified"] for r in rules):
        assert "not yet verified" in result.summary


@pytest.mark.parametrize(
    "filings",
    [
        None,  # no history published: unknown, not "none"
        "not a list",
        [filing("GSTR-9", "2026-03", "2026-12-31")],  # no monthly rule to judge it by
        [filing("GSTR-1", "2026-Q2", "2026-07-11")],
        [filing("GSTR-1", "2026-13", "2026-07-11")],
        [filing("GSTR-1", "2026-09", "soon")],
        [{"return": "GSTR-1"}],
        ["GSTR-1"],
        [filing("GSTR-3B", "2020-09", "2020-10-20")],  # no rule version governs the period
        [filing("GSTR-3B", "2026-09", "2026-10-20"), filing("GSTR-9", "2026-03", "2026-12-31")],
    ],
)
def test_unjudgeable_filing_history_is_unknown(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch, filings: Any
) -> None:
    record: dict[str, Any] = {"simulated": True, "status": "Active"}
    if filings is not None:
        record["filings"] = filings
    response = httpx.Response(200, json=record, request=httpx.Request("GET", "http://sim"))
    monkeypatch.setattr(httpx, "get", lambda url, **_: response)
    [entry] = run(settings, "in", [ACTIVE]).data["results"]
    assert entry["status"] == "active"
    assert entry["late_filings"] is None
    assert "could not be judged" in entry["detail"]


def test_obligation_none_is_unknown(
    settings: Settings, sim: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RulePack, "obligation", lambda *a, **k: None)
    [entry] = run(settings, "in", [ACTIVE]).data["results"]
    assert entry["late_filings"] is None


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(500, json={"simulated": True}, request=httpx.Request("GET", "http://sim")),
        httpx.Response(200, json={"status": "Active"}, request=httpx.Request("GET", "http://sim")),
        httpx.Response(200, text="<html>", request=httpx.Request("GET", "http://sim")),
        httpx.ConnectError("refused"),
    ],
)
def test_lookup_failure_is_unknown_never_active(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, failure: httpx.Response | Exception
) -> None:
    def get(url: str, **_: Any) -> httpx.Response:
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(httpx, "get", get)
    for jurisdiction, identifier in (("in", ACTIVE), ("au", "19900000021")):
        [entry] = run(settings, jurisdiction, [identifier]).data["results"]
        assert (entry["status"], entry["late_filings"]) == ("unknown", None)
        assert entry["detail"].startswith("lookup failed")


def test_abn_statuses_and_late_filings_always_unknown(settings: Settings, sim: list[str]) -> None:
    result = run(settings, "au", ["19900000021", "70 900 000 023", "51900000024"])
    assert results(result) == [
        {"identifier": "19900000021", "status": "active", "late_filings": None},
        {"identifier": "70 900 000 023", "status": "inactive", "late_filings": None},
        {"identifier": "51900000024", "status": "unknown", "late_filings": None},
    ]
    assert "rule_pack" not in result.data
    assert sim[1].endswith("/abn/70900000023")


def test_production_refuses_without_looking_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def get(url: str, **_: Any) -> httpx.Response:
        raise AssertionError("no lookup in production")

    monkeypatch.setattr(httpx, "get", get)
    prod = make_settings(tmp_path, LODGR_MODE="production")
    result = run(prod, "in", [ACTIVE])
    assert result.outcome is Outcome.REFUSED
    assert "results" not in result.data


def test_month_bounds() -> None:
    assert [d.isoformat() for d in month_bounds("2026-02")] == ["2026-02-01", "2026-02-28"]
    for bad in ("2026-2", "2026/02", "202602X"):
        with pytest.raises(ValueError):
            month_bounds(bad)


def test_rejects_other_payloads(settings: Settings) -> None:
    with pytest.raises(TypeError):
        HealthCheckAgent().handle(context(settings), DigestRequested.model_validate({"as_of": "2026-12-20"}))


def test_through_the_queue_without_a_simulator(factory: sessionmaker[Session], settings: Settings) -> None:
    """Nothing listens at the simulator URL in unit tests: every valid identifier is unknown."""
    with factory.begin() as s:
        task_id = queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type="health_check.requested",
            payload=VALID_PAYLOADS["health_check.requested"],
            actor="test",
        ).id
    assert Orchestrator(factory, settings, worker_id="w1").run_once() == task_id
    with factory() as s:
        task = s.get_one(Task, task_id)
        assert (task.status, task.outcome) == ("done", "ok")
        assert task.result is not None
        assert [r["status"] for r in task.result["data"]["results"]] == ["unknown"]
        assert audit.verify(s).ok


# -- ISS-0021: overall time budget -----------------------------------------------------------------


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_budget_cuts_each_lookup_timeout_to_the_time_left() -> None:
    clock = FakeClock()
    budget = LookupBudget(30, clock=clock)
    try:
        assert budget.run(lambda timeout: timeout) == LOOKUP_TIMEOUT
        clock.now += 25
        assert budget.run(lambda timeout: timeout) == pytest.approx(5)
        assert budget.missed == 0
    finally:
        budget.close()


def test_budget_spent_means_no_more_lookups() -> None:
    clock = FakeClock()
    budget = LookupBudget(1, clock=clock)
    calls: list[float] = []
    clock.now += 1
    try:
        with pytest.raises(OutOfTime, match="not looked up"):
            budget.run(calls.append)
        assert calls == [] and budget.missed == 1
    finally:
        budget.close()


def test_budget_abandons_a_lookup_still_running_at_the_deadline() -> None:
    release = threading.Event()
    budget = LookupBudget(0.2)
    started = time.monotonic()
    try:
        with pytest.raises(OutOfTime, match="still running"):
            budget.run(lambda timeout: release.wait(30))
        with pytest.raises(OutOfTime):
            budget.run(lambda timeout: "never submitted")
    finally:
        budget.close()  # must not wait for the abandoned lookup
        elapsed = time.monotonic() - started
        release.set()
    assert elapsed < 2
    assert budget.missed == 2


def test_hanging_lookup_leaves_the_rest_unknown_within_the_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    timeouts: list[float] = []
    active = {"simulated": True, "status": "Active", "filings": []}

    def get(url: str, *, timeout: float, **_: Any) -> httpx.Response:
        timeouts.append(timeout)
        if url.endswith(NOT_FOUND):
            release.wait(30)
        return httpx.Response(200, json=active, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    budgeted = make_settings(tmp_path, LODGR_HEALTH_CHECK_BUDGET_SECONDS="0.5")
    started = time.monotonic()
    try:
        result = run(budgeted, "in", [ACTIVE, "NOT-A-GSTIN", NOT_FOUND, CANCELLED])
    finally:
        elapsed = time.monotonic() - started
        release.set()
    assert elapsed < 3
    assert all(t <= 0.5 for t in timeouts) and len(timeouts) == 2
    assert results(result) == [
        {"identifier": ACTIVE, "status": "active", "late_filings": []},
        {"identifier": "NOT-A-GSTIN", "status": "invalid", "late_filings": None},
        {"identifier": NOT_FOUND, "status": "unknown", "late_filings": None},
        {"identifier": CANCELLED, "status": "unknown", "late_filings": None},
    ]
    entries = result.data["results"]
    assert "still running" in entries[2]["detail"] and "not looked up" in entries[3]["detail"]
    assert result.data["time_budget"] == {"seconds": 0.5, "not_looked_up_in_time": 2}
    assert "2 GSTIN(s) not looked up within the 0.5-second time budget" in result.summary


# -- ISS-0021: unfiled returns ---------------------------------------------------------------------


def test_month_index_round_trips() -> None:
    assert period_of(month_index(date(2026, 1, 31)) - 1) == "2025-12"
    assert period_of(month_index(date(2026, 10, 25))) == "2026-10"


def monthly_filer(registered: str, filings: list[dict[str, str]]) -> dict[str, Any]:
    return {"filing_frequency": "monthly", "registration_date": registered, "filings": filings}


def test_unfiled_months_from_registration_until_as_of(settings: Settings) -> None:
    pack = load_pack(settings.packs_dir, "in")
    record = monthly_filer(
        "2026-08-14",
        [filing("GSTR-1", "2026-08", "2026-09-11"), filing("GSTR-3B", "2026-08", "2026-09-25")],
    )
    used: list[Any] = []
    got = unfiled_returns(record, date(2026, 10, 20), pack, production=False, used=used)
    # September GSTR-1 (due 11 Oct) is overdue; September GSTR-3B is due on as_of itself: not yet.
    assert got == [{"return": "GSTR-1", "period": "2026-09", "due_date": "2026-10-11", "days_overdue": 9}]
    assert sorted({o.rule_id for o in used}) == ["in.gst.gstr1.monthly.due", "in.gst.gstr3b.monthly.due"]


def test_unfiled_looks_back_twelve_months_at_most(settings: Settings) -> None:
    pack = load_pack(settings.packs_dir, "in")
    got = unfiled_returns(
        monthly_filer("2022-04-01", []), date(2026, 10, 25), pack, production=False, used=[]
    )
    assert got is not None
    assert {u["period"] for u in got} == {f"2025-{m:02d}" for m in range(10, 13)} | {
        f"2026-{m:02d}" for m in range(1, 10)
    }
    assert len(got) == 24 and got[0]["return"] == "GSTR-1" and got[0]["due_date"] == "2025-11-11"


@pytest.mark.parametrize(
    "record",
    [
        {"registration_date": "2026-07-01", "filings": []},  # frequency not stated
        {"filing_frequency": "quarterly", "registration_date": "2026-07-01", "filings": []},
        {"filing_frequency": "monthly", "filings": []},  # registration date not stated
        {"filing_frequency": "monthly", "registration_date": "July 2026", "filings": []},
        {"filing_frequency": "monthly", "registration_date": "2026-07-01"},
        {"filing_frequency": "monthly", "registration_date": "2026-07-01", "filings": ["GSTR-1"]},
        monthly_filer("2020-01-01", []),  # window reaches back before any rule version
    ],
)
def test_unfiled_unknown_when_it_cannot_be_judged(settings: Settings, record: dict[str, Any]) -> None:
    pack = load_pack(settings.packs_dir, "in")
    assert unfiled_returns(record, date(2021, 6, 30), pack, production=False, used=[]) is None


def test_unfiled_unknown_when_the_rule_yields_no_obligation(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = load_pack(settings.packs_dir, "in")
    monkeypatch.setattr(RulePack, "obligation", lambda *a, **k: None)
    record = monthly_filer("2026-07-01", [])
    assert unfiled_returns(record, date(2026, 10, 25), pack, production=False, used=[]) is None


def run_as_of(settings: Settings, jurisdiction: str, ids: list[str], as_of: str | None) -> AgentResult:
    payload = HealthCheckRequested.model_validate(
        {"jurisdiction": jurisdiction, "identifiers": ids, "as_of": as_of}
    )
    return HealthCheckAgent().handle(context(settings), payload)


@pytest.mark.parametrize(
    ("status", "as_of", "unfiled", "detail"),
    [
        ("Active", "2026-10-25", [("GSTR-3B", "2026-09", 5)], None),
        ("Active", None, None, None),
        ("Suspended", "2026-10-25", None, "registration not active"),
    ],
)
def test_agent_reports_unfiled_only_when_it_can_judge(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    as_of: str | None,
    unfiled: list[tuple[str, str, int]] | None,
    detail: str | None,
) -> None:
    record = {
        "simulated": True,
        "status": status,
        **monthly_filer("2026-09-01", [filing("GSTR-1", "2026-09", "2026-10-11")]),
    }
    response = httpx.Response(200, json=record, request=httpx.Request("GET", "http://sim"))
    monkeypatch.setattr(httpx, "get", lambda url, **_: response)
    result = run_as_of(settings, "in", [ACTIVE], as_of)
    [entry] = result.data["results"]
    got = (
        None
        if entry["unfiled"] is None
        else [(u["return"], u["period"], u["days_overdue"]) for u in entry["unfiled"]]
    )
    assert got == unfiled
    assert entry.get("unfiled_detail", "").startswith(detail or "")
    assert (detail is None) == ("unfiled_detail" not in entry)
    if as_of:
        assert result.data["as_of"] == as_of and "unfiled as of" in result.summary
    else:
        assert "as_of" not in result.data


# -- ISS-0044: a cancelled monthly filer owes the months before its cancellation date ---------------


@pytest.mark.parametrize(
    ("registered", "cancelled_from", "periods"),
    [
        # First of a month: that month is wholly after cancellation, so July is the last owed.
        ("2026-05-01", "2026-08-01", ["2026-05", "2026-06", "2026-07"]),
        # Mid-month, and a single day of effect: August is a part month and is owed.
        ("2026-05-01", "2026-08-16", ["2026-05", "2026-06", "2026-07", "2026-08"]),
        ("2026-05-01", "2026-08-02", ["2026-05", "2026-06", "2026-07", "2026-08"]),
        # Cancelled from the registration date itself: no month was ever registered.
        ("2026-05-01", "2026-05-01", []),
        # Cancelled after as_of: the cap is above the window, so the active list is unchanged.
        ("2026-05-01", "2026-12-01", ["2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]),
        # Cancelled before the first judged month (12-month lookback): no month in the window is owed.
        ("2022-04-01", "2024-06-15", []),
    ],
)
def test_unfiled_months_stop_at_the_cancellation_date(
    settings: Settings, registered: str, cancelled_from: str, periods: list[str]
) -> None:
    pack = load_pack(settings.packs_dir, "in")
    got = unfiled_returns(
        monthly_filer(registered, []),
        date(2026, 10, 25),
        pack,
        production=False,
        used=[],
        cancelled_from=date.fromisoformat(cancelled_from),
    )
    assert got is not None
    assert [(u["return"], u["period"]) for u in got] == [
        (form, period) for period in periods for form in ("GSTR-1", "GSTR-3B")
    ]


def test_unfiled_unknown_when_cancelled_before_registration(settings: Settings) -> None:
    pack = load_pack(settings.packs_dir, "in")
    got = unfiled_returns(
        monthly_filer("2026-05-01", []),
        date(2026, 10, 25),
        pack,
        production=False,
        used=[],
        cancelled_from=date(2026, 4, 30),
    )
    assert got is None


@pytest.mark.parametrize(
    ("status", "cancellation", "unfiled", "detail"),
    [
        # Same record as active: Aug GSTR-1 (44 days), Aug GSTR-3B (35), Sep GSTR-3B (5).
        (
            "Active",
            None,
            [("GSTR-1", "2026-08", 44), ("GSTR-3B", "2026-08", 35), ("GSTR-3B", "2026-09", 5)],
            None,
        ),
        ("Cancelled", "2026-09-01", [("GSTR-1", "2026-08", 44), ("GSTR-3B", "2026-08", 35)], None),
        (
            "Cancelled",
            "2026-09-16",
            [("GSTR-1", "2026-08", 44), ("GSTR-3B", "2026-08", 35), ("GSTR-3B", "2026-09", 5)],
            None,
        ),
        ("Cancelled", "2026-08-01", [], None),
        ("Cancelled", "2026-07-31", None, "filing frequency not shown as monthly"),
        ("Cancelled", None, None, "registration not active"),
        ("Cancelled", "16/09/2026", None, "registration not active"),
        ("Cancelled", 20260916, None, "registration not active"),
        ("Suspended", "2026-09-16", None, "registration not active"),
    ],
)
def test_agent_reports_unfiled_for_a_dated_cancellation_only(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    cancellation: object,
    unfiled: list[tuple[str, str, int]] | None,
    detail: str | None,
) -> None:
    record: dict[str, Any] = {
        "simulated": True,
        "status": status,
        **monthly_filer("2026-08-01", [filing("GSTR-1", "2026-09", "2026-10-11")]),
    }
    if cancellation is not None:
        record["cancellation_date"] = cancellation
    response = httpx.Response(200, json=record, request=httpx.Request("GET", "http://sim"))
    monkeypatch.setattr(httpx, "get", lambda url, **_: response)
    [entry] = run_as_of(settings, "in", [ACTIVE], "2026-10-25").data["results"]
    got = (
        None
        if entry["unfiled"] is None
        else [(u["return"], u["period"], u["days_overdue"]) for u in entry["unfiled"]]
    )
    assert got == unfiled
    assert entry.get("unfiled_detail", "").startswith(detail or "")
    assert (detail is None) == ("unfiled_detail" not in entry)


def test_abn_unfiled_is_unknown_even_with_as_of(settings: Settings, sim: list[str]) -> None:
    result = run_as_of(settings, "au", ["19900000021"], "2026-10-25")
    [entry] = result.data["results"]
    assert entry["status"] == "active" and entry["unfiled"] is None
    assert "unfiled as of" not in result.summary
