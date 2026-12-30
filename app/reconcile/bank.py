"""Bank reconciliation, India (ISS-0010, ISS-0057): bank statement lines vs the Tally bank ledger.

Interface: tests/scenarios/in/test_bank_reco_in.py (docstring) and tests/m2_support.py item 5.

- Bank side: every line of the client's ``bank_statement`` documents (India layout) dated in the
  period; signed amount = Deposit - Withdrawal. The statements' lines must form one run of one account, by
  the rules of every country (app/reconcile/statement_run.py); ``data.statement_findings`` says where they
  do not and what else was found. A row that moves nothing (an opening or closing balance) is no line: it is
  only held against the rows beside it in its own file (:func:`bank_run`).
- Book side: every Tally voucher dated in the period with a line on the ledger named by
  ``profile.tally_bank_ledger``; signed amount = -(that line's AMOUNT). The vouchers come from the
  client's uploaded Tally export(s), else from the ``tally`` connector for ``profile.tally_company``.
- Matching, in this order, each entry used once: exact (same amount, same date); timing (same
  amount, bank 1-7 days after the book); amount mismatch (the only remaining book entry and bank
  line on a date in one direction); duplicate (a remaining book entry identical to an exactly
  matched one); then missing in bank / missing in books.

Every figure is Decimal and exact; every entry carries lineage. A missing or unreadable input makes
the outcome unknown with ``missing`` naming it; nothing is guessed. Summaries hold counts and totals
only, never narrations, party names or account details.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from functools import partial
from itertools import pairwise
from typing import Any

from app.agents.base import AgentContext
from app.connectors import ConnectorNotVerified
from app.reconcile.bank_statement_in import StatementLine as Row
from app.reconcile.bank_statement_in import UnreadableStatement, parse_statement
from app.reconcile.ledger_vs_feed_sources import StatementLine
from app.reconcile.shared import Lineage, connector_ref, document_ref, money
from app.reconcile.statement_findings import (
    india_fix,
    render_finding,
    statement_ref,
    why_unusable,
    with_findings,
)
from app.reconcile.statement_run import BREAK, Finding, StatementRun, build_run
from app.reconcile.tally import BankVoucher, TallyUnavailable, UnreadableExport, bank_vouchers, fetch_export
from app.schemas import AgentResult, Outcome
from app.task_types import ReconcileRequested
from app.tenant_data import DocumentInfo

CURRENCY = "INR"
MAX_TIMING_DAYS = 7
CATEGORIES = ("timing_difference", "missing_in_books", "missing_in_bank", "duplicate", "amount_mismatch")
ZERO = Decimal("0.00")
Source = Callable[[str], Lineage]  # a voucher source's lineage entry for a locator
Identity = tuple[date, Decimal, str, str]  # date, signed amount, party ledger, narration
Statement = tuple[str, Sequence[Row]]  # its document id, and its rows as it lists them


@dataclass(frozen=True)
class BankLine:
    lineage: Lineage
    date: date
    amount: Decimal  # signed: + into the account
    closing_balance: Decimal


@dataclass(frozen=True)
class BookEntry:
    lineage: Lineage
    voucher: BankVoucher

    @property
    def date(self) -> date:
        return self.voucher.date

    @property
    def amount(self) -> Decimal:
        return self.voucher.amount

    @property
    def identity(self) -> Identity:
        """What makes two vouchers the same entry: date, signed amount, party ledger, narration."""
        return (self.voucher.date, self.voucher.amount, self.voucher.party, self.voucher.narration)


@dataclass(frozen=True)
class Mismatch:
    category: str
    amount: Decimal
    book: BookEntry | None
    line: BankLine | None

    @property
    def date(self) -> date:
        side = self.book or self.line
        if side is None:
            raise ValueError("a mismatch has at least one side")
        return side.date


class Unknown(Exception):
    """The reconciliation cannot be prepared; ``missing`` names what is absent or unreadable,
    ``documents`` are the uploads that are the reason though ``missing`` does not name them, and
    ``findings`` say what is wrong if the bank statements do not form one run."""

    def __init__(
        self,
        missing: list[str],
        reason: str,
        documents: tuple[str, ...] = (),
        findings: tuple[Finding, ...] = (),
    ) -> None:
        super().__init__(reason)
        self.missing = missing
        self.reason = reason
        self.documents = documents
        self.findings = findings


def reconcile(ctx: AgentContext, payload: ReconcileRequested) -> AgentResult:
    period = f"{payload.period_start.isoformat()}/{payload.period_end.isoformat()}"
    try:
        run, books, uncited = _inputs(ctx, payload)
    except Unknown as gap:
        found = {"statement_findings": _render_findings(gap.findings)} if gap.findings else {}
        return AgentResult(
            outcome=Outcome.UNKNOWN,
            summary=f"Bank reconciliation for {period} not prepared: {gap.reason}",
            data={"kind": "bank", "period": period, **found},
            missing=gap.missing,
            documents_used=gap.documents,
        )
    except ConnectorNotVerified:
        return AgentResult(
            outcome=Outcome.REFUSED,
            summary=(
                f"Bank reconciliation for {period} refused: the Tally connector has not been verified "
                "against a live account, so it fetches no books here."
            ),
            data={"kind": "bank", "period": period},
        )
    data = {
        "kind": "bank",
        "period": period,
        "currency": CURRENCY,
        **reconcile_entries(
            [_bank_line(line) for line in run.lines],
            books,
            opening_settled=run.opening_settled,
            closing_settled=run.closing_settled,
        ),
        "statement_findings": _render_findings(run.findings),
    }
    summary = with_findings(_summary(period, data), run.findings)
    return AgentResult(outcome=Outcome.OK, summary=summary, data=data, documents_used=uncited)


def _render_findings(findings: Sequence[Finding]) -> list[dict[str, Any]]:
    return [render_finding(f, india_fix(f)) for f in findings]


# -- Inputs ---------------------------------------------------------------------------------------


def _fact(profile: dict[str, Any], key: str) -> str | None:
    value = profile.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _distinct(docs: Iterable[DocumentInfo]) -> list[DocumentInfo]:
    """Documents in upload order, each set of identical bytes once."""
    seen: set[str] = set()
    out: list[DocumentInfo] = []
    for doc in docs:
        if doc.sha256 not in seen:
            seen.add(doc.sha256)
            out.append(doc)
    return out


def _content(ctx: AgentContext, doc: DocumentInfo) -> bytes:
    raw = ctx.data.document_content(doc.client_id, doc.id)
    if raw is None:
        raise Unknown([f"document:{doc.id}"], "a classified document is no longer stored.")
    return raw


def _inputs(
    ctx: AgentContext, payload: ReconcileRequested
) -> tuple[StatementRun, list[BookEntry], tuple[str, ...]]:
    """The bank lines and book entries of the period, and the ledger exports the books rest on without a
    line to cite: all of them when none has a voucher in the period, else none (those that have one are
    cited, and one that only has vouchers of other periods was not used)."""
    client = ctx.data.client(payload.client_id)
    if client is None:
        raise Unknown(["client"], "the client is not one of this firm's clients.")
    profile = client.profile or {}
    bank_ledger = _fact(profile, "tally_bank_ledger")
    company = _fact(profile, "tally_company")
    docs = ctx.data.documents(payload.client_id)
    statements = [d for d in docs if d.doc_type == "bank_statement"]
    exports = _distinct(d for d in docs if d.doc_type == "ledger_export")

    missing = []
    if bank_ledger is None:
        missing.append("profile.tally_bank_ledger")
    if not statements:
        missing.append("document.bank_statement")
    if not exports and company is None:
        missing.append("document.ledger_export")
    if missing or bank_ledger is None:
        raise Unknown(missing, "required inputs are missing (see missing).")

    run = _bank_side(ctx, statements, payload)
    books = _book_entries(_voucher_sources(ctx, exports, company, bank_ledger), payload)
    return run, books, () if books else tuple(doc.id for doc in exports)


def _in_period(when: date, payload: ReconcileRequested) -> bool:
    return payload.period_start <= when <= payload.period_end


def _bank_side(ctx: AgentContext, docs: list[DocumentInfo], payload: ReconcileRequested) -> StatementRun:
    """The lines of the period on all bank statements, each once. A file uploaded again (same bytes) is read
    once, and its lines are cited on each upload."""
    read: dict[str, list[Row]] = {}
    unreadable: list[str] = []
    for doc in _distinct(docs):
        try:
            read[doc.sha256] = parse_statement(_content(ctx, doc))
        except UnreadableStatement:
            unreadable.append(f"document:{doc.id}")
    if unreadable:
        raise Unknown(
            unreadable,
            "a bank statement is not readable in the India statement layout. A partner or manager can "
            "withdraw it if it is the wrong file.",
        )
    run = bank_run([(doc.id, read[doc.sha256]) for doc in docs], payload.period_start, payload.period_end)
    if not run.usable:
        raise Unknown(
            ["document.bank_statement"],
            f"{why_unusable(run.findings)} Upload what is missing; a partner or manager can withdraw a "
            "statement that does not belong.",
            tuple(dict.fromkeys(line.document_id for f in run.findings for line in f.lines)),
            run.findings,
        )
    return run


def bank_run(statements: Sequence[Statement], start: date, end: date) -> StatementRun:
    """The run that the statements' lines form in the period, and what is to be said about it. Rows that move
    nothing are taken out first, or a month's own opening row would hide that its lines are those of the
    year's statement. Where such a row does not run on with the one before or after it in its file, lines are
    missing from that file: a break like any other, which leaves the run usable only beside the period."""
    lines: list[list[StatementLine]] = []
    breaks: list[Finding] = []
    for document_id, rows in statements:
        lines.append([_line(document_id, row) for row in rows if not row.balance_only])
        for before, after in _breaks_beside_balance_rows(rows):
            pair = (_line(document_id, before), _line(document_id, after))
            breaks.append(Finding(BREAK, pair, (before.closing_balance, _opening(after))))
    run = build_run(lines, start, end)
    breaks = [f for f in breaks if f.lines[0].date <= end and f.lines[1].date >= start]
    inside = [f for f in breaks if f.lines[0].date >= start and f.lines[1].date <= end]
    if inside:  # when unknown, only what makes it so
        return replace(run, findings=(*inside, *(() if run.usable else run.findings)), usable=False)
    return replace(run, findings=(*breaks, *run.findings)) if run.usable else run


def _line(document_id: str, row: Row) -> StatementLine:
    return StatementLine(document_id, row.line, row.date, row.amount, row.closing_balance)


def _opening(row: Row) -> Decimal:
    """The balance before this row."""
    return row.closing_balance - row.amount


def _breaks_beside_balance_rows(rows: Sequence[Row]) -> list[tuple[Row, Row]]:
    """Where a balance row of a file does not run on with the row before or after it, in the bank's order."""
    listed = list(rows)
    moving = [i for i, row in enumerate(listed) if not row.balance_only]
    top, bottom = (moving[0], moving[-1] + 1) if moving else (0, 0)
    # Oldest first; newest first; or newest first, but with the opening row at the top and the closing one at
    # the bottom. The dates show which. Where they do not (all one day, or in no order), it is the way in which
    # the lines run on best, and then the balance rows.
    ways = [listed, listed[::-1], listed[:top] + listed[top:bottom][::-1] + listed[bottom:]]
    by_date = [sorted(way, key=lambda row: row.date) for way in ways]
    shown = [way for way, dated in zip(ways, by_date, strict=True) if way == dated] or by_date[:2]
    apart = [[(a, b) for a, b in pairwise(way) if a.closing_balance != _opening(b)] for way in shown]
    beside = [[(a, b) for a, b in pairs if a.balance_only or b.balance_only] for pairs in apart]
    best = min(range(len(shown)), key=lambda n: (len(apart[n]) - len(beside[n]), len(beside[n])))
    return beside[best]


