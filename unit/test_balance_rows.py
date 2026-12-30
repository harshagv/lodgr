"""Opening and closing balance rows of bank statements (ISS-0107, ISS-0108): what they say of the lines of their own
file, and of the copies of these lines.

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
        [(20, None, None), *IN_OUT, (21, None, 1500)],  # a row without a balance is no row at the other end
    ],
    ids=["day-after", "day-after-on-top", "two-days-before", "first-of-month", "between", "blank-row"],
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


# Three days of Australia's layout, where a balance may be blank: from 1,000 to 965.
BLANK: list[Row] = [(2, -50, None), (3, 20, None), (6, -5, None)]


@pytest.mark.parametrize(
    ("rows", "opening", "closing", "unchecked"),
    [
        ([(1, None, 1000), *BLANK, (31, None, 965)], 1000, 965, ""),
        ([(1, None, 1000), BLANK[0], (3, 20, 970), BLANK[2]], 1000, None, "a:5"),
        ([BLANK[0], (3, 20, 970), BLANK[2], (31, None, 965)], None, 965, "a:2"),
        # Nothing agrees with it, so it may be the balance of another time.
        ([(1, None, 1000), *BLANK], None, None, "a:3 a:4 a:5"),
        ([*BLANK, (31, None, 965)], None, None, "a:2 a:3 a:4"),
        # Nor does a row without a balance, nor one between the lines give the first line its own.
        ([(1, None, 1000), *BLANK, (31, None, None)], None, None, "a:3 a:4 a:5"),
        ([BLANK[0], (2, None, 950), *BLANK[1:], (31, None, 965)], None, 965, "a:2 a:4"),
        # Newest first with the opening row at the top, or a closing row there: before the first line it is 1,000 in both.
        ([(20, None, 1000), (20, 500, 1000), (20, -500, None)], 1000, 1000, ""),
        # The last row stands after the lines as listed, or before them if read from the bottom: 1,500 is the balance
        # at the end or at the beginning, and nothing says which.
        (
            [(20, -500, None), (20, None, 1500), (20, 500, None), (20, -500, None), (20, None, 1500)],
            None,
            None,
            "a:2 a:4 a:5",
        ),
    ],
)
def test_rows_state_what_the_first_and_the_last_line_leave_blank(
    rows: list[Row], opening: int | None, closing: int | None, unchecked: str
) -> None:
    for listed in (rows, rows[::-1]) if rows[0][0] != rows[-1][0] else (rows,):
        r = run(a=listed)
        assert (r.usable, ends(r)) == (True, (opening, closing))
        assert [name for name, _ in found(r)] == (["balance_not_stated"] if unchecked else [])
    r = run(a=rows)
    assert [where for _, where in found(r)] == ([unchecked] if unchecked else [])


def test_a_row_is_held_against_the_next_stated_balance_across_blank_ones() -> None:
    r = run(a=[(1, None, 1000), (2, -50, None), (3, 20, 900), (6, -5, None), (31, None, 890)])
    assert (r.usable, found(r)) == (False, [(BREAK, "a:2 a:4"), (BREAK, "a:4 a:6")])
    assert r.findings[0].balances == (1000, 930)
    # Beside the period the first is a note, and the row states nothing.
    r = run(
        (date(2026, 7, 3), date(2026, 7, 6)), a=[(1, None, 1000), (2, -50, None), (3, 20, 900), (6, -5, 895)]
    )
    assert (r.usable, found(r), ends(r)) == (True, [(BREAK, "a:2 a:4")], (880, 895))


def in_every_order(count: int, total: int, *balances: int | None, **files: Sequence[Row]) -> None:
    for order in permutations(files):
        r = run(**{name: files[name] for name in order})
        assert (r.usable, len(r.lines), sum(s.amount for s in r.lines)) == (True, count, total), order
        assert ends(r) == balances, order


def test_what_the_rows_of_one_copy_state_holds_for_every_copy() -> None:
    both = [(1, None, 1000), *BLANK, (31, None, 965)]
    in_every_order(3, -35, 1000, 965, a=both, b=BLANK, c=BLANK[::-1])
    # The first line's from one copy, the last line's from another one.
    lines: list[Row] = [BLANK[0], (3, 20, 970), BLANK[2]]
    in_every_order(3, -35, 1000, 965, a=[(1, None, 1000), *lines], b=[*lines, (6, None, 965)], c=lines)
    # The rows show which way the lines of the 20th run, and the copies list them either way.
    day: list[Row] = [(20, -20, None), (20, -30, 950)]
    in_every_order(2, -50, 1000, 950, a=[(20, None, 1000), *day], b=day, c=day[::-1])


def test_copies_of_which_one_has_a_row_that_ends_the_file_give_one_result() -> None:
    lines: list[Row] = [(7, 200, None), (7, -500, 1800), (6, 200, None), (6, -200, None)]
    for period in (JULY, (date(2026, 7, 6), date(2026, 7, 6))):
        for order in ("ab", "ba"):
            files = {"a": [(8, None, 2000), *lines], "b": [*lines, (5, None, 2300)]}
            r = run(period, **{name: files[name] for name in order})
            assert (r.usable, ends(r)[0]) == (True, 2300), order
            assert ends(r)[1] == (2000 if period == JULY else None), order


def test_rows_tell_two_payments_of_a_day_apart() -> None:
    first: list[Row] = [(20, None, 1000), (20, 200, None), (20, None, 1200)]
    second: list[Row] = [(20, None, 1200), (20, 200, None), (20, None, 1400)]
    in_every_order(2, 400, 1000, 1400, a=first, b=second)
    # A third file with such a line alone may be a copy of either.
    for order in permutations("abc"):
        r = run(**{name: {"a": first, "b": second, "c": [(20, 200, None)]}[name] for name in order})
        assert (r.usable, found(r)) == (False, [("repeat_not_settled", "a:3 b:3 c:2")])


def test_complete_statements_with_blank_balances_give_the_right_result_in_every_order() -> None:
    """Made-up accounts, one file for each day, with rows or without them, and copies of some."""
    given = 0
    for seed in range(1500):
        rng = random.Random(seed)  # noqa: S311 (made-up accounts, no secret)
        balance, days = rng.choice([1000, 1500]), rng.randint(1, 3)
        opening, total, count = balance, 0, 0
        files: dict[str, list[Row]] = {}
        for day in range(6, 6 + days):
            before, lines = balance, []
            for _ in range(rng.choice([1, 2, 2, 3])):
                amount = rng.choice([500, -500, 200, -200])
                balance += amount
                lines.append((day, amount, None if rng.random() < 0.6 else balance))
            total, count = total + balance - before, count + len(lines)
            newest_first = rng.random() < 0.4
            for copy in range(rng.choice([1, 1, 2])):
                top: list[Row] = [(day - rng.randint(0, 1), None, before)] if rng.random() < 0.6 else []
                bottom: list[Row] = [(day, None, balance)] if rng.random() < 0.6 else []
                rows = [*top, *lines, *bottom]
                files[f"{day}-{copy}"] = rows[::-1] if newest_first else rows
        results = set()
        for order in [list(files), list(files)[::-1], rng.sample(list(files), len(files))]:
            r = run(**{name: files[name] for name in order})
            assert r.usable, seed
            assert (len(r.lines), sum(s.amount for s in r.lines)) == (count, total), seed
            assert ends(r)[0] in (None, opening) and ends(r)[1] in (None, balance), seed
            results.add((ends(r), tuple(sorted(f.name for f in r.findings))))
        assert len(results) == 1, seed
        given += sum(end is not None for end in ends(r))
    assert given > 1500
