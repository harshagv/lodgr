"""Unit tests for the India bank reconciliation internals (ISS-0010): statement and Tally parsing,
money formatting, the matching order and the unknown / refused paths.

The end-to-end behaviour against golden in-reco-2026q2 is tested in
tests/scenarios/in/test_bank_reco_in.py; these cover the edges the golden data does not reach.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.agents.base import AgentContext
from app.config import Settings
from app.reconcile import bank
from app.reconcile.bank import BankLine, BookEntry, match, reconcile_entries
from app.reconcile.bank_money import UnreadableAmount, money, parse_amount
from app.reconcile.bank_statement_in import UnreadableStatement, parse_statement
from app.reconcile.tally import BankVoucher, UnreadableExport, bank_vouchers
from app.schemas import Outcome
from app.task_types import ReconcileRequested
from app.tenant_data import ClientFacts, DocumentInfo
from unit.conftest import make_settings

HEADER = "Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
LEDGER = "ZZZ Bank Current Account"


def statement(*rows: str) -> bytes:
    return (HEADER + "".join(f"{r}\n" for r in rows)).encode()


def voucher(day: str, amount: str, *, ledger: str = LEDGER, party: str = "P", narration: str = "N") -> str:
    return (
        f"<TALLYMESSAGE><VOUCHER><DATE>{day}</DATE><PARTYLEDGERNAME>{party}</PARTYLEDGERNAME>"
        f"<NARRATION>{narration}</NARRATION>"
        f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{party}</LEDGERNAME><AMOUNT>0.00</AMOUNT>"
        f"</ALLLEDGERENTRIES.LIST>"
        f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{ledger}</LEDGERNAME><AMOUNT>{amount}</AMOUNT>"
        f"</ALLLEDGERENTRIES.LIST></VOUCHER></TALLYMESSAGE>"
    )


def export(*vouchers: str) -> bytes:
    body = "".join(vouchers)
    return (
        "<ENVELOPE><HEADER><TALLYREQUEST>Import</TALLYREQUEST></HEADER>"
        f"<BODY><DATA>{body}</DATA></BODY></ENVELOPE>"
    ).encode()


# -- money ----------------------------------------------------------------------------------------


def test_money_is_exact_and_never_negative_zero() -> None:
    assert money(Decimal("-22420.5")) == "-22420.50"
    assert money(Decimal("-0.00")) == "0.00"
    with pytest.raises(ValueError):
        money(Decimal("1.005"))


@pytest.mark.parametrize("cell", ["1,18,000.00", "1.005", "1e3", "NaN", "Rs 10", "", "12.3.4"])
def test_inexact_amounts_are_unreadable(cell: str) -> None:
    with pytest.raises(UnreadableAmount):
        parse_amount(cell)


def test_blank_cell_is_zero_only_where_allowed() -> None:
    assert parse_amount(" ", blank_is_zero=True) == 0
    assert parse_amount("-45.5") == Decimal("-45.5")


# -- statement CSV --------------------------------------------------------------------------------


def test_statement_lines_are_signed_and_keep_physical_line_numbers() -> None:
    raw = statement(
        '03/07/2026,"NEFT CR\nsecond line, with comma",REF,03/07/2026,,118000.00,618000.00',
        "",
        "07/07/2026,CHQ PAID,000101,07/07/2026,45000.00,,573000.00",
    )
    lines = parse_statement(raw)
    assert [(x.line, x.date, x.amount, x.closing_balance) for x in lines] == [
        (2, date(2026, 7, 3), Decimal("118000.00"), Decimal("618000.00")),
        (5, date(2026, 7, 7), Decimal("-45000.00"), Decimal("573000.00")),
    ]


@pytest.mark.parametrize(
    "raw",
    [
        b"Date,Description,Debit,Credit,Balance\n03/07/2026,X,1.00,,1.00\n",  # Australia layout
        statement("2026-07-03,X,R,03/07/2026,,1.00,1.00"),  # not DD/MM/YYYY
        statement("03/07/2026,X,R,03/07/2026,,1,000.00,1.00"),  # unquoted grouping comma: ragged
        statement("03/07/2026,X,R,03/07/2026,,-1.00,1.00"),  # negative deposit
        statement("03/07/2026,X,R,03/07/2026,,1.001,1.00"),  # sub-paisa
        b"\xff\xfe not utf-8",
    ],
)
def test_unreadable_statements_are_refused_not_guessed(raw: bytes) -> None:
    with pytest.raises(UnreadableStatement):
        parse_statement(raw)


# -- Tally XML ------------------------------------------------------------------------------------


def test_bank_vouchers_sign_position_and_ledger_filter() -> None:
    journal = voucher("20260731", "12500.00", ledger="Furniture")
    raw = export(voucher("20260703", "-118000.00"), journal, voucher("20260707", "45000.00"))
    found = bank_vouchers(raw, LEDGER)
    assert [(v.position, v.date, v.amount) for v in found] == [
        (1, date(2026, 7, 3), Decimal("118000.00")),
        (3, date(2026, 7, 7), Decimal("-45000.00")),
    ]


def test_ledgerentries_list_is_read_too() -> None:
    raw = export(voucher("20260703", "-10.00").replace("ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST"))
    assert [v.amount for v in bank_vouchers(raw, LEDGER)] == [Decimal("10.00")]


@pytest.mark.parametrize(
    "raw",
    [
        export(voucher("3 July", "-10.00")),
        export(voucher("20260703", "ten")),
        b"<ENVELOPE><BODY/></ENVELOPE>",
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><ENVELOPE><HEADER><TALLYREQUEST>I'
        b"</TALLYREQUEST></HEADER><VOUCHER>&a;</VOUCHER></ENVELOPE>",
        b"not xml",
    ],
)
def test_unreadable_exports_are_refused(raw: bytes) -> None:
    with pytest.raises(UnreadableExport):
        bank_vouchers(raw, LEDGER)


# -- matching -------------------------------------------------------------------------------------


def line(n: int, day: int, amount: str, closing: str = "0.00") -> BankLine:
    ref = {"document_id": "s", "locator": f"line:{n}"}
    return BankLine(ref, date(2026, 7, day), Decimal(amount), Decimal(closing))


def book(n: int, day: int, amount: str, party: str = "P", narration: str = "N") -> BookEntry:
    v = BankVoucher(n, date(2026, 7, day), Decimal(amount), party, narration)
    return BookEntry({"document_id": "t", "locator": f"voucher:{n}"}, v)


def categories(lines: list[BankLine], books: list[BookEntry]) -> list[tuple[str, str, list[str]]]:
    _, mismatches = match(lines, books)
    return [
        (m.category, money(m.amount), [s.lineage["locator"] for s in (m.book, m.line) if s])
        for m in mismatches
    ]


def test_timing_window_is_one_to_seven_days_after_the_book() -> None:
    lines = [line(2, 9, "-10.00"), line(3, 20, "-20.00"), line(4, 1, "-30.00")]
    books = [book(1, 2, "-10.00"), book(2, 12, "-20.00"), book(3, 2, "-30.00")]
    assert categories(lines, books) == [
        ("missing_in_books", "-30.00", ["line:4"]),  # bank before the book: not timing
        ("timing_difference", "-10.00", ["voucher:1", "line:2"]),  # 7 days
        ("missing_in_bank", "-30.00", ["voucher:3"]),
        ("missing_in_bank", "-20.00", ["voucher:2"]),  # 8 days: not timing
        ("missing_in_books", "-20.00", ["line:3"]),
    ]


def test_amount_mismatch_needs_a_single_candidate_each_side_in_one_direction() -> None:
    single = categories([line(2, 5, "45000.00")], [book(1, 5, "54000.00")])
    assert single == [("amount_mismatch", "-9000.00", ["voucher:1", "line:2"])]
    # opposite directions on the same date never pair
    assert [c for c, *_ in categories([line(2, 5, "-45.00")], [book(1, 5, "54.00")])] == [
        "missing_in_bank",
        "missing_in_books",
    ]
    # two book entries left on the date: ambiguous, so nothing is paired
    two = categories([line(2, 5, "40.00")], [book(1, 5, "10.00", "A"), book(2, 5, "20.00", "B")])
    assert sorted(c for c, *_ in two) == ["missing_in_bank", "missing_in_bank", "missing_in_books"]


def test_duplicate_needs_an_identical_exactly_matched_voucher() -> None:
    lines = [line(2, 10, "-25.00")]
    same = categories(lines, [book(1, 10, "-25.00"), book(2, 10, "-25.00")])
    assert same == [("duplicate", "-25.00", ["voucher:2"])]
    other_narration = categories(lines, [book(1, 10, "-25.00"), book(2, 10, "-25.00", narration="M")])
    assert other_narration == [("missing_in_bank", "-25.00", ["voucher:2"])]


def test_totals_explain_the_difference() -> None:
    lines = [line(2, 3, "100.00", "1100.00"), line(3, 4, "-5.00", "1095.00")]
    data = reconcile_entries(lines, [book(1, 3, "100.00"), book(2, 6, "-7.00")])
    assert data["totals"] == {
        "opening_balance_per_bank": "1000.00",
        "closing_balance_per_bank": "1095.00",
        "bank_net_movement": "95.00",
        "books_net_movement": "93.00",
        "timing_difference_total": "0.00",
        "missing_in_books_total": "-5.00",
        "missing_in_bank_total": "-7.00",
        "duplicate_total": "0.00",
        "amount_mismatch_total": "0.00",
        "unexplained_difference": "0.00",
    }
    assert all(m["suggested_fix"] for m in data["mismatches"])


# -- the handler: unknown and refused paths -------------------------------------------------------


class FakeReader:
    """Stands in for TenantReader: one client, documents held in memory."""

    def __init__(self, profile: dict[str, Any] | None, docs: dict[str, tuple[str, bytes]]) -> None:
        self.profile = profile
        self.docs = docs

    def client(self, client_id: str) -> ClientFacts | None:
        return ClientFacts(client_id, "in", self.profile) if client_id == "c" else None

    def documents(self, client_id: str) -> list[DocumentInfo]:
        return [
            DocumentInfo(
                doc_id, client_id, doc_id, "text/plain", len(raw), f"sha-{raw!r}", "portal", doc_type
            )
            for doc_id, (doc_type, raw) in self.docs.items()
        ]

    def document_content(self, client_id: str, document_id: str) -> bytes | None:
        return self.docs[document_id][1] if document_id in self.docs else None


JULY = statement(
    "03/07/2026,X,R,03/07/2026,,100.00,1100.00",
    "05/07/2026,X,R,05/07/2026,7.00,,1093.00",
)
BOOKS = export(voucher("20260703", "-100.00"), voucher("20260705", "7.00"))
PAYLOAD = ReconcileRequested(
    client_id="c", kind="bank", period_start=date(2026, 7, 1), period_end=date(2026, 9, 30)
)


@pytest.fixture
def unit_settings(tmp_path: Path) -> Settings:
    return dataclasses.replace(make_settings(tmp_path), sim_base_url="http://127.0.0.1:9")


def run(settings: Settings, profile: dict[str, Any] | None, docs: dict[str, tuple[str, bytes]]) -> Any:
    ctx = AgentContext("firm", "task", settings, FakeReader(profile, docs))  # type: ignore[arg-type]
    return bank.reconcile(ctx, PAYLOAD)


def test_reconciles_and_counts_a_re_uploaded_statement_once(unit_settings: Settings) -> None:
    docs = {"s1": ("bank_statement", JULY), "s2": ("bank_statement", JULY), "t": ("ledger_export", BOOKS)}
    result = run(unit_settings, {"tally_bank_ledger": LEDGER}, docs)
    assert result.outcome is Outcome.OK, result.summary
    assert result.data["matched_count"] == 2 and result.data["mismatches"] == []
    assert "X" not in result.summary.replace("INR", "")


def test_all_missing_inputs_are_named(unit_settings: Settings) -> None:
    result = run(unit_settings, None, {})
    assert result.outcome is Outcome.UNKNOWN
    assert result.missing == [
        "profile.tally_bank_ledger",
        "document.bank_statement",
        "document.ledger_export",
    ]


@pytest.mark.parametrize(
    ("docs", "missing"),
    [
        ({"s": ("bank_statement", b"garbage"), "t": ("ledger_export", BOOKS)}, ["document:s"]),
        ({"s": ("bank_statement", JULY), "t": ("ledger_export", b"{}")}, ["document:t"]),
        (
            {
                "s": ("bank_statement", statement("03/06/2026,X,R,03/06/2026,,1.00,1.00")),
                "t": ("ledger_export", BOOKS),
            },
            ["document.bank_statement"],
        ),
        (
            {"s": ("bank_statement", statement("03/07/2026,X,R,,,1.00,1.00", "04/07/2026,X,R,,,1.00,5.00"))}
            | {"t": ("ledger_export", BOOKS)},
            ["document.bank_statement"],
        ),
        (
            {
                "s": ("bank_statement", JULY),
                "t": ("ledger_export", export(voucher("20260703", "1.00", ledger="Cash"))),
            },
            ["profile.tally_bank_ledger"],
        ),
    ],
    ids=["unreadable-statement", "unreadable-export", "no-line-in-period", "balances-break", "ledger-unused"],
)
def test_unreadable_or_unusable_inputs_are_unknown(
    unit_settings: Settings, docs: dict[str, tuple[str, bytes]], missing: list[str]
) -> None:
    result = run(unit_settings, {"tally_bank_ledger": LEDGER}, docs)
    assert (result.outcome, result.missing) == (Outcome.UNKNOWN, missing), result.summary


def test_unreachable_tally_connector_is_unknown(unit_settings: Settings) -> None:
    profile = {"tally_bank_ledger": LEDGER, "tally_company": "co"}
    result = run(unit_settings, profile, {"s": ("bank_statement", JULY)})
    assert (result.outcome, result.missing) == (Outcome.UNKNOWN, ["connector.tally"])


def test_connector_books_carry_connector_lineage(
    unit_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bank, "fetch_export", lambda settings, company: BOOKS)
    profile = {"tally_bank_ledger": LEDGER, "tally_company": "co"}
    result = run(unit_settings, profile, {"s": ("bank_statement", JULY)})
    assert result.outcome is Outcome.OK, result.summary
    assert result.data["matched"][0]["lineage"][0] == {"connector": "tally", "locator": "voucher:1"}


def test_production_refuses_the_unverified_tally_connector(tmp_path: Path) -> None:
    prod = make_settings(tmp_path, LODGR_MODE="production")
    profile = {"tally_bank_ledger": LEDGER, "tally_company": "co"}
    result = run(prod, profile, {"s": ("bank_statement", JULY)})
    assert result.outcome is Outcome.REFUSED


# -- ISS-0062: what a run used though it has no line of it to cite --------------------------------


FACTS = {"tally_bank_ledger": LEDGER}


def test_ledger_exports_count_as_used_without_a_line_only_when_none_has_one(unit_settings: Settings) -> None:
    august = export(voucher("20261101", "9.00"))  # nothing in the period
    result = run(unit_settings, FACTS, {"s": ("bank_statement", JULY), "e1": ("ledger_export", august)})
    assert (result.outcome, result.documents_used) == ("ok", ("e1",))  # "no entry" is its answer
    docs = {"s": ("bank_statement", JULY), "e1": ("ledger_export", august), "e2": ("ledger_export", BOOKS)}
    assert run(unit_settings, FACTS, docs).documents_used == ()  # e2 is cited, e1 was not needed


def test_statements_that_do_not_run_on_and_books_without_the_ledger_are_the_reason_for_unknown(
    unit_settings: Settings,
) -> None:
    other = statement("06/07/2026,X,R,06/07/2026,1.00,,5.00")
    docs = {
        "s1": ("bank_statement", JULY),
        "s2": ("bank_statement", other),
        "s3": ("bank_statement", statement("06/12/2026,X,R,06/12/2026,1.00,,5.00")),
        "t": ("ledger_export", BOOKS),
    }
    result = run(unit_settings, FACTS, docs)
    assert result.missing == ["document.bank_statement"] and set(result.documents_used) == {"s1", "s2"}
    assert "can withdraw a statement" in result.summary
    books = export(voucher("20260703", "-100.00", ledger="Another Bank"))
    result = run(unit_settings, FACTS, {"s": ("bank_statement", JULY), "t": ("ledger_export", books)})
    assert (result.missing, result.documents_used) == (["profile.tally_bank_ledger"], ("t",))
