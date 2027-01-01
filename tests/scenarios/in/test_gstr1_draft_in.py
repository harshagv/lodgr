"""The draft of a GSTR-1 for a client in India who files monthly, first pass: what is made from the sales registers.

Decided by the user on 2027-01-02. They were shown twelve rules in short (who gets a draft; the same sales as in the GSTR-3B; a table is
complete or empty; a wrong GSTIN is never taken for a consumer; the rate is read from the tax; large sales to consumers in other States;
State and tax have to fit; invoice numbers; credit and debit notes; nothing is typed in by hand; what the approver sees; the export), the
worked example, and seven points with their cost:

(1) "One unclear line empties its whole table, and Lodgr names the line."
(2) "Twelve-digit invoice numbers that begin with the invoice's year are accepted (about 1 in 8,000 real Aadhaar numbers would slip
    through)."
(3) "The ZIP for GSTN's Windows offline tool waits until somebody has imported the six example files on a Windows computer."
(4) "Extra columns (rate, reverse charge, HSN, unit, quantity, "29-Karnataka") come later, once the new form is official."
(5) "Identity numbers used as invoice numbers are also hidden in the details of a task."
(6) "From the April 2027 return on there is no GSTR-1 or GSTR-3B draft until the new forms are in the rules."
(7) "The limit is 200 sales registers for a period in place of 60 (two shops with one file a day have 62 in a month of 31 days)."

Asked "Accept the twelve GSTR-1 rules and the seven points, with 200 registers as the limit?", they answered: "Yes, accept all". What is
written below in more detail than that is Team 1's.

Golden: in-gstr1-2026-09 (README: every line of the register, where it goes, and all sums worked out).
Rules: packs/in/gst/gstr1_tables/, each with its official source. Also read, on 2027-01-01:
- CGST Rules as of 1 January 2022, rule 46(b) and 53(1A)(c) (a number has at most sixteen characters, which are letters, digits,
  hyphen and slash, and is unique for a financial year), 46(d), 59(2) and 59(4):
  https://cbic-gst.gov.in/pdf/01012022-CGST-Rules-2017-amended_Part-A.pdf; CGST Act s.34 and s.37:
  https://cbic-gst.gov.in/pdf/CGST-Act-2017-amended-01012022.pdf; IGST Act s.7, s.8 and s.16
- GSTN, FAQs on GSTR-1 (a month without sales needs a return too: 4, 46): https://tutorial.gst.gov.in/userguide/returns/GSTR_1.htm
- GSTN, numbers in upper and lower case are one: https://www.gst.gov.in/newsandupdates/read/592
- GSTN, from the period July 2025 the portal fills Table 3.1 of the GSTR-3B from the GSTR-1, and nobody can change it there:
  https://services.gst.gov.in/services/advisoryandreleases/read/606
- State codes, page 4: https://tutorial.gst.gov.in/downloads/news/final_approved_monthly_gst_data_for_website_feb_2026_01032026.pdf
- CLAUDE.md non-negotiables 3 to 5

Dry run, approval and export are in test_gstr1_sign_off_in.py.

The rules (Team 1, 2027-01-01)
==============================

**What they guard against.** A sale in the wrong table, under the wrong customer or at the wrong rate. The customer then loses the
credit, and the GSTR-3B is wrong too, as the portal fills it from the GSTR-1. So **a table is complete or it is not there**: if the
register does not show where a line belongs, the tables it may belong to have no rows and no totals, and the line is named.

1. **Who gets a draft.** ``return.draft_requested`` for the form ``GSTR-1`` and one whole calendar month, of a client whose profile has
   ``gst_scheme: monthly``.
   - Another scheme (``qrmp``), or a period that is not one calendar month: outcome ``not_implemented``, and no return. The summary says
     that only the month of a monthly filer is drafted, and that the firm enters a quarterly GSTR-1, or the invoices of its first two
     months (IFF), on the portal.
   - No ``gst_scheme`` on record: every figure is unknown, ``missing`` is ``profile.gst_scheme``. No GSTIN of the client on record (its
     first two digits are the client's State): the same with ``client.registration_id``.
   - No register has a line in the month: every figure is unknown, ``missing`` is ``document.sales_register``. The summary says that a
     month without sales needs a GSTR-1 as well (a nil return), which the firm files on the portal: Lodgr cannot tell such a month from a
     register that has not come yet.
   - No version of one of the eight rules for the period: every figure is unknown, ``missing`` has ``rule.<id>`` for each that has none. That
     is so before April 2026 and from April 2027 on (test_forms_from_april_2027_in.py, which also has what the summary says then).
2. **The lines are those of Table 3.1 of the GSTR-3B**, found by the same rules (tests/scenarios/in/test_sales_registers_in.py): of all
   sales registers that are not withdrawn, put together, the lines dated in the month. Where a register cannot be read, registers do not
   fit, or there are more than 200 of them, every figure is unknown, with the same entries in ``missing``. ``register_findings`` of the
   task and the notes about registers are the same too; they are about all 34 figures here, and no text speaks of Table 3.1. What else is
   the same is in item 11. How a number is written differently is in the task's finding and in no note. One that is a PAN or another
   identity number is masked there, as in the details of every task (tests/canaries/test_task_details.py).
   A line whose five amounts are all 0.00 is in no row and is not looked at any further (a note says so, item 9). The customer's name and
   the Total are not read.
3. **Content.** ``content`` is as for every return, with one key more: ``rows``. Only a GSTR-1 has it. Every other form keeps exactly the
   keys it had, and so its versions.

   ``figures`` are the totals of the tables, in this order; there are 34, whatever the register has. Nothing is rounded: ``amount``,
   ``computed_amount`` and ``exact_amount`` are the same.

   | table | fields | rules cited (``in.gst.gstr1.``) |
   |---|---|---|
   | 4A | ``4A.`` + taxable_value, integrated_tax, central_tax, state_ut_tax, cess | rates, table_4a |
   | 5, 6A, 6B | ``5.``, ``6A.``, ``6B.`` + taxable_value, integrated_tax, cess | rates, and the table's |
   | 7A | ``7A.`` + taxable_value, central_tax, state_ut_tax, cess | rates, table_7 |
   | 7B | ``7B.`` + taxable_value, integrated_tax, cess | rates, table_5 (the limit), table_7 |
   | 8 | ``8.nil_rated``, ``8.exempted``, ``8.non_gst`` | table_8 |
   | 9B | ``9B.credit_notes.``, ``9B.debit_notes.`` + the five of 4A; nothing is netted | rates, table_9b |

   ``not_prepared`` has the other tables of the form, each as ``<table>: <reason>``, never with a figure: 4B, 6C, 9A, 9C, 10, 11, 12, 13,
   14, 14A, 15, 15A. (4C, 5B, 10A(1) and 10B(1) are no longer in the form.)

   ``rows``, each with exactly these keys:

   | key | 4A | 5 | 6A | 6B | 7A, 7B | 8A to 8D | 9B |
   |---|---|---|---|---|---|---|---|
   | ``table`` | ``4A`` | ``5`` | ``6A`` | ``6B`` | ``7A``, ``7B`` | ``8A`` .. ``8D`` | ``9B`` |
   | ``customer_gstin`` | yes | null | null | yes | null | null | yes, or null |
   | ``document_type``, ``document_number``, ``document_date`` (ISO), ``document_value`` | yes | yes | yes | yes | null | null | yes |
   | ``place_of_supply`` (two digits) | yes | yes | null | yes | yes | null | yes, or null |
   | ``supply_type`` | as the register has it: every row is of one |||||||
   | ``rate`` (``"18.00"``, ``"0.25"``) | yes | yes | null without IGST | null without IGST | yes | null | null if zero rated without IGST |
   | the five amounts, as in 4A | the sums of the row's lines; what a table does not have is ``0.00`` |||||||
   | ``lineage`` | every register line of the row, once: ``{"document_id", "locator": "line:<n>"}`` |||||||

   One row stands for a document and a rate; in 7 for a State and a rate; in 8 for a kind of customer and a supply type: 8A inter-State to
   registered, 8B intra-State to registered, 8C inter-State to other, 8D intra-State to other customers.
   Rows stand in the order of the tables above; within one by date, number without regard to case, type and rate, in 7 by State and rate,
   in 8 as its three figures. No row has the name of a customer.
   The ``lineage`` of a total has each register its rows come from, once and as a whole (``{"document_id", "locator": "file"}``), and is
   empty for a table without rows. The lines are in the rows. So a return grows with its register and no faster.
4. **Where a line goes.** *Registered* is a customer whose GSTIN is one (item 4a of test_sales_registers_in.py) and not the client's own. A
   *consumer* is one whose cell is empty or ``URP``, in capitals or not. *At home* means that the place of supply is the client's State.

   | document | supply type | registered | consumer |
   |---|---|---|---|
   | Invoice | Taxable | 4A | at home 7A; elsewhere 5 if the invoice value is above the limit, else 7B |
   | Invoice | Zero Rated | 6B (SEZ) | 6A (export) |
   | Invoice | Nil Rated, Exempted, Non-GST | 8 | 8 |
   | Credit Note, Debit Note | Taxable | 9B | open, see item 8 |
   | Credit Note, Debit Note | Zero Rated | 9B | 9B |
   | Credit Note, Debit Note | Nil Rated, Exempted, Non-GST | open, see item 8 | open, see item 8 |

   The limit is that of the rule ``table_5``: 1,00,000.00 exactly is not above it.
5. **A document** is all lines of the month with one type, one number (without regard to case), one customer, one date and one place of
   supply. A line without a number is a document by itself. ``document_value`` is the sum of the taxable values and all taxes of its lines,
   whatever their supply type: that is the invoice value. The printed invoice may differ from it by what it was rounded off.

   *Open, for a CA:* whether the rounded total counts at the limit of Table 5. An invoice of 1,00,000.30 that is printed as 1,00,000.00 would
   then be in 7B. Until somebody answers, the exact sum counts, and it is in Table 5.
6. **The tax and the rate.** A Taxable line has CGST and SGST and no IGST at home, and IGST but neither CGST nor SGST elsewhere. A Zero
   Rated line has IGST or no tax at all, and the Zero Rated lines of one document are alike in that. Any other line has no tax. Cess may
   stand beside a tax and is taken over as it is.

   The rate is one of the rule ``rates``. In each tax head of the line (IGST: the whole rate, CGST and SGST: half of it each) the tax at
   a rate is worked out exactly, and the line is off by the largest difference of its heads.
   a. If just one rate is off by less than 0.01, it is that one.
   b. If none is: the nearest, if it is off by 1.00 at most and every other one by ten times as much or more. A note names the line (item 9).
   c. Otherwise the line has no rate. That is so for a day's sales at two rates in one line, unless they come to just what one rate gives:
      nobody can see that.
7. **What is wrong with a line.** Everything that can be told is named at once, whatever else is wrong with the line.

   | ``missing`` | the line |
   |---|---|
   | ``line.customer_gstin`` | its customer is neither registered nor a consumer: any other text, a wrong check character, the client's own GSTIN |
   | ``line.place_of_supply`` | its place is no State code: 01 to 24, 26, 27, 29 to 38, 97, or one digit for the first nine. Not asked of Zero Rated lines without a GSTIN |
   | ``line.tax`` | its taxes are not those of item 6: a tax head that does not fit the place (if the place is known), none at all on a Taxable line, IGST beside CGST, one of CGST and SGST without the other, a tax on a line that has none |
   | ``line.rate`` | it has the right taxes but no rate |
   | ``line.document_number`` | it needs a number of its own and has none. Needed in 4A, 5, 6A, 6B and 9B, and if only the customer is unclear |
   | ``line.note`` | it is a note that is open (item 8) |

   *A number of its own* has 1 to 16 characters: letters A to Z in any case, digits, ``-`` and ``/``, at least one of them a letter or a
   digit. It has no PAN, Aadhaar number or bank account number in it, as app/masking.py finds them (a nine-digit number is not refused
   because it could be an Australian tax file number), but for twelve digits with the year, below. And no other line of the month has the
   same type and number, but another customer, another date, another place, or is Zero Rated where this one is not; what is unclear or not
   asked is not compared.

   *Twelve digits with the year* (point 2 of the user's decision; what it means exactly is Team 1's). One number in ten of twelve digits
   has the check digit of an Aadhaar number. A firm with thirty invoices a month that are numbered 202609010001 and so on would have a
   Table 4A in one month of 24, and it cannot number them again once they are sent. So a number is its own, whatever its check digit, if it
   is twelve digits and nothing else, and the first four are the calendar year of its own date, or the year in which the financial year of
   that date began: on 5 January 2027 both 2027 and 2026, and from 1 April to 31 December only the year itself. Its own date is the Document
   Date of the line, for a note too, not the date of the invoice that the note is for. The price: about one in 8,000 Aadhaar numbers
   begins with the year, and is taken over if somebody uses it as a number; from January to March it is two in 8,000. Whatever else has an
   Aadhaar number in it stays refused: twelve digits that begin with any other year; 2026-0901-0007; 20260901-0007; INV/202609010007.

   *The year in which the financial year began* was proposed by Team 1 and accepted by the user on 2027-01-02. They had accepted "the invoice's year", and
   that is the calendar year. With it alone, a firm that puts 2026 before its numbers until March 2027 would have about one in ten of them
   refused from January on, and so no Table 4A in most of these months.

   An entry is ``line.<what>:<document_id>:<lines>``, one for each of these and register, with the numbers of the lines in the file (the
   header is 1), rising, with commas between them. No cell is ever quoted, neither there nor in a summary, a note or a log.

   Such a line leaves these tables unknown, without a row; all others stay:

   | the line | tables |
   |---|---|
   | invoice, Taxable | registered: 4A. Consumer: its own of 5, 7A and 7B; all three if the place or the tax is what is wrong. Customer unclear: 4A, 5, 7A, 7B |
   | invoice, Zero Rated | its own of 6A and 6B; both if the customer is unclear |
   | Nil Rated, Exempted or Non-GST, invoice or note | 8 |
   | note, Taxable | registered: 9B. Consumer, or customer unclear: 7A, 7B, 9B |
   | note, Zero Rated | 9B |

   The summary says for each kind how many lines there are, what is wrong, and that the register has to be corrected and uploaded again. A
   return with an unknown figure is not sent for review, as always. **Every text that tells to upload a register again**, here, in a note
   or in an answer, also says how the old one is withdrawn, as item 12 of test_sales_registers_in.py has it.
8. **Credit and debit notes** to registered customers, and all zero rated ones, are listed in 9B with the date of the note. The GSTR-3B has
   no figure for a month with notes until a CA has answered ISS-0038; a GSTR-1 asks for the list and not for that answer.

   *Open, for a CA:* whether a note to a consumer is taken off Table 7 or listed in 9B. That depends on its invoice, which the register does
   not name. Until somebody answers, the note is in no table, its line is named, and 7A, 7B and 9B have no figures: a shop that takes goods
   back from consumers has no complete GSTR-1. Open in the same way is a note for a supply without tax, as the form does not say
   whether Table 8 is net of it: its line is named, and 8 has no figures.
9. **Notes** of the draft (tests/m3_support.py item 6), in this order. First ``repeated_documents`` and ``number_written_differently``, about
   the registers (item 2). The others are only there if they have something to say. Each says how many lines it is about, and what to
   do. ``fields`` are the figures of the tables that the lines are in; for the last one all 34.

   | code | says | ``lineage`` |
   |---|---|---|
   | ``tax_rounded`` | the tax of these lines is up to a rupee off what their rate gives (item 6b); the portal works the tax out from the rate | the lines |
   | ``taken_as_one_invoice`` | each of these documents is in Table 5 as one invoice: if it is the sum of several sales, each belongs there by itself or into Table 7 | the lines |
   | ``details_to_add`` | what the form asks for and the register does not have: the rate of a zero rated sale without tax; for an export also port code and shipping bill | the lines of 6A, 6B and the zero rated ones of 9B |
   | ``lines_without_amounts`` | lines with 0.00 in all five amounts are in no table. A cancelled invoice belongs into Table 13 | the lines |

   No note is about lines of other months: ``made_from`` has them for each register (item 11), and a register that is kept from April on has
   some in every return. (Team 1, 2027-01-02. The first rules had such a note, when there was no ``made_from`` yet.)
10. **The same as the GSTR-3B**, to the paisa, if both are drafted from the same files. 3.1(a) is 4A + 5 + 7A + 7B, 3.1(b) is 6A + 6B, 3.1(c)
    is nil rated and exempted of 8, 3.1(e) is non-GST of 8. (With 9B as soon as ISS-0038 is decided.)
11. **What a GSTR-1 says of the client's files** is what the GSTR-3B of the month says of its sales registers. Every table is made from these,
    so a red flag stands once, on ``4A.taxable_value``, known or not. The rules are in the files named here:

    | of a GSTR-3B | a GSTR-1 |
    |---|---|
    | ``document_not_read`` (tests/scenarios/test_documents_not_read.py) | has it, but not for a purchase register or a GSTR-2B: it never reads these |
    | ``documents_do_not_fit`` (test_documents_that_do_not_fit_in.py) | has it, with the sales registers that ``missing`` names |
    | ``total_is_not_the_sum`` (test_register_totals_in.py) | has it, with the lines of the sales registers |
    | ``dates_look_wrong`` (test_register_dates_in.py) | has it, with the lines of the sales registers |
    | more than 200 sales registers (test_sales_registers_in.py item 13) | has no figure, ``missing`` is ``limit.sales_registers``, and the summary says how many there are and what to do |
    | ``made_from`` (test_made_from_in.py) | has the key ``sales_register``, as the GSTR-3B has it, and no other; also while an unclear line leaves tables empty |
    | ``later_documents`` (tests/scenarios/test_documents_after_the_draft.py) | lists sales registers and files of no known kind, no purchase register and no GSTR-2B |
    | ``drafted_without_figure`` (tests/scenarios/test_drafted_without_figure.py) | never has it: nobody enters a figure here, so an empty table stops the return as long as it is empty, and ``missing`` says why |

    Registers that may be one, and columns in any order, are the same for both. Nothing about purchases is in a GSTR-1. A red flag about sales
    registers that Table 3.1 gets later stands there in the same way.

**Not covered** (each would need more columns, or more than the register of the month): reverse charge (a Taxable line without tax is
named, item 7); deemed exports and sales through an e-commerce operator, which look like any other sale; amendments; a number that was
used before in the same financial year; a line whose taxes come to one rate by chance though its sales are at two, and one so small that
its tax is 0.00 (it is named, item 7); tobacco taxed on its retail price, and other rates that the rule leaves out; customers with a UIN
(embassies, bodies of the UN), whose lines are named as if the GSTIN was wrong. Nor is it said here how much all files of a client may
hold together (ISS-0161). Twelve digits that begin with both years of a financial year in two digits each, such as 262700000123, are not
taken for a number with the year: where the check digit fits, as in the next one, 262700000124, they are still refused.
"""

