"""One run of bank statement lines (ISS-0056): direction, overlaps, order within a day, checks.

A line is written ``(day of July 2026, amount, balance or None)``; days below 1 are in June. ``a:2`` is
the first line of statement ``a`` (the header is line 1).
"""

from __future__ import annotations

import random
import time
import tracemalloc
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from itertools import accumulate, groupby, pairwise, permutations, product
from typing import Any

import pytest

from app.reconcile import statement_run
from app.reconcile.ledger_vs_feed_sources import StatementLine
from app.reconcile.statement_run import StatementRun, build_run

Row = tuple[int, int, int | None]
JULY = (date(2026, 7, 1), date(2026, 7, 31))


def statement(name: str, rows: Sequence[Row]) -> list[StatementLine]:
    return [
        StatementLine(
            name,
            n,
            date(2026, 6, 30) + timedelta(days=day),
            Decimal(amount),
            None if balance is None else Decimal(balance),
        )
        for n, (day, amount, balance) in enumerate(rows, start=2)
    ]


def run(period: tuple[date, date] = JULY, **statements: Sequence[Row]) -> StatementRun:
    """The run of these statements, uploaded in the order given."""
    return build_run([statement(name, rows) for name, rows in statements.items()], *period)


def refs(lines: Sequence[StatementLine]) -> str:
    return " ".join(f"{s.document_id}:{s.line}" for s in lines)


def found(r: StatementRun) -> dict[str, str]:
    """Each finding's lines; findings of one name are joined with ``|``."""
    out: dict[str, str] = {}
    for f in r.findings:
        out[f.name] = f"{out[f.name]} | {refs(f.lines)}" if f.name in out else refs(f.lines)
    return out


def ends(r: StatementRun) -> tuple[Decimal | None, Decimal | None]:
    """The opening and closing balances a reader of the run may give."""
    first, last = r.lines[0], r.lines[-1]
    opening = first.balance - first.amount if r.opening_settled and first.balance is not None else None
    return opening, last.balance if r.closing_settled else None


# -- Direction -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rows", "order"),
    [
        ([(1, 5, 105), (2, 1, 106), (2, 2, 108)], "a:2 a:3 a:4"),
        ([(2, 2, 108), (2, 1, 106), (1, 5, 105)], "a:4 a:3 a:2"),
        # The dates decide, even without balances.
        ([(2, 2, None), (2, 1, None), (1, 5, None)], "a:4 a:3 a:2"),
        # One day: the balances decide, also with a blank between and an overdraft.
        ([(1, -2, -7), (1, 5, None), (1, -10, -10)], "a:4 a:3 a:2"),
        ([(1, -10, -10), (1, 5, None), (1, -2, -7)], "a:2 a:3 a:4"),
        # A line of 0.00 counts for nothing but its place.
        ([(1, 7, 107), (1, 0, 100)], "a:3 a:2"),
        # Dates in neither order: by date, and within a day as the balances run on.
        ([(2, 1, 106), (1, 2, 105), (1, 3, 103)], "a:4 a:3 a:2"),
        ([(1, 3, 103), (3, 1, 107), (2, 1, 106), (2, 2, 105)], "a:2 a:5 a:4 a:3"),
    ],
)
def test_a_statement_is_read_oldest_first(rows: list[Row], order: str) -> None:
    r = run(a=rows)
    assert (refs(r.lines), r.usable) == (order, True)
    assert set(found(r)) <= {"balance_not_stated"}


# -- Overlaps --------------------------------------------------------------------------------------

W: Row = (1, 5, 105)
X: Row = (2, 10, 115)
Y: Row = (2, -3, 112)
Z: Row = (3, 1, 113)


@pytest.mark.parametrize(
    ("a", "b", "kept", "repeated"),
    [
        ([W, X, Y], [X, Y, Z], "a:2 a:3 a:4 b:4", "b:2 b:3"),
        ([X, Y, Z], [W, X, Y], "b:2 a:2 a:3 a:4", "b:3 b:4"),
        ([W, X, Y, Z], [X, Y], "a:2 a:3 a:4 a:5", "b:2 b:3"),
        ([X, Y], [W, X, Y, Z], "b:2 a:2 a:3 b:5", "b:3 b:4"),
        ([W, X, Y, Z], [Z, Y, X, W], "a:2 a:3 a:4 a:5", "b:2 b:3 b:4 b:5"),  # newest first
        ([W, X, Y], [W, X, Y], "a:2 a:3 a:4", "b:2 b:3 b:4"),
        ([(1, 5, None), (2, 3, None)], [(1, 5, None), (2, 3, None)], "a:2 a:3", "b:2 b:3"),
        # A blank inside the shared part is the same Balance cell too.
        ([W, (2, 10, None), Y], [(2, 10, None), Y, Z], "a:2 a:3 a:4 b:4", "b:2 b:3"),
        # b is laid over the second of a's two equal lines; a's own two stay two. Its last line shows its
        # direction: without that see test_a_day_with_a_blank_that_may_run_either_way (ISS-0058).
        (
            [(2, 5, None), (2, 5, None), (2, 1, 116)],
            [(2, 5, None), (2, 1, 116), (3, 1, 117)],
            "a:2 a:3 a:4 b:4",
            "b:2 b:3",
        ),
        # The longest shared part: a ends and b starts with the same four lines, not the same two.
        (
            [(2, 5, 105), (2, -5, 100)] * 2,
            [(2, 5, 105), (2, -5, 100)] * 2 + [(3, 1, 101)],
            "a:2 a:3 a:4 a:5 b:6",
            "b:2 b:3 b:4 b:5",
        ),
    ],
)
def test_lines_two_statements_share_are_counted_once(
    a: list[Row], b: list[Row], kept: str, repeated: str
) -> None:
    r = run(a=a, b=b)
    assert (refs(r.lines), r.usable, found(r).get("repeated_lines")) == (kept, True, repeated)


def test_equal_date_and_amount_with_another_balance_is_another_line() -> None:
    r = run(a=[(1, 5, 105), (2, 5, 110)], b=[(2, 5, 115), (3, 5, 120)])
    assert (refs(r.lines), found(r)) == ("a:2 a:3 b:2 b:3", {})


def test_a_line_shared_outside_the_ends_is_not_an_overlap() -> None:
    # b starts with a's X but does not go on as a does: not one line by the contract, so X is there
    # twice and the balances show it.
    r = run(a=[W, X, Y], b=[X, (3, 1, 116)])
    assert not r.usable
    assert found(r) == {"balances_do_not_run_on": "a:4 b:2"}


@pytest.mark.parametrize(
    ("a", "b", "lines"),
    [
        ([W, (2, 10, None)], [(2, 10, None), (3, 1, None)], "a:3 b:2"),
        ([W, X], [(2, 10, None), (3, 1, None)], "a:3 b:2"),
        ([W, (2, 10, None)], [X, Z], "a:3 b:2"),
        # A shared blank line alone proves nothing, though the two do have a stated line in common.
        ([(1, 5, 105), (1, -5, 100), (1, 0, None)], [(1, 0, None), (1, 5, 105), (1, 2, 107)], "a:4 b:2"),
        # Every line that may be the one, and only those.
        ([(2, 5, None), (2, 5, None), (2, 7, None)], [(2, 5, None), (3, 7, None)], "a:2 a:3 b:2"),
        # b's second one is not a's: they have two balances.
        ([(2, 7, 119)], [(2, 7, None), (2, 7, 114)], "b:2 a:2"),
    ],
)
def test_a_possible_repeat_without_a_balance_is_not_settled(a: list[Row], b: list[Row], lines: str) -> None:
    # Only this finding: balances around a line that may be there twice prove no break.
    r = run(a=a, b=b)
    assert (r.usable, found(r)) == (False, {"repeat_not_settled": lines})


def test_a_possible_repeat_outside_the_period_is_not_mentioned() -> None:
    r = run(a=[(-5, 5, None), (-4, 1, None)], b=[(-4, 1, None), (-3, 2, 100)], c=[(1, 5, 105)])
    assert (r.usable, found(r)) == (True, {})


def test_an_overlap_that_can_be_laid_two_ways_is_not_settled() -> None:
    # One day, back to the same balance: X Y Z then X again, or Z then X Y Z. The nets differ.
    r = run(a=[(1, 5, 105), (1, 2, 107), (1, -7, 100)], b=[(1, -7, 100), (1, 5, 105)])
    assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})
    assert set(found(r)["repeat_not_settled"].split()) == {"a:2", "a:4", "b:2", "b:3"}


def test_a_direction_chosen_by_an_overlap_hides_no_repeat() -> None:
    # b read newest first would share only a's last line and add another -10; read as listed it is a's
    # last two lines with one balance left out.
    r = run(a=[(1, 0, 100), (2, -10, 90), (2, 5, 95)], b=[(2, -10, None), (2, 5, 95)])
    assert (r.usable, found(r)) == (False, {"repeat_not_settled": "a:3 a:4 b:2 b:3"})


def shape(r: StatementRun) -> object:
    """Everything but which copy is cited."""
    return (
        [(s.date, s.amount, s.balance) for s in r.lines],
        sorted((f.name, len(f.lines), f.balances or ()) for f in r.findings),
        r.usable,
        ends(r) if r.lines else None,
    )


QUARTER: list[Row] = [(1, 5, 105), (9, 1, 106), (9, 1, 107), (15, -7, 100), (22, 2, 102), (22, 3, 105)]


@pytest.mark.parametrize(
    "statements",
    [
        {"whole": QUARTER, "m1": QUARTER[:3], "m2": QUARTER[3:], "again": QUARTER[::-1]},
        {"left": QUARTER[:4], "right": QUARTER[2:], "both": QUARTER[2:4], "one": [QUARTER[3]]},
        # The middle one reaches both others, which do not touch.
        {"left": QUARTER[:3], "right": QUARTER[3:], "middle": QUARTER[1:5]},
        {"one": QUARTER[:2], "two": QUARTER[1:3], "three": QUARTER[2:5], "four": QUARTER[4:]},
    ],
    ids=["month-quarter-reexport", "inside-two-others", "bridge", "chain"],
)
def test_several_overlaps_give_the_same_run_in_any_upload_order(statements: dict[str, list[Row]]) -> None:
    whole = run(whole=QUARTER)
    for names in permutations(statements):
        r = run(**{name: statements[name] for name in names})
        assert [(s.date, s.amount, s.balance) for s in r.lines] == [
            (s.date, s.amount, s.balance) for s in whole.lines
        ]
        assert (r.usable, ends(r), set(found(r))) == (True, ends(whole), {"repeated_lines"})
        # Each uploaded line is either kept or set aside, once; the kept copy is the first uploaded.
        given = [f"{name}:{n}" for name in names for n in range(2, len(statements[name]) + 2)]
        aside = found(r)["repeated_lines"].split()
        assert sorted([*refs(r.lines).split(), *aside]) == sorted(given)
        assert not {ref for ref in aside if ref.startswith(names[0])}


# -- Blank balances (ISS-0059, ISS-0060) -----------------------------------------------------------


def blank(rows: Sequence[Row], *at: int) -> list[Row]:
    """The rows without a balance at these places, or without any."""
    places = set(at or range(len(rows)))
    return [(d, a, None if i in places else b) for i, (d, a, b) in enumerate(rows)]


# (day, amount, balance): two equal payments on the 9th, and no balance twice.
RUN: list[Row] = [(1, 5, 105), (2, 10, 115), (9, 1, 116), (9, 1, 117), (15, -7, 110), (22, 2, 112)]


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # A line that both state proves the overlap, wherever the blanks are.
        (blank(RUN, 0, 3), blank(RUN, 1, 2, 4)),
        (RUN[:4], blank(RUN[1:], 0, 1)),
        (RUN, blank(RUN[1:4], 0, 2)),
        # None is stated on both: the balances leave no room for two sets.
        (blank(RUN, 1, 3, 5), blank(RUN, 0, 2, 4)),
        (RUN[:2], blank(RUN[1:], 0)),
        (blank(RUN[:4], 3), blank(RUN[3:])[:1] + RUN[4:]),
        (RUN, blank(RUN[1:4])),
        # Shared over several days, with a balance before and after the shared lines, or on one of them.
        (blank(RUN[:5], 1, 2, 3, 4), blank(RUN[1:], 0, 1, 2, 3)),
        (blank(RUN[:5]), blank(RUN[1:], 0, 1, 3)),
        # b is the second of a's two 1s, the one with the balance.
        (blank(RUN, 0, 2), blank(RUN[3:4])),
    ],
)
def test_a_blank_copy_is_counted_once_with_the_balance_of_the_other(a: list[Row], b: list[Row]) -> None:
    want = {(d, n): next((x[2] for x in (*a, *b) if x[:2] == (d, n) and x[2]), None) for d, n, _ in RUN}
    for first, second in ((a, b), (b, a), (a[::-1], b), (b, a[::-1])):
        r = run(a=first, b=second)
        assert (r.usable, set(found(r)) - {"balance_not_stated"}) == (True, {"repeated_lines"})
        assert [(s.date.day, s.amount) for s in r.lines] == [(d, n) for d, n, _ in RUN]
        stated = {s.balance for s in r.lines if s.balance is not None}
        assert stated == {x[2] for x in (*a, *b) if x[2] is not None}
        assert ends(r) == (want[1, 5] and 100, want[22, 2])


@pytest.mark.parametrize(
    ("a", "b", "want"),
    [
        # 100 + 5 + 10 = 115, then 1: once. The same with another 10 before the 1: twice. Neither fits.
        ([W, X], [(2, 10, None), (3, 1, 116)], "once"),
        ([W, X], [(2, 10, None), (3, 1, 126)], "twice"),
        ([W, X], [(2, 10, None), (3, 1, 120)], "open"),
        # The blank one first, and the balance on the later copy.
        ([W, (2, 10, None)], [X, (3, 1, 116)], "once"),
        ([W, (2, 10, None)], [(2, 10, 125), (3, 1, 126)], "twice"),
        ([W, (2, 10, None)], [(2, 10, 120), (3, 1, 121)], "open"),
        # Nothing stated after the lines in doubt, or on them, or at all: both fit.
        ([W, X], [(2, 10, None), (3, 1, None)], "open"),
        ([W, (2, 10, None)], [(2, 10, None), (3, 1, None)], "open"),
        ([(1, 5, None), (2, 10, None)], [(2, 10, None), (3, 1, None)], "open"),
        # One day only, beside a longer one: only what comes before and after leaves no room for another.
        ([W, X, (3, 1, 116)], [(2, 10, None)], "once"),
        ([W, X], [(2, 10, None)], "open"),
        ([X, (3, 1, 116)], [(2, 10, None)], "open"),
        # Shared over two days they cannot be two sets, but no balance is near them.
        ([W, (2, 10, None), (3, 1, None)], [(2, 10, None), (3, 1, None), (4, 1, None)], "open"),
        ([W, (2, 10, None), (3, 1, None)], [(2, 10, None), (3, 1, None), (4, 1, 117)], "once"),
        ([W, (2, 10, None), (3, 1, None)], [(2, 10, None), (3, 1, None), (4, 1, 127)], "open"),
        # The balance returns to where it was (10, then -10): it fits either way, unless both state one.
        ([W, X, (2, -10, 105)], [(2, 10, None), (2, -10, None), (3, 1, 106)], "open"),
        ([W, X, (2, -10, 105)], [X, (2, -10, None), (3, 1, 106)], "once"),
    ],
)
def test_the_balances_say_once_or_twice(a: list[Row], b: list[Row], want: str) -> None:
    both = len(a) + len(b)
    for r in (run(a=a, b=b), run(b=b, a=a)):
        if want == "open":
            assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})
        elif want == "twice":
            assert (r.usable, len(r.lines), found(r)) == (True, both, {})
        else:
            assert r.usable and len(r.lines) + len(found(r)["repeated_lines"].split()) == both
            assert len(r.lines) == len({(s.date, s.amount) for s in r.lines})


@pytest.mark.parametrize(
    ("statements", "usable", "names"),
    [
        # b's direction is not shown. Neither reading overlaps a and one goes on after it: two lines.
        ({"a": [W, (2, 5, 110)], "b": [(2, 5, None), (2, 4, 119)]}, True, set()),
        # One reading goes on after a, the other overlaps it.
        ({"a": [W, (2, 5, 110)], "b": [(2, 5, None), (2, 4, 114)]}, False, {"repeat_not_settled"}),
        # a reads the same both ways; its last 5 is b's first.
        (
            {"a": [(2, 5, None), (2, -3, 102), (2, 5, None)], "b": [(2, 5, None), (3, 1, 108)]},
            True,
            {"repeated_lines"},
        ),
        # Two of three equal payments, and nothing to say which two: the same three lines either way.
        ({"a": [W, *[(2, 2, None)] * 3, (3, 1, 112)], "b": [(2, 2, None)] * 2}, True, {"repeated_lines"}),
        # One of the 2s or both may be shared, or neither.
        (
            {"a": [W, (2, 2, None), (2, 2, None)], "b": [(2, 2, None), (2, 2, None), (3, 1, None)]},
            False,
            {"repeat_not_settled"},
        ),
        (
            {"a": [W, *[(2, 0, None)] * 2], "b": [*[(2, 0, None)] * 2, (3, 1, 106)]},
            False,
            {"repeat_not_settled"},
        ),
    ],
)
def test_ways_to_lay_a_blank_copy(statements: dict[str, list[Row]], usable: bool, names: set[str]) -> None:
    for order in permutations(statements):
        r = run(**{name: statements[name] for name in order})
        assert (r.usable, set(found(r)) - {"balance_not_stated"}) == (usable, names)
        if usable:
            assert ends(r)[0] in (None, 100)


