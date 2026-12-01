"""GSTR-2B vs purchase register ITC match (M2, India), to the paisa, with credit notes reducing ITC.

Golden: in-reco-2026q2 (documents/purchase_register_2026-09.csv, documents/gstr2b_092026.json,
expected/gstr2b_itc.json; arithmetic in the README). Sources:
- CGST Rules rule 36(4)(b): no ITC on an invoice or debit note unless its details "have been
  communicated to the registered person in FORM GSTR-2B":
  https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html
- GSTN, FAQs on Form GSTR-2B: credit notes received are in Part B and the credit "shall be
  reversed under Table 4(A)(5) of FORM GSTR-3B":
  https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm
- GSTR-2B tables (B2B, B2B-CDNR) and JSON download: https://tutorial.gst.gov.in/userguide/returns/Manual_gstr2b.htm

Interface (``reconcile.requested`` {client_id, kind: "gstr2b_itc", period_start, period_end};
common rules in tests/m2_support.py item 5):

- Register rows dated in the period vs every document in the ``gstr2b`` statement(s) whose
  ``rtnprd`` (MMYYYY) falls in the period: B2B invoices (``docdata.b2b[].inv[]``) and B2B credit
  notes (``docdata.cdnr[].nt[]`` with ``typ`` "C"). A register row's Document Type is
  ``Invoice`` or ``Credit Note``; values are positive on both sides and a credit note subtracts.
- Key: (supplier GSTIN, document number, document type). Same key and identical taxable value and
  taxes -> ``matched``; same key, different values -> ``amount_mismatch`` (``amount`` = GSTR-2B
  ITC - register ITC); same number, date and taxable value but a different supplier GSTIN, both
  otherwise unmatched -> ``gstin_mismatch`` (``amount`` = register ITC); register only ->
  ``missing_in_gstr2b`` (``amount`` = register ITC); GSTR-2B only -> ``missing_in_register``
  (``amount`` = GSTR-2B ITC). ITC = IGST + CGST + SGST + cess.
- Entries (``data.matched`` and ``data.mismatches``): ``{category, document_type ("invoice" |
  "credit_note"), document_number, document_date (ISO), register, gstr2b, amount, lineage,
  suggested_fix (mismatches)}``; ``register``/``gstr2b`` are ``{gstin, taxable_value, igst, cgst,
  sgst, cess}`` or null. Matched credit notes carry a negative ``amount``.
- ``data.totals``: ``register_itc``, ``gstr2b_itc`` (documents with ``itcavl`` "Y"),
  ``eligible_itc`` and ``itc_on_hold`` (= register - eligible), each ``{igst, cgst, sgst, cess,
  total}``. ``eligible_itc`` = matched invoices minus matched credit notes: only figures on which
  the register and GSTR-2B agree exactly. Amount and GSTIN mismatches are held for the preparer,
  never resolved by picking one side's figure.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from tests.acceptance_support import Harness
from tests.m2_support import (
    as_sorted,
    bad_money,
    expected,
    expected_entry,
    ingest,
    reconcile,
    require_list,
    result_data,
    seed_reco_firm,
)
from tests.m2_support import normalise as norm

DATASET = "in-reco-2026q2"
REGISTER = "purchase_register_2026-09.csv"
GSTR2B = "gstr2b_092026.json"
EXPECTED = expected(DATASET, "gstr2b_itc.json")
KEYS = (
    "category",
    "document_type",
    "document_number",
    "document_date",
    "register",
    "gstr2b",
    "amount",
    "lineage",
)


def run_itc(
    h: Harness, names: list[str], start: str | None = None, end: str | None = None
) -> tuple[dict[str, Any], dict[str, str]]:
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    files = ingest(h, tenant_id, client_id, DATASET, names)
    task = reconcile(
        h,
        tenant_id,
        client_id,
        "gstr2b_itc",
        start or EXPECTED["period_start"],
        end or EXPECTED["period_end"],
    )
    return task, files


def totals(task: dict[str, Any]) -> dict[str, Any]:
    value = result_data(task).get("totals")
    assert isinstance(value, dict), task["summary"]
    return value


def test_itc_match_matches_golden(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (expected/gstr2b_itc.json). September 2026: three invoices and a
    credit note agree exactly; a packaging invoice differs (taxable 12,345.60 in the books,
    13,245.60 in GSTR-2B); an invoice is booked under the supplier's Maharashtra GSTIN but was
    issued from its Karnataka GSTIN; a fasteners invoice is not yet in GSTR-2B; a logistics
    invoice in GSTR-2B was never booked."""
    task, files = run_itc(harness, [REGISTER, GSTR2B])
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    assert (data.get("kind"), data.get("currency")) == ("gstr2b_itc", "INR")
    got = require_list(data, "mismatches", task)
    assert as_sorted([norm(m, KEYS, files) for m in got]) == as_sorted(
        [expected_entry(m, KEYS) for m in EXPECTED["mismatches"]]
    )
    for m in got:
        assert isinstance(m.get("suggested_fix"), str) and m["suggested_fix"].strip(), m
    matched = require_list(data, "matched", task)
    assert as_sorted([norm(m, KEYS, files) for m in matched]) == as_sorted(
        [expected_entry(m, KEYS) for m in EXPECTED["matched"]]
    )


