"""Totals of a register that are not the sum of their line (ISS-0142: app.reconcile.register_totals), and which of them a
GSTR-3B tells of. The contract is tests/scenarios/in/test_register_totals_in.py; this is what is behind it: every rule in both
readers, registers as accounting programs write them, and that no file is read for it a second time."""

from __future__ import annotations

import dataclasses
import re
from collections import Counter
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from test_gstr3b import ALL, BAD_BOOKS, BAD_SALES, Stub, draft, locators, statement, stored

from app.config import ROOT, Settings
from app.document_formats import PURCHASE_REGISTER_HEADER, SALES_REGISTER_HEADER
from app.reconcile.gstr2b_documents import UnreadableDocument, read_purchase_register
from app.returns.computation import FormDraft
from app.returns.content import DocumentLine, FlagCode
from app.returns.red_flags import total_is_not_the_sum
from app.returns.sales_register import read_sales_register

A, B = "29ZZZCS1001A1ZG", "27ZZZCM2002B1ZL"
SALES, BOOKS = "sales_register", "purchase_register"
READERS = {SALES: read_sales_register, BOOKS: read_purchase_register}
both = pytest.mark.parametrize("kind", [SALES, BOOKS])
LINE = ("60000.00", "0.00", "5400.00", "5400.00", "0.00")  # 70800.00 in all
LAST = ("10000.00", "0.00", "900.00", "900.00", "0.00", "11800.00")

type Row = tuple[str, ...]


def row(
    total: str,
    amounts: Row = LINE,
    number: str = "A/1",
    type_: str = "Invoice",
    party: str = A,
    when: str = "05-09-2026",
) -> Row:
    return (party, "ZZZ Trading", type_, number, when, "29", *amounts, total)


def cells(kind: str, rows: Sequence[Row]) -> list[list[str]]:
    """The register with its header: a line of sales has its Supply Type as well."""
    header = SALES_REGISTER_HEADER if kind == SALES else PURCHASE_REGISTER_HEADER
    return [list(header), *([*r[:6], *(["Taxable"] if kind == SALES else []), *r[6:]] for r in rows)]


def register(kind: str, *rows: Row, end: str = "\n", last: str = "\n", quote: str = "") -> bytes:
    lines = (",".join(f"{quote}{cell}{quote}" for cell in line) for line in cells(kind, rows))
    return (end.join(lines) + last).encode()


def off(kind: str, raw: bytes) -> list[int]:
    """The lines of the file whose Total is off."""
    return [int(line.locator.removeprefix("line:")) for line in READERS[kind](raw, "r") if line.total_off]


# -- which Totals are off --------------------------------------------------------------------------

LAST_ROW = row(LAST[5], LAST[:5], "A/9", when="30-09-2026")


@both
@pytest.mark.parametrize(
    "total",
    ["70800.00", "70801.00", "70799.00", "70800.37", "70801", "70800.5", "70800.", "070800.00", "70800.000", " 70800.00 ", ""],
)  # fmt: skip
def test_a_total_up_to_a_rupee_away_says_nothing_however_it_is_written(kind: str, total: str) -> None:
    assert off(kind, register(kind, row(total), LAST_ROW)) == []


@both
@pytest.mark.parametrize(
    "total",
    ["70801.01", "70798.99", "70802", "7080", "7", "0.00", "708000.00", "-70800.00", "as agreed", '"70,800.00"', "7.08E+04", "NaN", "70800.00 Dr", "७०८००.००", "-"],
)  # fmt: skip
def test_any_other_total_is_off(kind: str, total: str) -> None:
    assert off(kind, register(kind, row(total), LAST_ROW)) == [2]


@both
def test_a_minus_counts_on_everything_but_a_credit_note(kind: str) -> None:
    types = ("Credit Note", "Invoice", "Debit Note", " Credit Note ")
    rows = [row("-70800.00", type_=t, number=f"N/{n}") for n, t in enumerate(types)]
    assert off(kind, register(kind, *rows, row("-70802.00", type_="Credit Note"), LAST_ROW)) == [3, 4, 6]


