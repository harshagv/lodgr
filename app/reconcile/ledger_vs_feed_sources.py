"""The two sides of the Australian ledger-vs-feed reconciliation (ISS-0012, ISS-0107), parsed into typed lines.

Bank side: a bank statement CSV in Lodgr's Australia layout (``Date,Description,Debit,Credit,Balance``,
dates DD/MM/YYYY; tests/golden/au-reco-2026q1/README.md). Xero side: the body the ``xero`` connector
returns for an organisation: ``BankAccount``, ``Accounts`` and ``BankTransactions`` in the Xero
Accounting API shape, plus ``StatementLines``, which is Lodgr's simulator shape for the bank feed
(Xero's BankTransactions endpoint does not expose feeds; a live feed path needs its own design). An
organisation with several bank accounts has ``BankAccounts`` (a list) instead of ``BankAccount``, and
each feed line names its account in ``BankAccountID`` (ISS-0016).

Every amount is a ``Decimal`` held exactly to the cent. Anything that is not in the expected shape,
not a date in the expected format or not an exact amount to the cent raises :class:`MalformedSource`,
so the caller reports the input as unknown instead of reconciling part of it or guessing a figure.
Descriptions, payees and references are never read: text in a source never changes a result.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.reconcile.shared import money as money
from app.reconcile.shared import read_amount, to_cents

AU_BANK_HEADER = ("Date", "Description", "Debit", "Credit", "Balance")
# A CSV amount: digits, optionally with thousands separators, at most two decimals.
_CSV_AMOUNT = re.compile(r"^-?(\d{1,3}(,\d{3})+|\d+)(\.\d{1,2})?$")


class MalformedSource(ValueError):
    """A source is not in the shape this reconciliation reads; its figures are unknown."""


class BankAccountNotSettled(MalformedSource):
    """Which of the organisation's bank accounts to read is not settled: it has several and none was
    named, or the named one is not among them."""


def _exact(amount: Decimal) -> Decimal:
    """``amount`` held to the cent; one that is not finite, not exact to the cent or too large for
    Decimal arithmetic is malformed."""
    try:
        cents = to_cents(amount)
    except InvalidOperation:
        cents = None
    if cents is None:
        raise MalformedSource("an amount is not exact to the cent")
    return cents


def _csv_amount(cell: str, *, signed: bool = False) -> Decimal | None:
    """A CSV money cell; None when blank."""
    text = cell.strip()
    if not text:
        return None
    amount = read_amount(text, _CSV_AMOUNT)
    if amount is None or (text.startswith("-") and not signed):
        raise MalformedSource("a statement amount is not a plain amount")
    return _exact(amount)


def _json_amount(value: Any) -> Decimal:
    """A JSON number (Xero sends amounts as numbers) exact to the cent."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise MalformedSource("a Xero amount is not a number")
    return _exact(Decimal(str(value)))


