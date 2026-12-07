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
- CGST Act s.16(2)(a) (ITC needs "a tax invoice or debit note"):
  https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/documents/Central_Goods_and_Services_Tax_Act__2017_28-September-2022.html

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

Debit notes and sections set aside for a CA's ruling (ISS-0013; variants of in-reco-2026q2 in
its README section 3):

- **Debit notes** are matched like invoices and **add** ITC: GSTR-2B ``docdata.cdnr[].nt[]`` with
  ``typ`` "D" and register Document Type ``Debit Note`` give ``document_type: "debit_note"``,
  positive ``amount`` and a positive contribution to every total (CGST Act s.16(2)(a) and CGST
  Rules rule 36(4): ITC on "a tax invoice or debit note"; GSTN GSTR-2B FAQ: debit notes are shown
  with invoices in Part A and flow to GSTR-3B Table 4(A)). A debit note is a different document
  type from an invoice with the same number.
- **Not decided by Lodgr until a practising CA rules** (unknown means unknown): reverse-charge
  documents (``rev`` "Y" in b2b/cdnr; the GSTR-2B FAQ routes them to Table 3.1(d) and 4(A)(3),
  with credit only on payment of the tax, which Lodgr cannot see), amendments (``b2ba``,
  ``cdnra``), ISD credits (``isd``) and imports (``impg``, ``impgsez``). Their presence never
  makes the statement unreadable: the B2B/CDNR match of every other document is still computed
  exactly and returned in ``data``, but each such document is listed once in
  ``data.not_matched`` as ``{reason, section, document_number, lineage}`` (``reason``:
  ``reverse_charge`` | ``amendment`` | ``isd`` | ``import_of_goods``; ``document_number`` is
  ``inum``/``ntnum``, ``docnum`` for ISD and ``boenum`` for a bill of entry; ``lineage`` is the
  JSON Pointer to the document plus, for a register row with the same supplier GSTIN, number and
  type, that row's ``line:<n>``). Such documents and their register rows count in **no** total
  and appear in neither ``matched`` nor ``mismatches``. The run's outcome is then ``unknown`` and
  ``missing`` names each topic awaiting a ruling: ``ruling.gstr2b_reverse_charge``,
  ``ruling.gstr2b_amendments``, ``ruling.gstr2b_isd``, ``ruling.gstr2b_imports``. The sections'
  JSON field names are as unverified as the rest of the GSTR-2B layout (golden README).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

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


# -- ISS-0013: debit notes, and sections awaiting a CA's ruling --------------------------------------

GOLDEN_TOTALS = EXPECTED["totals"]


def _variant(h: Harness, register: str, gstr2b: str) -> tuple[dict[str, Any], dict[str, str]]:
    return run_itc(h, [register, gstr2b])


def _entries(task: dict[str, Any], key: str, files: dict[str, str]) -> list[dict[str, Any]]:
    return as_sorted([norm(m, KEYS, files) for m in require_list(result_data(task), key, task)])


def _golden(key: str, rename: dict[str, str]) -> list[dict[str, Any]]:
    """The golden entries under ``key`` with lineage files renamed to the variant documents."""
    out = []
    for m in EXPECTED[key]:
        refs = [{**r, "file": rename.get(r["file"], r["file"])} for r in m["lineage"]]
        out.append(expected_entry({**m, "lineage": refs}, KEYS))
    return as_sorted(out)


def _not_matched(task: dict[str, Any], files: dict[str, str]) -> list[dict[str, Any]]:
    keys = ("reason", "section", "document_number", "lineage")
    return as_sorted([norm(m, keys, files) for m in require_list(result_data(task), "not_matched", task)])


def _heads(igst: str, cgst: str, sgst: str, total: str) -> dict[str, str]:
    return {"igst": igst, "cgst": cgst, "sgst": sgst, "cess": "0.00", "total": total}


DEBIT_NOTE = {
    "category": "matched",
    "document_type": "debit_note",
    "document_number": "SS/DN/0007",
    "document_date": "2026-09-25",
    "register": {
        "gstin": "29ZZZCS1001A1ZG",
        "taxable_value": "5000.00",
        "igst": "0.00",
        "cgst": "450.00",
        "sgst": "450.00",
        "cess": "0.00",
    },
    "gstr2b": {
        "gstin": "29ZZZCS1001A1ZG",
        "taxable_value": "5000.00",
        "igst": "0.00",
        "cgst": "450.00",
        "sgst": "450.00",
        "cess": "0.00",
    },
    "amount": "900.00",
    "lineage": [
        {"file": "purchase_register_2026-09_debit_note.csv", "locator": "line:9"},
        {"file": "gstr2b_092026_debit_note.json", "locator": "/data/docdata/cdnr/0/nt/1"},
    ],
}


def test_debit_notes_increase_itc(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 3a (purchase_register_2026-09_debit_note.csv line 9 and
    gstr2b_092026_debit_note.json /data/docdata/cdnr/0/nt/1: debit note SS/DN/0007 from ZZZ Steel
    Traders, taxable 5,000.00, CGST 450.00 + SGST 450.00). Sources: CGST Act s.16(2)(a) and CGST
    Rules rule 36(4) (ITC on "a tax invoice or debit note"), GSTN GSTR-2B FAQ (debit notes in Part A
    with invoices), https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm. The debit note is
    matched with amount +900.00 and every total rises by 900.00: eligible ITC 63,500.00 (CGST and
    SGST 8,550.00 each), register 83,722.21, GSTR-2B 78,124.21; on hold unchanged at 20,222.21."""
    register, statement = "purchase_register_2026-09_debit_note.csv", "gstr2b_092026_debit_note.json"
    task, files = _variant(harness, register, statement)
    assert task["outcome"] == "ok", task["summary"]
    golden_matched = _golden("matched", {REGISTER: register, GSTR2B: statement})
    assert _entries(task, "matched", files) == as_sorted([*golden_matched, expected_entry(DEBIT_NOTE, KEYS)])
    assert totals(task) == {
        "register_itc": _heads("59422.21", "12150.00", "12150.00", "83722.21"),
        "gstr2b_itc": _heads("48784.21", "14670.00", "14670.00", "78124.21"),
        "eligible_itc": _heads("46400.00", "8550.00", "8550.00", "63500.00"),
        "itc_on_hold": GOLDEN_TOTALS["itc_on_hold"],
    }
    assert Decimal("62600.00") + Decimal("450.00") + Decimal("450.00") == Decimal("63500.00")


def test_register_debit_note_is_read(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 3b (purchase_register_2026-09_debit_note.csv against
    the unchanged gstr2b_092026.json). Sources: CGST Rules rule 36(4)(b) (no ITC on a debit note
    not communicated in FORM GSTR-2B),
    https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html.
    The register's "Debit Note" row is read (not refused): it is missing_in_gstr2b with amount
    900.00 and document_type debit_note; eligible ITC stays 62,600.00 and on hold rises to
    21,122.21 (CGST and SGST 4,050.00 each)."""
    task, files = _variant(harness, "purchase_register_2026-09_debit_note.csv", GSTR2B)
    assert task["outcome"] == "ok", task["summary"]
    entries = [
        m
        for m in require_list(result_data(task), "mismatches", task)
        if m.get("document_number") == "SS/DN/0007"
    ]
    assert [(m.get("category"), m.get("document_type"), m.get("amount")) for m in entries] == [
        ("missing_in_gstr2b", "debit_note", "900.00")
    ]
    assert norm(entries[0], ("lineage",), files)["lineage"] == [
        {"file": "purchase_register_2026-09_debit_note.csv", "locator": "line:9"}
    ]
    got = totals(task)
    assert got.get("eligible_itc") == GOLDEN_TOTALS["eligible_itc"]
    assert got.get("itc_on_hold") == _heads("13022.21", "4050.00", "4050.00", "21122.21")
    assert got.get("register_itc") == _heads("59422.21", "12150.00", "12150.00", "83722.21")


def test_reverse_charge_invoice_is_not_ordinary_itc(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 3c (VL/889 from ZZZ Vrishabhavathi Logistics, a goods
    transport agency, booked at line 9 of purchase_register_2026-09_reverse_charge.csv and marked
    ``rev`` "Y" at /data/docdata/b2b/3/inv/0 of gstr2b_092026_reverse_charge.json). Source: GSTN
    GSTR-2B FAQ, https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm (reverse-charge
    supplies are declared in GSTR-3B Table 3.1(d) and their credit taken in Table 4(A)(3) on
    payment of tax). Whether and when that credit is available is a CA's ruling Lodgr does not
    make: VL/889 is not matched ordinary ITC (eligible ITC stays 62,600.00, never 64,040.00), it is
    listed in not_matched with both lineage refs, counts in no total, and the outcome is unknown
    with ``ruling.gstr2b_reverse_charge`` missing."""
    register, statement = "purchase_register_2026-09_reverse_charge.csv", "gstr2b_092026_reverse_charge.json"
    task, files = _variant(harness, register, statement)
    assert task["outcome"] == "unknown", f"a reverse-charge invoice was treated as decided: {task['summary']}"
    assert "ruling.gstr2b_reverse_charge" in (task["result"] or {}).get("missing", [])
    assert _not_matched(task, files) == [
        {
            "reason": "reverse_charge",
            "section": "b2b",
            "document_number": "VL/889",
            "lineage": [
                {"file": statement, "locator": "/data/docdata/b2b/3/inv/0"},
                {"file": register, "locator": "line:9"},
            ],
        }
    ]
    data = result_data(task)
    numbers = [m.get("document_number") for key in ("matched", "mismatches") for m in data.get(key) or []]
    assert "VL/889" not in numbers
    assert totals(task) == {
        "register_itc": GOLDEN_TOTALS["register_itc"],
        "gstr2b_itc": _heads("48784.21", "13500.00", "13500.00", "75784.21"),
        "eligible_itc": GOLDEN_TOTALS["eligible_itc"],
        "itc_on_hold": GOLDEN_TOTALS["itc_on_hold"],
    }


SET_ASIDE = {
    # file: (section, reason, ruling, document number, JSON Pointer)
    "gstr2b_092026_b2ba.json": (
        "b2ba",
        "amendment",
        "amendments",
        "HF-2026-071",
        "/data/docdata/b2ba/0/inv/0",
    ),
    "gstr2b_092026_cdnra.json": (
        "cdnra",
        "amendment",
        "amendments",
        "SS/CN/0019",
        "/data/docdata/cdnra/0/nt/0",
    ),
    "gstr2b_092026_isd.json": ("isd", "isd", "isd", "ISD/26/0042", "/data/docdata/isd/0/doclist/0"),
    "gstr2b_092026_impg.json": ("impg", "import_of_goods", "imports", "7012345", "/data/docdata/impg/0"),
    "gstr2b_092026_impgsez.json": (
        "impgsez",
        "import_of_goods",
        "imports",
        "7023456",
        "/data/docdata/impgsez/0/boe/0",
    ),
}


def _check_set_aside(harness: Harness, statement: str) -> None:
    section, reason, ruling, number, pointer = SET_ASIDE[statement]
    task, files = _variant(harness, REGISTER, statement)
    assert task["outcome"] == "unknown", f"{section} was treated as decided: {task['summary']}"
    assert f"ruling.gstr2b_{ruling}" in (task["result"] or {}).get("missing", [])
    assert _not_matched(task, files) == [
        {
            "reason": reason,
            "section": section,
            "document_number": number,
            "lineage": [{"file": statement, "locator": pointer}],
        }
    ]
    # The B2B/CDNR match is still computed, exactly the golden one (with the variant's file name).
    for key in ("matched", "mismatches"):
        assert _entries(task, key, files) == _golden(key, {GSTR2B: statement}), key
    assert totals(task) == GOLDEN_TOTALS


@pytest.mark.parametrize("statement", ["gstr2b_092026_b2ba.json", "gstr2b_092026_cdnra.json"])
def test_amended_documents_are_set_aside_for_a_ruling(harness: Harness, statement: str) -> None:
    """Golden: in-reco-2026q2 README section 3d (b2ba: Hosur Fasteners invoice HF-2026-071 of
    August amended in the September statement; cdnra: Steel Traders credit note SS/CN/0019 of
    August amended). Source: GSTN GSTR-2B FAQ,
    https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm (amendments are shown in the next
    open GSTR-2B with revised details referring to the original document; the summary shows the
    delta). How an amendment of an earlier period adjusts this period's ITC is a CA's ruling, so
    the statement is read, the rest of the match is exactly the golden one, the amended document
    is listed in not_matched and the outcome is unknown with ``ruling.gstr2b_amendments``."""
    _check_set_aside(harness, statement)


def test_isd_credit_is_set_aside_for_a_ruling(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 3e (ISD invoice ISD/26/0042, IGST 3,600.00, from the
    group's head office ISD registration 27ZZZCN7007G1ZV). Source: GSTN GSTR-2B FAQ,
    https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm (ISD credit is Part A Section II
    and flows to GSTR-3B Table 4(A)(4), not 4(A)(5)). Its match against the books is not yet
    ruled: listed in not_matched, rest exactly golden, outcome unknown with ``ruling.gstr2b_isd``."""
    _check_set_aside(harness, "gstr2b_092026_isd.json")


@pytest.mark.parametrize("statement", ["gstr2b_092026_impg.json", "gstr2b_092026_impgsez.json"])
def test_import_of_goods_itc_is_set_aside_for_a_ruling(harness: Harness, statement: str) -> None:
    """Golden: in-reco-2026q2 README section 3f (bill of entry 7012345 at INMAA1, IGST 27,000.00;
    SEZ bill of entry 7023456 from 33ZZZCE8008H1Z6, IGST 9,000.00). Source: GSTN GSTR-2B FAQ,
    https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm (import data comes from ICEGATE,
    Part A Section IV, and flows to GSTR-3B Table 4(A)(1)). The register layout has no bill-of-entry
    row yet and the match is not ruled: listed in not_matched, rest exactly golden, outcome unknown
    with ``ruling.gstr2b_imports``."""
    _check_set_aside(harness, statement)