@both
def test_the_total_of_the_document_on_any_of_its_lines_is_right(kind: str) -> None:
    """70,800.00 and 11,800.00 are one invoice of 82,600.00, wherever its lines are and however they write the number. Its
    lines may say that, or each what it has itself. Another type, party or number is another document."""
    other = row("23600.00", ("20000.00", "0.00", "1800.00", "1800.00", "0.00"), "A/2")
    for first, second in (("82600.00", "82600.00"), ("82601.00", "11800.00"), ("", "82600.00")):
        rows = [row(first), other, row(second, LAST[:5], " a/1 "), LAST_ROW]
        assert off(kind, register(kind, *rows)) == []
    for third in (row("82600.00", LAST[:5], "A/1", "Debit Note"), row("82600.00", LAST[:5], party=B)):
        assert off(kind, register(kind, row("82600.00"), third, LAST_ROW)) == [2, 3]
    assert off(kind, register(kind, row("82601.01"), row("82600.00", LAST[:5]), LAST_ROW)) == [2]


def test_lines_without_a_number_are_no_document() -> None:
    """Of sales only: no purchase can be without one. For each of them its own sum counts, to a rupee as always."""
    rows = [row("82600.00", number=""), row("82600.00", LAST[:5], number=" "), LAST_ROW]
    assert off(SALES, register(SALES, *rows)) == [2, 3]
    rows = [row(total, number="") for total in ("70801.00", "70799.00", "70801.01", "70798.99", "70800.00")]
    assert off(SALES, register(SALES, *rows)) == [4, 5]


@both
@pytest.mark.parametrize("total", ["11800", "11800.", "11800.0", "11801", ""])
def test_the_last_total_may_not_be_written_unlike_all_others(kind: str, total: str) -> None:
    """Right as it is, and only its look shows that the file broke off in it. That is so in a file of one line too. But not
    if an amount or a Total elsewhere is written like that, and not on any other line. So one empty Total at the very end is
    told of even where it is the program's way to write that of an invoice on its first line only."""
    last = row(total, LAST[:5], "A/9")
    assert off(kind, register(kind, row("70800.00"), last)) == [3]
    assert off(kind, register(kind, last)) == [2]
    assert off(kind, register(kind, last, row("70800.00"))) == []
    assert off(kind, register(kind, row("82600.00"), row("", LAST[:5]))) == [3]
    alike = "" if total == "" else "70800"
    assert off(kind, register(kind, row(alike), last)) == []
    for n in range(5):  # one amount of the first line, or of the last one, without its decimals
        short = tuple(x.removesuffix(".00") if i == n else x for i, x in enumerate(LINE))
        shorter = tuple(x.removesuffix(".00") if i == n else x for i, x in enumerate(LAST[:5]))
        found = [3] if total == "" else []
        assert off(kind, register(kind, row("70800.00", short), last)) == found
        assert off(kind, register(kind, row("70800.00"), row(total, shorter, "A/9"))) == found


@both
def test_what_is_no_number_is_not_written_like_the_last_total(kind: str) -> None:
    """An empty Total and one of words are no amounts, so all amounts but the last Total have two decimals here."""
    assert off(kind, register(kind, row(""), row("11800", LAST[:5]))) == [3]
    assert off(kind, register(kind, row("as agreed"), row("11800", LAST[:5]))) == [2, 3]
    assert off(kind, register(kind, row("as agreed"), row("", LAST[:5]))) == [2, 3]


@both
def test_quotation_marks_line_ends_and_the_order_of_the_columns_do_not_matter(kind: str) -> None:
    for rows, lines in (
        ([row("70800.00"), LAST_ROW], []),
        ([row("70900.00"), row("11800.0", LAST[:5])], [2, 3]),
    ):
        for end, last, quote in (
            ("\n", "", ""),
            ("\r\n", "\r\n", '"'),
            ("\r\n", "", '"'),
            ("\n", "\n\n", ""),
        ):
            assert off(kind, register(kind, *rows, end=end, last=last, quote=quote)) == lines
        table = cells(kind, rows)
        for k in range(1, len(table[0])):
            moved = "\n".join(",".join([*line[k:], *line[:k]]) for line in table)
            assert off(kind, moved.encode()) == lines, moved


