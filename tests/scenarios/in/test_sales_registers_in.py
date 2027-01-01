"""Several sales registers for one month in the GSTR-3B draft (ISS-0105).

Decided by the user on 2026-12-31. Asked "Should several sales registers for one month be added up?", the user
answered: "Yes, add them up". They had been told: separate registers are added together, copies count once, and
registers that contradict each other still leave the table empty. The rest is Team 1's ruling, below; item 4b came
later the same day.
Golden: in-gstr3b-2026-09, README "Several sales registers for one month" (every figure worked out there).

Sources:
- CGST Rules rule 46(b), a tax invoice has "a consecutive serial number not exceeding sixteen characters, in one or
  multiple series, ... unique for a financial year"; rule 49(b), the same for a bill of supply; rule 53(1A)(c), the
  same for a credit or debit note (read 2026-12-31):
  https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule46_v1.00.html,
  .../chapter6/rule49_v1.00.html, .../chapter6/rule53_v1.00.html
- GSTN advisory of 4 April 2025 (numbers in upper and lower case): https://www.gst.gov.in/newsandupdates/read/592
- CGST Rules rule 46, the proviso on small sales (section 31(3)(b)) to people who are not registered: "a consolidated tax
  invoice for such supplies at the close of each day" (read 2027-01-01 in the rules as of 2021-06-01):
  https://cbic-gst.gov.in/pdf/01062021-CGST-Rules-2017-Part-A-Rules.pdf
- CGST Act section 25(4), a person with several registrations is a distinct person in respect of each; CGST Rules rule
  61(1)(ii), a GSTR-3B for a quarter (both read 2027-01-01):
  https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter6/section25_v1.00.html,
  https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter8/rule61_v1.00.html
- CLAUDE.md non-negotiables 4 and 5: every figure traces to a source line; unknown means unknown.

The rules (Team 1, 2026-12-31)
==============================

**Decided by the user on 2027-01-01:** that the client's own GSTIN is no customer's (item 4a, and so in item 6), and how many days
prove one register when they are from more than one month (item 4b). They were shown both with the tax that is missing in golden 35 and 38
and with the cost: if a small register with only such lines, or a quarter's with sales on 6 to 14 days, is uploaded twice, there is no figure
until one copy is withdrawn. Asked "Accept all ten open points as I recommend them?", they answered: "Yes, accept all".

**What they guard against.** First a tax that is too low, because two different sales are taken for one. Then a tax
that is too high, because one sale is counted twice. Where the files do not show which it is, Table 3.1 has no
figure and the files are named.

1. **What is compared.** The client's sales registers that are not withdrawn and have a line dated in the period, and of
   those only the lines dated in the period. A register that cannot be read leaves the table unknown, as always. With one
   register nothing here applies: its lines are summed as they are, whatever is in the columns that only this comparison
   reads, and reading those never makes a file unreadable. (A stray quotation mark that hides lines does, in whatever column it is:
   tests/scenarios/in/test_register_quotes_in.py.)
2. **A document** is Document Type and Document Number, trimmed and without regard to upper and lower case (ISS-0069). The
   customer is not part of it: the numbers are the client's own, and rule 46(b) allows each once in a financial year. (A
   return period never spans two of them, so the year needs no comparison.) An invoice and a note with one number are two
   documents. A blank number counts as a number here: "none".
3. **Two registers say the same of a document** when its lines on both agree in Document Date, Customer GSTIN (trimmed,
   case ignored), Place of Supply (``07`` is ``7``), Supply Type, Taxable Value, IGST, CGST, SGST and Cess, each line as
   often. The customer's name, the Total, line order, line endings, quotes and ``100000`` for ``100000.00`` do not matter.
4. **The documents in common prove one register** when they are said the same and either is true of them:
   a. one has a number and a customer's GSTIN. By rule 46(b) that is one sale wherever it stands. **A customer's GSTIN,**
      here and in item 6, is a real one only: two digits that are not ``00``, and thirteen letters or digits, the last of
      them the right check character. Anything else in that column (blank, ``URP``, fifteen zeros, ``NOTREGISTERED00``, a
      GSTIN with a wrong letter) is the same as none. **So is the client's own,** the one that the return is for, in capitals or
      not: nobody is their own customer, and whoever has to fill the column for a sale to a consumer may well write it there. It
      names nobody, and two shops that write it beside one cash line each are still two shops. Another registration of the same
      firm is a customer like any other: by section 25(4) it is a person of its own;
   b. their lines, added up by Document Date, come to enough different totals of Taxable Value: more than there are days of any
      one weekday in the time that the dates are from, and six at least. That is for shops that sell to consumers, and it needs
      neither GSTIN nor number. The time that the dates are from is
      - one month, if they are all in one calendar month: six totals;
      - otherwise the period of the return or, if that is longer, the time from the first date to the last: one total more than it
        has weeks, a week that has begun counted as one. That is 15 for a quarter of 92 days, and 14 for one of 90 or 91.
   Anything less proves nothing. Two shops may both call their cash sales ``CASH/09``, and a month's total is not an invoice, so
   rule 46(b) says nothing of it. Two shops that both number their bills from 1 may have the same few bills by chance, or by
   nature: two buildings with the same rents, all on the 1st, are alike in every line. That is why the totals of days count
   and not the bills: such a list is one day, however long it is. And there have to be more than there are of any weekday, five
   in a month and up to 14 in a quarter, so what comes only once a week never proves anything.
5. **Every two registers must fit, in one of three ways.** The order in which they were uploaded never matters. And where
   one register comes to the totals of several others together (item 6d and e), it and those others do not fit.

   | the two registers | then |
   |---|---|
   | **Separate:** no document in common, and none of the signs of item 6 | both count |
   | **The same:** all documents of both in common, each said the same, and they prove one register (item 4) | each document counts once |
   | **A part and the whole:** as "the same", but one lacks documents of the other, and each of those is on a third register that has no document in common with the one that lacks it (two branches and the month of both) | each document counts once |

   Of more than 200 registers none is compared (item 13).
   Two registers that **each** lack documents of the other never fit, also when all of these are on third registers: the
   month by branch and once more by half-month, in four files, where none of the four is the whole. Told that the table stays
   empty for such a month, the user answered on 2026-12-31: "Yes, keep the table empty in that case (with a flag?)".
   If any two do not fit, every figure of Table 3.1 is ``unknown``, and ``missing`` has ``document:<id>`` of each register
   that does not fit with another, in upload order, and of no other. Table 4(A)(5) does not depend on it.
6. **Signs that one sale stands under two numbers,** or in another form, on registers without a common document. Each of
   them alone is enough. In all of this item, b and c included, a customer's GSTIN is a real one only, and not the client's own
   (item 4a), and anything else in that column is the same as none; and Nil Rated and Exempted are one Supply Type, as they are
   one row, 3.1(c).
   a. two numbers of one Document Type are the same without spaces and without the zeros a group of digits begins with
      (``0041`` and ``41``; a spreadsheet takes them off);
   b. two lines with a customer's GSTIN agree in Document Type, Document Date, Customer GSTIN, Supply Type and the five
      amounts. The Place of Supply is not compared here, because two programs write it in two ways (``29`` and
      ``29-Karnataka``);
   c. half or more of the lines of the register with fewer lines are on the other one, compared as in b, **and as often**:
      a line that one register has three times must be there three times, or none of the three counts. (Two busy counters
      with round prices share many lines by chance, but not as often.)
   d. **The same totals.** One register ("the one") and another one, or several others together ("the others"), come to
      the same Taxable Value, IGST, CGST, SGST and Cess. Of two registers, either can be the one. Compared are, each by
      itself:
      - (i) all lines of the one with all lines of the others;
      - (ii) the lines without a customer's GSTIN of the one with those of the others, in one Supply Type;
      - (iii) the lines without a customer's GSTIN of the one with **all** lines of the others in that Supply Type, if
        those are four or more and the one has fewer. (The books have a whole till in a few lines, its bills to firms as
        well.)

      1. *Days.* Each of the others has a day in common with the one. A register stands for all days from its first line
         in the period to its last. The lines that are added up on it can stand for more than that:
         - if each of them is dated the last day of a month, and they are fewer than the lines on the other side: for
           those whole months, and for the whole period if one of them is dated its last day. (A month's or a quarter's
           total is booked on the last day. The same fees billed on the 15th and on the 30th are as many lines on both
           sides, and are two sales.)
         - if they all have one date, and are half as many as the lines on the other side or fewer, there four or more:
           for that month up to that date. (The cash line of the 29th, for bills up to the 24th.)
      2. *Supply Type.* In ii and iii only the Supply Type counts in which the lines of the others that are added up come
         to the largest Taxable Value (its size, whatever the sign; of two that come to the same, each).
      3. *The same* is a difference of no more than 5.00 in each of the five or, if that is more, of 0.25 for each line
         that is added up on the longer side, when the shorter side has half as many lines or fewer, as a total has, or
         just as many, as a copy has. In all other cases it is 5.00 or, if that is more, 0.01 for each line of the longer
         side.
      4. A credit note takes away, as in the table. It is no sign when all five are zero on a side. Each of several others
         must add something.
      5. Several others have no document in common with the one, nor with each other. Only the smallest sets count: a set
         says nothing more when it has a smaller one in it that comes to the same.
      6. One line and one line are no sign in i, as b and c look at those. In ii they are.
      7. *How many.* Of up to eight others that can be meant (a day in common, no document in common, something to add),
         every set. Of more: each by itself, all of them together, and all but one.
      8. *Customers.* In i and ii, if both sides have lines with a customer's GSTIN, they must be the same customers: half
         or more of the customers on the side that names fewer come to the same Taxable Value on both sides (3). Otherwise
         it is no sign.
   e. **Lines that are totals.** A line without a customer's GSTIN on the one register, whatever else that register holds,
      comes to lines of another one, or of several others together, in its Supply Type: to all of them, or to those
      without a customer's GSTIN. The Supply Type need not be the largest one, and the customers are not asked about. *The
      same* is 5.00 or, if that is more, 0.25 for each line that is added up; 4 and 5 of d hold here too.
      1. *Of all their lines.* Those are four lines or more; none of them is dated later than the line; and the line has
         the date of the last of them, or is dated the last day of a month. How many as in d7, where only the registers
         can be meant that have no such line dated later than the line. (The books have the till's cash line and other
         sales to people beside it; or a line for each of three shops, and one shop's bills were uploaded; or a line for
         each month, and the shops a register for each.)
      2. *Of one day each.* On four dates or more, a line comes to the others' lines of that same date. On such a date
         those are two lines or more, and more than the one register has without a customer's GSTIN in that Supply Type.
         Each of several others has lines on one of these dates. (The books have a line for each day's takings, as rule 46
         has it for small sales, and other sales to people beside them.)

   A sign only ever leads to no figure. It never decides which register is right, and it never changes one figure into
   another. ``missing`` has the one and the others of each smallest set. The lineage of ``perhaps_one_sale`` (item 12) has
   the lines that were added up, and in e the lines that are totals as well.

   The way on, if the sales are the same: withdraw the registers whose sales are all on another one too. Those are the
   bills, as the books have them in the cash line, and not the books, which have more. If the sales are separate: upload
   one register that has each of them once, then withdraw those it replaces.

   **The user's decision of 2026-12-31.** They were shown README 13 to 15 (15 without the three registers beside it),
   where the same sales counted twice and nothing on the return said so. They were told: "if one register comes to the
   same totals as another, or as several others together, Table 3.1 stays empty and names the files. Small rounding
   differences don't count: ₹1, or one paisa per line in long registers"; that some separate branches get an empty table
   too, if they have only a few sales at fixed prices; that it does not catch "half a month exported again from another
   program, with different numbers and also different dates or no GSTINs" (NOT COVERED); and that "the way out is to
   upload one register with all the sales". Asked "Should Table 3.1 also stay empty when registers come to the same
   totals?", they answered: "Yes, stricter check". The wording above is of 2027-01-01. It goes further than what they were
   told in some points and less far in others: the limits of *the same* (3), the days (1), the customers (8), how many are
   looked at (7), a whole till (iii), and e.
   **The user's decision of 2027-01-01,** on this wording. They were shown, from firms made up for it, how often a correct
   return has an empty table under the first wording and under this one (the same fees on the 15th and the 30th: always
   and never; landlords and subscriptions that bill people at round prices: 78 to 85% and 65 to 69%), which other firms
   still get one in some months, and what still counts twice, of which the README has the whole list. Asked "Accept all nine
   rules as I recommend them?", of which this is the first, they answered: "Yes, accept all".
7. **Why a shorter export beside the full one is unknown.** One register has all of the other and more. The shorter one may
   be an earlier export; or an invoice was cancelled and the longer one is out of date. The files look the same in both
   cases, and the upload order proves nothing, as files are often uploaded together. (Purchase registers follow the same rule since the
   user's decision of 2026-12-31: tests/scenarios/in/test_itc_match_in.py.) So no register is ever "the later one" here, and uploading an old one
   once more changes nothing.
8. **The same file twice,** byte for byte, is one register, as ever, and is not mentioned; ``missing`` names its first upload.
   Unless the whole file, of whatever dates, does not prove one register (item 4): two shops can have the same file of one
   cash line, or of a bill each week from July to September. Then each upload is a register, and their lines in the period are compared
   like those of any two registers: for a return of one month, six totals of that month are enough (4b).
9. **Lines of one register are never merged,** not even equal ones: that register does book the document twice. This is also
   the way for a firm that really has given one number to two sales: one register with both.
10. **Credit and debit notes** are documents like invoices, and do in several registers what they do in one (ISS-0038 rules
    what that is).
11. **Figures and lineage.** As with one register, from the lines counted. Of a document on several registers the lines of
    the first uploaded one are counted and cited. A register gave the figures of Table 3.1 when a line of it was counted.
    **So did one that has the documents which another register lacks, where the two fit (as a part and the whole) only
    because of it;** where several would do, at least one of them, and of a register and its copies no other than the
    first uploaded. A return rests on it: without it a new draft has no figure, whatever the upload order. A copy of which
    no line was counted, and without which a new draft says the same, does not flag the return when it is withdrawn. (The
    user's decision of 2026-12-23: tests/scenarios/test_document_withdrawal.py items 5 and 6.) When the table is unknown,
    the registers in ``missing`` are the reason, and no others.
12. **What a firm is told.** In the result of the draft's task, as the ITC match does for purchases:
    ``data.register_findings``, each ``{finding, lineage, suggested_fix, ...}``; the list is empty or absent when there is
    nothing to say, and has only the findings that are the reason when the table is unknown.

    | finding | table | when; lineage |
    |---|---|---|
    | ``repeated_documents`` | given | one finding: the lines that were not counted because their document was |
    | ``number_written_differently`` | given | one finding: documents that are one only as case is ignored; all their lines. ``documents``: for each ``{document_type, register}``, ``register`` being the ways it is written, the first uploaded register's first |
    | ``document_differs`` | unknown | one for each document that two registers do not say the same of; its lines on all registers. ``document_type``, ``document_number`` (as first uploaded) |
    | ``not_on_every_register`` | unknown | one finding: the lines of documents that one register lacks, of two whose documents in common prove one register |
    | ``perhaps_one_sale`` | unknown | one finding: of two registers whose documents in common do not prove one register, the lines of those said the same; and the lines that show a sign of item 6 |

    ``document_type`` is ``invoice``, ``credit_note`` or ``debit_note``. A document number that a finding shows has at
    most 64 characters, and U+FFFD in place of each control character; it is compared as it is on the file. Each
    ``suggested_fix`` for an unknown table says that
    the wrong register can be withdrawn. The task's ``summary`` says it too, for whoever reads only that: from how many
    sales registers the table was put together and how many documents are on more than one and were counted once; or how many
    sales registers do not fit, and that one can be withdrawn. No customer's name or GSTIN stands in a finding or the
    summary. The two findings of a table that is given are ``notes`` of the return too, beside those of the ITC match
    (tests/m3_support.py item 6; ISS-0106): ``code`` the finding, ``fields`` the twenty of Table 3.1, ``lineage`` the finding's. The
    others are not, as ``missing`` says why a figure is unknown.

    **What two registers have in common** (ISS-0134; Team 1, 2027-01-02). With one sale of Hosur Road on Peenya's register by mistake,
    ``not_on_every_register`` cites all the others and not the one that is wrong. So it has ``in_common`` too, an entry for each two
    registers that do not fit because one lacks documents of the other, in upload order:
    ``{"registers": [<document id>, <document id>], "documents", "first"}``. ``documents`` is how many both have, also those that they do not say
    the same of. ``first`` has the first ten, each ``{document_type, document_number}``, in the order of the register that was uploaded first and
    as it writes them.

    **No more than 100** (ISS-0134; Team 1, 2027-01-02). Nobody reads 20,000 findings. Listed are the first 100 ``document_differs``, in the
    order of the uploads and of their lines, and the first 100 entries of ``in_common``. How many more there are stands in the
    ``suggested_fix`` of the last one listed, and of the finding that has ``in_common``; the ``summary`` says how many documents differ in all.
    Nothing else changes: ``missing`` names every register that does not fit, also one of which no finding is listed.

    **What is said of withdrawing.** "The wrong one can be withdrawn", followed to the letter, takes a shop's sales out of the return, and
    nothing says so. So every text that speaks of withdrawing a register, the ``summary`` and the notes too, has each of these
    in a sentence of its own:
    a. a register with a mistake is corrected and uploaded again **first**, and only then is the old one withdrawn;
    b. a register is withdrawn without a new one **only if every** sale on it that counts is also on a register that **stays**;
    c. a withdrawal takes out the file's lines of **every month**, not only those of this return.
    Where a text says to put sales into one register, it says that each of them is there **once**: item 9 counts all its lines.
13. **No more than 200 registers** (ISS-0124; 200 in place of 60 since 2027-01-02, ISS-0166). With more than 200 sales registers for the
    period of the return Table 3.1 has no figure, and none of them is compared with another.

    **Why there is a limit, and why this one.** While a draft is made no other firm's work is done, and a task has 600 s. One draft takes,
    the reading included (measured on 2027-01-02, after the user's answer; "made to be slow" are files written for that):

    | registers | firms as they are | made to be slow |
    |---|---|---|
    | 60 | 0.2 to 0.7 s | 7 to 16 s |
    | 100 | not run | 28 to 44 s |
    | 130 | not run | 50 to 75 s |
    | 200 | 0.9 to 4.9 s | 88 to 199 s |
    | 400 | 2.9 to 21 s | 423 to 909 s |

    200 is enough for six shops with a file for each day: 186 in a month of 31 days. Files made to be slow hold the only worker for up to
    3.3 minutes then. With 400 a draft could take longer than a task may. How much all files hold together is another matter (ISS-0161).

    **The user's decisions.** On 2027-01-01 they were shown "No sales figures above 60 sales registers per period", and the cost: a client
    with more than 60 branches that each upload their own register has to put them into fewer files. Asked "Accept all ten open points
    as I recommend them?", they answered: "Yes, accept all". On 2027-01-02 they were shown "The limit is 200 sales registers for a period in
    place of 60 (two shops with one file a day have 62 in a month of 31 days)". Asked "Accept the twelve GSTR-1 rules and the seven points,
    with 200 registers as the limit?", they answered: "Yes, accept all". The rest is Team 1's:
    a. *What is counted* is what the summary counts when it says from how many registers the table was put together: each file that is
       not withdrawn and has a line dated in the period (item 1). A copy byte for byte is not counted again, unless the file does not
       prove one register (item 8): the same file of one cash line for two shops is two. Registers of other months are not counted.
    b. *The period* is that of the return. 67 branches with a register for each month have 201 in a quarter, so a return for the quarter has no
       figure in Table 3.1, though a return for each of its months has one. The firms that 60 left without a figure have theirs now:
       21 branches with a register for each month (63 in a quarter), two shops with a register for each day (62 in a month of 31 days).
    c. ``missing`` has ``limit.sales_registers`` and no register: not one of them is the reason more than another (item 11), so the
       return is not flagged when one is withdrawn. There are no ``register_findings``, also where two of them contradict each other.
       ``made_from`` lists them all the same (tests/scenarios/in/test_made_from_in.py rule 7). Table 4(A)(5) does not depend on it.
    d. *What a firm is told.* The summary says how many registers there are, that 200 is the most, and the way on: first upload registers that
       have the sales of several, each sale once, and then withdraw those they replace; or withdraw those that are not needed. With a to c
       of item 12. The red flag ``drafted_without_figure`` says it too (tests/scenarios/test_drafted_without_figure.py rule 1a).

NOT COVERED, because no file shows it:
- cash sales only, under two names and with two totals (the first half of the month in one file, the whole month in the
  other): counted twice;
- books with a line for each week, for each rate or for each kind of payment, or for each of fewer than four days, that
  hold other sales to people as well, beside the bills: counted twice;
- books whose cash line for the bills has neither the date of the last of them nor the last day of a month, with other
  sales to people beside it: counted twice;
- a month from two programs, each with all its invoices on one day, but not on the same day (the rents on the 1st in one,
  on the 2nd in the other): counted twice;
- a month from two programs that date the invoices differently, when many of the GSTINs have a wrong letter in one of
  them: counted twice in part of the cases;
- a list with one line for each customer, beside the invoices of only some of the shops it is made of: counted twice;
- more than eight others, of which the books have only some, but not all or all but one: counted twice;
- a till that cuts the tax off on every article, with more than about twenty articles a bill on average, beside the books:
  counted twice in part of the cases;
- a part of a busy shop's bills, at prices that come several times a day, picked by anything but days (its card sales),
  exported again with other numbers; half a month exported again with other numbers and also other dates or no GSTINs; the
  same sales on several registers on both sides (the bills of two shops, and the books in two halves of the month, each
  with a cash line for both): counted twice;
- a register whose documents were all cancelled or issued again since, beside the newer one: added to it, because it could
  as well be another branch's;
- two registers alike in every line, where an invoice to a registered customer under one number is really two supplies
  (two floors let to one bank for the same rent), which rule 46(b) forbids: counted once;
- a document whose date moved over the end of the month, on an older and a newer register: counted in both months, as with
  one register for each;
- two shops whose bills to consumers have the same numbers and are alike in every line on as many days as item 4b asks for (two
  bills a week come to more than six in a month): counted once.

(A register with its columns in another order is read: tests/scenarios/in/test_register_columns_in.py. One that Lodgr does not
recognise is a red flag on the return: tests/scenarios/test_documents_not_read.py. Both were decided on 2026-12-31. Registers that
do not fit are a red flag as well: tests/scenarios/in/test_documents_that_do_not_fit_in.py. So is a line whose Total is not the sum of its
amounts, though item 3 compares no Totals: tests/scenarios/in/test_register_totals_in.py.)
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import batched, combinations, permutations
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Firm,
    September,
    bring_to,
    expected,
    figures,
    get_return,
    golden_figure,
    in_document,
    lineage_name,
    project_figure,
    put_documents,
    request_draft,
    return_id_of,
    says_how_to_withdraw,
    seed_firm,
    sorted_refs,
    take_step,
    task_as,
    withdraw_ok,
)

GOLDEN = {f["field"]: golden_figure(f) for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
TABLES = expected(IN_DATASET, "table_3_1_several_registers.json")
COLUMNS = TABLES["columns"]
ROW_OF = {
    "Taxable": "3.1(a)",
    "Zero Rated": "3.1(b)",
    "Nil Rated": "3.1(c)",
    "Exempted": "3.1(c)",
    "Non-GST": "3.1(e)",
}
NO_ITC = ["document.purchase_register", "document.gstr2b"]  # the drafts here have sales registers only
Lines = list[str]


def _read(name: str) -> Lines:
    path = golden(IN_DATASET) / "documents" / f"sales_register_2026-09_{name}.csv"
    header, *lines = path.read_text(encoding="utf-8").splitlines()
    assert header == HEADER
    return lines


HEADER, *GOLDEN_LINES = in_document(SALES_REGISTER).decode().splitlines()
HOSUR, PEENYA, BOTH = _read("hosur-road"), _read("peenya"), _read("both-branches")
CASH = ",Walk-in customers (cash sales),Invoice"


def _file(lines: Iterable[str], eol: str = "\n") -> bytes:
    return "".join(f"{line}{eol}" for line in [HEADER, *lines]).encode()


def _change(lines: Lines, *changes: tuple[str, str]) -> Lines:
    """The register with these texts replaced, each found on exactly one line."""
    for old, new in changes:
        assert sum(old in line for line in lines) == 1, old
        lines = [line.replace(old, new) for line in lines]
    return lines


def _numbers(lines: Lines, change: Any) -> Lines:
    cells = [line.split(",") for line in lines]
    return [",".join([*c[:3], change(c[3]), *c[4:]]) for c in cells]


def _saved_by_a_spreadsheet(lines: Lines) -> bytes:
    """Saved again: a byte order mark, every cell quoted, no trailing zeros, no leading zero of a State code, spaces around
    the numbers, the customers in other letters, the lines the other way round."""
    out = []
    for line in reversed(lines):
        gstin, name, kind, number, date, place, supply, *money = line.split(",")
        money = [f"{Decimal(v):f}".rstrip("0").rstrip(".") if Decimal(v) else "0" for v in money]
        cells = [
            f" {gstin.lower()}",
            name.upper(),
            kind,
            f" {number} ",
            date,
            place.lstrip("0"),
            supply,
            *money,
        ]
        out.append(",".join(f'"{cell}"' for cell in cells))
    return b"\xef\xbb\xbf" + _file(out, "\r\n")


SEPTEMBER = ("2026-09-01", "2026-09-30")


@dataclass(frozen=True)
class Drafted:
    """The return of one client of its own for ``period``, drafted from ``files``, uploaded in this order."""

    files: dict[str, bytes]
    firm: Firm
    task: dict[str, Any]
    ret: dict[str, Any]
    period: tuple[str, str] = SEPTEMBER

    def named(self) -> list[str]:
        """What Table 3.1 lacks, a register by its file name."""
        return [
            self.firm.files.get(m.removeprefix("document:"), m)
            for m in self.ret["missing"]
            if m not in NO_ITC
        ]

    def table(self) -> dict[str, Any]:
        return {field: f for field, f in figures(self.ret).items() if field.startswith("3.1")}

    def findings(self) -> list[dict[str, Any]]:
        """``register_findings`` with file names in the lineage. Each has a suggested fix, which is checked and left out. So is
        ``in_common``, which has a case of its own (ISS-0134)."""
        found = self.task["result"]["data"].get("register_findings") or []
        private = [
            cell for raw in self.files.values() for cell in re.findall(rb"\b[0-9A-Z]{15}\b|ZZZ \w+", raw)
        ]
        said = json.dumps(found) + self.task["summary"]
        assert [p for p in private if p.decode() in said] == [], "a customer in a finding or the summary"
        for f in found:
            assert isinstance(f.get("suggested_fix"), str) and f["suggested_fix"].strip(), f
        out = [{k: v for k, v in f.items() if k not in ("suggested_fix", "in_common")} for f in found]
        refs = [sorted_refs([lineage_name(r, self.firm.files) for r in f["lineage"]]) for f in found]
        return sorted(({**f, "lineage": r} for f, r in zip(out, refs, strict=True)), key=json.dumps)

    def sentence(self, *words: str) -> str:
        """The part of the task's summary with all these words, or nothing."""
        parts = re.split(r"(?<=[.;:])\s+", self.task["summary"])
        return " ".join(p for p in parts if all(w in p.lower() for w in words))


