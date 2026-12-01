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
"""

from __future__ import annotations

from collections.abc import Callable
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