def _bank_line(line: StatementLine) -> BankLine:
    if line.balance is None:
        raise ValueError("every row of the India layout states a closing balance")
    return BankLine(statement_ref(line), line.date, line.amount, line.balance)


def _voucher_sources(
    ctx: AgentContext, exports: list[DocumentInfo], company: str | None, bank_ledger: str
) -> list[tuple[Source, list[BankVoucher]]]:
    """Bank-ledger vouchers per source: the uploaded Tally exports, else the tally connector."""
    sources: list[tuple[Source, list[BankVoucher]]] = []
    unreadable: list[str] = []
    for doc in exports:
        try:
            sources.append((partial(document_ref, doc.id), bank_vouchers(_content(ctx, doc), bank_ledger)))
        except UnreadableExport:
            unreadable.append(f"document:{doc.id}")
    if unreadable:
        raise Unknown(
            unreadable,
            "a ledger export is not a readable Tally XML export. A partner or manager can withdraw it if it "
            "is the wrong file.",
        )
    if not exports and company is not None:
        try:
            sources.append(
                (
                    partial(connector_ref, "tally"),
                    bank_vouchers(fetch_export(ctx.settings, company), bank_ledger),
                )
            )
        except (TallyUnavailable, UnreadableExport) as exc:
            raise Unknown(
                ["connector.tally"], "the Tally connector did not return a readable export."
            ) from exc
    if not any(vouchers for _, vouchers in sources):
        raise Unknown(
            ["profile.tally_bank_ledger"],
            "no voucher in the books has a line on the ledger named as the bank ledger.",
            tuple(doc.id for doc in exports),
        )
    return sources


