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
- Key: (supplier GSTIN, document number in capitals, document type). Same key and identical taxable value
  and taxes -> ``matched``; same key, different values -> ``amount_mismatch`` (``amount`` = GSTR-2B
  ITC - register ITC); same number, date and taxable value but a different supplier GSTIN, both
  otherwise unmatched -> ``gstin_mismatch`` (``amount`` = register ITC); register only ->
  ``missing_in_gstr2b`` (``amount`` = register ITC); GSTR-2B only -> ``missing_in_register``
  (``amount`` = GSTR-2B ITC). ITC = IGST + CGST + SGST + cess.
- A document that one register has in several lines, one for each tax rate, is compared by their sum and is one entry (ISS-0137,
  proposed on 2027-01-01): tests/scenarios/in/test_document_in_several_lines_in.py has the rules. What is said below of a document's
  row is then true of its lines.
- Entries (``data.matched`` and ``data.mismatches``): ``{category, document_type ("invoice" |
  "credit_note"), document_number, document_date (ISO), register, gstr2b, amount, lineage,
  suggested_fix (mismatches)}``; ``register``/``gstr2b`` are ``{gstin, taxable_value, igst, cgst,
  sgst, cess}`` or null. Matched credit notes carry a negative ``amount``.
- ``data.totals``: ``register_itc``, ``gstr2b_itc`` (documents with ``itcavl`` "Y"),
  ``eligible_itc`` and ``itc_on_hold`` (= register - eligible), each ``{igst, cgst, sgst, cess,
  total}``. ``eligible_itc`` = matched invoices minus matched credit notes: only figures on which
  the register and GSTR-2B agree exactly. Amount and GSTIN mismatches are held for the preparer,
  never resolved by picking one side's figure. While a credit note of GSTR-2B is not matched, this
  is not the period's eligible ITC ("Credit notes that are not matched", below).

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
  A register row that is held under the number of such a document, but is of another supplier or type, may
  be it all the same: its ``suggested_fix`` points at ``not_matched``. Upper and lower case do not matter there.

Credit notes that are not matched (ISS-0104, 2026-12-31; golden in-reco-2026q2 README section 2a; the cases are in
tests/scenarios/in/test_unmatched_credit_note_in.py). An invoice that is held means less credit; a supplier's credit
note that is held means more. What the user decided on 2026-12-31, for the time until a practising CA has ruled, when
asked what Table 4(A)(5) should show then: "No figure, with reason".

- **Which notes.** A credit note of GSTR-2B with ``itcavl`` "Y" that is in ``mismatches``, whatever its category
  (``missing_in_register``, ``amount_mismatch``, ``gstin_mismatch``), if GSTR-2B or the register row it is paired with
  has any tax on it. Not: a matched one; a debit note or an invoice, whose credit is only held; a credit note that only
  the register has, and one with ``itcavl`` "N" (both ISS-0020, not ruled); one without tax, which reduces nothing.
- **The run is** ``unknown``, and so are the four figures of 4(A)(5) in a GSTR-3B draft, which follows the match.
  ``missing`` of both has ``match.gstr2b_credit_note:<supplier GSTIN>/<number>`` for each of these notes, the number as
  GSTR-2B writes it, beside any ``ruling.`` there is. It is given with the supplier because two suppliers can use one
  number.
- **What is matched stays in the result,** as with documents set aside: ``matched``, ``mismatches`` (the note is there, in
  its category, with its amount) and ``totals`` are what they are by the rules above. ``eligible_itc`` is then the ITC
  of what is matched, not that of the period: it is too high by whatever the note takes off. So the ``summary`` does not
  give that amount. It says how many such notes there are and what a person can do.
- **The way on,** in the note's ``suggested_fix`` and in the summary: book it as the supplier reported it (GSTIN,
  number, date, amounts), upload the register again, have a partner or manager withdraw the one it replaces (the two
  differ, "Several purchase registers" below) and run again; or enter 4(A)(5) by hand, which is flagged ``untraced`` and has to be
  acknowledged, as ever; the flag ``drafted_without_figure`` still says why there was none
  (tests/scenarios/test_drafted_without_figure.py). The advice says that a credit note reduces the credit, and never what is right for an invoice
  only, that its ITC is held or not taken until both agree. A note dated outside the period (reported late by the
  supplier) cannot be matched by booking it, as only register rows dated in the period are compared: its advice is to
  enter the figure by hand.
- The summary of the draft's task says the same: how many credit notes, and both ways on.
- It gives no other figure than before, only none. Whether the note reduces the credit all the same, and whose values
  count, is for the CA; then this section is replaced.

Several purchase registers (Team 1 rulings for ISS-0063, 2026-12-23, and of 2026-12-31; golden in-reco-2026q2
README section 4). A client may upload more than one register with rows in the period: the same one saved
again, a corrected one, a later export with more bookings, or one per branch or half-month.

**Decided by the user on 2026-12-31**, about an old register uploaded after the corrected one: "the rule you approved
today for sales registers: if two registers differ, the figure stays empty until the wrong one is withdrawn, whatever the
upload order." They were told the cost: "if a firm uploads a fuller register later in the month, it has to withdraw the
earlier one. Today the fuller one simply counts." So no register is "the later one" any more. Before this, the corrected
register followed by the old one gave the credit of a document that had been taken out, and said nothing. The user was shown the
rule once more on 2027-01-01, with an example and with what is said below of a register that only makes others fit, was
asked "Accept all nine rules as I recommend them?", and answered: "Yes, accept all".

- **What identifies a document.** Supplier GSTIN, Document Type, Document Number and the financial
  year (April to March) of the Document Date: a supplier's number is "unique for a financial year"
  (CGST Rules rule 46(b) for an invoice, rule 53(1A)(c) for a credit or debit note:
  https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule46_v1.00.html,
  .../chapter6/rule53_v1.00.html). Two registers give a document the **same values** when its date,
  taxable value, IGST, CGST, SGST and cess are equal as read: line endings, row order, ``100000`` for
  ``100000.00``, quoting and the columns the match does not read never matter. Only rows dated in the
  period are compared.