def test_a_copy_that_fits_at_two_places_gives_no_balance() -> None:
    # b is one of a's two 5s, which are not at one balance: a's lines are the same either way.
    r = run(a=blank([(1, 5, 0), (2, 5, 0), (2, 5, 0), (3, 1, 0)]), b=[(2, 5, 112)])
    assert (r.usable, refs(r.lines), {s.balance for s in r.lines}) == (True, "a:2 a:3 a:4 a:5", {None})
    assert found(r) == {"repeated_lines": "b:2", "balance_not_stated": "a:2 a:3 a:4 a:5"}
    # A blank b settles as little, but one of the places has a balance: it cannot be a third 5.
    r = run(a=[(1, 5, None), (2, 5, None), (2, 5, 115), (3, 1, None)], b=[(2, 5, None)])
    assert (r.usable, refs(r.lines), found(r)["repeated_lines"]) == (True, "a:2 a:3 a:4 a:5", "b:2")


def test_the_balance_that_a_copy_fills_in_counts_for_the_next_one() -> None:
    # b gives a's last line its 118. Then c begins with a's end cell by cell, blank included.
    a, b = [W, (2, 7, 112), (2, 5, None), (2, 1, None)], [(2, 7, 112), (2, 5, None), (2, 1, 118)]
    r = run(a=a, b=b, c=[(2, 5, None), (2, 1, 118), (3, 2, 120)])
    assert (r.usable, [s.amount for s in r.lines], ends(r)) == (True, [5, 7, 5, 1, 2], (100, 120))
    # Without the 3rd c may also run the other way round: then it shares only that 1 and adds a second 5.
    r = run(a=a, b=b, c=[(2, 5, None), (2, 1, 118)])
    assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})


# -- A balance that comes back, and days that may run either way (ISS-0058) -------------------------

UP, DOWN, AGAIN = (2, 10, 110), (2, -10, 100), (2, 10, 110)  # a payment, its reversal, the payment again


def any_order(**statements: Sequence[Row]) -> list[StatementRun]:
    """The run for each upload order, which must all be the same."""
    runs = [run(**{name: statements[name] for name in names}) for names in permutations(statements)]
    assert all(shape(r) == shape(runs[0]) for r in runs)
    return runs


@pytest.mark.parametrize(
    ("statements", "doubt"),
    [
        # b's 10 is a's, or the one after the reversal.
        ({"a": [W, (2, -5, 100), UP, DOWN], "b": [UP, (3, 1, 111)]}, None),
        ({"a": [UP, DOWN], "b": [AGAIN, (3, 1, 111)]}, "a:2 b:2"),
        ({"a": [UP, DOWN], "b": [AGAIN]}, "a:2 b:2"),
        ({"a": [UP], "b": [DOWN, AGAIN, (3, 1, 111)]}, "a:2 b:3"),
        # A statement of the day before could tell, but is not asked; nor is a break named beside it.
        ({"a": [UP, DOWN], "b": [AGAIN, (3, 1, 111)], "c": [(1, 5, 100)]}, "a:2 b:2"),
        ({"a": [UP, DOWN], "b": [AGAIN, (3, 1, 111)], "c": [(1, 5, 110)]}, "a:2 b:2"),
        # More than one line may be shared, also with a blank among them, or an end and a beginning.
        ({"a": [UP, (2, 5, 115), (2, -15, 100)], "b": [UP, (2, 5, 115)]}, "a:2 a:3 b:2 b:3"),
        ({"a": [UP, (2, 5, None), (2, -15, 100)], "b": [UP, (2, 5, None)]}, "a:2 a:3 b:2 b:3"),
        (
            {
                "a": [(2, 1, 101), (2, 9, 110), (2, 5, 115)],
                "b": [(2, 9, 110), (2, 5, 115), (2, -15, 100)],
            },
            "a:3 a:4 b:2 b:3",
        ),
    ],
)
def test_the_same_balance_on_both_is_no_proof_where_it_came_back(
    statements: dict[str, list[Row]], doubt: str | None
) -> None:
    for r in any_order(**statements):
        if doubt is None:  # b does not go on as a does, and follows it: two payments, nothing to ask
            assert (r.usable, found(r), len(r.lines)) == (True, {}, 6)
        else:
            assert (r.usable, sorted(found(r)["repeat_not_settled"].split())) == (False, doubt.split())
            assert set(found(r)) == {"repeat_not_settled"}


@pytest.mark.parametrize(
    ("a", "b", "net"),
    [
        # Neither goes on where the other ends: 110 and 100, 111 and 100.
        ([W, (2, -5, 100), UP], [UP, (3, 1, 111)], 11),
        ([W, (2, -5, 100), UP, (3, 1, 111)], [UP], 11),
        # b may follow a, but what they share nets to nil: the same total either way.
        ([W, (2, -5, 100), UP, DOWN], [UP, DOWN, (3, 1, 101)], 1),
        ([UP, DOWN, (3, 1, 101)], [UP, DOWN], 1),
        ([UP, DOWN, (3, 1, 101)], [DOWN, UP], 1),
    ],
)
def test_a_balance_that_came_back_is_still_proof_where_no_total_depends_on_it(
    a: list[Row], b: list[Row], net: int
) -> None:
    for r in any_order(a=a, b=b):
        assert (r.usable, set(found(r)), sum(s.amount for s in r.lines)) == (True, {"repeated_lines"}, net)


def test_a_doubt_does_not_end_because_one_statement_is_joined_to_a_third() -> None:
    # 90, 100, 110, 100, 110, 120 is what the bank had. b overlaps a by two lines, or comes before it. c
    # shares a's 110 and does not go on where a ends, so the two are joined; then b no longer fits on a.
    a, b = [(1, -10, 90), (1, 10, 100), (1, 10, 110)], [(1, 10, 100), (1, 10, 110), (1, -10, 100)]
    c = [(1, 10, 110), (1, 10, 120), (2, 1, 121)]
    for r in any_order(a=a, b=b, c=c):
        assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})
        assert {"b:2", "b:3"} <= set(found(r)["repeat_not_settled"].split())
    # Nor because one lies whole inside a third that leaves it out of the other.
    balances = (110, 100, 110, 120, 110, 100, 110, 100, 110, 120, 110, 120)
    day: list[Row] = [(1, after - before, after) for before, after in pairwise((100, *balances))]
    a, b, c = day[4:6], day[:5], day[6:]
    for r in any_order(a=a, b=b[::-1], c=c):
        assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})
    # One statement that has the days around as well has each of them in its place, and a later one that was
    # never in doubt stays out of it.
    for r in any_order(a=a, b=b[::-1], c=c, days=[(0, 5, 100), *day, (2, 1, 121)], later=[(2, 3, 124)]):
        assert (r.usable, set(found(r)), sum(s.amount for s in r.lines)) == (True, {"repeated_lines"}, 24)
    # Where all three are one, nothing is left in doubt, and a gap to a fourth of that day is named.
    down, back = (1, -10, 80), (1, 10, 90)
    for r in any_order(a=[down], b=[down, back], c=[down, back, down], other=[(1, 7, 500)]):
        assert (r.usable, "balances_do_not_run_on" in found(r)) == (False, True)
    # Nor because the one that is joined is read the other way round for it.
    a, b = [(2, -10, 70), (2, -10, 80), (2, 10, 90)], [(1, -10, 90), (2, -10, 80)]
    for r in any_order(a=a, b=b, c=[(2, -10, 80), (2, 10, 90)]):
        assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})
    # But where b goes on from a, and is one with c, the 5 that a and c both state is there twice. Only c's last
    # one may still be a's, and no other line is named.
    a, b = [(2, 5, 120), (3, 5, 125)], [(3, -5, 120), (3, 5, 125), (3, -5, 120)]
    for r in any_order(a=a, b=b, c=[(3, 5, 125), (3, -5, None), (3, 5, None)]):
        assert (r.usable, found(r)) == (False, {"repeat_not_settled": "a:3 c:4"})


def test_no_break_is_named_on_a_day_where_two_statements_are_in_doubt() -> None:
    # a then b, sharing the 105, or with the 105 twice: 100, 105, 100. While both are in the run there is a
    # gap, and which lines it lies between depends on the order.
    statements: dict[str, list[Row]] = {
        "first": [(1, 5, 105)],
        "early": [(1, 5, 105), (1, 7, 112), (1, -3, 109), (1, -13, 96)],
        "late": [(1, 7, 112), (1, -3, 109), (1, -13, 96), (1, -8, 88), (1, 5, 93), (1, 7, 100)],
        "last": [(1, 7, 107)],
    }
    for r in any_order(**statements):
        assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})
    # 100, 95, 90, 95, 100, 105. With the second 95 there twice the day seems to end before it begins: a gap
    # between two lines that are not in doubt.
    for r in any_order(
        a=[(1, 5, 95), (1, 5, 100)], b=[(1, -5, 95), (1, -5, 90), (1, 5, 95)], c=[(1, 5, 105)]
    ):
        assert (r.usable, found(r)) == (False, {"repeat_not_settled": "a:2 b:4"})
    # A gap elsewhere is still named, and so is one beside a doubt that lies outside the period.
    for r in any_order(**statements, gap=[(9, 1, 200)], after=[(12, 1, 300)]):
        assert found(r)["balances_do_not_run_on"] == "gap:2 after:2"
    # And so is one on a day where only one of the two begins: that they may share a line opens no gap there.
    long: list[Row] = [(2, 10, None), (3, 5, None)]
    for r in any_order(a=[(1, 10, 110)], b=[(2, 5, 125), (2, 10, 135)], long=long):
        assert found(r) == {"balances_do_not_run_on": "a:2 b:2", "repeat_not_settled": "b:3 long:2"}
    outside = {
        name: [(day - 1, amount, balance) for day, amount, balance in rows]
        for name, rows in statements.items()
    }
    for r in any_order(**outside, july=[(2, 1, 200)]):
        assert (r.usable, "balances_do_not_run_on" in found(r)) == (True, True)


# A fee refunded and charged again on the 1st, or the refund alone beside it: the day ends at 78 or at 100.
FEES: dict[str, list[Row]] = {"fees": [(1, -22, 78), (1, 22, 100)], "fee": [(1, -22, 78)]}
# The same on the 5th, which begins at 100 or at 78.
LATER: dict[str, list[Row]] = {"fees": [(5, -22, 78), (5, 22, 100)], "fee": [(5, -22, 78)]}
MIDDLE = (date(2026, 7, 2), date(2026, 7, 4))


def breaks(period: tuple[date, date], **statements: Sequence[Row]) -> list[tuple[str, tuple[Decimal, ...]]]:
    """The breaks that are named in a run of ``period``, which is ok, the same for each upload order."""
    runs = [run(period, **{name: statements[name] for name in names}) for names in permutations(statements)]
    assert all(shape(r) == shape(runs[0]) and r.usable for r in runs)
    named = [[(f.lines, f.balances) for f in r.findings if f.name == "balances_do_not_run_on"] for r in runs]
    assert all([b for _, b in one] == [b for _, b in named[0]] for one in named)
    assert "repeat_not_settled" not in found(runs[0])
    return [(refs(lines), balances or ()) for lines, balances in named[0]]


@pytest.mark.parametrize(
    ("beside", "want"),
    [
        # It goes on from 150: neither 78 nor 100 leads there, so a statement is missing either way.
        ({"july": [(3, 50, 200)]}, [("fee:2 july:2", (78, 150))]),
        ({"july": [(3, 50, 128)]}, []),
        ({"july": [(3, 50, 150)]}, []),
        # A statement without balances on that day comes before them or after them.
        ({"july": [(3, 50, 200)], "blank": [(1, 5, None)]}, [("fee:2 july:2", (78, 145))]),
        ({"july": [(3, 50, 155)], "blank": [(1, 5, None)]}, []),
        ({"july": [(3, 50, 150)], "blank": [(1, 5, None)]}, []),
        # On the day after, in the period, it is counted.
        ({"july": [(3, 50, 200)], "blank": [(2, 5, None)]}, [("fee:2 july:2", (78, 145))]),
        ({"july": [(3, 50, 155)], "blank": [(2, 5, None)]}, []),
        # One that may share the fee may lie anywhere: that is not worked out.
        ({"july": [(3, 50, 200)], "blank": [(1, -22, None)]}, []),
        # One statement is on both sides of the edge and does not run on there; what follows it is nothing to it.
        (
            {"fees": [*FEES["fees"], (3, 50, 200)], "fee": [(1, 22, 100)]},
            [("fees:3 fees:4", (100, 150))],
        ),
        ({"over": [(1, 5, None), (3, 50, 155), (6, 1, 300)]}, [("over:3 over:4", (155, 299))]),
        # The first day of the period begins at 50 or 100, at 150 or 200.
        ({"july": [(3, 50, 100), (3, -50, 50)]}, []),
        ({"july": [(3, 50, 200), (3, -50, 150)]}, [("fee:2 july:2", (78, 150))]),
        ({"july": [(3, 50, 155)], "blank": [(3, 5, None)]}, []),
    ],
)
def test_a_doubt_before_the_period_hides_no_missing_statement(
    beside: dict[str, list[Row]], want: list[tuple[str, tuple[int, int]]]
) -> None:
    assert breaks(MIDDLE, **{**FEES, **beside}) == want


@pytest.mark.parametrize(
    ("beside", "want"),
    [
        ({"july": [(3, 50, 200)]}, [("july:2 fees:2", (200, 100))]),
        ({"july": [(3, 50, 100)]}, []),
        ({"july": [(3, 50, 78)]}, []),
        ({"july": [(3, 50, 200)], "blank": [(5, 5, None)]}, [("july:2 fees:2", (200, 100))]),
        ({"july": [(3, 50, 95)], "blank": [(5, 5, None)]}, []),
        ({"july": [(3, 50, 78)], "blank": [(5, 5, None)]}, []),
        ({"july": [(3, 50, 73)], "blank": [(5, 5, None)]}, []),
        ({"july": [(3, 50, 200)], "blank": [(5, -22, None)]}, []),
        ({"fees": [(3, 50, 200), *LATER["fees"]]}, [("fees:2 fees:3", (200, 100))]),
        ({"fees": [(3, 50, 100), *LATER["fees"]]}, []),
        ({"july": [(3, 50, 100), (3, -50, 50)]}, []),
        ({"july": [(3, 50, 200), (3, -50, 150)]}, [("july:3 fees:2", (150, 100))]),
        # The 5th begins at 100 or at 78. Where it ends, at 93 or 100, is nothing to the period.
        (
            {"fees": [*LATER["fees"], (5, -7, 93)], "fee": [(5, 22, 100)], "july": [(3, 50, 93)]},
            [("july:2 fee:2", (93, 78))],
        ),
    ],
)
def test_a_doubt_after_the_period_hides_no_missing_statement(
    beside: dict[str, list[Row]], want: list[tuple[str, tuple[int, int]]]
) -> None:
    assert breaks(MIDDLE, **{**LATER, **beside}) == want


def test_a_line_that_is_the_last_of_its_day_either_way_still_proves_a_break() -> None:
    # The -10 to 100 is one line or two, but the day ends at 90, although b by itself ends at 100.
    a, b = [(1, -10, 100), (1, -10, 90)], [(1, 10, 110), (1, -10, 100)]
    assert breaks(MIDDLE, a=a, b=b, july=[(2, -10, 90)]) == [("a:3 july:2", (90, 100))]


def test_a_doubt_on_either_side_of_a_period_without_balances() -> None:
    # From 78 or 100 to 100 or 78.
    later = {f"{name} later": rows for name, rows in LATER.items()}
    for net, connects in ((0, True), (22, True), (-22, True), (50, False)):
        rows: list[Row] = [(3, net + 1, None), (3, -1, None)]
        assert (not breaks(MIDDLE, **FEES, **later, july=rows)) == connects


def test_a_doubt_beside_an_edge_where_not_every_order_is_tried_names_no_break() -> None:
    day: dict[str, list[Row]] = {f"s{i}": [(3, i, 200 + i), (3, -i, 200)] for i in (1, 2, 4, 8)}
    r = run(MIDDLE, **FEES, **day)
    assert r.usable and "balances_do_not_run_on" not in found(r)
    del day["s8"], day["s4"]
    r = run(MIDDLE, **FEES, **day)
    assert r.usable and "balances_do_not_run_on" in found(r)
    # Nor are all sums of many statements without balances tried.
    many: dict[str, list[Row]] = {f"b{i}": [(1, 1000 * 2**i, None)] for i in range(12)}
    r = run(MIDDLE, **FEES, **many, july=[(3, 50, 200)])
    assert r.usable and "balances_do_not_run_on" not in found(r)


