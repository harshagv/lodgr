"""Tally XML vouchers, from an uploaded export or the ``tally`` connector.

Format: an ``ENVELOPE`` with ``VOUCHER`` elements at any depth, each with ``DATE`` (YYYYMMDD), ``PARTYLEDGERNAME``,
``NARRATION`` and ledger lines (``ALLLEDGERENTRIES.LIST`` or ``LEDGERENTRIES.LIST``) holding
``LEDGERNAME`` and ``AMOUNT``. Tally writes a debit as a negative ``AMOUNT``
(https://help.tallysolutions.com/sample-xml/), so money into a bank ledger is ``-AMOUNT``. Which envelope is an export
is decided where Intake decides it (``app.document_formats.is_tally_xml``).

The XML is untrusted: it is parsed only by :mod:`app.xml_files`, with DTDs forbidden (no entities), and
narrations and party names are compared as opaque strings, never interpreted. A word that Tally reserves begins with
U+FFFD there ("\ufffd Primary"), so it is never the same as a name that the firm made up ("Primary"; ISS-0118).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import quote
from xml.etree.ElementTree import Element

import httpx

from app.config import Settings
from app.connectors import Connector, ConnectorNotVerified
from app.document_formats import Content, is_tally_xml
from app.reconcile.bank_money import UnreadableAmount, parse_amount

LEDGER_LINES = ("ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST")


class UnreadableExport(ValueError):
    """The bytes are not a readable Tally XML export."""


class TallyUnavailable(RuntimeError):
    """The tally connector could not supply an export."""


@dataclass(frozen=True)
class BankVoucher:
    """A voucher with at least one line on the bank ledger, seen from the bank's side."""

    position: int  # 1-based position of the VOUCHER element in the file
    date: date
    amount: Decimal  # signed: + into the bank (-(sum of the bank ledger lines' AMOUNT))
    party: str
    narration: str


def _text(element: Element, tag: str) -> str:
    return (element.findtext(tag) or "").strip()


def bank_vouchers(raw: bytes, bank_ledger: str) -> list[BankVoucher]:
    """Every voucher of the export that touches ``bank_ledger`` (exact name), in file order."""
    content = Content(raw)
    root = content.xml
    if root is None or not is_tally_xml(content):
        raise UnreadableExport("not a Tally XML export")
    found: list[BankVoucher] = []
    for position, voucher in enumerate(root.iter("VOUCHER"), start=1):
        lines = [line for tag in LEDGER_LINES for line in voucher.findall(tag)]
        bank_lines = [line for line in lines if _text(line, "LEDGERNAME") == bank_ledger]
        if not bank_lines:
            continue
        try:
            when = datetime.strptime(_text(voucher, "DATE"), "%Y%m%d").date()
            amount = -sum((parse_amount(line.findtext("AMOUNT")) for line in bank_lines), Decimal("0.00"))
        except (ValueError, UnreadableAmount) as exc:
            raise UnreadableExport(f"voucher {position} has no readable date or bank amount") from exc
        found.append(
            BankVoucher(
                position, when, amount, _text(voucher, "PARTYLEDGERNAME"), _text(voucher, "NARRATION")
            )
        )
    return found


def fetch_export(settings: Settings, company: str) -> bytes:
    """The company's Tally export from the ``tally`` connector (the simulator in demo and test).

    Raises ConnectorNotVerified where the connector must refuse (production), and TallyUnavailable
    when it cannot be reached or does not return an export.
    """
    connector = Connector("tally", settings)
    connector.base_url()  # refuses (ConnectorNotVerified) before any call where it may not act
    try:
        body = connector.get_json(f"/companies/{quote(company, safe='')}/ledgers")
    except (httpx.HTTPError, ValueError, ConnectorNotVerified) as exc:
        raise TallyUnavailable(type(exc).__name__) from exc
    export = body.get("export_xml")
    if not isinstance(export, str) or not export:
        raise TallyUnavailable("no export_xml in the response")
    return export.encode("utf-8", "surrogatepass")  # half of a character is for the reader to refuse