class Clients:
    """Clients of the golden firm, one for each set of files, in one app."""

    def __init__(self, h: Harness) -> None:
        self.h, self.firm, self.count = h, seed_firm(h, IN_DATASET, PEOPLE_IN), 0

    def draft(
        self,
        files: dict[str, bytes],
        period: tuple[str, str] = SEPTEMBER,
        gstin: str | None = "29ZZZFN4321K1ZH",
    ) -> Drafted:
        """The return of a new client, who has this GSTIN on record."""
        self.count += 1
        client_id = f"in-ret-branches-{self.count}"
        self.h.seed_client(self.firm.tenant_id, client_id, "ZZZ Narmada", "in", gstin)
        firm = replace(self.firm, client_id=client_id, files={})
        for part in batched(files.items(), 90):  # each makes two tasks, and ``drain`` runs 200 at a time
            put_documents(self.h, firm, dict(part))
        return self._drafted(files, firm, period)

    def _drafted(self, files: dict[str, bytes], firm: Firm, period: tuple[str, str]) -> Drafted:
        task = request_draft(self.h, firm.preparer, firm, "GSTR-3B", *period)
        return Drafted(files, firm, task, get_return(self.h, firm.preparer, return_id_of(task)), period)

    def without(self, d: Drafted, names: Iterable[str]) -> Drafted:
        """The return of ``d``, drafted again after these of its files were withdrawn."""
        for document_id, name in d.firm.files.items():
            if name in names:
                withdraw_ok(
                    self.h, d.firm.manager, d.firm.client_id, document_id, "These sales are on others too"
                )
        left = {name: raw for name, raw in d.files.items() if name not in names}
        return self._drafted(left, d.firm, d.period)

    def also(self, d: Drafted, files: dict[str, bytes]) -> Drafted:
        """The return of ``d``, drafted again after these files were uploaded as well."""
        put_documents(self.h, d.firm, files)
        return self._drafted({**d.files, **files}, d.firm, d.period)

    def every_order(self, files: dict[str, bytes]) -> list[Drafted]:
        return [self.draft({name: files[name] for name in order}) for order in permutations(files)]


@pytest.fixture
def clients(harness: Harness) -> Clients:
    return Clients(harness)


def _at(name: str, *lines: int) -> list[dict[str, str]]:
    return [{"file": name, "locator": f"line:{n}"} for n in lines]


def _finding(name: str, *lineage: list[dict[str, str]], **extra: Any) -> dict[str, Any]:
    return {"finding": name, **extra, "lineage": sorted_refs([ref for refs in lineage for ref in refs])}


def _differs(number: str, *lineage: list[dict[str, str]]) -> dict[str, Any]:
    return _finding("document_differs", *lineage, document_type="invoice", document_number=number)


def _of_september(files: dict[str, bytes]) -> list[tuple[str, int, list[str]]]:
    return [
        (name, n, row)
        for name, raw in files.items()
        for n, row in enumerate(csv.reader(raw.decode("utf-8-sig").splitlines()), start=1)
        if n > 1 and row[4].endswith("-09-2026")
    ]


def _by_field(table: dict[str, list[str]]) -> dict[str, str]:
    return {f"{row}.{c}": a for row, amounts in table.items() for c, a in zip(COLUMNS, amounts, strict=True)}


def _amounts(ret: dict[str, Any]) -> dict[str, list[str]]:
    figs = figures(ret)
    return {row: [figs[f"{row}.{column}"]["amount"] for column in COLUMNS] for row in TABLES["peenya"]}


def _is_table(d: Drafted, table: dict[str, list[str]]) -> None:
    """Exactly this Table 3.1, each document's lines cited once, from the first upload that has it, and nothing missing."""
    assert d.named() == [], f"Table 3.1 is unknown: {d.task['summary']}"
    first: dict[tuple[str, str], str] = {}
    cited: dict[str, list[dict[str, str]]] = {row: [] for row in table}
    for name, n, row in _of_september(d.files):
        if first.setdefault((row[2], row[3].strip().upper()), name) == name:
            cited[ROW_OF[row[6]]] += _at(name, n)
    got = {field: project_figure(f, d.firm.files) for field, f in d.table().items()}
    want = {}
    for field, amount in _by_field(table).items():
        same = dict.fromkeys(("amount", "computed_amount", "exact_amount"), amount)
        want[field] = {**GOLDEN[field], **same, "lineage": sorted_refs(cited[field[:6]])}
    assert got == want


def _is_unknown(d: Drafted, names: Iterable[str]) -> None:
    """No figure in Table 3.1, these registers named, and the one who reads only the summary knows what to do."""
    assert {(f["status"], f["amount"], f["computed_amount"]) for f in d.table().values()} == {
        ("unknown", None, None)
    }, f"Table 3.1 has a figure: {[f['amount'] for f in d.table().values()]}"
    names = list(names)
    assert d.named() == [name for name in d.files if name in names]
    assert d.ret["outcome"] == "unknown"
    assert re.search(rf"\b{len(names)}\b", d.sentence("sales register")), d.task["summary"]
    assert "withdraw" in d.task["summary"].lower()
    fixes = [f["suggested_fix"].lower() for f in d.task["result"]["data"]["register_findings"]]
    assert fixes and all("withdraw" in fix for fix in fixes)


# -- separate registers, copies, and a part beside the whole --------------------------------------


def test_separate_sales_registers_add_up(clients: Clients) -> None:
    """Golden: README 1. Two branches with invoice series of their own: 3.1(a) taxable 2,20,000.00 + 92,345.60 = 3,12,345.60,
    IGST 20,000.00, CGST = SGST 7,200.00 + 8,311.10 = 15,511.10; 3.1(b) 75,000.00 from one branch; 3.1(c) 9,500.00 and
    3.1(e) 2,250.00 from the other. August's and October's lines stay out. In either order, each figure citing the lines of
    both; the summary says that there were two registers, and there is nothing to report. Source: the user's decision."""
    for d in clients.every_order({"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA)}):
        _is_table(d, TABLES["both-branches"])
        assert d.findings() == []
        assert re.search(r"\b2\b", d.sentence("sales registers")), d.task["summary"]


def test_golden_register_in_two_parts_gives_the_golden_draft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (expected/gstr3b_draft.json). Lines 2 to 5 of the golden register in one file and lines 6 to 11
    in another, with the golden purchase register and GSTR-2B: every figure of the draft is the golden one, 4(A)(5) too,
    and nothing is missing. Source: the user's decision."""
    parts = {"sales-1.csv": _file(GOLDEN_LINES[:4]), "sales-2.csv": _file(GOLDEN_LINES[4:])}
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    put_documents(harness, firm, parts | {n: in_document(n) for n in (PURCHASE_REGISTER, GSTR2B)})
    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    ret = get_return(harness, firm.preparer, return_id_of(task))
    assert (ret["outcome"], ret["missing"]) == ("ok", [])
    place = {
        f"line:{n}": _at("sales-1.csv", n)[0] if n < 6 else _at("sales-2.csv", n - 4)[0] for n in range(2, 12)
    }
    for field, f in figures(ret).items():
        cited = [place[r["locator"]] if r["file"] == SALES_REGISTER else r for r in GOLDEN[field]["lineage"]]
        assert project_figure(f, firm.files) == GOLDEN[field] | {"lineage": sorted_refs(cited)}


@pytest.mark.parametrize(
    "again",
    [_file(HOSUR, "\r\n"), _saved_by_a_spreadsheet(HOSUR), _file(HOSUR)],
    ids=["line-endings", "saved-by-a-spreadsheet", "same-bytes"],
)
def test_sales_register_saved_again_counts_once(clients: Clients, again: bytes) -> None:
    """Golden: README 2. Hosur Road's register, a copy of it, and Peenya's, in each order: the sum of the two branches, not
    3.1(a) 5,32,345.60 with the first counted twice. The lines set aside are reported and the summary says that 4 documents
    were counted once; a copy that is the same byte for byte is not mentioned. Sources: the user's decision; CGST Rules rule
    46(b)."""
    for d in clients.every_order(
        {"hosur.csv": _file(HOSUR), "again.csv": again, "peenya.csv": _file(PEENYA)}
    ):
        _is_table(d, TABLES["both-branches"])
        second = max(("hosur.csv", "again.csv"), key=list(d.files).index)
        aside = [n for name, n, _ in _of_september(d.files) if name == second]
        if again == _file(HOSUR):
            assert d.findings() == []
        else:
            assert d.findings() == [_finding("repeated_documents", _at(second, *aside))]
            assert re.search(r"\b4\b", d.sentence("once")), d.task["summary"]


def test_branches_and_the_whole_month_count_once(clients: Clients) -> None:
    """Golden: README 3. The registers of both branches and the head office's of the whole month, in each order. The month has
    exactly what the two have together, so whichever is right the figures are the same. Sources: as above."""
    files = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA), "month.csv": _file(BOTH)}
    for d in clients.every_order(files):
        _is_table(d, TABLES["both-branches"])
        [repeated] = d.findings()
        assert (repeated["finding"], len(repeated["lineage"])) == ("repeated_documents", 11)


