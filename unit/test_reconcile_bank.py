"""Unit tests for the India bank reconciliation internals (ISS-0010, ISS-0057): statement and Tally parsing,
money formatting, the matching order, the unknown / refused paths and the run that the statements form.

The end-to-end behaviour against golden in-reco-2026q2 is tested in
tests/scenarios/in/test_bank_reco_in.py; these cover the edges the golden data does not reach.
"""

from __future__ import annotations

import dataclasses
import random
import re
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from app.agents.base import AgentContext
from app.config import Settings
from app.connectors import Connector
from app.reconcile import bank
from app.reconcile.bank import BankLine, BookEntry, bank_run, match, reconcile_entries
from app.reconcile.bank_money import UnreadableAmount, money, parse_amount
from app.reconcile.bank_statement_in import UnreadableStatement, parse_statement
from app.reconcile.ledger_vs_feed_sources import StatementLine
from app.reconcile.statement_findings import STATEMENT_FIX, india_fix
from app.reconcile.statement_run import Finding, StatementRun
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


@pytest.mark.parametrize("cell", ["1,18,000.00", "1.005", "1e3", "NaN", "Rs 10", "", "12.3.4", "9" * 21])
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


def test_a_row_with_neither_a_withdrawal_nor_a_deposit_is_a_balance_only() -> None:
    day = "01/07/2026,X,,01/07/2026"
    rows = parse_statement(
        statement(f"{day},,,5.00", f"{day},0.00,0.00,5.00", f"{day},,0,5.00", f"{day},1.00,,4.00")
        + f"{day},7.00,7.00,4.00\n".encode()  # odd, but money moved: for a person to look at
    )
    assert [r.balance_only for r in rows] == [True, True, True, False, False]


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


def test_a_name_that_tally_reserves_is_not_the_same_name_made_up_by_the_firm() -> None:
    """ISS-0118. The character that Tally writes before it stays in the name, however it was written."""
    raw = export(
        voucher("20260703", "-1.00", ledger=f"&#4; {LEDGER}"),
        voucher("20260703", "-2.00", party="&#4; P", narration="&#x04; N"),
        voucher("20260703", "-3.00", party="\x04 P"),
        voucher("20260703", "-4.00"),
    )
    assert [(v.position, v.party, v.narration) for v in bank_vouchers(raw, LEDGER)] == [
        (2, "\ufffd P", "\ufffd N"),
        (3, "\ufffd P", "N"),
        (4, "P", "N"),
    ]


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
        # Stored as an export, but none by the rules of ISS-0118.
        (
            {
                "s": ("bank_statement", JULY),
                "t": ("ledger_export", BOOKS.replace(b"</HEADER>", b"<STATUS>0</STATUS></HEADER>")),
            },
            ["document:t"],
        ),
        (
            {
                "s": ("bank_statement", JULY),
                "t": ("ledger_export", b'<?xml version="1.0" encoding="x-tally"?>' + BOOKS),
            },
            ["document:t"],
        ),
    ],
    ids=[
        "unreadable-statement",
        "unreadable-export",
        "no-line-in-period",
        "balances-break",
        "ledger-unused",
        "export-of-a-failed-request",
        "export-in-an-unknown-encoding",
    ],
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


@pytest.mark.parametrize(
    ("old", "new", "missing"),
    [
        ("<NARRATION>N", "<NARRATION>&#4; N", []),
        # A name of Tally's own is not the bank's ledger.
        (f"<LEDGERNAME>{LEDGER}", f"<LEDGERNAME>&#4; {LEDGER}", ["profile.tally_bank_ledger"]),
        # JSON can hold half of a character: a file that cannot be read, not a task that fails.
        ("<NARRATION>N", "<NARRATION>\ud83d", ["connector.tally"]),
    ],
)
def test_what_the_tally_connector_brings_is_read_like_an_upload(
    unit_settings: Settings, monkeypatch: pytest.MonkeyPatch, old: str, new: str, missing: list[str]
) -> None:
    """ISS-0118."""
    answer = {"export_xml": BOOKS.decode().replace(old, new)}
    monkeypatch.setattr(Connector, "get_json", lambda self, path: answer)
    profile = {"tally_bank_ledger": LEDGER, "tally_company": "co"}
    result = run(unit_settings, profile, {"s": ("bank_statement", JULY)})
    assert (result.outcome, result.missing) == (Outcome.UNKNOWN if missing else Outcome.OK, missing)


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


