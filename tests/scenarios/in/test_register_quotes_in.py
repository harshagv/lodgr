"""A stray quotation mark in a sales or purchase register never hides a line.

Decided by the user on 2027-01-01. They were shown what goes wrong, the 72,000.00 of tax that is missing in golden 32, the rule ("Lodgr gives
no figure for such a register and names the line") and its cost ("there is no figure until the marks are replaced by the names"); were
asked "Accept all ten open points as I recommend them?", of which this is one; and answered: "Yes, accept all". The rules below are Team 1's.
Sources: CLAUDE.md non-negotiables 4 and 5 (every figure traces to a source line; unknown means unknown). RFC 4180, section 2, items 5
to 7 (read 2027-01-01): a cell with a quotation mark in it is put into quotation marks, and the mark in it is written twice:
https://www.rfc-editor.org/rfc/rfc4180
Golden: in-gstr3b-2026-09, README "Registers that gave too little and said nothing" 32 to 34.

**What goes wrong without it.** A quotation mark at the start of a cell opens it, and everything up to the next one belongs to the
cell, commas and line breaks too. A clerk types a ditto mark (") for "the same customer" on two lines, and the program writes it as
it is. Then all from the first mark to the second is one customer's name: the amounts of the first of the two lines, and every
line between them. What is left has the right number of columns, so the draft has a figure that is too low, with nothing to
acknowledge.

Rules
=====

1. **When a register cannot be read.** One of its rows has a line break in a cell (a line feed, a carriage return or both), and in a
   cell of that row, this one or another and in whatever column, stands between commas or line breaks, by itself or with spaces
   around it, a Document Type or a Supply Type of the register: ``Invoice``, ``Credit Note``, ``Debit Note``, ``Taxable``, ``Zero
   Rated``, ``Nil Rated``, ``Exempted``, ``Non-GST``. A cell that is nothing but such a word does not count: the row has its own. It
   holds for sales and purchase registers. Text that runs from inside one line into another one always has the type of one of the two
   in it, whatever the order of the columns. Two or three marks put it into the cell with the line break, four can divide it
   among two cells. So it does not matter how many lines are hidden, which column the marks are in, or whether they are ditto
   marks, inches or a name in quotation marks.
2. **What is read as before.** Names, addresses, numbers and places over as many lines as they need, with any number of commas,
   with dates, with these words inside a longer text ("Invoice address: ..."), and with quotation marks that are written twice, as a
   spreadsheet writes them.
3. **It is a register all the same.** Intake says ``sales_register_csv`` or ``purchase_register_csv`` as ever, and the draft does what it does
   with any register that cannot be read: ``missing`` names it, and its table has no figure, also when there are other registers. If the
   file were ``unknown``, the others would give a figure without it. Nothing is repaired: which marks are text would be a guess.
4. **What a firm is told.** The ``summary`` of the draft's task names the line on which the cell begins (``line 3``; the header is line
   1, and an address over three lines takes three), for a purchase register too. In a spreadsheet nobody can see what is wrong with it.

NOT COVERED: hidden lines of which neither the Document Type nor the Supply Type is one that Lodgr knows. If they were not hidden, the
register could not be read because of them. Nor lines of which each type is alone in a cell of another column or has a mark in its place.
That takes four marks or more and columns in an unusual order: with four it was so in 10 of 2.4 million sales registers and in 57 of 1.6 million
purchase registers, and nearly all of these have the red flag for their Total (tests/scenarios/in/test_register_totals_in.py).
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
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
    expected,
    figures,
    get_return,
    golden_figure,
    in_document,
    put_documents,
    request_draft,
    return_id_of,
    seed_firm,
)

GOLDEN = {
    f["field"]: golden_figure(f)["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]
}
COLUMNS = ("taxable_value", "integrated_tax", "central_tax", "state_ut_tax", "cess")
DITTO = '"'
Row = list[str]


def _rows(raw: bytes) -> list[Row]:
    return list(csv.reader(io.StringIO(raw.decode())))


SALES_HEADER = _rows(in_document(SALES_REGISTER))[0]
BOOKS_HEADER, *BOOKS = _rows(in_document(PURCHASE_REGISTER))


def _sale(gstin: str, name: str, number: str, day: int, taxable: int) -> Row:
    tax = f"{taxable * 9 // 100}.00"
    cells = [gstin, name, "Invoice", number, f"{day:02d}-09-2026", "29", "Taxable", f"{taxable}.00"]
    return [*cells, "0.00", tax, tax, "0.00", f"{taxable * 118 // 100}.00"]


BUILDERS, KABINI = ("29ZZZCT7007G1ZL", "ZZZ Tungabhadra Builders"), ("29ZZZCK2020L1ZW", "ZZZ Kabini Traders")
# 60,000.00 + 4,00,000.00 + 30,000.00 + 20,000.00 = 5,10,000.00 at 9% + 9%, on lines 2 to 5 of a file.
SOLD = [
    _sale(*BUILDERS, "HSR/0101", 2, 60000),
    _sale(*BUILDERS, "HSR/0102", 4, 400000),
    _sale(*BUILDERS, "HSR/0103", 11, 30000),
    _sale(*KABINI, "HSR/0104", 18, 20000),
]
ALL_SOLD = ["510000.00", "0.00", "45900.00", "45900.00", "0.00"]


def _typed(rows: list[Row], header: Row, cells: Mapping[tuple[int, str], str]) -> list[Row]:
    """The rows with other text in some cells, by line of the file (the header is line 1) and column."""
    out = [list(row) for row in rows]
    for (line, column), text in cells.items():
        out[line - 2][header.index(column)] = text
    return out


def _as_typed(header: Row, rows: list[Row], eol: str = "\n") -> bytes:
    """The file as a program writes it that puts nothing into quotation marks."""
    return "".join(",".join(row) + eol for row in [header, *rows]).encode()


def _as_it_should_be(header: Row, rows: list[Row], eol: str = "\r\n") -> bytes:
    """The same as a spreadsheet writes it."""
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator=eol).writerows([header, *rows])
    return out.getvalue().encode()


@dataclass(frozen=True)
class Drafted:
    files: dict[str, str]  # document id -> name
    task: dict[str, Any]
    ret: dict[str, Any]

    def missing(self) -> list[str]:
        """What ``missing`` has, a file by its name."""
        return [self.files.get(m.removeprefix("document:"), m) for m in self.ret["missing"]]

    def amounts(self, row: str) -> list[str | None]:
        return [f["amount"] for field, f in figures(self.ret).items() if field.startswith(f"{row}.")]


class Clients:
    """Clients of the golden firm with their September, one for each set of files, in one app."""

    def __init__(self, h: Harness) -> None:
        self.h, self.firm, self.count = h, seed_firm(h, IN_DATASET, PEOPLE_IN), 0

    def draft(self, files: dict[str, bytes]) -> Drafted:
        self.count += 1
        client_id = f"in-ret-quotes-{self.count}"
        self.h.seed_client(self.firm.tenant_id, client_id, "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        firm: Firm = replace(self.firm, client_id=client_id, files={})
        put_documents(self.h, firm, files)
        task = request_draft(self.h, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
        return Drafted(firm.files, task, get_return(self.h, firm.preparer, return_id_of(task)))


@pytest.fixture
def clients(harness: Harness) -> Clients:
    return Clients(harness)


NO_ITC = ["document.purchase_register", "document.gstr2b"]  # most drafts here have sales registers only


def _is_unread(d: Drafted, names: Iterable[str], what: str) -> None:
    """Table 3.1 has no figure, and ``missing`` names these registers and no other."""
    amounts = {row: d.amounts(row) for row in ("3.1(a)", "3.1(b)", "3.1(c)", "3.1(e)")}
    assert {a for row in amounts.values() for a in row} == {None}, f"{what}: 3.1(a) is {amounts['3.1(a)']}"
    assert [m for m in d.missing() if m not in NO_ITC] == list(names), what


# -- marks that hide lines ---------------------------------------------------------------------------


@pytest.mark.parametrize("eol", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
def test_ditto_marks_for_a_customer_hide_no_line(clients: Clients, eol: str) -> None:
    """Golden: in-gstr3b-2026-09 README 32. Four invoices, 60,000.00 + 4,00,000.00 + 30,000.00 + 20,000.00 = 5,10,000.00, with a ditto
    mark for the customer's name on the second and third. 3.1(a) had 60,000.00 + 30,000.00 + 20,000.00 = 1,10,000.00, CGST =
    SGST 9,900.00 in place of 45,900.00: 72,000.00 of tax was missing. Now there is no figure and the file is named. So too
    with a line between the two marks, and in a file with nothing before or after them. Source: rule 1."""
    for lines in ((3, 4), (3, 5), (2, 5)):
        marks = dict.fromkeys([(line, "Customer Name") for line in lines], DITTO)
        d = clients.draft({"hosur.csv": _as_typed(SALES_HEADER, _typed(SOLD, SALES_HEADER, marks), eol)})
        _is_unread(d, ["hosur.csv"], f"marks on lines {lines}")


def test_marks_in_any_cell_hide_no_line(clients: Clients) -> None:
    """Golden: in-gstr3b-2026-09 README 32. The marks in each other column that takes any text: the customer's GSTIN, the
    document number, the place of supply and the Total. A name with a mark before it and a comma in it, and inches at the end
    of the next name; ditto marks from a program that puts every name into quotation marks, but writes a mark in it once;
    a program that writes spaces around every text; one that writes whole rupees; a hidden line that is a bill of supply, a
    type that Lodgr does not know; and ditto marks for the customer's GSTIN and two more cells of one line and for the name on the
    next, where the types are in the first cell and the line break is in the second. No figure in any of them. Source: rule 1."""
    columns = ("Customer GSTIN", "Document Number", "Place of Supply", "Total")
    typed: dict[str, dict[tuple[int, str], str]] = {
        column: {(3, column): DITTO, (4, column): DITTO} for column in columns
    }
    typed["a name and inches"] = {
        (3, "Customer Name"): '"Tungabhadra, Builders',
        (4, "Customer Name"): 'ZZZ Tungabhadra Pipes 12"',
    }
    typed["every text in marks"] = {(3, "Customer Name"): '"""', (4, "Customer Name"): '"""'}
    typed["spaces"] = {
        (3, "Customer Name"): DITTO,
        (3, "Document Type"): " Invoice ",
        (3, "Supply Type"): " Taxable ",
        (4, "Customer Name"): DITTO,
    }
    typed["whole rupees"] = {
        (line, column): text.removesuffix(".00")
        for line, row in ((3, SOLD[1]), (4, SOLD[2]))
        for column, text in zip(SALES_HEADER[7:], row[7:], strict=True)
    } | {(3, "Customer Name"): DITTO, (4, "Customer Name"): DITTO}
    typed["a bill of supply"] = {
        (3, "Customer Name"): DITTO,
        (3, "Document Type"): "Bill of Supply",
        (3, "Supply Type"): "Exempted",
        (4, "Customer Name"): DITTO,
    }
    for two in (("CGST", "SGST"), ("Cess", "Total")):
        marks = [(3, "Customer GSTIN"), *((3, column) for column in two), (4, "Customer Name")]
        typed[f"four marks, {two}"] = dict.fromkeys(marks, DITTO)
    for what, cells in typed.items():
        raw = _as_typed(SALES_HEADER, _typed(SOLD, SALES_HEADER, cells))
        d = clients.draft({"hosur.csv": raw})
        _is_unread(d, ["hosur.csv"], what)
        assert re.search(r"\bline 3\b", d.task["summary"]), (what, d.task["summary"])


def test_other_registers_give_no_figure_without_the_one_with_the_marks(clients: Clients) -> None:
    """Golden: in-gstr3b-2026-09 README 32. The register with the ditto marks beside Peenya's, whichever was uploaded first. Without
    it 3.1(a) would be Peenya's 92,345.60 alone, so there is no figure, and only the register with the marks is named.
    Source: rule 3."""
    marks = {(3, "Customer Name"): DITTO, (4, "Customer Name"): DITTO}
    hosur = _as_typed(SALES_HEADER, _typed(SOLD, SALES_HEADER, marks))
    peenya = (golden(IN_DATASET) / "documents" / "sales_register_2026-09_peenya.csv").read_bytes()
    for files in ({"hosur.csv": hosur, "peenya.csv": peenya}, {"peenya.csv": peenya, "hosur.csv": hosur}):
        _is_unread(clients.draft(files), ["hosur.csv"], str(list(files)))


def test_marks_hide_no_line_whatever_the_order_of_the_columns(clients: Clients) -> None:
    """Golden: in-gstr3b-2026-09 README 32. The same register with its columns in two other orders: the Document Type and the Supply
    Type before the customer's name, and all columns the other way round. The hidden text then has the types of the second line, not
    those of the first. Such a register is read by the user's decision of 2026-12-31
    (tests/scenarios/in/test_register_columns_in.py), so this case needs both. Source: rule 1."""
    marks = {(3, "Customer Name"): DITTO, (4, "Customer Name"): DITTO}
    rows = _typed(SOLD, SALES_HEADER, marks)
    for order in ([2, 6, 0, 1, 3, 4, 5, *range(7, 13)], [*range(12, -1, -1)]):
        moved = [[row[i] for i in order] for row in [SALES_HEADER, *SOLD]]
        good = clients.draft({"hosur.csv": _as_typed(moved[0], moved[1:])})
        assert (good.amounts("3.1(a)"), good.missing()) == (ALL_SOLD, NO_ITC), "the register without marks"
        raw = _as_typed(moved[0], [[row[i] for i in order] for row in rows])
        _is_unread(clients.draft({"hosur.csv": raw}), ["hosur.csv"], f"columns {order}")


# The golden purchases by supplier: Steel Traders' credit note and invoice, Machine Tools' two invoices, and the others.
BY_SUPPLIER = [BOOKS[i] for i in (4, 0, 1, 5, 2, 3, 6)]


def _marked_books(first: int, last: int) -> list[Row]:
    """Those purchases with a ditto mark for the supplier's name on two lines."""
    return _typed(BY_SUPPLIER, BOOKS_HEADER, {(line, "Supplier Name"): DITTO for line in (first, last)})


