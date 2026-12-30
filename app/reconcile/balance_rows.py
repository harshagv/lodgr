"""Opening and closing balance rows of bank statements (ISS-0057, ISS-0108): dated rows that move nothing.

The contract is tests/scenarios/in/test_bank_reco_in.py, "A dated row that moves nothing" and "A statement of one day
runs the way its own balance rows say". Such a row is no line, but what it states is not ignored:

- It is taken out before statements are compared, or a month's own opening row would hide that its lines are
  those of the year's statement.
- Its balance has to run on with the rows beside it in its own file. Where it does not, lines are missing from that
  file: a break like any other, which leaves the run usable only beside the period (:func:`run_of`).
- It says in which order the lines of a one-day file run, where they run on in both (:func:`_shown`).

What is known of all the files together is the work of app/reconcile/statement_run.py. This module is pure too.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from app.reconcile.ledger_vs_feed_sources import StatementLine
from app.reconcile.statement_run import BREAK, Finding, StatementRun, build_run

Rows = list[StatementLine]


@dataclass(frozen=True)
class _File:
    lines: Rows
    ordered: bool  # its balance rows show that ``lines`` is oldest first; else they are as listed
    breaks: list[Finding]


def run_of(statements: Sequence[Sequence[StatementLine]], start: date, end: date) -> StatementRun:
    """The run that the statements' lines form in the period, and what is to be said about it. ``statements``
    holds the rows of each file as it lists them, in upload order."""
    files = [_read(list(rows)) for rows in statements]
    ordered = {n for n, file in enumerate(files) if file.ordered}
    run = build_run([file.lines for file in files], start, end, ordered)
    breaks = [f for file in files for f in file.breaks if f.lines[0].date <= end and f.lines[1].date >= start]
    inside = [f for f in breaks if f.lines[0].date >= start and f.lines[1].date <= end]
    if inside:  # when unknown, only what makes it so
        return replace(run, findings=(*inside, *(() if run.usable else run.findings)), usable=False)
    return replace(run, findings=(*breaks, *run.findings)) if run.usable else run


def _read(rows: Rows) -> _File:
    lines = _moving(rows)
    if len(lines) == len(rows):
        return _File(lines, False, [])
    shown = _shown(rows)
    return _File(shown or lines, shown is not None, _breaks(rows))


def _moving(rows: Rows) -> Rows:
    """The lines among them."""
    return [row for row in rows if not row.balance_only]


def _by_date(rows: Rows) -> Rows:
    return sorted(rows, key=lambda row: row.date)


def _ways(rows: Rows) -> list[Rows]:
    """The orders, oldest first, in which the bank may have these rows of a file: as listed; from the bottom;
    or the lines from the bottom, but with the opening row at the top and the closing one at the bottom. The
    dates show which. Where they show none, each day by itself runs as listed or from the bottom; and the rows
    around the lines of one day are where the file has them, whatever their dates."""
    listed = [i for i, row in enumerate(rows) if not row.balance_only]
    top, bottom = (listed[0], listed[-1] + 1) if listed else (0, 0)
    ways = [rows, rows[::-1], rows[:top] + rows[top:bottom][::-1] + rows[bottom:]]
    dated = [way for way in ways if way == _by_date(way)]
    around = top > 0 and bottom < len(rows) and rows[top].date == rows[bottom - 1].date
    return dated or [_by_date(rows), _by_date(ways[1]), *(ways if around else [])]


def _gaps(way: Rows) -> list[Finding]:
    """Where a stated balance does not follow from the one stated before it."""
    gaps = []
    before: StatementLine | None = None
    expected = Decimal(0)
    for row in way:
        expected += row.amount
        if row.balance is None:
            continue
        if before is not None and before.balance is not None and expected != row.balance:
            implied = row.balance - (expected - before.balance)
            gaps.append(Finding(BREAK, (before, row), (before.balance, implied)))
        before, expected = row, row.balance
    return gaps


def _breaks(rows: Rows) -> list[Finding]:
    """Where a balance row of a file does not run on with the rows beside it. Of the ways to read the file it is
    the one in which the lines run on best, and then the balance rows."""
    found = []
    for way in _ways(rows):
        gaps = _gaps(way)
        beside = [f for f in gaps if any(row.balance_only for row in f.lines)]
        found.append((len(gaps) - len(beside), len(beside), beside))
    return min(found, key=lambda way: way[:2])[2]


def _fitting(rows: Rows) -> dict[object, Rows]:
    """The lines oldest first, for each order of them in which all these rows run on."""
    orders: dict[object, Rows] = {}
    for way in _ways(rows):
        if not _gaps(way):
            lines = _moving(way)
            orders.setdefault(tuple((s.date, s.amount, s.balance) for s in lines), lines)
    return orders


def _shown(rows: Rows) -> Rows | None:
    """The lines of a file of one day, oldest first, if its balance rows leave one order for them. A row at one end only
    counts if it bears that day or the day before: else it may be the balance of another time. Nor does one between two lines
    count, as it may repeat a balance at the top of a page. If all the rows run on in no order, lines are missing, and
    nothing is shown."""
    listed = [i for i, row in enumerate(rows) if not row.balance_only]
    if len({rows[i].date for i in listed}) != 1:
        return None
    first, last = listed[0], listed[-1]
    day, both = rows[first].date, first > 0 and last < len(rows) - 1
    asked = [
        row
        for i, row in enumerate(rows)
        if not row.balance_only or (not first < i < last and (both or 0 <= (day - row.date).days <= 1))
    ]
    orders = _fitting(asked)
    if len(orders) != 1 or orders.keys() != _fitting(rows).keys():
        return None
    return next(iter(orders.values()))