from __future__ import annotations

import json
from itertools import permutations
from typing import Any

from tests.acceptance_support import Harness, golden
from tests.gstr1_support import (
    ALL_FIELDS,
    FIELDS,
    FIRM,
    FIRM_2,
    FIRM_33,
    MONTHLY,
    NOT_PREPARED,
    OWN,
    REGISTER,
    SEPTEMBER,
    SEZ,
    WITH_NOTES,
    Drafted,
    Filers,
    golden_draft,
    golden_register,
    register,
    row,
    sale,
    same_as_gstr3b,
    sentence,
    totals,
)
from tests.m3_support import (
    figures,
    finish,
    flagged_fields,
    lineage_name,
    request_draft,
    says_how_to_withdraw,
    unknown_fields,
    withdraw_ok,
    withdrawn_ids,
)

FIRST_DAY = "2026-04-01"  # of every rule
CONSUMERS = ["5", "7A", "7B"]  # the tables of consumers, as a faulty line leaves them
# A sale that is right, in a table that no case is about: what is next to a faulty line stays.
GOOD = {"8": sale("", "", "100.00", supply="Nil Rated"), "4A": sale(FIRM, "OK/1", "100.00", half="9.00")}


def faults(**lines: str) -> list[str]:
    """``missing`` for one register with these lines, as :meth:`Drafted.named` gives it."""
    return sorted(f"line.{what}:{REGISTER}:{numbers}" for what, numbers in lines.items())