def test_numbers_in_small_letters_are_the_same_documents(clients: Clients) -> None:
    """Golden: README 2. A copy of Hosur Road's register with every number in small letters: counted once, as the user decided for
    purchases (ISS-0069), with the note that says so for each of the 4 documents. Source: GSTN advisory of 4 April 2025."""
    for d in clients.every_order({"hosur.csv": _file(HOSUR), "small.csv": _file(_numbers(HOSUR, str.lower))}):
        _is_table(d, TABLES["hosur-road"])
        change = 1 if next(iter(d.files)) == "hosur.csv" else -1
        [written, repeated] = d.findings()
        assert repeated == _finding("repeated_documents", _at(list(d.files)[1], *range(2, 7)))
        documents = [
            {"document_type": "invoice", "register": [n, n.lower()][::change]}
            for n in ("HSR/0101", "HSR/0102", "HSR/0103", "HSR/CASH/09")
        ]
        assert sorted(written.pop("documents"), key=json.dumps) == sorted(documents, key=json.dumps)
        both = [*_at("hosur.csv", *range(2, 7)), *_at("small.csv", *range(2, 7))]
        assert written == _finding("number_written_differently", both)


def test_only_lines_of_the_month_are_compared(clients: Clients) -> None:
    """Golden: README 2. Hosur Road's September again on a register of the quarter, where its August invoice has another amount
    and August and October have one more each: September is the same on both and counts once. A register with October's
    lines only is neither used nor named. Source: CLAUDE.md non-negotiable 4."""
    other = _change(
        HOSUR, ("10000.00,0.00,900.00,900.00,0.00,11800.00", "9000.00,0.00,810.00,810.00,0.00,10620.00")
    )
    more = [HOSUR[-1].replace("HSR/0099", "HSR/0098"), HOSUR[0].replace("02-09-2026", "02-10-2026")]
    october = [line for line in PEENYA if "-10-2026" in line]
    files = {"hosur.csv": _file(HOSUR), "quarter.csv": _file([*more, *other]), "october.csv": _file(october)}
    _is_table(clients.draft(files), TABLES["hosur-road"])


# -- registers that contradict each other ----------------------------------------------------------

_YAMUNA = "07ZZZCY4040N1ZC,ZZZ Yamuna Fittings,Invoice,HSR/0102,04-09-2026,07,Taxable"
CLASHES: dict[str, tuple[str, str]] = {
    "customer": ("29ZZZCT7007G1ZL,ZZZ Tungabhadra Builders,Invoice,HSR/0101", "29ZZZCB1010K1ZB,ZZZ Bhadra Interiors,Invoice,HSR/0101"),
    "date": ("HSR/0101,02-09-2026", "HSR/0101,03-09-2026"),
    "place-of-supply": ("HSR/0101,02-09-2026,29", "HSR/0101,02-09-2026,33"),
    "supply-type": ("29,Zero Rated,75000.00", "29,Exempted,75000.00"),
    "taxable-value": ("Taxable,60000.00", "Taxable,60000.01"),
    "igst": ("40000.00,2000.00,", "40000.00,2000.01,"),
    "cgst": ("60000.00,0.00,5400.00,5400.00,0.00", "60000.00,0.00,5400.01,5400.00,0.00"),
    "sgst": ("60000.00,0.00,5400.00,5400.00,0.00", "60000.00,0.00,5400.00,5400.01,0.00"),
    "cess": ("60000.00,0.00,5400.00,5400.00,0.00", "60000.00,0.00,5400.00,5400.00,0.01"),
}  # fmt: skip


def test_sales_registers_that_disagree_are_unknown(clients: Clients) -> None:
    """Golden: README 4. Hosur Road's register and one that differs in one cell of one invoice, for each column that is
    compared: which one is right is for the firm to say, so there is no figure and both are named, but not Peenya's, which
    fits with either. The finding shows the invoice's lines on both. Sources: rule 46(b); non-negotiable 5."""
    for column, change in CLASHES.items():
        files = {
            "hosur.csv": _file(HOSUR),
            "peenya.csv": _file(PEENYA),
            "other.csv": _file(_change(HOSUR, change)),
        }
        d = clients.draft(files if len(column) % 2 else dict(reversed(files.items())))
        _is_unknown(d, ["hosur.csv", "other.csv"])
        [n] = [n for n, line in enumerate(HOSUR, start=2) if change[0] in line]
        number, lines = HOSUR[n - 2].split(",")[3], (3, 4) if n in (3, 4) else (n,)
        assert d.findings() == [_differs(number, _at("hosur.csv", *lines), _at("other.csv", *lines))], column


def test_an_invoice_on_more_lines_of_one_register_is_a_disagreement(clients: Clients) -> None:
    """Golden: README 4. HSR/0102 has two lines, for two rates. A register that has only the first of them, or one that has
    HSR/0101 twice, says something else of that invoice: no figure. Sources: as above."""
    for lines, number, here, there in (
        ([line for line in HOSUR if "40000.00,2000.00" not in line], "HSR/0102", (3, 4), (3,)),
        ([*HOSUR, HOSUR[0]], "HSR/0101", (2,), (2, 8)),
    ):
        for d in clients.every_order({"hosur.csv": _file(HOSUR), "other.csv": _file(lines)}):
            _is_unknown(d, d.files)
            assert d.findings() == [_differs(number, _at("hosur.csv", *here), _at("other.csv", *there))]


def test_two_branches_that_use_the_same_numbers_are_unknown(clients: Clients) -> None:
    """Golden: README 5. Both branches number their invoices from HSR/0101 on. Rule 46(b): a number is "unique for a financial
    year", so one number for two sales is a mistake in one of the registers, or in the books, and nothing tells which. Taking
    them for one sale would leave out Peenya's CGST and SGST of 5,611.10 each. No figure, both named, and a finding for each
    of the two numbers."""
    clash = _change(PEENYA, ("PNY/0101", "HSR/0101"), ("PNY/0102", "HSR/0102"))
    for d in clients.every_order({"hosur.csv": _file(HOSUR), "peenya.csv": _file(clash)}):
        _is_unknown(d, d.files)
        assert d.findings() == [
            _differs("HSR/0101", _at("hosur.csv", 2), _at("peenya.csv", 2)),
            _differs("HSR/0102", _at("hosur.csv", 3, 4), _at("peenya.csv", 3)),
        ]


# -- one register lacks documents of the other ------------------------------------------------------


def test_shorter_register_beside_the_full_one_is_unknown(clients: Clients) -> None:
    """Golden: README 6. Hosur Road's register with and without HSR/0103 of 18 September, in either order: the invoice was
    booked after the first export, or it was cancelled and the older export still has it. 3.1(b) is 75,000.00 or 0.00, and
    the files do not say which. Source: CLAUDE.md non-negotiable 5."""
    without = [line for line in HOSUR if "HSR/0103" not in line]
    for d in clients.every_order({"full.csv": _file(HOSUR), "shorter.csv": _file(without)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_finding("not_on_every_register", _at("full.csv", 5))]


def test_part_beside_the_whole_needs_the_other_parts(clients: Clients) -> None:
    """Golden: README 6. The month of both branches with one or both of the branches' registers. With Hosur Road's only,
    Peenya's 6 lines are on one file and not on the other: unknown. With both, but PNY/0102 cancelled and gone from the
    month, whichever comes first: unknown, naming Peenya's and the month's, which do not fit, and not Hosur Road's, whose
    documents the month has. Source: as above."""
    for d in clients.every_order({"hosur.csv": _file(HOSUR), "month.csv": _file(BOTH)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_finding("not_on_every_register", _at("month.csv", 4, 8, 10, 11, 12, 13))]
    month = [line for line in BOTH if "PNY/0102" not in line]
    files = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA), "month.csv": _file(month)}
    for d in clients.every_order(files):
        _is_unknown(d, ["peenya.csv", "month.csv"])
        assert d.findings() == [_finding("not_on_every_register", _at("peenya.csv", 3))]


def test_two_shorter_registers_do_not_prove_the_full_one(clients: Clients) -> None:
    """Golden: README 6. The month of both branches, once without HSR/0103 and once without PNY/0102, and the full one. Each missing
    document is on two of the three; but the two shorter ones have the rest in common, so they are not parts of a month
    but states of it, and either document may have been cancelled. All three are named. Source: as above."""
    full = {"no-hsr.csv": "HSR/0103", "no-pny.csv": "PNY/0102", "full.csv": "none"}
    d = clients.draft({name: _file(x for x in BOTH if number not in x) for name, number in full.items()})
    _is_unknown(d, d.files)
    lines = [_at("no-hsr.csv", 7), _at("no-pny.csv", 7), _at("full.csv", 7, 8)]
    assert d.findings() == [_finding("not_on_every_register", *lines)]


def test_month_in_two_sets_of_registers_is_unknown(clients: Clients) -> None:
    """Golden: README 6. The month by branch, Hosur Road and Peenya, and once more by half, to the 15th and from the 16th. Every
    sale is on two of the four files, but none of them has all that another has: no figure, all four named, with all their
    lines of September. When the two halves are withdrawn, or the two branches, the return has both branches: 3.1(a)
    3,12,345.60 / 20,000.00 / 15,511.10 / 15,511.10 / 0.00. Source: the user's decision of 2026-12-31 (item 5)."""
    month = [line for line in BOTH if "-09-2026" in line]
    early = [line for line in month if line.split(",")[4] <= "15-09-2026"]
    halves = {"to-15.csv": _file(early), "from-16.csv": _file(month[len(early) :])}
    branches = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA)}
    for kept, withdrawn in ((branches, halves), (halves, branches)):
        d = clients.draft(kept | withdrawn)
        _is_unknown(d, d.files)
        lines = [_at(name, n) for name, n, _ in _of_september(d.files)]
        assert d.findings() == [_finding("not_on_every_register", *lines)]
        _is_table(clients.without(d, withdrawn), TABLES["both-branches"])


# -- what a person has to see in the findings (item 12, ISS-0134) ----------------------------------


def _told(d: Drafted, name: str) -> list[dict[str, Any]]:
    """The findings of this name as the task has them."""
    return [f for f in d.task["result"]["data"]["register_findings"] if f["finding"] == name]


def _in_common(d: Drafted) -> list[dict[str, Any]]:
    """What ``not_on_every_register`` says that two registers have in common, with file names."""
    [finding] = _told(d, "not_on_every_register")
    entries = finding.get("in_common", [])
    return [{**entry, "registers": [d.firm.files[i] for i in entry["registers"]]} for entry in entries]


def _both_have(one: str, other: str, documents: int, *first: str) -> dict[str, Any]:
    numbers = [{"document_type": "invoice", "document_number": number} for number in first]
    return {"registers": [one, other], "documents": documents, "first": numbers}


def test_the_finding_names_what_the_registers_have_in_common(clients: Clients) -> None:
    """Golden: README 6a. Hosur Road's HSR/0101 is on Peenya's register as well, in small letters: that one document is named, as the
    register uploaded first writes it. Hosur Road, Peenya and the month of both without PNY/0102: only the last two do not fit, and they have
    five documents in common. The month by branch and by half: four times two registers that do not fit, with 2, 2, 1 and 5. Source: item 12."""
    by_mistake = HOSUR[0].replace("HSR/0101", "hsr/0101")
    for d in clients.every_order({"hosur.csv": _file(HOSUR), "peenya.csv": _file([*PEENYA, by_mistake])}):
        first, second = d.files
        number = "HSR/0101" if first == "hosur.csv" else "hsr/0101"
        assert _in_common(d) == [_both_have(first, second, 1, number)]

    branches = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA)}
    on_the_30th = ("PNY/CASH/09", "PNY/NIL/09", "PNY/EXM/09", "PNY/NGS/09")
    d = clients.draft(branches | {"month.csv": _file(line for line in BOTH if "PNY/0102" not in line)})
    assert _in_common(d) == [_both_have("peenya.csv", "month.csv", 5, "PNY/0101", *on_the_30th)]

    month = [line for line in BOTH if "-09-2026" in line]
    early = [line for line in month if line.split(",")[4] <= "15-09-2026"]
    d = clients.draft(branches | {"to-15.csv": _file(early), "from-16.csv": _file(month[len(early) :])})
    assert _in_common(d) == [
        _both_have("hosur.csv", "to-15.csv", 2, "HSR/0101", "HSR/0102"),
        _both_have("hosur.csv", "from-16.csv", 2, "HSR/0103", "HSR/CASH/09"),
        _both_have("peenya.csv", "to-15.csv", 1, "PNY/0101"),
        _both_have("peenya.csv", "from-16.csv", 5, "PNY/0102", *on_the_30th),
    ]


def test_no_more_than_100_findings_of_a_kind_are_listed(clients: Clients) -> None:
    """Golden: counted here. A register of 118 bills, and the same the other way round with "29-Karnataka" for "29" in all but the first,
    and one bill more: 117 documents differ, of which 100 are listed, HSR/0002 to HSR/0101, and 17 are not. (HSR/0002 goes on with a NUL
    and sixty digits, of which a finding shows what item 12 says.) Thirteen shops have HSR/0001 as well, each beside a bill of its own. So each
    two of these 15 registers have a document in common and do not fit: 105 times, 100 listed and 5 not. The first two have 118 in
    common, of which ten are named. Of the sixteenth register, which has only HSR/0118 with another amount, no finding is listed, and it is
    named as missing like the others. Source: item 12."""
    numbers = [f"HSR/{n:04d}" for n in range(1, 120)]
    numbers[1] += "\x00" + "7" * 60
    bills = [_to(BUILDERS, number, 1 + n % 28, 1000 + n) for n, number in enumerate(numbers, start=1)]
    numbers[1] = numbers[1].replace("\x00", "\ufffd")[:64]  # as a finding shows it
    elsewhere = [bill.replace(",29,", ",29-Karnataka,") for bill in bills[1:118]]
    shops = {
        f"shop-{n}.csv": [bills[0], _to(BUILDERS, f"SHOP/{n}", 29, 2000 + 100 * n)] for n in range(1, 14)
    }
    alike = {"first.csv": bills[:118], "second.csv": [bills[118], *elsewhere[::-1], bills[0]], **shops}
    last = {"last.csv": [_to(BUILDERS, "HSR/0118", 7, 9000)]}
    d = clients.draft({name: _file(lines) for name, lines in (alike | last).items()})
    _is_unknown(d, d.files)

    differ = _told(d, "document_differs")
    assert [f["document_number"] for f in differ] == numbers[1:101]
    assert re.search(r"\b17\b", differ[-1]["suggested_fix"]), differ[-1]["suggested_fix"]
    assert re.search(r"\b117\b", d.task["summary"]), d.task["summary"]

    pairs = [_both_have(one, other, 1, "HSR/0001") for one, other in combinations(alike, 2)]
    assert _in_common(d) == [_both_have("first.csv", "second.csv", 118, *numbers[:10]), *pairs[1:100]]
    [lacking] = _told(d, "not_on_every_register")
    assert re.search(r"\b5\b", lacking["suggested_fix"]), lacking["suggested_fix"]


# -- registers that have only cash sales in common ------------------------------------------------