def _text(record: Mapping[str, Any], key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise MalformedSource(f"a Xero record has no {key}")
    return value


def _iso_date(record: Mapping[str, Any], key: str) -> date:
    try:
        return date.fromisoformat(_text(record, key))
    except ValueError as exc:
        raise MalformedSource(f"a Xero {key} is not an ISO date") from exc


def _records(body: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    value = body.get(key)
    if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
        raise MalformedSource(f"the Xero response has no {key} list")
    return value


# -- Bank statement --------------------------------------------------------------------------------


@dataclass(frozen=True)
class StatementLine:
    """One row of a bank statement; ``amount`` is signed (+ into the account, - out)."""

    document_id: str
    line: int  # 1-based physical line in the CSV; the header is line 1
    date: date
    amount: Decimal
    balance: Decimal | None
    balance_only: bool = False  # it moves nothing: an opening or closing balance row, not a line


def parse_statement(document_id: str, raw: bytes) -> list[StatementLine]:
    """Every row of an Australia-layout bank statement CSV (signed = Credit - Debit). One with neither an amount
    nor a balance makes it unreadable: it may be a payment whose amount is lost."""
    try:
        reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        header = next(reader, None)
        if header is None or tuple(cell.strip() for cell in header) != AU_BANK_HEADER:
            raise MalformedSource("the statement is not in the Australia layout")
        lines: list[StatementLine] = []
        start = reader.line_num + 1
        for row in reader:
            first, start = start, reader.line_num + 1
            if not any(cell.strip() for cell in row):
                continue
            if len(row) != len(AU_BANK_HEADER):
                raise MalformedSource("a statement row does not have five columns")
            day, _description, debit_cell, credit_cell, balance_cell = row
            debit, credit = _csv_amount(debit_cell), _csv_amount(credit_cell)
            balance = _csv_amount(balance_cell, signed=True)
            if debit is None and credit is None and balance is None:
                raise MalformedSource("a statement row has neither an amount nor a balance")
            try:
                posted = datetime.strptime(day.strip(), "%d/%m/%Y").date()
            except ValueError as exc:
                raise MalformedSource("a statement date is not DD/MM/YYYY") from exc
            lines.append(
                StatementLine(
                    document_id=document_id,
                    line=first,
                    date=posted,
                    amount=(credit or Decimal(0)) - (debit or Decimal(0)),
                    balance=balance,
                    balance_only=not (debit or credit),
                )
            )
    except (UnicodeDecodeError, csv.Error) as exc:
        raise MalformedSource("the statement is not a readable CSV") from exc
    return lines


# -- Xero ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FeedLine:
    """One bank feed line (simulator ``StatementLines``); ``amount`` is signed."""

    id: str
    date: date
    amount: Decimal


@dataclass(frozen=True)
class TaxLine:
    """One line item of a bank transaction: where it is coded, the GST it carries and its
    ``LineAmount`` (None when Xero sent none; reconciliation does not need it, the BAS does)."""

    index: int
    account_code: str | None
    tax_type: str | None
    tax_amount: Decimal
    line_amount: Decimal | None


@dataclass(frozen=True)
class BankTransaction:
    """An AUTHORISED bank transaction; ``amount`` is +Total for RECEIVE types, -Total for SPEND types.

    ``kind`` is Xero's ``Type`` as sent (RECEIVE, SPEND, RECEIVE-OVERPAYMENT, ...);
    ``line_amount_types`` and ``currency`` are Xero's ``LineAmountTypes`` and ``CurrencyCode``, None
    when absent.
    """

    id: str
    date: date
    amount: Decimal
    lines: tuple[TaxLine, ...]
    kind: str
    line_amount_types: str | None
    currency: str | None


@dataclass(frozen=True)
class XeroBank:
    """One organisation's bank account as Xero holds it.

    ``currency`` is the account's ``CurrencyCode`` as sent, None when Xero sent none (never assumed).
    """

    currency: str | None
    account_tax_types: Mapping[str, str]  # account Code -> the account's default TaxType
    feed: tuple[FeedLine, ...]
    transactions: tuple[BankTransaction, ...]  # AUTHORISED, on this bank account only
    other_account_dates: tuple[date, ...]  # dates of AUTHORISED transactions on other bank accounts


def _optional_text(record: Mapping[str, Any], key: str) -> str | None:
    value = record.get(key)
    return value if isinstance(value, str) and value.strip() else None


def _optional_amount(record: Mapping[str, Any], key: str) -> Decimal | None:
    value = record.get(key)
    return None if value is None else _json_amount(value)


def _sign(kind: str) -> int:
    if kind.startswith("RECEIVE"):
        return 1
    if kind.startswith("SPEND"):
        return -1
    raise MalformedSource("a Xero bank transaction Type is neither RECEIVE nor SPEND")


def _transaction(record: Mapping[str, Any]) -> BankTransaction:
    items = _records(record, "LineItems")
    kind = _text(record, "Type")
    return BankTransaction(
        id=_text(record, "BankTransactionID"),
        date=_iso_date(record, "Date"),
        amount=_sign(kind) * _json_amount(record.get("Total")),
        lines=tuple(
            TaxLine(
                index=i,
                account_code=_optional_text(item, "AccountCode"),
                tax_type=_optional_text(item, "TaxType"),
                tax_amount=_json_amount(item.get("TaxAmount")),
                line_amount=_optional_amount(item, "LineAmount"),
            )
            for i, item in enumerate(items)
        ),
        kind=kind,
        line_amount_types=_optional_text(record, "LineAmountTypes"),
        currency=_optional_text(record, "CurrencyCode"),
    )


def _unique(ids: list[str]) -> None:
    if len(ids) != len(set(ids)):
        raise MalformedSource("the Xero response repeats an id")


def _bank_accounts(body: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The organisation's bank accounts: the ``BankAccounts`` list, or the one ``BankAccount``."""
    single = body.get("BankAccount")
    if body.get("BankAccounts") is None:
        if not isinstance(single, dict):
            raise MalformedSource("the Xero response has no BankAccount")
        return [single]
    accounts = _records(body, "BankAccounts")
    if single is not None or not accounts:
        raise MalformedSource("the Xero response has no BankAccounts, or a BankAccount as well")
    _unique([_text(a, "AccountID") for a in accounts])
    _unique([code for a in accounts if (code := _optional_text(a, "Code")) is not None])
    return accounts


def _select_account(accounts: list[Mapping[str, Any]], code: str | None) -> Mapping[str, Any]:
    """The account whose ``Code`` is ``code``; with no ``code``, the only account there is."""
    if code is not None:
        accounts = [a for a in accounts if a.get("Code") == code]
    if len(accounts) != 1:
        raise BankAccountNotSettled("the bank account to read is not named, or is not in Xero")
    return accounts[0]


def parse_xero(body: Mapping[str, Any], bank_account: str | None = None) -> XeroBank:
    """The bank account's feed lines, its AUTHORISED transactions and the chart's default tax types.

    ``bank_account`` is the ``Code`` of the account to read. Without it the organisation's only bank
    account is read; :class:`BankAccountNotSettled` when it has several, or none with that code.
    Feed lines of another account are dropped. With several accounts a feed line must name its own.

    Transactions in any other status (DELETED, VOIDED) do not count and are not read further.
    AUTHORISED transactions on another bank account are not read either; only their dates are kept
    (``other_account_dates``), so a caller that needs the whole organisation can tell they exist.
    """
    accounts = _bank_accounts(body)
    account = _select_account(accounts, bank_account)
    account_id = _text(account, "AccountID")

    tax_types: dict[str, str] = {}
    for chart_account in _records(body, "Accounts"):
        code = _optional_text(chart_account, "Code")
        if code is not None:
            if code in tax_types:
                raise MalformedSource("the Xero chart of accounts repeats an account code")
            tax_types[code] = _text(chart_account, "TaxType")

    feed = tuple(
        FeedLine(
            id=_text(line, "StatementLineID"),
            date=_iso_date(line, "PostedDate"),
            amount=_json_amount(line.get("Amount")),
        )
        for line in _records(body, "StatementLines")
        if (len(accounts) == 1 and "BankAccountID" not in line) or _text(line, "BankAccountID") == account_id
    )

    transactions: list[BankTransaction] = []
    other_account_dates: list[date] = []
    for record in _records(body, "BankTransactions"):
        if _text(record, "Status") != "AUTHORISED":
            continue
        on_account = record.get("BankAccount")
        if not isinstance(on_account, dict):
            raise MalformedSource("a Xero bank transaction has no BankAccount")
        if _text(on_account, "AccountID") == account_id:
            transactions.append(_transaction(record))
        else:
            other_account_dates.append(_iso_date(record, "Date"))

    _unique([f.id for f in feed])
    _unique([t.id for t in transactions])
    return XeroBank(
        currency=_optional_text(account, "CurrencyCode"),
        account_tax_types=tax_types,
        feed=feed,
        transactions=tuple(transactions),
        other_account_dates=tuple(other_account_dates),
    )