# -- The golden register ---------------------------------------------------------------------------


def check_golden(got: Drafted, name: str) -> None:
    """The draft is the golden one in all it says: totals, rows, rules, lineage and what is not prepared."""
    expected, content = golden_draft(name), got.ret["content"]
    assert set(content) == {
        "form",
        "jurisdiction",
        "client_id",
        "registration_id",
        "period",
        "currency",
        "pack_version",
        "figures",
        "not_prepared",
        "rows",
    }
    assert (content["form"], content["jurisdiction"], content["currency"]) == ("GSTR-1", "in", "INR")
    assert (content["registration_id"], content["period"]) == (
        expected["registration_id"],
        expected["period"],
    )
    assert got.rows == [
        {**r, "lineage": [f"{expected['register']}:{x.removeprefix('line:')}" for x in r["lineage"]]}
        for r in expected["rows"]
    ]
    found = []
    for figure in content["figures"]:
        assert figure["label"] and figure["status"] == "computed" and figure["flags"] == [], figure["field"]
        assert figure["amount"] == figure["computed_amount"] == figure["exact_amount"], figure["field"]
        assert all(rule["effective_from"] == FIRST_DAY for rule in figure["rules"]), figure["rules"]
        cited = [lineage_name(ref, got.firm.files) for ref in figure["lineage"]]
        assert all(ref["locator"] == "file" for ref in cited), cited
        found.append(
            {
                "field": figure["field"],
                "amount": figure["amount"],
                "rules": sorted(rule["id"] for rule in figure["rules"]),
                "lineage": [ref["file"] for ref in cited],
            }
        )
    assert found == expected["figures"]
    assert [f["field"] for f in found] == ALL_FIELDS
    assert (
        [entry.split(": ")[0] for entry in content["not_prepared"]]
        == expected["not_prepared"]
        == NOT_PREPARED
    )
    assert all(len(entry.split(": ", 1)[1]) > 5 for entry in content["not_prepared"]), "each with its reason"
    assert (got.task["outcome"], got.ret["missing"]) == ("ok", [])


def test_the_golden_register_fills_every_table(harness: Harness) -> None:
    """Golden: in-gstr1-2026-09, without notes. Items 3 to 6: every total and every row, with the lines behind it, in the
    order of the form; 34 figures, whatever is in them; each citing the rules of its table."""
    got = Filers(harness).draft({REGISTER: golden_register(REGISTER)})
    check_golden(got, "gstr1_draft.json")
    assert totals(got.rows) == got.amounts
    assert "34" in got.summary and "GSTR-1" in got.summary


def test_credit_and_debit_notes_are_listed(harness: Harness) -> None:
    """Golden: in-gstr1-2026-09 with notes. Item 8: notes to registered customers are listed in 9B, credit and debit notes
    each with their own total and nothing netted; all other tables stay as they are, and a note of October is not there."""
    got = Filers(harness).draft({WITH_NOTES: golden_register(WITH_NOTES)})
    check_golden(got, "gstr1_draft_notes.json")
    assert of_other_months(got) == {WITH_NOTES: {"lines": 3, "taxable_value": "69000.00"}}


def test_the_order_of_the_lines_changes_nothing(harness: Harness) -> None:
    """Golden: in-gstr1-2026-09 with notes. Item 3: the same rows in the same order, and the same totals, from a register
    with its lines the other way round, in lower case where case says nothing, and with its columns in another order."""
    filers = Filers(harness)
    lines = golden_register(WITH_NOTES).decode().splitlines()
    head, *sales = lines
    turned = "\n".join([head, *reversed(sales), ""]).encode()
    cells = [line.split(",") for line in lines]
    moved = "\n".join([*(",".join([*c[5:], *c[:5]]) for c in cells), ""]).encode()
    small = golden_register(WITH_NOTES).replace(FIRM_33.encode(), FIRM_33.lower().encode())
    expected = [
        {k: v for k, v in r.items() if k != "lineage"} for r in golden_draft("gstr1_draft_notes.json")["rows"]
    ]
    for content in (turned, moved, small):
        rows = filers.draft({REGISTER: content}).rows
        assert [{k: v for k, v in r.items() if k != "lineage"} for r in rows] == expected


# -- Where a line goes (items 4 and 5) -------------------------------------------------------------


def test_who_the_customer_is(harness: Harness) -> None:
    """Items 4 and 7. A GSTIN with a right check character makes a row of 4A, in capitals. An empty cell or URP is a
    consumer. Everything else is neither: a wrong check character, the client's own GSTIN, fifteen zeros, what a program
    writes for "none". In a GSTR-1 such a line must not pass for a sale to a consumer: the customer would lose the credit.

    Source: CGST Rules, rule 46(d) (the GSTIN of a registered recipient) and rule 59(4); ISS-0105 item 4a."""
    filers = Filers(harness)
    got = filers.lines(
        sale(FIRM.lower(), "A/1", "100.00", half="9.00"),
        sale("", "", "200.00", half="18.00"),
        sale(" urp ", "", "300.00", half="27.00"),
        sale("URP", "A/2", "400.00", half="36.00"),
    )
    assert got.ret["missing"] == []
    assert got.rows == [
        row(
            "4A",
            [2],
            customer_gstin=FIRM,
            document_type="Invoice",
            document_number="A/1",
            document_date="2026-09-05",
            document_value="118.00",
            place_of_supply="29",
            rate="18.00",
            taxable_value="100.00",
            central_tax="9.00",
            state_ut_tax="9.00",
        ),
        row(
            "7A",
            [3, 4, 5],
            place_of_supply="29",
            rate="18.00",
            taxable_value="900.00",
            central_tax="81.00",
            state_ut_tax="81.00",
        ),
    ]
    wrong = {}
    for text in (
        FIRM[:-1] + "M",
        OWN,
        OWN.lower(),
        "0" * 15,
        "NOTREGISTERED00",
        "NA",
        "-",
        FIRM[:-1],
        "0717UNO00211UN0",
    ):
        got = filers.lines(sale(text, "A/1", "100.00", half="9.00"), GOOD["8"])
        said = (got.named(), got.empty_tables(), got.amounts["8.nil_rated"])
        if said != (faults(customer_gstin="2"), ["4A", *CONSUMERS], "100.00"):
            wrong[text] = said
        assert sentence(got.summary, r"\b1\b", "GSTIN") and (len(text) < 3 or text not in got.summary)
    assert wrong == {}


