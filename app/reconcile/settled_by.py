"""Which bank statements without a line in the period its result rests on (ISS-0112).

The contract is tests/scenarios/test_document_withdrawal.py item 5, "A statement that settled a balance": on a day that comes
back to a balance it had, a statement of another month can be all that shows the opening or the closing balance. It
is on record then, so that its withdrawal flags the result; one that merely runs on with the period is not.

Whether the result stands without some statements is asked of the run itself, made again without them. Nearly always it
stands without all of them, and that is the only question. Else the nearest ones are added until it stands,
and of these every one is left out again that it can do without. Last, a statement can be missed though the result
stands without all: the others then leave a gap, and a day may fit on its other side as well.

MAX_WORK holds for all these runs together, as a client may have uploaded a statement for each day of years. It counts
statements and lines, never the time. When it is used up, more statements may be named than are needed.
This module is pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date, timedelta
from decimal import Decimal

from app.reconcile.ledger_vs_feed_sources import StatementLine
from app.reconcile.statement_run import StatementRun, line_orders

# About the work of comparing two statements. A line is some ten of these, so they are some five seconds.
MAX_WORK = 5_000_000
NEAR = 32  # statements that are each left out alone
Files = Sequence[Sequence[StatementLine]]


def settled_by(
    run: StatementRun, files: Files, start: date, end: date, again: Callable[[Files], StatementRun]
) -> tuple[str, ...]:
    """The documents among ``files`` without a line from ``start`` to ``end`` without which ``run``, the usable run of all
    of them, would not be usable, or lack a balance that it gives. Where several would each do alone, one of
    them. ``again`` makes the run of some of the files."""
    lines = [[row for row in rows if not row.balance_only] for rows in files]
    inside = {n for n, rows in enumerate(lines) if any(start <= row.date <= end for row in rows)}
    left = MAX_WORK

    def stands(some: Sequence[int]) -> bool:
        """Whether the run stands on these and those with a line in the period. Not known if that is too much work."""
        nonlocal left
        asked = [files[n] for n in sorted(inside.union(some))]
        left -= len(asked) ** 2 + 10 * sum(map(len, asked))
        return left >= 0 and _holds(run, again(asked))

    def distance(n: int) -> timedelta:
        return min(start - row.date if row.date < start else row.date - end for row in lines[n])

    outside = [n for n, rows in enumerate(lines) if rows and n not in inside]
    if not outside:
        return ()
    # By what they say, so that nothing depends on the upload order but which one of two equal files is named.
    outside.sort(key=lambda n: (distance(n), _content(files[n]), n))
    few = 0
    while few < len(outside) and not stands(outside[:few]):
        few = max(1, 2 * few) if left > 0 else len(outside)
    needed = sorted(outside[:few], key=lambda n: (lines[n][0].date, _content(files[n]), n))
    size = len(needed)
    while size and left > 0:
        for at in reversed(range(0, len(needed), size)):
            if left > 0 and stands(rest := needed[:at] + needed[at + size :]):
                needed = rest
        size //= 2
    near = outside[: max(few, NEAR)]
    if (needed or any(_either_way(lines[n]) for n in inside)) and stands(near):
        for n in near[:NEAR]:
            if n not in needed and not stands([m for m in near if m != n]) and left >= 0:
                needed.append(n)
    return tuple(files[n][0].document_id for n in sorted(needed))


def _content(rows: Sequence[StatementLine]) -> list[tuple[date, Decimal, bool, Decimal]]:
    return [(row.date, row.amount, row.balance is None, row.balance or Decimal(0)) for row in rows]


def _either_way(lines: list[StatementLine]) -> bool:
    """Whether the lines of a file run on in two orders."""
    orders = line_orders(lines)
    return any(order != orders[0] for order in orders)


def _holds(run: StatementRun, other: StatementRun) -> bool:
    """Whether the other run has the same lines of the period (on whichever copy), and every balance that the run gives."""
    lines, others = (sorted((row.date, row.amount) for row in r.lines) for r in (run, other))
    if not other.usable or lines != others:
        return False
    return all(given in (None, same) for given, same in zip(_ends(run), _ends(other), strict=True))


def _ends(run: StatementRun) -> tuple[Decimal | None, Decimal | None]:
    """The opening and closing balance that the run gives."""
    first, last = run.lines[0], run.lines[-1]
    opening = None if first.balance is None or not run.opening_settled else first.balance - first.amount
    return opening, last.balance if run.closing_settled else None
