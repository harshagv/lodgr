"""Deterministic format detection for uploaded machine-readable documents (Intake, ISS-0009).

Each detector is a pure function of the document's bytes that checks one format's structural
signature (tests/m2_support.py item 4). Nothing here reads the filename, the content type or any
free text inside the document (narrations, cell values, trade names), and nothing calls a model,
so text a client or supplier wrote can never change the result.

A purchase or sales register is known by its columns, in any order (:func:`cells_in_order`), every other format only as
its layout stands.

Documents are untrusted input. They are read only up to ``MAX_CLASSIFY_BYTES``; XML is parsed only
by :mod:`app.xml_files`, with DTDs forbidden (so no external entities and no entity expansion); a parse
error of any kind means "not this format", but for a cell of a register that is too long (:func:`cell_too_long`).
:func:`classify` returns a format only when exactly one detector matches: no match, or more than one, is unknown,
never a guess.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cached_property
from operator import itemgetter
from typing import Any
from xml.etree.ElementTree import Element

from app.documents import MAX_DOCUMENT_BYTES
from app.task_types import DocType
from app.xml_files import read_xml

# Largest document Intake parses; anything bigger is unknown. Uploads are capped at the same size.
MAX_CLASSIFY_BYTES = MAX_DOCUMENT_BYTES

BANK_CSV_HEADERS = (
    # India net-banking layout (tests/golden/in-reco-2026q2/README.md)
    ("Date", "Narration", "Chq./Ref.No.", "Value Dt", "Withdrawal Amt.", "Deposit Amt.", "Closing Balance"),
    # Australia layout (tests/golden/au-reco-2026q1)
    ("Date", "Description", "Debit", "Credit", "Balance"),
)
PURCHASE_REGISTER_HEADER = (
    "Supplier GSTIN",
    "Supplier Name",
    "Document Type",
    "Document Number",
    "Document Date",
    "Place of Supply",
    "Taxable Value",
    "IGST",
    "CGST",
    "SGST",
    "Cess",
    "Total",
)
# The books' sales register (tests/golden/in-gstr3b-2026-09/README.md): Customer columns and a Supply
# Type column, so in no order is one header that of both registers.
SALES_REGISTER_HEADER = (
    "Customer GSTIN",
    "Customer Name",
    "Document Type",
    "Document Number",
    "Document Date",
    "Place of Supply",
    "Supply Type",
    "Taxable Value",
    "IGST",
    "CGST",
    "SGST",
    "Cess",
    "Total",
)


def cells_in_order(
    header: Sequence[str], layout: tuple[str, ...]
) -> Callable[[Sequence[str]], tuple[str, ...]] | None:
    """What puts the cells of a line into the order of the register ``layout``, in a file with this ``header`` (ISS-0113).
    None if the header is not that register's: it has to have exactly the columns of the layout, each once, in any order.
    A column more could change what a line means ("Cancelled"), so it is not passed over.

    Intake recognises a register with this and its reader takes the cells with it, so the two never differ about a header.
    Spaces around a name and upper and lower case do not matter. ``lower`` is no more than that: to ``upper`` and
    ``casefold`` "Ceß" is "Cess" too."""
    if len(header) != len(layout):
        return None
    names = [cell.strip().lower() for cell in header]
    wanted = [name.lower() for name in layout]
    if set(names) != set(wanted):  # as many as the layout has, so none is there twice
        return None
    return itemgetter(*(names.index(name) for name in wanted))


def cell_too_long(fault: Exception) -> bool:
    """Whether ``csv`` stopped because a cell has more than 131,072 characters. Python says so only in words.

    Two stray quotation marks in a register make one cell of all lines between them, and those can have more. It is a register all
    the same, and its reader names the line: were it unknown, the client's other registers would give a figure without it
    (ISS-0156). A bank statement with such a cell stays unknown."""
    return isinstance(fault, csv.Error) and "field limit" in str(fault)


class Content:
    """One document's bytes with lazily parsed views; a view is None (the header of a CSV: empty) when the bytes are not
    that kind of file (or are malformed), so each family is parsed at most once per document."""

    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    @cached_property
    def csv_header(self) -> tuple[tuple[str, ...], bool]:
        """The header row of a well-formed UTF-8 CSV in which every non-blank row has the header's width (a truncated or
        ragged file has none), and whether that is so of the whole file, or only up to a cell that is too long."""
        header, whole = None, True
        try:
            rows = csv.reader(io.StringIO(self.raw.decode("utf-8-sig"), newline=""), strict=True)
            header = next(rows, None)
            if not header or any(row and len(row) != len(header) for row in rows):
                return (), True
        except (UnicodeDecodeError, csv.Error) as fault:
            if not header or not cell_too_long(fault):
                return (), True
            whole = False
        return tuple(cell.strip() for cell in header), whole

    @cached_property
    def json(self) -> Any:
        """The parsed JSON value, or None if the bytes are not valid JSON (UTF-8/16/32)."""
        try:
            return json.loads(self.raw)
        except (ValueError, RecursionError):  # JSONDecodeError and UnicodeDecodeError are ValueErrors
            return None

    @cached_property
    def xml(self) -> Element | None:
        """The XML document's root element, parsed with DTDs (and so all entities) forbidden."""
        return read_xml(self.raw)