def test_the_limit_of_table_5(harness: Harness) -> None:
    """Items 4 and 5. The invoice value decides between 5 and 7B: taxable value and all taxes of all lines of the document,
    also a cess and a nil rated line on it. 1,00,000.00 is not above the limit, one paisa more is. Sales at home are never
    in Table 5, however large. Lines without a number are never added up, nor lines of two days or two States. (That the paisa
    counts, though the printed invoice may be rounded off, holds until a CA has answered: item 5.)

    Source: CGST Rules, rule 59(4)(a)(ii) and (b)(iii) as changed by Notification 12/2024-Central Tax."""
    filers = Filers(harness)

    def far(number: str, value: str, tax: str, **more: str) -> str:
        return sale("", number, value, igst=tax, place=more.pop("place", "32"), **more)

    cases: dict[str, tuple[list[str], dict[str, list[int]]]] = {
        "exactly the limit": ([far("B/1", "95238.10", "4761.90")], {"7B": [2]}),
        "a paisa more": ([far("B/1", "95238.11", "4761.90")], {"5": [2]}),
        "two lines of one rate": (
            [far("B/1", "50000.00", "9000.00"), far("b/1", "40000.00", "7200.00")],
            {"5": [2, 3]},
        ),
        "a cess counts": ([far("B/1", "80000.00", "14400.00", cess="5600.01")], {"5": [2]}),
        "a nil rated line counts": (
            [far("B/1", "80000.00", "14400.00"), far("B/1", "5600.01", "0.00", supply="Nil Rated")],
            {"5": [2], "8C": [3]},
        ),
        "no number": ([far("", "50000.00", "9000.00"), far("", "50000.00", "9000.00")], {"7B": [2, 3]}),
        "two days": (
            [far("CASH", "60000.00", "10800.00"), far("CASH", "60000.00", "10800.00", day="06-09-2026")],
            {"7B": [2, 3]},
        ),
        "at home": ([sale("", "B/1", "900000.00", half="81000.00")], {"7A": [2]}),
    }
    wrong = {}
    for name, (lines, expected) in cases.items():
        got = filers.lines(*lines)
        found: dict[str, list[int]] = {}
        for r in got.rows:
            found.setdefault(r["table"], []).extend(int(x.split(":")[1]) for x in r["lineage"])
        if (found, got.ret["missing"]) != (expected, []):
            wrong[name] = (found, got.ret["missing"])
    assert wrong == {}
    got = filers.lines(far("B/1", "60000.00", "10800.00"), far("B/1", "60000.00", "10800.00", place="33"))
    assert [(r["table"], r["place_of_supply"], r["taxable_value"]) for r in got.rows] == [
        ("7B", "32", "60000.00"),
        ("7B", "33", "60000.00"),
    ]


def test_an_invoice_with_several_lines(harness: Harness) -> None:
    """Item 5. An invoice has one row for each of its rates; lines at one rate are added up. Each of its rows shows the
    value of the whole invoice, also of a line that is in another table. Upper and lower case make no second invoice, and an
    invoice, a credit note and a debit note may have the same number."""
    got = Filers(harness).lines(
        sale(FIRM_33, "C/7", "1000.00", igst="180.00", place="33"),
        sale(FIRM_33, "C/7", "2000.00", igst="100.00", place="33"),
        sale(FIRM_33, "c/7", "500.00", igst="90.00", place="33"),
        sale(FIRM_33, "C/7", "70.00", place="33", supply="Exempted"),
        sale(FIRM_33, "C/7", "10.00", igst="1.80", place="33", kind="Debit Note"),
        sale(FIRM_33, "C/7", "20.00", igst="3.60", place="33", kind="Credit Note"),
    )
    assert got.ret["missing"] == []
    invoice = {
        "customer_gstin": FIRM_33,
        "document_type": "Invoice",
        "document_number": "C/7",
        "document_date": "2026-09-05",
    }
    there = {"document_value": "3940.00", "place_of_supply": "33"}
    assert got.rows == [
        row("4A", [3], **invoice, **there, rate="5.00", taxable_value="2000.00", integrated_tax="100.00"),
        row("4A", [2, 4], **invoice, **there, rate="18.00", taxable_value="1500.00", integrated_tax="270.00"),
        row("8A", [5], supply_type="Exempted", taxable_value="70.00"),
        row(
            "9B",
            [7],
            **(invoice | {"document_type": "Credit Note"}),
            **(there | {"document_value": "23.60"}),
            rate="18.00",
            taxable_value="20.00",
            integrated_tax="3.60",
        ),
        row(
            "9B",
            [6],
            **(invoice | {"document_type": "Debit Note"}),
            **(there | {"document_value": "11.80"}),
            rate="18.00",
            taxable_value="10.00",
            integrated_tax="1.80",
        ),
    ]


def test_sales_without_tax_in_table_8(harness: Harness) -> None:
    """Item 3: Table 8 has a row for each kind of customer and supply type. The place decides between inter-State and
    intra-State; one digit is the State with a zero before it.

    Source: FORM GSTR-1, Table 8 (Notification 26/2022-Central Tax), rows 8A to 8D."""
    got = Filers(harness).lines(
        sale(FIRM_33, "D/1", "1.00", place="33", supply="Nil Rated"),
        sale(FIRM, "D/2", "2.00", supply="Exempted"),
        sale("", "", "4.00", place="7", supply="Non-GST"),
        sale("", "", "8.00", place="07", supply="Nil Rated"),
        sale("", "", "16.00", supply="Nil Rated"),
        sale(FIRM, "D/3", "32.00", supply="Nil Rated"),
        sale("", "", "64.00", supply="Nil Rated"),
    )
    assert got.ret["missing"] == []
    assert got.rows == [
        row("8A", [2], supply_type="Nil Rated", taxable_value="1.00"),
        row("8B", [7], supply_type="Nil Rated", taxable_value="32.00"),
        row("8B", [3], supply_type="Exempted", taxable_value="2.00"),
        row("8C", [5], supply_type="Nil Rated", taxable_value="8.00"),
        row("8C", [4], supply_type="Non-GST", taxable_value="4.00"),
        row("8D", [6, 8], supply_type="Nil Rated", taxable_value="80.00"),
    ]
    assert {f: got.amounts[f] for f in FIELDS["8"]} == {
        "8.nil_rated": "121.00",
        "8.exempted": "2.00",
        "8.non_gst": "4.00",
    }


def test_zero_rated_sales(harness: Harness) -> None:
    """Items 4, 6 and 8. Zero rated with a GSTIN is a sale to a SEZ (6B), without one an export (6A). With IGST the row has
    its rate, without it none. Of an export the place is neither asked for nor taken over. Notes for both are listed in 9B.

    Source: IGST Act s.16(1) and (3); Notification 26/2022-Central Tax, instructions for Tables 6A, 6B and 9B."""
    zero = {"supply": "Zero Rated"}
    got = Filers(harness).lines(
        sale("", "E/1", "1000.00", igst="180.00", place="Port of Chennai", **zero),
        sale("URP", "E/2", "2000.00", place="", **zero),
        sale(SEZ, "E/3", "3000.00", igst="150.00", cess="30.00", **zero),
        sale(SEZ, "E/4", "4000.00", place="33", **zero),
        sale("", "E/5", "500.00", igst="90.00", place="96", kind="Credit Note", **zero),
        sale(SEZ, "E/6", "600.00", kind="Debit Note", **zero),
    )
    assert got.ret["missing"] == []
    day = {"document_date": "2026-09-05", "supply_type": "Zero Rated"}
    invoice = {"document_type": "Invoice", **day}
    assert got.rows == [
        row(
            "6A",
            [2],
            **invoice,
            document_number="E/1",
            document_value="1180.00",
            rate="18.00",
            taxable_value="1000.00",
            integrated_tax="180.00",
        ),
        row("6A", [3], **invoice, document_number="E/2", document_value="2000.00", taxable_value="2000.00"),
        row(
            "6B",
            [4],
            **invoice,
            customer_gstin=SEZ,
            document_number="E/3",
            document_value="3180.00",
            place_of_supply="29",
            rate="5.00",
            taxable_value="3000.00",
            integrated_tax="150.00",
            cess="30.00",
        ),
        row(
            "6B",
            [5],
            **invoice,
            customer_gstin=SEZ,
            document_number="E/4",
            document_value="4000.00",
            place_of_supply="33",
            taxable_value="4000.00",
        ),
        row(
            "9B",
            [6],
            **day,
            document_type="Credit Note",
            document_number="E/5",
            document_value="590.00",
            rate="18.00",
            taxable_value="500.00",
            integrated_tax="90.00",
        ),
        row(
            "9B",
            [7],
            **day,
            customer_gstin=SEZ,
            document_type="Debit Note",
            document_number="E/6",
            document_value="600.00",
            place_of_supply="29",
            taxable_value="600.00",
        ),
    ]
    note = got.note("details_to_add")
    assert note and got.cited(note) == [f"{REGISTER}:{n}" for n in range(2, 8)]
    assert note["fields"] == [*FIELDS["6A"], *FIELDS["6B"], *FIELDS["9B"]]


# -- What can be wrong with a line (items 6 to 8) --------------------------------------------------


def misread(filers: Filers, cases: dict[str, tuple[list[str], dict[str, str], list[str]]]) -> dict[str, Any]:
    """The cases that do not end as they say: by name, the lines of a register, what ``missing`` has to say of them, and the
    tables that stay empty. The register of each case also has the lines of GOOD whose tables are not among these, and they
    are in the return."""
    wrong = {}
    for name, (lines, said, empty) in cases.items():
        beside = {table: line for table, line in GOOD.items() if table not in empty}
        got = filers.lines(*lines, *beside.values())
        kept = {table for table in beside if got.table(table, f"{table}D")}
        found = (got.named(), got.empty_tables(), kept)
        if found != (faults(**said), empty, set(beside)):
            wrong[name] = found
    return wrong


