"""Bank reconciliation (M2, India): a client uploads three months of bank statements and a Tally
export; Intake classifies them; Reconcile flags every unmatched entry, to the paisa.

Golden: in-reco-2026q2 (documents/bank_2026-0{7,8,9}.csv, documents/tally_daybook_2026q2.xml,
sim/tally.json, expected/bank_reco.json; every figure is worked out in its README). Sources:
CLAUDE.md "Agents" (Reconcile: bank reconciliation, Tally ledgers vs bank, mismatch list with
suggested fixes), non-negotiable 4 (lineage), 5 (unknown means unknown), 7 (connectors);
Tally XML format and sign convention: https://help.tallysolutions.com/sample-xml/.

Interface (``reconcile.requested`` {client_id, kind: "bank", period_start, period_end}; common
rules, lineage and money format in tests/m2_support.py item 5):

- Bank side: every line of the client's ``bank_statement`` documents whose ``Date`` is in the
  period; signed amount = Deposit Amt. - Withdrawal Amt.
- Book side: every Tally voucher dated in the period with a ledger entry for the ledger named by
  ``profile.tally_bank_ledger``; signed amount = -(that entry's AMOUNT) (Tally writes a debit, i.e.
  money into the bank, as a negative AMOUNT with ISDEEMEDPOSITIVE Yes). Vouchers that do not
  touch that ledger (journals) and vouchers outside the period are ignored.
- Matching, in this order, each entry used once: (1) same signed amount and same date ->
  ``matched``; (2) same signed amount, bank date 1-7 days after the book date ->
  ``timing_difference``; (3) a remaining book entry and bank line on the same date and in the
  same direction, when each is the only one left on that date in that direction ->
  ``amount_mismatch`` (``amount`` = bank - book); (4) a remaining book entry identical (date,
  signed amount, party ledger, narration) to an already matched one -> ``duplicate``;
  (5) remaining book entries -> ``missing_in_bank``; remaining bank lines -> ``missing_in_books``.
- ``data.matched``: ``{amount, book_date, bank_date, lineage}``; ``data.mismatches``:
  ``{category, amount, book_amount, bank_amount, book_date, bank_date, lineage, suggested_fix}``
  (null where a side is absent; dates ISO).
- ``data.totals``: ``opening_balance_per_bank`` (first line's Closing Balance minus its signed
  amount), ``closing_balance_per_bank``, ``bank_net_movement``, ``books_net_movement``,
  ``<category>_total`` for each mismatch category, and ``unexplained_difference`` = bank net -
  (books net - missing_in_bank - duplicate + missing_in_books + amount_mismatch), which is
  ``"0.00"`` when the mismatch list explains the whole difference.
- Books via the Tally connector (no uploaded export, ``profile.tally_company`` set): the simulator
  serves ``GET /tally/companies/{company}/ledgers`` -> ``{"export_xml": "<the Tally XML>"}``;
  book-side lineage is then ``{"connector": "tally", "locator": "voucher:<n>"}``.
- The statements must form one run of one account (stated here for ISS-0056, 2026-12-22; built with
  ISS-0010): each Closing Balance is the one before it plus the line's signed amount. A month missing
  between two others, or no statement line in the period -> outcome ``unknown``, ``missing:
  ["document.bank_statement"]``, no mismatch reported. The Australian contract
  (tests/scenarios/au/test_ledger_vs_feed_au.py) goes further: it says where the run breaks, counts
  overlapping statements once and reads newest-first files. Not yet ruled for India.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tests.acceptance_support import Harness, golden, load_json
from tests.m2_support import (
    as_sorted,
    bad_money,
    canonical,
    expected,
    expected_entry,
    ingest,
    normalise,
    reconcile,
    require_list,
    result_data,
    seed_reco_firm,
)

DATASET = "in-reco-2026q2"
BANK = ["bank_2026-07.csv", "bank_2026-08.csv", "bank_2026-09.csv"]
TALLY = "tally_daybook_2026q2.xml"
EXPECTED = expected(DATASET, "bank_reco.json")
MISMATCH_KEYS = ("category", "amount", "book_amount", "bank_amount", "book_date", "bank_date", "lineage")
MATCHED_KEYS = ("amount", "book_date", "bank_date", "lineage")


def run_bank_reco(h: Harness, names: list[str] | None = None) -> tuple[dict[str, Any], dict[str, str]]:
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    files = ingest(h, tenant_id, client_id, DATASET, names if names is not None else [*BANK, TALLY])
    task = reconcile(h, tenant_id, client_id, "bank", EXPECTED["period_start"], EXPECTED["period_end"])
    return task, files


def test_bank_reconciliation_matches_golden_mismatch_list(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (expected/bank_reco.json). Q2 2026-27 (Jul-Sep): an exact-match
    month, a cheque cleared three days after it was written (timing), bank charges and a customer
    deposit never booked (missing in books), a payment voucher entered twice (duplicate), a
    receipt booked at 54,000.00 but credited at 45,000.00 (amount mismatch) and a cheque not
    presented by 30 September (missing in bank). Each mismatch has a suggested fix."""
    task, files = run_bank_reco(harness)
    assert task["outcome"] == EXPECTED["outcome"], task["summary"]
    data = result_data(task)
    assert data.get("kind") == "bank"
    assert data.get("currency") == "INR"
    assert data.get("period") == f"{EXPECTED['period_start']}/{EXPECTED['period_end']}"
    mismatches = require_list(data, "mismatches", task)
    assert as_sorted([normalise(m, MISMATCH_KEYS, files) for m in mismatches]) == as_sorted(
        [expected_entry(m, MISMATCH_KEYS) for m in EXPECTED["mismatches"]]
    )
    for m in mismatches:
        assert isinstance(m.get("suggested_fix"), str) and m["suggested_fix"].strip(), m


