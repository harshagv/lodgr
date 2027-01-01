"""A register line whose Total is not the sum of its amounts is a red flag on the return: the file may have been cut short.

Decided by the user on 2027-01-01. They were shown: "Register that was cut short. A line is flagged if its Total isn't the sum of its
amounts. In tests this caught 73 of 93 cuts that go unnoticed today. Firms that round their totals would see it often."; were asked
"Accept all nine rules as I recommend them?", and answered: "Yes, accept all". The rules below are Team 1's. They go further than
these words where they look at how the last Total is written (1c), and less far where they let a rupee pass (1a), an
invoice's total on each of its lines (1b) and a Total that is not there (1d). The rupee of 1a was put to the user by itself the same day ("A
Total may be up to 1.00 off"): "Yes, accept all".

What it is for: a file that breaks off between two cells is no register, and that is a red flag (tests/scenarios/test_documents_not_read.py).
One that breaks off inside the last cell of a line, its Total, is one: Lodgr sums the lines that are left, and nothing says that others are
missing.
Other sources: CLAUDE.md "Model guardrails", non-negotiables 4 and 5; CGST Act s.170, tax is "rounded off to the nearest rupee", and
CGST Rules rule 46(j), an invoice has the "total value of supply of goods or services or both" (both read 2027-01-01):
https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter21/section170_v1.00.html,
.../gst/rules/cgst_rules/active/chapter6/rule46_v1.00.html.
Golden: in-gstr3b-2026-09 (README "Files that do not fit" 21 to 24).

Rules (Team 1, 2027-01-01)
==========================

1. **Which Totals are off.** The sum is Taxable Value + IGST + CGST + SGST + Cess. A Total is off when
   a. it is more than 1.00 away from the sum of its line. One rupee exactly is not off: many programs round an invoice to whole
      rupees and still write ``218891.00``. That hides no cut that an exact comparison would show, because of c;
   b. and, with a Document Number, also more than 1.00 away from the sum of all lines of that document (the type, the other party's
      GSTIN and the number) in the file. Many programs repeat the invoice's total on each line of an invoice with several rates;
   c. or, **in the last line of the file only,** where a cut shows, it is written unlike all others: with fewer than two decimals
      (``283200``, ``283200.``, ``283200.0``), though every other amount in the file has two; or empty, though no other line's Total is, so
      also that of the only line, as a file that broke off there has lost all the rest. A file whose amounts are written like
      that elsewhere too, as spreadsheets do (``283200``, ``218890.5``), is not off for it;
   d. or it is not a number: words, or commas in it. An empty one says nothing, apart from c: not on some lines, nor on all of several.
   - A minus before the Total of a credit note does not count, as some programs write one there. On an invoice it does.
   - Quotes and the kind of line break do not matter, nor whether the file ends with one.
2. **Which lines.** Of the client's sales registers for Table 3.1 and of its purchase registers for Table 4(A)(5), those that are not withdrawn and
   can be read, and that have a line dated in the period or lines of more than one month:
   - each line dated in the period; and
   - the last line of the file, whatever its date: a cut may have taken lines of this month.
   - Also of a register of which no line counts because another one has the same; and also when the table has no figure.
   - Not a register with lines of one other month only. What it lost was most likely of that month too, and that month's return has the
     flag. Otherwise one odd line in April's register would flag every return after it, and all that could be done would be
     to withdraw a register that April's return rests on.
   - A file that was uploaded twice is looked at once.
3. **The flag.** ``{"code": "total_is_not_the_sum", "message", "lineage"}``, one for each table, on its first figure
   (``3.1(a).taxable_value``, ``4(A)(5).integrated_tax``). ``lineage`` has each of these lines, ``{"document_id", "locator": "line:<n>"}``, however
   many they are, as the figures cite every line too. ``message`` says how many they are, that their Total is not the sum, and to
   check that the file is whole. It does not say that the file was cut: freight, tax collected at source, a round-off of more than a
   rupee or a wrong amount look the same. If it speaks of withdrawing a register, then as tests/scenarios/in/test_sales_registers_in.py
   item 12 has it. It has at most 400 characters, and no file name, number of a document or name of anybody.
4. **From the draft on, until a draft without such a line.** It stays when the figure is changed or entered by hand and when that is
   cleared, and it is in the version, in what the approver acknowledges, in the dry run and in the export.
5. **Nothing else changes.** No amount, status, outcome, ``missing``, note or finding is another one because of the flag, and no Total
   is ever used for a figure. Registers are still compared without their Totals (tests/scenarios/in/test_sales_registers_in.py item 3).
6. **A file that only this flag cites was not used**, as with ``document_not_read`` (tests/scenarios/test_documents_not_read.py rule 6).
7. **A match on its own** (``reconcile.requested``) says nothing of it. It names each document of GSTR-2B that the register lacks
   (``missing_in_register``), so also every purchase a cut took whose credit could count.

NOT COVERED, because no file shows it:
- a cut at the end of a line, before or after its line break. Of the places where the golden sales register can break off and still be a
  register with a wrong figure, 93, that is 20; the 73 inside a Total are all shown. Of the golden purchase register 63, 14 and 49;
- in a file whose amounts are written with fewer decimals, a cut that takes less than about a rupee off the Total: ``218890`` of
  ``218890.59``. In made-up spreadsheets of 40 lines 220 of 351 places are shown; with two decimals everywhere 311 of 392.
Not settled: which copy of a file that was uploaded twice is cited.
"""