def test_the_place_of_supply_is_a_state(harness: Harness) -> None:
    """Item 7. A place that is missing or no State code leaves the tables empty that the line may belong to. 25 and 28 are
    States no longer, 96 is not one, and a name or "29-Karnataka" is not read: the tax cannot be checked against it. 7
    is 07.

    Source: GSTN, State-wise collections of February 2026 (the codes)."""
    filers = Filers(harness)
    cases: dict[str, tuple[list[str], dict[str, str], list[str]]] = {
        f"to a firm: {place!r}": (
            [sale(FIRM, "P/1", "100.00", half="9.00", place=place)],
            {"place_of_supply": "2"},
            ["4A"],
        )
        for place in ("", "00", "25", "28", "39", "96", "99", "029", "Karnataka", "29-Karnataka", "٢٩")
    }
    cases |= {
        "to a consumer": (
            [sale("", "", "100.00", half="9.00", place="KA")],
            {"place_of_supply": "2"},
            CONSUMERS,
        ),
        "to a firm, with IGST": (
            [sale(FIRM_33, "P/1", "100.00", igst="18.00", place="")],
            {"place_of_supply": "2"},
            ["4A"],
        ),
        "to a SEZ": (
            [sale(SEZ, "P/1", "100.00", supply="Zero Rated", place="SEZ")],
            {"place_of_supply": "2"},
            ["6B"],
        ),
        "without tax": ([sale("", "", "9.00", supply="Exempted", place="")], {"place_of_supply": "2"}, ["8"]),
        "a note": (
            [sale(FIRM, "P/1", "100.00", half="9.00", place="x", kind="Credit Note")],
            {"place_of_supply": "2"},
            ["9B"],
        ),
    }
    assert misread(filers, cases) == {}
    states = [*range(1, 25), 26, 27, *range(29, 39), 97]
    got = filers.lines(
        *(
            sale(
                FIRM,
                f"P/{code}",
                "100.00",
                place=str(code),
                **({"half": "9.00"} if code == 29 else {"igst": "18.00"}),
            )
            for code in states
        )
    )
    assert got.ret["missing"] == []
    assert sorted(r["place_of_supply"] for r in got.rows) == [f"{code:02}" for code in states]


def test_the_tax_fits_the_place(harness: Harness) -> None:
    """Items 6 and 7. IGST at home, CGST and SGST elsewhere, both, half of a pair, a tax where none belongs, or none on a
    taxable sale (reverse charge, or a mistake): nobody knows which cell is wrong, so the line is named and is in no table.
    ISS-0038 asks a CA what the GSTR-3B does with such a line; a GSTR-1 cannot list it, whatever the answer is.

    Source: IGST Act s.7(1), s.8(1) and s.16; CGST Act s.9."""
    zero = {"supply": "Zero Rated"}
    tax = {"tax": "2"}
    cases: dict[str, tuple[list[str], dict[str, str], list[str]]] = {
        "IGST at home": ([sale(FIRM, "T/1", "100.00", igst="18.00")], tax, ["4A"]),
        "CGST and SGST elsewhere": ([sale(FIRM_33, "T/1", "100.00", half="9.00", place="33")], tax, ["4A"]),
        "both": ([sale(FIRM, "T/1", "100.00", igst="18.00", half="9.00")], tax, ["4A"]),
        "only CGST": ([sale(FIRM, "T/1", "100.00", half="9.00", sgst="0.00")], tax, ["4A"]),
        "only SGST": ([sale(FIRM, "T/1", "100.00", sgst="9.00")], tax, ["4A"]),
        "none": ([sale(FIRM, "T/1", "100.00")], tax, ["4A"]),
        "only a cess": ([sale(FIRM, "T/1", "100.00", cess="5.00")], tax, ["4A"]),
        "a consumer, IGST at home": ([sale("", "", "100.00", igst="18.00")], tax, CONSUMERS),
        "a consumer, CGST elsewhere": ([sale("", "", "100.00", half="9.00", place="32")], tax, CONSUMERS),
        "a consumer, none": ([sale("", "", "100.00")], tax, CONSUMERS),
        "zero rated with CGST": ([sale(SEZ, "T/1", "100.00", half="9.00", **zero)], tax, ["6B"]),
        "an export with a cess alone": ([sale("", "T/1", "100.00", cess="1.00", **zero)], tax, ["6A"]),
        "zero rated, one line with IGST and one without": (
            [sale(SEZ, "T/1", "100.00", igst="18.00", **zero), sale(SEZ, "t/1", "100.00", **zero)],
            {"tax": "2,3"},
            ["6B"],
        ),
        "nil rated with a tax": ([sale("", "", "100.00", half="9.00", supply="Nil Rated")], tax, ["8"]),
        "exempted with a cess": ([sale(FIRM, "T/1", "100.00", cess="1.00", supply="Exempted")], tax, ["8"]),
        "a note, IGST at home": ([sale(FIRM, "T/1", "100.00", igst="18.00", kind="Debit Note")], tax, ["9B"]),
        "no place, and both": (
            [sale(FIRM, "T/1", "100.00", igst="18.00", half="9.00", place="")],
            {"place_of_supply": "2", **tax},
            ["4A"],
        ),
        "no place, and none": (
            [sale("", "", "100.00", place="")],
            {"place_of_supply": "2", **tax},
            CONSUMERS,
        ),
    }
    filers = Filers(harness)
    assert misread(filers, cases) == {}
    got = filers.lines(sale(FIRM, "T/1", "100.00", igst="18.00"), sale(FIRM, "T/2", "100.00"))
    assert sentence(got.summary, r"\b2\b", "tax") and sentence(got.summary, "correct", "upload")


def test_the_rate_of_a_line(harness: Harness) -> None:
    """Item 6. The register has no rate, so it is read from the amounts: the one that gives the tax to the paisa, rounded
    in any way; or the nearest, if it is a rupee off at most and all others ten times as far, with a note. A line that
    fits none, or two, has no rate, in whatever table it is. So has a day's cash sales at two rates, and a sale at 12 or 28
    per cent.

    Source: Notification 9/2025-Integrated Tax (Rate), in force from 22 September 2025."""
    filers = Filers(harness)

    def home(value: str, half: str, sgst: str | None = None) -> str:
        return sale("", "", value, half=half, sgst=sgst)

    def far(value: str, igst: str) -> str:
        return sale("", "", value, igst=igst, place="32")

    # the line, its rate, and whether the draft has a note on it
    known = {
        "5 per cent": (far("999.99", "50.00"), "5.00", False),
        "18, half each": (home("48305.08", "4347.46"), "18.00", False),
        "18, cut off and not rounded": (home("48305.08", "4347.45"), "18.00", False),
        "40": (far("250.00", "100.00"), "40.00", False),
        "3, gold": (home("70000.00", "1050.00"), "3.00", False),
        "0.25, rough diamonds": (far("80000.00", "200.00"), "0.25", False),
        "1.5, cut diamonds": (home("100000.00", "750.00"), "1.50", False),
        "just a paisa off": (far("100.00", "18.01"), "18.00", True),
        "rounded to the rupee": (home("1234.56", "111.00"), "18.00", True),
        "items added up": (home("48305.08", "4347.49", "4347.43"), "18.00", True),
        "a rupee off": (far("1000.00", "181.00"), "18.00", True),
    }
    unknown = {
        "a paisa more than a rupee off": far("1000.00", "181.01"),
        "two rates in one line": home("15000.00", "1025.00"),  # 5,000 at 5 and 10,000 at 18 per cent
        "12 per cent": far("1000.00", "120.00"),
        "28 per cent": home("1000.00", "140.00"),
        "one half is right": home("1000.00", "90.00", "92.00"),
        # 18 per cent is 0.20 off, 5 per cent 1.50 and 3 per cent 1.70: not ten times as far
        "too small to tell": far("10.00", "2.00"),
        "fits two": far("0.10", "0.01"),
        "a tax on nothing": far("0.00", "18.00"),
    }
    wrong: dict[str, Any] = {}
    for name, (line, rate, noted) in known.items():
        got = filers.lines(line)
        note = got.note("tax_rounded")
        found = ([r["rate"] for r in got.rows], got.ret["missing"], note and got.cited(note))
        if found != ([rate], [], [f"{REGISTER}:2"] if noted else None):
            wrong[name] = found
    for name, line in unknown.items():
        got = filers.lines(line, GOOD["8"])
        table = "7A" if ",29," in line else "7B"
        if (got.named(), got.empty_tables()) != (faults(rate="2"), [table]):
            wrong[name] = (got.named(), got.empty_tables())
    assert wrong == {}
    rate, zero = {"rate": "2"}, {"igst": "120.00", "supply": "Zero Rated"}
    elsewhere: dict[str, tuple[list[str], dict[str, str], list[str]]] = {
        "to a firm": ([sale(FIRM, "T/1", "1000.00", half="60.00")], rate, ["4A"]),
        "above the limit": ([sale("", "T/1", "100000.00", igst="12000.00", place="32")], rate, ["5"]),
        "an export with tax": ([sale("", "T/1", "1000.00", **zero)], rate, ["6A"]),
        "to a SEZ with tax": ([sale(SEZ, "T/1", "1000.00", **zero)], rate, ["6B"]),
        "a note": ([sale(FIRM, "T/1", "1000.00", half="60.00", kind="Credit Note")], rate, ["9B"]),
    }
    assert misread(filers, elsewhere) == {}
    got = filers.lines(
        *(sale("", "", "15000.00", half="1025.00", day=f"{d:02}-09-2026") for d in range(1, 31))
    )
    assert got.named() == faults(rate=",".join(str(n) for n in range(2, 32)))
    assert sentence(got.summary, r"\b30\b", r"\brate\b") and sentence(got.summary, "correct", "upload")