@pytest.mark.parametrize("label", ["CASH/09", ""], ids=["same-name", "no-number"])
def test_cash_sales_under_one_name_are_unknown(clients: Clients, label: str) -> None:
    """Golden: README 7. Both branches write their cash sales of the month as CASH/09, or without a number, and have nothing else in
    common. 20,000.00 and 30,000.00 may be two shops, or one total and its correction. And 20,000.00 on both may be one
    amount or two: counted once the tax could be 3,600.00 too low, counted twice as much too high. No figure either way.
    Sources: rule 46(b), which is about invoices and not about a total; non-negotiable 5."""
    hosur = _change(HOSUR, ("HSR/CASH/09", label))
    peenya = _change(PEENYA, ("PNY/CASH/09", label))
    for d in clients.every_order({"hosur.csv": _file(hosur), "peenya.csv": _file(peenya)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_differs(label, _at("hosur.csv", 6), _at("peenya.csv", 4))]
    alike = _change(
        peenya, ("30000.00,0.00,2700.00,2700.00,0.00,35400.00", "20000.00,0.00,1800.00,1800.00,0.00,23600.00")
    )
    d = clients.draft({"hosur.csv": _file(hosur), "peenya.csv": _file(alike)})
    _is_unknown(d, d.files)
    assert d.findings() == [_finding("perhaps_one_sale", _at("hosur.csv", 6), _at("peenya.csv", 4))]


def test_register_of_cash_sales_uploaded_again_is_unknown(clients: Clients) -> None:
    """Golden: README 7. A register with nothing but a line of rent, and the same again: saved with other line endings, with
    ``URP`` for the unregistered customer on both, or the same byte for byte. Two shops let at one rent give the same two files as one
    register uploaded twice: no figure, both uploads named. Beside it, a branch with a file of its own is not named.
    With an invoice of October to a registered customer in it, the same file twice can only be one register: 15,000.00
    and 1,350.00 count once. Sources: as above."""
    rent = [f"{CASH},RENT/09,30-09-2026,29,Taxable,15000.00,0.00,1350.00,1350.00,0.00,17700.00"]
    urp = [f"URP{rent[0]}"]
    for first, again in (
        (_file(rent), _file(rent, "\r\n")),
        (_file(urp), _file(urp, "\r\n")),
        (_file(rent), _file(rent)),
    ):
        d = clients.draft({"shop-1.csv": first, "peenya.csv": _file(PEENYA), "shop-2.csv": again})
        _is_unknown(d, ["shop-1.csv", "shop-2.csv"])
        assert d.findings() == [_finding("perhaps_one_sale", _at("shop-1.csv", 2), _at("shop-2.csv", 2))]
    same = _file([*rent, HOSUR[0].replace("02-09-2026", "02-10-2026")])
    d = clients.draft({"shop-1.csv": same, "shop-2.csv": same})
    zero = ["0.00"] * 5
    a = ["15000.00", "0.00", "1350.00", "1350.00", "0.00"]
    _is_table(d, {"3.1(a)": a, "3.1(b)": zero, "3.1(c)": zero, "3.1(e)": zero})


# -- shops that sell to consumers: bills with numbers, but without a customer GSTIN ------------------


def _cash(number: str, day: int, taxable: int) -> str:
    tax = Decimal(taxable) * 9 / 100
    return f"{CASH},{number},{day:02d}-09-2026,29,Taxable,{taxable}.00,0.00,{tax:.2f},{tax:.2f},0.00,{taxable + 2 * tax:.2f}"


# Nine bills at three prices. By day: 250, 400, 1,000, 650, 800 and 1,250, together 4,350.00.
_SOLD = [(3, 250), (5, 400), (9, 1000), (12, 250), (12, 400), (18, 400), (18, 400), (23, 1000), (23, 250)]
SHOP = [_cash(f"{n}", day, taxable) for n, (day, taxable) in enumerate(_SOLD, start=1)]


def test_consumer_bills_on_six_days_prove_one_register(clients: Clients) -> None:
    """Golden: README 11. A shop that sells to consumers only: nine bills at three prices, whose days come to six different totals.
    The register and a copy of it count once, in each order and beside Hosur Road's; the same file twice as well, without a
    word; and so do the shop's, Hosur Road's and the month of both. 3.1(a) taxable 2,20,000.00 + 4,350.00 = 2,24,350.00, CGST
    = SGST 7,200.00 + 391.50 = 7,591.50. The bills need no numbers for it. Source: item 4b above."""
    table = TABLES["hosur-road"] | {"3.1(a)": ["224350.00", "20000.00", "7591.50", "7591.50", "0.00"]}
    shop, hosur = _file(SHOP), _file(HOSUR)
    for d in clients.every_order(
        {"shop.csv": shop, "again.csv": _saved_by_a_spreadsheet(SHOP), "hosur.csv": hosur}
    ):
        _is_table(d, table)
        second = max(("shop.csv", "again.csv"), key=list(d.files).index)
        assert d.findings() == [_finding("repeated_documents", _at(second, *range(2, 11)))]
        assert re.search(r"\b9\b", d.sentence("once")), d.task["summary"]
    d = clients.draft({"shop.csv": shop, "hosur.csv": hosur, "shop-2.csv": shop})
    _is_table(d, table)
    assert d.findings() == []
    _is_table(
        clients.draft({"month.csv": _file([*SHOP, *HOSUR]), "shop.csv": shop, "hosur.csv": hosur}), table
    )
    blank = _numbers(SHOP, lambda _: "")
    d = clients.draft({"hosur.csv": hosur, "shop.csv": _file(blank), "again.csv": _file(blank, "\r\n")})
    assert (d.named(), _amounts(d.ret)) == ([], table)


def test_fewer_different_days_of_consumer_bills_prove_nothing(clients: Clients) -> None:
    """Golden: README 12. Not enough to tell a copy from a second shop that numbers its bills alike: the nine bills, but with
    1,000.00 on the 23rd as on the 9th, so five different totals on six days; and the rents of a building with seven flats,
    seven amounts on one day. Counted once, the tax of a second building could be missing. The rents are unknown also when
    the same file comes twice. With a bill of October in it, 700.00, a sixth total, the shop's same file twice is one
    file, but a copy of it is not proved by September. Source: CLAUDE.md non-negotiable 5."""
    five = SHOP[:-1]
    rents = [_cash(f"{flat}", 1, 4000 + 1000 * flat) for flat in range(1, 8)]
    for lines, again in ((five, _file(five, "\r\n")), (rents, _file(rents, "\r\n")), (rents, _file(rents))):
        d = clients.draft({"one.csv": _file(lines), "hosur.csv": _file(HOSUR), "two.csv": again})
        _is_unknown(d, ["one.csv", "two.csv"])
        both = [_at(name, *range(2, len(lines) + 2)) for name in ("one.csv", "two.csv")]
        assert d.findings() == [_finding("perhaps_one_sale", *both)]
    longer = [*five, _cash("9", 2, 700).replace("02-09-2026", "02-10-2026")]
    _is_unknown(
        clients.draft({"one.csv": _file(longer), "two.csv": _file(longer, "\r\n")}), ["one.csv", "two.csv"]
    )
    d = clients.draft({"one.csv": _file(longer), "two.csv": _file(longer)})
    assert (d.named(), _amounts(d.ret)["3.1(a)"]) == ([], ["4100.00", "0.00", "369.00", "369.00", "0.00"])


def test_only_the_bills_in_common_prove_one_register(clients: Clients) -> None:
    """Golden: README 12. Two shops with bills of their own on more than six days, and one line ``CASH/09`` of 20,000.00 on both:
    that line is all they have in common, and it proves nothing. And the nine bills beside the same and a tenth: one register, but
    in two states, so the tenth is named and there is no figure. Source: as above."""
    line = _cash("CASH/09", 30, 20000)
    other = [_cash(f"M-{n}", day + 1, taxable + 70) for n, (day, taxable) in enumerate(_SOLD, start=1)]
    d = clients.draft({"one.csv": _file([*SHOP, line]), "two.csv": _file([*other, line])})
    _is_unknown(d, d.files)
    assert d.findings() == [_finding("perhaps_one_sale", _at("one.csv", 11), _at("two.csv", 11))]
    more = [*SHOP, _cash("10", 26, 400)]
    for d in clients.every_order({"nine.csv": _file(SHOP), "ten.csv": _file(more)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_finding("not_on_every_register", _at("ten.csv", 11))]


# -- one sale under two numbers ---------------------------------------------------------------------


BILLS = [_cash("0041", 5, 1000), _cash("0042", 12, 2000), _cash("0043", 19, 3000), _cash("0044", 26, 4000)]
_SAME_SALE = HOSUR[0].replace("HSR/0101", "PNY/0103")
SIGNS: dict[str, tuple[Lines, Lines, list[int], list[int]]] = {
    # the two registers, and the lines of each that show the sign
    "zeros-gone": (
        BILLS,
        [_cash("41", 5, 1000), _cash("43", 19, 3300), _cash("45", 27, 500)],
        [2, 4],
        [2, 3],
    ),
    "spaces": (
        [*HOSUR, _cash("HSR/BILL/7", 8, 700)],
        [*PEENYA, _cash("HSR / BILL / 07", 9, 900)],
        [8],
        [9],
    ),
    "same-customer-and-amounts": (HOSUR, [*PEENYA, _SAME_SALE], [2], [9]),
    "half-of-the-lines": (
        BILLS,
        [_cash("X-1", 5, 1000), _cash("X-2", 12, 2000), _cash("X-3", 19, 3500), _cash("X-4", 26, 4500), _cash("X-5", 27, 100)],
        [2, 3],
        [2, 3],
    ),
    "bills-and-their-total": (
        [HOSUR[0], *BILLS],
        [PEENYA[0], _cash("COUNTER/09", 30, 10000)],
        [3, 4, 5, 6],
        [3],
    ),
}  # fmt: skip


@pytest.mark.parametrize("sign", list(SIGNS))
def test_one_sale_under_two_numbers_is_unknown(clients: Clients, sign: str) -> None:
    """Golden: README 8. Two registers without a common number, and something that shows that they may have sales in common all the
    same: 0041 and 41, as a spreadsheet makes of it; a number with spaces; one customer, day and amount under two numbers;
    2 of the 4 cash bills of one also on the other; the bills of a counter and their total of 10,000.00 in one line. Added up,
    the tax could be too high. Source: CLAUDE.md non-negotiable 5."""
    one, other, here, there = SIGNS[sign]
    for d in clients.every_order({"one.csv": _file(one), "other.csv": _file(other)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_finding("perhaps_one_sale", _at("one.csv", *here), _at("other.csv", *there))]


def test_sales_that_only_look_alike_are_added(clients: Clients) -> None:
    """Golden: README 9. The branches' registers with sales that have something in common, but not enough for a sign: a cash bill of
    1,000.00 on the same day in both, and Hosur Road has it twice in its one register; Tungabhadra Builders again for
    60,000.00, but on the 3rd; and on the 2nd, but for 60,000.01. Added: 3.1(a) taxable 3,12,345.60 + 3 x 1,000.00 + 60,000.00 +
    60,000.01 = 4,35,345.61, CGST = SGST 15,511.10 + 3 x 90.00 + 2 x 5,400.00 = 26,581.10. And two branches whose cash sales
    are 10,000.00 each at different rates, or 0.00 each: added as well. Source: the user's decision."""
    another_day = _SAME_SALE.replace("02-09-2026", "03-09-2026")
    another_amount = _SAME_SALE.replace("PNY/0103", "PNY/0104").replace(
        "Taxable,60000.00", "Taxable,60000.01"
    )
    hosur = [*HOSUR, _cash("HSR/BILL/1", 8, 1000), _cash("HSR/BILL/1", 8, 1000)]
    peenya = [*PEENYA, _cash("PNY/BILL/1", 8, 1000), another_day, another_amount]
    table = TABLES["both-branches"] | {"3.1(a)": ["435345.61", "20000.00", "26581.10", "26581.10", "0.00"]}
    for d in clients.every_order({"hosur.csv": _file(hosur), "peenya.csv": _file(peenya)}):
        _is_table(d, table)
        assert d.findings() == []
    at_5 = f"{CASH},PNY/CASH,30-09-2026,29,Taxable,10000.00,0.00,250.00,250.00,0.00,10500.00"
    for one, other, taxable, tax in (
        (_cash("HSR/CASH", 30, 10000), at_5, "142345.60", "12161.10"),
        (_cash("HSR/CASH", 30, 0), _cash("PNY/CASH", 30, 0), "122345.60", "11011.10"),
    ):
        d = clients.draft(
            {"hosur.csv": _file([HOSUR[0], HOSUR[3], one]), "peenya.csv": _file([*PEENYA[:2], other])}
        )
        assert (d.named(), d.findings()) == ([], [])
        assert _amounts(d.ret)["3.1(a)"] == [taxable, "0.00", tax, tax, "0.00"]


# -- the same totals (item 6d), lines that are totals (6e), and one sale from two programs (6b, 6c) --------

BUILDERS = "29ZZZCT7007G1ZL,ZZZ Tungabhadra Builders,Invoice"
INTERIORS = "29ZZZCB1010K1ZB,ZZZ Bhadra Interiors,Invoice"
KABINI = "29ZZZCK2020L1ZW,ZZZ Kabini Traders,Invoice"
FITTINGS = "07ZZZCY4040N1ZC,ZZZ Yamuna Fittings,Invoice"
SEZ = "29ZZZFS9009J1Z3,ZZZ Shimsha SEZ Developers,Invoice"
MISTYPED = "29ZZZCT7007G1ZM"  # Tungabhadra Builders' with a wrong last letter
STATES = {"29": "29-Karnataka", "07": "07-Delhi"}
WITH_GSTIN = [[line for line in lines if not line.startswith(",")] for lines in (HOSUR, PEENYA, BOTH)]


def _line(who: str, number: str, day: int, *amounts: str, place: str = "29", supply: str = "Taxable") -> str:
    """``who``: GSTIN, name and document type. ``amounts``: taxable value, IGST, CGST, SGST and cess."""
    total = sum(map(Decimal, amounts))
    return ",".join([who, number, f"{day:02d}-09-2026", place, supply, *amounts, f"{total:.2f}"])


def _no_tax(who: str, number: str, day: int, value: str, supply: str) -> str:
    return _line(who, number, day, value, *["0.00"] * 4, supply=supply)


def _to(who: str, number: str, day: int, taxable: int) -> str:
    """As ``_cash``, to a customer with a GSTIN."""
    return who + _cash(number, day, taxable).removeprefix(CASH)


def _other_program(lines: Lines) -> Lines:
    """The same sales with H0101 for HSR/0101 and 29-Karnataka for 29."""
    cells = [line.split(",") for line in _numbers(lines, lambda number: number[0] + number[4:])]
    return [",".join([*c[:5], STATES[c[5]], *c[6:]]) for c in cells]


def _perhaps_one_sale(d: Drafted, lines: dict[str, Iterable[int]]) -> None:
    """No figure, these registers named and no other, and the one finding has these lines of them."""
    _is_unknown(d, lines)
    assert d.findings() == [_finding("perhaps_one_sale", *(_at(name, *n) for name, n in lines.items()))]


def _added(d: Drafted, *row_a: str) -> None:
    """Every line counts, there is nothing to report, and 3.1(a) is this."""
    assert (d.named(), d.findings()) == ([], []), d.task["summary"]
    assert _amounts(d.ret)["3.1(a)"] == list(row_a)


# Twelve bills of a counter, 300.00 to 850.00, on every second day to the 24th: the first five 2,000.00, the others 4,900.00,
# together 6,900.00. The books have them in one line, beside two invoices.
TWELVE = [_cash(f"B{n}", 2 * n, 250 + 50 * n) for n in range(1, 13)]
INVOICES = [_to(INTERIORS, "INV/0101", 3, 40000), _to(INTERIORS, "INV/0102", 9, 30000)]
BOOKS = [*INVOICES, _cash("CASH/09", 30, 6900)]


def test_same_sales_in_another_form_are_unknown(clients: Clients) -> None:
    """Golden: README 13 to 15, the three cases that the user was shown. The invoices of both shops to registered
    customers, from two programs that write numbers and States in two ways: counted twice the tax is 84,044.40 in place of
    42,022.20. A counter's bills, and the books with one line for them that is 0.01 off; the bills of two counters, and
    one line for both: 15,084.00 in place of 13,842.00. No figure, whatever was uploaded first, and the finding has the
    lines that come to the same: not the invoices in the books. Beside the two counters, three registers that have nothing
    to do with it are not named: Hosur Road's; a shop that was closed, 0.00; and a kiosk that sold one bag for 4.00, with
    which the two counters come to within 5.00 of the books as well, but do so without it. Source: the user's decision of
    2026-12-31 (item 6d)."""
    office = _file(_other_program(WITH_GSTIN[2]))
    for d in clients.every_order({"tally.csv": _file(WITH_GSTIN[2]), "office.csv": office}):
        _perhaps_one_sale(d, {"tally.csv": range(3, 9), "office.csv": range(3, 9)})
    a_paisa_off = _change(BOOKS, ("6900.00,0.00", "6900.01,0.00"))
    for d in clients.every_order({"bills.csv": _file(TWELVE), "books.csv": _file(a_paisa_off)}):
        _perhaps_one_sale(d, {"bills.csv": range(2, 14), "books.csv": [4]})
    files = {
        "books.csv": _file(BOOKS),
        "hosur.csv": _file(HOSUR),
        "counter-1.csv": _file(TWELVE[:5]),
        "kiosk.csv": _file([_cash("BAG/1", 28, 4)]),
        "counter-2.csv": _file(TWELVE[5:]),
        "closed.csv": _file([_cash("KOR/CASH/09", 30, 0)]),
    }
    names = list(files)
    for order in (names, names[::-1], [*names[2:], *names[:2]]):
        d = clients.draft({name: files[name] for name in order})
        _perhaps_one_sale(d, {"books.csv": [4], "counter-1.csv": range(2, 7), "counter-2.csv": range(2, 9)})


# One month from two programs that number the invoices differently, the second with the day of delivery for a date.
INVOICED = [
    _to(BUILDERS, "A/1", 5, 10000),
    _line(FITTINGS, "A/2", 12, "5000.00", "900.00", "0.00", "0.00", "50.00", place="07"),
]
DELIVERED = [
    _to(BUILDERS, "D/71", 6, 10000),
    _line(FITTINGS, "D/72", 14, "5000.00", "900.00", "0.00", "0.00", "50.00", place="07"),
]
FIVE_AND_A_PAISA = {
    # a cell of the second program that is 5.01 more, and what the column of both comes to
    "taxable_value": ("10000.00,0.00,900.00", "10005.01,0.00,900.00", "30005.01"),
    "integrated_tax": ("5000.00,900.00", "5000.00,905.01", "1805.01"),
    "central_tax": ("0.00,900.00,900.00", "0.00,905.01,900.00", "1805.01"),
    "state_ut_tax": ("0.00,900.00,900.00", "0.00,900.00,905.01", "1805.01"),
    "cess": ("50.00,5950.00", "55.01,5950.00", "105.01"),
}


def test_same_totals_but_for_rounding(clients: Clients) -> None:
    """Golden: README 16 and 17. Two invoices from two programs, with other numbers and dates. Each register comes to
    15,000.00 / 900.00 / 900.00 / 900.00 / 50.00, for the same two customers: no figure, also when the second has 5.00
    more in each of the five. With 5.01 more in one of them, whichever it is, both count. A total may differ by 0.25 for
    each bill, as tills cut the tax off on every article: 40 bills of a kiosk, 4,000.00, and the books' line with 40 x
    0.25 = 10.00 more: no figure, also in two lines, or with another sale to people beside it (e1); with 10.01 more they
    count, 70,000.00 + 4,010.01 + 4,000.00 = 78,010.01, CGST = SGST 6,300.00 + 2 x 360.00 = 7,020.00. So too the 40 bills
    from a second program, at 100.25 each: no figure, as a copy has as many lines. But 400 bills of 15.00 are no total of
    600 of 10.00. There it is 0.01 for each of the 600, 6.00: with 6,006.00 beside 6,000.00 no figure; with 6,006.01 both
    count, 12,006.01, CGST = SGST 540.00 + 540.54 = 1,080.54. Source: as above."""
    more = _change(
        DELIVERED,
        ("10000.00,0.00,900.00,900.00", "10005.00,0.00,905.00,905.00"),
        ("5000.00,900.00,0.00,0.00,50.00", "5000.00,905.00,0.00,0.00,55.00"),
    )
    for delivered in (DELIVERED, more):
        d = clients.draft({"invoiced.csv": _file(INVOICED), "delivered.csv": _file(delivered)})
        _perhaps_one_sale(d, {"invoiced.csv": [2, 3], "delivered.csv": [2, 3]})
    both = dict(zip(COLUMNS, ("30000.00", "1800.00", "1800.00", "1800.00", "100.00"), strict=True))
    for column, (old, new, amount) in FIVE_AND_A_PAISA.items():
        delivered = _file(_change(DELIVERED, (old, new)))
        d = clients.draft({"delivered.csv": delivered, "invoiced.csv": _file(INVOICED)})
        _added(d, *(both | {column: amount}).values())

    kiosk = _file([_cash(f"K{n}", 1 + n % 28, 100) for n in range(1, 41)])
    line = _line(CASH, "CASH/09", 30, "4010.00", "0.00", "360.00", "360.00", "0.00")
    halves = [
        _line(CASH, f"CASH/{day}", day, "2005.00", "0.00", "180.00", "180.00", "0.00") for day in (15, 30)
    ]
    for cash, places in (([line], [4]), (halves, [4, 5]), ([line, _cash("CASH/91", 20, 5050)], [4])):
        d = clients.draft({"kiosk.csv": kiosk, "books.csv": _file([*INVOICES, *cash])})
        _perhaps_one_sale(d, {"kiosk.csv": range(2, 42), "books.csv": places})
    d = clients.draft(
        {"kiosk.csv": kiosk, "books.csv": _file([*INVOICES, line.replace("4010.00", "4010.01")])}
    )
    _added(d, "78010.01", "0.00", "7020.00", "7020.00", "0.00")
    again = _file(
        _line(CASH, f"R{n}", 1 + n % 28, "100.25", "0.00", "9.02", "9.02", "0.00") for n in range(1, 41)
    )
    d = clients.draft({"kiosk.csv": kiosk, "again.csv": again})
    _perhaps_one_sale(d, dict.fromkeys(d.files, range(2, 42)))

    many = _file(_cash(f"K{n}", 1 + n % 28, 10) for n in range(1, 601))
    others = [_cash(f"P{n}", 1 + n % 28, 15) for n in range(1, 400)]
    last = _line(CASH, "P400", 27, "21.00", "0.00", "1.89", "1.89", "0.00")
    d = clients.draft({"many.csv": many, "others.csv": _file([*others, last])})
    _perhaps_one_sale(d, {"many.csv": range(2, 602), "others.csv": range(2, 402)})
    d = clients.draft({"many.csv": many, "others.csv": _file([*others, last.replace(",21.00,", ",21.01,")])})
    _added(d, "12006.01", "0.00", "1080.54", "1080.54", "0.00")


def test_same_totals_as_several_others(clients: Clients) -> None:
    """Golden: README 18. The invoices of both shops to registered customers, and the office's list with one line for each
    customer, all dated the 30th. The list comes to neither shop's total, but to that of the two together, 3.1(a)
    2,62,345.60 and 3.1(b) 75,000.00: no figure, in every order. The shop that sells to consumers (README 11) has nothing
    to do with it and is not named. Source: as above."""
    customers = [
        _line(BUILDERS, "", 30, "72345.60", "0.00", "6511.10", "6511.10", "0.00"),
        _line(FITTINGS, "", 30, "140000.00", "20000.00", "0.00", "0.00", "0.00", place="07"),
        _line(INTERIORS, "", 30, "50000.00", "0.00", "4500.00", "4500.00", "0.00"),
        _no_tax(SEZ, "", 30, "75000.00", "Zero Rated"),
    ]
    files = {
        "list.csv": _file(customers),
        "hosur.csv": _file(WITH_GSTIN[0]),
        "peenya.csv": _file(WITH_GSTIN[1]),
    }
    for d in clients.every_order(files):
        _perhaps_one_sale(d, {"list.csv": range(2, 6), "hosur.csv": range(2, 6), "peenya.csv": [2, 3]})
    d = clients.draft({**files, "shop.csv": _file(SHOP)})
    _perhaps_one_sale(d, {"list.csv": range(2, 6), "hosur.csv": range(2, 6), "peenya.csv": [2, 3]})


def test_lines_without_a_gstin_are_added_up_by_supply_type(clients: Clients) -> None:
    """Golden: README 19. The twelve bills, and books that have other lines without a GSTIN as well: nil-rated goods, an
    export, and August's cash sales; the cash line has ``URP`` for the customer. Three bills of milk that the till has as
    exempt, 9,500.00, and Peenya's register, which has 8,000.00 of it as nil-rated and 1,500.00 as exempt: one row,
    3.1(c), so one Supply Type. One cash line in each of two registers, 20,000.00 on the 30th and on the 29th. Four bills
    and a credit note of 1,000.00, and one line for 9,000.00. A till with the twelve bills and two to firms, 6,900.00 +
    3,000.00 + 2,100.00 = 12,000.00, and books that have all of it in a line for each half of the month: 3,150.00 +
    3,000.00 = 6,150.00, and 3,750.00 + 2,100.00 = 5,850.00. And a till that also sold milk for 300.00 five times: the
    books have its other sales by week, beside one of 5,050.00, which shows nothing, but the milk in one line of 1,500.00
    (e1). No figure each time, and only the lines that come to the same are in the finding. Source: as above."""
    books = [
        *INVOICES,
        "URP" + _cash("CASH/09", 30, 6900),
        _no_tax(CASH, "NIL/09", 30, "8000.00", "Nil Rated"),
        _no_tax(",ZZZ Overseas Buyer,Invoice", "EXP/0007", 11, "83500.00", "Zero Rated"),
        _cash("CASH/08", 30, 5000).replace("30-09-2026", "31-08-2026"),
    ]
    d = clients.draft({"books.csv": _file(books), "bills.csv": _file(TWELVE)})
    _perhaps_one_sale(d, {"books.csv": [4], "bills.csv": range(2, 14)})
    milk = [
        _no_tax(CASH, f"M{day}", day, v, "Exempted")
        for day, v in ((10, "5000.00"), (20, "3000.00"), (28, "1500.00"))
    ]
    d = clients.draft({"milk.csv": _file(milk), "peenya.csv": _file(PEENYA)})
    _perhaps_one_sale(d, {"milk.csv": [2, 3, 4], "peenya.csv": [5, 6]})
    one, two = [HOSUR[0], _cash("CASH-1", 30, 20000)], [_cash("CASH-2", 29, 20000)]
    d = clients.draft({"one.csv": _file(one), "two.csv": _file(two)})
    _perhaps_one_sale(d, {"one.csv": [3], "two.csv": [2]})
    returned = _cash("CN/1", 20, 1000).replace(",Invoice,", ",Credit Note,")
    d = clients.draft(
        {"bills.csv": _file([*BILLS, returned]), "books.csv": _file([_cash("CASH/09", 30, 9000)])}
    )
    _perhaps_one_sale(d, {"bills.csv": range(2, 7), "books.csv": [2]})
    till = [*TWELVE, _to(BUILDERS, "B13", 8, 3000), _to(KABINI, "B14", 21, 2100)]
    halves = [*INVOICES, _cash("CASH/1", 15, 6150), _cash("CASH/2", 30, 5850)]
    d = clients.draft({"till.csv": _file(till), "books.csv": _file(halves)})
    _perhaps_one_sale(d, {"till.csv": range(2, 16), "books.csv": [4, 5]})
    till = [*TWELVE, *(_no_tax(CASH, f"M{day}", day, "300.00", "Nil Rated") for day in (3, 9, 15, 21, 27))]
    weeks = [
        _cash(f"WEEK/{day}", day, v) for day, v in ((7, 1050), (14, 2100), (21, 2100), (28, 1650), (11, 5050))
    ]
    books = [*weeks, _no_tax(CASH, "MILK/09", 30, "1500.00", "Nil Rated")]
    d = clients.draft({"till.csv": _file(till), "books.csv": _file(books)})
    _perhaps_one_sale(d, {"till.csv": range(14, 19), "books.csv": [7]})


def test_one_sale_from_two_programs_is_unknown(clients: Clients) -> None:
    """Golden: README 20. One invoice to Tungabhadra Builders on both registers, under two numbers and with the State as
    ``29`` and ``29-Karnataka``. One of 4,000.00 to Kabini Traders for milk, nil-rated on one register and exempt on the
    other. And 2 of the 4 bills of a counter on another register, with the State in two ways and ``URP`` where the first
    has no GSTIN. The totals differ, and only these lines are in the finding. Source: item 6b and 6c."""
    same_sale = _SAME_SALE.replace(",29,", ",29-Karnataka,")
    d = clients.draft({"hosur.csv": _file(HOSUR), "peenya.csv": _file([*PEENYA, same_sale])})
    _perhaps_one_sale(d, {"hosur.csv": [2], "peenya.csv": [9]})
    one = [HOSUR[0], _no_tax(KABINI, "K/1", 7, "4000.00", "Nil Rated")]
    other = [PEENYA[0], _no_tax(KABINI, "3301", 7, "4000.00", "Exempted")]
    _perhaps_one_sale(
        clients.draft({"one.csv": _file(one), "other.csv": _file(other)}), {"one.csv": [3], "other.csv": [3]}
    )
    bills = [
        _cash(f"X-{n}", day, v) for n, day, v in ((1, 5, 1000), (2, 12, 2000), (3, 19, 3500), (4, 26, 4500))
    ]
    urp = ["URP" + line.replace(",29,", ",29-Karnataka,") for line in bills]
    d = clients.draft({"bills.csv": _file(BILLS), "other.csv": _file(urp)})
    _perhaps_one_sale(d, {"bills.csv": [2, 3], "other.csv": [2, 3]})


def test_same_totals_that_are_no_sign(clients: Clients) -> None:
    """Golden: README 21. Two invoices to one customer on one day, one on each register, 15,000.00 and 15,002.00: one line
    and one line are no sign when all lines are added up, so 30,002.00, CGST = SGST 1,350.00 + 1,350.18 = 2,700.18. The
    shop of README 11 (4,350.00) and a copy of its register, beside a shop with cash sales of 8,700.00, which is twice as
    much: the two are one register and no set, so 4,350.00 + 8,700.00 = 13,050.00, CGST = SGST 391.50 + 783.00 = 1,174.50.
    Two groceries that each sold 300.00 of nil-rated goods, beside 10,000.00 and 7,500.00 of others: the Supply Type is
    not the largest one, so 17,500.00, CGST = SGST 1,575.00, and 600.00 in 3.1(c). A shop that was closed, 0.00 on the
    30th, and a kiosk that sold four bags for 1.00 each: nothing is no total, so 4.00, CGST = SGST 0.36. Sources: as
    above; item 5."""
    second = _line(BUILDERS, "TWO/1", 5, "15002.00", "0.00", "1350.18", "1350.18", "0.00")
    d = clients.draft({"one.csv": _file([_to(BUILDERS, "ONE/1", 5, 15000)]), "two.csv": _file([second])})
    _added(d, "30002.00", "0.00", "2700.18", "2700.18", "0.00")
    twice = _file([_cash("CASH/09", 30, 8700)])
    d = clients.draft({"shop.csv": _file(SHOP), "twice.csv": twice, "again.csv": _file(SHOP, "\r\n")})
    assert (d.named(), [f["finding"] for f in d.findings()]) == ([], ["repeated_documents"])
    assert _amounts(d.ret)["3.1(a)"] == ["13050.00", "0.00", "1174.50", "1174.50", "0.00"]
    one = [_cash("J-1", 4, 6000), _cash("J-2", 18, 4000), _no_tax(CASH, "J-3", 9, "300.00", "Nil Rated")]
    two = [_cash("M-1", 7, 5000), _cash("M-2", 21, 2500), _no_tax(CASH, "M-3", 16, "300.00", "Nil Rated")]
    d = clients.draft({"one.csv": _file(one), "two.csv": _file(two)})
    _added(d, "17500.00", "0.00", "1575.00", "1575.00", "0.00")
    assert _amounts(d.ret)["3.1(c)"][0] == "600.00"
    bags = _file(_cash(f"BAG/{day}", day, 1) for day in (4, 11, 18, 25))
    d = clients.draft({"closed.csv": _file([_cash("KOR/CASH/09", 30, 0)]), "kiosk.csv": bags})
    _added(d, "4.00", "0.00", "0.36", "0.36", "0.00")


def test_ways_on_from_registers_with_the_same_totals(harness: Harness) -> None:
    """Golden: README 13, 15 and 22. What item 6 says to do, done to its end. The month from two programs: one of them
    withdrawn, each invoice counts once, 2,62,345.60 and 42,022.20 of tax. The two counters and the books: the bills
    withdrawn, the books have all the sales, 40,000.00 + 30,000.00 + 6,900.00 = 76,900.00 and 13,842.00 of tax. Two gyms
    with six members at 1,000.00 and four at 1,500.00, whose sales are separate and yet come to the same 6,000.00: no
    figure either; one register with the lines of both is uploaded, then the two are withdrawn: 12,000.00, CGST = SGST
    1,080.00. Source: as above."""
    gyms = {
        "gym-1.csv": [_cash(f"G/{n}", 4 * n, 1000) for n in range(1, 7)],
        "gym-2.csv": [_cash(f"H/{n}", 5 * n, 1500) for n in range(1, 5)],
    }
    files = {
        "tally.csv": _file(WITH_GSTIN[2]),
        "office.csv": _file(_other_program(WITH_GSTIN[2])),
        "counter-1.csv": _file(TWELVE[:5]),
        "counter-2.csv": _file(TWELVE[5:]),
        "books.csv": _file(BOOKS),
        **{name: _file(lines) for name, lines in gyms.items()},
        "both-gyms.csv": _file([line for lines in gyms.values() for line in lines]),
    }
    september = September(harness, files, ["tally.csv", "office.csv"])
    september.draft(["tally.csv", "office.csv", *NO_ITC])
    september.withdraw(["office.csv"])
    amounts = _amounts(september.draft(NO_ITC))
    assert amounts["3.1(a)"] == ["262345.60", "20000.00", "11011.10", "11011.10", "0.00"]
    assert amounts["3.1(b)"] == ["75000.00", "0.00", "0.00", "0.00", "0.00"]

    september.withdraw(["tally.csv"])
    september.upload(["counter-1.csv", "counter-2.csv", "books.csv"])
    september.draft(["counter-1.csv", "counter-2.csv", "books.csv", *NO_ITC])
    september.withdraw(["counter-1.csv", "counter-2.csv"])
    amounts = _amounts(september.draft(NO_ITC))
    assert amounts["3.1(a)"] == ["76900.00", "0.00", "6921.00", "6921.00", "0.00"]

    september.withdraw(["books.csv"])
    september.upload(list(gyms))
    september.draft([*gyms, *NO_ITC])
    september.upload(["both-gyms.csv"])
    september.withdraw(list(gyms))
    amounts = _amounts(september.draft(NO_ITC))
    assert amounts["3.1(a)"] == ["12000.00", "0.00", "1080.00", "1080.00", "0.00"]


def test_busy_counters_with_the_same_prices_are_added(clients: Clients) -> None:
    """Golden: README 23. Two juice counters sell glasses at 20.00, 50.00 and 80.00, on each of ten days. Every line of
    one is on the other too, but one sells each glass twice a day and the other three times: 2 x 150.00 x 10 + 3 x 150.00
    x 10 = 7,500.00, CGST = SGST 675.00. If the second sells as often as the first on five of the days, 30 of the 60 lines
    of the first are on the other as often as there, which is half: no figure, and these lines are in the finding. Source:
    item 6c."""

    def glasses(tag: str, times: dict[int, int]) -> Lines:
        sold = [(day, price) for day, n in times.items() for price in (20, 50, 80) for _ in range(n)]
        return [_cash(f"{tag}{i}", day, price) for i, (day, price) in enumerate(sold, start=1)]

    days = range(1, 11)
    one = _file(glasses("J", dict.fromkeys(days, 2)))
    d = clients.draft({"one.csv": one, "two.csv": _file(glasses("Q", dict.fromkeys(days, 3)))})
    _added(d, "7500.00", "0.00", "675.00", "675.00", "0.00")
    two = _file(glasses("Q", {day: 2 if day < 6 else 3 for day in days}))
    d = clients.draft({"one.csv": one, "two.csv": two})
    _perhaps_one_sale(d, {"one.csv": range(2, 32), "two.csv": range(2, 32)})


def test_fees_billed_twice_a_month_are_added(clients: Clients) -> None:
    """Golden: README 24. A coaching class bills three students 6,000.00, 7,500.00 and 9,000.00 on the 15th and again on
    the 30th, a register for each half of the month: the same totals, but no day in common, and as many lines on the 30th,
    so that is no total of the others. Two sales each: 45,000.00, CGST = SGST 4,050.00. The same for three firms. With the
    fees of the first half on the 1st, 2nd and 15th, and those of the second on the 16th, 17th and 30th, as well; but if
    one of the first half is of the 16th, the registers have that day in common, and the files do not show whether they
    are the same sales: no figure. Source: item 6d1."""
    students = (CASH, CASH, CASH)
    firms = (BUILDERS, INTERIORS, KABINI)
    for who, first, second in (
        (students, (15, 15, 15), (30, 30, 30)),
        (firms, (15, 15, 15), (30, 30, 30)),
        (students, (1, 2, 15), (16, 17, 30)),
        (students, (1, 2, 16), (16, 17, 30)),
    ):
        halves = {
            f"{tag}.csv": _file(
                _to(w, f"{tag}/{n}", days[n], (6000, 7500, 9000)[n]) for n, w in enumerate(who)
            )
            for tag, days in (("first", first), ("second", second))
        }
        d = clients.draft(halves)
        if 16 in first:
            _perhaps_one_sale(d, dict.fromkeys(halves, (2, 3, 4)))
        else:
            _added(d, "45000.00", "0.00", "4050.00", "4050.00", "0.00")


def _quarter(
    clients: Clients, files: dict[str, bytes], start: str = "2026-07-01", end: str = "2026-09-30"
) -> Drafted:
    """As ``clients.draft``, for July to September or another quarter."""
    return clients.draft(files, (start, end))


def test_quarter_with_the_same_rents_each_month(clients: Clients) -> None:
    """Golden: README 25. A return for a quarter. Three shops are let for 10,000.00, 12,000.00 and 15,000.00, billed on
    the 1st, with a register for each month: the same totals three times, but no day in common, so 3 x 37,000.00 =
    1,11,000.00, CGST = SGST 9,990.00. Beside them the books, with a line of 37,000.00 on the last day of each month,
    which stands for that month: no figure. So too with a line for each of two buildings on the last day of the quarter, 3
    x 22,000.00 = 66,000.00 and 3 x 15,000.00 = 45,000.00, which stand for the whole quarter. But a line stands for
    nothing later than itself: a kiosk with four sales of 9,250.00 from July to September comes to 37,000.00 as well, and
    is not what the books have on 31 July, beside 20,000.00 on 31 August. All count: 37,000.00 + 20,000.00 + 4 x 9,250.00
    = 94,000.00, CGST = SGST 8,460.00. Sources: items 6d1 and 6e1."""
    months = {}
    for month in (7, 8, 9):
        rents = [_cash(f"R{month}/{n}", 1, rent) for n, rent in enumerate((10000, 12000, 15000), start=1)]
        months[f"rents-{month}.csv"] = _file(line.replace("-09-2026", f"-0{month}-2026") for line in rents)
    _added(_quarter(clients, months), "111000.00", "0.00", "9990.00", "9990.00", "0.00")
    monthly = [
        _cash(f"L/{month}", last, 37000).replace("-09-2026", f"-0{month}-2026")
        for month, last in ((7, 31), (8, 31), (9, 30))
    ]
    buildings = [_cash("L/A", 30, 66000), _cash("L/B", 30, 45000)]
    for books in (monthly, buildings):
        d = _quarter(clients, {**months, "books.csv": _file(books)})
        _perhaps_one_sale(d, dict.fromkeys(months, (2, 3, 4)) | {"books.csv": range(2, 2 + len(books))})
    sales = [
        _cash(f"K/{day}", day, 9250).replace("-09-2026", f"-0{month}-2026")
        for day, month in ((10, 7), (4, 8), (22, 8), (15, 9))
    ]
    two = [monthly[0], _cash("L/B", 31, 20000).replace("-09-2026", "-08-2026")]
    d = _quarter(clients, {"books.csv": _file(two), "kiosk.csv": _file(sales)})
    _added(d, "94000.00", "0.00", "8460.00", "8460.00", "0.00")


def test_cash_line_dated_before_the_end_of_the_month(clients: Clients) -> None:
    """Golden: README 26. The twelve bills to the 24th, and the books of the counter with nothing but one line for them,
    dated the 29th, when the month was closed: no figure. A line stands only for the days up to its own: 4,900.00 on the
    10th is not the total of the seven bills from the 12th on, so 9,800.00, CGST = SGST 882.00. And one line is the total
    of four lines or more: three sales of 2,000.00, 2,400.00 and 2,500.00 to the 8th, and another shop's one sale of
    6,900.00 on the 29th: 13,800.00, CGST = SGST 1,242.00. But if that one is dated the 30th, as a month's total is, there
    is no figure. Source: item 6d1."""
    d = clients.draft({"books.csv": _file([_cash("CASH/09", 29, 6900)]), "bills.csv": _file(TWELVE)})
    _perhaps_one_sale(d, {"books.csv": [2], "bills.csv": range(2, 14)})
    d = clients.draft({"books.csv": _file([_cash("CASH/09", 10, 4900)]), "bills.csv": _file(TWELVE[5:])})
    _added(d, "9800.00", "0.00", "882.00", "882.00", "0.00")
    three = _file([_cash("F-1", 3, 2000), _cash("F-2", 5, 2400), _cash("F-3", 8, 2500)])
    d = clients.draft({"three.csv": three, "one.csv": _file([_cash("S-1", 29, 6900)])})
    _added(d, "13800.00", "0.00", "1242.00", "1242.00", "0.00")
    d = clients.draft({"three.csv": three, "one.csv": _file([_cash("S-1", 30, 6900)])})
    _perhaps_one_sale(d, {"three.csv": [2, 3, 4], "one.csv": [2]})


def test_branches_with_firms_and_a_few_sales_to_people_are_added(clients: Clients) -> None:
    """Golden: README 27. Hosur Road's invoices to two firms and Peenya's to two; each branch also sold for 1,500.00 to
    people, one in two sales, the other in one. The customers show that these are two branches, although Tungabhadra
    Builders buys at both: 60,000.00 + 1,40,000.00 + 1,500.00 + 50,000.00 + 12,345.60 + 1,500.00 = 2,65,345.60, IGST
    20,000.00, CGST = SGST 5,400.00 + 135.00 + 4,500.00 + 1,111.10 + 135.00 = 11,281.10. But one month from two programs,
    with other numbers and dates, where the office booked one of the two invoices to another customer: half of the
    customers come to the same on both, and so do all the lines, 1,01,500.00: no figure. Source: item 6d8."""
    hosur = [*HOSUR[:3], _cash("HSR/P1", 8, 500), _cash("HSR/P2", 22, 1000)]
    peenya = [*PEENYA[:2], _cash("PNY/P1", 15, 1500)]
    for d in clients.every_order({"hosur.csv": _file(hosur), "peenya.csv": _file(peenya)}):
        _added(d, "265345.60", "20000.00", "11281.10", "11281.10", "0.00")
    tally = [HOSUR[0], _to(INTERIORS, "HSR/0104", 9, 40000), *hosur[3:]]
    office = [_to(BUILDERS, "71", 3, 60000), _to(KABINI, "72", 10, 40000), _cash("73", 23, 1500)]
    for d in clients.every_order({"tally.csv": _file(tally), "office.csv": _file(office)}):
        _perhaps_one_sale(d, {"tally.csv": range(2, 6), "office.csv": range(2, 5)})


def test_mistyped_gstin_is_the_same_as_none(clients: Clients) -> None:
    """Golden: README 28. The twelve bills, and books whose invoice of 40,000.00 has the customer's GSTIN with a wrong
    last letter. It counts as a sale to somebody without one, so the books' sales to people come to 46,900.00. The cash
    line of 6,900.00 is the total of the bills all the same: no figure in place of 76,900.00 + 6,900.00 = 83,800.00, and
    the finding has that line and not the invoice. Source: items 4a and 6e1."""
    books = [BOOKS[0].replace("29ZZZCB1010K1ZB", MISTYPED), *BOOKS[1:]]
    for d in clients.every_order({"books.csv": _file(books), "bills.csv": _file(TWELVE)}):
        _perhaps_one_sale(d, {"books.csv": [4], "bills.csv": range(2, 14)})


@pytest.mark.parametrize("entry", ["NOTREGISTERED00", "000000000000000", MISTYPED])
def test_what_is_no_gstin_proves_no_register(clients: Clients, entry: str) -> None:
    """Golden: README 28. Two shops each have one line CASH/09 of 20,000.00, with the same filler, or the same wrong
    GSTIN, where a customer's belongs. Only a real GSTIN makes a number the one of an invoice (rule 46(b)). These may be
    two shops, or one register twice: taken for one, 3,600.00 of tax could be missing. No figure, both named. Source: item
    4a."""
    line = entry + _cash("CASH/09", 30, 20000)
    d = clients.draft(
        {"shop-1.csv": _file([line]), "peenya.csv": _file(PEENYA), "shop-2.csv": _file([line], "\r\n")}
    )
    _perhaps_one_sale(d, {"shop-1.csv": [2], "shop-2.csv": [2]})


def test_books_with_a_line_for_each_shop(clients: Clients) -> None:
    """Golden: README 29. The books have a line for the month of each of three shops and an invoice to a firm, 6,900.00 +
    8,200.00 + 5,400.00 + 40,000.00 = 60,500.00, and only the first shop's bills were uploaded too. The totals differ,
    60,500.00 and 6,900.00, but the first line is the total of the bills: no figure, and only that line and the bills are
    in the finding. So too if the line has the date of the last bill, the 24th; and if the till has two bills to other
    firms as well, whether the line is for all of it, 12,000.00, or for the twelve bills to people. A line of the 23rd
    cannot have a bill of the 24th, and one of the 26th has neither the date of the last bill nor that of a month's total,
    so each is a sale like any other: 60,500.00 + 6,900.00 = 67,400.00, CGST = SGST 6,066.00. And three sales of a shop
    are too few to be a month's total, although they come to 5,400.00 like the third line: beside the books without the
    first line, 53,600.00 + 5,400.00 = 59,000.00, CGST = SGST 5,310.00. Source: item 6e1."""
    others = [_cash("CASH/2", 30, 8200), _cash("CASH/3", 30, 5400), INVOICES[0]]
    till = [*TWELVE, _to(BUILDERS, "B13", 8, 3000), _to(KABINI, "B14", 21, 2100)]
    for day, taxable, bills, count in (
        (30, 6900, TWELVE, 12),
        (24, 6900, TWELVE, 12),
        (30, 12000, till, 14),
        (30, 6900, till, 12),
    ):
        books = _file([_cash("CASH/1", day, taxable), *others])
        d = clients.draft({"books.csv": books, "bills.csv": _file(bills)})
        _perhaps_one_sale(d, {"books.csv": [2], "bills.csv": range(2, 2 + count)})
    for day in (23, 26):
        books = _file([_cash("CASH/1", day, 6900), *others])
        d = clients.draft({"books.csv": books, "bills.csv": _file(TWELVE)})
        _added(d, "67400.00", "0.00", "6066.00", "6066.00", "0.00")
    three = _file([_cash("F-1", 3, 2000), _cash("F-2", 5, 2400), _cash("F-3", 8, 1000)])
    d = clients.draft({"three.csv": three, "books.csv": _file(others)})
    _added(d, "59000.00", "0.00", "5310.00", "5310.00", "0.00")


def test_books_with_a_line_for_each_day(clients: Clients) -> None:
    """Golden: README 30. A till with three bills on each of five days: 1,000.00, 1,500.00, 1,200.00, 1,800.00 and
    2,000.00. The books have a line for each day's takings, and other sales to people beside them, 5,000.00 on the 12th
    and 800.00 on the 20th. On the 25th they have 2,040.00. The totals differ, and no line is the total of all the bills;
    but on four dates a line comes to the bills of that date: no figure, and the finding has these four lines and their
    twelve bills, of which one is to a firm. Added up it would be 7,500.00 + 13,340.00 = 20,840.00 in place of 13,340.00.
    So too with the bills of two tills, and a bill to a firm that is not in the line of its day, as the books have it as
    an invoice of the next day. Sources: item 6e2; CGST Rules rule 46, the proviso on small sales."""
    sold = {
        3: (300, 450, 250),
        8: (500, 700, 300),
        12: (400, 600, 200),
        17: (900, 350, 550),
        25: (650, 850, 500),
    }
    bills = [
        _cash(f"T{day}/{n}", day, v) for day, sales in sold.items() for n, v in enumerate(sales, start=1)
    ]
    books = [_cash(f"DAY/{day}", day, sum(sales) + 40 * (day == 25)) for day, sales in sold.items()]
    books += [_cash("CASH/91", 12, 5000), _cash("CASH/92", 20, 800)]
    till = [*bills[:4], _to(KABINI, "T8/2", 8, 700), *bills[5:]]
    for d in clients.every_order({"till.csv": _file(till), "books.csv": _file(books)}):
        _perhaps_one_sale(d, {"till.csv": range(2, 14), "books.csv": range(2, 6)})
    files = {
        "till-1.csv": _file([*bills[::2], _to(KABINI, "T8/4", 8, 1200)]),
        "till-2.csv": _file(bills[1::2]),
        "books.csv": _file([*books, _to(KABINI, "INV/0103", 9, 1200)]),
    }
    _perhaps_one_sale(clients.draft(files), dict.fromkeys(files, range(2, 8)) | {"books.csv": range(2, 6)})


def test_sales_that_come_to_others_of_their_day_are_added(clients: Clients) -> None:
    """Golden: README 30. Two counters of a museum on the four Saturdays of September. One sells two single tickets for
    500.00 each day, the other a ticket for a group. On three Saturdays that is one for 1,000.00, on the fourth one for
    700.00: three dates are not enough, so 3,700.00 + 8 x 500.00 = 7,700.00, CGST = SGST 693.00. With a group for 1,000.00
    and one for 700.00 on all four, both have two sales a day, and two are no total of two: 4 x 1,700.00 + 8 x 500.00 =
    10,800.00, CGST = SGST 972.00. Source: item 6e2."""
    saturdays = (5, 12, 19, 26)
    single = _file(_cash(f"S{day}/{n}", day, 500) for day in saturdays for n in (1, 2))
    for sizes, taxable, tax in (
        ({5: (1000,), 12: (1000,), 19: (1000,), 26: (700,)}, "7700.00", "693.00"),
        (dict.fromkeys(saturdays, (1000, 700)), "10800.00", "972.00"),
    ):
        groups = _file(_cash(f"G{day}/{v}", day, v) for day, values in sizes.items() for v in values)
        d = clients.draft({"groups.csv": groups, "single.csv": single})
        _added(d, taxable, "0.00", tax, tax, "0.00")


def test_eight_others_and_nine_others(clients: Clients) -> None:
    """Golden: README 31. Shops with one sale each, the first of 100.00 and each next one of twice as much, so that every
    set of them has a total of its own. Of eight shops the books have five: 100.00 + 400.00 + 800.00 + 3,200.00 +
    12,800.00 = 17,300.00. Of nine they have all, 51,100.00, or all but the fourth, 50,300.00. Each time once in two
    lines, 10,050.00 and the rest, of which neither is a total by itself; and once in one line, beside another sale to
    people of 5,050.00. These shops and the books are named, and no other shop. Added up, the sales of these shops would
    count twice. Sources: items 6d7 and 6e1."""
    for count, booked in ((8, (1, 3, 4, 6, 8)), (9, range(1, 10)), (9, (1, 2, 3, 5, 6, 7, 8, 9))):
        sold = {n: 100 * 2 ** (n - 1) for n in range(1, count + 1)}
        shops = {f"shop-{n}.csv": _file([_cash(f"S{n}/1", 5 + n, taxable)]) for n, taxable in sold.items()}
        total = sum(sold[n] for n in booked)
        two = [_cash("CASH/1", 15, 10050), _cash("CASH/2", 30, total - 10050)]
        one = [_cash("CASH/09", 30, total), _cash("CASH/91", 20, 5050)]
        for lines, places in ((two, [4, 5]), (one, [4])):
            d = clients.draft(shops | {"books.csv": _file([INVOICED[1], INVOICED[0], *lines])})
            _perhaps_one_sale(d, {f"shop-{n}.csv": [2] for n in booked} | {"books.csv": places})


# -- what a figure rests on (item 11), and the number that a finding shows (item 12) ---------------------


def test_withdrawing_a_part_without_which_the_others_do_not_fit(harness: Harness) -> None:
    """Golden: README 3 and 6. Hosur Road's register, Peenya's, and the month of both: Hosur Road's and the month fit only
    because Peenya's is there, so the return rests on Peenya's, also in the orders in which none of its lines is counted.
    Withdrawn, in each of the six orders: the return says so, and a new draft has no figure. An approved return is not
    exported either; the refusal names the document. A copy of Peenya's, uploaded last, gives no line, nor does the month
    where it came after both branches. Without either a new draft says the same, so the return is not flagged for them.
    Sources: item 11; tests/scenarios/test_document_withdrawal.py items 5 and 6 (the user's decision of 2026-12-23)."""
    files = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA), "month.csv": _file(BOTH)}
    others = {name: in_document(name) for name in (PURCHASE_REGISTER, GSTR2B)} | {
        "copy.csv": _file(PEENYA, "\r\n")
    }
    h, clients = harness, Clients(harness)
    for order in permutations(files):
        d = clients.draft({name: files[name] for name in order} | others)
        assert (d.named(), _amounts(d.ret)) == ([], TABLES["both-branches"])
        firm, return_id = d.firm, str(d.ret["return_id"])
        ids = {name: document_id for document_id, name in firm.files.items()}
        run_id = bring_to(h, firm, return_id, "approved") if order[-1] == "peenya.csv" else ""
        for name in ("copy.csv", "month.csv") if order[-1] == "month.csv" else ("copy.csv",):
            withdraw_ok(h, firm.manager, firm.client_id, ids[name], "The branches' registers stay")
            assert get_return(h, firm.preparer, return_id)["withdrawn_documents"] == [], (order, name)
        withdraw_ok(h, firm.manager, firm.client_id, ids["peenya.csv"], "Not the right one")
        ret = get_return(h, firm.preparer, return_id)
        assert [w["document_id"] for w in ret["withdrawn_documents"]] == [ids["peenya.csv"]], order
        if order[-1] == "peenya.csv":
            refused = take_step(h, firm.manager, ret, run_id)
            assert refused.status_code == 409 and ids["peenya.csv"] in refused.text, refused.text
        elif order[-1] == "hosur.csv":
            task = request_draft(h, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
            again = get_return(h, firm.preparer, return_id_of(task))
            assert again["missing"] == [f"document:{ids[name]}" for name in order if name != "peenya.csv"]


def test_document_number_in_a_finding_is_short_and_printable(clients: Clients) -> None:
    """Golden: README 1, 2 and 4. A finding shows a number for a person to read and is kept in the database: at most 64
    characters, with U+FFFD for a control character such as NUL, which PostgreSQL has no text for. The number is compared
    as the file has it. Hosur Road's register with a NUL in HSR/0101, and a copy with small letters: counted once, and the
    finding has both ways of writing it without the NUL. One number of 70 characters with two amounts: no figure, and the
    finding has its beginning. Two numbers that differ only in the 70th character, or in which control character they
    have, are two documents: both count, 60,000.00 + 1,000.00 + 50,000.00 + 2,000.00 = 1,13,000.00, CGST = SGST 5,400.00 +
    90.00 + 4,500.00 + 180.00 = 10,170.00. Source: item 12."""
    nul = _file(_change(HOSUR, ("HSR/0101", "HSR/\x000101")))
    small = _file(_change(HOSUR, ("HSR/0101", "hsr/\x000101")))
    d = clients.draft({"hosur.csv": nul, "small.csv": small})
    assert (d.named(), _amounts(d.ret)) == ([], TABLES["hosur-road"])
    [written] = [f for f in d.findings() if f["finding"] == "number_written_differently"]
    assert written["documents"] == [
        {"document_type": "invoice", "register": ["HSR/\ufffd0101", "hsr/\ufffd0101"]}
    ]
    assert "\\u0000" not in json.dumps(d.task) + json.dumps(d.ret)

    long = "HSR/" + "0123456789" * 6 + "012345"
    one = _change(HOSUR, ("HSR/0101", long))
    d = clients.draft({"hosur.csv": _file(one), "other.csv": _file(_change(one, CLASHES["taxable-value"]))})
    _is_unknown(d, d.files)
    [differs] = d.findings()
    shown = differs["document_number"]
    assert differs["finding"] == "document_differs" and len(shown) <= 64 and shown[:60] == long[:60], shown

    for first, second in ((long, f"{long[:-1]}6"), ("HSR/\x01-7", "HSR/\x02-7")):
        files = {
            "hosur.csv": _file([HOSUR[0], _cash(first, 8, 1000)]),
            "peenya.csv": _file([PEENYA[0], _cash(second, 9, 2000)]),
        }
        _added(clients.draft(files), "113000.00", "0.00", "10170.00", "10170.00", "0.00")


# -- one register, and credit notes ----------------------------------------------------------------


def test_one_register_is_summed_as_it_is(clients: Clients) -> None:
    """Golden: README 10. Nothing changes for a client with one register, whatever stands in the columns that only the comparison
    reads: an invoice booked twice, numbers used for two sales, no number, no State, and ``URP`` or something else for a
    GSTIN. Every line counts: 1,000.00 + 1,000.00 + 2,000.00 + 3,000.00 + 4,000.00 = 11,000.00, CGST = SGST 990.00. A
    register of October beside it changes nothing. Source: tests/m3_support.py item 5."""
    lines = [
        BILLS[0],
        BILLS[0],
        _cash("0041", 12, 2000),
        "URP" + _cash("", 19, 3000),
        "not a GSTIN" + _cash("", 26, 4000),
    ]
    lines[-1] = lines[-1].replace(",29,Taxable", ",,Taxable")
    zero = ["0.00"] * 5
    table = {
        "3.1(a)": ["11000.00", "0.00", "990.00", "990.00", "0.00"],
        "3.1(b)": zero,
        "3.1(c)": zero,
        "3.1(e)": zero,
    }
    october = _file([line for line in PEENYA if "-10-2026" in line])
    for d in clients.every_order({"one.csv": _file(lines), "october.csv": october}):
        assert {f: v["amount"] for f, v in d.table().items()} == _by_field(table)
        assert all(f["lineage"] == [] or len(f["lineage"]) == 5 for f in d.table().values())
        assert (d.named(), d.findings()) == ([], [])


def test_notes_do_in_two_registers_what_they_do_in_one(clients: Clients) -> None:
    """Golden: README "ISS-0038 variants" (credit and debit notes; what they do to a row is that issue's to settle). The register
    with notes in one file, and with its invoices in one and its notes in another: the same status and amount of every
    figure, and the same missing. And a credit note for all of HSR/0101, with the same number, on another register is another
    document: rows 3.1(b), (c) and (e) are given and no register is named. Source: rule 53(1A)(c)."""
    lines = (golden(IN_DATASET) / "documents/sales_register_2026-09_notes.csv").read_text().splitlines()[1:]
    invoices, notes = lines[:10], lines[10:]
    assert {line.split(",")[2] for line in notes} == {"Credit Note", "Debit Note"}
    whole = clients.draft({"all.csv": _file(lines)})
    for d in clients.every_order({"invoices.csv": _file(invoices), "notes.csv": _file(notes)}):
        assert (d.named(), d.findings()) == (whole.named(), [])
        assert [(f["status"], f["amount"]) for f in d.table().values()] == [
            (f["status"], f["amount"]) for f in whole.table().values()
        ]
    note = HOSUR[0].replace(",Invoice,", ",Credit Note,")
    d = clients.draft({"hosur.csv": _file(HOSUR), "note.csv": _file([note])})
    assert [name for name in d.named() if name in d.files] == []
    given = {f: v["amount"] for f, v in d.table().items() if not f.startswith("3.1(a)")}
    assert given == _by_field({row: v for row, v in TABLES["hosur-road"].items() if row != "3.1(a)"})


# -- withdrawing, and drafts from before --------------------------------------------------------------


def test_withdrawing_one_of_several_registers(harness: Harness) -> None:
    """Golden: README 1, 2 and 5. Sources: tests/scenarios/test_document_withdrawal.py items 5 and 6; ISS-0062. A copy that gave no
    line is withdrawn: the return is not flagged. The register that gave the lines is withdrawn: flagged, no review,
    until a redraft, which has the figures of what is left. A register with Hosur Road's numbers on other sales arrives:
    unknown, both named and both a reason; with the wrong one withdrawn and the right one there, both branches again,
    and each of the two is a reason when it is withdrawn."""
    clash = _change(PEENYA, ("PNY/0101", "HSR/0101"), ("PNY/0102", "HSR/0102"))
    files = {
        "peenya.csv": _file(PEENYA),
        "hosur.csv": _file(HOSUR),
        "copy.csv": _file(HOSUR, "\r\n"),
        "wrong.csv": _file(clash),
        "peenya-again.csv": _file(PEENYA, "\r\n"),
        PURCHASE_REGISTER: in_document(PURCHASE_REGISTER),
        GSTR2B: in_document(GSTR2B),
    }
    september = September(harness, files, [PURCHASE_REGISTER, GSTR2B, "peenya.csv", "hosur.csv", "copy.csv"])
    assert _amounts(september.draft([])) == TABLES["both-branches"]
    september.withdraw(["copy.csv"])
    september.says(september.now(), [], [])
    september.withdraw(["peenya.csv"])
    september.says(september.now(), [], ["peenya.csv"])
    run_id = bring_to(harness, september.firm, september.return_id, "draft")
    refused = take_step(harness, september.firm.partner2, september.now(), run_id)
    assert refused.status_code == 409 and september.ids["peenya.csv"] in refused.text
    assert _amounts(september.draft([])) == TABLES["hosur-road"]

    september.upload(["wrong.csv"])
    two = ["hosur.csv", "wrong.csv"]
    itc = {
        field: f["amount"]
        for field, f in figures(september.draft(two)).items()
        if field.startswith("4(A)(5)")
    }
    assert itc == {field: f["amount"] for field, f in GOLDEN.items() if field.startswith("4(A)(5)")}
    september.withdraw(["wrong.csv"])
    september.says(september.now(), two, ["wrong.csv"])
    september.upload(["peenya-again.csv"])
    assert _amounts(september.draft([])) == TABLES["both-branches"]
    task = task_as(harness, september.firm.preparer, september.task_id)
    assert not task["result"]["data"].get("register_findings")
    september.withdraw(["hosur.csv", "peenya-again.csv"])
    september.says(september.now(), [], ["hosur.csv", "peenya-again.csv"])


def test_return_notes_what_was_counted_once(harness: Harness) -> None:
    """Golden: README 2; in-reco-2026q2 README sections 4a and 4l. Hosur Road's register, a copy with the numbers in small
    letters, and Peenya's; and the purchase register, uploaded twice with a credit note in small letters. Who signs sees
    the return and not the task: it has both notes about the twenty figures of Table 3.1, with the lines of the task's
    findings, beside the two about 4(A)(5) and not in their place. With a register that contradicts Hosur Road's there is
    no figure, so Table 3.1 has no note, and those of the match stay. Sources: tests/m3_support.py item 6; the user's
    decision of 2026-12-31 on numbers in upper and lower case (ISS-0069)."""
    books = in_document(PURCHASE_REGISTER).replace(b"SS/CN/0032", b"ss/cn/0032")
    files = {
        "hosur.csv": _file(HOSUR),
        "small.csv": _file(_numbers(HOSUR, str.lower)),
        "peenya.csv": _file(PEENYA),
        "books.csv": books,
        "books-again.csv": books.replace(b"\n", b"\r\n"),
        GSTR2B: in_document(GSTR2B),
        "wrong.csv": _file(_change(HOSUR, CLASHES["taxable-value"])),
    }
    september = September(harness, files, [name for name in files if name != "wrong.csv"])
    ret = september.draft([])
    assert _amounts(ret) == TABLES["both-branches"]
    assert "notes" in ret, "the return has no place for a note (tests/m3_support.py item 6, notes; ISS-0106)"
    codes = ["number_written_differently", "repeated_documents"]
    table_3_1, itc = ([f for f in GOLDEN if f.startswith(row)] for row in ("3.1", "4(A)(5)"))
    assert (len(table_3_1), len(itc)) == (20, 4)
    about = sorted((sorted(note["fields"]), note["code"]) for note in ret["notes"])
    assert about == [(sorted(fields), code) for fields in (table_3_1, itc) for code in codes]

    notes = {n["code"]: n for n in ret["notes"] if sorted(n["fields"]) == sorted(table_3_1)}
    task = task_as(harness, september.firm.preparer, september.task_id)
    found = {f["finding"]: sorted_refs(f["lineage"]) for f in task["result"]["data"]["register_findings"]}
    assert {code: sorted_refs(note["lineage"]) for code, note in notes.items()} == found
    names = {document_id: name for name, document_id in september.ids.items()}
    copy = sorted_refs([lineage_name(ref, names) for ref in notes["repeated_documents"]["lineage"]])
    assert copy == sorted_refs(_at("small.csv", *range(2, 7)))
    assert all(set(note) == {"code", "message", "fields", "lineage"} for note in notes.values())
    assert notes["repeated_documents"]["message"].strip()
    written = notes["number_written_differently"]["message"]
    assert "lower case" in written and re.search(r"\b4\b", written), written

    september.upload(["wrong.csv"])
    unknown = september.draft(["hosur.csv", "small.csv", "wrong.csv"])
    assert sorted((n["fields"], n["code"]) for n in unknown["notes"]) == [(itc, code) for code in codes]


def test_one_register_with_both_sales_settles_a_number_used_twice(harness: Harness) -> None:
    """Golden: README 5. Both branches did issue an HSR/0101 and an HSR/0102, so neither register is wrong. The way on: one
    register with all lines of both, and the two withdrawn. Lines of one register are never merged, so both sales count:
    the sum of the branches. Source: rule 9 above."""
    clash = _change(PEENYA, ("PNY/0101", "HSR/0101"), ("PNY/0102", "HSR/0102"))
    files = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(clash), "joined.csv": _file([*HOSUR, *clash])}
    september = September(harness, files, ["hosur.csv", "peenya.csv"])
    september.draft(["hosur.csv", "peenya.csv", *NO_ITC])
    september.withdraw(["hosur.csv", "peenya.csv"])
    september.upload(["joined.csv"])
    assert _amounts(september.draft(NO_ITC)) == TABLES["both-branches"]


def test_drafts_from_before_registers_were_added_up_are_older() -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0081: a result made by an older computation is flagged);
    tests/scenarios/test_results_of_older_logic.py item 1: whether there is a figure changes, so the number of GSTR-3B goes up.
    It is 2 with this change. What comes after it has its number there, in ``FLAG_CODES`` and ``RULED_CHANGES``."""
    from app.computations import REVISIONS

    assert REVISIONS["GSTR-3B"] >= 2, "raise it in app.computations, in the commit that adds registers up"


# -- what the advice says, done to its end (item 12) -------------------------------------------------


@dataclass(frozen=True)
class WayOut:
    """What a firm has uploaded, and what the advice makes of it."""

    files: dict[str, Lines]
    withdrawn: list[str]
    table: dict[str, list[str]]  # of the sales that there really are
    first: dict[str, Lines] | None = None  # uploaded before anything is withdrawn (item 12 a)


def _table(row_a: str, **others: list[str]) -> dict[str, list[str]]:
    """Table 3.1 with these amounts in 3.1(a), and 0.00 in the other rows."""
    zero = ["0.00"] * 5
    return {"3.1(a)": row_a.split(), "3.1(b)": zero, "3.1(c)": zero, "3.1(e)": zero, **others}


_IN_SEPTEMBER = [line for line in BOTH if "-09-2026" in line]
_CASH_09 = (_change(HOSUR, ("HSR/CASH/09", "CASH/09")), _change(PEENYA, ("PNY/CASH/09", "CASH/09")))
_BOTH, _HOSUR = TABLES["both-branches"], TABLES["hosur-road"]
WAYS_OUT = {
    "document_differs": [
        # Peenya's PNY/0101 was typed as HSR/0101; its register has a line of October too
        WayOut(
            {"hosur.csv": HOSUR, "peenya.csv": _change(PEENYA, ("PNY/0101", "HSR/0101"))},
            ["peenya.csv"],
            _BOTH,
            {"peenya-corrected.csv": PEENYA},
        ),
        # an old export with another amount: all of its sales are on the new one
        WayOut(
            {"old.csv": _change(HOSUR, CLASHES["taxable-value"]), "hosur.csv": HOSUR},
            ["old.csv"],
            _HOSUR,
        ),
        # two shops that both write CASH/09: different sales, so one register with each of them once
        WayOut(
            {"hosur.csv": _CASH_09[0], "peenya.csv": _CASH_09[1]},
            ["hosur.csv", "peenya.csv"],
            _BOTH,
            {"both.csv": [*_CASH_09[0], *_CASH_09[1]]},
        ),
    ],
    "not_on_every_register": [
        # Hosur Road's HSR/0101 was booked in Peenya's register as well
        WayOut(
            {"hosur.csv": HOSUR, "peenya.csv": [*PEENYA, HOSUR[0]]},
            ["peenya.csv"],
            _BOTH,
            {"peenya-corrected.csv": PEENYA},
        ),
        # two parts of the month that both have the 18th
        WayOut(
            {
                "to-18.csv": [x for x in _IN_SEPTEMBER if x.split(",")[4] <= "18-09-2026"],
                "from-18.csv": [x for x in _IN_SEPTEMBER if x.split(",")[4] >= "18-09-2026"],
            },
            ["from-18.csv"],
            _BOTH,
            {"from-19.csv": [x for x in _IN_SEPTEMBER if x.split(",")[4] > "18-09-2026"]},
        ),
        # a part beside the whole: all of its sales are on the whole
        WayOut({"hosur.csv": HOSUR, "month.csv": BOTH}, ["hosur.csv"], _BOTH),
        # HSR/0103 was cancelled after the first export, so it does not count
        WayOut(
            {"before.csv": HOSUR, "since.csv": [x for x in HOSUR if "HSR/0103" not in x]},
            ["before.csv"],
            {**_HOSUR, "3.1(b)": ["0.00"] * 5},
        ),
    ],
    "perhaps_one_sale": [
        # Hosur Road's HSR/0101 was booked in Peenya's register as PNY/0103
        WayOut(
            {"hosur.csv": HOSUR, "peenya.csv": [*PEENYA, _SAME_SALE]},
            ["peenya.csv"],
            _BOTH,
            {"peenya-corrected.csv": PEENYA},
        ),
        # four bills on one register, their total on the other, each beside an invoice of its own
        WayOut(
            {"one.csv": [HOSUR[0], *BILLS], "other.csv": [PEENYA[0], _cash("COUNTER/09", 30, 10000)]},
            ["other.csv"],
            _table("120000.00 0.00 10800.00 10800.00 0.00"),
            {"other-corrected.csv": [PEENYA[0]]},
        ),
        # the same four bills alone: all of them are in the other register's line
        WayOut(
            {"bills.csv": BILLS, "books.csv": [PEENYA[0], _cash("COUNTER/09", 30, 10000)]},
            ["bills.csv"],
            _table("60000.00 0.00 5400.00 5400.00 0.00"),
        ),
    ],
}


@pytest.mark.parametrize("finding", list(WAYS_OUT))
def test_the_advice_followed_to_its_end_gives_the_right_table(clients: Clients, finding: str) -> None:
    """Golden: README "What the firm does then". For each finding that leaves Table 3.1 without a figure, some ways in which a firm
    comes to it. The advice and the summary say the three things of item 12, and the firm does them: it uploads the corrected
    register first, and there is no figure as long as the wrong one is there too; then it withdraws the wrong one. Or it withdraws
    one whose sales are all on another. Each time the table has the sales that there really are. Peenya's register has a
    line of October as well, 7,000.00 and 630.00 each: the corrected one has it too, so October is right. Sources: item 12 a
    to c; CLAUDE.md non-negotiable 5."""
    for way in WAYS_OUT[finding]:
        d = clients.draft({name: _file(lines) for name, lines in way.files.items()})
        _is_unknown(d, d.files)
        assert {f["finding"] for f in d.findings()} == {finding}
        for said in (
            d.task["summary"],
            *(f["suggested_fix"] for f in d.task["result"]["data"]["register_findings"]),
        ):
            says_how_to_withdraw(said)
        if way.first:
            d = clients.also(d, {name: _file(lines) for name, lines in way.first.items()})
            assert {f["amount"] for f in d.table().values()} == {None}, "the wrong register is still there"
        d = clients.without(d, way.withdrawn)
        _is_table(d, way.table)
        if "peenya-corrected.csv" in d.files:
            task = request_draft(clients.h, d.firm.preparer, d.firm, "GSTR-3B", "2026-10-01", "2026-10-31")
            october = get_return(clients.h, d.firm.preparer, return_id_of(task))
            assert _amounts(october)["3.1(a)"] == ["7000.00", "0.00", "630.00", "630.00", "0.00"]


def test_two_sales_that_were_counted_once_both_count_when_the_advice_is_followed(clients: Clients) -> None:
    """Golden: README "What the firm does then". HSR/0101 on one register and hsr/0101 on another are taken for one invoice, with two
    findings and two notes (ISS-0069). Here they are two sales of 60,000.00 to one customer on one day. What the texts say of
    withdrawing is what item 12 says, also in the notes, which whoever signs the return reads. The firm gives the second sale a
    number of its own, HSR/0104, uploads one register that has each sale once, and then withdraws the two: 3.1(a)
    2,20,000.00 + 60,000.00 = 2,80,000.00, CGST = SGST 7,200.00 + 5,400.00 = 12,600.00. (To correct the number on its own
    register is not enough: the two are then one register in two states.) Sources: items 9 and 12."""
    d = clients.draft({"one.csv": _file(HOSUR), "other.csv": _file(_change(HOSUR, ("HSR/0101", "hsr/0101")))})
    _is_table(d, _HOSUR)
    found = d.task["result"]["data"]["register_findings"]
    assert sorted(f["finding"] for f in found) == ["number_written_differently", "repeated_documents"]
    assert len(d.ret["notes"]) == 2
    said = [*(f["suggested_fix"] for f in found), *(note["message"] for note in d.ret["notes"])]
    assert all("withdraw" in text.lower() for text in said)
    for text in said:
        says_how_to_withdraw(text)
    both = [*HOSUR, HOSUR[0].replace("HSR/0101", "HSR/0104")]
    d = clients.without(clients.also(d, {"both.csv": _file(both)}), ["one.csv", "other.csv"])
    _is_table(d, {**_HOSUR, "3.1(a)": ["280000.00", "20000.00", "12600.00", "12600.00", "0.00"]})


# -- a tax that was too low, and nothing said so (items 4a and 4b, Team 1, 2027-01-01) ------------------------

OWN = "29ZZZFN4321K1ZH"  # the client's own GSTIN, the one that the return is for


def test_clients_own_gstin_proves_no_register(clients: Clients) -> None:
    """Golden: README 35. Two shops each have one line CASH/09 of 20,000.00, and where a customer's GSTIN belongs both write the
    client's own. That names no customer, so these may be two shops, or one register twice: taken for one, 3,600.00 of tax
    could be missing. No figure, both named; so too in small letters with a space, in the register or on the client's record, and
    when the two files are the same byte for byte. Source: item 4a."""
    for entry, on_record in ((OWN, OWN), (f"{OWN.lower()} ", OWN), (OWN, f"{OWN.lower()} ")):
        line = entry + _cash("CASH/09", 30, 20000)
        for again in (_file([line], "\r\n"), _file([line])):
            files = {"shop-1.csv": _file([line]), "peenya.csv": _file(PEENYA), "shop-2.csv": again}
            d = clients.draft(files, gstin=on_record)
            _perhaps_one_sale(d, {"shop-1.csv": [2], "shop-2.csv": [2]})


def test_client_without_a_gstin_on_record_has_its_sales_compared(clients: Clients) -> None:
    """Golden: README 2 and 37. No GSTIN is on the client's record. An invoice for 40,000.00 to a registered customer still proves
    that two files are one register, and it counts once beside Peenya's: 92,345.60 + 40,000.00 = 1,32,345.60, CGST = SGST
    8,311.10 + 3,600.00 = 11,911.10. This is so today. Source: item 4a."""
    sale = [_to(BUILDERS, "HSR/0207", 12, 40000)]
    files = {"one.csv": _file(sale), "peenya.csv": _file(PEENYA), "two.csv": _file(sale, "\r\n")}
    d = clients.draft(files, gstin=None)
    assert d.findings() == [_finding("repeated_documents", _at("two.csv", 2))], d.task["summary"]
    row_a = _amounts(d.ret)["3.1(a)"]
    assert row_a == ["132345.60", "0.00", "11911.10", "11911.10", "0.00"], d.task["summary"]


def test_equal_bills_with_the_clients_own_gstin_are_added(clients: Clients) -> None:
    """Golden: README 36. Two shops with three bills each to people, and the client's own GSTIN beside them. Both sold for 500.00
    on the 5th. One customer who has the same amount on the same day twice is a sign of one sale (item 6b), but the client is
    no customer: 2,000.00 + 500.00 + 1,000.00 + 500.00 + 2,400.00 + 700.00 = 7,100.00, CGST = SGST 639.00. Source: item 4a."""
    one = [OWN + _cash(f"A-{day}", day, taxable) for day, taxable in ((3, 2000), (5, 500), (8, 1000))]
    two = [OWN + _cash(f"B-{day}", day, taxable) for day, taxable in ((5, 500), (10, 2400), (12, 700))]
    _added(
        clients.draft({"one.csv": _file(one), "two.csv": _file(two)}),
        *("7100.00", "0.00", "639.00", "639.00", "0.00"),
    )


def test_till_with_the_clients_own_gstin_beside_the_books(clients: Clients) -> None:
    """Golden: README 36. A till's twelve bills to people, 6,900.00, with the client's own GSTIN on each, and its bills to two
    firms, 3,000.00 and 2,100.00. The books have the twelve in one line without a GSTIN, and two other invoices. That line is
    the total of what the till sold to people: no figure, in either order. Added up, 3.1(a) would be 76,900.00 + 12,000.00 =
    88,900.00 in place of 82,000.00. Sources: items 4a and 6e1."""
    till = [*(OWN + line for line in TWELVE), _to(BUILDERS, "B13", 8, 3000), _to(KABINI, "B14", 21, 2100)]
    for d in clients.every_order({"till.csv": _file(till), "books.csv": _file(BOOKS)}):
        _perhaps_one_sale(d, {"till.csv": range(2, 14), "books.csv": [4]})


def test_another_registration_of_the_firm_is_a_customer(clients: Clients) -> None:
    """Golden: README 37. The client sends goods for 40,000.00, IGST 7,200.00, to its own shop in Delhi, which is registered there
    as 07ZZZFN4321K1ZN. That is an invoice to another person, so it proves that the two files are one register, and it counts
    once beside Peenya's: 92,345.60 + 40,000.00 = 1,32,345.60, IGST 7,200.00. So too with a second registration in the same
    State, 29ZZZFN4321K2ZG: 1,32,345.60, CGST = SGST 8,311.10 + 3,600.00 = 11,911.10. This is so today. Sources: item 4a; CGST
    Act section 25(4)."""
    for gstin, taxes, row_a in (
        ("07ZZZFN4321K1ZN", ("7200.00", "0.00", "0.00"), ("7200.00", "8311.10", "8311.10")),
        ("29ZZZFN4321K2ZG", ("0.00", "3600.00", "3600.00"), ("0.00", "11911.10", "11911.10")),
    ):
        who = f"{gstin},ZZZ Narmada second shop,Invoice"
        sent = [_line(who, "BR/07", 12, "40000.00", *taxes, "0.00", place=gstin[:2])]
        files = {"one.csv": _file(sent), "peenya.csv": _file(PEENYA), "two.csv": _file(sent, "\r\n")}
        _is_table(clients.draft(files), TABLES["peenya"] | {"3.1(a)": ["132345.60", *row_a, "0.00"]})


def _weekly(first: date, count: int) -> Lines:
    """A bill each week from this day on, the first for 10,000.00 and each for 1,000.00 more than the one before."""
    return [_bill(n + 1, first + timedelta(weeks=n), 10000 + 1000 * n) for n in range(count)]


def _bill(number: int, day: date, taxable: int) -> str:
    return _cash(f"{number}", day.day, taxable).replace("-09-2026", f"{day:-%m-%Y}")


JULY_ON = _weekly(date(2026, 7, 1), 14)  # to 30 September; five of them in September, on lines 11 to 15
APRIL_ON = _weekly(date(2026, 4, 1), 13)  # to 24 June


def test_bills_once_a_week_prove_no_register_in_a_quarter(clients: Clients) -> None:
    """Golden: README 38. A return for July to September. Two shops bill once a week, each Wednesday, by the same price list, and
    both number their bills from 1: fourteen bills, 10,000.00 to 23,000.00, together 2,31,000.00 in each shop, alike in every
    line. Taken for one register, 41,580.00 of tax is missing. No figure, both named, also when the files are the same byte
    for byte. So too when the first bill came a day later and the last one a day earlier; and with the thirteen Wednesdays
    of April to June, 2,08,000.00 in each shop. Source: item 4b."""
    moved = _change(JULY_ON, ("01-07-2026", "02-07-2026"), ("30-09-2026", "29-09-2026"))
    for bills, quarter in (
        (JULY_ON, ("2026-07-01", "2026-09-30")),
        (moved, ("2026-07-01", "2026-09-30")),
        (APRIL_ON, ("2026-04-01", "2026-06-30")),
    ):
        for again in (_file(bills, "\r\n"), _file(bills)):
            d = _quarter(clients, {"one.csv": _file(bills), "two.csv": again}, *quarter)
            _perhaps_one_sale(d, dict.fromkeys(d.files, range(2, len(bills) + 2)))


def test_what_proves_one_register_in_a_quarter(clients: Clients) -> None:
    """Golden: README 39. One day more than there are of any weekday, with a total of its own, and the second file can only be a
    copy, which counts once: the fourteen Wednesdays and Thursday 2 July, 24,000.00, come to 2,55,000.00, CGST = SGST
    22,950.00; the thirteen of April to June and Thursday 2 April, 23,000.00, to 2,31,000.00 and 20,790.00. And a shop has a
    register for each month, July's is there twice, and it has six bills on six days, 75,000.00. Six are enough in one month:
    with August's bill of 10,000.00 it is 85,000.00 and 7,650.00. This is so today. Source: item 4b."""
    july_on, april_on = ("2026-07-01", "2026-09-30"), ("2026-04-01", "2026-06-30")
    july = [_bill(n, date(2026, 7, 4 * n), 9000 + 1000 * n) for n in range(1, 7)]
    august = {"august.csv": _file([_bill(7, date(2026, 8, 3), 10000)])}
    for bills, others, quarter, taxable, tax in (
        ([*JULY_ON, _bill(15, date(2026, 7, 2), 24000)], {}, july_on, "255000.00", "22950.00"),
        ([*APRIL_ON, _bill(14, date(2026, 4, 2), 23000)], {}, april_on, "231000.00", "20790.00"),
        (july, august, july_on, "85000.00", "7650.00"),
    ):
        for again in (_file(bills, "\r\n"), _file(bills)):
            d = _quarter(clients, {"one.csv": _file(bills), **others, "two.csv": again}, *quarter)
            assert d.named() == [], d.task["summary"]
            assert _amounts(d.ret)["3.1(a)"] == [taxable, "0.00", tax, tax, "0.00"]