def test_a_doubt_between_the_period_and_the_last_balance_before_it_names_no_break() -> None:
    # The 5 on the 1st is one payment or two: 100 and 12 or 17. No balance of that day says more.
    june: dict[str, list[Row]] = {
        "june": [(0, 1, 100)],
        "b": [(1, 5, None)],
        "c": [(1, 5, None), (1, 7, None)],
    }
    for opening in (112, 117, 150):
        assert breaks(MIDDLE, **june, july=[(3, 50, opening + 50)]) == []


@pytest.mark.parametrize(
    ("a", "b", "want"),
    [
        # b is a's end, or, newest first, goes on after a's 1 with a third 5.
        ([(2, 5, None), (2, 5, None), (2, 1, 116)], [(2, 5, None), (2, 1, 116)], "a:2 a:3 a:4 b:2 b:3"),
        # The same file listed the other way round: one day of two lines, or of three.
        ([(2, 5, None), (2, 1, 116)], [(2, 1, 116), (2, 5, None)], "a:2 a:3 b:2 b:3"),
        # A balance on every line, or on enough of them, shows how both run.
        ([(2, 5, 110), (2, 5, 115), (2, 1, 116)], [(2, 5, 115), (2, 1, 116)], 11),
        ([(2, 5, 110), (2, 5, None), (2, 1, 116)], [(2, 5, 115), (2, 1, 116)], 11),
        # Dates show it for b, and a's other reading does not fit.
        ([(2, 5, None), (2, 5, None), (2, 1, 116)], [(2, 5, None), (2, 1, 116), (3, 1, 117)], 12),
        # Both readings of b leave a's lines; the same file twice.
        ([(2, 5, None), (2, 1, 116), (2, 5, None)], [(2, 5, None), (2, 1, 116)], 11),
        ([(2, 5, None), (2, 1, 116)], [(2, 5, None), (2, 1, 116)], 6),
    ],
)
def test_a_day_with_a_blank_that_may_run_either_way(a: list[Row], b: list[Row], want: str | int) -> None:
    for r in any_order(a=a, b=b):
        if isinstance(want, int):  # counted once: the net movement
            assert (r.usable, "repeated_lines" in found(r)) == (True, True)
            assert sum(s.amount for s in r.lines) == want
        else:
            assert (r.usable, sorted(found(r)["repeat_not_settled"].split())) == (False, want.split())
            assert set(found(r)) == {"repeat_not_settled"}


def test_random_accounts_with_one_day_statements_that_have_blanks_are_right_or_unknown() -> None:
    """As test_random_accounts_with_blanks_are_right_or_unknown, with the statements it leaves out: of one
    day, with some of the balances."""
    rng = random.Random(58)  # noqa: S311 - test data, not a secret
    right = asked = 0
    for _ in range(8000):
        rows, parts = cut(rng)
        balances = [100, *(b for _, _, b in rows)]
        one_day = [p for p in parts if len({d for d, _, _ in p}) == 1]
        whole_blank = [tuple(sorted(p)) for p in one_day if all(b is None for _, _, b in p)]
        some = [p for p in one_day if len({b is None for _, _, b in p}) == 2]
        if len(set(balances)) < len(balances) or len(set(whole_blank)) < len(whole_blank) or not some:
            continue
        r = run(**{f"s{i}": p for i, p in enumerate(parts)})
        if r.usable:
            right += 1
            assert sorted((s.date.day, s.amount) for s in r.lines) == sorted((d, a) for d, a, _ in rows), (
                parts
            )
        else:
            asked += 1
            assert "repeat_not_settled" in found(r), (rows, parts)
    assert right > 200 and asked > 50


def test_no_line_of_a_longer_copy_is_lost() -> None:
    # b fits with a's line as its first, and, read newest first, as its second.
    a, b, c = [W], [*[(1, 5, None)] * 3, (1, -20, 95)], [(1, 5, 100), (2, 5, None)]
    for names in permutations("abc"):
        r = run(**{name: {"a": a, "b": b, "c": c}[name] for name in names})
        assert (r.usable, [s.amount for s in r.lines]) == (True, [5, 5, 5, -20, 5, 5])
        assert found(r)["repeated_lines"] in ("a:2", "b:2")


def test_a_third_statement_between_two_leaves_them_open() -> None:
    a, b, c = [(2, 5, None), (2, 10, None), (2, -5, 110)], [(2, 5, 125)], [(2, -5, None), (2, 10, 120)]
    # b lies in a read newest first, and does not go on where a ends: once.
    r = run(a=a, b=b)
    assert (r.usable, set(found(r)), len(r.lines)) == (True, {"repeated_lines"}, 3)
    # But c begins with a's last line, and b goes on where c ends: with the 5 twice it fits as well.
    for names in permutations("abc"):
        r = run(**{name: {"a": a, "b": b, "c": c}[name] for name in names})
        assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})
    # Of another day it is not between them.
    r = run(a=a, b=b, c=[(4, -5, None), (4, 10, 130)])
    assert (r.usable, set(found(r))) == (True, {"repeated_lines"})
    # c read newest first goes on where b ends, and a is b's first line: the -20 twice, 80 and 75.
    a, b, c = [(2, -20, 80)], [(2, -20, None), (2, 5, 85)], [(2, -20, None), (2, 5, None), (2, 5, 90)]
    for names in permutations("abc"):
        r = run(**{name: {"a": a, "b": b, "c": c}[name] for name in names})
        assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})
    # c is a's last line. With b between them it may be another: 100, 95, 100. In that order all three
    # run on, but so do the statements with the 5 once.
    a, b, c = [(1, 10, None), (2, -5, 95), (3, 5, None)], [(3, -5, None)], [(3, 5, 100)]
    for names in permutations("abc"):
        r = run(**{name: {"a": a, "b": b, "c": c}[name] for name in names})
        assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})


def test_a_repeat_in_doubt_does_not_prove_a_break() -> None:
    period = (date(2026, 7, 2), date(2026, 7, 3))
    # a and b share lines of the 1st, how many is open. c goes on where the longest reading ends.
    r = run(
        period,
        a=[(1, 10, None), (1, -5, None), (2, -10, 95), (3, 10, None), (3, 10, None)],
        b=[(1, 10, 110), (1, -5, None)],
        c=[(3, 10, 115), (4, -5, 110)],
    )
    assert (r.usable, set(found(r))) == (True, {"repeated_lines"})
    # The order of s is settled only if a and b are one line; the one that goes on is still shown.
    r = run(s=[(1, 5, 110), (1, 5, None)], a=[(2, 5, 115), (2, 12, 127)], b=[(2, 12, None)], period=period)
    assert "balances_do_not_run_on" not in found(r)
    r = run(
        (date(2026, 7, 1), date(2026, 7, 1)),
        s=[(1, 10, 115), (1, 5, None)],
        a=[(2, -10, 105), (2, 5, 110)],
        b=[(2, 5, None), (2, -10, 100)],
    )
    assert (r.usable, ends(r)) == (True, (None, None))
    assert set(found(r)) == {"balance_not_stated", "line_order_not_settled"}


def test_likeness_that_fits_neither_way_does_not_hide_a_break() -> None:
    # Both have a blank 10 on the 1st, but 101 is followed by 195: a statement is missing.
    a, b = [(0, 1, 90), (1, 10, None), (1, 1, 101)], [(1, 10, None), (2, 5, 200)]
    r = run((date(2026, 7, 2), date(2026, 7, 3)), a=a, b=b)
    assert (r.usable, found(r)) == (True, {"balances_do_not_run_on": "a:4 b:3"})


def test_an_open_repeat_settles_no_order_and_no_balance() -> None:
    # 10 up, 20 down, 10 up: whether the first or the last 10 is shared moves the opening balance.
    r = run(a=[(1, 10, 100), (1, 10, 110)], b=[(1, 10, 110), (1, -10, 100), (1, -10, None), (1, 10, 100)])
    assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})


def test_too_many_ways_to_try_are_not_settled() -> None:
    # Balances that do not run on are compared one way at a time, up to a limit.
    odd: list[Row] = [(2, 5, 100 + i * 7 % 13) for i in range(200)]
    r = run(a=odd, b=blank(odd[50:], *range(0, 150, 2)))
    assert (r.usable, set(found(r)) - {"line_order_not_settled"}) == (False, {"repeat_not_settled"})
    # Also when every line has a balance: b is the second half of a, but the search ended before.
    odd = [(2, 5, i * i % 1009) for i in range(200)]
    r = run(a=odd, b=odd[100:])
    assert (r.usable, "repeat_not_settled" in found(r)) == (False, True)
    # And so is the search for a third statement in between.
    many: dict[str, list[Row]] = {f"s{i}": [(2, 2**i, None)] for i in range(12)}
    r = run(a=[W, (2, 3, 108)], b=[(2, 3, None), (3, 1, 109)], **many)
    assert (r.usable, found(r)) == (False, {"repeat_not_settled": "a:3 b:2"})


def cut(rng: random.Random) -> tuple[list[Row], list[list[Row]]]:
    """An account, and two to four overlapping statements of it with some balances left blank."""
    rows: list[Row] = []
    for day in sorted(rng.randint(1, 5) for _ in range(rng.randint(2, 9))):
        amount = rng.choice((5, 5, 7, -3, 11, 31, 2))
        rows.append((day, amount, (rows[-1][2] or 0 if rows else 100) + amount))
    edges = sorted({0, len(rows), *(rng.randrange(len(rows)) for _ in range(rng.randint(1, 3)))})
    out = []
    for start, end in pairwise(edges):
        start, share = max(0, start - rng.randint(0, 2)), rng.choice((0, 0.3, 0.7, 1))
        part = [(d, a, None if rng.random() < share else b) for d, a, b in rows[start:end]]
        out.append(part[:: rng.choice((1, 1, -1))])
    rng.shuffle(out)
    return rows, out


def test_random_accounts_with_blanks_are_right_or_unknown() -> None:
    """Statements cut from an account whose true lines are known. Where it never returns to a balance it
    had, a result is the truth or ``repeat_not_settled``, in any upload order; two one-day statements
    without any balance that are the same are a re-upload by the contract, so they are left out."""
    rng = random.Random(59)  # noqa: S311 - test data, not a secret
    right = 0
    for _ in range(3000):
        rows, parts = cut(rng)
        balances = [100, *(b for _, _, b in rows)]
        blanks = [
            tuple(sorted(p))
            for p in parts
            if all(b is None for _, _, b in p) and len({d for d, _, _ in p}) == 1
        ]
        one_day = any(
            len({d for d, _, _ in p}) == 1 and len({b is None for _, _, b in p}) == 2 for p in parts
        )
        if len(set(balances)) < len(balances) or len(set(blanks)) < len(blanks) or one_day:
            continue
        r = run(**{f"s{i}": p for i, p in enumerate(parts)})
        assert shape(r) == shape(run(**{f"s{i}": p for i, p in enumerate(parts[::-1])}))
        if not r.usable:
            assert "repeat_not_settled" in found(r) or "balances_do_not_run_on" in found(r), (rows, parts)
            continue
        right += 1
        assert sorted((s.date.day, s.amount) for s in r.lines) == sorted((d, a) for d, a, _ in rows), (
            rows,
            parts,
        )
        stated = {(s.date.day, s.amount, s.balance) for s in r.lines if s.balance is not None}
        assert stated == {x for p in parts for x in p if x[2] is not None}, (rows, parts)
        assert ends(r)[0] in (None, 100) and ends(r)[1] in (None, rows[-1][2]), (rows, parts)
        assert "balances_do_not_run_on" not in found(r), (rows, parts)
    assert right > 1000


def test_the_statements_the_advice_asks_for_lead_out() -> None:
    """STATEMENT_FIX: upload a statement with every balance, from a line of an earlier day to one of a
    later day than the lines in question (for a repeat: than the whole period); or, when it only has
    the lines of the statements without balances, withdraw those."""
    rng = random.Random(60)  # noqa: S311 - test data, not a secret
    period = (date(2026, 7, 2), date(2026, 7, 4))
    done = {"balance_not_stated": 0, "repeat_not_settled": 0}
    for _ in range(3000):
        rows, parts = cut(rng)
        statements = {f"s{i}": p for i, p in enumerate(parts)}
        names = set(found(run(period, **statements)))
        for name in done.keys() & names:
            if rows[0][0] == 1 and rows[-1][0] == 5:  # lines before and after the period
                after = run(period, **statements, advised=rows)
                assert (after.usable, name in found(after)) == (True, False), (rows, parts)
                done[name] += 1
            kept = {k: p for k, p in statements.items() if all(b is not None for _, _, b in p)}
            after = run(period, **kept, advised=rows)
            assert (after.usable, name in found(after)) == (True, False), (rows, parts)
    assert min(done.values()) > 50


# -- Other statements between two that state a line alike (ISS-0061) ----------------------------------

# 120 + 5 - 20: b states the -20.00 of a too. It is a second one if others lead from 105 back to 125.
FEE: dict[str, list[Row]] = {"a": [(1, 5, 125), (2, -20, 105)], "b": [(2, -20, 105)]}


@pytest.mark.parametrize(
    ("others", "between"),
    [
        ({"c": [(2, 20, None)]}, True),
        ({"c": [(2, 20, 125)]}, True),
        ({"c": [(2, 4, None)], "d": [(2, 16, None)]}, True),
        ({"c": [(2, 4, 109)], "d": [(2, 16, 125)]}, True),
        # d overlaps c; and b goes on to the next day, so it does not come before c.
        (
            {
                "b": [(2, -20, 105), (3, 1, 106)],
                "c": [(2, 4, 109), (2, 9, 118)],
                "d": [(2, 9, 118), (2, 7, 125)],
            },
            True,
        ),
        # c has a's -20 as well, or b's.
        ({"c": [(2, -20, 105), (2, 13, 118), (2, 7, 125)]}, True),
        ({"c": [(2, 20, 125), (2, -20, 105), (2, 1, 106)]}, True),
        ({"c": [(2, 20, 125), (2, 3, 128), (2, -3, 125), (2, -20, 105)]}, True),  # at 125 for the second time
        ({"c": [(2, 3, 108)]}, False),
        ({"c": [(1, 20, 120)]}, False),  # of another day
        ({"c": [(2, 12, None)], "d": [(2, 8, 130)], "e": [(2, 5, None)]}, False),  # d does not open at 117
        # Each is there only once ...
        ({"c": [(2, 10, None)]}, False),
        ({"c": [(2, 10, 115)]}, False),
        ({"c": [(2, 8, None)], "d": [(2, 4, None)]}, False),  # nor c again after d
        # ... and read in one direction: not first the one way and then the other.
        ({"c": [(2, 7, None), (2, 3, None)]}, False),
        ({"c": [(2, -13, 92), (2, 13, 105)]}, False),
        ({"c": [(2, 13, 105), (2, -13, 92)]}, False),
        # A chain that goes round and round, on two files and on three, comes to an end.
        ({"c": [(2, -13, 92)], "d": [(2, 13, 105)]}, False),
        ({"c": [(2, -13, 92)], "d": [(2, 6, 98)], "e": [(2, 7, 105)]}, False),
    ],
)
def test_a_line_stated_alike_is_in_doubt_where_others_fit_between(
    others: dict[str, list[Row]], between: bool
) -> None:
    files = {**FEE, **others}
    # The lines both state, and not those of the statements between them. If c has the -20 too, not only c's.
    copies = {f"{name}:{n}" for name, rows in files.items() for n, row in enumerate(rows, 2) if row[1] == -20}
    for r in any_order(**files):
        if between:
            assert (r.usable, set(found(r))) == (False, {"repeat_not_settled"})
            named = set(found(r)["repeat_not_settled"].split())
            assert named <= copies and len(named) > 1
        else:
            assert r.usable and "balances_do_not_run_on" not in found(r)
            assert [s.amount for s in r.lines].count(Decimal(-20)) == 1


def test_others_between_are_tried_in_every_way() -> None:
    # As listed a ends at 105, but read the other way round at 110, where b opens.
    for r in any_order(a=[(2, 5, 110), (2, -5, 105)], b=[(2, -5, 105), (2, -7, 98)]):
        assert found(r) == {"repeat_not_settled": "a:3 b:2"}
    # Between a and b only c the other way round, on a's last line, and then d: 100, 105, 125.
    a: list[Row] = [(1, 5, 125), (2, -20, 105), (2, -5, 100)]
    for r in any_order(a=a, b=a[1:], c=[(2, 5, 105), (2, -5, 100)], d=[(2, 20, 125)]):
        assert {"a:3", "b:2"} <= set(found(r)["repeat_not_settled"].split())
    # d, e, and c up to its -20, which is b's. c and e lead to 115 as well, but then c is used up.
    others: dict[str, list[Row]] = {"c": [(2, 10, None), (2, -20, None)], "d": [(2, -10, None)]}
    for r in any_order(**FEE, **others, e=[(2, 20, 115)]):
        assert {"a:3", "b:2"} <= set(found(r)["repeat_not_settled"].split())
    # c, of which only the second balance is right, on a's last line. Its own gap is named as well.
    for r in any_order(**FEE, c=[(2, -20, 999), (2, 20, 125)]):
        assert found(r) == {"balances_do_not_run_on": "c:2 c:3", "repeat_not_settled": "a:3 b:2"}