def test_every_other_rate_is_ten_times_as_far(harness: Harness) -> None:
    """Item 6b, the second half of its test. 100.00 with IGST of 5.20 is 0.20 off 5 per cent and 2.20 off 3 per cent, eleven
    times as much. With 5.22 it is 0.22 off 5 per cent and 2.22 off 3 per cent, ten times and a little; with 5.23 less than
    ten times, and then nobody knows the rate. 225.00 with 11.75 is 0.50 off 5 and 5.00 off 3 per cent: ten times is enough."""
    filers = Filers(harness)
    found = {
        (value, tax): [r["rate"] for r in filers.lines(sale("", "", value, igst=tax, place="32")).rows]
        for value, tax in (
            ("100.00", "5.20"),
            ("100.00", "5.22"),
            ("100.00", "5.23"),
            ("100.00", "4.82"),  # 0.18 off 5 and 1.82 off 3 per cent, ten times and a little
            ("100.00", "4.81"),  # 0.19 and 1.81 off
            ("225.00", "11.75"),
        )
    }
    assert found == {
        ("100.00", "5.20"): ["5.00"],
        ("100.00", "5.22"): ["5.00"],
        ("100.00", "5.23"): [],
        ("100.00", "4.82"): ["5.00"],
        ("100.00", "4.81"): [],
        ("225.00", "11.75"): ["5.00"],
    }


def test_the_number_of_a_document(harness: Harness) -> None:
    """Item 7. Where the form lists documents, each needs a number as the law has it: at most sixteen characters, letters,
    digits, hyphen and slash. In Tables 7 and 8 no number is asked for. A number that stands for two documents is no
    number of either.

    Source: CGST Rules, rule 46(b) and rule 53(1A)(c)."""
    filers = Filers(harness)

    def to_firm(number: str, value: str = "100.00", half: str = "9.00", **more: str) -> str:
        return sale(FIRM, number, value, half=half, **more)

    number = {"document_number": "2"}
    cases: dict[str, tuple[list[str], dict[str, str], list[str]]] = {
        repr(text): ([to_firm(text)], number, ["4A"])
        for text in (
            "",
            "A" * 17,
            "NHS 0301",
            "NHS#0301",
            "NHS_0301",
            "NHS.0301",
            "-",
            "/-/",
            "№301",
            "３０１",
            "A\u00a01",
            "NHS,0301",
        )
    }
    cases |= {
        "an export": ([sale("", "", "100.00", supply="Zero Rated")], number, ["6A"]),
        "a SEZ": ([sale(SEZ, "", "100.00", supply="Zero Rated")], number, ["6B"]),
        "a note": ([to_firm("", kind="Credit Note")], number, ["9B"]),
        "a large sale to a consumer elsewhere": (
            [sale("", "", "90000.00", igst="16200.00", place="32")],
            number,
            ["5"],
        ),
        "two customers": (
            [to_firm("N/1"), sale(FIRM_2, "n/1", "100.00", half="9.00")],
            {"document_number": "2,3"},
            ["4A"],
        ),
        "two days": ([to_firm("N/1"), to_firm("N/1", day="06-09-2026")], {"document_number": "2,3"}, ["4A"]),
        "two places": (
            [to_firm("N/1"), sale(FIRM, "N/1", "100.00", igst="18.00", place="33")],
            {"document_number": "2,3"},
            ["4A"],
        ),
        "two kinds of supply": (
            [sale(SEZ, "N/1", "100.00", half="9.00"), sale(SEZ, "N/1", "100.00", supply="Zero Rated")],
            {"document_number": "2,3"},
            ["4A", "6B"],
        ),
        "one of them a sale to a consumer, which needs no number": (
            [to_firm("N/1"), sale("", "N/1", "100.00", half="9.00")],
            number,
            ["4A"],
        ),
        "one of them without a place, which may be the same": (
            [to_firm("N/1"), sale(FIRM, "N/1", "100.00", half="9.00", place="")],
            {"place_of_supply": "3"},
            ["4A"],
        ),
        "one of them with a customer nobody knows, who may be the same": (
            [to_firm("N/1"), sale(FIRM[:-1] + "M", "N/1", "100.00", half="9.00")],
            {"customer_gstin": "3"},
            ["4A", *CONSUMERS],
        ),
        "a day's sales called CASH, once above the limit": (
            [
                sale("", "CASH", "90000.00", igst="16200.00", place="32"),
                sale("", "CASH", "9.00", half="0.81", day="06-09-2026"),
            ],
            number,
            ["5"],
        ),
    }
    assert misread(filers, cases) == {}
    fine = ["A" * 16, "0", "a-1/B", "26270-01/000301", "876543210", "20260905/0001"]
    got = filers.lines(
        *(to_firm(text) for text in fine),
        to_firm("N/1"),
        to_firm("N/1", kind="Debit Note"),  # another type, so another document
        sale(FIRM, "", "9.00", supply="Nil Rated"),  # Table 8 lists no documents
        sale(FIRM, "NHS 0302", "9.00", supply="Exempted"),
        *(
            sale("", text, "9.00", half="0.81", day=f"{d:02}-09-2026")
            for d, text in enumerate(("CASH", "CASH", "#!"), 1)
        ),
    )
    assert got.ret["missing"] == []
    assert sorted(r["document_number"] for r in got.table("4A")) == sorted([*fine, "N/1"])


def test_twelve_digits_that_begin_with_the_year(harness: Harness) -> None:
    """Item 7. Each of these numbers but one has the check digit of an Aadhaar number, by Verhoeff's method. 202609010007 is the number of
    an invoice of September 2026, in the return and in the exported file as the register has it. With any other year, with the year in the
    middle, in groups, or with something before or behind it, it is refused. On 5 January and 31 March 2027 the year is 2027, or 2026, in
    which that financial year began; on 1 April 2026 it is 2026 alone. For a credit note too, whatever its invoice's number was.

    Source: the user's decision of 2027-01-02, point 2; CGST Rules, rule 46(b). 2026 from January to March 2027: their decision of
    2027-01-02, "Yes, accept all" to rule 10 of ten."""
    filers, number = Filers(harness), "202609010007"
    got = filers.lines(
        sale(FIRM, number, "100.00", half="9.00"),
        sale("", "202612310011", "50.00", supply="Zero Rated"),  # the year is right, and no more is asked
        sale(FIRM, "202609050005", "10.00", half="0.90", kind="Credit Note"),
        sale(FIRM, "202509010007", "1.00", half="0.09"),  # no Aadhaar number ends like this
    )
    assert got.ret["missing"] == []
    assert [(r["table"], r["document_number"]) for r in got.rows] == [
        ("4A", "202509010007"),
        ("4A", number),
        ("6A", "202612310011"),
        ("9B", "202609050005"),
    ]
    exported, _ = finish(harness, got.firm, got.return_id)
    assert [r["document_number"] for r in json.loads(exported)["rows"]][1] == number

    refused = (
        "202509010006",
        "202709010008",
        "234567890124",
        "312026000121",  # shop 31, 2026, number 121
        "262700000124",  # 2026-27, number 124
        "2026-0901-0007",
        "20260901-0007",
        "INV/202609010007",
        "A/C-202609010007",
        "202609010007/A",
    )
    cases: dict[str, tuple[list[str], dict[str, str], list[str]]] = {
        text: ([sale(FIRM, text, "100.00", half="9.00")], {"document_number": "2"}, ["4A"])
        for text in refused
    }
    assert misread(filers, cases) == {}

    years = ("202509010006", "202601050007", "202701050008")  # lines 2 to 4, and as credit notes 5 to 7
    for day, period, lines in (
        ("05-01-2027", ("2027-01-01", "2027-01-31"), "2,5"),
        ("31-03-2027", ("2027-03-01", "2027-03-31"), "2,5"),
        ("01-04-2026", ("2026-04-01", "2026-04-30"), "2,4,5,7"),
    ):
        sold = [
            sale(FIRM, text, "100.00", half="9.00", kind=kind, day=day)
            for kind in ("Invoice", "Credit Note")
            for text in years
        ]
        got = filers.drafted(filers.client({REGISTER: register(*sold)}), {}, period=period)
        assert got.named() == faults(document_number=lines), day


