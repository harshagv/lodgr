"""Ledger vs bank feed (ISS-0012, ISS-0016): parsing both sides, choosing the bank account and its
currency, pairing, GST coding flags, totals, unknown and refused."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import date, timedelta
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
from app.reconcile import statement_run
from app.reconcile.ledger_vs_feed import (
    SUGGESTED_FIX,
    UNCODED_NOT_ON_STATEMENT_FIX,
    _unusable,
    account_currency,
    reconcile,
    reconcile_lines,
)
from app.reconcile.ledger_vs_feed_sources import (
    BankAccountNotSettled,
    MalformedSource,
    StatementLine,
    money,
    parse_statement,
    parse_xero,
)
from app.reconcile.statement_findings import STATEMENT_FIX
from app.reconcile.statement_run import build_run
from app.schemas import Outcome
from app.task_types import ReconcileRequested
from app.tenant_data import TenantReader
from sim.server import create_sim_app
from unit.conftest import make_settings

B = {"X-Lodgr-Tenant": "firm-b"}
ACCOUNT = {"AccountID": "acc-bank", "Code": "090", "Name": "Cheque", "CurrencyCode": "AUD"}
SAVINGS = {"AccountID": "acc-savings", "Code": "091", "Name": "Savings", "CurrencyCode": "NZD"}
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
        b"Date,Description,Debit,Credit,Balance\n01/07/2026,X,,,\n",
        b"Date,Description,Debit,Credit,Balance\n01/07/2026,X,1.00\n",
        b"\xff\xfe not text",
        b"",
    ],
)
def test_parse_statement_refuses_anything_but_the_australia_layout(raw: bytes) -> None:
    with pytest.raises(MalformedSource):
        parse_statement("doc1", raw)


def test_a_row_that_moves_nothing_is_a_balance_only() -> None:
    """ISS-0107. One with the same amount as debit and as credit is a line, as in India."""
    rows = [b",,1.00", b",0.00,-1.00", b"0.00,0.00,", b"5.00,5.00,1.00", b"5.00,,"]
    raw = b"Date,Description,Debit,Credit,Balance\n" + b"".join(
        b"01/07/2026,X," + row + b"\n" for row in rows
    )
    read = [(s.amount, s.balance, s.balance_only) for s in parse_statement("doc1", raw)]
    assert read == [(0, 1, True), (0, -1, True), (0, None, True), (0, 1, False), (-5, None, False)]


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


def two_account_body(**overrides: Any) -> dict[str, Any]:
    """``xero_body`` with a second bank account that has a feed line and a transaction of its own."""
    body = xero_body()
    del body["BankAccount"]
    body["BankAccounts"] = [ACCOUNT, SAVINGS]
    body["StatementLines"] = [{**f, "BankAccountID": "acc-bank"} for f in body["StatementLines"]] + [
        {"StatementLineID": "s1", "PostedDate": "2026-07-03", "Amount": 9, "BankAccountID": "acc-savings"}
    ]
    interest = txn("ts", "2026-07-03", "RECEIVE", 9, item("200", "OUTPUT", 0), account=SAVINGS)
    body["BankTransactions"] = [*body["BankTransactions"], interest]
    return {**body, **overrides}


def ids(body: dict[str, Any], code: str | None = None) -> tuple[list[str], list[str], str | None]:
    xero = parse_xero(body, code)
    return [f.id for f in xero.feed], [t.id for t in xero.transactions], xero.currency


def test_parse_xero_reads_only_the_named_bank_account() -> None:
    assert ids(two_account_body(), "090") == (["f1", "f2"], ["t1", "t2"], "AUD")
    assert ids(two_account_body(), "091") == (["s1"], ["ts"], "NZD")
    # What is left out is only dated, for a caller that needs the whole organisation (the BAS).
    assert parse_xero(two_account_body(), "090").other_account_dates == (date(2026, 7, 2), date(2026, 7, 3))


@pytest.mark.parametrize("code", [None, "092", "Cheque", "acc-bank"])
def test_several_bank_accounts_need_one_named_by_its_code(code: str | None) -> None:
    with pytest.raises(BankAccountNotSettled):
        parse_xero(two_account_body(), code)


@pytest.mark.parametrize("shape", [{}, {"BankAccount": None, "BankAccounts": [ACCOUNT]}])
def test_an_only_bank_account_needs_no_name_but_a_wrong_name_is_not_ignored(shape: dict[str, Any]) -> None:
    body = xero_body(**shape)
    assert ids(body) == ids(body, "090") == (["f1", "f2"], ["t1", "t2"], "AUD")
    with pytest.raises(BankAccountNotSettled):
        parse_xero(body, "091")


def test_a_feed_line_naming_another_account_is_dropped_even_with_one_account() -> None:
    lines = xero_body()["StatementLines"]
    body = xero_body(StatementLines=[lines[0], {**lines[1], "BankAccountID": "acc-savings"}])
    assert ids(body)[0] == ["f1"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"BankAccounts": []},
        {"BankAccounts": "nope"},
        {"BankAccounts": [ACCOUNT, {**SAVINGS, "AccountID": "acc-bank"}]},
        {"BankAccounts": [ACCOUNT, {**SAVINGS, "Code": "090"}]},
        {"BankAccount": ACCOUNT},
        {"StatementLines": xero_body()["StatementLines"]},  # which account each is on is not stated
    ],
)
def test_parse_xero_refuses_malformed_bank_accounts(overrides: dict[str, Any]) -> None:
    with pytest.raises(MalformedSource) as caught:
        parse_xero(two_account_body(**overrides), "090")
    assert not isinstance(caught.value, BankAccountNotSettled)


JULY = (date(2026, 7, 1), date(2026, 7, 31))


@pytest.mark.parametrize(
    ("account", "transactions", "currency"),
    [
        ("USD", [], "USD"),
        ("USD", ["USD", None], "USD"),
        (None, ["USD", "USD"], "USD"),  # the account was sent without one; its transactions state it
        (None, [], None),
        (None, [None], None),
        (None, ["AUD", "USD"], None),
        ("AUD", ["USD"], None),
        ("US dollars", [], None),
    ],
)
def test_the_currency_is_what_xero_states_never_a_default(
    account: str | None, transactions: list[str | None], currency: str | None
) -> None:
    body = xero_body(
        BankAccount={**ACCOUNT, "CurrencyCode": account},
        BankTransactions=[
            {**txn(f"t{i}", "2026-07-01", "SPEND", 1), "CurrencyCode": code}
            for i, code in enumerate(transactions)
        ]
        # Outside the period: no figure uses it.
        + [{**txn("later", "2026-08-01", "SPEND", 1), "CurrencyCode": "NZD"}],
    )
    assert parse_xero(body).currency == account
    assert account_currency(parse_xero(body), *JULY) == currency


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
        "not_on_statement_total": "-7.00",
        "unmatched_transaction_total": "-3.00",
        "gst_coding_mismatch_total": "0.00",
        "gst_coding_unchecked_total": "0.64",
        # 2194.50 + 5.50 - 1091.00 - 7.00 - 3.00 - 1090.00: f4 is uncoded and also not on the
        # statement, so the contract's formula takes off -9.00 the bank side never had.
        "unexplained_difference": "9.00",
    }


@pytest.mark.parametrize(
    ("feed", "transactions", "totals"),
    [
        # (not_on_statement, unmatched_transaction, unexplained_difference)
        ([("f1", 5)], [("t1", 5), ("t2", 7)], ("0.00", "-7.00", "0.00")),
        ([("f1", 5), ("f2", 8)], [("t1", 5), ("t2", 8)], ("-8.00", "0.00", "0.00")),
        ([("f1", 5), ("f2", 8)], [("t1", 5), ("t2", 8), ("t3", 7)], ("-8.00", "-7.00", "0.00")),
    ],
)
def test_the_difference_adds_back_what_only_xero_has(
    feed: list[tuple[str, int]], transactions: list[tuple[str, int]], totals: tuple[str, str, str]
) -> None:
    body = xero_body(
        StatementLines=[{"StatementLineID": f, "PostedDate": "2026-07-02", "Amount": -n} for f, n in feed],
        BankTransactions=[txn(t, "2026-07-02", "SPEND", n) for t, n in transactions],
    )
    got = reconcile_lines([line(2, 2, "-5.00")], parse_xero(body), *JULY)["totals"]
    assert (
        got["not_on_statement_total"],
        got["unmatched_transaction_total"],
        got["unexplained_difference"],
    ) == totals


def test_an_uncoded_line_the_statement_lacks_gets_its_own_advice() -> None:
    # f1 is on the statement; f2, the same line fed twice, and f3 are not (ISS-0055).
    feed = [("f1", 1, 8), ("f2", 1, 8), ("f3", 2, -9)]
    body = xero_body(
        StatementLines=[
            {"StatementLineID": f, "PostedDate": f"2026-07-0{day}", "Amount": n} for f, day, n in feed
        ],
        BankTransactions=[],
    )
    got = reconcile_lines([line(2, 1, "8.00")], parse_xero(body), *JULY)
    assert [(m["category"], m["lineage"][-1]["locator"], m["suggested_fix"]) for m in got["mismatches"]] == [
        ("uncoded", "StatementLines/f1", SUGGESTED_FIX["uncoded"]),
        ("uncoded", "StatementLines/f2", UNCODED_NOT_ON_STATEMENT_FIX),
        ("uncoded", "StatementLines/f3", UNCODED_NOT_ON_STATEMENT_FIX),
    ]
    assert SUGGESTED_FIX["uncoded"] != UNCODED_NOT_ON_STATEMENT_FIX
    assert (got["totals"]["uncoded_total"], got["totals"]["unexplained_difference"]) == ("7.00", "1.00")


def test_each_gst_category_has_its_own_total_and_does_not_move_the_difference() -> None:
    lines = [item("404", "INPUT", 0.5), item("999", "INPUT", 0.25), item("404", None, 0.13)]
    body = xero_body(BankTransactions=[txn("t2", "2026-07-02", "SPEND", 5.5, *lines)])
    body["StatementLines"] = body["StatementLines"][1:]
    got = reconcile_lines([line(2, 2, "-5.50")], parse_xero(body), *JULY)["totals"]
    assert (got["gst_coding_mismatch_total"], got["gst_coding_unchecked_total"]) == ("0.50", "0.38")
    assert got["unexplained_difference"] == "0.00"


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


def upload(api: TestClient, factory: sessionmaker[Session], settings: Settings, *files: bytes) -> list[str]:
    """Upload bank statements of ``b-client`` and let Intake classify them; their document ids."""
    ids = []
    for content in files:
        r = api.post(
            "/api/clients/b-client/documents", headers=B, files={"file": ("s.csv", content, "text/csv")}
        )
        assert r.status_code == 201, r.text
        ids.append(r.json()["document_id"])
    orchestrator = Orchestrator(factory, settings, worker_id="w1")
    while orchestrator.run_once() is not None:
        pass
    return ids


def test_the_same_bytes_uploaded_again_are_counted_once_and_said_to_be(
    ctx: AgentContext,
    api: TestClient,
    factory: sessionmaker[Session],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    serve(monkeypatch, tmp_path, {"org-b": xero_body()})
    once = reconcile(ctx, PAYLOAD)
    assert once.data.pop("statement_findings") == []
    [again] = upload(api, factory, settings, STATEMENT)
    twice = reconcile(ctx, PAYLOAD)
    [finding] = twice.data.pop("statement_findings")
    assert finding["finding"] == "repeated_lines" and finding["suggested_fix"]
    # The line of 30 June is outside the period.
    assert finding["lineage"] == [{"document_id": again, "locator": f"line:{n}"} for n in (3, 5)]
    assert twice.data == once.data


def test_a_break_is_unknown_with_its_figures_and_asks_xero_nothing(
    ctx: AgentContext,
    api: TestClient,
    factory: sessionmaker[Session],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Xero was read although the bank side is unknown")

    monkeypatch.setattr(httpx, "get", no_network)
    header = STATEMENT.splitlines()[0]
    upload(api, factory, settings, header + b"\n20/07/2026,X,1.10,,2000.00\n")
    result = reconcile(ctx, PAYLOAD)
    assert (result.outcome, result.missing) == (Outcome.UNKNOWN, ["document.bank_statement"])
    assert set(result.data) == {"kind", "period", "currency", "statement_findings"}
    [finding] = result.data["statement_findings"]
    assert {k: v for k, v in finding.items() if k not in ("lineage", "suggested_fix")} == {
        "finding": "balances_do_not_run_on",
        "date_before": "2026-07-02",
        "date_after": "2026-07-20",
        "balance_before": "2084.50",
        "balance_after": "2001.10",
        "difference": "-83.40",
    }
    assert "from 2026-07-02 to 2026-07-20" in result.summary


def test_an_order_nothing_settles_gives_no_opening_or_closing_balance() -> None:
    lines = [line(2, 1, "5.00", "105.00"), line(3, 1, "-5.00", "100.00")]
    got = reconcile_lines(
        lines, parse_xero(xero_body()), *JULY, opening_settled=False, closing_settled=False
    )["totals"]
    assert (got["opening_balance_per_bank"], got["closing_balance_per_bank"]) == (None, None)
    assert got["bank_net_movement"] == "0.00"


@pytest.mark.parametrize("breaks", [1, 40, 41, 800])
def test_a_summary_names_the_dates_of_breaks_within_its_limit(breaks: int) -> None:
    days = [date(2024, 1, 1) + timedelta(days=n) for n in range(breaks + 1)]
    lines = [StatementLine("doc1", n, day, Decimal(1), Decimal(0)) for n, day in enumerate(days, start=2)]
    run = build_run([lines], days[0], days[-1])
    result = _unusable(PAYLOAD, run)
    assert len(result.data["statement_findings"]) == breaks and len(result.summary) <= 4000
    named = [day for day in days if day.isoformat() in result.summary]
    assert named == days[:250]
    assert ("later dates" in result.summary) is (len(days) > 250)


def test_statements_placed_only_because_they_fit_are_said_to_be(
    ctx: AgentContext,
    api: TestClient,
    factory: sessionmaker[Session],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    serve(monkeypatch, tmp_path, {"org-b": xero_body()})
    header = STATEMENT.splitlines()[0]
    # On 20 July, after the last line of STATEMENT: to 2,089.50, then without a balance to 2,087.50.
    rows = [b"20/07/2026,X,,5.00,2089.50", b"20/07/2026,X,2.00,,", b"20/07/2026,X,,1.00,2088.50"]
    ids = upload(api, factory, settings, *(header + b"\n" + row + b"\n" for row in rows))
    result = reconcile(ctx, PAYLOAD)
    assert result.outcome is Outcome.OK, result.summary
    assert result.data["statement_findings"] == [
        {
            "finding": "placed_by_fit",
            "lineage": [{"document_id": ids[1], "locator": "line:2"}],
            "suggested_fix": STATEMENT_FIX["placed_by_fit"],
        }
    ]
    assert result.data["totals"]["closing_balance_per_bank"] == "2088.50"
    assert result.summary.endswith("See statement_findings.")


def test_every_statement_finding_has_advice() -> None:
    names = {statement_run.BREAK, statement_run.UNSETTLED, statement_run.EMPTY}
    names |= {statement_run.REPEATED, statement_run.UNCHECKED, statement_run.ORDER, statement_run.PLACED}
    assert set(STATEMENT_FIX) == names and all(STATEMENT_FIX.values())


def test_a_break_within_one_file_asks_for_that_file_again(
    ctx: AgentContext,
    api: TestClient,
    factory: sessionmaker[Session],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """ISS-0107. No other statement is missing between a balance row and a line of its own file."""
    serve(monkeypatch, tmp_path, {"org-b": xero_body()})
    header = STATEMENT.splitlines()[0]
    rows = [b"06/07/2026,OPENING BALANCE,,,1000.00", b"07/07/2026,X,50.00,,", b"08/07/2026,X,,20.00,900.00"]
    [document] = upload(api, factory, settings, b"\n".join([header, *rows]) + b"\n")
    result = reconcile(ctx, PAYLOAD)
    assert (result.outcome, result.missing) == (Outcome.UNKNOWN, ["document.bank_statement"])
    inside, between = result.data["statement_findings"]
    assert inside["lineage"] == [{"document_id": document, "locator": f"line:{n}"} for n in (2, 4)]
    assert (inside["finding"], inside["difference"]) == ("balances_do_not_run_on", "-70.00")
    assert "missing from the file" in inside["suggested_fix"]
    # Nor does the file run on from STATEMENT.
    assert (between["finding"], between["suggested_fix"]) == (
        inside["finding"],
        STATEMENT_FIX[inside["finding"]],
    )


def findings_in_the_readme() -> dict[str, str]:
    """What README.md says of each finding, by name."""
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    table = readme.split("| Finding | Run | Meaning |\n|---|---|---|\n")[1].split("\n\n")[0]
    return {row.split("`")[1]: row.split(" | ", 2)[2] for row in table.splitlines()}


def test_readme_asks_for_statements_of_whole_days() -> None:
    """ISS-0102: what no finding shows has to be said where a firm reads how to upload, for both countries."""
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    section = readme.split("**The bank statements (Australia and India).**")[1].split("| Finding | Run |")[0]
    [advice] = [text for text in section.split("\n\n") if "whole days" in text]
    advice = " ".join(advice.split())
    assert advice.startswith("Upload statements that hold whole days")
    assert "an `ok` run can then have a line too few or too many, the total can be wrong" in advice
    # What an opening or closing balance row does is said once, there too (ISS-0107, ISS-0108).
    assert "opening or closing balance" in section and readme.count("moves nothing") == 1


def test_the_advice_that_asks_for_a_statement_says_that_the_whole_period_is_best() -> None:
    """ISS-0095: only a statement with a line on each side of the period settles these findings for certain.
    A shorter one may be offered after it, never as certain, and where the run is ok with what it can cost."""
    ok = {statement_run.UNCHECKED, statement_run.ORDER, statement_run.PLACED}
    for texts in (STATEMENT_FIX, findings_in_the_readme()):
        assert set(texts) == set(STATEMENT_FIX)
        asks = {
            name for name, text in texts.items() if re.search("every balance|balance after each line", text)
        }
        assert asks == ok | {statement_run.UNSETTLED}
        for text in (texts[name] for name in asks):
            whole = re.search("whole period, (with )?a day before it and a day after it", text)
            assert whole and re.search("days (with|have no) lines", text), text
            for shorter in re.finditer(r"(shorter|earlier (day|one)|day before these)[^.]*", text):
                assert whole.end() < shorter.start() and "mostly" in shorter[0], text
                assert text == texts[statement_run.UNSETTLED] or "unknown" in shorter[0], text
    # An account with no line before the period, or none after it yet, needs the other way out.
    for name in (statement_run.UNCHECKED, statement_run.UNSETTLED):
        assert re.search("withdraw .*without balances", STATEMENT_FIX[name]), name


def test_a_statement_for_the_whole_period_settles_what_a_shorter_one_leaves_in_doubt() -> None:
    """The example of ISS-0095: why the advice says so. A file for each line, two of them without a balance."""
    amounts = [(8, "-33.00"), (9, "120.00"), (9, "-9.90"), (10, "-18.50"), (11, "64.20")]
    bank, balance = [], Decimal("1000.00")
    for line, (day, amount) in enumerate(amounts, start=2):
        balance += Decimal(amount)
        bank.append(StatementLine("advised", line, date(2026, 7, day), Decimal(amount), balance))
    files = [[replace(s, document_id=f"file-{s.line}")] for s in bank[1:]]
    for blank in (0, 2):
        files[blank] = [replace(files[blank][0], balance=None)]
    outcomes = []
    for advised in ([], bank[:4], bank):  # none; from the day before the 120.00 to the day after; all
        run = build_run([*files, advised], date(2026, 7, 9), date(2026, 7, 10))
        outcomes.append((run.usable, [f.name for f in run.findings]))
    assert outcomes == [
        (True, [statement_run.UNCHECKED]),
        (False, [statement_run.UNSETTLED]),
        (True, [statement_run.REPEATED]),
    ]


def test_unknown_organisation_and_malformed_feed_are_unknown(
    ctx: AgentContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serve(monkeypatch, tmp_path, {"org-b": xero_body(StatementLines=None)})
    malformed = reconcile(ctx, PAYLOAD)
    assert (malformed.outcome, malformed.missing) == (Outcome.UNKNOWN, ["connector.xero"])
    assert "mismatches" not in malformed.data
    no_org = reconcile(ctx, PAYLOAD.model_copy(update={"client_id": "nobody"}))
    assert (no_org.outcome, no_org.missing) == (Outcome.UNKNOWN, ["client"])


def set_profile(api: TestClient, **facts: Any) -> None:
    profile = {"xero_organisation": "org-b", **facts}
    r = api.put("/api/clients/b-client/profile", headers=B, json={"profile": profile})
    assert r.status_code == 200, r.text


def test_the_profile_names_the_bank_account(
    ctx: AgentContext, api: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serve(monkeypatch, tmp_path, {"org-b": two_account_body()})
    # None, blank, not in Xero, and a number (never coerced to a code): unknown, naming the setting.
    for facts in ({}, {"xero_bank_account": " "}, {"xero_bank_account": "092"}, {"xero_bank_account": 90}):
        set_profile(api, **facts)
        result = reconcile(ctx, PAYLOAD)
        assert (result.outcome, result.missing) == (Outcome.UNKNOWN, ["profile.xero_bank_account"]), facts
        assert result.data == {
            "kind": "ledger_vs_feed",
            "period": "2026-07-01/2026-07-31",
            "currency": None,
        }
    set_profile(api, xero_bank_account=" 090 ")
    result = reconcile(ctx, PAYLOAD)
    assert (result.outcome, result.data["matched_count"]) == (Outcome.OK, 2), result.summary
    assert "s1" not in json.dumps(result.data) and "BankTransactions/ts" not in json.dumps(result.data)


def test_figures_are_labelled_in_the_accounts_currency_or_unknown(
    ctx: AgentContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serve(monkeypatch, tmp_path, {"org-b": xero_body(BankAccount={**ACCOUNT, "CurrencyCode": "USD"})})
    result = reconcile(ctx, PAYLOAD)
    assert (result.outcome, result.data["currency"]) == (Outcome.OK, "USD")
    assert " USD." in result.summary and "AUD" not in result.summary


def test_a_currency_nobody_states_is_unknown(
    ctx: AgentContext, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    serve(monkeypatch, tmp_path, {"org-b": xero_body(BankAccount={"AccountID": "acc-bank", "Code": "090"})})
    result = reconcile(ctx, PAYLOAD)
    assert (result.outcome, result.missing) == (Outcome.UNKNOWN, ["connector.xero"])
    assert result.data["currency"] is None and "totals" not in result.data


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
