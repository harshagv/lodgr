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
        ([W, X], [(2, 10, None), (3, 1, 116)], "a:3 b:2"),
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
