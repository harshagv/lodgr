"""One run of bank statement lines (ISS-0056): direction, overlaps, order within a day, checks.

A line is written ``(day of July 2026, amount, balance or None)``; days below 1 are in June. ``a:2`` is
the first line of statement ``a`` (the header is line 1).
"""

from __future__ import annotations

import random
import time
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise, permutations

import pytest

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
        # b is laid over the second of a's two equal lines; a's own two stay two.
        ([(2, 5, None), (2, 5, None), (2, 1, 116)], [(2, 5, None), (2, 1, 116)], "a:2 a:3 a:4", "b:2 b:3"),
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
    # b gives a's last line its 118. Then c is a's end cell by cell, blank included; read the other way
    # round it would share only that line and add a second 5.
    a, b = [W, (2, 7, 112), (2, 5, None), (2, 1, None)], [(2, 7, 112), (2, 5, None), (2, 1, 118)]
    r = run(a=a, b=b, c=[(2, 5, None), (2, 1, 118)])
    assert (r.usable, [s.amount for s in r.lines], ends(r)) == (True, [5, 7, 5, 1], (100, 118))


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
    ],
    ids=["blank", "alternate", "up-and-down", "not-running-on"],
)
def test_blank_copies_do_not_go_quadratic(a: list[Row], b: list[Row]) -> None:
    started = time.perf_counter()
    run(a=a, b=b)
    assert time.perf_counter() - started < 12


def test_many_statements_of_one_day_stay_cheap() -> None:
    # Many ways to put one between two others: the search for one gives up at a limit.
    rng = random.Random(3)  # noqa: S311 - test data, not a secret
    amounts = [rng.choice((5, -5, 7)) for _ in range(400)]
    rows: list[Row] = [(1, a, sum(amounts[: i + 1])) for i, a in enumerate(amounts)]
    starts = [rng.randrange(380) for _ in range(40)]
    started = time.perf_counter()
    run(**{f"s{i}": blank(rows[k : k + 20], *range(19)) for i, k in enumerate(starts)})
    assert time.perf_counter() - started < 12
