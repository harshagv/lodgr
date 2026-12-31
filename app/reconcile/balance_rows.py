"""Opening and closing balance rows of bank statements (ISS-0057, ISS-0107, ISS-0108): dated rows that move nothing.

The contract is tests/scenarios/in/test_bank_reco_in.py, "A dated row that moves nothing" and "A statement of one day
runs the way its own balance rows say", and what tests/scenarios/au/test_ledger_vs_feed_au.py adds for lines
without a balance. Such a row is no line, but what it states is not ignored:

- It is taken out before statements are compared, or a month's own opening row would hide that its lines are
  those of the year's statement.
- Its balance has to run on with the rows beside it in its own file. Where it does not, lines are missing from that
  file: a break like any other, which leaves the run usable only beside the period (:func:`run_of`).
- It says in which order the lines of a one-day file run, where they run on in both (:func:`_shown`).
- Where another balance of its file agrees with it, it states what the first or the last line leaves blank
  (:func:`_stated`).

The last two hold for every copy of the same lines (:func:`_shared`). What the files say together is the work of
app/reconcile/statement_run.py. This module is pure too.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from app.reconcile.ledger_vs_feed_sources import StatementLine
from app.reconcile.settled_by import settled_by
from app.reconcile.statement_run import BREAK, Finding, StatementRun, build_run, line_orders

Rows = list[StatementLine]
Cells = tuple[tuple[date, Decimal, Decimal | None], ...]  # what makes lines the same in two files
End = tuple[int, Decimal]  # a line by its place in the file, and the balance after it


@dataclass(frozen=True)
class _File:
    """The lines of a file, and what its balance rows say of them."""

    listed: Rows
    # Those in which the lines may run, oldest first; none if their balances run on in no order.
    orders: list[Rows]
    shown: bool = False  # the balance rows leave one of them
    first: Decimal | None = None  # the balance after the first line, where only the rows state it
    last: Decimal | None = None
    breaks: Sequence[Finding] = ()

    @property
    def lines(self) -> Rows:
        """In the order they are known to run in, else as listed; with what the rows state."""
        lines = list(self.orders[0] if self.orders else self.listed)
        for at, balance in ((0, self.first), (-1, self.last)):
            if balance is not None:
                lines[at] = replace(lines[at], balance=balance)
        return lines


def run_of(statements: Sequence[Sequence[StatementLine]], start: date, end: date) -> StatementRun:
    """The run that the statements' lines form in the period, what is to be said about it, and which statements
    without a line in the period it rests on. ``statements`` holds the rows of each file as it lists them, in upload order."""
    run = _run(statements, start, end)
    if not run.usable:
        return run
    left = run.steps_left

    def again(some: Sequence[Sequence[StatementLine]]) -> StatementRun:
        nonlocal left
        made = _run(some, start, end, left)
        left = made.steps_left
        return made

    return replace(run, rests_on=settled_by(run, statements, start, end, again))


def _run(
    statements: Sequence[Sequence[StatementLine]], start: date, end: date, steps: int | None = None
) -> StatementRun:
    files = _shared([_read(rows) for rows in statements])
    ordered = {n for n, file in enumerate(files) if len(file.orders) == 1}
    run = build_run([file.lines for file in files], start, end, ordered, steps)
    breaks = [f for file in files for f in file.breaks if f.lines[0].date <= end and f.lines[1].date >= start]
    inside = [f for f in breaks if f.lines[0].date >= start and f.lines[1].date <= end]
    if inside:  # when unknown, only what makes it so
        return replace(run, findings=(*inside, *(() if run.usable else run.findings)), usable=False)
    return replace(run, findings=(*breaks, *run.findings)) if run.usable else run


def _read(listed: Sequence[StatementLine]) -> _File:
    rows = [row for row in listed if row.balance is not None or not row.balance_only]
    lines = _moving(rows)
    if len(lines) == len(rows) or not lines:
        return _File(lines, line_orders(lines) if lines else [], breaks=_breaks(rows))
    shown = _shown(rows)
    orders = line_orders(lines) if shown is None else [shown]
    ends = [_stated(rows, order) for order in orders]
    first, last = (_agreed([end[n] for end in ends]) for n in (0, 1))
    return _File(lines, orders, shown is not None, first, last, _breaks(rows))


def _agreed(ends: list[End | None]) -> Decimal | None:
    """The balance after the line at one end of a file, if that is the same line in every order."""
    [end] = set(ends) if len(set(ends)) == 1 else [None]
    return end and end[1]


def _moving(rows: Rows) -> Rows:
    """The lines among them."""
    return [row for row in rows if not row.balance_only]


def _by_date(rows: Rows) -> Rows:
    return sorted(rows, key=lambda row: row.date)


def _cells(lines: Rows) -> Cells:
    return tuple((line.date, line.amount, line.balance) for line in lines)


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


def _beside(gap: Finding) -> bool:
    """Whether it is next to a balance row."""
    return any(row.balance_only for row in gap.lines)


def _cost(way: Rows) -> tuple[int, int]:
    """How badly the lines run on, and then the balance rows. The bank's order is the best one."""
    beside = [_beside(gap) for gap in _gaps(way)]
    return beside.count(False), beside.count(True)