def test_a_line_stated_alike_beside_others_that_do_not_matter() -> None:
    # The same file twice is one statement, whatever fits between its two copies.
    down: list[Row] = [(2, -10, 90)]
    for r in any_order(a=down, again=down, c=[(2, 10, 100)]):
        assert (r.usable, "repeated_lines" in found(r), len(r.lines)) == (True, True, 2)
    # Lines that net to nil are counted once: 100, 78, 100, or that twice with the 5 and the -5 between.
    a: list[Row] = [(1, 1, 100), (2, -22, 78), (2, 22, 100)]
    b: list[Row] = [*a[1:], (3, 1, 101)]
    for r in any_order(a=a, b=b, c=[(2, 5, 105)], d=[(2, -5, 100)]):
        assert "a:3" in refs(r.lines) or "b:2" in refs(r.lines)
        assert (r.usable, sum(s.amount for s in r.lines)) == (True, 2)
    # c has the -20 as well, and leads from 105 to 117. A second time it would lead on to 109, where a opens.
    # So c's line is in doubt, but the one that a and b state alike is not.
    a, b = [(2, 16, 125), (2, -20, 105)], [(2, -20, 105)]
    for r in any_order(a=a, b=b, c=[(2, -20, None), (2, 12, None)]):
        assert set(found(r)) == {"repeat_not_settled"}
        assert set(found(r)["repeat_not_settled"].split()) in ({"a:3", "c:2"}, {"b:2", "c:2"})


def test_ways_between_that_differ_only_past_the_end_are_one() -> None:
    # Seven files that overlap: counted one by one, the ways between two of them are more than are tried.
    balances = (100, 130, 175, 220, 215, 220, 215, 193, 215, 202, 215, 202)
    day: list[Row] = [(1, after - before, after) for before, after in pairwise(balances)]
    ends = [(0, 3), (1, 3), (3, 7), (4, 8), (6, 8), (7, 11), (9, 11)]
    r = run(**{f"s{i}": day[a:b] for i, (a, b) in enumerate(ends)})
    assert (r.usable, [s.balance for s in r.lines]) == (True, list(balances[1:]))


def test_a_search_for_others_between_that_gives_up_leaves_a_line_in_doubt() -> None:
    # Twenty receipts of 1 lead from 105 to 125, on a file each: more steps than are tried.
    receipts: dict[str, list[Row]] = {f"r{i}": [(2, 1, 106 + i)] for i in range(20)}
    r = run(**FEE, **receipts)
    assert (r.usable, found(r)) == (False, {"repeat_not_settled": "a:3 b:2"})
    # Also if one states no balance: without it the others lead to 124 only.
    r = run(**FEE, **{**receipts, "r7": [(2, 1, None)]})
    assert {"a:3", "b:2"} <= set(found(r)["repeat_not_settled"].split())
    # Nor are a hundred tried, not even as if each could be used again and again.
    files: dict[str, list[Row]] = {"a": [(1, 5, 165), (2, -60, 105)], "b": [(2, -60, 105)]}
    r = run(**files, **{f"r{i}": [(2, 1, 106 + i)] for i in range(100)})
    assert (r.usable, found(r)) == (False, {"repeat_not_settled": "a:3 b:2"})
    # But however many there are of other days, they are not tried.
    later: dict[str, list[Row]] = {f"l{i}": [(3, 1, 106 + i)] for i in range(260)}
    assert found(run(**FEE, **later)) == {"repeated_lines": "b:2"}


def test_a_returning_balance_in_doubt_is_settled_by_the_statement_the_advice_asks_for() -> None:
    """Accounts of +10 and -10 only, in files cut anywhere: whatever is in doubt, a statement with every
    balance from before the first line to after the last settles it, and gives the account."""
    rng = random.Random(61)  # noqa: S311 - test data, not a secret
    asked = 0
    for _ in range(1500):
        rows: list[Row] = [(0, 3, 100)]
        for day in sorted(rng.randint(1, 3) for _ in range(rng.randint(4, 8))):
            amount = rng.choice((10, -10))
            rows.append((day, amount, (rows[-1][2] or 0) + amount))
        rows.append((4, 1, (rows[-1][2] or 0) + 1))
        edges = sorted({1, len(rows) - 1, *(rng.randrange(1, len(rows) - 1) for _ in range(4))})
        parts = [rows[max(1, a - rng.randint(0, 2)) : b][:: rng.choice((1, -1))] for a, b in pairwise(edges)]
        statements = {f"s{i}": part for i, part in enumerate(parts)}
        r = run(**statements)
        assert shape(r) == shape(run(**dict(reversed(statements.items())))), (rows, parts)
        if "repeat_not_settled" in found(r):
            asked += 1
            after = run((date(2026, 6, 30), date(2026, 7, 31)), **statements, advised=rows)
            assert (after.usable, set(found(after))) == (True, {"repeated_lines"}), (rows, parts)
            assert [(s.amount, s.balance) for s in after.lines] == [(a, b) for _, a, b in rows], (rows, parts)
    assert asked > 100


# -- Order within a day ----------------------------------------------------------------------------


def test_one_day_split_over_statements_is_put_in_the_order_its_balances_run_on() -> None:
    parts: dict[str, list[Row]] = {
        "before": [(1, 5, 105), (2, 5, 110)],  # ends on the day
        "p": [(2, -10, 100)],
        "q": [(2, 5, 107), (2, 2, 102)],  # newest first
        "r": [(2, 3, 110)],
        "after": [(2, -4, 106), (3, 1, 107)],  # starts on the day
    }
    for names in permutations(parts):
        r = run(**{name: parts[name] for name in names})
        assert refs(r.lines) == "before:2 before:3 p:2 q:3 q:2 r:2 after:2 after:3"
        assert (r.usable, found(r), ends(r)) == (True, {}, (100, 107))


REVERSAL: list[Row] = [(5, 10, 110), (5, -10, 100)]  # as listed 100 -> 100; the other way 110 -> 110


@pytest.mark.parametrize(
    "statements",
    [
        {"a": REVERSAL},
        {"a": REVERSAL[:1], "b": REVERSAL[1:]},  # the same two lines on two statements
        {"a": REVERSAL, "b": REVERSAL[::-1]},
    ],
)
def test_lines_that_run_on_both_ways_leave_the_balances_open(statements: dict[str, list[Row]]) -> None:
    r = run(**statements)
    assert r.usable and sum(s.amount for s in r.lines) == 0 and len(r.lines) == 2
    assert ends(r) == (None, None)
    assert len(found(r)["line_order_not_settled"].split()) == 2


@pytest.mark.parametrize(
    ("before", "after", "want"),
    [
        ([(4, 1, 100)], [], (99, 100)),
        ([(4, 1, 110)], [], (109, 110)),
        ([], [(6, 1, 101)], (100, 101)),
        ([], [(6, 1, 111)], (110, 111)),
        # A neighbour outside the period counts as well, and one without a balance is passed over.
        ([(-1, 1, 110)], [], (110, 110)),
        ([(3, 1, 107), (4, 3, None)], [], (106, 110)),
        ([], [(6, 4, None), (7, 1, 105)], (100, 105)),
    ],
)
def test_the_lines_around_settle_an_order(before: list[Row], after: list[Row], want: tuple[int, int]) -> None:
    for a in (REVERSAL, REVERSAL[::-1]):
        r = run(**{name: rows for name, rows in {"b": before, "a": a, "c": after}.items() if rows})
        assert (r.usable, found(r), ends(r)) == (True, {}, want)


def test_a_day_open_both_ways_in_mid_period_is_not_mentioned() -> None:
    # The first day is settled by the second, and that by the third.
    r = run(c=[(7, 1, 111)], b=[(6, -10, 100), (6, 10, 110)], a=[(5, 10, 110), (5, -10, 100)])
    assert (r.usable, found(r), ends(r)) == (True, {}, (110, 111))


@pytest.mark.parametrize(
    ("period", "by_date", "others", "want", "breaks"),
    [
        # The first example of ISS-0109: the balance at the end of each day.
        (JULY, [(6, -31, 969), (7, 99, None), (7, -99, None), (7, -31, 938)], {}, (1000, 938), None),
        # The second: read the wrong way round, 1 July would hide that lines are missing before it.
        (
            (date(2026, 6, 1), date(2026, 7, 31)),
            [(1, 10, 110), (1, -10, 100), (2, 5, None)],
            {"june": [(0, 3, 110)]},
            None,
            "june:2 dated:2",
        ),
        (
            JULY,
            [(1, 10, 110), (1, -10, 100), (2, 5, None)],
            {"june": [(0, 3, 110)]},
            (100, None),
            "june:2 dated:2",
        ),
    ],
    ids=["ordinary-files", "hidden-break", "break-beside-the-period"],
)
def test_a_copy_in_another_order_does_not_hide_the_direction_of_a_statement(
    period: tuple[date, date],
    by_date: list[Row],
    others: dict[str, list[Row]],
    want: tuple[int | None, int | None] | None,
    breaks: str | None,
) -> None:
    """ISS-0109. The same lines by date and once sorted by a spreadsheet, which leaves their dates in no order.
    The dates of the first show its direction, so that of the second is known too, whichever came first."""
    receipts_first = sorted(by_date, key=lambda row: row[1] < 0)
    assert [row[0] for row in receipts_first] != sorted(row[0] for row in by_date)
    copies = {"dated": by_date, "sorted": receipts_first}
    for order in permutations([*copies, *others]):
        r = run(period, **{name: (copies | others)[name] for name in order})
        assert (r.usable, ends(r) if r.usable else None) == (want is not None, want), order
        # Which copy is cited is the only thing that the upload order decides.
        said = {name: lines.replace("sorted:", "dated:") for name, lines in found(r).items()}
        assert said.get("balances_do_not_run_on") == breaks, order
        assert "line_order_not_settled" not in said, order


def test_a_longer_statement_settles_an_order() -> None:
    longer: list[Row] = [(4, 1, 100), *REVERSAL]
    for a in (REVERSAL, REVERSAL[::-1]):
        r = run(a=a, b=longer)
        assert (r.usable, set(found(r)), ends(r)) == (True, {"repeated_lines"}, (99, 100))


def test_one_stated_balance_does_not_show_the_order_of_a_day() -> None:
    r = run(a=[(5, 3, None), (5, 4, 100)])
    assert (r.usable, ends(r)) == (True, (None, None))
    assert found(r) == {"balance_not_stated": "a:2", "line_order_not_settled": "a:2 a:3"}


def test_more_orders_than_are_tried_leave_the_balances_open() -> None:
    days = {f"s{i}": [(5, i, 100 + i), (5, -i, 100)] for i in range(1, 7)}
    r = run(**days)
    assert (r.usable, ends(r)) == (True, (None, None))
    assert len(found(r)["line_order_not_settled"].split()) == 12


@pytest.mark.parametrize("blank_first", [True, False])
def test_a_statement_without_balances_is_placed_where_the_balances_leave_room(blank_first: bool) -> None:
    # Before 100; the blank 5 and a 10 that ends at 115 (blank first) or at 110.
    r = run(p=[(4, 1, 100)], blank=[(5, 5, None)], s=[(5, 10, 115 if blank_first else 110)], n=[(6, 1, 116)])
    assert refs(r.lines) == ("p:2 blank:2 s:2 n:2" if blank_first else "p:2 s:2 blank:2 n:2")
    assert (r.usable, found(r)) == (True, {})


def test_a_statement_without_balances_closes_the_gap_between_two_others() -> None:
    first, last = [(5, 12, 112)], [(5, 12, 129)]
    for r in any_order(first=first, last=last, blank=[(5, 5, None)]):
        assert (r.usable, refs(r.lines)) == (True, "first:2 blank:2 last:2")
        assert found(r) == {"placed_by_fit": "blank:2"}
        assert ends(r) == (100, 129)
    # Its lines together, in whatever order they are listed, and with the days around.
    around: dict[str, list[Row]] = {"before": [(4, 1, 100)], "after": [(6, 1, 130)]}
    for r in any_order(first=first, last=last, blank=[(5, 8, None), (5, -3, None)], **around):
        assert (r.usable, found(r), ends(r)) == (True, {}, (99, 130))
    # Two gaps, two statements.
    more: dict[str, list[Row]] = {"b1": [(5, 5, None)], "b2": [(5, 7, None)], "end": [(5, 1, 137)]}
    for r in any_order(first=first, last=last, **more):
        assert (r.usable, refs(r.lines)) == (True, "first:2 b1:2 last:2 b2:2 end:2")
        assert found(r) == {"placed_by_fit": "b1:2 b2:2"}


@pytest.mark.parametrize("row", [(5, 4, None), (5, -5, None), (4, 5, None), (6, 5, None)])
def test_a_gap_that_no_statement_closes_stays_a_break(row: Row) -> None:
    for r in any_order(first=[(5, 12, 112)], last=[(5, 12, 129)], blank=[row]):
        assert (r.usable, "balances_do_not_run_on" in found(r)) == (False, True)


def test_of_two_gaps_only_the_one_that_is_not_closed_is_named() -> None:
    # 112, then the 5, 129; from 129 to 140 something is missing.
    for r in any_order(first=[(5, 12, 112)], last=[(5, 12, 129)], blank=[(5, 5, None)], far=[(5, 1, 141)]):
        breaks = [f for f in r.findings if f.name == "balances_do_not_run_on"]
        assert (r.usable, [(refs(f.lines), f.balances) for f in breaks]) == (
            False,
            [("last:2 far:2", (129, 140))],
        )


def test_a_statement_without_balances_goes_between_where_the_days_around_show_it() -> None:
    # s then t runs on, with the -10 before or after both. Or t, the -10, s: 105, 110, 100, 105.
    day: dict[str, list[Row]] = {"s": [(5, 5, 105)], "t": [(5, 5, 110)], "blank": [(5, -10, None)]}
    for r in any_order(**day):
        assert (r.usable, ends(r)) == (True, (None, None))
        assert set(found(r)) - {"balance_not_stated"} == {"line_order_not_settled"}
    for r in any_order(**day, before=[(4, 1, 105)], after=[(6, 1, 106)]):
        assert (r.usable, found(r), ends(r)) == (True, {}, (104, 106))
        assert refs(r.lines) == "before:2 t:2 blank:2 s:2 after:2"


def test_two_places_for_a_statement_without_balances_leave_the_balances_open() -> None:
    # 100 to 110 and 105 to 115: the -5 goes from 110 to 105, or the -15 from 115 to 100.
    day: dict[str, list[Row]] = {"s": [(5, 10, 110)], "t": [(5, 10, 115)], "one": [(5, -5, None)]}
    for r in any_order(**day):
        assert (r.usable, found(r), ends(r)) == (True, {"placed_by_fit": "one:2"}, (100, 115))
    for r in any_order(**day, two=[(5, -15, None)]):
        assert (r.usable, ends(r)) == (True, (None, None))
        assert "line_order_not_settled" in found(r)


def test_a_statement_without_balances_that_could_go_between_may_still_go_first() -> None:
    # 100, 107, 110 and the -3 back to 107; or the -3 first, from 103.
    for r in any_order(s=[(5, 7, 107)], t=[(5, 3, 110)], blank=[(5, -3, None)]):
        assert (r.usable, ends(r)) == (True, (None, None))
        assert "line_order_not_settled" in found(r)
    # The day after shows that it is the last.
    for r in any_order(s=[(5, 5, 105)], blank=[(5, 3, None)], after=[(6, 1, 109)]):
        assert (refs(r.lines), found(r), ends(r)) == ("s:2 blank:2 after:2", {}, (100, 109))


def test_an_order_that_is_not_compared_leaves_the_balances_open() -> None:
    # A receipt and its reversal fit between any two of twenty statements. In all of those orders, listed
    # first, the 1 comes last; it may as well come first.
    rows: list[Row] = [(5, 2**i, 98 + 2 ** (i + 1)) for i in range(1, 21)]
    day = {f"s{i}": [row] for i, row in enumerate(rows)}
    r = run(**day, nil=[(5, 3, None), (5, -3, None)], one=[(5, 1, None)])
    assert (r.usable, ends(r)) == (True, (None, None))
    assert "line_order_not_settled" in found(r)