def test_ditto_marks_for_a_supplier_hide_no_purchase(clients: Clients) -> None:
    """Golden: in-gstr3b-2026-09 README 33. The golden purchase register, its lines sorted by supplier, with a ditto mark for
    the supplier's name on SS/26-27/0451 and on MT-7802. The two marks hide MT-7781 as well, so 4(A)(5) had IGST 1,400.00 in
    place of 46,400.00 and CGST = SGST -900.00 in place of 8,100.00: 63,000.00 of credit was missing, and the match asked to
    book two invoices that are booked. Now 4(A)(5) has no figure and the register is named; Table 3.1 is the golden one.
    So too when all that is hidden is the credit note SS/CN/0032, which the match asked to book, or a debit note. Without
    the marks the register gives the golden figures. Source: rule 1."""
    others = {SALES_REGISTER: in_document(SALES_REGISTER), GSTR2B: in_document(GSTR2B)}
    debit_note = _typed(_marked_books(3, 4), BOOKS_HEADER, {(3, "Document Type"): "Debit Note"})
    itc = [amount for field, amount in GOLDEN.items() if field.startswith("4(A)(5).")]
    d = clients.draft({**others, "books.csv": _as_typed(BOOKS_HEADER, BY_SUPPLIER)})
    assert (d.amounts("4(A)(5)"), d.missing()) == (itc, []), "the register without marks"
    for rows, eol in (
        (_marked_books(3, 5), "\n"),
        (_marked_books(3, 5), "\r\n"),
        (_marked_books(3, 5), "\r"),
        (_marked_books(2, 3), "\n"),
        (debit_note, "\n"),
    ):
        d = clients.draft({**others, "books.csv": _as_typed(BOOKS_HEADER, rows, eol)})
        assert (d.amounts("4(A)(5)"), d.missing()) == ([None] * 4, ["books.csv"]), (rows[0][1:3], eol)
        assert d.amounts("3.1(a)") == [GOLDEN[f"3.1(a).{column}"] for column in COLUMNS]