def test_one_file_of_several_months_in_two_shops(clients: Clients) -> None:
    """Golden: README 40. The two shops of 38, each with its file for July to September, and the return is for September alone. The
    files are the same byte for byte, so item 8 asks the whole file, and that is a bill a week in a time of 92 days. No figure:
    September has the last five, 19,000.00 to 23,000.00, 1,05,000.00 in each shop, and with one of the two 18,900.00 of tax is
    missing. With 2 July's bill in the file it can only be one that was uploaded twice: 1,05,000.00, CGST = SGST 9,450.00.
    Sources: items 4b and 8."""
    bills = _file(JULY_ON)
    d = clients.draft({"one.csv": bills, "two.csv": bills})
    _perhaps_one_sale(d, dict.fromkeys(d.files, range(11, 16)))
    more = _file([*JULY_ON, _bill(15, date(2026, 7, 2), 24000)])
    d = clients.draft({"one.csv": more, "two.csv": more})
    assert d.named() == [], d.task["summary"]
    assert _amounts(d.ret)["3.1(a)"] == ["105000.00", "0.00", "9450.00", "9450.00", "0.00"]


# -- no more than 200 registers (item 13, ISS-0124 and ISS-0166) ----------------------------------------------


def _shop(n: int, file: str = "") -> dict[str, bytes]:
    """The register of shop ``n`` for September, with one line of the 30th: 10.00 for each unit of its number."""
    return {file or f"{n}.csv": _file([_cash(f"{n}", 30, 10 * n)])}