def test_itc_totals_are_exact_to_the_paisa(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (expected/gstr2b_itc.json totals). Register ITC 82,822.21; GSTR-2B
    ITC 77,224.21; eligible ITC 62,600.00 (IGST 46,400.00, CGST 8,100.00, SGST 8,100.00); on hold
    20,222.21. Every money value is an exact two-decimal string."""
    task, _ = run_itc(harness, [REGISTER, GSTR2B])
    got = totals(task)
    assert {k: got.get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]
    assert bad_money(result_data(task)) == []


def test_credit_notes_reduce_itc(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (credit note SS/CN/0032 from ZZZ Steel Traders, CGST 900.00 + SGST
    900.00). Source: https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm (credit notes in
    GSTR-2B Part B; the credit is reversed in GSTR-3B Table 4(A)(5)). Eligible ITC is the matched
    invoices' 64,400.00 less the credit note's 1,800.00: 62,600.00, never 64,400.00."""
    task, _ = run_itc(harness, [REGISTER, GSTR2B])
    eligible = totals(task).get("eligible_itc")
    assert isinstance(eligible, dict), task["summary"]
    assert (eligible.get("cgst"), eligible.get("sgst"), eligible.get("total")) == (
        "8100.00",
        "8100.00",
        "62600.00",
    )
    assert Decimal("18000.00") + Decimal("45000.00") + Decimal("1400.00") - Decimal("1800.00") == Decimal(
        eligible["total"]
    )


def test_no_itc_on_an_invoice_not_in_gstr2b(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (HF-2026-118, CGST 3,600.00 + SGST 3,600.00, register only). Source:
    CGST Rules rule 36(4)(b) (no ITC unless communicated in FORM GSTR-2B),
    https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html.
    The invoice is listed as missing_in_gstr2b and its 7,200.00 is on hold, not eligible."""
    task, _ = run_itc(harness, [REGISTER, GSTR2B])
    data = result_data(task)
    entries = [m for m in require_list(data, "mismatches", task) if m.get("document_number") == "HF-2026-118"]
    assert [(m.get("category"), m.get("amount")) for m in entries] == [("missing_in_gstr2b", "7200.00")]
    assert totals(task).get("itc_on_hold", {}).get("cgst") == "3600.00"
    assert all(m.get("document_number") != "HF-2026-118" for m in require_list(data, "matched", task))


def test_itc_match_without_gstr2b_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (purchase register only). Source: CLAUDE.md non-negotiable 5: with
    no GSTR-2B there is no eligible ITC to report; missing names ``document.gstr2b``."""
    task, _ = run_itc(harness, [REGISTER])
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.gstr2b" in (task["result"] or {}).get("missing", [])


def test_gstr2b_of_another_month_is_not_used(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (only the September 2026 GSTR-2B, rtnprd 092026, is uploaded).
    Source: CLAUDE.md non-negotiable 5. Matching August 2026 has no GSTR-2B for that month:
    unknown, ``document.gstr2b`` missing; the September statement is never used in its place."""
    task, _ = run_itc(harness, [REGISTER, GSTR2B], "2026-08-01", "2026-08-31")
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.gstr2b" in (task["result"] or {}).get("missing", [])


def test_itc_match_without_register_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (GSTR-2B only). Source: CLAUDE.md non-negotiable 5: missing names
    ``document.purchase_register``."""
    task, _ = run_itc(harness, [GSTR2B])
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.purchase_register" in (task["result"] or {}).get("missing", [])
