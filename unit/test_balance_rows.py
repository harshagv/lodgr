"""Opening and closing balance rows of bank statements (ISS-0108): what they say of the lines of their own file.

A row is written ``(day of July 2026, amount, balance)``, with None as the amount of a balance row; days below 1 are in
June. ``a:2`` is the first row of file ``a`` (the header is line 1).
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from itertools import permutations

import pytest

from app.reconcile.balance_rows import run_of
from app.reconcile.ledger_vs_feed_sources import StatementLine
from app.reconcile.statement_run import StatementRun

Row = tuple[int, int | None, int | None]
JULY = (date(2026, 7, 1), date(2026, 7, 31))
BREAK, ORDER, REPEATED = "balances_do_not_run_on", "line_order_not_settled", "repeated_lines"


def file(name: str, rows: Sequence[Row]) -> list[StatementLine]:
    return [
        StatementLine(
            name,
            n,
            date(2026, 6, 30) + timedelta(days=day),
            Decimal(amount or 0),
            None if balance is None else Decimal(balance),
            balance_only=amount is None,
        )
        for n, (day, amount, balance) in enumerate(rows, start=2)
    ]


def run(period: tuple[date, date] = JULY, **files: Sequence[Row]) -> StatementRun:
    """The run of these files, uploaded in the order given."""
    return run_of([file(name, rows) for name, rows in files.items()], *period)


def found(r: StatementRun) -> list[tuple[str, str]]:
    return [(f.name, " ".join(f"{s.document_id}:{s.line}" for s in f.lines)) for f in r.findings]


def ends(r: StatementRun) -> tuple[Decimal | None, Decimal | None]:
    """The opening and closing balances a reader of the run may give."""
    first, last = r.lines[0], r.lines[-1]
    opening = first.balance - first.amount if r.opening_settled and first.balance is not None else None
    return opening, last.balance if r.closing_settled else None


# The 20th, 500 in and out again: from 1,000 as listed, from 1,500 read from the bottom.
IN_OUT: list[Row] = [(20, 500, 1500), (20, -500, 1000)]


@pytest.mark.parametrize(
    ("rows", "balance"),
    [
        ([(20, None, 1000), *IN_OUT, (20, None, 1000)], 1000),
        ([(20, None, 1500), *IN_OUT, (20, None, 1500)], 1500),
        ([(1, None, 1500), *IN_OUT, (31, None, 1500)], 1500),
        ([(20, None, 1000), *IN_OUT], 1000),
        ([(19, None, 1500), *IN_OUT], 1500),
        ([*IN_OUT, (20, None, 1000)], 1000),
        ([*IN_OUT, (20, None, 1500)], 1500),
        # Two rows before the lines: the one of the day before is asked, and the other one does not disagree.
        ([(1, None, 1000), (19, None, 1000), *IN_OUT], 1000),
        # A row at each end counts whatever its day, also where the days of the two are in no order.
        ([(25, None, 1000), *IN_OUT, (25, None, 1000)], 1000),
        ([(10, None, 1500), *IN_OUT, (10, None, 1500)], 1500),
    ],
)
def test_the_rows_of_a_day_say_which_way_it_runs(rows: list[Row], balance: int) -> None:
    # What runs on as listed may as well be listed newest first. The rest is, but for its rows.
    for listed in (rows, rows[::-1]) if balance == 1000 else (rows,):
        r = run(a=listed)
        assert (r.usable, found(r), ends(r), len(r.lines)) == (True, [], (balance, balance), 2)


@pytest.mark.parametrize(
    "rows",
    [
        [*IN_OUT, (21, None, 1500)],
        [(21, None, 1000), *IN_OUT[::-1]],
        [(18, None, 1500), *IN_OUT],
        [(1, None, 1000), *IN_OUT],
        [IN_OUT[0], (20, None, 1500), IN_OUT[1]],
    ],
    ids=["day-after", "day-after-on-top", "two-days-before", "first-of-month", "between"],
)
def test_a_row_that_may_be_the_balance_of_another_time_settles_nothing(rows: list[Row]) -> None:
    r = run(a=rows)
    assert (r.usable, ends(r), len(r.lines)) == (True, (None, None), 2)
    assert [name for name, _ in found(r)] == [ORDER]


@pytest.mark.parametrize(
    ("rows", "where"),
    [
        ([(20, None, 1000), *IN_OUT, (20, None, 1500)], "a:4 a:5"),
        ([(20, None, 900), *IN_OUT], "a:2 a:3"),
        # The row at the top alone would settle the day, but the one between shows that the file lacks a line.
        ([(20, None, 1000), IN_OUT[0], (20, None, 1400), IN_OUT[1]], "a:3 a:4"),
    ],
    ids=["both", "one", "between"],
)
def test_rows_that_fit_neither_order_are_a_break_and_settle_nothing(rows: list[Row], where: str) -> None:
    r = run(a=rows)
    assert not r.usable and (BREAK, where) in found(r)


@pytest.mark.parametrize(
    ("rows", "where", "lines"),
    [
        ([(20, None, 1000), *IN_OUT, (21, None, 1200)], "a:4 a:5", "a:3 a:4"),
        # The row of the 20th would do alone, but the other one shows that a line of the file is missing.
        ([(1, None, 1200), (20, None, 1000), *IN_OUT], "a:2 a:3", "a:4 a:5"),
    ],
)
def test_a_break_beside_the_period_settles_nothing_either(rows: list[Row], where: str, lines: str) -> None:
    r = run((date(2026, 7, 20), date(2026, 7, 20)), a=rows)
    assert (r.usable, ends(r)) == (True, (None, None))
    assert found(r) == [(BREAK, where), (ORDER, lines)]


@pytest.mark.parametrize("day", [10, 25])
def test_rows_around_the_lines_of_a_day_stand_where_they_are_whatever_their_date(day: int) -> None:
    # Both bear the day of the export, or the first of the statement's month.
    r = run(a=[(day, None, 1000), (20, 500, 1500), (20, -200, 1300), (day, None, 1300)])
    assert (r.usable, found(r), ends(r)) == (True, [], (1000, 1300))
    r = run(a=[(day, None, 1000), (20, 500, 1500), (day, None, 1400)])
    assert (r.usable, [name for name, _ in found(r)]) == (False, [BREAK])


def test_the_rows_of_a_file_beat_a_neighbour_that_fits_the_other_order() -> None:
    day = [(20, None, 1000), *IN_OUT, (20, None, 1000)]
    for files in ({"a": day, "b": [(22, 5, 1505)]}, {"b": [(22, 5, 1505)], "a": day}):
        r = run(**files)
        assert (r.usable, found(r)) == (False, [(BREAK, "a:4 b:2")])
        twentieth = run((date(2026, 7, 20), date(2026, 7, 20)), **files)
        assert (found(twentieth), ends(twentieth)) == ([(BREAK, "a:4 b:2")], (1000, 1000))
    # Without its rows the day would be read from the bottom, and nothing would be missing.
    assert found(run(a=IN_OUT, b=[(22, 5, 1505)])) == []


def test_what_the_rows_of_one_copy_settle_holds_for_every_copy() -> None:
    files = {
        "rows": [(20, None, 1500), *IN_OUT],
        "plain": IN_OUT,
        "turned": IN_OUT[::-1],
        "later": [*IN_OUT, (22, None, 1000)],
    }
    for names in permutations(files):
        r = run(**{name: files[name] for name in names})
        assert (r.usable, ends(r), len(r.lines)) == (True, (1500, 1500), 2)
        assert [name for name, _ in found(r)] == [REPEATED]
        assert {s.document_id for s in r.lines} == {names[0]}  # the first uploaded is cited


def test_a_file_for_each_day_with_its_rows_hides_no_missing_day() -> None:
    """Accounts whose days come back to a balance they had, a file for each day with an opening and a closing row. With
    every file the figures are the bank's; without one in the middle that moves the balance the run is unknown."""
    rng = random.Random(108)  # noqa: S311 - test data, not a secret
    missing = 0
    for _ in range(400):
        balance, days = 1000, []
        for day in range(1, rng.randint(4, 7)):
            rows: list[Row] = [(day - rng.randint(0, 1), None, balance)]
            for _ in range(rng.choice([1, 2, 2, 3, 4])):
                amount = -rows[-1][1] if rows[-1][1] and rng.random() < 0.6 else rng.choice([500, -500, 200])
                balance += amount
                rows.append((day, amount, balance))
            days.append([*rows, (day, None, balance)])
        files = {f"d{n}": rows[:: rng.choice([1, -1])] for n, rows in enumerate(days)}
        r = run(**dict(rng.sample(sorted(files.items()), len(files))))
        assert (r.usable, found(r), ends(r)) == (True, [], (1000, balance))
        assert [int(s.balance or 0) for s in r.lines] == [
            b for rows in days for _, a, b in rows if a is not None
        ]
        gap = rng.randrange(1, len(days) - 1)
        if days[gap][0][2] != days[gap][-1][2]:
            missing += 1
            left = run(**{name: rows for name, rows in files.items() if name != f"d{gap}"})
            assert not left.usable
            [(name, where)] = found(left)
            assert name == BREAK and [ref.split(":")[0] for ref in where.split()] == [
                f"d{gap - 1}",
                f"d{gap + 1}",
            ]
    assert missing > 100