# -- ISS-0057: the run that the statements form -----------------------------------------------------

# July 2026, each row (day, signed amount or "" for a balance only, closing balance).
OPENING, CLOSING = (1, "", "100.00"), (31, "", "115.00")
LINES = [(1, "10.00", "110.00"), (1, "-3.00", "107.00"), (9, "5.00", "112.00"), (31, "3.00", "115.00")]
ROWS = [OPENING, *LINES, CLOSING]
WHOLE_JULY = (date(2026, 7, 1), date(2026, 7, 31))
BankRow = tuple[int, str, str]


def file(*rows: BankRow, month: int = 7) -> bytes:
    cells = []
    for day, amount, balance in rows:
        when = f"{day:02}/{month:02}/2026"
        out, into = (amount[1:], "") if amount.startswith("-") else ("", amount)
        cells.append(f"{when},X,,{when},{out},{into},{balance}")
    return statement(*cells)


def run_of(*files: bytes, period: tuple[date, date] = WHOLE_JULY) -> StatementRun:
    return bank_run([(f"s{n}", parse_statement(raw)) for n, raw in enumerate(files, start=1)], *period)


def said(run: StatementRun) -> list[tuple[str, list[str]]]:
    return [(f.name, [f"{x.document_id}:{x.line}" for x in f.lines]) for f in run.findings]


BREAK = "balances_do_not_run_on"


@pytest.mark.parametrize(
    "rows",
    [
        ROWS,
        ROWS[::-1],
        [OPENING, *LINES[::-1], CLOSING],
        [OPENING, *LINES[::-1]],
        [*LINES, CLOSING],
        [OPENING, *LINES[2:], *LINES[:2], CLOSING],
    ],
    ids=["oldest-first", "newest-first", "opening-on-top", "no-closing-row", "no-opening-row", "in-no-order"],
)
def test_balance_rows_that_run_on_are_neither_lines_nor_mentioned(rows: list[BankRow]) -> None:
    run = run_of(file(*rows))
    assert (run.usable, said(run)) == (True, [])
    assert [(str(x.amount), str(x.balance)) for x in run.lines] == [(a, b) for _, a, b in LINES]


def test_balance_rows_do_not_hide_that_a_file_repeats_another() -> None:
    run = run_of(file(*LINES), file(OPENING, *LINES, CLOSING))
    assert (run.usable, len(run.lines)) == (True, 4)
    assert said(run) == [("repeated_lines", ["s2:3", "s2:4", "s2:5", "s2:6"])]


@pytest.mark.parametrize(
    ("rows", "lines"),
    [
        ([OPENING, *LINES[1:], CLOSING], ["s1:2", "s1:3"]),  # the first line is not in the file
        ([OPENING, *LINES[:-1], CLOSING], ["s1:5", "s1:6"]),  # nor is the last here
        ([CLOSING, *LINES[1:][::-1], OPENING], ["s1:5", "s1:6"]),
        ([OPENING, CLOSING], ["s1:2", "s1:3"]),
        # The opening row would fit at the end of its day, where the lines come back to its balance.
        ([(9, "5.00", "105.00"), (1, "-4.00", "100.00"), (1, "-3.00", "104.00"), OPENING], ["s1:4", "s1:5"]),
        (
            [(1, "", "104.00"), (9, "5.00", "109.00"), (1, "-3.00", "104.00"), (9, "", "109.00")],
            ["s1:2", "s1:4"],
        ),
    ],
    ids=["first-line", "last-line", "newest-first", "every-line", "day-comes-back", "opening-on-top"],
)
def test_a_balance_row_that_does_not_run_on_in_its_file_is_a_break(
    rows: list[BankRow], lines: list[str]
) -> None:
    run = run_of(file(*rows))
    assert not run.usable
    found = {tuple(sorted(where)) for name, where in said(run) if name == BREAK}
    assert found == {tuple(lines)}