def test_more_ways_to_close_gaps_than_are_tried_leave_the_balances_open() -> None:
    # Ten gaps of one day, each closed by one statement: found, but not every other way is tried.
    rows: list[Row] = [(5, 2**i, 100 + 2 ** (i + 1)) for i in range(21)]
    day = {f"s{i}": blank([row]) if i % 2 else [row] for i, row in enumerate(rows)}
    r = run(**day)
    assert (r.usable, len(r.lines), ends(r)) == (True, 21, (None, None))
    assert set(found(r)) == {"line_order_not_settled", "placed_by_fit"}
    assert found(r)["placed_by_fit"] == " ".join(f"s{i}:2" for i in range(1, 21, 2))
    r = run(before=[(4, 1, 101)], **day, after=[(6, 1, 101 + 2**21)])
    assert (r.usable, found(r), ends(r)) == (True, {}, (100, 101 + 2**21))


# -- Several statements of one day without balances (ISS-0091) ---------------------------------------


def cut_up(opening: int, *lines: tuple[int, int, str]) -> dict[str, list[Row]]:
    """An account from ``opening`` on, each line (day, amount, statement); those of a statement whose name
    begins with b without their balances."""
    statements: dict[str, list[Row]] = {}
    for day, amount, name in lines:
        opening += amount
        balance = None if name.startswith("b") else opening
        statements.setdefault(name, []).append((day, amount, balance))
    return statements


def some_orders(statements: dict[str, list[Row]]) -> list[StatementRun]:
    """The run for some upload orders, which must all be the same."""
    rng = random.Random(91)  # noqa: S311 - test data, not a secret
    runs = [run(**dict(rng.sample(sorted(statements.items()), len(statements)))) for _ in range(6)]
    assert all(shape(r) == shape(runs[0]) for r in runs)
    return runs


IN_A_GAP = [(5, 30, "s"), (5, -20, "s"), (5, 8, "b1"), (5, -4, "b2"), (5, 9, "t")]
EIGHT = [(5, 3**i, f"b{i}") for i in range(8)]  # no two choices of them have the same sum


@pytest.mark.parametrize(
    "day",
    [
        [(5, -5, "b1"), (5, -13, "s"), (5, 45, "b2")],
        [(5, -5, "b1"), (5, 7, "b2"), (5, -13, "s"), (5, 45, "b3"), (5, 45, "b3"), (5, -1, "b4")],
        IN_A_GAP,
        [(5, 2, "b3"), *IN_A_GAP, (5, 70, "b4")],
        # Two gaps, of which each takes two.
        [*IN_A_GAP, (5, 100, "b3"), (5, -1, "b4"), (5, 6, "u")],
        # As many as are tried in every way: all in one gap, or on either side of the others.
        [(5, 2, "s"), *EIGHT, (5, -2, "t")],
        [*EIGHT[::2], (5, -2, "s"), *EIGHT[1::2]],
        [*EIGHT[:3], (5, 2, "s"), *EIGHT[3:6], (5, -2, "t"), *EIGHT[6:]],
    ],
    ids=["either-side", "two-either-side", "gap", "gap-and-around", "two-gaps", "eight", "4-4", "3-3-2"],
)
def test_statements_without_balances_stand_wherever_the_balances_allow(
    day: list[tuple[int, int, str]],
) -> None:
    statements = cut_up(99, (4, 1, "p"), *day, (6, 1, "q"))
    closing = 101 + sum(amount for _, amount, _ in day)
    for r in some_orders(statements):
        assert (r.usable, found(r), ends(r)) == (True, {}, (99, closing))
        assert len(r.lines) == len(day) + 2


@pytest.mark.parametrize(
    "amounts",
    [
        # Those with a balance: 3, -7, 13. Not within the limit if one of the others could be used twice.
        {"b1": 10, "s": 3, "t": -7, "b2": -6, "b3": -4, "u": 13, "b4": 11, "b5": -14},
        # Nor these if a gap could begin or end at one that states no balance.
        {"b1": -4, "s": -5, "b2": -15, "b3": -19, "t": 2, "b4": -6, "u": 19, "b5": 9, "v": -18},
    ],
    ids=["once-each", "gaps-of-stated-balances"],
)
def test_only_ways_that_can_close_a_gap_count_towards_the_limit(amounts: dict[str, int]) -> None:
    day = [(5, amount, name) for name, amount in amounts.items()]
    for r in some_orders(cut_up(50, (4, 50, "p"), *day, (6, 60, "q"))):
        assert (r.usable, found(r), ends(r)) == (True, {}, (50, 160 + sum(amounts.values())))


def test_statements_without_balances_on_either_side_of_a_day_at_an_edge() -> None:
    # 82 + 45 - 7 = 120, so the 45 comes after the -13; the -5 there too would give 115.
    statements = cut_up(100, (1, -5, "b1"), (1, -13, "s"), (1, 45, "b2"), (2, -7, "t"))
    for r in any_order(**statements):
        assert (r.usable, refs(r.lines), ends(r)) == (True, "b1:2 s:2 b2:2 t:2", (None, 120))
        assert found(r) == {"balance_not_stated": "b1:2", "placed_by_fit": "b2:2"}


def test_places_that_fit_by_chance_leave_the_balances_open() -> None:
    # 100 to 127; or the -5 after the -13 and the 5 before the 122: 95 to 122.
    day = [(1, -5, "b1"), (1, -13, "s"), (1, 45, "b2"), (2, -5, "t"), (2, 5, "b3")]
    for r in any_order(**cut_up(100, *day)):
        assert (r.usable, ends(r), sum(s.amount for s in r.lines)) == (True, (None, None), 27)
        assert {name: len(lines.split()) for name, lines in found(r).items()} == {"line_order_not_settled": 5}
    # The day after shows that the 5 is the last line, and with that the day before.
    for r in some_orders(cut_up(100, *day, (3, 1, "u"))):
        assert (r.usable, ends(r)) == (True, (None, 128))
        assert found(r) == {"balance_not_stated": "b1:2", "placed_by_fit": "b2:2"}


@pytest.mark.parametrize(
    "others",
    [
        {},
        {"b2": [(5, -5, None)]},
        {"b2": [(4, -4, None)]},
        {"b2": [(5, -4, None), (5, 1, None)]},  # only as a whole
        {"b2": [(5, -2, None)], "b3": [(5, -2, None)]},  # one file, uploaded twice
    ],
)
def test_a_gap_that_several_statements_do_not_close_stays_a_break(others: dict[str, list[Row]]) -> None:
    statements = cut_up(99, (4, 1, "p"), *IN_A_GAP, (6, 1, "q"))
    del statements["b2"]
    for r in some_orders(statements | others):
        assert (r.usable, "balances_do_not_run_on" in found(r)) == (False, True)


def test_a_break_that_may_be_in_either_of_two_gaps_says_so() -> None:
    # From 110 to 115 and from 125 to 130, and one 5. The balances around the day are the same either way.
    day: dict[str, list[Row]] = {"s": [(5, 10, 110)], "t": [(5, 10, 125)], "u": [(5, 10, 140)]}
    for r in any_order(**day, b=[(5, 5, None)]):
        assert (r.usable, r.findings[0].balances) == (False, (125, 130))
        assert set(found(r)) == {"balances_do_not_run_on", "line_order_not_settled"}


NINE = [(5, 3**i, f"b{i}") for i in range(9)]


def test_places_that_are_not_tried_are_not_settled() -> None:
    alone = some_orders(cut_up(100, *NINE[::2], (5, -2, "s"), *NINE[1::2]))
    for r in alone:
        assert (r.usable, ends(r)) == (True, (None, None))
        assert "line_order_not_settled" in found(r)
    # A break of that day does not stand alone: it may be none.
    between = [*NINE[::2], (5, -2, "s"), *NINE[1::2]]
    in_a_gap = [(5, 2, "s"), *NINE, (5, -2, "t")]
    for day in (between, in_a_gap):
        for r in some_orders(cut_up(99, (4, 1, "p"), *day, (6, 1, "q"))):
            assert not r.usable
            assert set(found(r)) == {"balances_do_not_run_on", "line_order_not_settled"}
    # All before the others or all after them is always tried.
    for day in ([*NINE, (5, -2, "s")], [(5, -2, "s"), *NINE]):
        for r in some_orders(cut_up(99, (4, 1, "p"), *day, (6, 1, "q"))):
            assert (r.usable, found(r), ends(r)) == (True, {}, (99, 99 + sum(3**i for i in range(9))))


def test_a_day_with_places_that_are_not_tried_settles_the_days_beside_it_only_by_what_it_moves() -> None:
    # The 4th goes from 100 to 100, or from 110 to 110. Of the 5th, five of nine come before the balance of
    # 113, which is not tried; that all nine come after it is, and would lead back to 110.
    before = [(5, amount, f"b{amount}") for amount in (17, 33, -60, 5, 15)]
    after = [(5, amount, f"b{amount}") for amount in (-100, -200, -400, -800)]
    fourth: list[Row] = [(4, 10, 110), (4, -10, 100)]
    for r in some_orders({"r": fourth, **cut_up(100, *before, (5, 3, "s"), *after)}):
        assert (r.usable, ends(r)) == (True, (None, None))
        assert "r:2" in found(r)["line_order_not_settled"]
    # All nine after it, and the 6th begins at 100 and what the 5th moves: so did the 5th.
    fifth = cut_up(100, (5, 3, "s"), *before, *after)
    for r in some_orders({"r": fourth, **fifth}):
        assert ends(r) == (None, None)
    for r in some_orders({"r": fourth, **fifth, "q": [(6, 1, -1386)]}):
        assert (r.usable, found(r), ends(r)) == (True, {}, (100, -1386))


def test_a_break_beside_a_day_with_places_that_are_not_tried_is_named() -> None:
    # Whatever the order of the 5th, it does not lead from 100 to 5000; nor does the 4th begin at 60.
    day = cut_up(99, (4, 1, "p"), (5, -1, "s"), *NINE)
    for r in some_orders({**day, "o": [(3, 1, 60)], "q": [(6, 1, 5000)]}):
        breaks = [refs(f.lines) for f in r.findings if f.name == "balances_do_not_run_on"]
        assert (r.usable, breaks) == (False, ["o:2 p:2", "s:2 q:2"])
        assert set(found(r)["line_order_not_settled"].split()) == {"s:2", *(f"b{i}:2" for i in range(9))}


def test_more_ways_to_close_a_gap_than_are_tried_are_not_settled() -> None:
    # The 2 leads from 170 to 172. But it would also go from 100 to 102 and so on, which is tried first.
    chain = [(5, 1, f"s{i}") for i in range(70)]
    day = [(4, 1, "p"), *chain, (5, 2, "b"), (5, 5, "t"), (6, 1, "q")]
    for r in some_orders(cut_up(99, *day)):
        assert not r.usable
        assert set(found(r)) == {"balances_do_not_run_on", "line_order_not_settled"}
    for r in some_orders(cut_up(99, *day[:21], *day[-3:])):
        assert (r.usable, found(r), ends(r)) == (True, {}, (99, 128))


def test_more_orders_than_are_tried_in_all_settle_nothing_beside_the_day() -> None:
    # As with nine of them, for the 4th: that eight come after the balance of 1110 is tried, that seven come
    # before it is not, as each of 70 others may be the first as well.
    before = [(5, amount, f"b{amount}") for amount in (17, 33, -61, 5, 15, 43, -42)]
    others = [(5, 1000 * (i + 1), f"s{i}") for i in range(69)]
    circle = [*others, (5, -sum(amount for _, amount, _ in others), "s")]
    day = cut_up(100, *before, *circle, (5, 300, "b"))
    for r in some_orders({"r": [(4, 10, 110), (4, -10, 100)], **day}):
        assert (r.usable, ends(r)) == (True, (None, None))
        assert "r:2" in found(r)["line_order_not_settled"]


def test_many_orders_with_statements_without_balances_stay_cheap() -> None:
    # They come back to where they began, so each may be the first, with a receipt and its reversal between
    # any two: a second, and without a limit on all of it a quarter of a minute.
    rng = random.Random(5)  # noqa: S311 - test data, not a secret
    amounts = [rng.randint(-99999, 99999) for _ in range(600)]
    circle = [(5, amount, f"s{i}") for i, amount in enumerate([*amounts, -sum(amounts)])]
    pairs = [(5, sign * a, f"b{a}") for a in (7, 11, 13, 17, 19, 23, 29, 31) for sign in (1, -1)]
    started = time.perf_counter()
    r = run(**cut_up(100, *circle, *pairs))
    assert time.perf_counter() - started < 12
    assert (r.usable, ends(r)) == (True, (None, None))


def test_a_receipt_and_its_reversal_without_balances_leave_a_balance_open_where_they_may_be_first() -> None:
    # Before the 7 or after it, the day goes from 100 to 107. But one end is then a line that states none.
    for r in any_order(s=[(5, 7, 107)], nil=[(5, 3, None), (5, -3, None)]):
        assert (r.usable, ends(r)) == (True, (None, None))
        assert found(r)["line_order_not_settled"] == "s:2 nil:2 nil:3"
    # The day before settles where it begins, and that the 2 comes before the 7. What is last is still open.
    for r in any_order(p=[(4, 1, 100)], b=[(5, 2, None)], s=[(5, 7, 109)], nil=[(5, 3, None), (5, -3, None)]):
        assert (r.usable, ends(r)) == (True, (99, None))
        assert set(found(r)["line_order_not_settled"].split()) == {"b:2", "s:2", "nil:2", "nil:3"}


def every_order(parts: list[list[Row]]) -> set[tuple[int | None, int | None]]:
    """For each order in which these statements run on, each whole and read in either direction: the balance
    before its first line and after its last, None where that line states none."""
    out: set[tuple[int | None, int | None]] = set()
    for order in permutations(parts):
        for read in product(*({tuple(part), tuple(part[::-1])} for part in order)):
            rows = [row for part in read for row in part]
            moved = [0, *accumulate(amount for _, amount, _ in rows)]
            openings = {b - m for (_, _, b), m in zip(rows, moved[1:], strict=True) if b is not None}
            if len(openings) == 1 and all(x[0] <= y[0] for x, y in pairwise(rows)):
                first, last = rows[0], rows[-1]
                out.add((None if first[2] is None else first[2] - first[1], last[2]))
    return out


def test_random_accounts_have_the_balances_that_every_order_gives() -> None:
    """Accounts cut into statements that do not overlap, many without balances: no break is named, and a
    balance is given exactly if every order of the statements that runs on has it."""
    rng = random.Random(92)  # noqa: S311 - test data, not a secret
    given = null = 0
    for _ in range(1500):
        n = rng.randint(3, 6)
        days = sorted(rng.choice((4, 5)) for _ in range(n))
        balances = list(accumulate((rng.choice((1, 2, 3, 5, 7, 11, -4, -9)) for _ in range(n)), initial=100))
        rows: list[Row] = [(d, b - a, b) for d, (a, b) in zip(days, pairwise(balances), strict=True)]
        edges = [0, *sorted(rng.sample(range(1, n), rng.randint(2, min(4, n - 1)))), n]
        rows = [(d, a, None if rng.random() < 0.15 else b) for d, a, b in rows]
        parts = [rows[a:b] if rng.random() < 0.5 else blank(rows[a:b]) for a, b in pairwise(edges)]
        if len({tuple(sorted((day, amount) for day, amount, _ in part)) for part in parts}) < len(parts):
            continue  # two with the same lines are one statement
        r = run(**{f"s{i}": part for i, part in enumerate(rng.sample(parts, len(parts)))})
        if "repeat_not_settled" in found(r) or "repeated_lines" in found(r):
            continue  # two of them have a line of the same date and amount
        assert r.usable and "balances_do_not_run_on" not in found(r), parts
        orders = every_order(parts) or {(None, None)}  # none, if nothing is stated
        for at, balance in enumerate(ends(r)):
            possible = {order[at] for order in orders}
            assert balance == (possible.pop() if len(possible) == 1 else None), (parts, at)
            given, null = given + (balance is not None), null + (balance is None)
    assert given > 500 and null > 500


# -- Statements that stand where they do only because they fit (ISS-0093) ---------------------------


# From 101 at the end of the 4th: 5 (106), -3 without a balance, 7 (110); so a gap of -3 on the 5th.
FOURTH: list[Row] = [(4, 1, 101)]
SIXTH: list[Row] = [(6, 1, 111)]
GAP: dict[str, list[Row]] = {"s": [(5, 5, 106)], "b": [(5, -3, None)], "t": [(5, 7, 110)]}