from __future__ import annotations

import json
import re
from typing import Any

from tests.acceptance_support import Harness
from tests.m2_support import document_bytes
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    September,
    expected,
    export_again,
    figures,
    finish,
    flagged_fields,
    get_return,
    in_document,
    ok,
    reopen,
    request_draft,
    return_id_of,
    says_how_to_withdraw,
)

CODE = "total_is_not_the_sum"
SALES, ITC = "3.1(a).taxable_value", "4(A)(5).integrated_tax"  # the first figure of each table
GOLDEN = {f["field"]: f["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
_SALES, _BOOKS = in_document(SALES_REGISTER), in_document(PURCHASE_REGISTER)
_HOSUR = document_bytes(IN_DATASET, "sales_register_2026-09_hosur-road.csv")


def _lines(register: bytes, *numbers: int) -> bytes:
    """The header and these lines of ``register``, in this order."""
    lines = register.splitlines(keepends=True)
    return b"".join(lines[n - 1] for n in (1, *numbers))


def _totals(register: bytes, totals: dict[int, str]) -> bytes:
    """``register`` with these texts as the Total of these lines."""
    lines = register.decode().splitlines()
    for n, total in totals.items():
        lines[n - 1] = f"{lines[n - 1].rpartition(',')[0]},{total}"
    return "".join(f"{line}\n" for line in lines).encode()


def _spreadsheet(register: bytes) -> bytes:
    """``register`` with its amounts as a spreadsheet writes them: 59000 and 4347.4 for 59000.00 and 4347.40."""
    return re.sub(rb"\.(\d*?)0+(?=[,\n])", lambda m: b"." + m[1] if m[1] else b"", register)


def _quoted(register: bytes) -> bytes:
    """Every cell in quotes, another kind of line break, and none at the end."""
    return b"\r\n".join(b'"' + line.replace(b",", b'","') + b'"' for line in register.splitlines())


# The purchases with the credit note further up, so that the books have it when the file breaks off after KP/0915 (line 5).
BOOKS = _lines(_BOOKS, 2, 3, 6, 4, 5, 7, 8)
FILES = {
    "sales-cut.csv": _SALES[: _SALES.index(b"218890.59") + 4],
    "books-cut.csv": BOOKS[: BOOKS.index(b"14567.81") + 7],
    SALES_REGISTER: _SALES,
    "books.csv": BOOKS,
    GSTR2B: in_document(GSTR2B),
    "copy-cut.csv": _SALES[
        : _SALES.rindex(b"23600.00") + 7
    ],  # all lines are there: the last one's Total is 23600.0
}


def _amounts(ret: dict[str, Any]) -> dict[str, str | None]:
    return {field: f["amount"] for field, f in figures(ret).items()}


def _says(ret: dict[str, Any], names: dict[str, str], at: dict[str, dict[str, list[int]]]) -> None:
    """The flag is on the figures in ``at`` and on no other, once on each, cites exactly the lines given there by file, and says how many
    they are and what to do (rules 2 and 3). ``names`` has the name of each document."""
    found = {field: [x for x in f["flags"] if x["code"] == CODE] for field, f in figures(ret).items()}
    assert [field for field, flags in found.items() if flags] == list(at)
    for field, lines in at.items():
        (flag,) = found[field]
        cited: dict[str, list[int]] = {}
        for ref in flag["lineage"]:
            assert set(ref) == {"document_id", "locator"}
            cited.setdefault(names[ref["document_id"]], []).append(int(ref["locator"].removeprefix("line:")))
        assert {name: sorted(numbers) for name, numbers in cited.items()} == lines
        message = flag["message"]
        said = message.lower()
        assert re.search(rf"\b{sum(map(len, lines.values()))}\b", message) and len(message) <= 400, message
        for words in (
            r"\btotals?\b",
            r"\bsum\b|\badd(s|ed)? up\b",
            r"\bwhole\b|\bcomplete\b|\bcut\b",
            r"\bcheck|\bwhether\b|\bis it\b|\bmake sure\b|\bsee if\b",
            r"\bupload",
        ):
            assert re.search(words, said), f"{message!r} does not say {words}"
        assert not re.search(
            r"\bfiles? (was|were|is|are|has been|have been) (cut|truncated|incomplete)", said
        )
        assert [x for x in ("NHS/", "KP/0915", "ZZZ", ".csv") if x in message] == []
        if "withdr" in said:
            says_how_to_withdraw(message)


def test_registers_that_were_cut_short_are_a_red_flag_the_approver_acknowledges(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 21 to 23. Sources: the user's decision of 2027-01-01; rules 1 to 5. The
    sales register breaks off inside the Total of its second invoice, the purchase register inside that of KP/0915. As before, the
    figures are the sums of what is left: 11,472.70 of tax too little, and 1,400.00 of credit. The first figure of each table now has a
    flag that cites the line where the file ends. It is there when the figure is changed by hand, in what the approver
    acknowledges and in the exported file. With the whole files uploaded, the two others withdrawn and the return drafted again it is the golden
    draft, without a flag."""
    september = September(harness, FILES, ["sales-cut.csv", "books-cut.csv", GSTR2B])
    drafted = september.draft([])
    row = ("425500.50", "33390.09", "21600.00", "21600.00", "0.00")
    columns = ("taxable_value", "integrated_tax", "central_tax", "state_ut_tax", "cess")
    table = {field: None if field.startswith("4") else "0.00" for field in GOLDEN}
    table |= {f"3.1(a).{column}": amount for column, amount in zip(columns, row, strict=True)}
    credit = {
        "integrated_tax": "45000.00",
        "central_tax": "8100.00",
        "state_ut_tax": "8100.00",
        "cess": "0.00",
    }
    table |= {f"4(A)(5).{column}": amount for column, amount in credit.items()}
    names = {document_id: name for name, document_id in september.ids.items()}
    at = {SALES: {"sales-cut.csv": [3]}, ITC: {"books-cut.csv": [5]}}
    assert (_amounts(drafted), flagged_fields(drafted)) == (table, [SALES, ITC])
    _says(drafted, names, at)

    entered = september.enter([SALES, ITC])
    _says(entered, names, at)
    file, approval = finish(harness, september.firm, september.return_id)
    assert approval["acknowledged_flags"] == [SALES, ITC]
    exported = {f["field"]: sorted(f["flags"]) for f in json.loads(file)["figures"] if f["flags"]}
    assert exported == {field: ["differs_from_computation", CODE] for field in (SALES, ITC)}
    ok(reopen(harness, september.firm.manager, september.return_id), 200, "reopen")
    cleared = september.clear([SALES, ITC])
    assert (cleared["version"], cleared["content"]) == (drafted["version"], drafted["content"])

    september.upload([SALES_REGISTER, "books.csv"])
    september.withdraw(["sales-cut.csv", "books-cut.csv"])
    again = september.draft([])
    assert (_amounts(again), flagged_fields(again)) == (GOLDEN, [])


_AUGUST = _lines(_HOSUR, 7)  # HSR/0099, dated 31-08-2026
_FREIGHT = b"".join(  # 50.00 of freight in each Total
    b",Walk-in customers,Invoice,HSR/F/%d,05-09-2026,29,Taxable,100.00,0.00,9.00,9.00,0.00,168.00\n" % n
    for n in range(1, 121)
)
# One of two cash sales of 118.00 without a number: 236.00 is what they come to together, but they are no invoice.
_NO_NUMBER = b",Walk-in customers,Invoice,,05-09-2026,29,Taxable,100.00,0.00,9.00,9.00,0.00,236.00\n"
# Invoice 7 of two suppliers. That of the first has two lines, 118000.00 and 11800.00, and its Total on both of them.
_SEVEN = _totals(_lines(_BOOKS, 2, 6, 3), {2: "129800.00", 3: "129800.00"}).replace(
    b"Credit Note", b"Invoice"
)
_SEVEN = re.sub(rb"SS/26-27/0451|SS/CN/0032|MT-7781", b"7", _SEVEN).replace(b"20-09-2026", b"05-09-2026")
# Each a register of its own: the file, and the lines whose Total is off. Lines 2 to 6 of Hosur Road's register are of September, 3 and 4
# are one invoice of 118000.00 and 42000.00, and line 7, the last one, is of August.
SALES_CASES: dict[str, tuple[bytes, list[int]]] = {
    "as-it-is": (_HOSUR, []),
    # 1a and b
    "up-to-a-rupee": (_totals(_HOSUR, {2: "70801.00", 5: "74999.00", 7: "11801.00"}), []),
    "more-than-a-rupee": (_totals(_HOSUR, {2: "70801.01", 5: "74998.99"}), [2, 5]),
    "whole-rupees": (_totals(_SALES, {3: "218891.00", 6: "18210.00"}), []),
    "the-invoice-on-each-line": (_totals(_HOSUR, {3: "160000.00", 4: "160000.00"}), []),
    "nor-the-invoice": (_totals(_HOSUR, {3: "160001.01", 4: "160000.00"}), [3]),
    "without-numbers": (_lines(_HOSUR) + 2 * _NO_NUMBER, [2, 3]),
    # 1c
    "last-without-a-decimal": (_totals(_HOSUR, {7: "11800"}), [7]),
    "last-with-a-point": (_totals(_HOSUR, {7: "11800."}), [7]),
    "last-with-one-decimal": (_totals(_HOSUR, {7: "11800.0"}), [7]),
    "last-with-less": (_totals(_HOSUR, {7: "118"}), [7]),
    "last-is-empty": (_totals(_HOSUR, {7: ""}), [7]),
    "another-without-a-decimal": (_totals(_HOSUR, {2: "70800"}), []),
    "spreadsheet": (_spreadsheet(_SALES), []),
    "spreadsheet-of-two": (_spreadsheet(_lines(_SALES, 3, 2)), []),  # Totals 218890.59 and 283200, but 185500.5 is an amount
    "spreadsheet-cut": (_spreadsheet(_SALES).removesuffix(b"0\n"), [11]),
    "one-line": (_lines(_HOSUR, 2), []),
    "one-line-cut": (_lines(_HOSUR, 2).removesuffix(b".00\n"), [2]),
    "one-line-without-a-total": (_lines(_HOSUR, 2).removesuffix(b"70800.00\n"), [2]),
    # 1d
    "one-empty": (_totals(_HOSUR, {4: ""}), []),
    "all-empty": (_totals(_HOSUR, dict.fromkeys(range(2, 8), "")), []),
    "no-number": (_totals(_HOSUR, {2: "as agreed", 6: '"23,600.00"'}), [2, 6]),
    "minus-on-an-invoice": (_totals(_HOSUR, {2: "-70800.00"}), [2]),
    "quoted": (_quoted(_HOSUR), []),
    # 2
    "another-month": (_totals(_lines(_HOSUR, 7, 2), {2: "11900.00"}), []),
    "only-another-month": (_totals(_AUGUST, {2: "1180"}), []),
    "two-other-months": (_totals(_AUGUST + _lines(_SALES, 11).splitlines(keepends=True)[1], {3: "2360"}), [3]),
    # 3: each of them, however many
    "freight": (_lines(_HOSUR) + _FREIGHT, list(range(2, 122))),
}  # fmt: skip
PURCHASE_CASES: dict[str, tuple[bytes, list[int]]] = {
    "books-as-they-are": (_BOOKS, []),
    "books-up-to-a-rupee": (_totals(_BOOKS, {3: "295001.00"}), []),
    "books-more-than-a-rupee": (_totals(_BOOKS, {3: "295001.01"}), [3]),
    "books-with-one-number-twice": (_SEVEN, []),
    "books-cut": (_BOOKS.removesuffix(b"0\n"), [8]),
    "books-with-a-minus": (_totals(_BOOKS, {2: "-118000.00", 6: "-11800.00"}), [2]),  # 6 is the credit note
}


def test_which_totals_are_off(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 24. Sources: CGST Act s.170; CGST Rules rule 46(j); rules 1 to 3 and 5. The
    registers without such a line are uploaded, and one draft looks at each of them: no flag. Then come the others, one of them twice,
    and the next draft has the flag, for each table one, with exactly the lines that are off. The sales registers contradict each other and
    there is no GSTR-2B, so neither table has a figure in either draft, and whatever other flags say of that they say in both."""
    cases = SALES_CASES | PURCHASE_CASES
    files = {name: raw for name, (raw, _) in cases.items()} | {"again": cases["no-number"][0]}
    right = [name for name, (_, lines) in cases.items() if not lines]
    september = September(harness, files, right)
    preparer = september.firm.preparer

    def drafted(at: dict[str, dict[str, list[int]]]) -> dict[str, list[str]]:
        """The flags of the return drafted (again), but for this one, which is as in ``at``."""
        task = request_draft(harness, preparer, september.firm, "GSTR-3B", "2026-09-01", "2026-09-30")
        ret = get_return(harness, preparer, return_id_of(task))
        assert _amounts(ret) == dict.fromkeys(GOLDEN)
        names = {
            document_id: "no-number" if name == "again" else name
            for name, document_id in september.ids.items()
        }
        _says(ret, names, at)
        return {
            field: [x["code"] for x in f["flags"] if x["code"] != CODE] for field, f in figures(ret).items()
        }

    others = drafted({})
    september.upload([name for name in files if name not in right])
    tables = {SALES: SALES_CASES, ITC: PURCHASE_CASES}
    off = {
        field: {name: lines for name, (_, lines) in table.items() if lines} for field, table in tables.items()
    }
    assert drafted(off) == others


def test_a_copy_that_only_the_flag_cites_was_not_used(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: the user's decision of 2026-12-23 (tests/scenarios/test_document_withdrawal.py item 5); rules 2, 5 and
    6. The sales register is there twice, once cut inside the Total of its last line, which is of October. Its documents are the same, so each counts
    once, the draft is golden and says that lines were repeated, and the flag cites the copy. The return is approved and exported.
    Withdrawn after that, the copy stops nothing: no figure rests on it. Drafted again, the return has no flag."""
    september = September(harness, FILES, [SALES_REGISTER, "copy-cut.csv", "books.csv", GSTR2B])
    ret = september.draft([])
    assert _amounts(ret) == GOLDEN
    assert [note["code"] for note in ret["notes"]] == ["repeated_documents"]
    names = {document_id: name for name, document_id in september.ids.items()}
    _says(ret, names, {SALES: {"copy-cut.csv": [11]}})
    _, approval = finish(harness, september.firm, september.return_id)
    assert approval["acknowledged_flags"] == [SALES]
    september.withdraw(["copy-cut.csv"])
    export_again(harness, september.firm, september.return_id)
    ok(reopen(harness, september.firm.manager, september.return_id), 200, "reopen")
    assert flagged_fields(september.draft([])) == []