def _book_entries(
    sources: list[tuple[Source, list[BankVoucher]]], payload: ReconcileRequested
) -> list[BookEntry]:
    """In-period bank-ledger vouchers in date order (source, then file order within a date)."""
    keyed = [
        ((v.date, index, v.position), BookEntry(source(f"voucher:{v.position}"), v))
        for index, (source, vouchers) in enumerate(sources)
        for v in vouchers
        if _in_period(v.date, payload)
    ]
    return [entry for _, entry in sorted(keyed, key=lambda pair: pair[0])]


# -- Matching -------------------------------------------------------------------------------------


def _direction(amount: Decimal) -> int:
    return (amount > 0) - (amount < 0)


def match(
    lines: list[BankLine], books: list[BookEntry]
) -> tuple[list[tuple[BookEntry, BankLine]], list[Mismatch]]:
    """Pair ``books`` with ``lines`` (both in date order) in the documented order, each used once."""
    free_books, free_lines = list(books), list(lines)
    pairs: list[tuple[BookEntry, BankLine]] = []
    mismatches: list[Mismatch] = []

    def take(book: BookEntry, line: BankLine | None) -> None:
        free_books.remove(book)
        if line is not None:
            free_lines.remove(line)

    # (1) same signed amount, same date
    for book in list(free_books):
        line = next((x for x in free_lines if (x.amount, x.date) == (book.amount, book.date)), None)
        if line is not None:
            take(book, line)
            pairs.append((book, line))
    # (2) same signed amount, bank 1-7 days after the book (the nearest such line)
    for book in list(free_books):
        later = [
            x
            for x in free_lines
            if x.amount == book.amount and 1 <= (x.date - book.date).days <= MAX_TIMING_DAYS
        ]
        if later:
            line = later[0]  # free_lines is in date order
            take(book, line)
            mismatches.append(Mismatch("timing_difference", book.amount, book, line))
    # (3) the only remaining book entry and the only remaining bank line on a date in one direction
    for book in list(free_books):
        key = (book.date, _direction(book.amount))
        same_books = [b for b in free_books if (b.date, _direction(b.amount)) == key]
        same_lines = [x for x in free_lines if (x.date, _direction(x.amount)) == key]
        if key[1] != 0 and len(same_books) == 1 and len(same_lines) == 1:
            line = same_lines[0]
            take(book, line)
            mismatches.append(Mismatch("amount_mismatch", line.amount - book.amount, book, line))
    # (4) a remaining book entry identical to an exactly matched one
    matched = {book.identity for book, _ in pairs}
    for book in list(free_books):
        if book.identity in matched:
            take(book, None)
            mismatches.append(Mismatch("duplicate", book.amount, book, None))
    # (5) whatever is left on either side
    mismatches += [Mismatch("missing_in_bank", book.amount, book, None) for book in free_books]
    mismatches += [Mismatch("missing_in_books", line.amount, None, line) for line in free_lines]
    return pairs, sorted(mismatches, key=lambda m: m.date)