@pytest.mark.parametrize(
    ("kind", "name", "silent", "shown"),
    [
        (SALES, "in-gstr3b-2026-09/documents/sales_register_2026-09.csv", 93, 73),
        (BOOKS, "in-reco-2026q2/documents/purchase_register_2026-09.csv", 63, 49),
    ],
)
def test_every_cut_inside_a_total_is_shown(kind: str, name: str, silent: int, shown: int) -> None:
    """The golden registers, broken off at each place in turn. ``silent``: how often what is left is still a register, with
    less in it. The Total of its last line is off in each of them that broke off inside a Total, and nowhere else. The
    numbers are those of the contract, "NOT COVERED"."""
    raw = (ROOT / "tests" / "golden" / name).read_bytes()

    def read(size: int) -> list[Any]:
        try:
            return list(READERS[kind](raw[:size], "r"))
        except UnreadableDocument:
            return []

    whole = read(len(raw))
    cuts = {size: lines for size in range(len(raw)) if (lines := read(size))}
    less = {size: x for size, x in cuts.items() if [y.amounts for y in x] != [y.amounts for y in whole]}
    inside = [size for size in less if raw[size - 1 : size] != b"\n" and raw[size : size + 1] != b"\n"]
    found = [size for size, lines in less.items() if lines[-1].total_off]
    assert (len(less) + 2, len(found)) == (
        silent,
        shown,
    )  # two more: the header alone, with its line break and without
    assert found == inside
    assert not any(line.total_off for lines in cuts.values() for line in lines[:-1])


# -- registers as programs write them ---------------------------------------------------------------


def lines_of(*invoices: Sequence[str]) -> list[list[Row]]:
    """For each invoice its lines, one for each taxable value, with IGST of 18% and no Total yet."""
    return [
        [(x, str((Decimal(x) * 18 / 100).quantize(Decimal("0.01"))), "0.00", "0.00", "0.00") for x in values]
        for values in invoices
    ]


INVOICES = lines_of(
    ["1234.56"], ["99.99", "250.50", "18.35"], ["185500.50", "47711.41"], ["7.49"], ["1000.00", "1.00"]
)


def whole_rupees(x: Decimal) -> Decimal:
    return x.quantize(Decimal(1), rounding="ROUND_HALF_UP")


def as_a_spreadsheet(text: str) -> str:
    return text.rstrip("0").rstrip(".") if "." in text else text


WAYS: dict[str, Any] = {  # the Totals of an invoice's lines, whose sums are ``x``
    "of-each-line": lambda x: [str(y) for y in x],
    "rounded-on-each-line": lambda x: [f"{whole_rupees(y)}.00" for y in x],
    "rounded-down": lambda x: [f"{int(y)}.00" for y in x],
    "of-the-invoice-on-each-line": lambda x: [str(sum(x))] * len(x),
    "of-the-invoice-rounded-on-each-line": lambda x: [f"{whole_rupees(sum(x))}.00"] * len(x),
    "of-the-invoice-without-decimals": lambda x: [str(whole_rupees(sum(x)))] * len(x),
    "of-the-invoice-on-its-first-line": lambda x: [str(sum(x)), *[""] * (len(x) - 1)],
    "of-the-invoice-on-its-last-line": lambda x: [*[""] * (len(x) - 1), str(sum(x))],
    "none": lambda x: [""] * len(x),
}  # fmt: skip


@both
@pytest.mark.parametrize("way", WAYS)
def test_registers_as_accounting_programs_write_them_have_no_total_that_is_off(kind: str, way: str) -> None:
    """Also as a spreadsheet saves them, in quotation marks, with a credit note whose Total has a minus, and with another
    invoice at the end. A register without any Total is not taken for one that was cut short either."""
    for invoices in (INVOICES, INVOICES[::-1], INVOICES[1:], INVOICES[1:2]):
        rows: list[Row] = []
        for n, lines in enumerate(invoices):
            sums = [sum(map(Decimal, amounts), Decimal(0)) for amounts in lines]
            type_ = "Credit Note" if n == 1 else "Invoice"
            for amounts, total in zip(lines, WAYS[way](sums), strict=True):
                signed = f"-{total}" if n == 1 and total else total
                rows.append(row(signed, amounts, f"26-27/{n:03d}", type_))
        saved = [(*r[:6], *map(as_a_spreadsheet, r[6:])) for r in rows]
        for table in (rows, saved):
            assert off(kind, register(kind, *table)) == []
            assert off(kind, register(kind, *table, end="\r\n", last="", quote='"')) == []


# -- which lines a GSTR-3B tells of ------------------------------------------------------------------

