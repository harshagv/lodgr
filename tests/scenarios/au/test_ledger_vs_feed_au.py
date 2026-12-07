"""Xero ledger vs bank feed vs bank statement (M2, Australia), to the cent.

Golden: au-reco-2026q1 (documents/bank_statement_2026q1.csv, sim/xero.json,
expected/ledger_vs_feed.json; arithmetic in the README). Sources: CLAUDE.md "Agents" (Reconcile:
Xero ledgers vs bank feeds) and the Australia pack row (bank-feed coding in Xero, GST coding
checks); Xero Accounting API BankTransactions
(https://developer.xero.com/documentation/api/accounting/banktransactions: LineItem ``TaxType``
is "used as an override if the default Tax Code for the selected AccountCode is not correct";
the endpoint "does not allow access to any bank statements or direct bank feeds") and Types
(https://developer.xero.com/documentation/api/accounting/types: AU tax types OUTPUT, INPUT,
EXEMPTOUTPUT, INPUTTAXED, BASEXCLUDED, EXEMPTEXPENSES; bank transaction status AUTHORISED or
DELETED).

Interface (``reconcile.requested`` {client_id, kind: "ledger_vs_feed", period_start, period_end};
common rules in tests/m2_support.py item 5):

- Bank side: the client's ``bank_statement`` lines dated in the period (Australia layout
  ``Date,Description,Debit,Credit,Balance``, dates DD/MM/YYYY); signed = Credit - Debit.
- Xero side, through the ``xero`` connector for ``profile.xero_organisation``: the simulator serves
  ``GET /xero/organisations/{org}/bank-transactions`` -> ``{"BankAccount", "Accounts",
  "StatementLines", "BankTransactions"}``. ``Accounts`` and ``BankTransactions`` follow the Xero
  Accounting API; ``StatementLines`` (the feed: ``StatementLineID``, ``PostedDate``, signed
  ``Amount``) is Lodgr's simulator shape, because that API does not expose feeds. Only
  ``AUTHORISED`` transactions count; signed total = +Total for RECEIVE, -Total for SPEND.
- Matching by date and signed amount: statement line <-> feed line <-> bank transaction ->
  ``matched`` (lineage: the CSV line, the feed line and the transaction). A statement line with no
  feed line -> ``missing_in_feed``; a feed line with no transaction -> ``uncoded``. A transaction
  line whose ``TaxType`` differs from its account's default ``TaxType`` ->
  ``gst_coding_mismatch`` (``amount`` = the line's TaxAmount; extra keys ``account_code``,
  ``account_tax_type``, ``line_tax_type``; lineage ``BankTransactions/<id>/LineItems/<i>``). It
  is flagged for the preparer, never recoded.
- ``data.matched``: ``{date, amount, lineage}``; ``data.mismatches``: ``{category, date, amount,
  lineage, suggested_fix, ...}``; ``data.totals``: ``opening_balance_per_bank``,
  ``closing_balance_per_bank``, ``bank_net_movement``, ``feed_net_movement``,
  ``ledger_net_movement``, ``missing_in_feed_total``, ``uncoded_total``,
  ``gst_coding_mismatch_total``, ``unexplained_difference`` (bank net - missing_in_feed - uncoded
  - ledger net; "0.00" when explained).
- Connector failures are unknown, never partial success: no organisation in the profile ->
  ``missing: ["profile.xero_organisation"]``; simulator unreachable -> ``connector.xero``.

Further categories, several bank accounts and currency (Team 1 rulings for ISS-0016, 2026-12-07;
golden au-reco-2026q1 README "ISS-0016 variants"):

- ``not_on_statement``: a feed line paired with an AUTHORISED transaction but with no statement
  line (``amount`` = the feed line's signed amount; lineage the feed line and the transaction).
  ``unmatched_transaction``: an AUTHORISED transaction with no feed line (``amount`` = its signed
  total; lineage the transaction). ``gst_coding_unchecked``: a transaction line whose
  ``AccountCode`` is not in ``Accounts`` or that has no ``TaxType`` (``amount`` = its TaxAmount;
  extra keys as for gst_coding_mismatch, null where absent; lineage the line). The names are kept
  as built; each has a non-empty ``suggested_fix``.
- ``data.totals`` also has ``not_on_statement_total``, ``unmatched_transaction_total`` and
  ``gst_coding_unchecked_total``, and ``unexplained_difference`` = bank net - missing_in_feed -
  uncoded + not_on_statement + unmatched_transaction - ledger net (zero when every line is
  explained, whichever categories occur).
- **Several bank accounts.** The simulator may serve ``BankAccounts`` (a list of ``{AccountID,
  Code, Name, CurrencyCode}``) instead of ``BankAccount``, with each feed line carrying
  ``BankAccountID`` (Lodgr's simulator shape). The bank statement CSV does not say which account
  it is, so with more than one bank account the profile must name it: ``xero_bank_account`` (the
  account's ``Code``). Absent or not a bank account of the organisation -> outcome ``unknown``,
  ``missing: ["profile.xero_bank_account"]``. Named -> only that account's feed lines and
  transactions are reconciled; other accounts' data is neither matched nor flagged.
- **Currency.** ``data.currency`` is the reconciled bank account's ``CurrencyCode`` (Xero Accounts:
  bank accounts carry one); amounts are as the statement, feed and Xero record them, never
  converted and never labelled AUD when the account is not in AUD.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.connectors import Connector, ConnectorNotVerified
from tests.acceptance_support import Harness, golden, load_json, make_settings
from tests.m2_support import (
    as_sorted,
    bad_money,
    expected,
    expected_entry,
    ingest,
    normalise,
    reconcile,
    require_list,
    result_data,
    seed_reco_firm,
)

DATASET = "au-reco-2026q1"
STATEMENT = "bank_statement_2026q1.csv"
EXPECTED = expected(DATASET, "ledger_vs_feed.json")
BASE_KEYS = ("category", "date", "amount", "lineage")
GST_KEYS = (*BASE_KEYS, "account_code", "account_tax_type", "line_tax_type")


def keys_for(entry: dict[str, Any]) -> tuple[str, ...]:
    return GST_KEYS if entry.get("category") == "gst_coding_mismatch" else BASE_KEYS


def run(h: Harness) -> tuple[dict[str, Any], dict[str, str]]:
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    files = ingest(h, tenant_id, client_id, DATASET, [STATEMENT])
    task = reconcile(
        h, tenant_id, client_id, "ledger_vs_feed", EXPECTED["period_start"], EXPECTED["period_end"]
    )
    return task, files


@pytest.fixture
def with_sim(harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]) -> Harness:
    return harness_factory(LODGR_SIM_URL=start_simulator(golden(DATASET) / "sim"))


def test_simulator_serves_the_golden_xero_organisation(start_simulator: Callable[..., str]) -> None:
    """Golden: au-reco-2026q1 (sim/xero.json). Harness check: the simulator answers for the
    golden organisation, marks itself simulated, and 404s an unknown one."""
    base = start_simulator(golden(DATASET) / "sim")
    found = httpx.get(f"{base}/xero/organisations/karri-joinery/bank-transactions", timeout=10)
    assert found.status_code == 200
    assert found.json()["simulated"] is True
    assert len(found.json()["BankTransactions"]) == 8
    assert httpx.get(f"{base}/xero/organisations/nobody/bank-transactions", timeout=10).status_code == 404


def test_ledger_vs_feed_matches_golden_mismatch_list(with_sim: Harness) -> None:
    """Golden: au-reco-2026q1 (expected/ledger_vs_feed.json). July-September 2026: a customer
    receipt that reached the feed but was never coded (uncoded, 8,800.00), a receipt on the bank
    statement that never reached the feed (missing in feed, 3,300.00), and a bank fee on account
    404 (default INPUTTAXED) coded INPUT with 2.00 GST (GST-coding mismatch). A DELETED duplicate
    transaction is ignored."""
    task, files = run(with_sim)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    assert (data.get("kind"), data.get("currency")) == ("ledger_vs_feed", "AUD")
    got = require_list(data, "mismatches", task)
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(
        [expected_entry(m, keys_for(m)) for m in EXPECTED["mismatches"]]
    )
    for m in got:
        assert isinstance(m.get("suggested_fix"), str) and m["suggested_fix"].strip(), m


def test_ledger_vs_feed_totals_are_exact_to_the_cent(with_sim: Harness) -> None:
    """Golden: au-reco-2026q1 (expected/ledger_vs_feed.json totals). Opening 20,000.00, closing
    27,898.00; bank net 7,898.00 = feed net 4,598.00 + 3,300.00 missing in feed; feed net =
    ledger net -4,202.00 + 8,800.00 uncoded."""
    task, _ = run(with_sim)
    data = result_data(task)
    got = data.get("totals")
    assert isinstance(got, dict), task["summary"]
    assert {k: got.get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]
    assert bad_money(data) == []


def test_ledger_vs_feed_lineage_covers_every_line_once(with_sim: Harness) -> None:
    """Golden: au-reco-2026q1. Source: CLAUDE.md non-negotiable 4. The seven three-way matches are
    listed; every statement line (9), feed line (8) and authorised transaction (7) appears once
    across matched pairs and mismatches (the GST flag points at a transaction line, not the
    transaction); the DELETED transaction appears nowhere."""
    task, files = run(with_sim)
    data = result_data(task)
    matched = require_list(data, "matched", task)
    keys = ("date", "amount", "lineage")
    assert data.get("matched_count") == EXPECTED["matched_count"] == len(matched)
    assert as_sorted([normalise(m, keys, files) for m in matched]) == as_sorted(
        [expected_entry(m, keys) for m in EXPECTED["matched"]]
    )
    refs = [
        str(sorted(ref.items()))
        for entry in [*matched, *require_list(data, "mismatches", task)]
        for ref in normalise(entry, ("lineage",), files)["lineage"]
    ]
    assert len(refs) == len(set(refs)) == 9 + 8 + 7 + 1
    deleted = "b7000000-0000-4000-8000-000000000006"
    assert not any(deleted in r for r in refs)


def test_missing_xero_organisation_is_unknown(with_sim: Harness) -> None:
    """Golden: au-reco-2026q1. Source: CLAUDE.md non-negotiable 5. Without
    ``profile.xero_organisation`` there is no ledger to compare: unknown, never 'all uncoded'."""
    tenant_id, client_id = seed_reco_firm(with_sim, DATASET)
    assert with_sim.put_profile(tenant_id, client_id, {"gst_registered": True}).status_code == 200
    ingest(with_sim, tenant_id, client_id, DATASET, [STATEMENT])
    task = reconcile(with_sim, tenant_id, client_id, "ledger_vs_feed", "2026-07-01", "2026-09-30")
    assert task["outcome"] == "unknown", task["summary"]
    assert "profile.xero_organisation" in (task["result"] or {}).get("missing", [])


def test_unreachable_xero_is_unknown_not_partial(harness: Harness) -> None:
    """Golden: au-reco-2026q1. Source: CLAUDE.md non-negotiables 5 and 7. With no simulator
    listening (the harness default), the connector fails: outcome unknown, ``connector.xero``
    missing, and no statement line is reported as missing in feed."""
    task, _ = run(harness)
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert "connector.xero" in result.get("missing", [])
    mismatches = result.get("data", {}).get("mismatches") or []
    assert [m for m in mismatches if m.get("category") == "missing_in_feed"] == []


@pytest.mark.parametrize("name", ["xero", "tally"])
def test_m2_connectors_refuse_in_production(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Source: CLAUDE.md non-negotiable 7 (unverified connectors refuse rather than simulate
    success). The two connectors M2 reconciles through refuse in production before any network
    call (the full sweep is tests/scenarios/test_contract.py)."""

    def no_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(f"{name} attempted a network call in production")

    monkeypatch.setattr(httpx, "get", no_network)
    settings = make_settings(
        tmp_path,
        LODGR_MODE="production",
        DATABASE_URL="postgresql+psycopg://lodgr@127.0.0.1:1/lodgr",
        LODGR_SECRET_KEY="p" * 48,
        LODGR_MODEL_PROVIDER="none",
    )
    with pytest.raises(ConnectorNotVerified):
        Connector(name, settings).get_json("/organisations/karri-joinery/bank-transactions")