@pytest.mark.parametrize(
    ("statements", "note"),
    [
        (GAP, "b:2"),
        (GAP | {"p": FOURTH}, "b:2"),
        (GAP | {"q": SIXTH}, "b:2"),
        (GAP | {"p": FOURTH, "q": SIXTH}, None),  # the 5th has to move the balance by 9
        (GAP | {"p": [(4, 1, None)], "q": SIXTH}, "b:2"),
        # The other one ends or begins on the 5th, but has lines of another day too.
        ({"s": [*FOURTH, (5, 5, 106)], "b": GAP["b"], "t": GAP["t"]}, "b:2"),
        ({"s": GAP["s"], "b": GAP["b"], "t": [(5, 7, 110), *SIXTH]}, "b:2"),
        ({"s": [*FOURTH, (5, 5, 106)], "b": GAP["b"], "t": GAP["t"], "q": SIXTH}, None),
        # Between those two it has only one place, whatever fits: it is there because of its date.
        ({"s": [(4, 1, None), (5, 5, 106)], "b": GAP["b"], "t": [(5, 7, 110), (6, 1, None)]}, None),
        # All of them next to the day before, or to the day after.
        ({"p": [(4, 1, 106)], "b": GAP["b"], "t": GAP["t"]}, None),
        ({"s": GAP["s"], "b": GAP["b"], "q": [(6, 7, 110)]}, None),
        # The day before leaves only 105, 110, -10, 105 of two orders, or -5 first, though that also leads back.
        ({"p": [(4, 1, 105)], "s": [(5, 5, 105)], "t": [(5, 5, 110)], "b": [(5, -10, None)]}, "b:2"),
        ({"p": FOURTH, "b": [(5, -5, None)], "s": [(5, 5, 101)]}, None),
        # From 105, the 2 and the -2 come before the -5 or after it; the -5 may be the first of the day.
        (
            {
                "p": [(4, 1, 105)],
                "b": [(5, -5, None)],
                "s": [(5, 5, 105)],
                "nil": [(5, 2, 107), (5, -2, 105)],
                "t": [(5, 5, 110)],
            },
            None,
        ),
        # Those on either side of the others too, but not the last one, which balance_not_stated names.
        (GAP | {"p": FOURTH, "s": [(5, 5, 108)], "b0": [(5, 2, None)], "t": [(5, 7, 112)], "z": [(5, 9, None)]}, "b0:2 b:2"),
        (GAP | {"b": [(5, -4, None), (5, 1, None)]}, "b:2 b:3"),
    ],
    ids=[
        "alone",
        "day-before",
        "day-after",
        "days-around",
        "day-before-states-none",
        "ends-that-day",
        "begins-that-day",
        "ends-that-day-and-day-after",
        "one-place-by-date",
        "next-to-day-before",
        "next-to-day-after",
        "one-order-left",
        "first-or-in-a-circle",
        "first-or-in-between",
        "in-a-gap-and-around",
        "two-lines",
    ],
)  # fmt: skip
def test_statements_that_stand_where_they_do_only_because_they_fit_are_named(
    statements: dict[str, list[Row]], note: str | None
) -> None:
    for r in some_orders(statements):
        assert r.usable, found(r)
        assert found(r).get("placed_by_fit") == note
        assert not set(found(r)) & {"balances_do_not_run_on", "line_order_not_settled"}


def test_the_note_is_for_days_of_the_period_only() -> None:
    fifth, sixth = date(2026, 7, 5), date(2026, 7, 6)
    for period, note in [((fifth, fifth), {"placed_by_fit": "b:2"}), ((sixth, sixth), {})]:
        assert found(run(period, **GAP, q=SIXTH)) == note
    # Balances outside the period count as well.
    assert found(run((fifth, fifth), p=FOURTH, **GAP, q=SIXTH)) == {}


def test_an_unknown_run_does_not_say_what_was_placed_because_it_fits() -> None:
    for more in (
        {"q": [(6, 1, 999)]},  # a break
        {"y": [(6, 1, None)], "z": [(6, 1, None), (6, 2, None)]},  # one line or two
    ):
        for r in some_orders(GAP | more):
            assert not r.usable and "placed_by_fit" not in found(r)


def test_the_first_copy_of_a_statement_placed_because_it_fits_is_cited() -> None:
    assert found(run(**GAP, again=GAP["b"])) == {"repeated_lines": "again:2", "placed_by_fit": "b:2"}
    assert found(run(again=GAP["b"], **GAP)) == {"repeated_lines": "b:2", "placed_by_fit": "again:2"}


def test_the_note_brings_no_repeat_back_into_doubt() -> None:
    # The 30 between -20 and the second 15 is missing. The 5 and the -30 lead from 140 back to 115.
    files: dict[str, list[Row]] = {
        "a": [(2, 15, None), (2, -20, 95)],
        "c": [(2, 15, 140)],
        "d": [(2, 5, None)],
        "e": [(2, -30, None)],
    }
    for r in some_orders(files):
        assert (r.usable, ends(r)) == (True, (125, None))
        assert found(r) == {"balance_not_stated": "a:2", "placed_by_fit": "e:2 d:2"}


def test_a_day_with_places_that_are_not_tried_can_have_the_note() -> None:
    # The first four of nine close the gap. Not every way to divide the others is tried.
    nine = [(5, amount, f"b{i}") for i, amount in enumerate((1, 2, 4, 8, 100, 200, 400, 800, 1600))]
    for r in some_orders(cut_up(100, (5, 7, "s"), *nine[:4], (5, 9, "t"), *nine[4:])):
        assert (r.usable, ends(r)) == (True, (None, None))
        assert set(found(r)) == {"balance_not_stated", "line_order_not_settled", "placed_by_fit"}
        noted, unchecked = (set(found(r)[name].split()) for name in ("placed_by_fit", "balance_not_stated"))
        assert not noted & unchecked and noted | unchecked == {f"b{i}:2" for i in range(9)}


def test_random_accounts_have_the_note_exactly_if_every_order_calls_for_it() -> None:
    """Accounts cut into statements that do not overlap, many without balances, sometimes one missing. In
    every order that runs on some without balances stand between two others of their day, or on both sides
    of them; and no day before states a balance, or none after. Then the advice is followed."""
    rng = random.Random(93)  # noqa: S311 - test data, not a secret
    noted = 0
    for _ in range(2500):
        n = rng.randint(3, 7)
        days = sorted(rng.choice((4, 5, 5)) for _ in range(n))
        balances = list(accumulate((rng.choice((1, 2, 3, 5, 7, 11, -4, -9)) for _ in range(n)), initial=100))
        rows: list[Row] = [(d, b - a, b) for d, (a, b) in zip(days, pairwise(balances), strict=True)]
        edges = [0, *sorted(rng.sample(range(1, n), rng.randint(2, min(4, n - 1)))), n]
        parts = [rows[a:b] if rng.random() < 0.6 else blank(rows[a:b]) for a, b in pairwise(edges)]
        if len(parts) > 3 and rng.random() < 0.5:
            del parts[rng.randint(1, len(parts) - 2)]
        r = run(**{f"s{i}": part for i, part in enumerate(parts)})
        if not r.usable or "repeated_lines" in found(r):
            continue
        orders = every_whole_order(parts)
        stated = sorted(row[0] for part in parts for row in part if row[2] is not None)
        want: set[str] = set()
        for day in {row[0] for part in parts for row in part}:
            if stated and not stated[0] < day < stated[-1] and all(calls_for_it(o, day) for o in orders):
                want |= {
                    f"s{i}:{k}"
                    for i, part in enumerate(parts)
                    if part[0][0] == part[-1][0] == day and all(row[2] is None for row in part)
                    for k in range(2, len(part) + 2)
                }
        want -= set(found(r).get("balance_not_stated", "").split())
        assert set(found(r).get("placed_by_fit", "").split()) == want, parts
        if want:
            noted += 1
            whole: list[Row] = [(3, 1, 100), *rows, (6, 1, balances[-1] + 1)]
            after = run(**{f"s{i}": part for i, part in enumerate(parts)}, advised=whole)
            assert (after.usable, set(found(after))) == (True, {"repeated_lines"}), parts
            assert [(s.amount, s.balance) for s in after.lines] == [(a, b) for _, a, b in whole], parts
    assert noted > 100


def every_whole_order(parts: list[list[Row]]) -> list[tuple[list[Row], ...]]:
    """Each order in which these statements run on, each whole and read in either direction."""
    out = []
    for order in permutations(parts):
        for read in product(*([part, part[::-1]] if len(part) > 1 else [part] for part in order)):
            rows = [row for part in read for row in part]
            moved = accumulate(amount for _, amount, _ in rows)
            openings = {row[2] - m for row, m in zip(rows, moved, strict=True) if row[2] is not None}
            if len(openings) <= 1 and all(x[0] <= y[0] for x, y in pairwise(rows)):
                out.append(read)
    return out


def calls_for_it(order: tuple[list[Row], ...], day: int) -> bool:
    """Whether of the statements of ``day`` some without a balance stand between two others or on both sides."""
    here = [part for part in order if any(row[0] == day for row in part)]
    others = [i for i, part in enumerate(here) if any(row[2] is not None for row in part)]
    free = [i for i, part in enumerate(here) if i not in others and part[0][0] == part[-1][0]]
    if all(here[i][0][0] != here[i][-1][0] for i in others):
        return False  # each has only one place by its date
    return any(others[0] < i < others[-1] for i in free) or (
        free[0] < others[0] < free[-1] if free else False
    )


# -- Checks ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("statements", "usable", "lines", "balances"),
    [
        ({"a": [(1, 5, 105)], "b": [(3, 1, 116)]}, False, "a:2 b:2", (105, 115)),
        # Checked together over blanks, on either side of the gap, and into an overdraft.
        (
            {"a": [(1, 5, 105), (2, 2, None)], "b": [(3, -9, None), (4, -200, -90)]},
            False,
            "a:2 b:3",
            (105, 117),
        ),
        # Within one statement as well.
        ({"a": [(1, 5, 105), (2, 1, 107)]}, False, "a:2 a:3", (105, 106)),
        # Either line outside the period: flagged only.
        ({"a": [(0, 5, 105)], "b": [(1, 1, 116)]}, True, "a:2 b:2", (105, 115)),
        ({"a": [(31, 5, 105)], "b": [(32, 1, 116)]}, True, "a:2 b:2", (105, 115)),
        ({"a": [(0, 5, 105)], "b": [(5, 1, None)], "c": [(32, 1, 116)]}, True, "a:2 c:2", (105, 114)),
    ],
)
def test_a_break_is_found_where_it_is(
    statements: dict[str, list[Row]], usable: bool, lines: str, balances: tuple[int, int]
) -> None:
    r = run(**statements)
    assert r.usable is usable
    assert [(f.name, refs(f.lines), f.balances) for f in r.findings] == [
        ("balances_do_not_run_on", lines, balances)
    ]


def test_a_break_that_depends_on_an_open_order_says_so() -> None:
    # Read the other way, a ends at 105 and the difference is 12, not 10.
    r = run(a=[(1, 5, 105), (1, 2, None)], b=[(3, 1, 118)])
    assert (r.usable, r.findings[0].balances) == (False, (105, 115))
    assert found(r) == {"balances_do_not_run_on": "a:2 b:2", "line_order_not_settled": "a:2 a:3"}


def test_only_breaks_beside_the_period_are_mentioned() -> None:
    r = run(a=[(-9, 1, 7), (0, 5, 105)], b=[(1, 1, 106), (31, 1, 107)], c=[(32, 1, 108), (40, 1, 500)])
    assert (refs(r.lines), r.usable, found(r)) == ("b:2 b:3", True, {})


def test_an_unknown_run_names_only_what_makes_it_unknown() -> None:
    r = run(edge=[(0, 5, 50)], a=[(1, 5, 105)], b=[(3, 1, 116)], again=[(1, 5, 105)], c=[(4, 2, None)])
    assert (r.usable, found(r)) == (False, {"balances_do_not_run_on": "a:2 b:2"})


@pytest.mark.parametrize(
    ("rows", "unchecked"),
    [
        ([(1, 1, None), (2, 1, 102), (3, 1, None), (4, 1, 104), (5, 1, None)], "a:2 a:6"),
        ([(1, 1, None), (2, 1, None)], "a:2 a:3"),
        # Balances outside the period check the lines inside it.
        ([(0, 1, 101), (1, 1, None), (31, 1, None), (32, 1, 104)], None),
    ],
)
def test_lines_no_balance_checks_are_listed(rows: list[Row], unchecked: str | None) -> None:
    r = run(a=rows)
    assert (r.usable, found(r).get("balance_not_stated")) == (True, unchecked)
    assert set(found(r)) <= {"balance_not_stated"}


@pytest.mark.parametrize("statements", [{}, {"a": []}, {"a": [(0, 1, 1)], "b": [(32, 1, 9)]}])
def test_no_line_in_the_period(statements: dict[str, list[Row]]) -> None:
    r = run(**statements)
    assert (r.lines, r.usable, found(r)) == ((), False, {"no_line_in_period": ""})


def test_the_first_and_last_day_belong_to_the_period() -> None:
    r = run(a=[(0, 1, 101), (1, 1, 102), (31, 1, 103), (32, 1, 104)])
    assert (refs(r.lines), ends(r)) == ("a:3 a:4", (101, 103))


# -- Any cut of any run ----------------------------------------------------------------------------


@pytest.mark.parametrize("blank_share", [0.0, 0.25])
def test_statements_cut_from_one_run_give_it_back_in_any_upload_order(blank_share: float) -> None:
    """Random runs cut into overlapping statements in either direction. Amounts are distinct powers of
    two, so no two lines can be taken for each other: always usable, the whole record, never a break."""
    rng = random.Random(56)  # noqa: S311 - test data, not a secret
    for _ in range(300):
        n = rng.randint(1, 12)
        days = sorted(rng.randint(1, 6) for _ in range(n))
        rows: list[Row] = []
        balance = 1000
        for i, day in enumerate(days):
            amount = rng.choice((-1, 1)) * 2**i
            balance += amount
            rows.append((day, amount, balance))
        cuts = sorted({0, n, *(rng.randrange(n) for _ in range(3))})
        pieces = [(max(0, a - rng.randint(0, 2)), b) for a, b in pairwise(cuts)]
        if blank_share:  # only lines on one statement: a blank repeat may rightly be unsettled
            shared = {i for i in range(n) if sum(a <= i < b for a, b in pieces) > 1}
            rows = [
                (d, a, None if i not in shared and rng.random() < blank_share else b)
                for i, (d, a, b) in enumerate(rows)
            ]
        statements = [
            statement(f"s{k}", rows[a:b][:: rng.choice((1, -1))]) for k, (a, b) in enumerate(pieces)
        ]
        r = build_run(statements, *JULY)
        assert r.usable and "balances_do_not_run_on" not in found(r), (rows, pieces, found(r))
        assert sorted((s.date, s.amount) for s in r.lines) == sorted(
            (s.date, s.amount) for s in statement("run", rows)
        )
        assert ends(r)[0] in (None, rows[0][2] and rows[0][2] - rows[0][1])
        assert ends(r)[1] in (None, rows[-1][2])
        rng.shuffle(statements)
        assert shape(build_run(statements, *JULY)) == shape(r)