FIRST = {SALES: "3.1(a).taxable_value", BOOKS: "4(A)(5).integrated_tax"}
AUGUST, OCTOBER = "31-08-2026", "01-10-2026"
OFF = "70900.00"


def told(result: FormDraft) -> dict[str, list[str]]:
    """Where the flag stands, and the lines that it cites."""
    return {
        figure.field: locators(flag)
        for figure in result.figures
        for flag in figure.flags
        if flag.code is FlagCode.TOTAL_IS_NOT_THE_SUM
    }


@both
@pytest.mark.parametrize(
    ("rows", "lines"),
    [
        ([row("70800.00"), LAST_ROW], []),
        ([row(OFF), row(OFF, number="A/2"), LAST_ROW], [2, 3]),
        ([row(OFF, when="01-09-2026"), row(OFF, number="A/2", when="30-09-2026")], [2, 3]),
        # Lines of another month: only the last of the file.
        ([row(OFF, when=AUGUST), LAST_ROW], []),
        ([LAST_ROW, row(OFF, when=AUGUST), row(OFF, number="A/2", when=OCTOBER)], [4]),
        ([row(OFF, when=AUGUST), row(OFF, number="A/2", when=OCTOBER)], [3]),
        ([row(OFF, when=AUGUST), row("70800.00", number="A/2", when=OCTOBER)], []),
        # A register of one other month is not told of at all.
        ([row(OFF, when=AUGUST), row(OFF, number="A/2", when="01-08-2026")], []),
        ([row(OFF, when="05-09-2025")], []),
        ([row(OFF, when="05-09-2025"), row(OFF, number="A/2", when="05-09-2024")], [3]),
        ([], []),
    ],
)
def test_a_return_tells_of_the_lines_of_its_period_and_of_the_last_of_the_file(
    settings: Settings, kind: str, rows: list[Row], lines: list[int]
) -> None:
    others = [doc for doc in ALL if doc[0].doc_type != kind]
    result, _ = draft(settings, [*others, stored("r", kind, register(kind, *rows))])
    assert told(result) == ({FIRST[kind]: [f"r@line:{n}" for n in lines]} if lines else {})


def test_each_table_has_one_flag_with_the_lines_of_all_its_registers(settings: Settings) -> None:
    """Registers that do not fit, of which each has the Total of a line off, and one file there twice, which is looked at once.
    The flag says how many lines they are. Nothing but flags differs from the draft with the right Totals."""

    def files(total: str) -> list[Any]:
        return [
            stored("s1", SALES, register(SALES, row(total), LAST_ROW)),
            stored("s2", SALES, register(SALES, row(total), row("70800.00", number="A/2"))),
            stored("s3", SALES, register(SALES, row(total), LAST_ROW)),
            stored("p1", BOOKS, register(BOOKS, row(total), LAST_ROW)),
            stored("p2", BOOKS, register(BOOKS, row(total, when=AUGUST), row(total, number="A/3"))),
            stored("p3", BOOKS, register(BOOKS, row(total), LAST_ROW)),
            stored("g", "gstr2b", statement()),
        ]  # fmt: skip

    def without_flags(result: FormDraft) -> FormDraft:
        figures = tuple(f.model_copy(update={"flags": ()}) for f in result.figures)
        return dataclasses.replace(result, figures=figures)

    (found, _), (right, _) = draft(settings, files(OFF)), draft(settings, files("70800.00"))
    assert told(right) == {}
    assert told(found) == {
        FIRST[SALES]: ["s1@line:2", "s2@line:2"],
        FIRST[BOOKS]: ["p1@line:2", "p2@line:3"],
    }
    flags = [
        flag
        for figure in found.figures
        for flag in figure.flags
        if flag.code is FlagCode.TOTAL_IS_NOT_THE_SUM
    ]
    assert [flag.message.split()[0] for flag in flags] == ["2", "2"]
    assert without_flags(found) == without_flags(right)


