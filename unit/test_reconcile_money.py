"""Unit tests for the money and lineage helpers every reconcile kind shares (ISS-0018).

Each kind keeps its own rule for what a source cell may look like (signs, grouping commas, JSON
numbers); these tests pin that every kind turns an amount it accepts into the same exact Decimal,
formats it the same way, never rounds and never takes a float as money.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from app.reconcile import bank, bank_money, gstr2b_itc, ledger_vs_feed, ledger_vs_feed_sources
from app.reconcile.bank_money import UnreadableAmount, parse_amount
from app.reconcile.gstr2b_documents import (
    Amounts,
    TaxDocument,
    UnreadableDocument,
    _json_money,
    register_money,
)
from app.reconcile.ledger_vs_feed_sources import MalformedSource, _csv_amount, _json_amount
from app.reconcile.shared import (
    CENT,
    InexactAmount,
    connector_ref,
    document_ref,
    line_locator,
    money,
    read_amount,
    to_cents,
)

FORMATTERS: dict[str, Callable[[Decimal], str]] = {
    "bank_money": bank_money.money,
    "bank": bank.money,
    "gstr2b_itc": gstr2b_itc.money,
    "ledger_vs_feed": ledger_vs_feed.money,
    "ledger_vs_feed_sources": ledger_vs_feed_sources.money,
}


def bank_cell(text: str) -> Decimal:
    return parse_amount(text)


def register_cell(text: str) -> Decimal:
    return register_money(text, "line 2")


def au_csv_cell(text: str) -> Decimal:
    amount = _csv_amount(text, signed=True)
    assert amount is not None
    return amount


def gstr2b_json(text: str) -> Decimal:
    return _json_money({"txval": Decimal(text)}, "txval", "/data")  # as read with parse_float=Decimal


def xero_json(text: str) -> Decimal:
    return _json_amount(float(text))  # Xero amounts arrive as JSON numbers


TEXT_READERS: dict[str, tuple[Callable[[str], Decimal], type[ValueError]]] = {
    "bank": (bank_cell, UnreadableAmount),
    "gstr2b_register": (register_cell, UnreadableDocument),
    "ledger_vs_feed_csv": (au_csv_cell, MalformedSource),
}
READERS: dict[str, Callable[[str], Decimal]] = {
    **{name: reader for name, (reader, _) in TEXT_READERS.items()},
    "gstr2b_json": gstr2b_json,
    "xero_json": xero_json,
}


# -- every kind, one helper -----------------------------------------------------------------------


def test_every_kind_uses_the_shared_money_helper() -> None:
    cases = {
        Decimal("-22420.5"): "-22420.50",
        Decimal("1234.50"): "1234.50",
        Decimal("7"): "7.00",
        Decimal("1E+5"): "100000.00",
        Decimal("0"): "0.00",
        Decimal("-0.00"): "0.00",
    }
    for name, fmt in FORMATTERS.items():
        assert fmt is money, name
        assert {value: fmt(value) for value in cases} == cases, name
        for inexact in (Decimal("1.005"), Decimal("NaN")):
            with pytest.raises(InexactAmount):
                fmt(inexact)
        with pytest.raises(TypeError):
            fmt(1.5)  # type: ignore[arg-type]


@pytest.mark.parametrize(("text", "exact"), [("1234.50", "1234.50"), ("0.5", "0.50"), ("7", "7.00")])
def test_every_kind_reads_an_amount_it_accepts_to_the_same_decimal(text: str, exact: str) -> None:
    read = {name: reader(text) for name, reader in READERS.items()}
    assert set(read.values()) == {Decimal(exact)}
    # the kinds that hold amounts to the cent hold them with exactly two decimals
    assert {
        name: value.as_tuple().exponent for name, value in read.items() if name != "bank"
    } == dict.fromkeys(set(READERS) - {"bank"}, -2)


@pytest.mark.parametrize("text", ["1.005", "1e3", "NaN", "Infinity", "Rs 10", "12.3.4", "1,000.005", "0x10"])
def test_no_text_reader_rounds_or_guesses(text: str) -> None:
    for name, (reader, unreadable) in TEXT_READERS.items():
        with pytest.raises(unreadable):
            reader(text)
            pytest.fail(name)


def test_each_kinds_own_cell_rule_stays_explicit() -> None:
    # grouping commas: only the Australian statement layout writes them
    assert au_csv_cell("1,234.50") == Decimal("1234.50")
    with pytest.raises(UnreadableAmount):
        bank_cell("1,234.50")
    with pytest.raises(UnreadableDocument):
        register_cell("1,234.50")
    # signs: India bank cells and AU balances are signed; a register amount or AU debit never is
    assert bank_cell("-5.00") == Decimal("-5.00")
    assert au_csv_cell("-5.00") == Decimal("-5.00")
    with pytest.raises(MalformedSource):
        _csv_amount("-5.00")
    with pytest.raises(UnreadableDocument):
        register_cell("-5.00")
    # the register bounds an amount to 15 digits; the bank layout does not
    assert bank_cell("1" * 16) == Decimal("1" * 16)
    with pytest.raises(UnreadableDocument):
        register_cell("1" * 16)


@pytest.mark.parametrize(
    "value", [1.5, 1, True, "1.50", None, Decimal("1.005"), Decimal("-1.00"), Decimal(10) ** 15]
)
def test_gstr2b_json_takes_only_an_exact_non_negative_decimal(value: Any) -> None:
    with pytest.raises(UnreadableDocument):
        _json_money({"igst": value}, "igst", "/data")


def test_gstr2b_json_negative_zero_is_zero() -> None:
    assert str(_json_money({"igst": Decimal("-0")}, "igst", "/data")) == "0.00"


@pytest.mark.parametrize(
    "value", [True, "1.50", None, 0.001, float("inf"), float("nan"), 1e300, Decimal("1.50")]
)
def test_xero_json_takes_only_a_number_exact_to_the_cent(value: Any) -> None:
    with pytest.raises(MalformedSource):
        _json_amount(value)


def test_xero_json_number_is_read_from_its_shortest_repr() -> None:
    assert (_json_amount(0.1), _json_amount(-4202), _json_amount(1e16)) == (
        Decimal("0.10"),
        Decimal("-4202.00"),
        Decimal("10000000000000000.00"),
    )


# -- the primitives -------------------------------------------------------------------------------


def test_to_cents_never_rounds() -> None:
    assert to_cents(Decimal("2.5")) == Decimal("2.50") and to_cents(Decimal("2.5")).as_tuple().exponent == -2  # type: ignore[union-attr]
    assert to_cents(Decimal("1.005")) is None
    assert to_cents(Decimal("0.001")) is None
    assert to_cents(Decimal("NaN")) is None
    assert Decimal("0.01") == CENT


def test_read_amount_needs_the_whole_pattern_and_drops_grouping_commas() -> None:
    pattern = ledger_vs_feed_sources._CSV_AMOUNT
    assert read_amount("1,234,567.89", pattern) == Decimal("1234567.89")
    assert read_amount("1,23,456.00", pattern) is None  # Indian grouping is not this layout's
    assert read_amount("12 34", pattern) is None


# -- lineage --------------------------------------------------------------------------------------


def test_lineage_entries_keep_their_shape() -> None:
    assert list(document_ref("d1", line_locator(9)).items()) == [("document_id", "d1"), ("locator", "line:9")]
    assert list(connector_ref("xero", "BankTransactions/t1").items()) == [
        ("connector", "xero"),
        ("locator", "BankTransactions/t1"),
    ]


def test_gstr2b_documents_point_at_their_line_or_pointer() -> None:
    zero = Decimal("0.00")
    note = TaxDocument(
        gstin="27AAAAA0000A1Z5",
        number="CN-1",
        document_type="credit_note",
        date=date(2026, 9, 5),
        amounts=Amounts(Decimal("100.00"), zero, zero, zero, zero),
        document_id="doc",
        locator=line_locator(4),
    )
    assert note.lineage() == {"document_id": "doc", "locator": "line:4"}
    # a credit note with no tax reduces ITC by zero, written "0.00" like every other zero
    entry = gstr2b_itc.entry(gstr2b_itc.Pair("missing_in_gstr2b", note, None))
    assert (entry["amount"], entry["lineage"]) == ("0.00", [{"document_id": "doc", "locator": "line:4"}])