@pytest.mark.parametrize("rows", [[(1, 0, 5)], [(1, 1, 6), (1, -1, 5)], [(1, 1, None)]])
def test_many_repeated_lines_do_not_go_quadratic(rows: list[Row]) -> None:
    """Statements of 200,000 equal lines that nearly agree at every offset: about a second when the
    comparison is linear, minutes when each offset is compared afresh."""
    many = rows * (200_000 // len(rows))
    started = time.perf_counter()
    run(a=many, b=[*many[: len(many) // 2], (1, 2, 7)])
    assert time.perf_counter() - started < 12


RISING: list[Row] = [(1, 1, n) for n in range(1, 200_001)]
UP_DOWN: list[Row] = [(1, 1, 6), (1, -1, 5)] * 100_000
EQUAL: list[Row] = [(1, 1, None)] * 199_999


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (RISING, blank(RISING[:100_000])),
        (blank(RISING, *range(0, 200_000, 2)), blank(RISING[100_000:], *range(1, 100_000, 2))),
        (blank(UP_DOWN, *range(0, 200_000, 3)), blank(UP_DOWN[100_000:], *range(1, 100_000, 3))),
        # Every other balance of b is off by one, so its balances do not run on.
        (
            UP_DOWN,
            [
                (1, a, None if i % 3 else b + i % 2)
                for i, (_, a, b) in enumerate([(1, 1, 6), (1, -1, 5)] * 50_000)
            ],
        ),
        # Equal lines with one balance: they agree everywhere, and either may run the other way round.
        ([*EQUAL, (1, 1, 200_000)], [*EQUAL[:100_000], (1, 1, 200_000)]),
        ([*EQUAL[:40_000], (1, 1, 7)], [*EQUAL[:20_000], (1, 1, 999_999)]),
    ],
    ids=["blank", "alternate", "up-and-down", "not-running-on", "one-balance", "other-balances"],
)
def test_blank_copies_do_not_go_quadratic(a: list[Row], b: list[Row]) -> None:
    started = time.perf_counter()
    run(a=a, b=b)
    assert time.perf_counter() - started < 12


def test_many_overlapping_statements_of_one_day_are_one_run() -> None:
    # Every two that overlap are asked whether others fit between them: about a second.
    rng = random.Random(4)  # noqa: S311 - test data, not a secret
    amounts = [rng.randint(-9999, 9999) for _ in range(972)]
    rows: list[Row] = [(1, a, sum(amounts[: i + 1])) for i, a in enumerate(amounts)]
    parts = {f"s{i}": rows[8 * i : 8 * i + 20] for i in range(120)}
    started = time.perf_counter()
    r = run(**dict(rng.sample(sorted(parts.items()), len(parts))))
    assert time.perf_counter() - started < 12
    assert (r.usable, [s.amount for s in r.lines]) == (True, amounts)


def test_many_statements_of_one_day_cut_anywhere_are_one_run() -> None:
    # More ways to go from one to the next than are tried. But none leads back to a balance that was there
    # before, not even if each statement could be used again and again.
    rng = random.Random(6)  # noqa: S311 - test data, not a secret
    for _ in range(5):
        amounts = [rng.randint(-9999, 9999) for _ in range(150)]
        rows: list[Row] = [(1, a, sum(amounts[: i + 1])) for i, a in enumerate(amounts)]
        files, end = [], 0
        while end < 150:  # each begins up to six lines before the end of those so far
            first = max(0, end - rng.randint(0, 6))
            files.append(rows[first : max(first, end + rng.randint(0, 6)) + 1][:: rng.choice((1, -1))])
            end = max(end, first + len(files[-1]))
        r = run(**{f"s{i}": file for i, file in enumerate(rng.sample(files, len(files)))})
        assert (r.usable, [s.amount for s in r.lines]) == (True, amounts)


def test_equal_lines_with_every_balance_stay_cheap() -> None:
    # Where one may begin in another its balances say, not its lines: half a second, and not half a minute.
    rng = random.Random(1)  # noqa: S311 - test data, not a secret
    rows: list[Row] = [(1, -5, -5 * i) for i in range(1, 301)]
    started = time.perf_counter()
    r = run(**{f"s{i}": rows[k:] for i, k in enumerate([0, *rng.sample(range(1, 300), 29)])})
    assert time.perf_counter() - started < 12
    assert (r.usable, len(r.lines)) == (True, 300)


def test_many_statements_of_one_day_stay_cheap() -> None:
    # Many ways to put one between two others: the search for one gives up at a limit.
    rng = random.Random(3)  # noqa: S311 - test data, not a secret
    amounts = [rng.choice((5, -5, 7)) for _ in range(400)]
    rows: list[Row] = [(1, a, sum(amounts[: i + 1])) for i, a in enumerate(amounts)]
    starts = [rng.randrange(380) for _ in range(40)]
    started = time.perf_counter()
    run(**{f"s{i}": blank(rows[k : k + 20], *range(19)) for i, k in enumerate(starts)})
    assert time.perf_counter() - started < 12


# -- One limit for all pairs of a run --------------------------------------------------------------


def work(
    monkeypatch: pytest.MonkeyPatch, files: Sequence[Sequence[Row]], limit: int
) -> tuple[StatementRun, int]:
    """The run with this limit, and how many lines are gone through to lay the statements over each other: counted
    where it is done, not as the module counts it."""
    lines = 0
    agreeing, fits, same_lines = statement_run._agreeing, statement_run._Way.fits, statement_run._same_lines

    def counted_agreeing(pattern: list[int], text: list[int]) -> list[int]:
        nonlocal lines
        lines += len(pattern) + len(text)
        return agreeing(pattern, text)

    def counted_fits(way: statement_run._Way) -> bool:
        nonlocal lines
        lines += 0 if way.outer.steady and way.inner.steady else way.shared
        return fits(way)

    def counted_same_lines(ways: list[statement_run._Way], steps: statement_run._Steps) -> bool:
        nonlocal lines
        same = same_lines(ways, steps)
        lines += sum(way.shared for way in ways) if len(ways) > 1 and same else 0
        return same

    with monkeypatch.context() as patch:
        patch.setattr(statement_run, "_agreeing", counted_agreeing)
        patch.setattr(statement_run._Way, "fits", counted_fits)
        patch.setattr(statement_run, "_same_lines", counted_same_lines)
        patch.setattr(statement_run, "MAX_STEPS", limit)
        return run(**{f"s{i:03}": rows for i, rows in enumerate(files)}), lines


def equal_lines(files: int, size: int, *, all_end_alike: bool) -> list[list[Row]]:
    """Statements of one day cut at random from ``size`` equal lines. Only one line of each states its balance:
    the first one, or the last one, which is then the same on all."""
    rng = random.Random(90)  # noqa: S311 - test data, not a secret
    rows: list[Row] = [(1, -5, -5 * i) for i in range(1, size + 1)]
    out = []
    for _ in range(files):
        n = rng.randrange(size // 2, size + 1)
        first = size - n if all_end_alike else rng.randrange(size - n + 1)
        out.append(blank(rows[first : first + n], *(range(n - 1) if all_end_alike else range(1, n))))
    return out


@pytest.mark.parametrize("all_end_alike", [False, True])
def test_many_files_of_equal_lines_stay_cheap(monkeypatch: pytest.MonkeyPatch, all_end_alike: bool) -> None:
    # The balances leave one place where each may begin in another: no two are gone through line by line. With
    # every place tried it was some 550 lines for each of the 435 pairs, in both directions and readings.
    files = equal_lines(30, 200, all_end_alike=all_end_alike)
    r, lines = work(monkeypatch, files, statement_run.MAX_STEPS // 100)
    assert (r.usable, set(found(r)), lines) == (False, {"repeat_not_settled"}, 0)


def up_and_down(files: int, size: int, *, wrong: bool) -> list[list[Row]]:
    """Statements of one day that agree at every other line. One in three has every balance, the others none; or
    all have some, and a wrong one, so that they do not run on."""
    rows: list[Row] = [(1, 1, 6), (1, -1, 5)] * size
    parts = [rows[i : size + 3 * i] for i in range(files)]
    if wrong:
        return [
            [*blank(part[:-1], *range(i % 7, len(part) - 1, 2)), (1, 1, 99)] for i, part in enumerate(parts)
        ]
    return [part if i % 3 == 0 else blank(part, *range(len(part))) for i, part in enumerate(parts)]


@pytest.mark.parametrize("wrong", [False, True])
def test_one_limit_holds_for_all_pairs_of_a_run(monkeypatch: pytest.MonkeyPatch, wrong: bool) -> None:
    ten, twenty = up_and_down(10, 100, wrong=wrong), up_and_down(20, 100, wrong=wrong)
    assert work(monkeypatch, ten, statement_run.MAX_STEPS)[1] > 20_000
    for limit in (0, 100, 1_000, 10_000):  # not for each pair: they have 45 and 190
        for files in (ten, twenty):
            r, lines = work(monkeypatch, files, limit)
            assert (r.usable, set(found(r)) & {"repeat_not_settled"}) == (False, {"repeat_not_settled"})
            assert lines <= limit


@pytest.mark.parametrize("files", [30, 120])
def test_ordinary_files_of_one_day_stay_far_below_the_limit(
    monkeypatch: pytest.MonkeyPatch, files: int
) -> None:
    rng = random.Random(4)  # noqa: S311 - test data, not a secret
    amounts = [rng.randint(-9999, 9999) for _ in range(8 * files + 12)]
    rows: list[Row] = [(1, a, sum(amounts[: i + 1])) for i, a in enumerate(amounts)]
    parts = [rows[8 * i : 8 * i + 20] for i in range(files)]
    r, _ = work(monkeypatch, parts, statement_run.MAX_STEPS // 20)
    assert (r.usable, [s.amount for s in r.lines]) == (True, amounts)


ODD: list[Row] = [(5, 5, 105), (5, 7, 99), (5, 5, 104)]  # its balances do not run on
FIVES: list[Row] = [(2, 5, None)] * 40


@pytest.mark.parametrize(
    ("statements", "limit", "doubt"),
    [
        # b lies in a, but may begin at any of 40 lines.
        ({"a": [W, *FIVES, (3, 1, 306)], "b": [*FIVES, (3, 1, None)]}, 80, 82),
        # Balances that do not run on are compared line by line.
        ({"a": [W, *ODD], "b": blank(ODD, 1)}, 2, "a:3 a:4 a:5 b:2 b:3 b:4"),
        # b lies in a in two ways that leave the same lines.
        ({"a": [(2, -10, None), (2, -10, 85)], "b": [(2, -10, 85)]}, 11, "a:2 a:3 b:2"),
        # Whether r and q lead from the one -20 to the other: they do not.
        ({**FEE, "r": [(2, 1, 106)], "q": [(2, 2, 108)]}, 50, "a:3 b:2"),
        # The same where no shared line is stated on both, and it is asked when all others are joined.
        ({"a": [(2, 5, None), (2, 10, None), (2, -5, 110)], "b": [(2, 5, 125)]}, 1, "a:2 b:2"),
        # Two without any balance.
        ({"a": [*FIVES, (3, 1, None)], "b": [(1, 1, None), *FIVES]}, 0, 80),
    ],
    ids=["places", "line by line", "same lines", "between", "waiting", "no balance"],
)
def test_what_is_not_tried_is_not_settled(
    monkeypatch: pytest.MonkeyPatch, statements: dict[str, list[Row]], limit: int, doubt: str | int
) -> None:
    # Without the limit all are settled, but for the last two, which no balance tells apart.
    assert ("repeat_not_settled" in found(any_order(**statements)[0])) == (doubt == 80)
    monkeypatch.setattr(statement_run, "MAX_STEPS", limit)
    for r in any_order(**statements):
        named = sorted(found(r)["repeat_not_settled"].split())
        assert (r.usable, "balances_do_not_run_on" in found(r)) == (False, False)
        assert doubt in (" ".join(named), len(named))


def test_no_figure_of_a_run_in_which_a_search_was_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    # c's balances contradict each other. It is joined to a, by the balance of 59 on both, and b then has 109 where
    # they have 21: a break. If c is not tried, a is joined to b and all is well in the period. It is not known, and
    # the lines named are those that were not tried, though they are of the day before.
    a: list[Row] = [(1, -50, 59), (2, -50, 9)]
    c: list[Row] = [(1, -50, 21), (1, -50, 59)]
    statements, period = {"a": a, "b": [(1, -50, 109), *a], "c": c}, (date(2026, 7, 2), date(2026, 7, 3))
    assert set(found(run(period, **statements))) == {"balances_do_not_run_on"}
    monkeypatch.setattr(statement_run, "MAX_STEPS", 0)
    for names in permutations("abc"):
        r = run(period, **{name: statements[name] for name in names})
        assert (r.usable, found(r)) == (False, {"repeat_not_settled": "c:3 a:2"})


@pytest.mark.parametrize(
    "statements",
    [
        {"a": [W, *FIVES, (3, 1, 306)], "b": [*FIVES, (3, 1, None)]},
        {"a": [W, *FIVES[:9], (3, 1, 151)], "b": [*FIVES[:9], (3, 1, None)]},
        {"a": [W, *ODD], "b": blank(ODD, 1)},
        {"a": [(2, -10, None), (2, -10, 85)], "b": [(2, -10, 85)]},
        {**FEE, "r": [(2, 1, 106)], "q": [(2, 2, 108)]},
        {"a": [(2, 5, None), (2, 10, None), (2, -5, 110)], "b": [(2, 5, 125)]},
        {"a": [*FIVES, (3, 1, None)], "b": [(1, 1, None), *FIVES]},
        # a and b are first, and not tried they leave no doubt: each line has another balance. Then c and d.
        {
            "a": [(-1, 1, 1), (0, 5, 3), (0, 5, 99)],
            "b": [(-1, 1, 2), (0, 5, 50)],
            "c": [W, *ODD],
            "d": blank(ODD, 1),
        },
    ],
    ids=[
        "many places",
        "few places",
        "line by line",
        "same lines",
        "between",
        "waiting",
        "no balance",
        "after",
    ],
)
def test_no_figure_at_any_limit_below_what_a_run_takes(
    monkeypatch: pytest.MonkeyPatch, statements: dict[str, list[Row]]
) -> None:
    # The doubt is of the days before the period, so there it is hidden: only that a search was given up can tell.
    taken = 0
    take = statement_run._Steps.take

    def counted(steps: statement_run._Steps, n: int) -> None:
        nonlocal taken
        taken += n
        take(steps, n)

    period, files = (date(2026, 7, 6), date(2026, 7, 7)), {**statements, "next": [(6, 2, 500)]}
    with monkeypatch.context() as patch:
        patch.setattr(statement_run._Steps, "take", counted)
        free = run(period, **files)
    assert free.usable and 0 < taken < 1_000
    for limit in range(taken + 1):
        monkeypatch.setattr(statement_run, "MAX_STEPS", limit)
        r = run(period, **files)
        assert (r.usable, "repeat_not_settled" in found(r)) == (limit == taken, limit < taken), limit
    assert shape(r) == shape(free)


def test_low_limits_only_make_results_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    """Random accounts cut into statements, some with balances that are blank or wrong: with a limit a run has the
    figures it has without one, or none, whatever the upload order."""
    rng = random.Random(70)  # noqa: S311 - test data, not a secret
    kept = lost = 0
    for _ in range(250):
        rows: list[Row] = []
        for day in sorted(rng.choice((1, 1, 2, 3)) for _ in range(rng.randint(4, 16))):
            amount = rng.choice((-5, -5, 5, 10))
            rows.append((day, amount, (rows[-1][2] or 0) + amount if rows else 100 + amount))
        files: dict[str, list[Row]] = {}
        for i in range(rng.randint(2, 6)):
            first = rng.randrange(len(rows))
            part = rows[first : first + rng.randint(1, 9)]
            part = blank(part, *(k for k in range(len(part)) if rng.random() < rng.choice((0, 0, 0.5))))
            if rng.random() < 0.1:
                part[0] = (*part[0][:2], rng.randint(0, 99))
            files[f"s{i}"] = part[:: rng.choice((1, -1))]
        period = rng.choice((JULY, (date(2026, 7, 2), date(2026, 7, 3))))
        free = run(period, **files)
        for limit in (0, 10, 100):
            with monkeypatch.context() as patch:
                patch.setattr(statement_run, "MAX_STEPS", limit)
                r = run(period, **files)
                assert shape(run(period, **dict(rng.sample(sorted(files.items()), len(files))))) == shape(r)
            assert not r.usable or shape(r) == shape(free), (files, limit)
            kept += r.usable
            lost += free.usable and not r.usable
    assert kept > 100 and lost > 40


def test_a_statement_with_every_balance_settles_files_that_use_up_the_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # What the finding advises. The balances leave each file one place in it, and looking at one is free.
    files = equal_lines(12, 40, all_end_alike=False)
    whole: list[Row] = [(0, 1, 0), *((1, -5, -5 * i) for i in range(1, 41)), (2, 1, -199)]
    for limit in (0, statement_run.MAX_STEPS):
        assert not work(monkeypatch, files, limit)[0].usable
        r, _ = work(monkeypatch, [*files, whole], limit)
        assert (r.usable, set(found(r)), len(r.lines)) == (True, {"repeated_lines"}, 41)


def test_a_search_that_ends_early_hides_no_break_where_no_line_can_be_shared() -> None:
    # Equal amounts, but every balance is stated and no two are the same. More ways than are tried: that left the
    # two open, and an open pair of one day hides every break of it.
    a: list[Row] = [(5, 5, 5 * i) for i in range(1, 101)]
    a[50] = (5, 5, 777)
    r = run(a=a, b=[(5, 5, 5 * i + 2) for i in range(1, 101)])
    assert (r.usable, set(found(r)), len(r.lines)) == (False, {"balances_do_not_run_on"}, 200)


# -- Thousands of statements (ISS-0111) ------------------------------------------------------------


def small_statements(files: int, kind: str) -> list[list[StatementLine]]:
    """Statements that follow each other, each with one line of its own."""
    rng = random.Random(111)  # noqa: S311 - test data, not a secret
    balance, out = 0, []
    for i in range(files):
        day = 1 + 28 * i // files if kind == "four weeks" else 1
        fee: list[Row] = [(day, -5, None)] if kind.startswith("a fee") else []
        amount = 10 if kind == "one amount" else rng.randint(-99_999, 99_999)
        balance += amount - 5 * len(fee)
        out.append(
            statement(f"s{i}", [*fee, (day, amount, None if kind.endswith("no balance") else balance)])
        )
    return rng.sample(out, files)


@pytest.mark.parametrize(
    ("kind", "files", "pairs"),
    [
        ("one day", 2_000, 4_000),
        ("four weeks", 2_000, 4_000),
        ("one amount", 2_000, 4_000),
        ("no balance", 2_000, 4_000),
        ("a fee without a balance on each", 2_000, 4_000),
        # Each two of these may share the fee, so all 79,800 are compared. But nothing is kept for each two.
        ("a fee on each, and no balance", 400, 80_000),
    ],
)
def test_thousands_of_small_statements_stay_cheap(
    monkeypatch: pytest.MonkeyPatch, kind: str, files: int, pairs: int
) -> None:
    # Counted is how many pairs are compared, and the most memory used, not the time. With every pair compared and
    # kept, each of 1,000 files took 0.1 MB and each of 6,000 files 0.7 MB, and the 6,000 took half a minute.
    compared = 0
    relate = statement_run._relate

    def counted(*args: Any) -> statement_run._Relation:
        nonlocal compared
        compared += 1
        return relate(*args)

    statements = small_statements(files, kind)
    monkeypatch.setattr(statement_run, "_relate", counted)
    tracemalloc.start()
    try:
        r = build_run(statements, *JULY)
        most = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(r.lines) > 0.9 * files
    assert compared < pairs and most < 20_000 * files


def one_by_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold each two blocks against each other, as what is asked of them is defined."""

    def follows(apart: statement_run._Apart, a: statement_run._Block, b: statement_run._Block) -> bool:
        if not a.stated or not b.stated:
            return False
        (_, end, _, last), (start, _, first, _) = apart._span(a), apart._span(b)
        return end < start and last == first

    def unproven(
        apart: statement_run._Apart, blocks: list[statement_run._Block], others: list[statement_run._Block]
    ) -> list[statement_run._Block]:
        return [
            a
            for a in blocks
            if any(a is not b and not follows(apart, a, b) and not follows(apart, b, a) for b in others)
        ]

    monkeypatch.setattr(statement_run, "_near", lambda block, others: list(others))
    monkeypatch.setattr(statement_run._Apart, "unproven", unproven)


def test_random_accounts_say_what_they_say_with_each_two_statements_compared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rng = random.Random(112)  # noqa: S311 - test data, not a secret
    accounts = []
    for _ in range(600):
        amounts = rng.choice(((5, -5), (10, 10, -20), (1, 2, 3, -4, 7, 11)))
        balance, stated, rows = 100, rng.choice((1, 0.9, 0.5)), []
        for day in sorted(rng.choice((1, 1, 2)) for _ in range(rng.randint(8, 14))):
            amount = rng.choice(amounts)
            balance += amount
            rows.append((day, amount, balance))
        files: dict[str, list[Row]] = {}
        edges = [0, *sorted(rng.sample(range(1, len(rows)), rng.randint(5, 7))), len(rows)]
        for a, b in pairwise(edges):  # one in four goes on into the next one
            part: list[Row] = rows[a : b + rng.choice((0, 0, 0, 1))]
            part = [
                (day, amount, balance if rng.random() < stated else None) for day, amount, balance in part
            ]
            files[f"s{a}"] = part[:: rng.choice((1, -1))]
        if rng.random() < 0.3:
            del files[f"s{edges[2]}"]
        accounts.append(files)
    runs = [run(**files) for files in accounts]
    one_by_one(monkeypatch)
    for files, r in zip(accounts, runs, strict=True):
        plain = run(**files)
        assert (r, r.steps_left) == (plain, plain.steps_left), files
    assert 100 < sum(r.usable for r in runs) < 500


# -- Which breaks are named where a day has several statements (ISS-0110) ---------------------------


def missing(opening: int, *lines: tuple[int, int, str]) -> dict[str, list[Row]]:
    """As cut_up, without the statements whose names begin with x."""
    return {name: rows for name, rows in cut_up(opening, *lines).items() if not name.startswith("x")}


def named(
    statements: dict[str, list[Row]], period: tuple[date, date] = JULY
) -> tuple[bool, list[tuple[str, str, Any]]]:
    """Whether the run is ok, and its findings with their lines and balances, the same in any upload order."""
    rng = random.Random(110)  # noqa: S311 - test data, not a secret
    runs = [run(period, **dict(rng.sample(sorted(statements.items()), len(statements)))) for _ in range(6)]
    says = [(r.usable, [(f.name, refs(f.lines), f.balances) for f in r.findings]) for r in runs]
    assert all(said == says[0] for said in says)
    return says[0]


# One payment each, from 1,000. That of 20 is not uploaded.
ELEVENTH = missing(1000, (10, 100, "a"), (11, -10, "s"), (11, -20, "x"), (11, -30, "t"))


@pytest.mark.parametrize(
    ("opening", "lines", "want"),
    [
        (1000, [(10, 100, "a"), (11, -10, "s"), (11, -20, "x"), (11, -30, "t")], {"s:2 t:2": (1090, 1070)}),
        (
            1000,
            [(6, 60, "a"), (7, -10, "s"), (7, -20, "x"), (7, -30, "t"), (8, 5, "u")],
            {"s:2 t:2": (1050, 1030)},
        ),
        # One missing on each of two days, and two on one.
        (
            1000,
            [
                *((5, -10, "s"), (5, -20, "x1"), (5, -30, "t")),
                *((6, -5, "u"), (6, -15, "x2"), (6, -25, "v"), (7, 50, "w")),
            ],
            {"s:2 t:2": (990, 970), "u:2 v:2": (935, 920)},
        ),
        (
            1000,
            [(5, -10, "s"), (5, -20, "x1"), (5, -30, "t"), (5, -15, "x2"), (5, -25, "u"), (6, 50, "v")],
            {"s:2 t:2": (990, 970), "t:2 u:2": (940, 925)},
        ),
        # From 105 one may go on with the 10, which leads on to the 50, or with the -5, which leads nowhere.
        (
            100,
            [(4, -5, "s"), (4, 10, "t"), (4, -10, "x"), (4, 50, "u"), (5, -30, "v")],
            {"t:2 u:2": (105, 95)},
        ),
        # The days around are those of statements of several days.
        (
            100,
            [
                (4, 9, "s"),
                (5, -20, "s"),
                (5, -30, "t"),
                (5, 40, "x"),
                (5, 7, "u"),
                (5, -50, "v"),
                (6, 1, "v"),
            ],
            {"t:2 u:2": (59, 99)},
        ),
        # They are those of one statement, which leaves out the day between.
        (
            100,
            [(4, 10, "s"), (5, -10, "t"), (5, -20, "x"), (5, 15, "u"), (6, 5, "s")],
            {"t:2 u:2": (100, 80)},
        ),
        # Those that state no balance are counted with the day: between two days, and before or after the others.
        (
            100,
            [(4, -10, "s"), (4, -20, "x"), (4, 50, "t"), (5, -40, "b"), (6, 5, "u")],
            {"s:2 t:2": (90, 70)},
        ),
        (
            100,
            [(4, 20, "s"), (4, -30, "x"), (4, -50, "t"), (6, -40, "b"), (6, 50, "u")],
            {"s:2 t:2": (120, 90)},
        ),
        (
            100,
            [
                (4, 9, "s"),
                (5, -20, "t"),
                (5, -30, "x"),
                (5, 40, "u"),
                (5, -50, "b"),
                (5, 15, "v"),
                (6, 1, "w"),
            ],
            {"t:2 u:2": (89, 59)},
        ),
        # The b of the 5th is before the other (97 to 105), where the 4th ends at 97, or after it (100 to 108).
        (
            110,
            [(4, -13, "s"), (4, -7, "x"), (4, 10, "t"), (5, 5, "u"), (5, 3, "b"), (6, 1, "v")],
            {"s:2 t:2": (97, 90)},
        ),
    ],
    ids=[
        "the 11th",
        "the 7th",
        "two days",
        "two of a day",
        "two ways to go on",
        "long ones",
        "a long one around it",
        "blank between",
        "blank before",
        "blank in a gap",
        "blank before or after",
    ],
)
def test_of_the_orders_of_a_day_the_one_with_the_fewest_breaks_is_named(
    opening: int, lines: list[tuple[int, int, str]], want: dict[str, tuple[int, int]]
) -> None:
    breaks = [("balances_do_not_run_on", *found) for found in want.items()]
    assert named(missing(opening, *lines)) == (False, breaks)


def test_no_break_is_named_beside_a_period_in_which_nothing_is_missing() -> None:
    tenth = (date(2026, 7, 10), date(2026, 7, 10))
    r = run(tenth, **ELEVENTH)
    assert (named(ELEVENTH, tenth), ends(r)) == ((True, []), (1000, 1100))
    # The same after the gap. A break at the edge itself stays.
    twelfth = (date(2026, 7, 12), date(2026, 7, 12))
    assert named({**ELEVENTH, "u": [(12, 5, 1045)]}, twelfth) == (True, [])
    edge = ("balances_do_not_run_on", "t:2 u:2", (1040, 1050))
    assert named({**ELEVENTH, "u": [(12, 5, 1055)]}, twelfth) == (True, [edge])


def test_the_days_of_a_usable_period_stay_as_they_are() -> None:
    # The 91 comes before the 10 or after it. Of the 2nd, u goes on from the 10, and t from nothing. That is no
    # proof that the 91 comes before it: a statement is missing either way, and the balances are open as before.
    first = (date(2026, 7, 1), date(2026, 7, 1))
    day: dict[str, list[Row]] = {"s": [(1, -10, 110)], "b": [(1, -91, None)]}
    beside: dict[str, list[Row]] = {"t": [(2, 5, 26)], "u": [(2, 10, 120)]}
    assert named({**day, **beside}, first) == (
        True,
        [("balances_do_not_run_on", "s:2 t:2", (110, 112)), ("line_order_not_settled", "s:2 b:2", None)],
    )
    assert ends(run(first, **day, **beside)) == (None, None)


def test_an_unknown_run_always_says_why() -> None:
    # Of the 3rd one is missing, and its order has the 4th read from 102 to 102: a break before the 5th. Another
    # order has none in the period. But that the run is unknown does not change, so the break is still named.
    statements: dict[str, list[Row]] = {
        "a": [(3, -1, 102)],
        "b": [(3, 1, 104)],
        "c": [(4, -2, 102), (4, 2, 104)],
        "d": [(5, 2, 106), (5, -1, 105)],
    }
    later = (date(2026, 7, 4), date(2026, 7, 5))
    assert named(statements, later) == (False, [("balances_do_not_run_on", "c:2 d:2", (102, 104))])
    # Here a line of the period is in doubt as well, which says why. The one break, from 115 to 100, is beside that
    # line, so it is not named; and no break of another order is named in its place.
    doubt: dict[str, list[Row]] = {
        "s": [(1, -5, 115)],
        "t": [(1, -10, 90)],
        "u": [(1, 10, 100), (1, -10, 90), (2, 10, 100)],
    }
    first = (date(2026, 7, 1), date(2026, 7, 1))
    assert named(doubt, first) == (False, [("repeat_not_settled", "t:2 u:3", None)])


def test_a_doubt_beside_another_order_of_a_day_names_no_break() -> None:
    # As FEES: the 7th begins at 78 or at 100. The 4th, in the order that goes on from the 3rd, ends at 73, and
    # the 5 of the 5th leads to 78.
    statements: dict[str, list[Row]] = {
        "a": [(3, 1, 110)],
        **{"s": [(4, 10, 70)], "t": [(4, -13, 97)], "b": [(4, 3, None)]},
        "m": [(5, 5, None)],
        **{"fees": [(7, -22, 78), (7, 22, 100)], "fee": [(7, -22, 78)]},
    }
    assert named(statements, (date(2026, 7, 5), date(2026, 7, 6))) == (True, [])


def test_random_accounts_name_the_gap_where_a_statement_is_missing() -> None:
    """Five days of one to three statements, each of one to three lines, and one of them is missing. Its place is the
    only one named, also where the day has two others."""
    rng = random.Random(1231)  # noqa: S311 - test data, not a secret
    others = []
    for _ in range(600):
        parts = []
        balance = 1_000_000
        for day in range(6, 11):
            for _ in range(rng.randint(1, 3)):
                rows: list[Row] = []
                for _ in range(rng.randint(1, 3)):
                    amount = rng.randint(-99_999, 99_999)
                    balance += amount
                    rows.append((day, amount, balance))
                parts.append(rows)
        at = rng.randrange(1, len(parts) - 1)
        gap = parts.pop(at)
        r = run(**{f"s{i}": part for i, part in rng.sample(list(enumerate(parts)), len(parts))})
        assert (r.usable, found(r)) == (
            False,
            {"balances_do_not_run_on": f"s{at - 1}:{len(parts[at - 1]) + 1} s{at}:2"},
        ), parts
        others.append(sum(part[0][0] == gap[0][0] for part in parts))
    assert others.count(2) > 200


def fewest_breaks(parts: list[list[Row]]) -> int:
    """The fewest breaks that the lines have in any order of the statements of each day, each read as it is listed.
    One of several days stands where its dates have it."""
    days = groupby(sorted(parts, key=lambda p: (p[0][0], p[-1][0])), key=lambda p: (p[0][0], p[-1][0]))
    choices = [list(permutations(same)) if first == last else [tuple(same)] for (first, last), same in days]
    counts = []
    for order in product(*choices):
        rows = sorted((row for group in order for part in group for row in part), key=lambda row: row[0])
        counts.append(sum(a[2] != (b[2] or 0) - b[1] for a, b in pairwise(rows)))
    return min(counts)


def test_random_accounts_name_as_few_breaks_as_any_order_has() -> None:
    """Several statements are missing, balances come back, and some statements go on over several days or leave out
    days between."""
    rng = random.Random(1110)  # noqa: S311 - test data, not a secret
    checked = gaps = 0
    for _ in range(2500):
        rows: list[Row] = []
        for day in sorted(rng.choice((1, 2, 3)) for _ in range(rng.randint(5, 9))):
            amount = rng.choice((5, -3, 8, -2, 10, -7))  # no two are a payment and its reversal
            rows.append((day, amount, (rows[-1][2] or 0 if rows else 100) + amount))
        edges = [0, *sorted(rng.sample(range(1, len(rows)), rng.randint(3, 4))), len(rows)]
        parts = [rows[a:b] for a, b in pairwise(edges)]
        for _ in range(rng.randint(1, 2)):
            del parts[rng.randrange(len(parts))]
        if rng.random() < 0.3 and parts[0][-1][0] < parts[-1][0][0]:
            parts[0] += parts.pop()
        long = [(part[0][0], part[-1][0]) for part in parts if part[0][0] < part[-1][0]]
        r = run(**{f"s{i}": part for i, part in enumerate(parts)})
        if (
            len(r.lines) < sum(map(len, parts))
            or "repeat_not_settled" in found(r)
            or len(set(long)) < len(long)
        ):
            continue  # two of them may be one, or go over the same days
        checked += 1
        breaks = [f for f in r.findings if f.name == "balances_do_not_run_on"]
        assert len(breaks) == fewest_breaks(parts), parts
        gaps += len(breaks)
    assert checked > 2000 and gaps > 1200


def crossing(files: int) -> dict[str, list[Row]]:
    """Three days of so many statements. None goes on from another of its day, but each from one of the day before,
    so that each of a day may be the first of it and each the last."""
    return {
        f"{name}{i}": [(day, 7 + i, (999 + day) * i + 7 * day)]
        for day, name in enumerate("abc", 1)
        for i in range(files)
    }


def test_the_search_for_other_orders_has_a_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    looked_at = 0
    fit = statement_run._fit

    def counted(option: statement_run._Option, before: Decimal, after: Decimal) -> statement_run._Option:
        nonlocal looked_at
        looked_at += len(option.order)
        return fit(option, before, after)

    monkeypatch.setattr(statement_run, "_fit", counted)
    # One missing on each of 28 days of 70 statements: every statement is looked at a few times.
    rng = random.Random(1111)  # noqa: S311 - test data, not a secret
    lines = [
        (1 + i // 70, rng.randint(-99_999, 99_999), f"{'x' if i % 70 == 35 else 's'}{i}") for i in range(1960)
    ]
    r = run(**missing(0, *lines))
    assert (r.usable, len(r.findings)) == (False, 28)
    assert 1900 < looked_at < 6 * 1960
    # The same for a day that comes back to where it began, though it may begin at each of its balances.
    amounts = [rng.randint(-99_999, 99_999) for _ in range(300)]
    circle = [(12, amount, f"c{i}") for i, amount in enumerate([*amounts, -sum(amounts)])]
    looked_at = 0
    assert found(run(**ELEVENTH, **cut_up(1040, *circle))) == {"balances_do_not_run_on": "s:2 t:2"}
    assert 300 < looked_at < 6 * 301
    # 40 balances lead from each day to the next. Past the limit the breaks are named as they stand.
    statements = crossing(40)
    looked_at = 0
    free = run(**statements)
    assert looked_at > 60_000
    looked_at, limit = 0, 320_000
    monkeypatch.setattr(statement_run, "MAX_STEPS", limit)
    r = run(**statements)
    assert 0 < looked_at <= limit / statement_run.FEW
    assert (r.usable, refs(r.lines), r.steps_left) == (free.usable, refs(free.lines), limit)
    assert (len(r.findings), len(free.findings)) == (119, 117)


def test_a_run_made_again_does_not_look_for_other_orders(monkeypatch: pytest.MonkeyPatch) -> None:
    # Of these only the lines are asked, and there may be many (app/reconcile/settled_by.py).
    statements = [statement(name, rows) for name, rows in ELEVENTH.items()]
    first = build_run(statements, *JULY)
    monkeypatch.setattr(statement_run, "_fewest", lambda *args: pytest.fail("looked for other orders"))
    again = build_run(statements, *JULY, steps=first.steps_left)
    assert (again.usable, again.lines) == (first.usable, first.lines)
