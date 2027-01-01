"""What is said of a run of bank statement lines (ISS-0056, ISS-0057): the advice for each finding, the finding as
``data.statement_findings`` has it, and the words for a summary. app/reconcile/statement_run.py finds; it has no
text. Both countries use this one set, but for the sentences that would be wrong for one of the layouts.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.reconcile.ledger_vs_feed_sources import StatementLine
from app.reconcile.shared import Lineage, document_ref, line_locator, money
from app.reconcile.statement_run import (
    BREAK,
    EMPTY,
    ORDER,
    PLACED,
    REPEATED,
    UNCHECKED,
    UNSETTLED,
    Finding,
)

# A shorter statement can make an ok run unknown: where another file has lines without balances on its first or
# last day, nothing tells one payment from two there (ISS-0095). Before and after the period that does no harm.
_WHOLE = (
    "that holds whole days, for the whole period, with a day before it and a day after it (days with lines)"
)
_BEST = f"Best is one {_WHOLE}"
STATEMENT_FIX = {
    BREAK: (
        "The later balance does not follow from the earlier one. Check whether a statement between these "
        "two lines is missing, and upload it. Or one of the two statements, or another one with a line "
        "between them, lacks lines (upload it again with all its lines) or is of another bank account: a "
        "partner or manager can withdraw the incomplete one, or the one that does not belong here, with a "
        "reason. Then run this again. If the balances still do not run on, the cause is elsewhere: upload a "
        f"statement with all its balances {_WHOLE}, and withdraw each other statement whose lines are all on it."
    ),
    UNSETTLED: (
        "These lines are on two statements with the same date and amount, and the stated balances do not "
        "show whether they are one payment or two. There are two ways out. Upload a statement that shows "
        f"the balance after each line. {_BEST}; a shorter one is mostly enough if it starts with a line of "
        "an earlier day and goes on past these lines to one of a later day. Or a partner or manager can "
        "withdraw a statement, with a reason: one that is a repeat or of another account (check with the "
        "client), or each one without balances, once a statement with balances has all its lines. Then run "
        "this again. If it is still unknown then, withdraw each other statement too whose lines are all on "
        "the one with balances."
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
        "without balances whose lines are all on it, with a reason. If the run is still unknown then, "
        "withdraw each other statement too whose lines are all on it."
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
# What would be wrong in India, where the layout states a closing balance on every row: nobody can upload a
# statement that shows more, or withdraw one that shows none.
_INDIA_FIX = {
    UNSETTLED: (
        "These lines are on two statements with the same date and amount, and the closing balances do not "
        "show whether they are one payment or two. There are two ways out. Upload one statement that has all "
        f"lines of these days. {_BEST}; a shorter one is mostly enough if it starts with a line of an earlier "
        "day and goes on past these lines to one of a later day. Or a partner or manager can withdraw a "
        "statement, with a reason: one that is a repeat or of another account (check with the client). Then "
        "run this again. If it is still unknown then, withdraw each other statement too whose lines are all "
        "on the one you uploaded."
    ),
    ORDER: (
        "These lines of one day run on in more than one order, so the balance before or after them is not "
        "settled. Take the opening or closing balance from the bank, or upload one statement that has all "
        f"lines of that day. {_BEST}; a shorter one, from a line of an earlier day than these to one of a "
        "later day, is mostly enough, but can make the run unknown."
    ),
}
_BREAK_IN_ONE_FILE = (
    "These two rows are in the same file, and the later balance does not follow from the earlier one. Mostly "
    "lines between them are missing from the file: export the statement again with all its lines and upload it. "
    "The incomplete file stays in the way until a partner or manager withdraws it, with a reason. Or another "
    "statement that has a line between these rows is of another bank account, or this file is: withdraw the one "
    "that does not belong here. Then run this again."
)
# A task summary holds 4000 characters: past these counts it names each date once, then only the first.
MAX_BREAKS_NAMED = 40
MAX_DATES_NAMED = 250


def fix_for(finding: Finding) -> str:
    """The advice for a finding. Where a break is within one file, no other statement is missing there."""
    if finding.name == BREAK and len({line.document_id for line in finding.lines}) == 1:
        return _BREAK_IN_ONE_FILE
    return STATEMENT_FIX[finding.name]


def india_fix(finding: Finding) -> str:
    """The same on statements of India's layout."""
    return _INDIA_FIX.get(finding.name) or fix_for(finding)


def statement_ref(line: StatementLine) -> Lineage:
    return document_ref(line.document_id, line_locator(line.line))


def render_finding(finding: Finding, suggested_fix: str) -> dict[str, Any]:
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
    refs = [statement_ref(line) for line in finding.lines]
    return {**out, "lineage": refs, "suggested_fix": suggested_fix}


def breaks_named(findings: Sequence[Finding]) -> str:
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


def why_unusable(findings: Sequence[Finding]) -> str:
    """The findings that leave a run without a usable bank side, for a summary."""
    names = {f.name for f in findings}
    reasons = [breaks_named(findings)]
    if UNSETTLED in names:
        reasons.append("Two statements have lines of the same date and amount that no balance tells apart.")
    if EMPTY in names:
        reasons.append("No bank statement has a line in the period.")
    return " ".join([*filter(None, reasons), "See statement_findings."])


def with_findings(summary: str, findings: Sequence[Finding]) -> str:
    """The summary of a run that is ok, and what was found of its statements."""
    if not findings:
        return summary
    return " ".join(filter(None, [summary, breaks_named(findings), "See statement_findings."]))