- **A document number is compared without regard to upper and lower case**, everywhere: with GSTR-2B,
  between registers, and with a GSTR-2B document that is set aside for a ruling. (The user's decision of
  2026-12-31, ISS-0069: "Yes one document, but add a note in the findings report ...". It changes eligible ITC,
  so a CA should confirm it.) The note is ``number_written_differently``, below. GSTN: "GSTR-1
  ... already treats them as case-insensitive", and since 1 June 2025 the e-invoice portal turns a
  number into upper case before it makes the IRN (advisory of 4 April 2025,
  https://www.gst.gov.in/newsandupdates/read/592). So a supplier cannot have two such documents in a year, and
  GSTR-2B can show in capitals what the paper and the books have in small letters. ``document_number`` is
  shown as the register writes it (the first uploaded one that has it), and as GSTR-2B writes it where no
  register has the document. One register that has it in both ways, each time with the values of GSTR-2B, books it
  twice, and that alone gives no note: one row is matched and the other stays on hold. Other leading zeros or inner
  spaces still make another document: no source was found that they are the same.
- **Every two registers must fit, in one of three ways.** The order in which they were uploaded never matters.

  | the two registers | then |
  |---|---|
  | **Separate:** no document in common (branches, half-months) | every row of each counts |
  | **The same:** the same documents, each with the same values, each as often | each document counts once |
  | **A part and the whole:** documents in common have the same values, and one of them lacks documents of the other, each of which is on a third register that has none in common with the one that lacks it (two branches and the month of both) | each document counts once |

  Two that **each** lack documents of the other never fit, also when all of these are on third registers: the month by branch
  and once more by half-month, in four files, where none of the four is the whole (as for sales registers, for which the user
  said on 2026-12-31: "Yes, keep the table empty in that case (with a flag?)").
  If any two do not fit, the run is ``unknown`` and a person decides: which of two values is right, or whether a document
  that one of them lacks was taken out on purpose or booked later, is not for Lodgr to say. ``missing`` is then
  ``document:<id>`` of each register that does not fit with another, in upload order and of no other (as for two different
  GSTR-2B files of one month), and ``data`` has ``register_findings`` but no ``matched``, ``mismatches`` or ``totals``. A partner
  or manager withdraws the wrong register, and the next run has the figure.
- **Which copy counts.** Of a document on several registers the rows of the first uploaded one are matched and cited. That is
  all the upload order decides.
- **Which registers a return used.** It is flagged when one of these is withdrawn (tests/scenarios/test_document_withdrawal.py items 5
  and 6): a register of which a row was counted; and one of which none was, if a part and the whole fit only because it has
  documents that the part lacks, as a new draft without it has no figure. Where several would do, one is enough, of equal ones the
  first uploaded, so a copy was not used. (Team 1, 2027-01-01; it follows from the user's decision of 2026-12-23 that past results
  which used a withdrawn document are flagged, and is among what they accepted on 2027-01-01.)
- **The same file twice,** byte for byte, is one register, whenever it is uploaded, and is not mentioned. ``missing`` names its
  first upload. So uploading a register once more settles nothing and unsettles nothing. A register that is wrong has to be
  withdrawn as often as it was uploaded.
- **Rows of one register are never taken for copies**, not even equal ones: that register does book the document
  twice. One row is matched and the other stays on hold. Rows that only together are GSTR-2B's document are its lines, and are
  added up (ISS-0137, above). A document's rows on two registers are compared together.
- ``data.register_findings`` says what was found, as ``{finding, lineage, suggested_fix, ...}``
  (``suggested_fix`` non-empty; the list is empty or absent when there is nothing to say; a run that is
  unknown because registers do not fit gives only the findings that caused it; one that is unknown only
  because documents await a ruling has the findings of an ok run, like its matches and totals):

  | finding | outcome | when; lineage |
  |---|---|---|
  | ``repeated_documents`` | ok | rows counted once. One finding; lineage: the copies set aside |
  | ``number_written_differently`` | ok | documents that were recognised only because upper and lower case is ignored: a register row and the GSTR-2B document it is paired with (``matched``, ``amount_mismatch`` or ``gstin_mismatch``) or set aside with (``not_matched``), or the copies of a document on several registers. One finding for the run; lineage: the rows and the GSTR-2B documents of these documents, also those that are written alike. Extra key ``documents``, below |
  | ``booked_in_another_month`` | ok | invoices and debit notes of GSTR-2B that the registers have too, but dated outside the period, so that their credit is not in the figure. One finding; lineage: the rows and the GSTR-2B documents. Extra key ``documents``. Also with one register: tests/scenarios/in/test_late_invoice_in.py has the rules |
  | ``reported_in_another_month`` | ok | the same from the side of the books (ISS-0149): invoices and debit notes of the period's books that the GSTR-2B of another month has. One finding; lineage and ``documents`` likewise: rules 7 to 9 of that file |
  | ``one_gstr2b_for_the_quarter`` | ok | PROPOSED, and not decided (ISS-0138): the match of a quarter rests on one GSTR-2B. Lineage: its ``/data/rtnprd``. Extra keys ``in_gstr2b`` and ``in_books``: tests/scenarios/in/test_quarterly_gstr2b_in.py has the rules |
  | ``document_differs`` | unknown | one finding for each document two registers give different values. Lineage: its rows on them. Extra keys: ``gstin``, ``document_type``, ``document_number``. No more than 100 are listed (item 12, below) |
  | ``not_on_every_register`` | unknown | documents that one register lacks, of two that have others in common and do not fit for it. One finding; lineage: their rows, on whichever of the registers they are. Its ``suggested_fix`` says what to do in each of three cases: withdraw the register that is out of date or not complete, on the condition below; upload the other parts where one part is beside the whole; and where the same month is there in two sets of registers, withdraw all of one set. For the last it has the words "one set" |
- **What ``number_written_differently`` says**, so that nobody has to open a file to see it. ``documents`` has one
  entry for each of these documents: ``{gstin, document_type, register, gstr2b}``. ``register`` is the list of the
  ways the registers write the number, each once, the first uploaded register's first; ``gstr2b`` is the
  number as GSTR-2B writes it, or null when it does not have the document; all exactly as written, never in
  capitals for the note. ``gstin`` and ``document_type`` are the register's. The ``suggested_fix`` says that
  they were counted as one document because upper and lower case is ignored, and what to do if they really are
  two: correct the wrong number in the books, upload the register again and withdraw the old one. The run's
  summary has a sentence with the words "lower case" and the number of these documents, and points at
  ``register_findings``; without the finding it has no such sentence.
- **What is said of withdrawing a register** is what tests/scenarios/in/test_sales_registers_in.py item 12 a to c says, with purchases
  for sales: in every ``suggested_fix`` of ``register_findings`` that speaks of it, in the notes that a return has of them, and
  in the summary of a run that is unknown because registers do not fit. A register that is lost takes its credit with it: with
  Hosur Road's withdrawn as "the wrong one", and no corrected one there, 44,600.00 is eligible in place of 62,600.00, and the
  return says nothing of it. For a month in two sets of registers the way is b: all of one set, as the other has every
  purchase on it.
- A GSTR-3B draft follows the match: 4(A)(5) is what it was with one register when the documents count
  once, and ``unknown`` with the same ``missing`` when the match is. Where files do not fit together, purchase registers or
  GSTR-2Bs, its first figure has a red flag: tests/scenarios/in/test_documents_that_do_not_fit_in.py.
- **The rules for sales registers** (ISS-0105, tests/scenarios/in/test_sales_registers_in.py), one by one. Those of its items 1,
  5, 7, 9 and 10 hold here as they are written there. The others, and why they differ:

  - Item 2, what a document is: the supplier's GSTIN is part of it, because the numbers are the supplier's, not the
    client's. The financial year is too. A blank GSTIN or number cannot be there: such a register cannot be read
    (``document:<id>``), with one register as with several.
  - Item 3, what the same values are: not the place of supply, which the match does not read.
  - Item 4, what proves that two registers are one: any one document in common does. Every line names a registered
    supplier, so rule 46(b) speaks for each. The rule of six days is for bills to consumers, and there are none here.
  - Item 6, signs of one sale under two numbers or in another form, and whatever item 5 says of them: not looked for. A
    document of GSTR-2B gives its credit once, whatever the books say, and a number that GSTR-2B does not have gives none: it
    stays on hold and the match lists it.
  - Item 8, the same file twice: always one register. The exception there is for files of cash lines.
  - Item 11, figures and lineage: as above under "Which copy counts" and "Which registers a return used".
  - Item 12, what a firm is told: the findings above, and what is said of withdrawing. There is no ``perhaps_one_sale``. What two registers have
    in common, and that no more than 100 are listed, is as it is written there (ISS-0134; Team 1, 2027-01-02): ``in_common`` of
    ``not_on_every_register``, whose ``first`` has the ``gstin`` too; and how many more there are, in the ``suggested_fix`` of the last
    ``document_differs`` and of the finding with ``in_common``, and how many documents differ in all, in the ``summary``.
- **Two different GSTR-2B files** of one GSTIN and month are always unknown, because the portal generates one statement for
  them, so one of the two is not it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import replace
from decimal import Decimal
from itertools import combinations, permutations
from typing import Any

import pytest

from tests.acceptance_support import Harness
from tests.m2_support import (
    as_sorted,
    bad_money,
    document_bytes,
    expected,
    expected_entry,
    ingest,
    lineage_ref,
    reconcile,
    require_list,
    result_data,
    seed_reco_firm,
    upload_ok,
)
from tests.m2_support import normalise as norm
from tests.m3_support import (
    IN_DATASET,
    PEOPLE_IN,
    SALES_REGISTER,
    Firm,
    figures,
    get_return,
    in_document,
    put_documents,
    reconciled,
    request_draft,
    return_id_of,
    says_how_to_withdraw,
    seed_firm,
    withdraw_ok,
    withdrawn_ids,
)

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


# -- ISS-0063: several purchase registers (built from the golden register) --------------------------

HEADER, *_ROWS = document_bytes(DATASET, REGISTER).decode("utf-8").splitlines()
ROW = dict(enumerate(_ROWS, start=2))  # golden register line number -> its text
SEPTEMBER = [ROW[n] for n in range(2, 9)]
STEEL = "29ZZZCS1001A1ZG,ZZZ Steel Traders"
VL_889 = "29ZZZPV5005E1Z2,ZZZ Vrishabhavathi Logistics,Invoice,VL/889,15-09-2026,29,8000.00,0.00,720.00,720.00,0.00,9440.00"
KP_0915 = ROW[4]
KP_CORRECTED = KP_0915.replace("12345.60,2222.21", "13245.60,2384.21").replace("14567.81", "15629.81")
HF_118 = ROW[8]


def _register(rows: list[str], eol: str = "\n") -> bytes:
    return "".join(f"{row}{eol}" for row in [HEADER, *rows]).encode()


def _reformatted(rows: list[str]) -> bytes:
    """The rows as a spreadsheet may save them again: a byte order mark, every cell quoted, no
    trailing zeros and another way to write the supplier's name."""
    out = []
    for row in rows:
        gstin, name, *rest, taxable, igst, cgst, sgst, cess, total = row.split(",")
        money = [f"{Decimal(v):f}".rstrip("0").rstrip(".") for v in (taxable, igst, cgst, sgst, cess, total)]
        out.append(",".join(f'"{cell}"' for cell in [gstin, name.upper(), *rest, *money]))
    return b"\xef\xbb\xbf" + _register(out, "\r\n")


def _run_registers(
    h: Harness,
    registers: dict[str, bytes],
    statements: dict[str, bytes] | None = None,
    period: tuple[str, str] = ("2026-09-01", "2026-09-30"),
) -> tuple[dict[str, Any], dict[str, str]]:
    """Upload the registers in order, then the GSTR-2B (the golden one unless given), and match."""
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    uploads = {**registers, **(statements or {GSTR2B: document_bytes(DATASET, GSTR2B)})}
    files = {
        str(upload_ok(h, tenant_id, client_id, name, content)["document_id"]): name
        for name, content in uploads.items()
    }
    h.drain()
    return reconcile(h, tenant_id, client_id, "gstr2b_itc", *period), files


def _at(name: str, *lines: int) -> list[dict[str, str]]:
    return [{"file": name, "locator": f"line:{n}"} for n in lines]


def _findings(task: dict[str, Any], files: dict[str, str]) -> list[dict[str, Any]]:
    """``data.register_findings`` with file names in the lineage; each must carry a suggested fix,
    which is checked here and left out. The summary must speak of upper and lower case when a finding
    does, with the number of documents, and only then. ``in_common`` is left out too: it has a case of its own (ISS-0134)."""
    found = (task["result"] or {}).get("data", {}).get("register_findings") or []
    for f in found:
        assert isinstance(f.get("suggested_fix"), str) and f["suggested_fix"].strip(), f
    said = [s for s in re.split(r"(?<=\.)\s+", task["summary"]) if "lower case" in s]
    noted = [f for f in found if f["finding"] == "number_written_differently"]
    assert len(said) == len(noted) <= 1, task["summary"]
    for note, sentence in zip(noted, said, strict=True):
        assert re.search(rf"\b{len(note['documents'])}\b", sentence), sentence
        assert "register_findings" in task["summary"]
        assert "lower case" in note["suggested_fix"] and "withdraw" in note["suggested_fix"].lower()
    found = [{**f, "documents": as_sorted(f["documents"])} if "documents" in f else f for f in found]
    return as_sorted(
        [norm(f, tuple(k for k in f if k not in ("suggested_fix", "in_common")), files) for f in found]
    )


def _finding(name: str, lineage: list[dict[str, str]], **extra: Any) -> dict[str, Any]:
    return expected_entry({"finding": name, **extra, "lineage": lineage}, ("finding", *extra, "lineage"))


def _repeated(name: str, *lines: int) -> list[dict[str, Any]]:
    return [_finding("repeated_documents", _at(name, *lines))]


def _golden_at(key: str, place: dict[int, dict[str, str]]) -> list[dict[str, Any]]:
    """The golden entries under ``key`` with golden register line ``n`` cited at ``place[n]``."""
    where = {f"line:{n}": ref for n, ref in place.items()}
    out = []
    for m in EXPECTED[key]:
        refs = [where[r["locator"]] if r["file"] == REGISTER else r for r in m["lineage"]]
        out.append(expected_entry({**m, "lineage": refs}, KEYS))
    return as_sorted(out)


def _assert_golden_match(
    task: dict[str, Any], files: dict[str, str], place: dict[int, dict[str, str]] | None = None
) -> None:
    """Exactly the golden match, each register row cited at ``place`` (default: the first register,
    ``first.csv``, at the golden line)."""
    place = place or {n: _at("first.csv", n)[0] for n in ROW}
    assert task["outcome"] == "ok", task["summary"]
    assert totals(task) == GOLDEN_TOTALS
    for key in ("matched", "mismatches"):
        assert _entries(task, key, files) == _golden_at(key, place), key


def _assert_undecided(
    task: dict[str, Any], files: dict[str, str], names: list[str], findings: list[dict[str, Any]]
) -> None:
    """Unknown, naming the registers a person must decide between, with no figure at all."""
    assert task["outcome"] == "unknown", f"decided without a person: {task['summary']}"
    result = task["result"] or {}
    missing = [m.removeprefix("document:") for m in result.get("missing", [])]
    assert sorted(files.get(m, m) for m in missing) == sorted(names)
    assert {"matched", "mismatches", "totals"} & set(result.get("data") or {}) == set()
    assert _findings(task, files) == as_sorted(findings)


@pytest.mark.parametrize(
    "again",
    [_register(SEPTEMBER, "\r\n"), _register(SEPTEMBER[::-1]), _reformatted(SEPTEMBER)],
    ids=["line-endings", "row-order", "cell-formatting"],
)
def test_purchase_register_uploaded_again_is_not_counted_twice(harness: Harness, again: bytes) -> None:
    """Golden: in-reco-2026q2 README section 4a. The September register saved again says what the
    first one says, so its seven documents are the same seven: the golden match and totals (register
    ITC 82,822.21, not 1,65,644.42; on hold 20,222.21, not 1,03,044.42), cited from the first upload,
    with the second one's rows reported as set aside. Source: CGST Rules rules 46(b) and 53(1A)(c)."""
    task, files = _run_registers(harness, {"first.csv": _register(SEPTEMBER), "again.csv": again})
    _assert_golden_match(task, files)
    assert _findings(task, files) == _repeated("again.csv", *range(2, 9))


def _id_of(files: dict[str, str], name: str) -> str:
    return next(document_id for document_id, n in files.items() if n == name)


def _in_every_order(
    h: Harness, registers: dict[str, bytes]
) -> Iterator[tuple[tuple[str, ...], dict[str, Any], dict[str, str]]]:
    """September's match of one client for each order in which the registers can be uploaded, with the names by id."""
    firm = seed_firm(h, DATASET, PEOPLE_IN)
    for n, order in enumerate(permutations(registers)):
        client_id = f"in-reco-order-{n}"
        h.seed_client(firm.tenant_id, client_id, "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        client = replace(firm, client_id=client_id, files={})
        uploads = {name: registers[name] for name in order} | {GSTR2B: document_bytes(DATASET, GSTR2B)}
        put_documents(h, client, uploads)
        yield order, reconciled(h, client, "gstr2b_itc", ("2026-09-01", "2026-09-30")), client.files


@pytest.mark.parametrize(
    ("first", "again", "lines", "key"),
    [
        (KP_0915, [KP_CORRECTED], [2], ("33ZZZFK3003C1ZJ", "invoice", "KP/0915")),
        (HF_118, [HF_118.replace("28-09-2026", "29-09-2026")], [2], ("29ZZZCH4004D1ZC", "invoice", "HF-2026-118")),
        (KP_0915, [KP_0915, KP_0915], [2, 3], ("33ZZZFK3003C1ZJ", "invoice", "KP/0915")),
    ],
    ids=["amounts", "date", "booked-twice"],
)  # fmt: skip
def test_registers_that_differ_on_a_document_are_unknown(
    harness: Harness, first: str, again: list[str], lines: list[int], key: tuple[str, str, str]
) -> None:
    """Golden: in-reco-2026q2 README section 4c. A second register gives one document other values:
    KP/0915 at 13,245.60 with IGST 2,384.21 (what GSTR-2B has) instead of 12,345.60 and 2,222.21;
    HF-2026-118 of 29 instead of 28 September; or KP/0915 twice instead of once. It is one document
    (same supplier, type, number and financial year: CGST Rules rule 46(b)), and which register is
    right is the firm's to say: unknown, naming both, even where one of them agrees with GSTR-2B.
    Source: CLAUDE.md non-negotiable 5."""
    others = [row for row in SEPTEMBER if row != first]
    registers = {"first.csv": _register([first, *others]), "again.csv": _register([*again, *others])}
    task, files = _run_registers(harness, registers)
    gstin, document_type, number = key
    differs = _finding(
        "document_differs",
        [*_at("first.csv", 2), *_at("again.csv", *lines)],
        gstin=gstin,
        document_type=document_type,
        document_number=number,
    )
    _assert_undecided(task, files, ["first.csv", "again.csv"], [differs])


@pytest.mark.parametrize(
    ("one", "other", "lacking"),
    [
        (SEPTEMBER, [ROW[n] for n in (2, 3, 4, 6, 7, 8)], {"one.csv": [5]}),
        (SEPTEMBER, [*SEPTEMBER, VL_889], {"other.csv": [9]}),
        ([ROW[n] for n in (2, 3, 4)], SEPTEMBER, {"other.csv": [5, 6, 7, 8]}),
        ([ROW[n] for n in (2, 3, 4, 5, 6)], [ROW[n] for n in (5, 6, 7, 8)], {"one.csv": [2, 3, 4], "other.csv": [4, 5]}),
        (
            SEPTEMBER,
            [ROW[n].replace("27ZZZCM2002B1ZL", "29ZZZCM2002B1ZH") if n == 7 else ROW[n] for n in ROW],
            {"one.csv": [7], "other.csv": [7]},
        ),
    ],
    ids=["one-less", "one-more", "half-and-month", "partial-overlap", "supplier-gstin-corrected"],
)  # fmt: skip
def test_register_that_lacks_a_document_of_another_is_unknown(
    harness: Harness, one: list[str], other: list[str], lacking: dict[str, list[int]]
) -> None:
    """Golden: in-reco-2026q2 README section 4d. Two registers have documents in common, and one lacks some of the
    other's. YD/26/3344 (IGST 1,400.00, matched in GSTR-2B) may have been taken out because the goods never came, and
    counting it would claim its credit; or the shorter file is an older or partial export, and leaving it out would lose
    the credit. Nothing in the files says which, and the upload order does not either: unknown in both, naming both
    registers and the rows in question. Sources: the user's decision of 2026-12-31; CLAUDE.md non-negotiable 5; CGST Act
    s.16(2)(b) (no credit unless the goods or services were received),
    https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/documents/Central_Goods_and_Services_Tax_Act__2017_28-September-2022.html"""
    registers = {"one.csv": _register(one), "other.csv": _register(other)}
    want = [
        _finding(
            "not_on_every_register", [ref for name, lines in lacking.items() for ref in _at(name, *lines)]
        )
    ]
    for order, task, files in _in_every_order(harness, registers):
        assert task["outcome"] == "unknown", f"{order}: decided without a person: {task['summary']}"
        assert task["result"]["missing"] == [f"document:{_id_of(files, name)}" for name in order]
        _assert_undecided(task, files, list(registers), want)


def test_only_registers_that_do_not_fit_are_named(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4t. Peenya's register (lines 3, 5, 6, 8) is beside two of Hosur Road's: an older one
    without MT-7802, and the full one (lines 2, 4, 7). MT-7802 is not on Peenya's either, so nothing says whether it belongs to
    the month: unknown in all six orders, naming Hosur Road's two and not Peenya's. Source: the user's decision of 2026-12-31."""
    hosur = BRANCHES["hosur-road.csv"]
    registers = {
        "hosur-old.csv": _register(hosur[:2]),
        "hosur.csv": _register(hosur),
        "peenya.csv": _register(BRANCHES["peenya.csv"]),
    }
    want = [_finding("not_on_every_register", _at("hosur.csv", 4))]
    for _, task, files in _in_every_order(harness, registers):
        _assert_undecided(task, files, ["hosur-old.csv", "hosur.csv"], want)


def test_longer_register_saved_again_does_not_outvote_the_shorter(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4u. The register without YD/26/3344 (line 5), the full one, and the full one saved again
    with other line endings. Two files have the document, but the second has documents in common with the shorter register, so it is
    no other part of the month: unknown in all six orders, naming all three. Source: the user's decision of 2026-12-31."""
    registers = {
        "shorter.csv": _register([ROW[n] for n in ROW if n != 5]),
        "full.csv": _register(SEPTEMBER),
        "full-again.csv": _register(SEPTEMBER, "\r\n"),
    }
    want = [_finding("not_on_every_register", [*_at("full.csv", 5), *_at("full-again.csv", 5)])]
    for _, task, files in _in_every_order(harness, registers):
        _assert_undecided(task, files, list(registers), want)


def test_register_uploaded_once_more_settles_nothing(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README sections 4b, 4i and 4j. The September register (A), the same with VL/889 (B), then A's file
    again: unknown before and after the third upload, naming the first upload of A and B. With both uploads of A withdrawn
    the register is B: 82,822.21 + 1,440.00 = 84,262.21, eligible 62,600.00 + 1,440.00 = 64,040.00, on hold unchanged. A
    uploaded once more brings the question back, and with B withdrawn it is A: the golden match. Sources: the user's
    decision of 2026-12-31; CGST Rules rule 36(4)(b); ISS-0062 (withdrawing a document)."""
    firm = seed_firm(harness, DATASET, PEOPLE_IN)
    a, b = _register(SEPTEMBER), _register([*SEPTEMBER, VL_889])
    gone = [_finding("not_on_every_register", _at("b.csv", 9))]
    ids = put_documents(harness, firm, {"a.csv": a, "b.csv": b, GSTR2B: document_bytes(DATASET, GSTR2B)})

    def match() -> dict[str, Any]:
        return reconciled(harness, firm, "gstr2b_itc", ("2026-09-01", "2026-09-30"))

    _assert_undecided(match(), firm.files, ["a.csv", "b.csv"], gone)
    ids |= put_documents(harness, firm, {"a-again.csv": a})
    _assert_undecided(match(), firm.files, ["a.csv", "b.csv"], gone)
    withdraw_ok(harness, firm.manager, firm.client_id, ids["a.csv"], "Not the final one")
    _assert_undecided(match(), firm.files, ["a-again.csv", "b.csv"], gone)
    withdraw_ok(harness, firm.manager, firm.client_id, ids["a-again.csv"], "Not the final one")
    task = match()
    assert task["outcome"] == "ok", task["summary"]
    assert totals(task) == {
        "register_itc": _heads("59422.21", "12420.00", "12420.00", "84262.21"),
        "gstr2b_itc": GOLDEN_TOTALS["gstr2b_itc"],
        "eligible_itc": _heads("46400.00", "8820.00", "8820.00", "64040.00"),
        "itc_on_hold": GOLDEN_TOTALS["itc_on_hold"],
    }
    added = [m for m in _entries(task, "matched", firm.files) if m["document_number"] == "VL/889"]
    assert [m["lineage"] for m in added] == [
        sorted([*_at("b.csv", 9), {"file": GSTR2B, "locator": "/data/docdata/b2b/3/inv/0"}], key=str)
    ]

    ids |= put_documents(harness, firm, {"a-third.csv": a})
    _assert_undecided(match(), firm.files, ["b.csv", "a-third.csv"], gone)
    withdraw_ok(harness, firm.manager, firm.client_id, ids["b.csv"], "VL/889 was not received")
    _assert_golden_match(match(), firm.files, {n: _at("a-third.csv", n)[0] for n in ROW})


def test_old_register_beside_the_corrected_one_leaves_table_4_empty(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 11. YD/26/3344 (IGST 1,400.00) was taken out of the corrected register.
    Whichever of the two was uploaded first, Table 4(A)(5) of the GSTR-3B has no figure and the draft names both; Table 3.1 is the
    golden one. With the old register withdrawn IGST is 46,400.00 - 1,400.00 = 45,000.00, with the corrected one withdrawn it
    is 46,400.00. Before this rule the old one uploaded last gave 46,400.00 and nothing was missing. Source: the user's
    decision of 2026-12-31."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    registers = {
        "old.csv": _register(SEPTEMBER),
        "corrected.csv": _register([ROW[n] for n in ROW if n != 5]),
    }
    golden = {f["field"]: f["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
    heads = ("integrated_tax", "central_tax", "state_ut_tax", "cess")
    either = (["old.csv", "corrected.csv"], ["corrected.csv", "old.csv"])
    cases = [(order, "old.csv", "45000.00") for order in either] + [(either[1], "corrected.csv", "46400.00")]
    for n, (order, wrong, igst) in enumerate(cases):
        harness.seed_client(firm.tenant_id, f"in-ret-{n}", "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        client = replace(firm, client_id=f"in-ret-{n}", files={})
        others = {name: in_document(name) for name in (SALES_REGISTER, GSTR2B)}
        ids = put_documents(harness, client, {name: registers[name] for name in order} | others)

        def draft(client: Firm = client) -> dict[str, Any]:
            task = request_draft(harness, client.preparer, client, "GSTR-3B", "2026-09-01", "2026-09-30")
            return get_return(harness, client.preparer, return_id_of(task))

        ret = draft()
        amounts = {field: f["amount"] for field, f in figures(ret).items()}
        assert amounts == golden | {f"4(A)(5).{head}": None for head in heads}, order
        assert ret["missing"] == [f"document:{ids[name]}" for name in order]
        withdraw_ok(harness, client.manager, client.client_id, ids[wrong], "Not the right one")
        ret = draft()
        amounts = {field: f["amount"] for field, f in figures(ret).items()}
        assert (amounts, ret["missing"]) == (golden | {"4(A)(5).integrated_tax": igst}, []), order


def test_number_with_other_zeros_or_spaces_is_another_document(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4k. The register has KP/915 for KP/0915 and "YD/26/ 3344" for
    YD/26/3344. No rule was found that makes these the same numbers, so Lodgr does not say they are: each
    is missing on the other side. Eligible 62,600.00 - 1,400.00 = 61,200.00, on hold 20,222.21 + 1,400.00
    = 21,622.21. Source: CGST Rules rule 36(4)(b)."""
    written = {4: KP_0915.replace("KP/0915", "KP/915"), 5: ROW[5].replace("YD/26/3344", "YD/26/ 3344")}
    register = _register([written.get(n, ROW[n]) for n in ROW])
    task, files = _run_registers(harness, {"first.csv": register})
    assert task["outcome"] == "ok", task["summary"]
    assert totals(task) == {
        **GOLDEN_TOTALS,
        "eligible_itc": _heads("45000.00", "8100.00", "8100.00", "61200.00"),
        "itc_on_hold": _heads("14422.21", "3600.00", "3600.00", "21622.21"),
    }
    found = {(m["document_number"], m["category"]) for m in _entries(task, "mismatches", files)}
    assert found == {
        ("KP/915", "missing_in_gstr2b"),
        ("KP/0915", "missing_in_register"),
        ("YD/26/ 3344", "missing_in_gstr2b"),
        ("YD/26/3344", "missing_in_register"),
        ("MT-7802", "gstin_mismatch"),
        ("HF-2026-118", "missing_in_gstr2b"),
        ("VL/889", "missing_in_register"),
    }


def _in_small_letters(*lines: int) -> list[str]:
    """The September register with the Document Number of these lines in lower case."""
    out = []
    for n, row in ROW.items():
        cells = row.split(",")
        cells[3] = cells[3].lower() if n in lines else cells[3]
        out.append(",".join(cells))
    return out


# Golden register line -> supplier GSTIN and type there, the number, and where GSTR-2B has the document (README
# section 2). It writes every number in capitals, and does not have the one of line 8.
NUMBERED = {
    2: ("29ZZZCS1001A1ZG", "invoice", "SS/26-27/0451", "/data/docdata/b2b/0/inv/0"),
    3: ("27ZZZCM2002B1ZL", "invoice", "MT-7781", "/data/docdata/b2b/1/inv/0"),
    4: ("33ZZZFK3003C1ZJ", "invoice", "KP/0915", "/data/docdata/b2b/2/inv/0"),
    5: ("07ZZZCD6006F1ZC", "invoice", "YD/26/3344", "/data/docdata/b2b/5/inv/0"),
    6: ("29ZZZCS1001A1ZG", "credit_note", "SS/CN/0032", "/data/docdata/cdnr/0/nt/0"),
    7: ("27ZZZCM2002B1ZL", "invoice", "MT-7802", "/data/docdata/b2b/4/inv/0"),
    8: ("29ZZZCH4004D1ZC", "invoice", "HF-2026-118", None),
}


def _written_differently(lines: Iterable[int], registers: dict[str, Iterable[int]]) -> dict[str, Any]:
    """The note for the documents of these golden lines. ``registers``: the uploads in order, each with the lines
    that it has in small letters."""
    lineage, documents = [], []
    for n in lines:
        gstin, document_type, number, pointer = NUMBERED[n]
        written = [number.lower() if n in small else number for small in registers.values()]
        lineage += [_at(name, n)[0] for name in registers]
        lineage += [{"file": GSTR2B, "locator": pointer}] if pointer else []
        documents.append(
            {
                "gstin": gstin,
                "document_type": document_type,
                "register": list(dict.fromkeys(written)),
                "gstr2b": number if pointer else None,
            }
        )
    return _finding("number_written_differently", lineage, documents=as_sorted(documents))


def _golden_in_small_letters(key: str, name: str, lines: Iterable[int]) -> list[dict[str, Any]]:
    """The golden entries cited from the register ``name``, the numbers of these lines in small letters."""
    small = {NUMBERED[n][2] for n in lines}
    return as_sorted(
        [
            {**m, "document_number": m["document_number"].lower()} if m["document_number"] in small else m
            for m in _golden_at(key, {n: _at(name, n)[0] for n in ROW})
        ]
    )


@pytest.mark.parametrize(
    ("small", "noted"), [(range(2, 9), range(2, 8)), ([6], [6])], ids=["every-number", "credit-note"]
)
def test_number_in_small_letters_is_the_same_document(
    harness: Harness, small: Iterable[int], noted: Iterable[int]
) -> None:
    """Golden: in-reco-2026q2 README section 4l. The books have the numbers in small letters, GSTR-2B has them in
    capitals: the golden match, eligible 62,600.00, each number shown as the register writes it. Compared
    as written, all seven would be missing in GSTR-2B (eligible 0.00, everything on hold); and with only the
    credit note ss/cn/0032 written so, its 1,800.00 would not be taken off (eligible 64,400.00, too
    much). The note names the six documents that GSTR-2B has too, matched or not (KP/0915 has another amount
    there, MT-7802 another GSTIN), and not HF-2026-118, which it lacks. Sources: the user's decision of
    2026-12-31 (ISS-0069); GSTN advisory of 4 April 2025, https://www.gst.gov.in/newsandupdates/read/592."""
    task, files = _run_registers(harness, {"first.csv": _register(_in_small_letters(*small))})
    assert task["outcome"] == "ok", task["summary"]
    assert totals(task) == GOLDEN_TOTALS
    for key in ("matched", "mismatches"):
        assert _entries(task, key, files) == _golden_in_small_letters(key, "first.csv", small), key
    assert _findings(task, files) == [_written_differently(noted, {"first.csv": small})]


@pytest.mark.parametrize(
    ("small", "noted"),
    [([[], range(2, 9)], range(2, 9)), ([[], [5]], [5]), ([[6], [], [5, 6]], [5, 6])],
    ids=["every-number", "one-number", "three-registers"],
)
def test_register_with_every_number_written_differently(
    harness: Harness, small: list[Iterable[int]], noted: Iterable[int]
) -> None:
    """Golden: in-reco-2026q2 README section 4m. The September register, then a copy in which all numbers, or
    yd/26/3344 alone, are in small letters; or three registers, with ss/cn/0032 in the first, no small letters in
    the second, and ss/cn/0032 and yd/26/3344 in the third. The same seven documents, counted once and shown as
    the first one writes them: with one copy register ITC 82,822.21, not 1,65,644.42; on hold 20,222.21, not
    1,03,044.42. The note gives each way to write a number once, the first register's first, and for
    HF-2026-118 none of GSTR-2B. Sources: as above."""
    registers = dict(zip(("first.csv", "again.csv", "third.csv"), small, strict=False))
    task, files = _run_registers(
        harness, {name: _register(_in_small_letters(*lines)) for name, lines in registers.items()}
    )
    assert task["outcome"] == "ok", task["summary"]
    assert totals(task) == GOLDEN_TOTALS
    for key in ("matched", "mismatches"):
        assert _entries(task, key, files) == _golden_in_small_letters(key, "first.csv", small[0]), key
    copies = [ref for name in registers if name != "first.csv" for ref in _at(name, *range(2, 9))]
    assert _findings(task, files) == as_sorted(
        [_finding("repeated_documents", copies), _written_differently(noted, registers)]
    )


@pytest.mark.parametrize("books", ["SS/CN/0032", "ss/cn/0032"], ids=["capitals-in-the-books", "alike"])
def test_number_in_small_letters_in_gstr2b(harness: Harness, books: str) -> None:
    """Golden: in-reco-2026q2 README section 4p. GSTR-2B has the credit note as ss/cn/0032. With SS/CN/0032 in the
    books it is the same document, with the note; with ss/cn/0032 there too nothing is written differently and there
    is no note. The figures are the golden ones both times. Sources: as above."""
    statement = document_bytes(DATASET, GSTR2B)
    assert statement.count(b"SS/CN/0032") == 1
    register = _register([row.replace("SS/CN/0032", books) for row in SEPTEMBER])
    small = {GSTR2B: statement.replace(b"SS/CN/0032", b"ss/cn/0032")}
    task, files = _run_registers(harness, {"first.csv": register}, small)
    assert task["outcome"] == "ok", task["summary"]
    assert totals(task) == GOLDEN_TOTALS
    note = _finding(
        "number_written_differently",
        [*_at("first.csv", 6), {"file": GSTR2B, "locator": "/data/docdata/cdnr/0/nt/0"}],
        documents=[
            {
                "gstin": "29ZZZCS1001A1ZG",
                "document_type": "credit_note",
                "register": ["SS/CN/0032"],
                "gstr2b": "ss/cn/0032",
            }
        ],
    )
    assert _findings(task, files) == ([note] if books == "SS/CN/0032" else [])


def test_number_in_both_ways_in_one_register_is_booked_twice(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4q. One register has SS/26-27/0451 at line 2 and ss/26-27/0451, with
    the same values, at line 9. That register books the document twice, as in 4f: one row is matched, line 9
    stays on hold (register ITC 1,00,822.21, eligible 62,600.00, on hold 38,222.21), and there is no note: line 2 is
    written as in GSTR-2B, and line 9 was recognised as nothing. Sources: as above and as in 4f."""
    twice = _register([*SEPTEMBER, ROW[2].replace("SS/26-27/0451", "ss/26-27/0451")])
    task, files = _run_registers(harness, {"first.csv": twice})
    assert task["outcome"] == "ok", task["summary"]
    assert totals(task) == {
        **GOLDEN_TOTALS,
        "register_itc": _heads("59422.21", "20700.00", "20700.00", "100822.21"),
        "itc_on_hold": _heads("13022.21", "12600.00", "12600.00", "38222.21"),
    }
    held = [m for m in _entries(task, "mismatches", files) if m["document_number"] == "ss/26-27/0451"]
    assert [(m["category"], m["amount"], m["lineage"]) for m in held] == [
        ("missing_in_gstr2b", "18000.00", _at("first.csv", 9))
    ]
    assert _findings(task, files) == []


def test_other_values_under_a_number_in_small_letters_are_a_disagreement(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4n. The first register has kp/0915 at 12,345.60, the second
    KP/0915 at 13,245.60: one document with two values, so a person decides; the finding shows the number as the
    first register writes it. The run gives only the finding that caused it, so there is no note besides.
    Sources: as above; CLAUDE.md non-negotiable 5."""
    corrected = _register([KP_CORRECTED if row == KP_0915 else row for row in SEPTEMBER])
    registers = {"first.csv": _register(_in_small_letters(4)), "again.csv": corrected}
    task, files = _run_registers(harness, registers)
    differs = _finding(
        "document_differs",
        [*_at("first.csv", 4), *_at("again.csv", 4)],
        gstin="33ZZZFK3003C1ZJ",
        document_type="invoice",
        document_number="kp/0915",
    )
    _assert_undecided(task, files, ["first.csv", "again.csv"], [differs])


def test_document_awaiting_a_ruling_is_found_in_small_letters(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4o. The reverse-charge invoice of 3c is VL/889 in GSTR-2B and
    vl/889 in the register: its row is set aside with it and counts in no total (register ITC 82,822.21, not
    84,262.21; on hold 20,222.21, not 21,662.21). The run is unknown for the ruling only, so it has the note.
    Sources: as above; GSTR-2B FAQ as in 3c."""
    statement = "gstr2b_092026_reverse_charge.json"
    rows = {"first.csv": _register([*SEPTEMBER, VL_889.replace("VL/889", "vl/889")])}
    task, files = _run_registers(harness, rows, {statement: document_bytes(DATASET, statement)})
    assert (task["result"] or {}).get("missing") == ["ruling.gstr2b_reverse_charge"]
    both = [*_at("first.csv", 9), {"file": statement, "locator": "/data/docdata/b2b/3/inv/0"}]
    assert as_sorted([r for m in _not_matched(task, files) for r in m["lineage"]]) == both
    got = totals(task)
    assert {k: got[k] for k in ("register_itc", "eligible_itc", "itc_on_hold")} == {
        k: GOLDEN_TOTALS[k] for k in ("register_itc", "eligible_itc", "itc_on_hold")
    }
    written = {
        "gstin": "29ZZZPV5005E1Z2",
        "document_type": "invoice",
        "register": ["vl/889"],
        "gstr2b": "VL/889",
    }
    assert _findings(task, files) == [_finding("number_written_differently", both, documents=[written])]


def test_document_awaiting_a_ruling_in_small_letters_in_gstr2b(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4r. GSTR-2B has the reverse-charge invoice of 3c as vl/889. The register has
    VL/889 from that supplier (line 9), which is set aside with it and noted, and Vl/889 from another (line 10), which is
    held, +1,440.00: register ITC 84,262.21, on hold 21,662.21, eligible 62,600.00. The advice for line 10, and for no other
    row, points at not_matched, though the case differs. Sources: as above; GSTR-2B FAQ as in 3c."""
    statement = "gstr2b_092026_reverse_charge.json"
    content = document_bytes(DATASET, statement)
    assert content.count(b"VL/889") == 1
    others = VL_889.replace("29ZZZPV5005E1Z2,ZZZ Vrishabhavathi Logistics", ",".join(HF_118.split(",")[:2]))
    others = others.replace("VL/889", "Vl/889")
    register = _register([*SEPTEMBER, VL_889, others])
    small = {statement: content.replace(b"VL/889", b"vl/889")}
    task, files = _run_registers(harness, {"first.csv": register}, small)
    assert (task["result"] or {}).get("missing") == ["ruling.gstr2b_reverse_charge"]
    both = [*_at("first.csv", 9), {"file": statement, "locator": "/data/docdata/b2b/3/inv/0"}]
    assert as_sorted([r for m in _not_matched(task, files) for r in m["lineage"]]) == both
    got = totals(task)
    assert {k: got[k]["total"] for k in ("register_itc", "eligible_itc", "itc_on_hold")} == {
        "register_itc": "84262.21",
        "eligible_itc": "62600.00",
        "itc_on_hold": "21662.21",
    }
    written = {
        "gstin": "29ZZZPV5005E1Z2",
        "document_type": "invoice",
        "register": ["VL/889"],
        "gstr2b": "vl/889",
    }
    assert _findings(task, files) == [_finding("number_written_differently", both, documents=[written])]
    held = [m for m in result_data(task)["mismatches"] if "not_matched" in m["suggested_fix"]]
    assert [m["lineage"][0]["locator"] for m in held] == ["line:10"]


def test_row_written_as_in_gstr2b_is_matched_first(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4s. As 4q, the other way round: ss/26-27/0451 is at line 2 and SS/26-27/0451 at
    line 9. GSTR-2B has it in capitals, so line 9 is matched and line 2 stays on hold, with the figures of 4q and no
    note: which row is held does not depend on their order. Sources: as in 4q."""
    first = ROW[2].replace("SS/26-27/0451", "ss/26-27/0451")
    task, files = _run_registers(harness, {"first.csv": _register([first, *SEPTEMBER[1:], ROW[2]])})
    assert task["outcome"] == "ok", task["summary"]
    assert [totals(task)[k]["total"] for k in ("register_itc", "eligible_itc", "itc_on_hold")] == [
        "100822.21",
        "62600.00",
        "38222.21",
    ]
    pairs = [m for key in ("matched", "mismatches") for m in _entries(task, key, files)]
    assert [
        (m["document_number"], m["lineage"]) for m in pairs if m["document_number"].lower() == "ss/26-27/0451"
    ] == [
        ("SS/26-27/0451", [*_at("first.csv", 9), {"file": GSTR2B, "locator": "/data/docdata/b2b/0/inv/0"}]),
        ("ss/26-27/0451", _at("first.csv", 2)),
    ]
    assert _findings(task, files) == []


HALVES = {"1-15.csv": [ROW[n] for n in (2, 3, 4)], "16-30.csv": [ROW[n] for n in (5, 6, 7, 8)]}
BRANCHES = {"hosur-road.csv": [ROW[n] for n in (2, 4, 7)], "peenya.csv": [ROW[n] for n in (3, 5, 6, 8)]}


@pytest.mark.parametrize("parts", [HALVES, BRANCHES], ids=["half-months", "branches"])
@pytest.mark.parametrize("whole", [False, True], ids=["parts-only", "then-the-whole-month"])
def test_separate_registers_for_one_month_are_added(
    harness: Harness, parts: dict[str, list[str]], whole: bool
) -> None:
    """Golden: in-reco-2026q2 README section 4e. The month's seven documents on two registers with
    none in common, by half-month or by branch (ZZZ Steel Traders and ZZZ Machine Tools supply both
    branches): together they are the golden register, golden match and totals, nothing to report. A
    register of the whole month uploaded after them has every document of both, so it adds nothing. (Uploaded before
    or between them: test_month_and_its_halves_in_every_order.)"""
    registers = {name: _register(rows) for name, rows in parts.items()}
    if whole:
        registers["month.csv"] = _register(SEPTEMBER)
    task, files = _run_registers(harness, registers)
    line_of = {row: n for n, row in ROW.items()}
    place = {
        line_of[row]: _at(name, n)[0] for name, rows in parts.items() for n, row in enumerate(rows, start=2)
    }
    _assert_golden_match(task, files, place)
    assert _findings(task, files) == (_repeated("month.csv", *range(2, 9)) if whole else [])


def test_month_and_its_halves_in_every_order(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4e. The register of the whole month and its two halves, in all six orders: what the
    month has more than one half is on the other, so nothing is in doubt. The golden match and totals each time, each
    document cited from the first uploaded register that has it, and its other copy reported as counted once. Source:
    the user's decision of 2026-12-31 ("whatever the upload order")."""
    held = {**HALVES, "month.csv": SEPTEMBER}
    for order, task, files in _in_every_order(
        harness, {name: _register(rows) for name, rows in held.items()}
    ):
        copies = {
            n: [_at(name, held[name].index(row) + 2)[0] for name in order if row in held[name]]
            for n, row in ROW.items()
        }
        _assert_golden_match(task, files, {n: at[0] for n, at in copies.items()})
        again = [at for _, *others in copies.values() for at in others]
        assert _findings(task, files) == [_finding("repeated_documents", again)], order


# By hand: the registers in the order in which they were uploaded, and those of them that the return used.
USED = [
    ("1-15 month 16-30", "1-15 month 16-30"),
    ("16-30 month 1-15", "16-30 month 1-15"),
    ("month 1-15 16-30", "month 1-15 16-30"),
    ("month 16-30 1-15", "month 16-30 1-15"),
    ("1-15 16-30 month", "1-15 16-30"),
    ("16-30 1-15 month", "16-30 1-15"),
    ("month 1-10 11-15 16-30 16-30-again", "month 1-10 11-15 16-30"),
]


def test_register_that_makes_others_fit_flags_the_return_when_it_is_withdrawn(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4e. The month's register and its two halves in all six orders, and once in three parts. A
    part fits with the month only because the others have what it lacks. Table 4(A)(5) is the golden one each time. The return used:

    | uploaded | a row was counted of | the others fit only with | not used |
    |---|---|---|---|
    | a half, the month, the other half | the first two | the other half | |
    | the month, then the halves | the month | each half | |
    | the halves, then the month | both halves | | the month |
    | the month, three parts, the last of them saved again | the month | each part | the copy |

    The registers are withdrawn one by one, the last upload first, and the return is flagged for those it used and for no other.
    Sources: "Which registers a return used" above; the user's decision of 2026-12-23 (ISS-0062: past results that used a withdrawn
    document are flagged)."""
    registers = {
        "month": _register(SEPTEMBER),
        "1-15": _register([ROW[n] for n in (2, 3, 4)]),
        "1-10": _register([ROW[n] for n in (2, 3)]),
        "11-15": _register([ROW[4]]),
        "16-30": _register([ROW[n] for n in (5, 6, 7, 8)]),
        "16-30-again": _register([ROW[n] for n in (5, 6, 7, 8)], "\r\n"),
    }
    golden = {f["field"]: f["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    for n, (uploaded, used) in enumerate(USED):
        harness.seed_client(firm.tenant_id, f"in-ret-used-{n}", "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        client = replace(firm, client_id=f"in-ret-used-{n}", files={})
        order = uploaded.split()
        ids = put_documents(harness, client, {name: registers[name] for name in order})
        put_documents(harness, client, {GSTR2B: in_document(GSTR2B)})
        task = request_draft(harness, client.preparer, client, "GSTR-3B", "2026-09-01", "2026-09-30")
        ret = get_return(harness, client.preparer, return_id_of(task))
        itc = {field: f["amount"] for field, f in figures(ret).items() if field.startswith("4(A)(5)")}
        assert itc == {field: golden[field] for field in itc} and len(itc) == 4, uploaded
        for i, name in reversed(list(enumerate(order))):
            withdraw_ok(harness, client.manager, client.client_id, ids[name], "Not needed")
            now = get_return(harness, client.preparer, ret["return_id"])
            flagged = [client.files[document_id] for document_id in withdrawn_ids(now)]
            assert flagged == [x for x in order[i:] if x in used.split()], f"{uploaded}: {name} withdrawn"


def test_month_in_two_sets_of_registers_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4v. The month by half and once more by branch. Every document is on two of the four
    files, but none of them has all that another has: unknown, all four named, with their 14 rows. No file is an old export or
    a part beside the whole, so the advice also says to withdraw one set. With the half-months withdrawn, or the branches, it is
    the golden match. Source: the user's decision of 2026-12-31."""
    firm = seed_firm(harness, DATASET, PEOPLE_IN)
    line_of = {row: n for n, row in ROW.items()}
    for n, (kept, withdrawn) in enumerate(((HALVES, BRANCHES), (BRANCHES, HALVES))):
        harness.seed_client(firm.tenant_id, f"in-reco-sets-{n}", "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        client = replace(firm, client_id=f"in-reco-sets-{n}", files={})
        held = {**kept, **withdrawn}
        uploads = {name: _register(rows) for name, rows in held.items()}
        ids = put_documents(harness, client, uploads | {GSTR2B: document_bytes(DATASET, GSTR2B)})
        task = reconciled(harness, client, "gstr2b_itc", ("2026-09-01", "2026-09-30"))
        rows = [ref for name, lines in held.items() for ref in _at(name, *range(2, len(lines) + 2))]
        _assert_undecided(task, client.files, list(held), [_finding("not_on_every_register", rows)])
        assert "one set" in task["result"]["data"]["register_findings"][0]["suggested_fix"]
        for name in withdrawn:
            withdraw_ok(harness, client.manager, client.client_id, ids[name], "The other two have it all")
        task = reconciled(harness, client, "gstr2b_itc", ("2026-09-01", "2026-09-30"))
        place = {
            line_of[row]: _at(name, i)[0] for name, rows in kept.items() for i, row in enumerate(rows, 2)
        }
        _assert_golden_match(task, client.files, place)


def _both_have(one: str, other: str, documents: int, gstin: str, *first: str) -> dict[str, Any]:
    """An entry of ``in_common``, with file names."""
    numbers = [{"gstin": gstin, "document_type": "invoice", "document_number": number} for number in first]
    return {"registers": [one, other], "documents": documents, "first": numbers}


def _in_common(task: dict[str, Any], files: dict[str, str]) -> list[dict[str, Any]]:
    found = task["result"]["data"]["register_findings"]
    [finding] = [f for f in found if f["finding"] == "not_on_every_register"]
    entries = finding.get("in_common", [])
    return [{**entry, "registers": [files[i] for i in entry["registers"]]} for entry in entries]


def test_the_finding_names_what_purchase_registers_have_in_common(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4x. Two parts of a month both have KP/0915 of the 12th, the second in small letters, and
    the first part was uploaded twice, the second time saved again. That one purchase is named for each two that do not fit, as the one of
    them uploaded first writes it, and nothing is said of the first part and its copy, which fit. In every order. Source: ISS-0134."""
    first_part, second_part = (
        [ROW[n] for n in range(2, 5)],
        [ROW[4].replace("KP/", "kp/"), *(ROW[n] for n in range(5, 9))],
    )
    files = {"1-12.csv": _register(first_part), "1-12-again.csv": _register(first_part, "\r\n")}
    for order, task, names in _in_every_order(harness, files | {"12-30.csv": _register(second_part)}):
        expected = [
            _both_have(one, other, 1, "33ZZZFK3003C1ZJ", "kp/0915" if one == "12-30.csv" else "KP/0915")
            for one, other in combinations(order, 2)
            if "12-30.csv" in (one, other)
        ]
        assert _in_common(task, names) == expected, order


def test_no_more_than_100_findings_of_purchase_registers_are_listed(harness: Harness) -> None:
    """Golden: counted here. A register of 118 invoices of one supplier, and the same the other way round with 1.00 more in all but the
    first, and one invoice more: 117 documents differ, of which SI/0002 to SI/0101 are listed and 17 are not. Thirteen branches have SI/0001 as
    well, each beside an invoice of its own: 105 times two registers that do not fit, 100 listed and 5 not. The first two have 118 documents in
    common, of which ten are named. Source: ISS-0134."""
    line = STEEL + ",Invoice,{},{:02d}-09-2026,29,{}.00,0.00,90.00,90.00,0.00,{}.00"
    bills = [line.format(f"SI/{n:04d}", 1 + n % 28, 1000 + n, 1180 + n) for n in range(1, 120)]
    other = [line.format(f"SI/{n:04d}", 1 + n % 28, 1001 + n, 1181 + n) for n in range(2, 119)]
    branches = {
        f"branch-{n}.csv": [bills[0], line.format(f"B/{n}", 29, 50 * n, 50 * n + 180)] for n in range(1, 14)
    }
    registers = {"first.csv": bills[:118], "second.csv": [bills[118], *other[::-1], bills[0]], **branches}
    task, files = _run_registers(harness, {name: _register(rows) for name, rows in registers.items()})
    assert task["outcome"] == "unknown", task["summary"]
    assert sorted(files[m.removeprefix("document:")] for m in task["result"]["missing"]) == sorted(registers)

    found = task["result"]["data"]["register_findings"]
    differ = [f for f in found if f["finding"] == "document_differs"]
    assert [f["document_number"] for f in differ] == [f"SI/{n:04d}" for n in range(2, 102)]
    assert re.search(r"\b17\b", differ[-1]["suggested_fix"]), differ[-1]["suggested_fix"]
    assert re.search(r"\b117\b", task["summary"]), task["summary"]

    steel, first_ten = STEEL.split(",")[0], [f"SI/{n:04d}" for n in range(1, 11)]
    pairs = [_both_have(one, two, 1, steel, "SI/0001") for one, two in combinations(registers, 2)]
    assert _in_common(task, files) == [
        _both_have("first.csv", "second.csv", 118, steel, *first_ten),
        *pairs[1:100],
    ]
    [lacking] = [f for f in found if f["finding"] == "not_on_every_register"]
    assert re.search(r"\b5\b", lacking["suggested_fix"]), lacking["suggested_fix"]


_YD_WRONG = ROW[5].replace("1400.00", "1440.00").replace("9177.77", "9217.77")
WAYS_OUT: dict[str, list[tuple[dict[str, list[int | str]], dict[str, list[int | str]], str]]] = {
    # What was uploaded, by golden lines; the corrected register, which goes up first; and the one that is then withdrawn.
    "document_differs": [
        # Peenya's YD/26/3344 was booked in Hosur Road's register as well, with another amount
        (
            {"hosur-road.csv": [2, 4, 7, _YD_WRONG], "peenya.csv": [3, 5, 6, 8]},
            {"hosur-road-corrected.csv": [2, 4, 7]},
            "hosur-road.csv",
        ),
        # an old export with another amount: all of its purchases are on the new one
        ({"old.csv": [2, 3, 4, _YD_WRONG, 6, 7, 8], "new.csv": [2, 3, 4, 5, 6, 7, 8]}, {}, "old.csv"),
    ],
    "not_on_every_register": [
        # two parts of the month that both have YD/26/3344
        ({"1-15.csv": [2, 3, 4, 5], "15-30.csv": [5, 6, 7, 8]}, {"16-30.csv": [6, 7, 8]}, "15-30.csv"),
        # a part beside the whole: all of its purchases are on the whole
        ({"hosur-road.csv": [2, 4, 7], "month.csv": [2, 3, 4, 5, 6, 7, 8]}, {}, "hosur-road.csv"),
    ],
}


@pytest.mark.parametrize("finding", list(WAYS_OUT))
def test_the_advice_followed_to_its_end_gives_the_right_credit(harness: Harness, finding: str) -> None:
    """Golden: in-reco-2026q2 README section 4w. For each finding of registers that do not fit, two ways in which a firm comes to
    it. The advice and the summary say the three things about withdrawing, and the firm does them: it uploads the corrected register
    first, and there is no match as long as the wrong one is there too; then it withdraws the wrong one. Or it withdraws one
    whose purchases are all on the other. Each time it is the golden match, eligible 62,600.00. Sources: "What is said of
    withdrawing a register" above; the user's decision of 2026-12-31."""
    firm = seed_firm(harness, DATASET, PEOPLE_IN)
    for n, (uploaded, corrected, wrong) in enumerate(WAYS_OUT[finding]):
        harness.seed_client(firm.tenant_id, f"in-reco-advice-{n}", "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        client = replace(firm, client_id=f"in-reco-advice-{n}", files={})

        def upload(held: dict[str, list[int | str]], client: Firm = client) -> dict[str, str]:
            registers = {
                k: _register([ROW[x] if isinstance(x, int) else x for x in v]) for k, v in held.items()
            }
            return put_documents(harness, client, registers)

        def match(client: Firm = client) -> dict[str, Any]:
            return reconciled(harness, client, "gstr2b_itc", ("2026-09-01", "2026-09-30"))

        put_documents(harness, client, {GSTR2B: document_bytes(DATASET, GSTR2B)})
        ids = upload(uploaded)
        task = match()
        assert task["outcome"] == "unknown", f"decided without a person: {task['summary']}"
        found = task["result"]["data"]["register_findings"]
        assert finding in {f["finding"] for f in found}
        for said in (task["summary"], *(f["suggested_fix"] for f in found)):
            says_how_to_withdraw(said)
        if corrected:
            ids |= upload(corrected)
            assert match()["outcome"] == "unknown", "the wrong register is still there"
        withdraw_ok(harness, client.manager, client.client_id, ids[wrong], "See the finding")
        left = {name: lines for name, lines in {**uploaded, **corrected}.items() if name != wrong}
        place = {int(x): _at(name, i)[0] for name, lines in left.items() for i, x in enumerate(lines, 2)}
        _assert_golden_match(match(), client.files, place)


def test_texts_of_a_match_that_is_made_say_how_to_withdraw(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4m. The register and a copy with the numbers in small letters: the golden figures, two
    findings of the match and two notes on the return, which whoever signs reads. Where one of these texts speaks of withdrawing
    a register, it says the three things about it. Source: "What is said of withdrawing a register" above."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    registers = {"first.csv": _register(SEPTEMBER), "small.csv": _register(_in_small_letters(*range(2, 9)))}
    others = {name: in_document(name) for name in (SALES_REGISTER, GSTR2B)}
    put_documents(harness, firm, registers | others)
    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    notes = get_return(harness, firm.preparer, return_id_of(task))["notes"]
    found = reconciled(harness, firm, "gstr2b_itc", ("2026-09-01", "2026-09-30"))["result"]["data"]
    texts = [f["suggested_fix"] for f in found["register_findings"]] + [note["message"] for note in notes]
    assert len(texts) == 4
    speaking = [text for text in texts if "withdraw" in text.lower()]
    assert len(speaking) >= 2, "each of the two on the number does"
    for text in speaking:
        says_how_to_withdraw(text)


@pytest.mark.parametrize("saved_again", [False, True], ids=["one-register", "saved-again"])
def test_document_booked_twice_in_one_register_stays_on_hold(harness: Harness, saved_again: bool) -> None:
    """Golden: in-reco-2026q2 README section 4f. SS/26-27/0451 (CGST 9,000.00 + SGST 9,000.00) is on
    lines 2 and 9 of one register. The books do carry it twice, so register ITC is 82,822.21 +
    18,000.00 = 1,00,822.21; GSTR-2B has it once, so eligible stays 62,600.00 and the second booking
    is on hold (38,222.21) as missing_in_gstr2b. Saving that register again changes nothing. Source:
    CGST Rules rule 36(4)(b)."""
    rows = [*SEPTEMBER, ROW[2]]
    registers = {"first.csv": _register(rows)}
    if saved_again:
        registers["again.csv"] = _register(rows, "\r\n")
    task, files = _run_registers(harness, registers)
    assert task["outcome"] == "ok", task["summary"]
    assert totals(task) == {
        "register_itc": _heads("59422.21", "20700.00", "20700.00", "100822.21"),
        "gstr2b_itc": GOLDEN_TOTALS["gstr2b_itc"],
        "eligible_itc": GOLDEN_TOTALS["eligible_itc"],
        "itc_on_hold": _heads("13022.21", "12600.00", "12600.00", "38222.21"),
    }
    assert _entries(task, "matched", files) == _golden_at("matched", {n: _at("first.csv", n)[0] for n in ROW})
    held = [m for m in require_list(result_data(task), "mismatches", task) if m["amount"] == "18000.00"]
    assert [(m["category"], [lineage_ref(r, files) for r in m["lineage"]]) for m in held] == [
        ("missing_in_gstr2b", _at("first.csv", 9))
    ]
    assert _findings(task, files) == (_repeated("again.csv", *range(2, 10)) if saved_again else [])


def test_a_document_booked_in_several_lines_is_matched_by_their_sum(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 7a. MT-7781 is in the books in three lines, for goods at 5, 18 and 40 %: 55,000.00, 1,62,500.00 and
    32,500.00, with IGST 2,750.00, 29,250.00 and 13,000.00. Together they are the 2,50,000.00 and 45,000.00 of GSTR-2B: the golden match,
    eligible 62,600.00 (it was 17,600.00). The same with all seven documents in three lines, the credit note too
    (purchase_register_2026-09_by_rate.csv). Each document is one entry with its lines cited, and the summary is that of the register
    with one line for each. Sources: tests/scenarios/in/test_document_in_several_lines_in.py rules 2, 4 and 5; CGST Rules rule 36(4)(b)."""
    by_rate = document_bytes(DATASET, "purchase_register_2026-09_by_rate.csv").decode().splitlines()[1:]
    firm = seed_firm(harness, DATASET, PEOPLE_IN)
    summaries = []
    for count, several in enumerate(([], [3], list(ROW))):
        rows: list[str] = []
        place: dict[str, list[dict[str, str]]] = {}
        for i, (n, row) in enumerate(ROW.items()):
            held = by_rate[3 * i : 3 * i + 3] if n in several else [row]
            place[f"line:{n}"] = _at("books.csv", *range(len(rows) + 2, len(rows) + len(held) + 2))
            rows += held
        harness.seed_client(firm.tenant_id, f"in-reco-lines-{count}", "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        client = replace(firm, client_id=f"in-reco-lines-{count}", files={})
        uploads = {"books.csv": _register(rows), GSTR2B: document_bytes(DATASET, GSTR2B)}
        put_documents(harness, client, uploads)
        task = reconciled(harness, client, "gstr2b_itc", ("2026-09-01", "2026-09-30"))
        assert totals(task) == GOLDEN_TOTALS, f"with lines {several} in three"
        assert task["outcome"] == "ok", task["summary"]
        for key in ("matched", "mismatches"):
            want = []
            for m in EXPECTED[key]:
                refs = [place[r["locator"]] if r["file"] == REGISTER else [r] for r in m["lineage"]]
                want.append(expected_entry({**m, "lineage": [ref for x in refs for ref in x]}, KEYS))
            assert _entries(task, key, client.files) == as_sorted(want), key
        assert _findings(task, client.files) == []
        summaries.append(task["summary"])
    assert len(set(summaries)) == 1, summaries


def test_register_rows_outside_the_period_are_not_compared(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4g. The second register covers the quarter: an August
    invoice at other amounts than on the first register, an August invoice the first one has alone,
    September as before and an October invoice. September is the same on both: golden match and
    totals, and only September's rows are reported."""
    august = f"{STEEL},Invoice,SS/26-27/0398,11-08-2026,29,5000.00,0.00,450.00,450.00,0.00,5900.00"
    only_first = f"{STEEL},Invoice,SS/26-27/0402,14-08-2026,29,1000.00,0.00,90.00,90.00,0.00,1180.00"
    october = f"{STEEL},Invoice,SS/26-27/0512,03-10-2026,29,2000.00,0.00,180.00,180.00,0.00,2360.00"
    corrected = august.replace(
        "5000.00,0.00,450.00,450.00,0.00,5900.00", "6000.00,0.00,540.00,540.00,0.00,7080.00"
    )
    registers = {
        "first.csv": _register([*SEPTEMBER, august, only_first]),
        "quarter.csv": _register([corrected, *SEPTEMBER, october]),
    }
    task, files = _run_registers(harness, registers)
    _assert_golden_match(task, files)
    assert _findings(task, files) == _repeated("quarter.csv", *range(3, 10))


def _statement(rtnprd: str, date: str, taxable: str, tax: str) -> bytes:
    """The golden GSTR-2B cut down to one invoice, SS/0001 of ZZZ Steel Traders."""
    body = json.loads(document_bytes(DATASET, GSTR2B), parse_float=str, parse_int=str)
    supplier = body["data"]["docdata"]["b2b"][0]
    invoice = {**supplier["inv"][0], "inum": "SS/0001", "dt": date}
    invoice |= {
        "txval": "@taxable",
        "igst": "@zero",
        "cgst": "@tax",
        "sgst": "@tax",
        "cess": "@zero",
        "val": "@zero",
    }
    body["data"] |= {"rtnprd": rtnprd, "docdata": {"b2b": [{**supplier, "inv": [invoice]}]}}
    text = json.dumps(body)
    for name, value in {"@taxable": taxable, "@tax": tax, "@zero": "0"}.items():
        text = text.replace(f'"{name}"', value)
    return text.encode()


def test_same_number_in_two_financial_years_is_two_documents(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 4h. ZZZ Steel Traders restarts its series on 1 April, so
    SS/0001 of 31 March 2026 (CGST 90.00 + SGST 90.00) and SS/0001 of 1 April 2026 (CGST 180.00 + SGST
    180.00), each on its own month's register, are two invoices: both matched, eligible ITC 540.00,
    nothing to report. Source: CGST Rules rule 46(b): the number is "unique for a financial year"."""
    march = f"{STEEL},Invoice,SS/0001,31-03-2026,29,1000.00,0.00,90.00,90.00,0.00,1180.00"
    april = f"{STEEL},Invoice,SS/0001,01-04-2026,29,2000.00,0.00,180.00,180.00,0.00,2360.00"
    task, files = _run_registers(
        harness,
        {"march.csv": _register([march]), "april.csv": _register([april])},
        {
            "2b-march.json": _statement("032026", "31-03-2026", "1000", "90"),
            "2b-april.json": _statement("042026", "01-04-2026", "2000", "180"),
        },
        ("2026-03-01", "2026-04-30"),
    )
    assert task["outcome"] == "ok", task["summary"]
    assert [m["amount"] for m in _entries(task, "matched", files)] == ["180.00", "360.00"]
    assert totals(task)["eligible_itc"] == _heads("0.00", "270.00", "270.00", "540.00")
    assert totals(task)["register_itc"] == totals(task)["eligible_itc"]
    assert _findings(task, files) == []
