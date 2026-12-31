"""A register whose columns stand in another order (ISS-0113: ``app.document_formats.cells_in_order``, and README).

The contract is tests/m2_support.py item 4, the golden figures are in tests/scenarios/in/test_register_columns_in.py. There
CGST and SGST are the same in every line. Here no two cells of a line are, so that one taken for another shows. And what
Intake recognises, the register's reader reads; what it does not, no reader does.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator, Sequence
from itertools import combinations
from pathlib import Path

import pytest
from test_gstr3b import ALL, PURCHASES, SALES, draft, stored

from app.config import Settings
from app.document_formats import (
    BANK_CSV_HEADERS,
    PURCHASE_REGISTER_HEADER,
    SALES_REGISTER_HEADER,
    classify,
)
from app.reconcile.gstr2b_documents import REGISTER_TYPES, UnreadableDocument, read_purchase_register
from app.returns.sales_register import SUPPLY_TYPES, read_sales_register

type Table = list[list[str]]

A, B = "29ZZZCS1001A1ZG", "27ZZZCM2002B1ZL"
AMOUNTS = (
    ["1000.01", "10.02", "20.03", "30.04", "40.05", "1100.15"],
    ["2000.06", "50.07", "60.08", "70.09", "80.10", "2260.40"],
)
# The first line of each has a line break in a name, so it is lines 2 and 3 of the file, and the second is line 4.
REGISTERS: dict[str, Table] = {
    "purchase_register": [
        list(PURCHASE_REGISTER_HEADER),
        [A, 'ZZZ Steel, "Unit 2"\nPeenya', "Invoice", "SS/1", "05-09-2026", "29", *AMOUNTS[0]],
        [B, "ZZZ Tools", "Credit Note", "MT-1", "08-09-2026", "27", *AMOUNTS[1]],
    ],
    "sales_register": [
        list(SALES_REGISTER_HEADER),
        [A, 'ZZZ Builders, "Unit 2"\nPeenya', "Invoice", "S/1", "05-09-2026", "29", "Taxable", *AMOUNTS[0]],
        [B, "ZZZ Tools", "Debit Note", "S/2", "08-09-2026", "27", "Zero Rated", *AMOUNTS[1]],
    ],
}
READERS = {"purchase_register": read_purchase_register, "sales_register": read_sales_register}


def written(table: Table, end: str = "\n", quoting: int = csv.QUOTE_MINIMAL) -> bytes:
    out = io.StringIO()
    csv.writer(out, lineterminator=end, quoting=quoting).writerows(table)  # type: ignore[arg-type]
    return out.getvalue().encode()


def moved(table: Table, places: Sequence[int]) -> Table:
    return [[row[i] for i in places] for row in table]


def moved_on(table: Table, by: int = 5) -> Table:
    n = len(table[0])
    return moved(table, [*range(by, n), *range(by)])


def recognised(raw: bytes) -> str | None:
    found = classify(raw)
    return found.doc_type if found else None


def orders(n: int) -> Iterator[list[int]]:
    """All columns moved on by 1 to n - 1 places, and every two exchanged. Whoever puts the cells back the wrong way round
    gets the second kind right all the same, but not the first."""
    for k in range(1, n):
        yield [*range(k, n), *range(k)]
    for i, j in combinations(range(n), 2):
        places = list(range(n))
        places[i], places[j] = j, i
        yield places


@pytest.mark.parametrize("register", REGISTERS)
def test_a_register_is_read_alike_in_any_order(register: str) -> None:
    table = REGISTERS[register]
    ordinary = READERS[register](written(table), "r")
    assert [[str(x) for x in vars(line.amounts).values()] for line in ordinary] == [a[:5] for a in AMOUNTS]
    assert [line.locator for line in ordinary] == ["line:2", "line:4"]
    for places in orders(len(table[0])):
        raw = written(moved(table, places))
        assert recognised(raw) == register, places
        assert READERS[register](raw, "r") == ordinary, places


@pytest.mark.parametrize("register", REGISTERS)
def test_how_the_names_are_written_does_not_matter(register: str) -> None:
    """Upper and lower case, spaces around a name, quotation marks, the line ends, and a byte order mark at the start."""
    table = REGISTERS[register]
    ordinary = READERS[register](written(table), "r")
    for header, *rows in (table, moved_on(table)):
        files = [
            written([[name.lower() for name in header], *rows]),
            written([[name.upper() for name in header], *rows]),
            written([[f"  {name}\u00a0" for name in header], *rows]),
            b"\xef\xbb\xbf" + written([header, *rows], "\r\n", csv.QUOTE_ALL),
        ]
        for raw in files:
            assert recognised(raw) == register, raw[:200]
            assert READERS[register](raw, "r") == ordinary, raw[:200]


OTHER_NAMES = {
    "Taxable Amount": "Taxable Value",
    "TaxableValue": "Taxable Value",
    "Taxable  Value": "Taxable Value",
    "\ufeffIGST": "IGST",  # a byte order mark that is not at the start of the file
    "ıGST": "IGST",  # its capital is I
    "Ceß": "Cess",  # its capitals are CESS
    "": "Cess",
}


def spoilt(register: str) -> Iterator[tuple[str, Table]]:
    """The register in every way in which it is none, and what is wrong with it."""
    table = REGISTERS[register]
    header, *rows = table
    n = len(header)
    for i, name in enumerate(header):
        yield f"no {name}", moved(table, [k for k in range(n) if k != i])
        yield f"{name} twice", moved(table, [*range(n), i])
        yield f"{name} twice, and one missing", [[*header[:i], header[i - 1], *header[i + 1 :]], *rows]
    for name in ("Cancelled", "Reverse Charge", ""):
        for i in (0, 7, n):
            yield f"{name!r} more", [[*row[:i], name if row is header else "", *row[i:]] for row in table]
    for other, name in OTHER_NAMES.items():
        yield f"{other!r} for {name}", [[other if cell == name else cell for cell in header], *rows]
    others = sorted({*PURCHASE_REGISTER_HEADER, *SALES_REGISTER_HEADER} - {*header})
    yield "the columns of both", [[*header, *others], *([*row, *[""] * len(others)] for row in rows)]
    yield "no header", rows
    yield "a blank line first", [[], *table]


@pytest.mark.parametrize("register", REGISTERS)
def test_without_exactly_its_columns_a_file_is_no_register(register: str) -> None:
    """Neither recognised nor read, as either register, whatever the order of the columns that are there."""
    for what, table in spoilt(register):
        for raw in (written(table), written(moved_on(table) if table[0] else table)):
            assert classify(raw) is None, what
            for reader in READERS.values():
                with pytest.raises(UnreadableDocument, match=r"^line 1: not the "):
                    reader(raw, "r")


@pytest.mark.parametrize("register", REGISTERS)
def test_a_line_with_another_number_of_cells_is_not_read(register: str) -> None:
    header, first, last = moved_on(REGISTERS[register])
    for wrong in (last[:-1], [*last, ""]):
        raw = written([header, first, wrong])
        assert classify(raw) is None
        with pytest.raises(UnreadableDocument, match=r"^line 4: wrong number of columns$"):
            READERS[register](raw, "r")


@pytest.mark.parametrize("layout", BANK_CSV_HEADERS)
def test_a_bank_statement_is_recognised_only_as_its_layout_stands(layout: tuple[str, ...]) -> None:
    line = ["01/07/2026", *(str(i) for i in range(1, len(layout)))]
    assert recognised(written([list(layout), line])) == "bank_statement"
    assert classify(written(moved_on([list(layout), line], by=1))) is None
    assert classify(written([[name.lower() for name in layout], line])) is None


def _moved_file(raw: bytes) -> bytes:
    return written(moved_on(list(csv.reader(io.StringIO(raw.decode())))))


def test_a_draft_is_the_same_whatever_the_order_of_the_columns(settings: Settings) -> None:
    books = [
        stored("s", "sales_register", _moved_file(SALES)),
        stored("p", "purchase_register", _moved_file(PURCHASES)),
    ]
    assert draft(settings, [*books, ALL[2]]) == draft(settings, ALL)


def test_a_register_stored_as_unknown_is_not_looked_at_again(settings: Settings) -> None:
    """An older Lodgr stored it so, because of its columns. A draft from the same uploads therefore says what it said before,
    and no number in ``app.computations.REVISIONS`` is raised for this."""
    books = [stored("s", "unknown", _moved_file(SALES)), stored("p", "unknown", _moved_file(PURCHASES))]
    result, figures = draft(settings, [*books, ALL[2]])
    assert result.missing == ("document.sales_register", "document.purchase_register")
    assert {figure.amount for figure in figures.values()} == {None}


def test_the_readme_says_what_a_register_looks_like() -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    section = readme.split("**What a purchase or sales register has to look like (India).**")[1]
    table, says = section.split("\n\n")[1:3]
    named = [row.split("`")[1] for row in table.splitlines()[2:]]
    assert [recognised(columns.encode()) for columns in named] == list(REGISTERS)
    assert [value for value in (*REGISTER_TYPES, *SUPPLY_TYPES) if f"`{value}`" not in says] == []