def test_xero_export_file_matches_simulator_data() -> None:
    """Golden: au-reco-2026q1. Harness check: the uploaded-export fixture holds the same
    BankTransactions the simulator serves."""
    served = load_json(golden(DATASET) / "sim" / "xero.json")["karri-joinery"]["BankTransactions"]
    exported = load_json(golden(DATASET) / "documents" / "xero_bank_transactions.json")["BankTransactions"]
    assert exported == served


# -- ISS-0016 variants (built from the golden simulator data in each test's tmp_path) -------------

CHEQUE_ID = "a0000000-0000-4000-8000-000000000090"
SAVINGS_ID = "a0000000-0000-4000-8000-000000000091"
EXTRA_KEYS = ("category", "date", "amount", "lineage", "account_code", "account_tax_type", "line_tax_type")


def _golden_org() -> dict[str, Any]:
    org: dict[str, Any] = load_json(golden(DATASET) / "sim" / "xero.json")["karri-joinery"]
    return org


def _transaction(
    number: int, kind: str, when: str, total: str, account: str, tax: str, gst: str
) -> dict[str, Any]:
    """A Xero BankTransaction on the cheque account, shaped like the golden ones."""
    t = json.loads(json.dumps(_golden_org()["BankTransactions"][2]))
    t["BankTransactionID"] = f"b7000000-0000-4000-8000-0000000000{number:02d}"
    t["Type"], t["Date"] = kind, when
    t["LineItems"] = [
        {
            **t["LineItems"][0],
            "LineItemID": f"11000000-0000-4000-8000-0000000000{number:02d}",
            "UnitAmount": json.loads(total),
            "LineAmount": json.loads(total),
            "AccountCode": account,
            "TaxType": tax,
            "TaxAmount": json.loads(gst),
        }
    ]
    t["Total"] = json.loads(total)
    t["TotalTax"] = json.loads(gst)
    t["SubTotal"] = json.loads(str(Decimal(total) - Decimal(gst)))
    return t