def test_notes_that_stay_open(harness: Harness) -> None:
    """Item 8. A credit or debit note to a consumer, or one for a supply without tax, leaves its tables empty until ISS-0038 is
    decided: whether it lowers Table 7, is listed in 9B or changes Table 8 is not in the register. Nothing is netted or left
    out without a word.

    Source: Notification 26/2022-Central Tax, instructions for Tables 7 and 9B; CGST Act s.34(2)."""
    note = {"note": "2"}
    cases: dict[str, tuple[list[str], dict[str, str], list[str]]] = {
        "credit note at home": (
            [sale("", "R/1", "100.00", half="9.00", kind="Credit Note")],
            note,
            ["7A", "7B", "9B"],
        ),
        "debit note elsewhere": (
            [sale("URP", "R/1", "100.00", igst="18.00", place="32", kind="Debit Note")],
            note,
            ["7A", "7B", "9B"],
        ),
        "for an exempted supply": (
            [sale(FIRM, "R/1", "100.00", supply="Exempted", kind="Credit Note")],
            note,
            ["8"],
        ),
        "for a nil rated one": ([sale("", "", "100.00", supply="Nil Rated", kind="Debit Note")], note, ["8"]),
    }
    filers = Filers(harness)
    assert misread(filers, cases) == {}
    got = filers.lines(sale("", "R/1", "100.00", half="9.00", kind="Credit Note"), GOOD["4A"])
    assert sentence(got.summary, r"\b1\b", "note")


def test_everything_that_is_wrong_is_named_at_once(harness: Harness) -> None:
    """Item 7. A firm corrects its register once and not once for each mistake: a line with several is named for each, lines
    of one kind are together, and each register has an entry of its own. The tables they may belong to are empty, the
    others are there. Nothing of a cell is quoted."""
    filers = Filers(harness)
    first = register(
        sale("29ZZZ", "N 1", "100.00", half="7.00", place="Mysuru"),  # everything
        sale("", "", "100.00", half="9.00"),
        sale("", "", "100.00", half="6.00"),
        sale(
            "29ZZZ", "N/2", "100.00", half="9.00", supply="Zero Rated"
        ),  # not registered, and CGST on zero rated
        sale("29ZZZ", "N/3", "100.00", half="9.00", kind="Credit Note"),
    )
    second = register(
        sale("29ZZZ", "M/9", "100.00", half="9.00"),
        sale(SEZ, "M/7", "100.00", supply="Zero Rated"),
        sale(FIRM, "M/8", "50.00", supply="Nil Rated"),
    )
    got = filers.draft({"first.csv": first, "second.csv": second})
    assert got.named() == [
        "line.customer_gstin:first.csv:2,5,6",
        "line.customer_gstin:second.csv:2",
        "line.document_number:first.csv:2",
        "line.place_of_supply:first.csv:2",
        "line.rate:first.csv:2,4",
        "line.tax:first.csv:5",
    ]
    assert got.empty_tables() == ["4A", "5", "6A", "6B", "7A", "7B", "9B"]
    assert [(r["table"], r["taxable_value"]) for r in got.rows] == [("8B", "50.00")]
    assert sentence(got.summary, r"\b4\b", "GSTIN")
    said = f"{got.task['result']} {got.ret}"
    assert not [cell for cell in ("29ZZZ'", "29ZZZ ", "N 1", "Mysuru") if cell in said]


# -- The lines: registers, months, amounts of nothing (items 1, 2 and 9) ---------------------------


def of_other_months(got: Drafted) -> dict[str, Any]:
    """What ``made_from`` has of other months, by the name of the register: how many lines and what they are worth, or why nothing of it
    is in the return."""
    assert set(got.ret["made_from"]) == {"sales_register"}
    registers = got.ret["made_from"]["sales_register"]
    used = {got.firm.files[x["document_id"]]: x["outside_period"] for x in registers["files"]}
    return used | {got.firm.files[x["document_id"]]: x["reason"] for x in registers["left_out"]}


def test_lines_that_are_in_no_table(harness: Harness) -> None:
    """Items 2, 9 and 11. A line with 0.00 in all amounts (a cancelled invoice) is in no table, whatever else is in it, and a note says so.
    Lines of other months are not in the return: ``made_from`` has how many they are in each register, and what they are worth. A
    register that has no line of the month at all is among those left out. There is no other note."""
    filers = Filers(harness)
    got = filers.lines(
        GOOD["4A"],
        sale(FIRM, "Z/1", "100.00", half="9.00", day="31-08-2026"),
        sale(FIRM, "Z/2", "100.00", half="9.00", day="01-10-2026"),
        sale("cancelled", "", "0.00", place="?"),
        sale("", "OK/1", "0.00"),
    )
    assert got.ret["missing"] == []
    assert [r["document_number"] for r in got.rows] == ["OK/1"]
    assert got.noted == ["lines_without_amounts"]
    nothing = got.note("lines_without_amounts")
    assert nothing and got.cited(nothing) == [f"{REGISTER}:5", f"{REGISTER}:6"]
    assert sentence(nothing["message"], r"\b2\b") and "13" in nothing["message"]
    assert nothing["fields"] == ALL_FIELDS
    assert of_other_months(got) == {REGISTER: {"lines": 2, "taxable_value": "200.00"}}

    october = {"half": "9.00", "day": "01-10-2026"}
    got = filers.draft(
        {
            "one.csv": register(GOOD["4A"], sale(FIRM, "Z/1", "100.00", **october)),
            "two.csv": register(
                sale(FIRM_2, "B/1", "100.00", half="9.00"),
                sale(FIRM_2, "Z/2", "100.00", **october),
                sale(FIRM_2, "Z/3", "100.00", **october),
            ),
            "october.csv": register(sale(FIRM_2, "Z/4", "100.00", **october)),
        }
    )
    assert got.noted == []
    assert of_other_months(got) == {
        "one.csv": {"lines": 1, "taxable_value": "100.00"},
        "two.csv": {"lines": 2, "taxable_value": "200.00"},
        "october.csv": "outside_period",
    }


def test_what_the_draft_notes(harness: Harness) -> None:
    """Golden: in-gstr1-2026-09. Item 9: a sale of Table 5 is taken as one invoice; the SEZ sale and the export lack their
    rate, the export its port and shipping bill. Nothing else is noted, and a note is about the figures of the tables it
    names."""
    got = Filers(harness).draft({REGISTER: golden_register(REGISTER)})
    assert got.noted == ["taken_as_one_invoice", "details_to_add"]
    assert of_other_months(got) == {REGISTER: {"lines": 2, "taxable_value": "70000.00"}}
    one, details = got.note("taken_as_one_invoice"), got.note("details_to_add")
    assert one and (got.cited(one), one["fields"]) == ([f"{REGISTER}:14"], list(FIELDS["5"]))
    assert details and got.cited(details) == [f"{REGISTER}:5", f"{REGISTER}:20"]
    assert details["fields"] == [*FIELDS["6A"], *FIELDS["6B"]]
    assert all(word in details["message"].lower() for word in ("rate", "port", "shipping bill"))
    for note in got.ret["notes"]:
        assert set(note) == {"code", "message", "fields", "lineage"}
        assert 20 < len(note["message"]) <= 1000


def test_who_gets_a_draft(harness: Harness) -> None:
    """Item 1. Only a whole month of a client who files monthly is drafted. Others are told where their GSTR-1 is entered, and
    nothing is recorded for them. Without a scheme, without a GSTIN of the client, or without a sale in the month, there is a
    return that says what is missing.

    Source: CGST Rules, rule 59(1) and (2) (quarterly filers, IFF); GSTN FAQs on GSTR-1, 4 and 46 (nil return)."""
    filers, files = Filers(harness), {REGISTER: golden_register(REGISTER)}

    quarter = ("2026-07-01", "2026-09-30")
    for profile, period in (
        ({**MONTHLY, "gst_scheme": "qrmp"}, SEPTEMBER),
        ({**MONTHLY, "gst_scheme": "qrmp"}, quarter),
        (MONTHLY, quarter),
        (MONTHLY, ("2026-09-01", "2026-09-29")),
        (MONTHLY, ("2026-09-02", "2026-10-01")),
        (MONTHLY, ("2026-09-01", "2027-09-30")),
    ):
        firm = filers.client(files, profile)
        task = filers.request(firm, period=period)
        assert (task["outcome"], "return_id" in task["result"]["data"]) == ("not_implemented", False), (
            profile,
            period,
        )
        said = task["summary"].lower()
        assert all(word in said for word in ("month", "quarter", "iff", "portal")), said
        listed = harness.api.get(f"/api/returns?client_id={firm.client_id}", headers=firm.preparer.auth)
        assert listed.json() == []

    def lacks(got: Drafted, missing: list[str]) -> None:
        assert (got.ret["missing"], unknown_fields(got.ret), got.rows) == (missing, ALL_FIELDS, [])

    unregistered = {k: v for k, v in MONTHLY.items() if k != "gst_scheme"}
    lacks(filers.draft(files, unregistered), ["profile.gst_scheme"])
    for nothing in (
        {},
        {REGISTER: register()},
        {REGISTER: register(sale(FIRM, "1", "1.00", half="0.09", day="31-08-2026"))},
    ):
        got = filers.draft(nothing)
        lacks(got, ["document.sales_register"])
        assert sentence(got.summary, r"\bnil\b") and "portal" in got.summary.lower()
    march = ("2026-03-01", "2026-03-31")
    got = filers.drafted(
        filers.client({REGISTER: register(sale(FIRM, "1", "1.00", half="0.09", day="02-03-2026"))}),
        {},
        period=march,
    )
    rules = ("rates", "table_4a", "table_5", "table_6a", "table_6b", "table_7", "table_8", "table_9b")
    assert sorted(got.ret["missing"]) == [f"rule.in.gst.gstr1.{name}" for name in rules]
    assert (unknown_fields(got.ret), got.rows) == (ALL_FIELDS, [])