def test_firm_is_told_on_which_line_the_mark_is(clients: Clients) -> None:
    """Golden: in-gstr3b-2026-09 README 32 and 33. A ditto mark looks right in a spreadsheet, so the summary of the draft's task
    names the line where the cell begins: line 3 of the sales register; line 4 when the marks are on lines 4 and 5; line 3
    of the purchase register. With an address over the lines 3 to 5 and the mark for the place behind it, that is line 5: on line
    3 there is nothing wrong. Source: rule 4."""
    for first in (3, 4):
        marks = {(first, "Customer Name"): DITTO, (first + 1, "Customer Name"): DITTO}
        for eol in ("\n", "\r\n", "\r"):
            raw = _as_typed(SALES_HEADER, _typed(SOLD, SALES_HEADER, marks), eol)
            said = clients.draft({"hosur.csv": raw}).task["summary"]
            assert re.search(rf"\bline {first}\b", said), said
    places = {(3, "Place of Supply"): DITTO, (4, "Place of Supply"): DITTO}
    rows = _typed(SOLD, SALES_HEADER, {(3, "Customer Name"): f'"{ADDRESS.format(chr(10))}"', **places})
    d = clients.draft({"hosur.csv": _as_typed(SALES_HEADER, rows)})
    _is_unread(d, ["hosur.csv"], "a mark behind an address")
    assert re.search(r"\bline 5\b", d.task["summary"]), d.task["summary"]
    books = _as_typed(BOOKS_HEADER, _marked_books(3, 5))
    said = clients.draft({"books.csv": books, GSTR2B: in_document(GSTR2B)}).task["summary"]
    assert re.search(r"\bline 3\b", said), said


