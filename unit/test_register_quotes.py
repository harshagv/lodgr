"""Lines of a register that a stray quotation mark hides (ISS-0122: ``app.reconcile.gstr2b_documents.refuse_hidden_lines``, its
two callers, what the summary of a draft says of it, and README), also if its marks are far apart (ISS-0156).

The contract, with the golden figures, is tests/scenarios/in/test_register_quotes_in.py. Here: each of the eight words, in
every place where one can stand; the line that is named; and what has to be read as before.
"""

from __future__ import annotations

import csv
import io
import re
import tracemalloc
import uuid
from collections.abc import Callable, Sequence
from datetime import date
from functools import partial
from itertools import combinations, product

import pytest
from test_gstr3b import ALL, PURCHASES, SALES, amounts, draft, flagged, stored
from test_reconcile_gstr2b_itc import run
from test_sales_register_advice import WITHDRAWING, says_only

from app.config import Settings
from app.document_formats import PURCHASE_REGISTER_HEADER, SALES_REGISTER_HEADER, classify
from app.reconcile import bank_statement_in, gstr2b_documents, ledger_vs_feed_sources
from app.reconcile.gstr2b_documents import REGISTER_TYPES, UnreadableDocument, read_purchase_register
from app.reconcile.register_fit import withdrawing
from app.returns import sales_register
from app.returns.sales_register import DOCUMENT_TYPES, SUPPLY_TYPES, read_sales_register

type Table = list[list[str]]

ENDS = ("\n", "\r\n", "\r")
DITTO = '"'
TYPES = sorted(DOCUMENT_TYPES | SUPPLY_TYPES)
GSTIN = "29ZZZCS1001A1ZG"
HEADERS = {"purchase_register": PURCHASE_REGISTER_HEADER, "sales_register": SALES_REGISTER_HEADER}
READERS = {"purchase_register": read_purchase_register, "sales_register": read_sales_register}


def ordinary(register: str, rows: int = 6) -> Table:
    """A register whose line n of the file (the header is 1) has the taxable value n00.00."""
    supply = ["Taxable"] if register == "sales_register" else []
    table = [list(HEADERS[register])]
    for n in range(2, rows + 2):
        money = [f"{n}00.00", "0.00", f"{9 * n}.00", f"{9 * n}.00", "0.00", f"{118 * n}.00"]
        day = f"{(n - 1) % 28 + 1:02d}-09-2026"
        table.append([GSTIN, "ZZZ Kabini", "Invoice", f"K/{n}", day, "29", *supply, *money])
    return table


def typed(table: Table, cells: dict[tuple[int, str], str]) -> Table:
    """``table`` with other text in some cells, by line of the file and column."""
    rows = [list(row) for row in table]
    for (line, column), text in cells.items():
        rows[line - 1][rows[0].index(column)] = text
    return rows


def as_typed(table: Table, end: str = "\n") -> bytes:
    """The file of a program that puts nothing into quotation marks."""
    return "".join(",".join(row) + end for row in table).encode()


def as_it_should_be(table: Table, end: str = "\n") -> bytes:
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator=end).writerows(table)
    return out.getvalue().encode()


def turned(table: Table, places: Sequence[int]) -> Table:
    return [[row[i] for i in places] for row in table]


def refused(register: str, raw: bytes) -> str:
    """What the reader says of a register that Intake recognises all the same."""
    found = classify(raw)
    assert found is not None and found.doc_type == register
    with pytest.raises(UnreadableDocument) as caught:
        READERS[register](raw, "r")
    return str(caught.value)


def hides(said: str, line: int) -> bool:
    return said.startswith(f"line {line}: ") and "quotation mark" in said


def values(register: str, raw: bytes) -> list[str]:
    return [str(line.amounts.taxable_value) for line in READERS[register](raw, "r")]


def name_of(register: str) -> str:
    return HEADERS[register][1]


