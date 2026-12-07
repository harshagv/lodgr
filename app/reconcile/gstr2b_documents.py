"""Readers for the two sides of the GSTR-2B ITC match (ISS-0011): the purchase register CSV and the
GSTR-2B JSON download.

Both are untrusted uploads. They are read only up to ``MAX_DOCUMENT_BYTES`` and validated field by
field; anything that does not have the expected shape raises :class:`UnreadableDocument`, whose
message names a line or a JSON Pointer but never quotes the document, so the caller can report
"unknown" without guessing a value. Free text (supplier and trade names, place of supply, the
register's ``Total``) is never read into a figure, so text a client or supplier wrote cannot change
the match. Money is ``Decimal`` from the exact text of the document, never a float.

Layouts: tests/golden/in-reco-2026q2/README.md and tests/m2_support.py item 4. The GSTR-2B field
names there are not yet verified against an official GSTN schema (ISS-0011 notes), so only the
B2B invoices (``docdata.b2b[].inv[]``) and B2B credit notes (``docdata.cdnr[].nt[]``, ``typ`` "C")
the tests define are read; a statement with any other non-empty section or note type is unreadable
here rather than partly counted.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from app.document_formats import PURCHASE_REGISTER_HEADER
from app.documents import MAX_DOCUMENT_BYTES
from app.reconcile.shared import CENT, Lineage, document_ref, line_locator, read_amount, to_cents

DocumentType = Literal["invoice", "credit_note"]
TAX_HEADS = ("igst", "cgst", "sgst", "cess")
MONEY_LIMIT = Decimal(10) ** 15  # sanity bound on any one figure, not a statutory value

REGISTER_TYPES: dict[str, DocumentType] = {"Invoice": "invoice", "Credit Note": "credit_note"}
REGISTER_MONEY = re.compile(r"^\d{1,15}(\.\d{1,2})?$")
GSTIN = re.compile(r"^[0-9A-Z]{15}$")
DMY = re.compile(r"^(\d{2})-(\d{2})-(\d{4})$")
RTNPRD = re.compile(r"^(0[1-9]|1[0-2])(\d{4})$")
MAX_DOCUMENT_NUMBER = 64  # sanity bound, not a statutory value
# (section, list of documents, document number key, document type) read from ``data.docdata``
GSTR2B_SECTIONS: tuple[tuple[str, str, str, DocumentType], ...] = (
    ("b2b", "inv", "inum", "invoice"),
    ("cdnr", "nt", "ntnum", "credit_note"),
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


@dataclass(frozen=True)
class TaxDocument:
    """One register row or one GSTR-2B document; ``amounts`` are positive for credit notes too."""

    gstin: str
    number: str
    document_type: DocumentType
    date: date
    amounts: Amounts
    document_id: str
    locator: str  # ``line:<n>`` or an RFC 6901 JSON Pointer
    itc_available: bool = True  # GSTR-2B ``itcavl``; always True for a register row

    @property
    def sign(self) -> int:
        """A credit note reduces ITC."""
        return -1 if self.document_type == "credit_note" else 1

    @property
    def signed_itc(self) -> Decimal:
        return self.sign * self.amounts.itc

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


# -- Purchase register (CSV) ----------------------------------------------------------------------


def register_money(value: str, where: str) -> Decimal:
    amount = read_amount(value.strip(), REGISTER_MONEY)
    if amount is None:
        raise UnreadableDocument(f"{where}: a money value is not a plain non-negative amount")
    return amount.quantize(CENT)  # the pattern allows at most two decimals, so this never rounds


def read_purchase_register(raw: bytes, document_id: str) -> list[TaxDocument]:
    """Every row of a purchase register CSV, with ``line:<n>`` locators (header = line 1)."""
    check_size(raw)
    try:
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, None)
        if header is None or tuple(cell.strip() for cell in header) != PURCHASE_REGISTER_HEADER:
            raise UnreadableDocument("line 1: not the purchase register header")
        rows: list[TaxDocument] = []
        end = reader.line_num
        for row in reader:
            line, end = end + 1, reader.line_num
            if not row:
                continue
            where = f"line {line}"
            if len(row) != len(PURCHASE_REGISTER_HEADER):
                raise UnreadableDocument(f"{where}: wrong number of columns")
            gstin, _name, kind, number, when, _pos, taxable, igst, cgst, sgst, cess, _total = row
            if kind.strip() not in REGISTER_TYPES:
                raise UnreadableDocument(f"{where}: Document Type is neither Invoice nor Credit Note")
            money = [register_money(v, where) for v in (taxable, igst, cgst, sgst, cess)]
            rows.append(
                TaxDocument(
                    gstin=_gstin(gstin, where),
                    number=_number(number, where),
                    document_type=REGISTER_TYPES[kind.strip()],
                    date=parse_dmy(when, where),
                    amounts=Amounts(*money),
                    document_id=document_id,
                    locator=line_locator(line),
                )
            )
    except (UnicodeDecodeError, csv.Error):
        raise UnreadableDocument("the file is not a well-formed UTF-8 CSV") from None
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


def read_gstr2b(raw: bytes) -> Gstr2b:
    """The statement's ``data.rtnprd`` (MMYYYY), ``data.docdata`` and ``data.gstin`` (whose statement
    it is; see :func:`own_gstin`); numbers parsed as Decimal."""
    check_size(raw)
    try:
        value = json.loads(raw, parse_float=Decimal, parse_int=Decimal, parse_constant=_reject_constant)
    except (ValueError, RecursionError):  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise UnreadableDocument("the file is not valid JSON") from None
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


def _gstr2b_document(
    item: Any, gstin: str, document_type: DocumentType, number_key: str, document_id: str, where: str
) -> TaxDocument:
    if not isinstance(item, dict):
        raise UnreadableDocument(f"{where}: not an object")
    if document_type == "credit_note" and item.get("typ") != "C":
        raise UnreadableDocument(f"{where}/typ: only credit notes (typ C) are supported")
    itcavl = item.get("itcavl")
    if itcavl not in ("Y", "N"):
        raise UnreadableDocument(f"{where}/itcavl: neither Y nor N")
    money = [_json_money(item, key, where) for key in ("txval", *TAX_HEADS)]
    return TaxDocument(
        gstin=gstin,
        number=_number(item.get(number_key), f"{where}/{number_key}"),
        document_type=document_type,
        date=parse_dmy(item.get("dt"), f"{where}/dt"),
        amounts=Amounts(*money),
        document_id=document_id,
        locator=where,
        itc_available=itcavl == "Y",
    )


def gstr2b_documents(statement: Gstr2b, document_id: str) -> list[TaxDocument]:
    """B2B invoices then B2B credit notes, each with its RFC 6901 pointer into the statement."""
    for key, section in statement.docdata.items():
        if key not in {name for name, *_ in GSTR2B_SECTIONS} and section not in ([], {}, None):
            raise UnreadableDocument("/data/docdata: has a section other than b2b and cdnr")
    found: list[TaxDocument] = []
    for section, items_key, number_key, document_type in GSTR2B_SECTIONS:
        base = f"/data/docdata/{section}"
        for i, supplier in enumerate(_json_list(statement.docdata, section, "/data/docdata")):
            if not isinstance(supplier, dict):
                raise UnreadableDocument(f"{base}/{i}: not an object")
            gstin = _gstin(supplier.get("ctin"), f"{base}/{i}/ctin")
            for j, item in enumerate(_json_list(supplier, items_key, f"{base}/{i}")):
                where = f"{base}/{i}/{items_key}/{j}"
                found.append(_gstr2b_document(item, gstin, document_type, number_key, document_id, where))
    return found
