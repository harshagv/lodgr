"""Readers for the two sides of the GSTR-2B ITC match (ISS-0011): the purchase register CSV and the
GSTR-2B JSON download.

Both are untrusted uploads. They are read only up to ``MAX_DOCUMENT_BYTES`` and validated field by
field; anything that does not have the expected shape raises :class:`UnreadableDocument`, whose
message names a line or a JSON Pointer but never quotes the document, so the caller can report
"unknown" without guessing a value. Free text (supplier and trade names, place of supply, the
register's ``Total``) is never read into a figure, so text a client or supplier wrote cannot change
the match. It can leave it without one: a register is unreadable if such a text has other lines of it inside
(:func:`refuse_hidden_lines`) or is longer than ``csv`` reads (:func:`refuse_long_cell`). Of a ``Total`` a row only
says whether it is the sum of the row (``total_off``, ISS-0142). Money is ``Decimal`` from the exact text of the
document, never a float.

Layouts: tests/golden/in-reco-2026q2/README.md and tests/m2_support.py item 4. The GSTR-2B field
names there are not yet verified against an official GSTN schema (ISS-0011 notes), so only the sections
the tests define are read (``SECTIONS``); a statement with any other non-empty section or note type is
unreadable here rather than partly counted. The columns of the purchase register may stand in any order
(``app.document_formats.cells_in_order``).

**Matched or set aside** (ISS-0013). B2B invoices, credit notes and debit notes (``b2b``, ``cdnr``) are
read in full for the match. Reverse-charge documents (``rev`` "Y" there), amendments, ISD credits and
imports of goods await a practising CA's ruling: they come back as :class:`SetAside`, with only what names
them and their date, so no figure of theirs exists that could reach a total. ``rev`` has to say Y or N (in any case,
spaces around it ignored). Without that, whether a document is ordinary ITC is not known, and the statement
is unreadable: taking it for N would claim credit on a guess, and for Y would report a reverse charge that
the statement does not state.
"""

from __future__ import annotations

import csv
import io
import json
import re
from calendar import monthrange
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import islice
from typing import Any, Literal, NoReturn

from app.document_formats import PURCHASE_REGISTER_HEADER, cell_too_long, cells_in_order
from app.documents import MAX_DOCUMENT_BYTES
from app.reconcile.register_totals import Totals
from app.reconcile.shared import CENT, Lineage, document_ref, line_locator, read_amount, to_cents
from app.storable import unsendable

Month = tuple[int, int]  # the year and the month in it
DocumentType = Literal["invoice", "credit_note", "debit_note"]
SetAsideReason = Literal["reverse_charge", "amendment", "isd", "import_of_goods"]
TAX_HEADS = ("igst", "cgst", "sgst", "cess")
MONEY_LIMIT = Decimal(10) ** 15  # sanity bound on any one figure, not a statutory value

REGISTER_TYPES: dict[str, DocumentType] = {
    "Invoice": "invoice",
    "Credit Note": "credit_note",
    "Debit Note": "debit_note",
}
REGISTER_MONEY = re.compile(r"^\d{1,15}(\.\d{1,2})?$")
GSTIN = re.compile(r"^[0-9A-Z]{15}$")
DMY = re.compile(r"^(\d{2})-(\d{2})-(\d{4})$")
RTNPRD = re.compile(r"^(0[1-9]|1[0-2])(\d{4})$")
MAX_DOCUMENT_NUMBER = 64  # sanity bound, not a statutory value
EMPTY: tuple[Any, ...] = ([], {}, None)  # a section with no document in it


@dataclass(frozen=True)
class Section:
    """A section of ``data.docdata`` that is read, and how."""

    name: str
    documents: str | None  # each supplier's list of documents; None: the section lists them, with no supplier
    number: str  # the key of the document number
    type: DocumentType | Literal["note", "any"]  # note: ``typ`` says which; any: the register has none for it
    set_aside: SetAsideReason | None = None  # None: matched, unless ``rev`` says reverse charge
    date: str = "dt"  # the key of the document's date