def reconcile_entries(
    lines: list[BankLine],
    books: list[BookEntry],
    *,
    opening_settled: bool = True,
    closing_settled: bool = True,
) -> dict[str, Any]:
    """The result data: matched pairs, the mismatch list and the totals. ``lines`` must be non-empty, in the
    bank's order; where nothing settles which is the first or last, that balance is null."""
    pairs, mismatches = match(lines, books)
    totals = _totals(lines, books, mismatches)
    if not opening_settled:
        totals["opening_balance_per_bank"] = None
    if not closing_settled:
        totals["closing_balance_per_bank"] = None
    return {
        "bank_line_count": len(lines),
        "book_entry_count": len(books),
        "matched": [
            {
                "amount": money(book.amount),
                "book_date": book.date.isoformat(),
                "bank_date": line.date.isoformat(),
                "lineage": [book.lineage, line.lineage],
            }
            for book, line in pairs
        ],
        "matched_count": len(pairs),
        "mismatches": [_render(m) for m in mismatches],
        "totals": totals,
    }


def _render(m: Mismatch) -> dict[str, Any]:
    return {
        "category": m.category,
        "amount": money(m.amount),
        "book_amount": money(m.book.amount) if m.book is not None else None,
        "bank_amount": money(m.line.amount) if m.line is not None else None,
        "book_date": m.book.date.isoformat() if m.book is not None else None,
        "bank_date": m.line.date.isoformat() if m.line is not None else None,
        "lineage": [side.lineage for side in (m.book, m.line) if side is not None],
        "suggested_fix": _suggested_fix(m),
    }