def _breaks(rows: Rows) -> list[Finding]:
    """Where a balance row of a file does not run on with the rows beside it."""
    return [gap for gap in _gaps(min(_ways(rows), key=_cost)) if _beside(gap)]


def _fitting(rows: Rows) -> dict[Cells, Rows]:
    """The lines oldest first, for each order of them in which all these rows run on."""
    ways = [_moving(way) for way in _ways(rows) if not _gaps(way)]
    return {_cells(lines): lines for lines in reversed(ways)}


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


def _balance_after(way: Rows, at: int) -> tuple[Decimal | None, bool]:
    """The balance after a row, as the nearest stated ones on either side of it have it (None if these do not agree),
    and whether there is one on either side while the row itself has none."""
    known = [i for i, row in enumerate(way) if row.balance is not None]
    before, after = (
        next((i for i in reversed(known) if i <= at), None),
        next((i for i in known if i >= at), None),
    )
    found = set()
    if before is not None:
        found.add((way[before].balance or Decimal(0)) + sum(row.amount for row in way[before + 1 : at + 1]))
    if after is not None:
        found.add((way[after].balance or Decimal(0)) - sum(row.amount for row in way[at + 1 : after + 1]))
    return found.pop() if len(found) == 1 else None, before != after and None not in (before, after)


def _stated(rows: Rows, order: Rows) -> tuple[End | None, End | None]:
    """What the balance rows of a file state of its first line and of its last one, if the lines run in this order:
    the row before them has the balance before the first line, the one after them that after the last. Only what
    the line itself leaves blank, and only if another stated balance agrees with the row: one that nothing agrees with
    may be the balance of another time. Where a row may stand before the lines or after them, what it
    states must be the same."""
    ways = [way for way in _ways(rows) if _cells(_moving(way)) == _cells(order)]
    best = min(map(_cost, ways), default=None)
    ends: list[End | None] = []
    for end in (0, -1):
        found = [
            _balance_after(way, [i for i, row in enumerate(way) if not row.balance_only][end])
            for way in ways
            if _cost(way) == best
        ]
        balances = {balance for balance, _ in found}
        [balance] = balances if len(balances) == 1 and any(by_row for _, by_row in found) else [None]
        ends.append(None if balance is None else (order[end].line, balance))
    return ends[0], ends[1]


def _shared(files: list[_File]) -> list[_File]:
    """What the balance rows of one copy of the same lines settle or state holds for every copy, so one that was saved
    without them is still a copy. Where the rows of two copies tell these apart, by another order or another
    balance, they are not the same lines; a third one that may be a copy of either is left as it is."""
    copies: defaultdict[frozenset[Cells], list[int]] = defaultdict(list)
    for n, file in enumerate(files):
        if file.orders:
            copies[frozenset(map(_cells, (file.orders[0], _by_date(file.orders[0][::-1]))))].append(n)
    shared = list(files)
    for same in copies.values():
        if not any(files[n].shown or {files[n].first, files[n].last} != {None} for n in same):
            continue
        orders = {n: {_cells(order): order for order in files[n].orders} for n in same}
        known = {cells for n in same for cells in orders[n] if len(orders[n]) == 1}
        wanted: list[Cells | None] = [*known] or [None]
        for cells in wanted:
            alike = [n for n in same if cells is None or known & orders[n].keys() == {cells}]
            first, last = ({getattr(files[n], end) for n in alike} - {None} for end in ("first", "last"))
            if len(first) > 1 or len(last) > 1:
                continue
            for n in alike:
                order = files[n].orders if cells is None else [orders[n][cells]]
                shared[n] = replace(
                    files[n], orders=order, first=min(first, default=None), last=min(last, default=None)
                )
    return shared
