"""Reader for the books' sales register CSV (Intake format ``sales_register_csv``), the source of
GSTR-3B Table 3.1 (ISS-0025).

Layout: tests/golden/in-gstr3b-2026-09/README.md and tests/m3_support.py item 5 (the columns
``app.document_formats.SALES_REGISTER_HEADER`` in any order; dates DD-MM-YYYY; Supply Type ``Taxable`` |
``Zero Rated`` | ``Nil Rated`` | ``Exempted`` | ``Non-GST``). The file is an untrusted upload, read
up to ``MAX_DOCUMENT_BYTES`` and validated field by field like the purchase register
(app.reconcile.gstr2b_documents): anything off-shape raises ``UnreadableDocument`` naming a line,
never quoting it. A figure is made of the Document Type, Document Date, Supply Type and the five money
columns. The customer's GSTIN, the document number and the place of supply are free text: they are taken as
they are, and only tell which lines two registers have in common (app.returns.sales_registers, ISS-0105). The
customer's name is not read, and of ``Total`` only whether it is the sum of the line (``total_off``, ISS-0142).
Nothing that is written in these makes a file unreadable, unless a stray quotation mark has brought other lines of
the register into it (``refuse_hidden_lines``, ISS-0122) or it is longer than ``csv`` reads (``refuse_long_cell``, ISS-0156).
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field, replace
from datetime import date
from functools import cached_property

from app.document_formats import SALES_REGISTER_HEADER, cell_too_long, cells_in_order
from app.identifiers import gstin_is_valid
from app.reconcile.gstr2b_documents import (
    SUPPLY_TYPES,
    Amounts,
    Numbered,
    UnreadableDocument,
    check_size,
    in_capitals,
    parse_dmy,
    refuse_hidden_lines,
    refuse_long_cell,
    register_money,
)
from app.reconcile.register_totals import Totals
from app.reconcile.shared import Lineage, document_ref

# The values the register's enumerated columns may hold (with SUPPLY_TYPES); any other value makes the file unreadable.
DOCUMENT_TYPES = frozenset({"Invoice", "Credit Note", "Debit Note"})
_FIRST_ZEROS = re.compile(r"(?<![0-9])0+(?=[0-9])")  # of a group of digits, but for its last digit


def without_first_zeros(text: str) -> str:
    """``text`` without the zeros that a group of digits begins with, as spreadsheets leave them out: 7 for 007, 0 for 00."""
    return _FIRST_ZEROS.sub("", text)


@dataclass(frozen=True)
class SalesLine(Numbered):
    """One register line: its enumerated columns, date and amounts, what tells it from others, and where it is."""

    document_type: str
    supply_type: str
    date: date
    amounts: Amounts
    document_id: str
    locator: str  # ``line:<n>``, the 1-based file line (header = line 1)
    number: str  # trimmed; empty when there is none
    customer: str  # the Customer GSTIN column, trimmed and in capitals: a GSTIN, "URP", nothing, any text
    place_of_supply: str  # trimmed
    own_gstin: str | None = None  # the client's, in capitals, if one is on record
    total_off: bool = field(default=False, compare=False)  # whether its Total is not the sum of its amounts

    @cached_property
    def registered_customer(self) -> bool:
        """Whether ``customer`` is the GSTIN of a customer, and not what stands there for none ("URP", ``NOTREGISTERED00``,
        fifteen zeros): its check character is right, and its State code is not 00. The client's own is none either (ISS-0123):
        nobody is their own customer, but whoever has to fill the column for a sale to a consumer may well write it."""
        text = self.customer
        return text != self.own_gstin and text.isascii() and gstin_is_valid(text)

    def lineage(self) -> Lineage:
        return document_ref(self.document_id, self.locator)


def _member(value: str, allowed: frozenset[str], column: str, where: str) -> str:
    text = value.strip()
    if text not in allowed:
        raise UnreadableDocument(f"{where}: {column} is not one of the supported values")
    return text


def read_sales_register(raw: bytes, document_id: str, own_gstin: str | None = None) -> list[SalesLine]:
    """Every line of a sales register CSV, with ``line:<n>`` locators. ``own_gstin``: the client's, in capitals."""
    check_size(raw)
    end = 0
    try:
        text = io.StringIO(raw.decode("utf-8-sig"), newline="")
        reader = csv.reader(text, strict=True)
        in_order = cells_in_order(next(reader, ()), SALES_REGISTER_HEADER)
        if in_order is None:
            raise UnreadableDocument("line 1: not the sales register header")
        lines: list[SalesLine] = []
        totals = Totals()
        end = reader.line_num
        for row in reader:
            line, end = end + 1, reader.line_num
            if not row:
                continue
            where = f"line {line}"
            if len(row) != len(SALES_REGISTER_HEADER):
                raise UnreadableDocument(f"{where}: wrong number of columns")
            if end > line:
                refuse_hidden_lines(row, line)
            cells = in_order(row)
            gstin, _name, kind, number, when, place, supply, *money = cells
            amounts = Amounts(*(register_money(v, where) for v in money[:-1]))
            totals.add(kind, money, amounts)
            lines.append(
                SalesLine(
                    document_type=_member(kind, DOCUMENT_TYPES, "Document Type", where),
                    supply_type=_member(supply, SUPPLY_TYPES, "Supply Type", where),
                    date=parse_dmy(when, where),
                    amounts=amounts,
                    document_id=document_id,
                    locator=f"line:{line}",
                    number=number.strip(),
                    customer=in_capitals(gstin.strip()),
                    place_of_supply=place.strip(),
                    own_gstin=own_gstin,
                )
            )
    except (UnicodeDecodeError, csv.Error) as fault:
        if cell_too_long(fault):
            refuse_long_cell(text, end + 1, reader.line_num)
        raise UnreadableDocument("the file is not a well-formed UTF-8 CSV") from None
    for i in totals.off((line.document_type, line.customer, line.compared_number) for line in lines):
        lines[i] = replace(lines[i], total_off=True)
    return lines
