"""Bank statement CSV, India net-banking layout (tests/golden/in-reco-2026q2/README.md).

Header ``Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance``; dates
DD/MM/YYYY. Each line's signed amount is Deposit Amt. - Withdrawal Amt. (+ into the account).

The file is untrusted: narrations and references are free text and are never read here, only the
date and amount columns. A line whose date or amounts are not exact makes the whole statement
unreadable (a dropped line would turn into a false mismatch).
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.document_formats import BANK_CSV_HEADERS
from app.reconcile.bank_money import UnreadableAmount, parse_amount

INDIA_HEADER = BANK_CSV_HEADERS[0]
_DATE, _WITHDRAWAL, _DEPOSIT, _BALANCE = (
    INDIA_HEADER.index(name) for name in ("Date", "Withdrawal Amt.", "Deposit Amt.", "Closing Balance")
)


class UnreadableStatement(ValueError):
    """The bytes are not a readable India-layout bank statement."""


@dataclass(frozen=True)
class StatementLine:
    line: int  # 1-based physical line in the file; the header is line 1
    date: date
    amount: Decimal  # signed: + into the account, - out
    closing_balance: Decimal
    balance_only: bool = False  # neither a withdrawal nor a deposit: an opening or closing balance row


def parse_statement(raw: bytes) -> list[StatementLine]:
    """Every dated row of an India-layout statement, in file order."""
    try:
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, None)
        if header is None or tuple(cell.strip() for cell in header) != INDIA_HEADER:
            raise UnreadableStatement("not the India bank statement layout")
        lines: list[StatementLine] = []
        start = reader.line_num + 1
        for row in reader:
            if any(cell.strip() for cell in row):
                lines.append(_line(start, row))
            start = reader.line_num + 1
    except (UnicodeDecodeError, csv.Error, UnreadableAmount) as exc:
        raise UnreadableStatement(type(exc).__name__) from exc
    return lines


def _line(number: int, row: list[str]) -> StatementLine:
    if len(row) != len(INDIA_HEADER):
        raise UnreadableStatement(f"line {number} does not have the header's columns")
    try:
        when = datetime.strptime(row[_DATE].strip(), "%d/%m/%Y").date()
    except ValueError as exc:
        raise UnreadableStatement(f"line {number} has no DD/MM/YYYY date") from exc
    withdrawal = parse_amount(row[_WITHDRAWAL], blank_is_zero=True)
    deposit = parse_amount(row[_DEPOSIT], blank_is_zero=True)
    if withdrawal < 0 or deposit < 0:
        raise UnreadableStatement(f"line {number} has a negative withdrawal or deposit")
    balance = parse_amount(row[_BALANCE])
    return StatementLine(
        number, when, deposit - withdrawal, balance, balance_only=not (withdrawal or deposit)
    )