def test_the_flag_is_on_the_first_figure_of_the_table_even_if_another_one_is_unknown(
    settings: Settings,
) -> None:
    """A credit note to a customer abroad leaves 3.1(b) empty, and the Total that is off is of a line of 3.1(a)."""
    note = row("-11800.00", LAST[:5], "CN/1", "Credit Note")
    sales = register(SALES, row(OFF), note, LAST_ROW).replace(
        b"CN/1,05-09-2026,29,Taxable", b"CN/1,05-09-2026,29,Zero Rated"
    )
    result, figs = draft(settings, [*ALL[1:], stored("s", SALES, sales)])
    assert (figs["3.1(a).taxable_value"].amount, figs["3.1(b).taxable_value"].amount) == ("70000.00", None)
    assert told(result) == {"3.1(a).taxable_value": ["s@line:2"]}


def test_a_file_that_two_shops_could_have_is_looked_at_once_too(settings: Settings) -> None:
    """It is read again when it is uploaded again, as it may count twice (ISS-0105). What is odd in it is told of once."""
    cash = register(SALES, row(OFF, number="", party="URP"))
    result, _ = draft(settings, [*ALL[1:], stored("c1", SALES, cash), stored("c2", SALES, cash)])
    assert told(result) == {FIRST[SALES]: ["c1@line:2"]}


@both
def test_registers_are_compared_without_their_totals(settings: Settings, kind: str) -> None:
    """The same bill on two registers, of which one has another Total, is still one bill."""
    raw = [register(kind, row(total), LAST_ROW) for total in ("70800.00", OFF)]
    others = [doc for doc in ALL if doc[0].doc_type != kind]
    result, figs = draft(settings, [*others, *(stored(f"r{n}", kind, x) for n, x in enumerate(raw))])
    assert [note.code for note in result.notes] == ["repeated_documents"]
    assert told(result) == {FIRST[kind]: ["r1@line:2"]}
    assert figs["3.1(a).taxable_value"].amount == ("70000.00" if kind == SALES else "1500.50")
    right, other = (READERS[kind](x, "r")[0] for x in raw)
    assert right == other and (right.total_off, other.total_off) == (False, True)


@pytest.mark.parametrize(
    "why", ["a-credit-note", "no-gstr2b", "no-gstin", "no-rule", "a-file-that-cannot-be-read"]
)
def test_a_table_without_a_figure_has_the_flag_too_and_every_register_is_read_once(
    settings: Settings, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever leaves the table empty. In a month without a rule no row asks for the registers, so they are read for this
    alone: the amounts will be entered by hand, and from the same registers."""
    docs = [
        stored("s1", SALES, register(SALES, row(OFF), LAST_ROW)),
        stored("p1", BOOKS, register(BOOKS, row(OFF), LAST_ROW)),
        *([] if why == "no-gstr2b" else [stored("g", "gstr2b", statement())]),
    ]
    if why == "a-file-that-cannot-be-read":
        docs = [stored("s0", SALES, BAD_SALES), stored("p0", BOOKS, BAD_BOOKS), *docs]
    read: Counter[str] = Counter()
    content = Stub.document_content

    def counted(self: Stub, client_id: str, document_id: str) -> bytes | None:
        read[document_id] += 1
        return content(self, client_id, document_id)

    monkeypatch.setattr(Stub, "document_content", counted)
    how: dict[str, Any] = {"gstin": None} if why == "no-gstin" else {}
    if why == "no-rule":
        docs = [(doc, raw.replace(b"-09-2026", b"-03-2026")) for doc, raw in docs if raw is not None]
        how = {"start": date(2026, 3, 1), "end": date(2026, 3, 31)}
    result, figs = draft(settings, docs, **how)
    assert figs[FIRST[BOOKS]].amount is None
    assert told(result) == {FIRST[SALES]: ["s1@line:2"], FIRST[BOOKS]: ["p1@line:2"]}
    assert {d: n for d, n in read.items() if d != "g"} == {doc.id: 1 for doc, _ in docs if doc.id != "g"}


# -- what the flag says ------------------------------------------------------------------------------


def test_the_flag_cites_every_line_and_can_be_stored_however_many_they_are() -> None:
    lines = [DocumentLine(document_id="d", locator=f"line:{n}") for n in range(2, 1_000_002)]
    flag = total_is_not_the_sum(lines)
    assert (flag.code, flag.lineage) == (FlagCode.TOTAL_IS_NOT_THE_SUM, tuple(lines))
    assert re.findall(r"\d+", flag.message) == ["1000000"]
    assert re.findall(r"\d+", total_is_not_the_sum(lines[:1]).message) == ["1"]