def _totals(
    lines: list[BankLine], books: list[BookEntry], mismatches: list[Mismatch]
) -> dict[str, str | None]:
    by_category = {c: sum((m.amount for m in mismatches if m.category == c), ZERO) for c in CATEGORIES}
    bank_net = sum((line.amount for line in lines), ZERO)
    books_net = sum((book.amount for book in books), ZERO)
    explained = (
        books_net
        - by_category["missing_in_bank"]
        - by_category["duplicate"]
        + by_category["missing_in_books"]
        + by_category["amount_mismatch"]
    )
    return {
        "opening_balance_per_bank": money(lines[0].closing_balance - lines[0].amount),
        "closing_balance_per_bank": money(lines[-1].closing_balance),
        "bank_net_movement": money(bank_net),
        "books_net_movement": money(books_net),
        **{f"{c}_total": money(by_category[c]) for c in CATEGORIES},
        "unexplained_difference": money(bank_net - explained),
    }


def _suggested_fix(m: Mismatch) -> str:
    """A proposal for the preparer (never posted), built from dates and amounts only."""
    if m.category == "timing_difference" and m.book is not None and m.line is not None:
        return (
            f"No adjustment: the bank cleared this entry {(m.line.date - m.book.date).days} day(s) after "
            "the book date. Confirm the cheque or transfer and note it in the working paper."
        )
    if m.category == "amount_mismatch" and m.book is not None and m.line is not None:
        return (
            f"The books record {money(m.book.amount)} but the bank shows {money(m.line.amount)} on the same "
            f"date (difference {money(m.amount)}). Check the source document; correct the voucher amount, "
            "or book the difference separately once it is explained."
        )
    if m.category == "duplicate":
        return (
            "This voucher repeats an exactly matched voucher (same date, amount, party and narration) and "
            "has no bank line. Confirm it was entered twice and cancel the duplicate voucher."
        )
    if m.category == "missing_in_bank":
        if m.amount < 0:
            return (
                "Not presented at the bank by the period end. If the cheque is still outstanding, show it as "
                "an unpresented cheque in the reconciliation; if it was cancelled, reverse the voucher."
            )
        return (
            "Not credited by the bank by the period end. Confirm it was deposited; show it as an uncleared "
            "deposit, or reverse the voucher if it was never banked."
        )
    if m.amount < 0:
        return (
            "The bank debited this amount but the books have no entry. Confirm what it is (for example bank "
            "charges) and record a payment voucher against the right ledger."
        )
    return (
        "The bank credited this amount but the books have no entry. Identify the remitter with the client "
        "and record a receipt voucher against the right ledger."
    )


def _summary(period: str, data: dict[str, Any]) -> str:
    counts = Counter(m["category"] for m in data["mismatches"])
    breakdown = ", ".join(f"{counts[c]} {c}" for c in CATEGORIES if counts[c])
    totals = data["totals"]
    return (
        f"Bank reconciliation for {period}: {data['bank_line_count']} bank lines and "
        f"{data['book_entry_count']} book entries; {data['matched_count']} matched, "
        f"{len(data['mismatches'])} mismatches{f' ({breakdown})' if breakdown else ''}. Bank net movement "
        f"{totals['bank_net_movement']}, books net movement {totals['books_net_movement']}, unexplained "
        f"difference {totals['unexplained_difference']} {CURRENCY}."
    )