def _run_variant(
    tmp_path: Path,
    harness_factory: Callable[..., Harness],
    start_simulator: Callable[..., str],
    org: dict[str, Any],
    profile_extra: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    sim = tmp_path / "sim"
    sim.mkdir()
    (sim / "xero.json").write_text(json.dumps({"karri-joinery": org}), encoding="utf-8")
    h = harness_factory(LODGR_SIM_URL=start_simulator(sim))
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    if profile_extra:
        profile = {**load_json(golden(DATASET) / "clients.json")["clients"][0]["profile"], **profile_extra}
        assert h.put_profile(tenant_id, client_id, profile).status_code == 200
    files = ingest(h, tenant_id, client_id, DATASET, [STATEMENT])
    task = reconcile(h, tenant_id, client_id, "ledger_vs_feed", "2026-07-01", "2026-09-30")
    return task, files


def _golden_mismatches() -> list[dict[str, Any]]:
    return [expected_entry(m, keys_for(m)) for m in EXPECTED["mismatches"]]


def _xero(locator: str) -> dict[str, str]:
    return {"connector": "xero", "locator": locator}


def test_feed_line_not_on_statement_is_flagged(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (a): feed line sl-0009 of 25 Sep 2026,
    -150.00, coded by transaction #9 (SPEND 461 INPUT, GST 13.64), not on the uploaded statement.
    Source: Xero Accounting API BankTransactions,
    https://developer.xero.com/documentation/api/accounting/banktransactions, and CLAUDE.md
    non-negotiable 4 (every line accounted for). It is ``not_on_statement`` -150.00 with the feed
    line and the transaction as lineage; feed net 4,448.00, ledger net -4,352.00,
    not_on_statement_total -150.00 and the difference stays explained: 7,898.00 - 3,300.00 -
    8,800.00 + (-150.00) + 0.00 - (-4,352.00) = 0.00."""
    org = _golden_org()
    txn = _transaction(9, "SPEND", "2026-09-25", "150", "461", "INPUT", "13.64")
    org["BankTransactions"].append(txn)
    org["StatementLines"].append(
        {
            "StatementLineID": "sl-0009",
            "PostedDate": "2026-09-25",
            "Amount": -150,
            "Payee": "",
            "Description": "OFFICE SUPPLIES",
            "Reference": "",
        }
    )
    task, files = _run_variant(tmp_path, harness_factory, start_simulator, org)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    got = require_list(data, "mismatches", task)
    entry = {
        "category": "not_on_statement",
        "date": "2026-09-25",
        "amount": "-150.00",
        "lineage": sorted(
            [_xero("StatementLines/sl-0009"), _xero(f"BankTransactions/{txn['BankTransactionID']}")], key=str
        ),
    }
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(
        [*_golden_mismatches(), expected_entry(entry, BASE_KEYS)]
    )
    assert all(isinstance(m.get("suggested_fix"), str) and m["suggested_fix"].strip() for m in got)
    totals = data.get("totals") or {}
    assert {
        k: totals.get(k)
        for k in (
            "feed_net_movement",
            "ledger_net_movement",
            "not_on_statement_total",
            "unmatched_transaction_total",
            "unexplained_difference",
        )
    } == {
        "feed_net_movement": "4448.00",
        "ledger_net_movement": "-4352.00",
        "not_on_statement_total": "-150.00",
        "unmatched_transaction_total": "0.00",
        "unexplained_difference": "0.00",
    }


def test_transaction_without_feed_line_is_flagged(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (b): transaction #10 of 12 Sep 2026, SPEND
    310 INPUT 330.00 (GST 30.00), entered by hand with no feed line and no statement line. Source:
    Xero Accounting API BankTransactions (as above) and CLAUDE.md non-negotiable 4. It is
    ``unmatched_transaction`` -330.00 with the transaction as lineage; ledger net -4,532.00,
    unmatched_transaction_total -330.00, and the difference stays explained (0.00)."""
    org = _golden_org()
    txn = _transaction(10, "SPEND", "2026-09-12", "330", "310", "INPUT", "30")
    org["BankTransactions"].append(txn)
    task, files = _run_variant(tmp_path, harness_factory, start_simulator, org)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    got = require_list(data, "mismatches", task)
    entry = {
        "category": "unmatched_transaction",
        "date": "2026-09-12",
        "amount": "-330.00",
        "lineage": [_xero(f"BankTransactions/{txn['BankTransactionID']}")],
    }
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(
        [*_golden_mismatches(), expected_entry(entry, BASE_KEYS)]
    )
    totals = data.get("totals") or {}
    assert {
        k: totals.get(k)
        for k in (
            "ledger_net_movement",
            "not_on_statement_total",
            "unmatched_transaction_total",
            "unexplained_difference",
        )
    } == {
        "ledger_net_movement": "-4532.00",
        "not_on_statement_total": "0.00",
        "unmatched_transaction_total": "-330.00",
        "unexplained_difference": "0.00",
    }


def test_line_without_checkable_gst_coding_is_flagged(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (c): transaction #3's line moved to
    account 469 (not in the chart) and transaction #7's line with no TaxType. Source: Xero
    Accounting API Accounts (an account's default TaxType),
    https://developer.xero.com/documentation/api/accounting/accounts, and CLAUDE.md "Model
    guardrails" (never silent). Both stay three-way matched; each line is
    ``gst_coding_unchecked`` with its TaxAmount (20.00; 90.00), the account code, the account's
    default (null for 469) and the line's tax type (null for #7); gst_coding_unchecked_total
    110.00; gst_coding_mismatch_total stays 2.00."""
    org = _golden_org()
    org["BankTransactions"][2]["LineItems"][0]["AccountCode"] = "469"
    del org["BankTransactions"][6]["LineItems"][0]["TaxType"]
    task, files = _run_variant(tmp_path, harness_factory, start_simulator, org)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    unchecked = [
        m for m in require_list(data, "mismatches", task) if m.get("category") == "gst_coding_unchecked"
    ]
    assert as_sorted([normalise(m, EXTRA_KEYS, files) for m in unchecked]) == as_sorted(
        [
            {
                "category": "gst_coding_unchecked",
                "date": "2026-07-15",
                "amount": "20.00",
                "lineage": [_xero("BankTransactions/b7000000-0000-4000-8000-000000000003/LineItems/0")],
                "account_code": "469",
                "account_tax_type": None,
                "line_tax_type": "INPUT",
            },
            {
                "category": "gst_coding_unchecked",
                "date": "2026-09-05",
                "amount": "90.00",
                "lineage": [_xero("BankTransactions/b7000000-0000-4000-8000-000000000007/LineItems/0")],
                "account_code": "445",
                "account_tax_type": "INPUT",
                "line_tax_type": None,
            },
        ]
    )
    assert all(m["suggested_fix"].strip() for m in unchecked)
    totals = data.get("totals") or {}
    assert (totals.get("gst_coding_unchecked_total"), totals.get("gst_coding_mismatch_total")) == (
        "110.00",
        "2.00",
    )
    assert data.get("matched_count") == EXPECTED["matched_count"]


def _two_account_org() -> dict[str, Any]:
    """The golden organisation with a second bank account (savings, 091) that has its own feed
    line and transaction (30 Sep interest +12.50)."""
    org = _golden_org()
    del org["BankAccount"]
    org["BankAccounts"] = [
        {"AccountID": CHEQUE_ID, "Code": "090", "Name": "Business Cheque Account", "CurrencyCode": "AUD"},
        {"AccountID": SAVINGS_ID, "Code": "091", "Name": "Business Savings Account", "CurrencyCode": "AUD"},
    ]
    org["Accounts"].append(
        {
            "AccountID": SAVINGS_ID,
            "Code": "091",
            "Name": "Business Savings Account",
            "Type": "BANK",
            "TaxType": "BASEXCLUDED",
        }
    )
    for line in org["StatementLines"]:
        line["BankAccountID"] = CHEQUE_ID
    org["StatementLines"].append(
        {
            "StatementLineID": "sl-0101",
            "BankAccountID": SAVINGS_ID,
            "PostedDate": "2026-09-30",
            "Amount": 12.5,
            "Payee": "",
            "Description": "INTEREST",
            "Reference": "",
        }
    )
    interest = _transaction(11, "RECEIVE", "2026-09-30", "12.50", "270", "INPUTTAXED", "0")
    interest["BankAccount"] = {"AccountID": SAVINGS_ID, "Code": "091", "Name": "Business Savings Account"}
    org["BankTransactions"].append(interest)
    return org


def test_client_with_two_bank_accounts_reconciles_the_named_one(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (d), with ``profile.xero_bank_account:
    "090"``. Source: Xero Accounting API Accounts (an organisation has several BANK accounts,
    each with its own Code) and CLAUDE.md non-negotiable 5. Only the cheque account is
    reconciled against the uploaded statement: mismatches, matched pairs and totals are exactly
    the golden ones; the savings account's feed line and interest receipt appear nowhere."""
    task, files = _run_variant(
        tmp_path, harness_factory, start_simulator, _two_account_org(), {"xero_bank_account": "090"}
    )
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    got = require_list(data, "mismatches", task)
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(_golden_mismatches())
    assert {k: (data.get("totals") or {}).get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]
    assert data.get("matched_count") == EXPECTED["matched_count"]
    assert "sl-0101" not in json.dumps(data) and "000000000011" not in json.dumps(data)


def test_client_with_two_bank_accounts_and_none_named_is_unknown(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (d), golden profile (no
    ``xero_bank_account``). Source: CLAUDE.md non-negotiable 5: the statement CSV does not say
    which account it is, so Lodgr never guesses: outcome unknown, ``profile.xero_bank_account``
    missing, no mismatch reported."""
    task, _ = _run_variant(tmp_path, harness_factory, start_simulator, _two_account_org())
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert "profile.xero_bank_account" in result.get("missing", [])
    assert not (result.get("data") or {}).get("mismatches")


def test_non_aud_bank_account_is_reported_in_its_currency(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (e): the same organisation with its bank
    account and transactions in USD (CurrencyCode "USD"). Source: Xero Accounting API Accounts
    (bank accounts carry a CurrencyCode) and BankTransactions (CurrencyCode),
    https://developer.xero.com/documentation/api/accounting/banktransactions; CLAUDE.md
    non-negotiable 5. The figures are the account's own, so ``data.currency`` is "USD", never
    "AUD"; mismatches and totals are the golden ones, unconverted."""
    org = _golden_org()
    org["BankAccount"]["CurrencyCode"] = "USD"
    for txn in org["BankTransactions"]:
        txn["CurrencyCode"] = "USD"
    task, files = _run_variant(tmp_path, harness_factory, start_simulator, org)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    assert data.get("currency") == "USD", f"a USD account reported as {data.get('currency')!r}"
    got = require_list(data, "mismatches", task)
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(_golden_mismatches())
    assert {k: (data.get("totals") or {}).get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]