SECTIONS = (
    Section("b2b", "inv", "inum", "invoice"),
    Section("cdnr", "nt", "ntnum", "note"),
    Section("b2ba", "inv", "inum", "invoice", set_aside="amendment"),
    Section("cdnra", "nt", "ntnum", "note", set_aside="amendment"),
    Section("isd", "doclist", "docnum", "any", set_aside="isd", date="docdt"),
    Section("impg", None, "boenum", "any", set_aside="import_of_goods", date="boedt"),
    Section("impgsez", "boe", "boenum", "any", set_aside="import_of_goods", date="boedt"),
)


class UnreadableDocument(ValueError):
    """The document does not have the expected structure; the message never quotes its content."""


@dataclass(frozen=True)
class Amounts:
    taxable_value: Decimal
    igst: Decimal
    cgst: Decimal
    sgst: Decimal
    cess: Decimal

    def heads(self) -> dict[str, Decimal]:
        return {head: getattr(self, head) for head in TAX_HEADS}

    @property
    def itc(self) -> Decimal:
        """ITC = IGST + CGST + SGST + cess."""
        return self.igst + self.cgst + self.sgst + self.cess


def in_capitals(text: str) -> str:
    """``text`` without regard to upper and lower case. A letter that is not the one small form of a capital stays
    as it is: "ß" is not "SS"."""
    if text.isascii():
        return text.upper()
    return "".join(capital if (capital := c.upper()).lower() == c else c for c in text)


class Numbered:
    """A document with a number (ISS-0069). ``number`` is what the file has, and only for showing; whatever asks
    whether two numbers are the same one asks for :attr:`compared_number`."""

    number: str

    @property
    def compared_number(self) -> str:
        """The number without regard to upper and lower case."""
        return in_capitals(self.number)


@dataclass(frozen=True)
class TaxDocument(Numbered):
    """One register row or one GSTR-2B document to match; ``amounts`` are positive for credit notes too."""

    gstin: str
    number: str
    document_type: DocumentType
    date: date
    amounts: Amounts
    document_id: str
    locator: str  # ``line:<n>`` or an RFC 6901 JSON Pointer
    itc_available: bool = True  # GSTR-2B ``itcavl``; always True for a register row
    total_off: bool = field(default=False, compare=False)  # whether its Total is not the sum of its amounts

    @property
    def sign(self) -> int:
        """A credit note reduces ITC; an invoice and a debit note add to it."""
        return -1 if self.document_type == "credit_note" else 1

    @property
    def signed_itc(self) -> Decimal:
        return self.sign * self.amounts.itc

    def lineage(self) -> Lineage:
        return document_ref(self.document_id, self.locator)


@dataclass(frozen=True)
class SetAside(Numbered):
    """A GSTR-2B document that is not matched, because its treatment awaits a CA's ruling. It has no
    amounts: nothing here may count them."""

    reason: SetAsideReason
    section: str
    number: str
    gstin: str  # empty for an import that names no supplier, so no register row is ever its own
    types: tuple[DocumentType, ...]  # what the register can book it as; every type when it has none for it
    document_id: str
    locator: str
    date: date | None  # None: the statement does not have one that can be read

    def lineage(self) -> Lineage:
        return document_ref(self.document_id, self.locator)


def check_size(raw: bytes) -> None:
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise UnreadableDocument("the document is larger than Lodgr reads")


def _gstin(value: Any, where: str) -> str:
    text = value.strip().upper() if isinstance(value, str) else ""
    if not GSTIN.match(text):
        raise UnreadableDocument(f"{where}: the supplier GSTIN is not 15 letters and digits")
    return text