def test_bank_reconciliation_totals_are_exact(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (expected/bank_reco.json totals; arithmetic in the README). Opening
    5,00,000.00, closing 5,84,733.95, bank net 84,733.95, books net 15,923.95; the mismatch list
    explains the whole difference, so unexplained_difference is 0.00. Every money value in the
    result is an exact two-decimal string."""
    task, _ = run_bank_reco(harness)
    data = result_data(task)
    totals = data.get("totals")
    assert isinstance(totals, dict), task["summary"]
    assert {k: totals.get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]
    assert bad_money(data) == []


def test_bank_reconciliation_matched_pairs_and_lineage_cover_every_line_once(harness: Harness) -> None:
    """Golden: in-reco-2026q2. Source: CLAUDE.md non-negotiable 4 (every figure traces back to a
    source document or ledger line). The eight exact matches are listed with lineage; across
    matched pairs and mismatches every bank line (12) and every in-period bank voucher (12)
    appears exactly once; the June voucher (voucher:1) and the depreciation journal (voucher:6)
    appear nowhere."""
    task, files = run_bank_reco(harness)
    data = result_data(task)
    matched = require_list(data, "matched", task)
    assert data.get("matched_count") == EXPECTED["matched_count"] == len(matched)
    assert as_sorted([normalise(m, MATCHED_KEYS, files) for m in matched]) == as_sorted(
        [expected_entry(m, MATCHED_KEYS) for m in EXPECTED["matched"]]
    )
    seen = [
        (ref["file"], ref["locator"])
        for entry in [*matched, *require_list(data, "mismatches", task)]
        for ref in normalise(entry, ("lineage",), files)["lineage"]
    ]
    want = [
        (ref["file"], ref["locator"])
        for entry in [*EXPECTED["matched"], *EXPECTED["mismatches"]]
        for ref in entry["lineage"]
    ]
    assert sorted(seen) == sorted(want)
    assert len(want) == 24 and len(set(want)) == 24
    assert (TALLY, "voucher:1") not in seen and (TALLY, "voucher:6") not in seen


def test_tally_books_synced_through_the_connector_give_the_same_mismatches(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: in-reco-2026q2 (sim/tally.json serves the same export as documents/). Source:
    CLAUDE.md M2 (Tally sync) and non-negotiable 7 (demo/test connectors talk only to the
    simulator). With no uploaded export and ``profile.tally_company`` set, the books come from
    the ``tally`` connector; the mismatch list is the golden one with book-side lineage
    ``{"connector": "tally", "locator": "voucher:<n>"}``."""
    h = harness_factory(LODGR_SIM_URL=start_simulator(golden(DATASET) / "sim"))
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    profile = load_json(golden(DATASET) / "clients.json")["clients"][0]["profile"]
    r = h.put_profile(tenant_id, client_id, {**profile, "tally_company": "narmada-hardware"})
    assert r.status_code == 200, r.text[:300]
    files = ingest(h, tenant_id, client_id, DATASET, BANK)
    task = reconcile(h, tenant_id, client_id, "bank", EXPECTED["period_start"], EXPECTED["period_end"])
    assert task["outcome"] == "ok", task["summary"]

    def via_connector(ref: dict[str, Any]) -> dict[str, Any]:
        return {"connector": "tally", "locator": ref["locator"]} if ref.get("file") == TALLY else ref

    want = [
        {
            **expected_entry(m, MISMATCH_KEYS),
            "lineage": sorted(map(via_connector, m["lineage"]), key=canonical),
        }
        for m in EXPECTED["mismatches"]
    ]
    got = [normalise(m, MISMATCH_KEYS, files) for m in require_list(result_data(task), "mismatches", task)]
    assert as_sorted(got) == as_sorted(want)


def test_simulator_tally_export_is_the_golden_file() -> None:
    """Golden: in-reco-2026q2. Harness check: sim/tally.json serves byte-for-byte the export in
    documents/, so the upload and connector paths reconcile the same books."""
    served = load_json(golden(DATASET) / "sim" / "tally.json")["narmada-hardware"]["export_xml"]
    assert served == (golden(DATASET) / "documents" / TALLY).read_text(encoding="utf-8")


def test_bank_reconciliation_without_books_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (bank statements only). Source: CLAUDE.md non-negotiable 5. No Tally
    export uploaded and no Tally company in the profile: the outcome is unknown and ``missing``
    names ``document.ledger_export``; nothing is reported as unmatched."""
    task, _ = run_bank_reco(harness, BANK)
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.ledger_export" in (task["result"] or {}).get("missing", [])


def test_bank_reconciliation_without_statements_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (Tally export only). Source: CLAUDE.md non-negotiable 5: missing
    names ``document.bank_statement``."""
    task, _ = run_bank_reco(harness, [TALLY])
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.bank_statement" in (task["result"] or {}).get("missing", [])


def test_bank_ledger_name_missing_from_profile_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2. Source: CLAUDE.md non-negotiable 5. Which Tally ledger is the bank
    is a client fact (``profile.tally_bank_ledger``), never guessed from ledger names."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    r = harness.put_profile(tenant_id, client_id, {"gst_registered": True})
    assert r.status_code == 200, r.text[:300]
    ingest(harness, tenant_id, client_id, DATASET, [*BANK, TALLY])
    task = reconcile(harness, tenant_id, client_id, "bank", EXPECTED["period_start"], EXPECTED["period_end"])
    assert task["outcome"] == "unknown", task["summary"]
    assert "profile.tally_bank_ledger" in (task["result"] or {}).get("missing", [])


def test_bank_statements_with_a_missing_month_are_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (July and September statements, no August). Source: CLAUDE.md
    non-negotiable 5. July closes at 5,19,989.50 and September starts from 7,67,224.07 (6,17,224.07
    + 1,50,000.00), so the bank record is incomplete: unknown, no mismatch, no total."""
    task, _ = run_bank_reco(harness, [BANK[0], BANK[2], TALLY])
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert result.get("missing") == ["document.bank_statement"]
    assert {"matched", "mismatches", "totals"} & set(result.get("data") or {}) == set()


def test_no_bank_statement_line_in_the_period_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (July statement, period August 2026). Source: CLAUDE.md non-negotiable
    5: a quiet month and a missing statement look the same, so nothing is reported as unmatched."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    ingest(harness, tenant_id, client_id, DATASET, [BANK[0], TALLY])
    task = reconcile(harness, tenant_id, client_id, "bank", "2026-08-01", "2026-08-31")
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert result.get("missing") == ["document.bank_statement"]
    assert not (result.get("data") or {}).get("mismatches")