@pytest.mark.parametrize("end", ENDS, ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("register", HEADERS)
def test_two_marks_hide_no_line(register: str, end: str) -> None:
    """In each column, on lines next to each other, with lines between them, and with nothing before or after; also with the
    columns in any order that begins with another one. The one pair that hides no type: for the Document Type itself, on two
    lines next to each other of a purchase register, which has no other type. What is left in that column is none either."""
    table = ordinary(register)
    n = len(table[0])
    for column in table[0]:
        for first, last in ((3, 4), (3, 6), (2, 7), (2, 3), (6, 7)):
            marked = typed(table, {(first, column): DITTO, (last, column): DITTO})
            for k in range(n):
                said = refused(register, as_typed(turned(marked, [*range(k, n), *range(k)]), end))
                if (register, column, last - first) == ("purchase_register", "Document Type", 1):
                    assert said.startswith(f"line {first}: Document Type is not "), (column, first, last, k)
                else:
                    assert hides(said, first), (column, first, last, k)


@pytest.mark.parametrize("register", HEADERS)
@pytest.mark.parametrize("word", TYPES)
def test_each_type_by_itself_tells_of_a_hidden_line(register: str, word: str) -> None:
    """At the start of the cell, at its end and between, beside a comma or a line break, and with spaces around it. A line
    of a purchase register has no supply type, but the rule is one for both."""
    table = ordinary(register)
    for end in ENDS:
        for text in (
            f"{word},1{end}2",
            f"1{end}2,{word}",
            f"1,{word},2{end}3",
            f"1{end}{word}{end}2",
            f"1{end}{word}",
            f"{word}{end}1",
            f'",{word},1{end}2,"',
            f"1, \t{word}  ,2{end}3",
            f"1{end}2,\u00a0{word}\u00a0",  # the spaces that the readers take off a type as well
        ):
            raw = as_it_should_be(typed(table, {(3, name_of(register)): text}), end)
            assert hides(refused(register, raw), 3), repr(text)
        # Or in another cell of a line that has a line break, whichever comes first, if it is not all of that cell.
        for text in (f"1,{word}", f"{word},1", f"1, {word} ,2"):
            for cells, line in (
                ({(3, name_of(register)): text, (3, "Total"): f"2{end}3"}, 3),
                ({(3, name_of(register)): f"2{end}3", (3, "Total"): text}, 4),
            ):
                assert hides(refused(register, as_it_should_be(typed(table, cells), end)), line), cells


@pytest.mark.parametrize("register", HEADERS)
def test_no_four_marks_in_two_lines_hide_one(register: str) -> None:
    """Every way to put ditto marks into four cells of two lines next to each other. The line break and the type can be in two
    cells: with marks for the GSTIN, CGST and SGST of one line and for the name on the next, the GSTIN's has the type."""
    table = ordinary(register, rows=3)
    for marks in combinations(product((3, 4), table[0]), 4):
        with pytest.raises(UnreadableDocument):
            READERS[register](as_typed(typed(table, dict.fromkeys(marks, DITTO))), "r")
    gstin = table[0][0]
    for end in ENDS:
        for two in (("CGST", "SGST"), ("Cess", "Total")):
            marks = ((3, gstin), (3, two[0]), (3, two[1]), (4, name_of(register)))
            assert hides(refused(register, as_typed(typed(table, dict.fromkeys(marks, DITTO)), end)), 3)


@pytest.mark.parametrize("register", HEADERS)
def test_what_is_no_hidden_line_is_read_as_before(register: str) -> None:
    """A word inside a longer text, or in other letters, as no line could have it. Marks that are written twice. An address
    with every kind of line break, in a file with every kind of line end."""
    table = ordinary(register)
    texts = [
        text
        for word in TYPES
        for text in (
            f"ZZZ Kabini,\nno. 12,{word} address,\nPeenya",
            f"ZZZ Kabini,\nTax {word},\n{word}: as above,\n{word}.\n({word})",
            f"ZZZ {word}\nZZZ{word}\n{word}s",
            f'ZZZ Kabini,\n"{word}",\n{word.lower()},{word.upper()}',
            f"ZZZ Kabini, \u2028{word}\u2028 Peenya\x0b{word}\x85",  # these end no line of a CSV file
        )
    ]
    texts += [
        "",
        "\n",
        "\r\n\r\n,,\r",
        DITTO,
        '""\n"',
        "ZZZ Kabini,\n02-09-2026, 03-09-2026,\n1,000.00, 90.00, 29",
    ]
    expected = values(register, as_it_should_be(table))
    assert expected == ["200.00", "300.00", "400.00", "500.00", "600.00", "700.00"]
    for text in texts:
        for end in ENDS:
            cells = {(line, name_of(register)): text.replace("\n", end) for line in (2, 4, 7)}
            cells[4, "Place of Supply"] = f"29,{end}Karnataka"
            assert values(register, as_it_should_be(typed(table, cells), end)) == expected, repr(text)


@pytest.mark.parametrize("register", HEADERS)
def test_a_cell_that_is_nothing_but_a_type_hides_no_line(register: str) -> None:
    """In the column of the types, also with a line break or spaces around the word, and in any other one, beside an address
    over several lines. Nor does a word between the commas of a cell, if no cell of its line has a line break."""
    table, name = ordinary(register), name_of(register)
    expected = values(register, as_it_should_be(table))
    for end in ENDS:
        address = {(3, name): f"ZZZ Kabini,{end}12, 4th Cross,{end}Peenya"}
        for kind in table[0][2:3] + table[0][6:7] * (register == "sales_register"):
            word = table[1][table[0].index(kind)]
            for text in (f"{word}{end}", f"{end} {word}", f" {word} {end}{end}"):
                for cells in ({(3, kind): text}, {(3, kind): text} | address):
                    assert values(register, as_it_should_be(typed(table, cells), end)) == expected, cells
        for word in TYPES:
            for cells in (
                address | {(3, "Place of Supply"): word, (3, "Total"): f" {word}{end}"},
                {(3, name): f"ZZZ Kabini, {word}, Peenya", (3, "Total"): f"{word},1"},
            ):
                assert values(register, as_it_should_be(typed(table, cells), end)) == expected, cells


@pytest.mark.parametrize("end", ENDS, ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("register", HEADERS)
def test_the_line_is_the_one_on_which_the_cell_begins(register: str, end: str) -> None:
    """Not the one on which its row begins: here the marks are in a file whose other cells are as they should be. An address
    over three lines stands before them in the row, or in a row before it, or after them, and an empty line before all. Or
    the address ends with its line breaks."""
    address, ended = f'"ZZZ Kabini,{end}12, 4th Cross,{end}Peenya"', f'"ZZZ Kabini{end}{end}"'
    name = name_of(register)
    marks = {(3, "Place of Supply"): DITTO, (4, "Place of Supply"): DITTO}
    table = ordinary(register)
    for cells, line in (
        ({}, 3),
        ({(3, name): address}, 5),
        ({(3, name): ended}, 5),
        ({(2, name): address}, 5),
        ({(2, name): address, (3, name): address}, 7),
        ({(4, "Total"): address, (5, name): address}, 3),
    ):
        raw = as_typed(typed(table, marks | cells), end)
        assert hides(refused(register, raw), line), (cells, line)
        header, rest = raw.split(end.encode(), 1)
        assert hides(refused(register, header + 2 * end.encode() + rest), line + 1), (cells, line)
    # The address after the marks, in the order of the file.
    last = [*range(2, len(table[0])), 0, 1]
    raw = as_typed(turned(typed(table, marks | {(4, name): address}), last), end)
    assert hides(refused(register, raw), 3)


@pytest.mark.parametrize("register", HEADERS)
def test_of_several_the_first_is_named(register: str) -> None:
    table, name = ordinary(register, rows=10), name_of(register)
    two_in_a_row = {(4, name): DITTO, (5, name): DITTO, (5, "Total"): DITTO, (6, "Total"): DITTO}
    two_rows = {(5, name): DITTO, (6, name): DITTO, (8, name): DITTO, (9, name): DITTO}
    assert hides(refused(register, as_typed(typed(table, two_in_a_row))), 4)
    assert hides(refused(register, as_typed(typed(table, two_rows))), 5)


@pytest.mark.parametrize("register", HEADERS)
def test_what_is_said_quotes_nothing_of_the_file(register: str) -> None:
    marks = {(3, name_of(register)): DITTO, (4, name_of(register)): DITTO}
    table = typed(ordinary(register), marks)
    said = refused(register, as_typed(table))
    assert not [cell for row in table for cell in row if len(cell) > 2 and cell in said], said


def test_only_rows_on_several_lines_are_looked_through(monkeypatch: pytest.MonkeyPatch) -> None:
    """A register without a line break in a cell takes as long as before, however long it is."""
    asked: list[int] = []
    check = gstr2b_documents.refuse_hidden_lines

    def counted(row: list[str], line: int) -> None:
        asked.append(line)
        check(row, line)

    for module in (gstr2b_documents, sales_register):
        monkeypatch.setattr(module, "refuse_hidden_lines", counted)
    for register, read in READERS.items():
        table = ordinary(register)
        read(as_it_should_be(typed(table, {(3, name_of(register)): "ZZZ Kabini, Peenya"})), "r")
        assert asked == []
        read(as_it_should_be(typed(table, {(3, name_of(register)): "ZZZ Kabini,\nPeenya"})), "r")
        assert asked == [3]
        asked.clear()


def test_the_types_of_a_line_are_those_of_the_registers() -> None:
    """Whoever adds a type to a register adds it here too: a hidden line may have no other."""
    assert set(REGISTER_TYPES) == DOCUMENT_TYPES
    assert gstr2b_documents._TYPES_OF_A_LINE == DOCUMENT_TYPES | SUPPLY_TYPES


# -- Marks that are far apart (ISS-0156) -------------------------------------------------------------

LONGEST = 131_072  # characters: ``csv`` stops at a longer cell. That is about 1,300 lines of a register.
FAR = 1_903  # the line of the second mark, if the first is on line 3


def far_marks(
    register: str, column: str, cells: dict[tuple[int, str], str] | None = None, end: str = "\n"
) -> bytes:
    """Two marks in this column, and nothing else in quotation marks between them."""
    marks = {(3, column): DITTO, (FAR, column): DITTO}
    raw = as_typed(typed(ordinary(register, rows=2_000), marks | (cells or {})), end)
    assert len(raw.split(b'"')[-2]) > LONGEST
    return raw


@pytest.mark.parametrize("end", ENDS, ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("register", HEADERS)
def test_marks_that_are_far_apart_leave_the_file_a_register(register: str, end: str) -> None:
    """In each column."""
    assert len(values(register, as_typed(ordinary(register, rows=2_000), end))) == 2_000
    for column in HEADERS[register]:
        assert hides(refused(register, far_marks(register, column, end=end)), 3), column


@pytest.mark.parametrize("register", HEADERS)
def test_the_same_is_said_of_marks_that_are_just_near_enough(register: str) -> None:
    """The longest cell that ``csv`` reads, one character less and one more."""
    table, name, said = ordinary(register, rows=1_100), name_of(register), set()
    marks = {(3, name): DITTO, (1_003, name): DITTO}
    between = len(as_typed(typed(table, marks)).split(b'"')[1])
    for length in (LONGEST - 1, LONGEST, LONGEST + 1, LONGEST + 2):
        raw = as_typed(typed(table, marks | {(1_002, name): "ZZZ Kabini" + "x" * (length - between)}))
        assert len(raw.split(b'"')[1]) == length
        said.add(refused(register, raw))
    assert len(said) == 1 and hides(said.pop(), 3)


@pytest.mark.parametrize("end", ENDS, ids=["lf", "crlf", "cr"])
@pytest.mark.parametrize("register", HEADERS)
def test_of_marks_far_apart_too_the_line_is_that_of_the_cell(register: str, end: str) -> None:
    """An address over three lines stands before them in the row, or in a row before it, and an empty line before all. Or one
    over 9,000 lines."""
    address, name = f'"ZZZ Kabini,{end}12, 4th Cross,{end}Peenya"', name_of(register)
    for cells, line in (
        ({(3, name): address}, 5),
        ({(3, name): '"' + f"Peenya,{end}" * 9_000 + '"'}, 9_003),
        ({(2, name): address}, 5),
        ({(2, name): address, (3, name): address}, 7),
    ):
        raw = far_marks(register, "Place of Supply", cells, end)
        assert hides(refused(register, raw), line), (cells, line)
        header, rest = raw.split(end.encode(), 1)
        assert hides(refused(register, header + 2 * end.encode() + rest), line + 1), (cells, line)


@pytest.mark.parametrize("register", HEADERS)
def test_what_comes_behind_such_a_cell_is_not_looked_at(register: str) -> None:
    """One mark far from the end of the file that nobody closes; the second mark in another column; a line with a cell less. Near
    marks leave no register in any of these, and then only a red flag names the file. That is as it was."""
    table, name = ordinary(register, rows=2_000), name_of(register)
    for first, is_register in ((3, True), (1_990, False)):
        for marks in ({(first, name): DITTO}, {(first, name): DITTO, (1_995, "Total"): DITTO}):
            raw = as_typed(typed(table, marks))
            if is_register:
                assert hides(refused(register, raw), first)
            else:
                assert classify(raw) is None
    cut = far_marks(register, name).removesuffix(b"\n").rpartition(b",")[0]
    assert hides(refused(register, cut), 3)
    assert classify(as_typed(table).removesuffix(b"\n").rpartition(b",")[0]) is None


@pytest.mark.parametrize("register", HEADERS)
def test_a_cell_that_is_long_without_a_hidden_line(register: str) -> None:
    """As long as ``csv`` reads it is read. A longer one is a fault of the register, on the line on which its row begins."""
    table, name = ordinary(register), name_of(register)
    lines = "ZZZ Kabini,\n" * 20_000
    for text in ("x" * LONGEST, lines[:LONGEST]):
        raw = as_it_should_be(typed(table, {(3, name): text}))
        assert values(register, raw) == values(register, as_it_should_be(table))
    for cells in (
        {(3, name): "x" * (LONGEST + 1)},
        {(3, name): lines},
        {(3, name): "ZZZ Kabini,\nPeenya", (3, "Total"): "1" * (LONGEST + 1)},
        {(3, name): "ZZZ Kabini, Invoice, Peenya", (3, "Total"): "1" * (LONGEST + 1)},  # all on one line
    ):
        said = refused(register, as_it_should_be(typed(table, cells)))
        assert said == "line 3: a cell of the row that begins there is longer than Lodgr reads"


def peak(what: Callable[[], object]) -> int:
    """The most memory that it takes at a time."""
    tracemalloc.start()
    try:
        what()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("register", HEADERS)
def test_of_the_row_with_such_a_cell_only_the_beginning_is_read_again(register: str) -> None:
    """Somebody can put millions of cells before it. Read again as a whole it takes 1.8 times the memory that Intake needs."""
    row = '"1\n2",' + "xy," * 300_000 + '"' + "x\n" * LONGEST + '"\n'
    raw = as_typed([list(HEADERS[register])]) + row.encode()
    assert peak(lambda: refused(register, raw)) < 1.4 * peak(lambda: classify(raw))


@pytest.mark.parametrize(
    ("header", "read"),
    [
        (bank_statement_in.INDIA_HEADER, bank_statement_in.parse_statement),
        (ledger_vs_feed_sources.AU_BANK_HEADER, partial(ledger_vs_feed_sources.parse_statement, "s")),
    ],
    ids=["india", "australia"],
)
def test_a_bank_statement_with_marks_far_apart_stays_unknown(
    header: tuple[str, ...], read: Callable[[bytes], list[object]]
) -> None:
    """The lines between the marks would be missing without a word (ISS-0146). Its reader refuses it as well, as before."""
    line = ["03/09/2026", "ZZZ Kabini", *["4711", "03/09/2026"] * (len(header) == 7), "", "1.00", "1.00"]
    table = [list(header), *(list(line) for _ in range(5_000))]
    found = classify(as_typed(table))
    assert found is not None and found.doc_type == "bank_statement"
    assert len(read(as_typed(table))) == 5_000
    marked = as_typed(typed(table, {(3, header[1]): DITTO, (4_900, header[1]): DITTO}))
    assert classify(marked) is None
    with pytest.raises(ValueError):
        read(marked)


@pytest.mark.parametrize("register", HEADERS)
def test_a_file_that_is_no_register_stays_unknown(register: str) -> None:
    """A register that has a line with a cell less before the marks, one with a header that is too long, and one that is not in
    UTF-8; and another table."""
    raw = far_marks(register, name_of(register))
    for broken in (
        raw.replace(b"ZZZ Kabini,", b"", 1),
        raw.replace(b"GSTIN,", b"GSTIN" + b" " * LONGEST + b",", 1),
        raw.replace(b"Kabini", "Kabini é".encode("latin-1")),
        raw.replace(b"Document Type,", b"Kind,", 1),
    ):
        assert broken != raw and classify(broken) is None
        with pytest.raises(UnreadableDocument):
            READERS[register](broken, "r")


# -- What a draft says of it ------------------------------------------------------------------------

TABLE = {"sales_register": "3.1(a)", "purchase_register": "4(A)(5)"}
GOOD = {
    "sales_register": SALES,
    "purchase_register": PURCHASES,
}  # their tables have figures, with the rest of ALL


def spoilt(register: str, cells: dict[tuple[int, str], str]) -> bytes:
    return as_typed(typed(list(csv.reader(io.StringIO(GOOD[register].decode()))), cells))


def ditto_marks(register: str) -> bytes:
    """For the names on lines 3 and 4."""
    return spoilt(register, {(3, name_of(register)): DITTO, (4, name_of(register)): DITTO})


def drafted(
    settings: Settings, register: str, *files: bytes
) -> tuple[str, tuple[str, ...], list[str | None]]:
    """A draft with these files as the client's registers of one kind, called 0, 1 and so on, and the other documents of ALL:
    the remark of its summary, what is missing, and the amounts of the register's table. The other table has its own."""
    registers = [stored(str(i), register, raw) for i, raw in enumerate(files)]
    result, figures = draft(settings, [*registers, *(doc for doc in ALL if doc[0].doc_type != register)])
    for other in TABLE.keys() - {register}:
        assert None not in amounts(figures, TABLE[other])
    return result.remark, result.missing, amounts(figures, TABLE[register])


@pytest.mark.parametrize("register", HEADERS)
def test_the_summary_of_a_draft_names_the_line(settings: Settings, register: str) -> None:
    """Whatever the register cannot be read for, alone and beside one that can be read, whichever came first."""
    good = GOOD[register]
    wrong_date = spoilt(register, {(4, "Document Date"): "31-09-2026"})
    for raw, says in (
        (ditto_marks(register), "line 3: a cell that begins there "),
        (far_marks(register, name_of(register)), "line 3: a cell that begins there "),
        (wrong_date, "line 4: the date is not "),
    ):
        for files in ([raw], [raw, good], [good, raw]):
            said, missing, found = drafted(settings, register, *files)
            name = files.index(raw)
            assert (missing, set(found)) == ((f"document:{name}",), {None})
            assert (
                f" as 1 file(s) could not be read: {register.replace('_', ' ')} document {name} ({says}"
                in said
            )
            assert said.count("could not be read") == said.count(" document ") == 1


def test_every_file_that_could_not_be_read_is_named_with_its_line(settings: Settings) -> None:
    """Of both tables, though ``missing`` has only the first for each: whoever corrects one file should not have to draft again
    to hear of the next. And nothing is said of withdrawing but what every such text says."""
    marks = {register: ditto_marks(register) for register in HEADERS}
    files = [
        stored("s", "sales_register", marks["sales_register"]),
        stored("p", "purchase_register", spoilt("purchase_register", {(2, "IGST"): "1,8"})),
        stored("s2", "sales_register", SALES),
        stored("p2", "purchase_register", marks["purchase_register"]),
        stored("s3", "sales_register", spoilt("sales_register", {(5, "Document Date"): "5-9"})),
        stored("g", "gstr2b", b"{}"),
    ]
    result, figures = draft(settings, files)
    assert result.missing == ("document:s", "document:p")
    assert {figure.amount for figure in figures.values()} == {None}
    of_sales, of_purchases = re.split(r" (?=Table 4)", result.remark)
    hidden = r"\(line 3: a cell that begins there [^()]*\)"
    assert re.match(
        rf" Table 3\.1 has no figure, as 2 file\(s\) could not be read: sales register document s {hidden}; "
        r"sales register document s3 \(line 5: the date is not [^()]*\)\. A person needs to look at each one\. ",
        of_sales,
    )
    assert re.match(
        r"Table 4\(A\)\(5\) has no figure, as 3 file\(s\) could not be read: purchase register document p "
        rf"\(line 2: wrong number of columns\); purchase register document p2 {hidden}; "
        r"GSTR-2B document g \(/data: no MMYYYY [^()]*\)\. A person needs to look at each one\. ",
        of_purchases,
    )
    says_only(of_sales, [WITHDRAWING])
    assert (
        of_purchases.count(withdrawing("purchase")) == 1 and "GSTR-2B that is the wrong file" in of_purchases
    )


def test_a_gstr2b_is_named_also_if_the_registers_do_not_fit(settings: Settings) -> None:
    """Then the match does not come to it."""
    other = PURCHASES.replace(b"1000.00", b"1001.00", 1)
    files = [*ALL[:2], stored("q", "purchase_register", other), stored("g", "gstr2b", b"{}")]
    result, _ = draft(settings, files)
    assert result.missing == ("document:p", "document:q")
    assert " as 1 file(s) could not be read: GSTR-2B document g (/data: " in result.remark
    assert " purchase register" not in result.remark and "withdraw a register" not in result.remark


def test_every_upload_of_a_file_that_cannot_be_read_is_named(settings: Settings) -> None:
    """A file that is there twice has to be withdrawn twice."""
    files = [
        stored(f"{register[0]}{n}", register, ditto_marks(register)) for n in (1, 2) for register in HEADERS
    ]
    result, _ = draft(settings, files)
    assert result.unread == ("s1", "s2", "p1", "p2")
    assert re.findall(r" document (\w+) \(line 3: ", result.remark) == ["s1", "s2", "p1", "p2"]


def test_a_match_names_the_line_of_the_first(settings: Settings) -> None:
    files = [
        stored("p", "purchase_register", ditto_marks("purchase_register")),
        stored("p2", "purchase_register", spoilt("purchase_register", {(4, "Document Date"): "5-9"})),
        ALL[2],
    ]
    for register, says in ((files[0], "line 3: a cell that begins "), (files[1], "line 4: the date is not ")):
        result = run(settings, [register, *(doc for doc in files if doc is not register)])
        assert result.missing == [f"document:{register[0].id}"]
        assert f" document {register[0].id} could not be read ({says}" in result.summary
        assert result.summary.count(" could not be read") == 1


@pytest.mark.parametrize("month", [9, 3], ids=["september", "march, for which there is no rule"])
@pytest.mark.parametrize("register", HEADERS)
def test_beside_a_register_with_a_wrong_total(settings: Settings, register: str, month: int) -> None:
    """Each is told of in its own way, also if no row asks for them: what cannot be read has no Total to look at, and the line
    with the wrong one is in a file that can be read. The marks hide no line from either."""
    wrong = {(2, "Total"): "70900.00"}
    marks = {(line, name_of(register)): DITTO for line in (3, 4)}
    files = [
        stored(name, register, spoilt(register, cells).replace(b"-09-2026", b"-%02d-2026" % month))
        for name, cells in (("marks", marks | wrong), ("total", wrong))
    ]
    others = [doc for doc in ALL if doc[0].doc_type != register]
    result, figures = draft(
        settings, [*files, *others], date(2026, month, 1), date(2026, month, 30 if month == 9 else 31)
    )
    table = TABLE[register]
    first = next(name for name in figures if name.startswith(table))
    assert set(amounts(figures, table)) == {None}
    assert result.unread == ("marks",) and ("document:marks" in result.missing) == (month == 9)
    assert flagged(figures, "total_is_not_the_sum") == {first: ["total@line:2"]}
    assert result.remark.count(" document ") == 1
    assert f" {register.replace('_', ' ')} document marks (line 3: a cell that begins there " in result.remark


@pytest.mark.parametrize("count", [5, 6, 200])
def test_of_many_files_five_are_named_for_a_table(settings: Settings, count: int) -> None:
    """The summary of a task has room for 4,000 characters, and a result with more fails its task."""
    ids = [str(uuid.UUID(int=n)) for n in range(2 * count)]
    files = [
        stored(name, register, ditto_marks(register) + b"\n" * n)
        for n, (name, register) in enumerate(zip(ids, count * [*HEADERS], strict=True))
    ]
    result, _ = draft(settings, files)
    assert set(result.unread) == set(ids) and len(result.unread) == 2 * count
    assert [name for name in ids if name in result.remark] == ids[:10]
    assert result.remark.count(f" as {count} file(s) could not be read: ") == 2
    more = f"; {count - 5} more, which the red flag of the return names."
    assert result.remark.count(more) == (2 if count > 5 else 0)
    assert len(result.remark) < 3_500


@pytest.mark.parametrize("register", HEADERS)
def test_a_firm_that_does_what_readme_says_has_its_figures_back(settings: Settings, register: str) -> None:
    """The names in place of the marks, the file uploaded again, and then the old one withdrawn. Until then there is none."""
    _, missing, found = drafted(settings, register, GOOD[register])
    assert (missing, None in found) == ((), False)
    assert set(drafted(settings, register, ditto_marks(register), GOOD[register])[2]) == {None}