# -- what is read as before ---------------------------------------------------------------------------

ADDRESS = (
    "ZZZ Tungabhadra Builders, No. 12, 3rd Floor, 4th Cross, 5th Main Road,{0}"
    "HSR Layout, Sector 2, Bengaluru, 560102, Karnataka, India,{0}"
    "Invoice address: as above, PO 4711 of 02-09-2026, 03-09-2026, Credit Note department, phone 1, 2, 3"
)


def test_names_and_addresses_over_several_lines_are_read(clients: Clients) -> None:
    """Golden: in-gstr3b-2026-09 README 34. The same registers as they should be written. The customer's name with an address
    over three lines, seventeen commas, two dates and the words Invoice and Credit Note in it, whatever the line breaks in the cell and
    after the line; two numbers in one cell; a State on a line of its own; and the ditto marks, written twice, as a
    spreadsheet writes them. Every line counts: 5,10,000.00, CGST = SGST 45,900.00, and 4,500.00 of exempt goods in 3.1(c), sold to a
    customer with such an address: beside it Exempted is a cell of its own. The golden purchase register with such an address and such
    marks gives the golden 4(A)(5). This is so today. Source: rule 2."""
    exempt = f"{','.join(KABINI)},Invoice,HSR/0105,20-09-2026,29,Exempted,4500.00,0.00,0.00,0.00,0.00,4500.00".split(
        ","
    )
    for inside, eol in (("\n", "\r\n"), ("\r\n", "\n"), ("\r", "\r")):
        address = ADDRESS.format(inside)
        cells = {
            (2, "Customer Name"): address,
            (3, "Customer Name"): DITTO,
            (4, "Customer Name"): DITTO,
            (4, "Document Number"): f"HSR/0103,{inside}HSR/0103-A",
            (5, "Customer Name"): f'ZZZ Kabini, "Pipes"{inside}and more',
            (5, "Place of Supply"): f"29,{inside}Karnataka",
            (6, "Customer Name"): address,
        }
        d = clients.draft(
            {"hosur.csv": _as_it_should_be(SALES_HEADER, _typed([*SOLD, exempt], SALES_HEADER, cells), eol)}
        )
        assert figures(d.ret)["3.1(c).taxable_value"]["amount"] == "4500.00", repr((inside, eol))
        assert (d.amounts("3.1(a)"), d.missing()) == (ALL_SOLD, NO_ITC), repr((inside, eol))
        names = {(2, "Supplier Name"): address, (3, "Supplier Name"): DITTO, (5, "Supplier Name"): DITTO}
        books = _as_it_should_be(BOOKS_HEADER, _typed(BY_SUPPLIER, BOOKS_HEADER, names), eol)
        d = clients.draft({"books.csv": books, GSTR2B: in_document(GSTR2B)})
        itc = [amount for field, amount in GOLDEN.items() if field.startswith("4(A)(5).")]
        assert (d.amounts("4(A)(5)"), d.missing()) == (itc, ["document.sales_register"]), repr((inside, eol))
