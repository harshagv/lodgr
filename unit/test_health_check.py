from __future__ import annotations

import json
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
from app.agents.health_check import HealthCheckAgent, month_bounds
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
    ids = {"in": ["NOT-A-GSTIN", bad_check], "au": ["51900000025", "12 345"]}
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
