"""Ledger vs bank feed (ISS-0012): parsing both sides, pairing, GST coding flags, unknown and refused."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.agents.base import AgentContext
from app.config import Settings
from app.orchestrator import Orchestrator
from app.reconcile.ledger_vs_feed import reconcile, reconcile_lines
from app.reconcile.ledger_vs_feed_sources import (
    MalformedSource,
    StatementLine,
    money,
    parse_statement,
    parse_xero,
)
from app.schemas import Outcome
from app.task_types import ReconcileRequested
from app.tenant_data import TenantReader
from sim.server import create_sim_app
from unit.conftest import make_settings

B = {"X-Lodgr-Tenant": "firm-b"}
ACCOUNT = {"AccountID": "acc-bank", "Code": "090", "Name": "Cheque"}
STATEMENT = (
    b"Date,Description,Debit,Credit,Balance\r\n"
    b"30/06/2026,BEFORE THE PERIOD,10.00,,990.00\r\n"
    b'01/07/2026,RECEIPT,,"1,100.00","2,090.00"\r\n'
    b"\r\n"
    b"02/07/2026,FEE,5.50,,2084.50\r\n"
)


def txn(tid: str, day: str, kind: str, total: float, *items: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return {
        "BankTransactionID": tid,
        "Type": kind,
        "Status": kw.get("status", "AUTHORISED"),
        "Date": day,
        "BankAccount": kw.get("account", ACCOUNT),
        "LineItems": list(items),
        "Total": total,
    }


def item(code: str | None, tax_type: str | None, tax: float) -> dict[str, Any]:
    return {"AccountCode": code, "TaxType": tax_type, "TaxAmount": tax, "LineAmount": 0}


def xero_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "BankAccount": ACCOUNT,
        "Accounts": [
            {"Code": "200", "TaxType": "OUTPUT"},
            {"Code": "404", "TaxType": "INPUTTAXED"},
            {"Name": "an account with no code", "TaxType": "BASEXCLUDED"},
        ],
        "StatementLines": [
            {"StatementLineID": "f1", "PostedDate": "2026-07-01", "Amount": 1100},
            {"StatementLineID": "f2", "PostedDate": "2026-07-02", "Amount": -5.5},
        ],
        "BankTransactions": [
            txn("t1", "2026-07-01", "RECEIVE", 1100, item("200", "OUTPUT", 100)),
            txn("t2", "2026-07-02", "SPEND", 5.5, item("404", "INPUT", 0.5)),
            txn("t3", "2026-07-02", "SPEND", 5.5, item("404", "INPUT", 0.5), status="DELETED"),
            txn("t4", "2026-07-02", "SPEND", 5.5, item("404", "INPUT", 0.5), account={"AccountID": "other"}),
        ],
    }
    return {**body, **overrides}


# -- Sources ---------------------------------------------------------------------------------------


def test_money_is_exact_and_never_negative_zero() -> None:
    assert money(Decimal("-0.00")) == "0.00"
    assert money(Decimal("-4202")) == "-4202.00"


def test_parse_statement_signs_amounts_and_keeps_physical_lines() -> None:
    lines = parse_statement("doc1", STATEMENT)
    assert [(s.line, s.date, s.amount, s.balance) for s in lines] == [
        (2, date(2026, 6, 30), Decimal("-10.00"), Decimal("990.00")),
        (3, date(2026, 7, 1), Decimal("1100.00"), Decimal("2090.00")),
        (5, date(2026, 7, 2), Decimal("-5.50"), Decimal("2084.50")),
    ]


@pytest.mark.parametrize(
    "raw",
    [
        b"Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance\n",
        b"Date,Description,Debit,Credit,Balance\n2026-07-01,X,1.00,,1.00\n",
        b"Date,Description,Debit,Credit,Balance\n01/07/2026,X,1.005,,1.00\n",
        b"Date,Description,Debit,Credit,Balance\n01/07/2026,X,-1.00,,1.00\n",
        b"Date,Description,Debit,Credit,Balance\n01/07/2026,X,,,1.00\n",
        b"Date,Description,Debit,Credit,Balance\n01/07/2026,X,1.00\n",
        b"\xff\xfe not text",
        b"",
    ],
)
def test_parse_statement_refuses_anything_but_the_australia_layout(raw: bytes) -> None:
    with pytest.raises(MalformedSource):
        parse_statement("doc1", raw)


def test_parse_xero_keeps_authorised_transactions_on_the_bank_account() -> None:
    xero = parse_xero(xero_body())
    assert dict(xero.account_tax_types) == {"200": "OUTPUT", "404": "INPUTTAXED"}
    assert [(f.id, f.amount) for f in xero.feed] == [("f1", Decimal("1100.00")), ("f2", Decimal("-5.50"))]
    assert [(t.id, t.amount) for t in xero.transactions] == [
        ("t1", Decimal("1100.00")),
        ("t2", Decimal("-5.50")),
    ]
    assert xero.transactions[1].lines[0].tax_amount == Decimal("0.50")


@pytest.mark.parametrize(
    "overrides",
    [
        {"BankAccount": None},
        {"Accounts": "nope"},
        {"Accounts": [{"Code": "200", "TaxType": "OUTPUT"}, {"Code": "200", "TaxType": "INPUT"}]},
        {"StatementLines": [{"StatementLineID": "f1", "PostedDate": "01/07/2026", "Amount": 1}]},
        {"StatementLines": [{"StatementLineID": "f1", "PostedDate": "2026-07-01", "Amount": 1.005}]},
        {"StatementLines": [{"StatementLineID": "f1", "PostedDate": "2026-07-01", "Amount": True}]},
        {"StatementLines": [{"StatementLineID": "f1", "PostedDate": "2026-07-01", "Amount": "1"}]},
        {
            "StatementLines": [
                {"StatementLineID": "f1", "PostedDate": "2026-07-01", "Amount": 1},
                {"StatementLineID": "f1", "PostedDate": "2026-07-02", "Amount": 2},
            ]
        },
        {"BankTransactions": [txn("t1", "2026-07-01", "TRANSFER", 1)]},
        {"BankTransactions": [txn("t1", "2026-07-01", "SPEND", 1, account=None)]},
        {"BankTransactions": [{**txn("t1", "2026-07-01", "SPEND", 1), "LineItems": None}]},
    ],
)
def test_parse_xero_refuses_a_malformed_body(overrides: dict[str, Any]) -> None:
    with pytest.raises(MalformedSource):
        parse_xero(xero_body(**overrides))


# -- Pairing ---------------------------------------------------------------------------------------


def line(n: int, day: int, amount: str, balance: str | None = None) -> StatementLine:
    return StatementLine(
        "doc1", n, date(2026, 7, day), Decimal(amount), Decimal(balance) if balance else None
    )


def test_every_line_is_paired_once_and_the_rest_is_categorised() -> None:
    body = xero_body(
        StatementLines=[
            {"StatementLineID": "f1", "PostedDate": "2026-07-01", "Amount": 1100},
            {"StatementLineID": "f2", "PostedDate": "2026-07-01", "Amount": 1100},
            {"StatementLineID": "f3", "PostedDate": "2026-07-03", "Amount": -7},
            {"StatementLineID": "f4", "PostedDate": "2026-07-04", "Amount": -9},
            {"StatementLineID": "f9", "PostedDate": "2026-08-01", "Amount": -1},
        ],
        BankTransactions=[
            txn("t1", "2026-07-01", "RECEIVE", 1100, item("200", "OUTPUT", 100)),
            txn("t3", "2026-07-03", "SPEND", 7, item("999", "INPUT", 0.64), item(None, None, 0)),
            txn("t5", "2026-07-05", "SPEND-PREPAYMENT", 3, item("404", "INPUTTAXED", 0)),
        ],
    )
    statement = [line(2, 1, "1100.00", "2100.00"), line(3, 1, "1100.00", "3200.00"), line(4, 2, "-5.50")]
    got = reconcile_lines(statement, parse_xero(body), date(2026, 7, 1), date(2026, 7, 31))
    assert [(m["amount"], [r["locator"] for r in m["lineage"]]) for m in got["matched"]] == [
        ("1100.00", ["line:2", "StatementLines/f1", "BankTransactions/t1"])
    ]
    categories = sorted(
        (m["category"], m["amount"], tuple(r["locator"] for r in m["lineage"])) for m in got["mismatches"]
    )
    assert categories == [
        ("gst_coding_unchecked", "0.00", ("BankTransactions/t3/LineItems/1",)),
        ("gst_coding_unchecked", "0.64", ("BankTransactions/t3/LineItems/0",)),
        ("missing_in_feed", "-5.50", ("line:4",)),
        ("not_on_statement", "-7.00", ("StatementLines/f3", "BankTransactions/t3")),
        ("uncoded", "-9.00", ("StatementLines/f4",)),
        ("uncoded", "1100.00", ("line:3", "StatementLines/f2")),
        ("unmatched_transaction", "-3.00", ("BankTransactions/t5",)),
    ]
    assert all(m["suggested_fix"] for m in got["mismatches"])
    assert got["totals"] == {
        "opening_balance_per_bank": "1000.00",
        "closing_balance_per_bank": None,
        "bank_net_movement": "2194.50",
        "feed_net_movement": "2184.00",
        "ledger_net_movement": "1090.00",
        "missing_in_feed_total": "-5.50",
        "uncoded_total": "1091.00",
        "gst_coding_mismatch_total": "0.00",
        "unexplained_difference": "19.00",
    }


def test_gst_override_is_flagged_with_both_tax_types_and_never_recoded() -> None:
    got = reconcile_lines([], parse_xero(xero_body()), date(2026, 7, 1), date(2026, 7, 31))
    flags = [m for m in got["mismatches"] if m["category"] == "gst_coding_mismatch"]
    assert [(m["amount"], m["account_code"], m["account_tax_type"], m["line_tax_type"]) for m in flags] == [
        ("0.50", "404", "INPUTTAXED", "INPUT")
    ]
    assert got["totals"]["gst_coding_mismatch_total"] == "0.50"
    assert got["totals"]["opening_balance_per_bank"] is None


# -- The kind, end to end through the agent context ------------------------------------------------


@pytest.fixture
def ctx(api: TestClient, factory: sessionmaker[Session], settings: Settings) -> AgentContext:
    r = api.put("/api/clients/b-client/profile", headers=B, json={"profile": {"xero_organisation": "org-b"}})
    assert r.status_code == 200, r.text
    r = api.post(
        "/api/clients/b-client/documents", headers=B, files={"file": ("s.csv", STATEMENT, "text/csv")}
    )
    assert r.status_code == 201, r.text
    orchestrator = Orchestrator(factory, settings, worker_id="w1")
    assert orchestrator.run_once() is not None  # Intake classifies the statement
    return AgentContext("firm-b", "t", settings, TenantReader(factory, "firm-b", orchestrator.documents))


PAYLOAD = ReconcileRequested(
    client_id="b-client", kind="ledger_vs_feed", period_start=date(2026, 7, 1), period_end=date(2026, 7, 31)
)


def serve(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, xero: dict[str, Any]) -> None:
    sim_dir = tmp_path / "sim"
    sim_dir.mkdir()
    (sim_dir / "xero.json").write_text(json.dumps(xero))
    sim = TestClient(create_sim_app(sim_dir))
    monkeypatch.setattr(httpx, "get", lambda url, **_: sim.get(url.replace("http://127.0.0.1:8100", "")))


def test_reconciles_through_the_simulated_xero_connector(
    ctx: AgentContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serve(monkeypatch, tmp_path, {"org-b": xero_body()})
    result = reconcile(ctx, PAYLOAD)
    assert result.outcome is Outcome.OK, result.summary
    assert (result.data["kind"], result.data["currency"], result.data["matched_count"]) == (
        "ledger_vs_feed",
        "AUD",
        2,
    )
    assert result.data["totals"]["opening_balance_per_bank"] == "990.00"
    assert all("document_id" in m["lineage"][0] for m in result.data["matched"])
    assert "org-b" not in result.summary


def test_unknown_organisation_and_malformed_feed_are_unknown(
    ctx: AgentContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serve(monkeypatch, tmp_path, {"org-b": xero_body(StatementLines=None)})
    malformed = reconcile(ctx, PAYLOAD)
    assert (malformed.outcome, malformed.missing) == (Outcome.UNKNOWN, ["connector.xero"])
    assert "mismatches" not in malformed.data
    no_org = reconcile(ctx, PAYLOAD.model_copy(update={"client_id": "nobody"}))
    assert (no_org.outcome, no_org.missing) == (Outcome.UNKNOWN, ["client"])


def test_a_404_from_xero_is_unknown(
    ctx: AgentContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serve(monkeypatch, tmp_path, {"someone-else": xero_body()})
    result = reconcile(ctx, PAYLOAD)
    assert (result.outcome, result.missing) == (Outcome.UNKNOWN, ["connector.xero"])


def test_missing_inputs_are_named(factory: sessionmaker[Session], settings: Settings) -> None:
    data = TenantReader(factory, "firm-b", Orchestrator(factory, settings, worker_id="w1").documents)
    result = reconcile(AgentContext("firm-b", "t", settings, data), PAYLOAD)
    assert (result.outcome, result.missing) == (
        Outcome.UNKNOWN,
        ["profile.xero_organisation", "document.bank_statement"],
    )


def test_production_refuses_before_any_network_call(
    ctx: AgentContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def no_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("network call in production")

    monkeypatch.setattr(httpx, "get", no_network)
    prod = make_settings(tmp_path, LODGR_MODE="production")
    result = reconcile(AgentContext(ctx.tenant_id, ctx.task_id, prod, ctx.data), PAYLOAD)
    assert result.outcome is Outcome.REFUSED