@pytest.mark.parametrize(
    "rows",
    [
        # Opening row, last line, first line, closing row: one break, and it is between two lines.
        [(1, "", "105.00"), (1, "5.00", "105.00"), (1, "-3.00", "102.00"), (1, "", "105.00")],
        # Closing row, lines, opening row: that would run on, but no file lists its rows so.
        [(1, "", "82.00"), (1, "-5.00", "79.00"), (1, "3.00", "82.00"), (1, "", "84.00")],
        # Newest first it would run on, but the dates say that it is not.
        [(1, "", "112.00"), (9, "7.00", "112.00"), (31, "", "105.00")],
    ],
    ids=["fewest-breaks-in-all", "rows-changed-over", "against-the-dates"],
)
def test_no_other_way_to_read_a_file_hides_that_its_first_and_last_line_are_missing(
    rows: list[BankRow],
) -> None:
    run = run_of(file(*rows))
    assert not run.usable
    assert said(run) == [(BREAK, ["s1:2", "s1:3"]), (BREAK, [f"s1:{len(rows)}", f"s1:{len(rows) + 1}"])]


def test_the_break_beside_a_balance_row_has_its_dates_and_balances_in_the_banks_order() -> None:
    newest_first = file((9, "-2.00", "103.00"), (9, "5.00", "105.00"), (9, "", "90.00"))
    [found] = run_of(newest_first).findings
    assert [x.line for x in found.lines] == [4, 3]  # the opening row, then the line it should lead to
    assert found.balances == (Decimal("90.00"), Decimal("100.00"))


def test_a_break_beside_a_balance_row_stops_the_run_only_within_the_period() -> None:
    lacking = file((1, "", "90.00"), *LINES)  # says it opens at 90.00, and its first line starts from 100.00
    assert (run_of(lacking).usable, said(run_of(lacking))) == (False, [(BREAK, ["s1:2", "s1:3"])])
    june = file((30, "", "90.00"), month=6) + file(*LINES).split(b"\n", 1)[1]
    assert (run_of(june).usable, said(run_of(june))) == (True, [(BREAK, ["s1:2", "s1:3"])])
    after = (date(2026, 7, 2), date(2026, 7, 31))  # both rows are before it
    assert (run_of(lacking, period=after).usable, said(run_of(lacking, period=after))) == (True, [])


def test_an_unknown_run_has_only_the_findings_that_make_it_so() -> None:
    lacking = file((1, "", "90.00"), *LINES)
    june = file((30, "1.00", "50.00"), month=6)  # a break beside the period; and s3 repeats s2
    assert said(run_of(june, lacking, file(*LINES))) == [(BREAK, ["s2:2", "s2:3"])]
    only_rows = file((1, "", "90.00"), (31, "", "95.00"))
    assert said(run_of(only_rows)) == [(BREAK, ["s1:2", "s1:3"]), ("no_line_in_period", [])]
    apart = file((1, "10.00", "110.00"), (9, "5.00", "116.00"), (31, "", "120.00"))
    assert said(run_of(apart)) == [(BREAK, ["s1:3", "s1:4"]), (BREAK, ["s1:2", "s1:3"])]


def test_a_balance_nothing_settles_is_there_as_null() -> None:
    lines = [line(2, 1, "-5.00", "95.00"), line(3, 1, "5.00", "100.00")]
    first = reconcile_entries(lines, [], opening_settled=False)["totals"]
    last = reconcile_entries(lines, [], closing_settled=False)["totals"]
    keys = ("opening_balance_per_bank", "closing_balance_per_bank", "bank_net_movement")
    assert [first[k] for k in keys] == [None, "100.00", "0.00"]
    assert [last[k] for k in keys] == ["100.00", None, "0.00"]


def test_whatever_is_uploaded_in_whatever_order_the_figures_are_the_banks() -> None:
    """Accounts with known lines whose amounts do not repeat, exported in pieces that overlap or not, oldest or
    newest first, with balance rows or without, one of them twice; and sometimes one is missing."""
    rng = random.Random(57)  # noqa: S311 - test data, not a secret
    unknown = 0
    for _ in range(300):
        balance, account = Decimal("1000.00"), []
        for day in sorted(rng.choices(range(1, 13), k=rng.randint(4, 16))):
            amount = Decimal(rng.choice([-1, 1]) * rng.randint(1, 99_999)) / 100
            balance += amount
            account.append((date(2026, 7, day), amount, balance))
        cuts = sorted({0, len(account), *rng.choices(range(len(account)), k=3)})
        pieces = [(max(0, a - rng.randint(0, 2)), b) for a, b in pairwise(cuts)]
        if rng.random() < 0.3:
            pieces.pop(rng.randrange(len(pieces)))
        files = []
        for a, b in [*pieces, *pieces[:1]]:
            rows = [(when.day, str(amount), str(after)) for when, amount, after in account[a:b]]
            if rng.random() < 0.5:
                opens = str(account[a][2] - account[a][1])
                rows = [(rows[0][0], "", opens), *rows, (rows[-1][0], "", rows[-1][2])]
            files.append(file(*rows[:: rng.choice([1, -1])]))
        start = date(2026, 7, rng.randint(1, 6))
        end = start + timedelta(days=rng.randint(0, 6))
        uploaded = sorted({i for a, b in pieces for i in range(a, b)})
        want = [account[i] for i in uploaded if start <= account[i][0] <= end]
        whole = bool(want) and all(before[2] + after[1] == after[2] for before, after in pairwise(want))
        unknown += not whole
        for _ in range(2):
            rng.shuffle(files)
            found = run_of(*files, period=(start, end))
            assert found.usable is whole, (account, pieces, start, end)
            if whole:
                assert [(x.date, x.amount, x.balance) for x in found.lines] == want
                assert found.opening_settled and found.closing_settled
    assert 15 < unknown < 150