def _number(value: Any, where: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not 0 < len(text) <= MAX_DOCUMENT_NUMBER:
        raise UnreadableDocument(f"{where}: the document number is empty or too long")
    return text


def parse_dmy(value: Any, where: str) -> date:
    found = DMY.match(value.strip()) if isinstance(value, str) else None
    if found is not None:
        day, month, year = (int(part) for part in found.groups())
        try:
            return date(year, month, day)
        except ValueError:
            pass
    raise UnreadableDocument(f"{where}: the date is not a DD-MM-YYYY date")


# -- Purchase register (CSV), with what the reader of the sales register (app.returns.sales_register) shares --

SUPPLY_TYPES = frozenset({"Taxable", "Zero Rated", "Nil Rated", "Exempted", "Non-GST"})  # of a sales register
_TYPES_OF_A_LINE = SUPPLY_TYPES.union(REGISTER_TYPES)
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


def refuse_hidden_lines(row: list[str], line: int) -> None:
    """Refuse a register if ``row``, which begins on ``line`` of the file, has lines hidden in it (ISS-0122).

    A quotation mark at the start of a cell opens it, and all up to the next mark is its text, commas and line breaks too. So
    a ditto mark for "the same customer" on two lines makes one name of everything between them, and what is left has the right
    number of cells. The row then has the Document Type or the Supply Type of the other line too, by itself between commas or
    line breaks, whatever the order of the columns. Mostly that is in the cell with the line break, but four marks can bring it
    into another one. A name or an address has such a word only in a longer text, and a cell that is nothing else is the row's own.

    Named is the line on which the cell with the word begins, and not the row: a cell before it may run over lines as well. Only
    a row that takes more than one line of the file can have lines hidden in it, so the readers call this for no other."""
    for cell in row:
        if "," in cell or "\n" in cell or "\r" in cell:
            inside = _LINE_BREAK.split(cell)
            if cell.strip() not in _TYPES_OF_A_LINE and any(
                text.strip() in _TYPES_OF_A_LINE for each in inside for text in each.split(",")
            ):
                raise UnreadableDocument(
                    f"line {line}: a cell that begins there runs on into the next ones, as after a stray quotation mark"
                )
            line += len(inside) - 1


def refuse_long_cell(text: io.StringIO, line: int) -> NoReturn:
    """Refuse a register with a cell that is longer than ``csv`` reads (``cell_too_long``), in the row that begins on ``line`` of
    the file ``text``.

    Mostly two stray quotation marks are that far apart. Then the row has lines hidden in it, and the line that is named is the
    one that would be if the second mark were nearer. For any other cell it is that of the row. Only the beginning of the row is
    read again, as much as one cell may have: that tells the line, and before the long cell there can be millions of others."""
    text.seek(0)
    for _ in islice(text, line - 1):
        pass
    beginning = csv.reader(io.StringIO(text.read(csv.field_size_limit()), newline=""))
    row = next(beginning)
    if beginning.line_num > 1:
        refuse_hidden_lines(row, line)
    raise UnreadableDocument(f"line {line}: a cell of the row that begins there is longer than Lodgr reads")


def register_money(value: str, where: str) -> Decimal:
    amount = read_amount(value.strip(), REGISTER_MONEY)
    if amount is None:
        raise UnreadableDocument(f"{where}: a money value is not a plain non-negative amount")
    return amount.quantize(CENT)  # the pattern allows at most two decimals, so this never rounds


def read_purchase_register(raw: bytes, document_id: str) -> list[TaxDocument]:
    """Every row of a purchase register CSV, with ``line:<n>`` locators (header = line 1)."""
    check_size(raw)
    end = 0
    try:
        text = io.StringIO(raw.decode("utf-8-sig"), newline="")
        reader = csv.reader(text, strict=True)
        in_order = cells_in_order(next(reader, ()), PURCHASE_REGISTER_HEADER)
        if in_order is None:
            raise UnreadableDocument("line 1: not the purchase register header")
        rows: list[TaxDocument] = []
        totals = Totals()
        end = reader.line_num
        for row in reader:
            line, end = end + 1, reader.line_num
            if not row:
                continue
            where = f"line {line}"
            if len(row) != len(PURCHASE_REGISTER_HEADER):
                raise UnreadableDocument(f"{where}: wrong number of columns")
            if end > line:
                refuse_hidden_lines(row, line)
            cells = in_order(row)
            gstin, _name, kind, number, when, _pos, *money = cells
            if kind.strip() not in REGISTER_TYPES:
                raise UnreadableDocument(f"{where}: Document Type is not Invoice, Credit Note or Debit Note")
            amounts = Amounts(*(register_money(v, where) for v in money[:-1]))
            totals.add(kind, money, amounts)
            rows.append(
                TaxDocument(
                    gstin=_gstin(gstin, where),
                    number=_number(number, where),
                    document_type=REGISTER_TYPES[kind.strip()],
                    date=parse_dmy(when, where),
                    amounts=amounts,
                    document_id=document_id,
                    locator=line_locator(line),
                )
            )
    except (UnicodeDecodeError, csv.Error) as fault:
        if cell_too_long(fault):
            refuse_long_cell(text, end + 1)
        raise UnreadableDocument("the file is not a well-formed UTF-8 CSV") from None
    for i in totals.off((row.document_type, row.gstin, row.compared_number) for row in rows):
        rows[i] = replace(rows[i], total_off=True)
    return rows


# -- GSTR-2B (JSON) -------------------------------------------------------------------------------


def _reject_constant(name: str) -> Any:
    raise ValueError(name)


def own_gstin(value: Any) -> str | None:
    """A registered person's own GSTIN (a statement's ``data.gstin`` or a client's
    ``registration_id``) trimmed and upper-cased; None when absent or not 15 letters and digits, so
    a missing or garbled GSTIN never compares equal to anything (ISS-0014)."""
    text = value.strip().upper() if isinstance(value, str) else ""
    return text if GSTIN.match(text) else None


@dataclass(frozen=True)
class Gstr2b:
    """A GSTR-2B statement: its return period, the GSTIN it was generated for (``data.gstin``, None
    when absent or unreadable) and the (validated on demand) document data."""

    year: int
    month: int
    docdata: dict[str, Any]
    gstin: str | None = None

    @property
    def rtnprd(self) -> str:
        return f"{self.month:02d}{self.year}"

    @property
    def days(self) -> tuple[str, str]:
        """The first and the last day of its month. Text, as its year can be 0000, which no date has."""
        month = f"{self.year:04d}-{self.month:02d}"
        return f"{month}-01", f"{month}-{monthrange(self.year, self.month)[1]}"


def read_gstr2b(raw: bytes) -> Gstr2b:
    """The statement's ``data.rtnprd`` (MMYYYY), ``data.docdata`` and ``data.gstin`` (whose statement
    it is; see :func:`own_gstin`); numbers parsed as Decimal."""
    check_size(raw)
    try:
        value = json.loads(raw, parse_float=Decimal, parse_int=Decimal, parse_constant=_reject_constant)
    except (ValueError, RecursionError):  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise UnreadableDocument("the file is not valid JSON") from None
    except InvalidOperation:  # no Decimal has an exponent of 1e18
        raise UnreadableDocument("a number in the file has an exponent that cannot be read") from None
    data = value.get("data") if isinstance(value, dict) else None
    rtnprd = data.get("rtnprd") if isinstance(data, dict) else None
    found = RTNPRD.match(rtnprd) if isinstance(rtnprd, str) else None
    if not isinstance(data, dict) or found is None or not isinstance(data.get("docdata"), dict):
        raise UnreadableDocument("/data: no MMYYYY rtnprd and docdata object")
    return Gstr2b(
        year=int(found.group(2)),
        month=int(found.group(1)),
        docdata=data["docdata"],
        gstin=own_gstin(data.get("gstin")),
    )


def _json_money(item: dict[str, Any], key: str, where: str) -> Decimal:
    value = item.get(key)
    # bool is not a Decimal, so true/false never pass as 1/0
    cents = to_cents(value) if isinstance(value, Decimal) and Decimal(0) <= value < MONEY_LIMIT else None
    if cents is None:
        raise UnreadableDocument(f"{where}/{key}: not a non-negative amount with at most two decimals")
    return abs(cents)  # abs: JSON -0 is 0


def _json_list(container: dict[str, Any], key: str, where: str) -> list[Any]:
    value = container.get(key, [])
    if not isinstance(value, list):
        raise UnreadableDocument(f"{where}/{key}: not a list")
    return value


def _document_number(item: dict[str, Any], key: str, where: str) -> str:
    """The document's number. It gets into the result, which nobody could open with half of a character in it (ISS-0127)."""
    number = _number(item.get(key), f"{where}/{key}")
    if found := unsendable(number):
        raise UnreadableDocument(f"{where}/{key}: {found.why}")
    return number


def _types(item: dict[str, Any], section: Section, where: str) -> tuple[DocumentType, ...]:
    """The register's Document Type for the document; every one when the register has none for it."""
    if section.type == "any":
        return tuple(REGISTER_TYPES.values())
    if section.type != "note":
        return (section.type,)
    typ = item.get("typ")
    if typ not in ("C", "D"):
        raise UnreadableDocument(f"{where}/typ: neither C (credit note) nor D (debit note)")
    return ("credit_note" if typ == "C" else "debit_note",)


def _tax_document(
    item: dict[str, Any],
    gstin: str,
    document_type: DocumentType,
    number_key: str,
    document_id: str,
    where: str,
) -> TaxDocument:
    itcavl = item.get("itcavl")
    if itcavl not in ("Y", "N"):
        raise UnreadableDocument(f"{where}/itcavl: neither Y nor N")
    money = [_json_money(item, key, where) for key in ("txval", *TAX_HEADS)]
    return TaxDocument(
        gstin=gstin,
        number=_document_number(item, number_key, where),
        document_type=document_type,
        date=parse_dmy(item.get("dt"), f"{where}/dt"),
        amounts=Amounts(*money),
        document_id=document_id,
        locator=where,
        itc_available=itcavl == "Y",
    )


def _date_if_readable(item: dict[str, Any], key: str) -> date | None:
    """The date of a document that is set aside. Nothing but advice depends on it (app/reconcile/other_months.py), so without
    one the statement is read all the same."""
    try:
        return parse_dmy(item.get(key), key)
    except UnreadableDocument:
        return None


def _reverse_charge(item: dict[str, Any], where: str) -> bool:
    rev = item.get("rev")
    flag = rev.strip().upper() if isinstance(rev, str) else ""
    if flag not in ("Y", "N"):
        raise UnreadableDocument(f"{where}/rev: neither Y nor N, so reverse charge cannot be ruled out")
    return flag == "Y"


def _section_items(docdata: dict[str, Any], section: Section) -> Iterator[tuple[Any, str, str]]:
    """Each document of ``section`` with its supplier's GSTIN (empty when the section names none) and its
    RFC 6901 pointer."""
    base = f"/data/docdata/{section.name}"
    if section.set_aside and docdata.get(section.name) in EMPTY:
        return
    for i, entry in enumerate(_json_list(docdata, section.name, "/data/docdata")):
        where = f"{base}/{i}"
        if section.documents is None:
            yield entry, "", where
            continue
        if not isinstance(entry, dict):
            raise UnreadableDocument(f"{where}: not an object")
        gstin = _gstin(entry.get("ctin"), f"{where}/ctin")
        if section.set_aside and section.documents not in entry:  # said, never passed over
            raise UnreadableDocument(f"{where}: has no list of documents")
        for j, item in enumerate(_json_list(entry, section.documents, where)):
            yield item, gstin, f"{where}/{section.documents}/{j}"


@dataclass(frozen=True)
class StatementDocuments:
    """The documents of a GSTR-2B, each on exactly one side, in statement order (section by section)."""

    month: Month
    to_match: list[TaxDocument]
    set_aside: list[SetAside]


def gstr2b_documents(statement: Gstr2b, document_id: str) -> StatementDocuments:
    """Every document of the statement, each with its RFC 6901 pointer into it. This is the one place that
    decides which are matched and which are set aside, and why (module docstring)."""
    read = {section.name for section in SECTIONS}
    if any(value not in EMPTY for name, value in statement.docdata.items() if name not in read):
        raise UnreadableDocument("/data/docdata: has a section that Lodgr does not read")
    found = StatementDocuments((statement.year, statement.month), [], [])
    for section in SECTIONS:
        for item, gstin, where in _section_items(statement.docdata, section):
            if not isinstance(item, dict):
                raise UnreadableDocument(f"{where}: not an object")
            types = _types(item, section, where)
            reason = section.set_aside
            if reason is None:
                document = _tax_document(item, gstin, types[0], section.number, document_id, where)
                if not _reverse_charge(item, where):
                    found.to_match.append(document)
                    continue
                reason = "reverse_charge"
            number = _document_number(item, section.number, where)
            day = _date_if_readable(item, section.date)
            found.set_aside.append(
                SetAside(reason, section.name, number, gstin, types, document_id, where, day)
            )
    return found
