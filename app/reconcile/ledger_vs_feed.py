"""Ledger vs bank feed (Australia, Xero) (ISS-0012, ISS-0016).

``reconcile.requested`` with kind ``ledger_vs_feed`` reconciles three views of one bank account for
the period (tests/m2_support.py item 5; tests/scenarios/au/test_ledger_vs_feed_au.py):

1. the client's uploaded ``bank_statement`` lines (Australia layout), the bank's own record;
2. the Xero bank feed for ``profile.xero_organisation``, read through the ``xero`` connector;
3. that organisation's AUTHORISED bank transactions on the bank account (how the feed was coded).

Lines are paired one to one by date and signed amount, in each side's order: statement line <->
feed line, then feed line <-> transaction. A statement line with a feed line and a transaction is
``matched``. A statement line with no feed line is ``missing_in_feed``; a feed line with no
transaction is ``uncoded``; a feed line that is coded but not on the statement is
``not_on_statement``; a transaction with no feed line is ``unmatched_transaction``. Separately, every
transaction line whose TaxType differs from its account's default TaxType is flagged
``gst_coding_mismatch`` with the GST it claims; a line whose account or tax type is absent is
``gst_coding_unchecked``. Flags are for the preparer: nothing is recoded and no tax figure is
computed. ``unexplained_difference`` is bank net - missing_in_feed - uncoded + not_on_statement +
unmatched_transaction - ledger net. Only an uncoded feed line that is not on the statement either
leaves it non-zero, by minus its amount (ISS-0055); two can cancel, so the mismatch list, where such a
line has its own ``suggested_fix``, is the proof that there are none, not a zero.

The statements' lines must form one run of one account, each stated balance following from the one
before it (ISS-0056; app/reconcile/statement_run.py). ``data.statement_findings`` says where they do
not, which repeated lines were counted once, which lines no balance checks and which statements stand
where they do only because they fit there. A break between two lines of the period, a repeat that no
balance settles and a period with no line are unknown.

A statement does not say which bank account it is for. An organisation with several needs
``profile.xero_bank_account`` (the account's Xero ``Code``), and only that account is reconciled; with
one account the setting is optional, but if set it must match. Figures are in the account's own
currency, never converted (:func:`account_currency`).

Unknown means unknown: without the organisation, a bank statement, a readable statement, a readable
answer from the connector, a settled bank account or a settled currency, the outcome is ``unknown``
with ``missing`` naming the input, and nothing is reported as a mismatch. In production the
unverified connector refuses.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict, deque
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from app.agents.base import AgentContext
from app.connectors import Connector, ConnectorNotVerified
from app.documents import DocumentIntegrityError
from app.reconcile.ledger_vs_feed_sources import (
    BankAccountNotSettled,
    MalformedSource,
    StatementLine,
    XeroBank,
    parse_statement,
    parse_xero,
)
from app.reconcile.shared import Lineage, connector_ref, document_ref, line_locator, money
from app.reconcile.statement_run import (
    BREAK,
    EMPTY,
    ORDER,
    PLACED,
    REPEATED,
    UNCHECKED,
    UNSETTLED,
    Finding,
    StatementRun,
    build_run,
)
from app.schemas import AgentResult, Outcome
from app.task_types import ReconcileRequested

KIND = "ledger_vs_feed"
XERO = "xero"
ORGANISATION = "xero_organisation"
BANK_ACCOUNT = "xero_bank_account"
_CURRENCY_CODE = re.compile(r"[A-Z]{3}")  # ISO 4217, as Xero writes it

SUGGESTED_FIX = {
    "missing_in_feed": (
        "This bank statement line has not reached the Xero bank feed. Check the feed connection for "
        "the period, then import the line (or the statement) into Xero and code it."
    ),
    "uncoded": (
        "This feed line has no authorised bank transaction in Xero. Find out what it is, then code it "
        "in Xero to the right account and tax rate."
    ),
    "not_on_statement": (
        "This feed line is coded in Xero but is not on the uploaded bank statement for the period. "
        "Check that the statement covers the whole period and this account, and that the feed line "
        "is genuine."
    ),
    "unmatched_transaction": (
        "This authorised bank transaction has no feed line with the same date and amount. Check "
        "whether it duplicates another transaction or was entered with a different date or amount."
    ),
    "gst_coding_unchecked": (
        "This transaction line has no account in the chart Xero returned, or no tax rate, so its GST "
        "coding could not be checked. Check it in Xero."
    ),
}
# An uncoded line that only the feed has: coding it would record a movement the bank does not show.
UNCODED_NOT_ON_STATEMENT_FIX = (
    "This feed line has no authorised bank transaction in Xero and is not on the uploaded bank "
    "statements either. Do not code it yet: first check whether the uploaded statements cover its date "
    "and this account, and whether the bank really has the line or the feed repeats or misdates "
    "another. Code it in Xero only once the bank's own record shows it."
)

# A shorter statement can make an ok run unknown: where another file has lines without balances on its first or
# last day, nothing tells one payment from two there (ISS-0095). Before and after the period that does no harm.
_BEST = "Best is one for the whole period, with a day before it and a day after it (days with lines)"
STATEMENT_FIX = {
    BREAK: (
        "The later balance does not follow from the earlier one. Check whether a statement between these "
        "two lines is missing, and upload it; or whether one of the two statements is of another bank "
        "account. A partner or manager can withdraw a statement that does not belong here, with a reason; "
        "then run this again."
    ),
    UNSETTLED: (
        "These lines are on two statements with the same date and amount, and the stated balances do not "
        "show whether they are one payment or two. There are two ways out. Upload a statement that shows "
        f"the balance after each line. {_BEST}; a shorter one is mostly enough if it starts with a line of "
        "an earlier day and goes on past these lines to one of a later day. Or a partner or manager can "
        "withdraw a statement, with a reason: one that is a repeat or of another account (check with the "
        "client), or each one without balances, once a statement with balances has all its lines. Then run "
        "this again."
    ),
    EMPTY: (
        "No uploaded bank statement has a line in the period. Upload the statement for the period; if the "
        "account had no movement, confirm that with the client."
    ),
    REPEATED: (
        "These lines are also on a statement uploaded earlier, in the same order, and were counted once. "
        "Nothing to do if the statements overlap; check them if they should not."
    ),
    UNCHECKED: (
        "No stated balance checks these lines, so a missing or repeated line would not show. Compare them "
        f"with the bank's own record, or upload a statement that shows the balance after each line. {_BEST}; "
        "a shorter one, from a line of an earlier day than these to one of a later day, is mostly enough, "
        "but can make the run unknown. If it cannot start earlier and end later, Lodgr may not be able to "
        "tell its lines from second payments: then a partner or manager also has to withdraw each statement "
        "without balances whose lines are all on it, with a reason."
    ),
    ORDER: (
        "These lines of one day run on in more than one order, so the balance before or after them is not "
        "settled. Take the opening or closing balance from the bank, or upload a statement that shows the "
        f"balance after each line. {_BEST}; a shorter one, from a line of an earlier day than these to one "
        "of a later day, is mostly enough, but can make the run unknown."
    ),
    PLACED: (
        "These lines are on statements that show no balance. Lodgr placed them where their amounts fit the "
        "balances on the other statements of that day. If one more statement of that day is missing, nothing "
        "here would show it, and the totals would lack its lines. Upload one statement that shows the balance "
        "after each line for the whole period, with a day before it and a day after it. It has to begin with "
        "a line dated before the period and end with one dated after it, so go further back or further on if "
        "those days have no lines. Then run this again. Or check with the client or the bank that no "
        "statement of that day is missing; if none is, there is nothing to change."
    ),
}
# A task summary holds 4000 characters: past these counts it names each date once, then only the first.
MAX_BREAKS_NAMED = 40
MAX_DATES_NAMED = 250


def _gst_fix(line_tax_type: str, account_tax_type: str) -> str:
    return (
        f"This line is coded {line_tax_type} but its account defaults to {account_tax_type}. Check "
        "whether the override is right; if it is not, change the tax rate in Xero. Lodgr has not "
        "changed it."
    )


class _Dated(Protocol):
    @property
    def date(self) -> date: ...

    @property
    def amount(self) -> Decimal: ...


def _pair(left: Sequence[_Dated], right: Sequence[_Dated]) -> tuple[list[int | None], set[int]]:
    """Pair each left item with the first unused right item of the same date and signed amount.

    Returns the index of each left item's partner (None if it has none) and the set of used indices.
    """
    pool: defaultdict[tuple[date, Decimal], deque[int]] = defaultdict(deque)
    for j, item in enumerate(right):
        pool[(item.date, item.amount)].append(j)
    partners: list[int | None] = []
    for item in left:
        candidates = pool.get((item.date, item.amount))
        partners.append(candidates.popleft() if candidates else None)
    return partners, {j for j in partners if j is not None}


def _statement_ref(line: StatementLine) -> Lineage:
    return document_ref(line.document_id, line_locator(line.line))


def _xero_ref(locator: str) -> Lineage:
    return connector_ref(XERO, locator)


def account_currency(xero: XeroBank, start: date, end: date) -> str | None:
    """The one currency of the figures: the bank account's ``CurrencyCode`` and that of each of its
    transactions in the period, which must agree. An account sent without one takes its transactions'
    currency. None (never a default) when nothing states it, two differ or it is not a currency code."""
    stated = {t.currency for t in xero.transactions if start <= t.date <= end} | {xero.currency}
    codes = {code for code in stated if code is not None}
    if len(codes) != 1:
        return None
    code = codes.pop()
    return code if _CURRENCY_CODE.fullmatch(code) else None


def reconcile_lines(
    statement: Sequence[StatementLine],
    xero: XeroBank,
    start: date,
    end: date,
    *,
    opening_settled: bool = True,
    closing_settled: bool = True,
) -> dict[str, Any]:
    """The matched list, mismatches and totals for the period (pure; amounts as exact strings).
    ``statement`` holds the lines of each day in the bank's order; where that is not settled for the
    first or last line, no opening or closing balance is given."""
    bank = sorted((s for s in statement if start <= s.date <= end), key=lambda s: s.date)
    feed = [f for f in xero.feed if start <= f.date <= end]
    txns = [t for t in xero.transactions if start <= t.date <= end]
    feed_of_line, feed_used = _pair(bank, feed)
    txn_of_feed, txn_used = _pair(feed, txns)

    matched: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    sums: defaultdict[str, Decimal] = defaultdict(Decimal)

    def flag(
        category: str,
        when: date,
        amount: Decimal,
        lineage: list[Lineage],
        fix: str | None = None,
        **extra: str | None,
    ) -> None:
        sums[category] += amount
        mismatches.append(
            {
                "category": category,
                "date": when.isoformat(),
                "amount": money(amount),
                **extra,
                "lineage": lineage,
                "suggested_fix": fix or SUGGESTED_FIX[category],
            }
        )

    for line, f in zip(bank, feed_of_line, strict=True):
        if f is None:
            flag("missing_in_feed", line.date, line.amount, [_statement_ref(line)])
            continue
        refs = [_statement_ref(line), _xero_ref(f"StatementLines/{feed[f].id}")]
        t = txn_of_feed[f]
        if t is None:
            flag("uncoded", feed[f].date, feed[f].amount, refs)
        else:
            refs.append(_xero_ref(f"BankTransactions/{txns[t].id}"))
            matched.append({"date": line.date.isoformat(), "amount": money(line.amount), "lineage": refs})

    for i, feed_line in enumerate(feed):
        if i in feed_used:
            continue
        refs = [_xero_ref(f"StatementLines/{feed_line.id}")]
        t = txn_of_feed[i]
        if t is None:
            flag("uncoded", feed_line.date, feed_line.amount, refs, UNCODED_NOT_ON_STATEMENT_FIX)
        else:
            refs.append(_xero_ref(f"BankTransactions/{txns[t].id}"))
            flag("not_on_statement", feed_line.date, feed_line.amount, refs)

    for j, txn in enumerate(txns):
        if j not in txn_used:
            flag("unmatched_transaction", txn.date, txn.amount, [_xero_ref(f"BankTransactions/{txn.id}")])

    for txn in txns:
        for item in txn.lines:
            default = xero.account_tax_types.get(item.account_code) if item.account_code else None
            if default is not None and item.tax_type == default:
                continue
            checkable = default is not None and item.tax_type is not None
            flag(
                "gst_coding_mismatch" if checkable else "gst_coding_unchecked",
                txn.date,
                item.tax_amount,
                [_xero_ref(f"BankTransactions/{txn.id}/LineItems/{item.index}")],
                _gst_fix(str(item.tax_type), str(default)) if checkable else None,
                account_code=item.account_code,
                account_tax_type=default,
                line_tax_type=item.tax_type,
            )

    bank_net = sum((s.amount for s in bank), Decimal(0))
    ledger_net = sum((t.amount for t in txns), Decimal(0))
    first, last = (bank[0], bank[-1]) if bank else (None, None)
    opening = closing = None
    if opening_settled and first is not None and first.balance is not None:
        opening = first.balance - first.amount
    if closing_settled and last is not None:
        closing = last.balance
    totals = {
        "opening_balance_per_bank": money(opening) if opening is not None else None,
        "closing_balance_per_bank": money(closing) if closing is not None else None,
        "bank_net_movement": money(bank_net),
        "feed_net_movement": money(sum((f.amount for f in feed), Decimal(0))),
        "ledger_net_movement": money(ledger_net),
        "missing_in_feed_total": money(sums["missing_in_feed"]),
        "uncoded_total": money(sums["uncoded"]),
        "not_on_statement_total": money(sums["not_on_statement"]),
        "unmatched_transaction_total": money(sums["unmatched_transaction"]),
        "gst_coding_mismatch_total": money(sums["gst_coding_mismatch"]),
        "gst_coding_unchecked_total": money(sums["gst_coding_unchecked"]),
        "unexplained_difference": money(
            bank_net
            - sums["missing_in_feed"]
            - sums["uncoded"]
            + sums["not_on_statement"]
            + sums["unmatched_transaction"]
            - ledger_net
        ),
    }
    return {
        "statement_line_count": len(bank),
        "matched": matched,
        "matched_count": len(matched),
        "mismatches": mismatches,
        "totals": totals,
    }


def _period(payload: ReconcileRequested) -> str:
    return f"{payload.period_start.isoformat()}/{payload.period_end.isoformat()}"


def _unknown(payload: ReconcileRequested, missing: list[str], summary: str, **data: Any) -> AgentResult:
    return AgentResult(
        outcome=Outcome.UNKNOWN,
        summary=f"{summary} Nothing was reconciled.",
        data={"kind": KIND, "period": _period(payload), "currency": None, **data},
        missing=missing,
        documents_used=(),  # it names every statement that is a reason
    )


def _statements(ctx: AgentContext, client_id: str) -> tuple[list[list[StatementLine]], list[str]]:
    """The lines of each of the client's bank statements, in upload order; ids of unreadable ones.
    A file uploaded again (same bytes) is read once and its lines cited on each upload."""
    statements: list[list[StatementLine]] = []
    unreadable: list[str] = []
    read: dict[str, list[StatementLine] | None] = {}
    for doc in ctx.data.documents(client_id):
        if doc.doc_type != "bank_statement":
            continue
        if doc.sha256 in read:
            statements.append([replace(s, document_id=doc.id) for s in read[doc.sha256] or []])
            continue
        read[doc.sha256] = None
        try:
            content = ctx.data.document_content(client_id, doc.id)
            if content is None:
                raise DocumentIntegrityError("the document is no longer stored")
            lines = parse_statement(doc.id, content)
        except (DocumentIntegrityError, MalformedSource):
            unreadable.append(f"document:{doc.id}")
            continue
        read[doc.sha256] = lines
        statements.append(lines)
    return statements, unreadable


def _render_finding(finding: Finding) -> dict[str, Any]:
    out: dict[str, Any] = {"finding": finding.name}
    if finding.balances is not None:
        before, after = finding.lines
        stated, implied = finding.balances
        out |= {
            "date_before": before.date.isoformat(),
            "date_after": after.date.isoformat(),
            "balance_before": money(stated),
            "balance_after": money(implied),
            "difference": money(implied - stated),
        }
    refs = [_statement_ref(line) for line in finding.lines]
    return {**out, "lineage": refs, "suggested_fix": STATEMENT_FIX[finding.name]}


def _breaks_named(findings: Sequence[Finding]) -> str:
    """Where the balances do not run on, as dates, within what a summary holds; empty if nowhere."""
    breaks = [(f.lines[0].date.isoformat(), f.lines[1].date.isoformat()) for f in findings if f.name == BREAK]
    if not breaks:
        return ""
    if len(breaks) <= MAX_BREAKS_NAMED:
        return "Statement balances do not run on " + "; ".join(f"from {a} to {b}" for a, b in breaks) + "."
    dates = sorted({day for pair in breaks for day in pair})
    more = len(dates) - MAX_DATES_NAMED
    return (
        f"Statement balances do not run on in {len(breaks)} places, at lines dated "
        f"{', '.join(dates[:MAX_DATES_NAMED])}{f' and {more} later dates' if more > 0 else ''}."
    )


def _unusable(payload: ReconcileRequested, run: StatementRun) -> AgentResult:
    """Unknown for want of a usable bank side: only the findings that say why, and no figure."""
    names = {f.name for f in run.findings}
    reasons = [_breaks_named(run.findings)]
    if UNSETTLED in names:
        reasons.append("Two statements have lines of the same date and amount that no balance tells apart.")
    if EMPTY in names:
        reasons.append("No bank statement has a line in the period.")
    summary = " ".join(["The bank side is unknown.", *filter(None, reasons), "See statement_findings."])
    findings = [_render_finding(f) for f in run.findings]
    return _unknown(payload, ["document.bank_statement"], summary, statement_findings=findings)


def reconcile(ctx: AgentContext, payload: ReconcileRequested) -> AgentResult:
    client = ctx.data.client(payload.client_id)
    if client is None:
        return _unknown(payload, ["client"], "This firm has no such client.")
    profile = client.profile or {}
    value = profile.get(ORGANISATION)
    organisation = value.strip() if isinstance(value, str) else ""
    named = profile.get(BANK_ACCOUNT)  # a code is text ("090"); a number cannot name one
    bank_account = (named.strip() or None) if isinstance(named, str) else None
    has_statement = any(d.doc_type == "bank_statement" for d in ctx.data.documents(payload.client_id))
    missing = [] if organisation else [f"profile.{ORGANISATION}"]
    if named is not None and not isinstance(named, str):
        missing.append(f"profile.{BANK_ACCOUNT}")
    if not has_statement:
        missing.append("document.bank_statement")
    if missing:
        return _unknown(payload, missing, "A required input is missing (see missing).")

    statements, unreadable = _statements(ctx, payload.client_id)
    if unreadable:
        reason = (
            "A bank statement could not be read in the Australia layout; a partner or manager can withdraw "
            "it if it is the wrong file."
        )
        return _unknown(payload, unreadable, reason)
    run = build_run(statements, payload.period_start, payload.period_end)
    if not run.usable:
        return _unusable(payload, run)

    connector = Connector(XERO, ctx.settings)
    try:
        connector.base_url()
    except ConnectorNotVerified as exc:
        return AgentResult(
            outcome=Outcome.REFUSED, summary=f"Reconcile refused: {exc}. Nothing was reconciled."
        )
    try:
        body = connector.get_json(f"/organisations/{quote(organisation, safe='')}/bank-transactions")
        xero = parse_xero(body, bank_account)
    except BankAccountNotSettled:
        reason = (
            "Which Xero bank account the statement belongs to is not settled: set the client's "
            f"{BANK_ACCOUNT} to the code of one of the organisation's bank accounts in Xero."
        )
        return _unknown(payload, [f"profile.{BANK_ACCOUNT}"], reason)
    except (httpx.HTTPError, ValueError, ConnectorNotVerified) as exc:
        reason = f"Xero could not be read ({type(exc).__name__}), so the feed and its coding are unknown."
        return _unknown(payload, [f"connector.{XERO}"], reason)

    currency = account_currency(xero, payload.period_start, payload.period_end)
    if currency is None:
        reason = (
            "Xero does not settle the bank account's currency: neither the account nor its transactions "
            "in the period state one, or they state different ones."
        )
        return _unknown(payload, [f"connector.{XERO}"], reason)

    result = reconcile_lines(
        run.lines,
        xero,
        payload.period_start,
        payload.period_end,
        opening_settled=run.opening_settled,
        closing_settled=run.closing_settled,
    )
    counts = Counter(m["category"] for m in result["mismatches"])
    flags = ", ".join(f"{n} {category.replace('_', ' ')}" for category, n in sorted(counts.items()))
    summary = (
        f"Reconciled {result.pop('statement_line_count')} bank statement lines against the Xero bank "
        f"feed and coded bank transactions for {_period(payload)}: {result['matched_count']} three-way "
        f"matches; mismatches: {flags or 'none'}. Unexplained difference "
        f"{result['totals']['unexplained_difference']} {currency}. GST coding is flagged for the "
        "preparer, never recoded."
    )
    if run.findings:
        summary = " ".join(filter(None, [summary, _breaks_named(run.findings), "See statement_findings."]))
    return AgentResult(
        outcome=Outcome.OK,
        summary=summary,
        data={
            "kind": KIND,
            "period": _period(payload),
            "currency": currency,
            **result,
            "statement_findings": [_render_finding(f) for f in run.findings],
        },
        documents_used=(),  # every statement line of the period is cited
    )