def test_the_same_file_uploaded_twice_is_read_once_and_named(unit_settings: Settings) -> None:
    docs = {"s1": ("bank_statement", JULY), "s2": ("bank_statement", JULY), "t": ("ledger_export", BOOKS)}
    result = run(unit_settings, FACTS, docs)
    [finding] = result.data["statement_findings"]
    assert finding["finding"] == "repeated_lines"
    assert finding["lineage"] == [{"document_id": "s2", "locator": f"line:{n}"} for n in (2, 3)]
    assert result.summary.endswith("See statement_findings.")
    unreadable = run(unit_settings, FACTS, docs | {k: ("bank_statement", b"?") for k in ("s1", "s2")})
    assert unreadable.missing == ["document:s1"]


def test_an_unknown_run_says_where_and_gives_no_figure(unit_settings: Settings) -> None:
    lacking = file(OPENING, *LINES[1:])
    result = run(unit_settings, FACTS, {"s": ("bank_statement", lacking), "t": ("ledger_export", BOOKS)})
    assert (result.outcome, result.missing) == (Outcome.UNKNOWN, ["document.bank_statement"])
    assert set(result.data) == {"kind", "period", "statement_findings"}
    [finding] = result.data["statement_findings"]
    assert finding == {
        "finding": BREAK,
        "date_before": "2026-07-01",
        "date_after": "2026-07-01",
        "balance_before": "100.00",
        "balance_after": "110.00",
        "difference": "10.00",
        "lineage": [{"document_id": "s", "locator": f"line:{n}"} for n in (2, 3)],
        "suggested_fix": finding["suggested_fix"],
    }
    assert "from 2026-07-01 to 2026-07-01" in result.summary


def test_a_summary_with_hundreds_of_breaks_stays_within_its_limit(unit_settings: Settings) -> None:
    days = [date(2024, 1, 1) + timedelta(days=n) for n in range(800)]
    raw = statement(*(f"{d:%d/%m/%Y},X,,{d:%d/%m/%Y},,1.00,5.00" for d in days))
    docs = {"s": ("bank_statement", raw), "t": ("ledger_export", BOOKS)}
    ctx = AgentContext("firm", "task", unit_settings, FakeReader(FACTS, docs))  # type: ignore[arg-type]
    period = {"period_start": days[0], "period_end": days[-1]}
    result = bank.reconcile(ctx, PAYLOAD.model_copy(update=period))
    assert len(result.data["statement_findings"]) == 799 and len(result.summary) <= 4000


@pytest.mark.parametrize(
    "name", [BREAK, "repeat_not_settled", "no_line_in_period", "repeated_lines", "line_order_not_settled"]
)
def test_the_advice_fits_indias_layout(name: str) -> None:
    """Every row states a closing balance there, and the books are in Tally."""
    one = StatementLine("s1", 2, date(2026, 7, 1), Decimal(1), Decimal(1))
    advice = india_fix(Finding(name, (one, dataclasses.replace(one, document_id="s2"))))
    in_one_file = india_fix(Finding(name, (one, one)))
    for text in (advice, in_one_file):
        assert text and not re.search("Xero|without balances|no balance|shows the balance", text)
    assert (advice == STATEMENT_FIX[name]) is (name not in ("repeat_not_settled", "line_order_not_settled"))
    assert (in_one_file != advice) is (name == BREAK)
    if name in (BREAK, "repeat_not_settled"):  # no upload alone may lead out
        assert "partner or manager" in advice and "partner or manager" in in_one_file