def _are_too_many(d: Drafted, registers: int) -> None:
    """No figure because of their number and for no other reason. The summary and the red flag have that number, the limit and what to do."""
    assert d.named() == ["limit.sales_registers"], d.task["summary"]
    assert {(f["status"], f["amount"]) for f in d.table().values()} == {("unknown", None)}
    assert (d.ret["outcome"], d.findings()) == ("unknown", [])
    assert re.search(rf"\b{registers}\b", d.sentence("register")), d.task["summary"]
    assert d.sentence("upload", "once"), d.task["summary"]
    ((field, flags),) = [(field, f["flags"]) for field, f in d.table().items() if f["flags"]]
    (flag,) = flags
    assert (field, flag["code"], flag["lineage"]) == ("3.1(a).taxable_value", "drafted_without_figure", [])
    for said in (d.task["summary"], flag["message"]):
        assert re.search(rf"\b{registers}\b", said) and re.search(r"\b200\b", said), said
        assert re.search(r"\b(each|every)\b[^.]*\bonce\b", said), said
        says_how_to_withdraw(said)
    assert len(flag["message"]) <= 400


def test_more_than_two_hundred_registers_give_no_figure(clients: Clients) -> None:
    """Golden: README 50. 200 shops have a register each for September, and the golden purchases are there: 10,01,000.00. With an older one of
    shop 401, which has another amount for the same bill, there are 201 and no figure, and nobody is told that two of them differ, as none
    is compared; Table 4(A)(5) is golden, and the return lists all 201 files. A register of July is none of September's, and the 201st
    of the quarter. Shop 600's September comes again in one file with that of a shop 601; until the first is withdrawn there are 201, and then
    the table has all sales, 10,07,010.00, CGST = SGST 90,630.90. Neither a copy of that file, which names a customer, nor a register of October is
    one more. A copy of a file with one cash line is: 201 again, and the return is not flagged when it is withdrawn. Source: item 13."""
    shops = {name: raw for n in range(401, 601) for name, raw in _shop(n).items()}
    older = {"401-older.csv": _file([_cash("401", 30, 4000)])}
    d = clients.draft({name: in_document(name) for name in (PURCHASE_REGISTER, GSTR2B)} | shops | older)
    _are_too_many(d, 201)
    itc = [field for field in GOLDEN if field.startswith("4(A)(5)")]
    assert {f: figures(d.ret)[f]["amount"] for f in itc} == {f: GOLDEN[f]["amount"] for f in itc}
    listed = d.ret["made_from"]["sales_register"]["files"]
    assert [d.firm.files[x["document_id"]] for x in listed] == [*shops, *older]
    assert {x["counted_on_another"] for x in listed} == {None}
    d = clients.without(d, older)
    _added(d, "1001000.00", "0.00", "90090.00", "90090.00", "0.00")

    july = {"july.csv": _file([_bill(700, date(2026, 7, 30), 7000)])}
    _are_too_many(clients.also(replace(d, period=("2026-07-01", "2026-09-30")), july), 201)

    two_shops = _file([_cash("600", 30, 6000), _to(BUILDERS, "601", 30, 6010)])
    october = _file([_bill(1001, date(2026, 10, 30), 10010)])
    d = clients.also(d, {"600-601.csv": two_shops, "600-601 (1).csv": two_shops, "october.csv": october})
    _are_too_many(d, 201)
    d = clients.without(d, ["600.csv"])
    _added(d, "1007010.00", "0.00", "90630.90", "90630.90", "0.00")

    d = clients.also(d, _shop(401, "401 (1).csv"))
    _are_too_many(d, 201)
    (again,) = (document_id for document_id, name in d.firm.files.items() if name == "401 (1).csv")
    withdraw_ok(clients.h, d.firm.manager, d.firm.client_id, again, "Uploaded twice")
    assert get_return(clients.h, d.firm.preparer, d.ret["return_id"])["withdrawn_documents"] == []