def test_a_client_without_a_gstin(harness: Harness) -> None:
    """Item 1. Nobody knows the client's State without its GSTIN, so nothing is known to be at home. If its scheme is not on record
    either, both are named at once."""
    files = {REGISTER: golden_register(REGISTER)}
    filers = Filers(harness)
    no_scheme = {k: v for k, v in MONTHLY.items() if k != "gst_scheme"}
    for profile, missing in (
        (MONTHLY, ["client.registration_id"]),
        (no_scheme, ["client.registration_id", "profile.gst_scheme"]),
    ):
        got = filers.drafted(filers.client(files, profile, gstin=None), files)
        assert (sorted(got.ret["missing"]), unknown_fields(got.ret), got.rows) == (missing, ALL_FIELDS, [])


SHOPS = {
    name: (golden("in-gstr3b-2026-09") / "documents" / f"sales_register_2026-09_{name}.csv").read_bytes()
    for name in ("hosur-road", "peenya", "both-branches")
}


def test_several_registers(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, the two shops (README "Several sales registers for one month"). Item 2. Two shops are put
    together; with the month of both beside them each sale still counts once, with a note, in any order of upload. The rows
    say which file each line is from, and a total which files.

    4A 60,000 + 1,00,000 + 40,000 + 62,345.60 = 2,62,345.60; 6B 75,000; 7A 20,000 + 30,000; 8 as in the README there."""
    filers = Filers(harness)
    expected = {
        "4A.taxable_value": "262345.60",
        "4A.integrated_tax": "20000.00",
        "4A.central_tax": "11011.10",
        "4A.state_ut_tax": "11011.10",
        "6B.taxable_value": "75000.00",
        "7A.taxable_value": "50000.00",
        "7A.central_tax": "4500.00",
        "7A.state_ut_tax": "4500.00",
        "8.nil_rated": "8000.00",
        "8.exempted": "1500.00",
        "8.non_gst": "2250.00",
    }

    def without_lineage(got: Drafted) -> list[dict[str, Any]]:
        return [{k: v for k, v in r.items() if k != "lineage"} for r in got.rows]

    shops = filers.draft({name: SHOPS[name] for name in ("hosur-road", "peenya")})
    cited = {
        lineage_name(ref, shops.firm.files)["file"]
        for ref in figures(shops.ret)["4A.taxable_value"]["lineage"]
    }
    assert cited == {"hosur-road", "peenya"}
    for order in [["hosur-road", "peenya"], *permutations(SHOPS)]:
        got = filers.draft({name: SHOPS[name] for name in order})
        known = {field: amount for field, amount in got.amounts.items() if amount != "0.00"}
        assert (known, got.ret["missing"]) == (expected, []), order
        assert without_lineage(got) == without_lineage(shops), order
        note = got.note("repeated_documents")
        assert (note is not None) == (len(order) == 3)
        if note:
            assert note["fields"] == ALL_FIELDS
            # what is said of the registers comes first, then what is said of their lines: a sale to a SEZ
            assert got.noted == ["repeated_documents", "details_to_add"]


def test_more_than_two_hundred_registers(harness: Harness) -> None:
    """Items 2 and 11. 201 shops with a register each: there is no row and no figure, for one reason that names no register, and no red
    flag says it again. The summary says how many there are and what to do. ``made_from`` has them all.

    Source: the user's decision of 2027-01-02 (tests/scenarios/in/test_sales_registers_in.py item 13)."""
    shops = {
        f"shop-{n}.csv": register(sale("", f"{n}/1", f"{n}00.00", half=f"{9 * n}.00")) for n in range(1, 202)
    }
    got = Filers(harness).draft(shops)
    assert (got.ret["missing"], unknown_fields(got.ret)) == (["limit.sales_registers"], ALL_FIELDS)
    assert (got.rows, flagged_fields(got.ret), got.noted) == ([], [], [])
    assert sentence(got.summary, r"\b201\b", "registers")
    says_how_to_withdraw(got.summary)
    assert [got.firm.files[x["document_id"]] for x in got.ret["made_from"]["sales_register"]["files"]] == [
        *shops
    ]


def test_gstr1_says_the_same_as_gstr3b(harness: Harness) -> None:
    """Items 2 and 10: both returns of a month, drafted from the same files, say the same. To the paisa where the registers
    fit; with the same names in ``missing``, the same findings and the same notes about registers where they do not fit, where
    one cannot be read, and where there is none. What they say that they were made from is the same too (item 11), also where a wrong
    GSTIN of a customer leaves tables of the GSTR-1 empty. (Their red flags are in test_gstr1_flags_in.py.)

    Source: GSTN FAQs on GSTR-3B, question 6, as quoted in packs/in/gst/gstr3b_tables/table_3_1_a.yaml."""
    filers = Filers(harness)
    hosur, peenya, both = SHOPS.values()
    wrong_number = peenya.replace(b"PNY/0101", b"HSR/0101")
    assert wrong_number != peenya
    cases: dict[str, dict[str, bytes]] = {
        "golden": {REGISTER: golden_register(REGISTER)},
        "two shops": {"hosur": hosur, "peenya": peenya},
        "and the month of both": {"both": both, "hosur": hosur, "peenya": peenya},
        "registers that do not fit": {"hosur": hosur, "peenya": wrong_number},
        "the month and one shop, its number in small letters": {
            "both": both,
            "peenya": peenya.replace(b"PNY", b"pny"),
            "hosur": hosur,
        },
        "not one of them": {},
        "a file nobody knows": {"hosur": hosur, "letter.txt": b"Dear all, please find the sales enclosed."},
        "a register that cannot be read": {
            "hosur": hosur,
            "broken": peenya.replace(b"Taxable,", b"Taxed,", 1),
        },
    }
    wrong = {}
    for name, files in cases.items():
        firm = filers.client(files)
        one, three = filers.drafted(firm, files), filers.drafted(firm, files, form="GSTR-3B")
        if differing := same_as_gstr3b(one, three):
            wrong[name] = differing
        assert one.ret["made_from"] == {"sales_register": three.ret["made_from"]["sales_register"]}, name
        assert flagged_fields(one.ret) in ([], ["4A.taxable_value"]), name
        assert "rows" not in three.ret["content"], "only a GSTR-1 has rows"
    assert wrong == {}

    unclear = {name: content.replace(b"29ZZZCB1010K1ZB", b"NA") for name, content in SHOPS.items()}
    firm = filers.client(unclear)
    one, three = (filers.drafted(firm, {}, form=form) for form in ("GSTR-1", "GSTR-3B"))
    empty, taxed = one.empty_tables(), three.amounts["3.1(a).taxable_value"]
    assert (empty, taxed) == (["4A", "5", "7A", "7B"], "312345.60")
    registers = one.ret["made_from"]["sales_register"]
    assert registers == three.ret["made_from"]["sales_register"]
    assert [x["counted_on_another"] is not None for x in registers["files"]] == [False, False, True]


def test_a_withdrawn_register(harness: Harness) -> None:
    """Item 2 with tests/scenarios/test_document_withdrawal.py. A return that used a register which is then withdrawn says so,
    also if the register was only why a table is empty or had no line in some table, until it is drafted again. Then the
    draft is made from what is left."""
    filers = Filers(harness)
    for peenya, empty in ((SHOPS["peenya"], []), (SHOPS["peenya"].replace(b"PNY/0101", b"PNY 0101"), ["4A"])):
        firm = filers.client({"hosur": SHOPS["hosur-road"], "peenya": peenya})
        before = filers.drafted(firm, {})
        assert before.empty_tables() == empty
        (gone,) = (document_id for document_id, name in firm.files.items() if name == "peenya")
        withdraw_ok(harness, firm.manager, firm.client_id, gone, "Not the right one")
        ret = harness.api.get(f"/api/returns/{before.return_id}", headers=firm.preparer.auth).json()
        assert (withdrawn_ids(ret), ret["version"]) == ([gone], before.ret["version"])
        after = filers.drafted(firm, {})
        assert (after.return_id, withdrawn_ids(after.ret), after.ret["missing"]) == (before.return_id, [], [])
        assert (after.amounts["4A.taxable_value"], len(after.rows)) == ("200000.00", 5)
        assert after.ret["version"] != before.ret["version"]


def test_another_preparer_drafts_the_same_version(harness: Harness) -> None:
    """Version and lineage do not depend on who drafts, and a second draft of the same files is the same version with the same
    notes (tests/m3_support.py item 6)."""
    filers = Filers(harness)
    files = {REGISTER: golden_register(WITH_NOTES)}
    firm = filers.client(files)
    first = filers.drafted(firm, files)
    task = request_draft(harness, firm.article, firm, "GSTR-1", *SEPTEMBER)
    data = task["result"]["data"]
    assert (data["return_id"], data["version"], data["new_version"]) == (
        first.return_id,
        first.ret["version"],
        False,
    )
    again = harness.api.get(f"/api/returns/{first.return_id}", headers=firm.preparer.auth).json()
    assert again["content"] == first.ret["content"] and again["notes"] == first.ret["notes"]
    assert sorted(again["prepared_by"]) == sorted([firm.preparer.user_id, firm.article.user_id])