def is_bank_csv(content: Content) -> bool:
    """A bank statement CSV: the header row is one of the known bank layouts."""
    header, whole = content.csv_header
    return whole and header in BANK_CSV_HEADERS


def is_purchase_register_csv(content: Content) -> bool:
    """Lodgr's purchase register CSV: the 12 columns of the register, in any order."""
    header, _whole = content.csv_header
    return cells_in_order(header, PURCHASE_REGISTER_HEADER) is not None


def is_sales_register_csv(content: Content) -> bool:
    """Lodgr's sales register CSV: the 13 columns of the register, in any order."""
    header, _whole = content.csv_header
    return cells_in_order(header, SALES_REGISTER_HEADER) is not None


def is_tally_xml(content: Content) -> bool:
    """Tally XML: root ``ENVELOPE`` with at least one ``VOUCHER``, whatever its header says (ISS-0118).

    But a ``HEADER/STATUS`` other than 1 is Tally's word that the request failed. Then it is no export even with vouchers
    in it, as they may be only a part of what was asked for."""
    root = content.xml
    return (
        root is not None
        and root.tag == "ENVELOPE"
        and all((status.text or "").strip() == "1" for status in root.findall("HEADER/STATUS"))
        and next(root.iter("VOUCHER"), None) is not None
    )


def is_gstr2b_json(content: Content) -> bool:
    """GSTR-2B download: a JSON object whose ``data`` object has ``rtnprd`` and a ``docdata`` object."""
    value = content.json
    data = value.get("data") if isinstance(value, dict) else None
    return (
        isinstance(data, dict)
        and isinstance(data.get("rtnprd"), str)
        and isinstance(data.get("docdata"), dict)
    )


def is_xero_bank_transactions_json(content: Content) -> bool:
    """Xero Accounting API: a JSON object with a top-level ``BankTransactions`` list of objects."""
    value = content.json
    transactions = value.get("BankTransactions") if isinstance(value, dict) else None
    return isinstance(transactions, list) and all(isinstance(t, dict) for t in transactions)


@dataclass(frozen=True)
class Format:
    name: str
    doc_type: DocType
    detect: Callable[[Content], bool]


FORMATS: tuple[Format, ...] = (
    Format("bank_csv", "bank_statement", is_bank_csv),
    Format("purchase_register_csv", "purchase_register", is_purchase_register_csv),
    Format("sales_register_csv", "sales_register", is_sales_register_csv),
    Format("gstr2b_json", "gstr2b", is_gstr2b_json),
    Format("xero_bank_transactions_json", "ledger_export", is_xero_bank_transactions_json),
    # The last, as the elements stay in memory: 300 MB of them for a file that holds as many as it may (ISS-0148).
    Format("tally_xml", "ledger_export", is_tally_xml),
)


def classify(raw: bytes) -> Format | None:
    """The one format whose structure ``raw`` has; None if it is empty, too large, unreadable,
    matches no format or (ambiguously) more than one."""
    if not raw or len(raw) > MAX_CLASSIFY_BYTES:
        return None
    content = Content(raw)
    matches = [fmt for fmt in FORMATS if fmt.detect(content)]
    return matches[0] if len(matches) == 1 else None
