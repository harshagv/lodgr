"""Which statements without a line in the period a bank result rests on (ISS-0112). Rows as in test_balance_rows.py."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from itertools import permutations
from typing import Any

import pytest

from app.reconcile import balance_rows, settled_by, statement_run
from app.reconcile.statement_run import StatementRun
from unit.test_balance_rows import JULY, Row, ends, run

# 2 July, 500 in and out again: from 1,000 as listed, from 1,500 read from the bottom.
JULY_ONLY: list[Row] = [(2, 500, 1500), (2, -500, 1000)]
JUNE: list[Row] = [(0, 10, 1500)]


@pytest.mark.parametrize(
    ("files", "balances", "used"),
    [
        ({"may": [(-30, 5, 1490)], "june": JUNE, "july": JULY_ONLY}, (1500, 1500), ("june",)),
        # 30 June comes back to its balance too: 29 June settles it, and July without it.
        ({"29": [(-1, 10, 1500)], "30": [(0, 500, 1500), (0, -500, 1000)], "july": JULY_ONLY}, (1500, 1500), ("29",)),
        # The movement of 30 June has to be there for 29 June to say anything of July.
        ({"29": [(-1, 10, 1500)], "30": [(0, 70, None)], "july": [(2, 70, 1640), (2, -70, 1570)]}, (1570, 1570), ("29", "30")),
        ({"june": JUNE, "july": JULY_ONLY, "august": [(34, 20, 1520)]}, (1500, 1500), ("june",)),
        ({"june": [(0, 10, 1000)], "july": [(2, 500, 1500), (2, -200, 1300)]}, (1000, 1300), ()),
        # It only checks the lines of July, which state no balance.
        ({"june": JUNE, "july": [(2, 500, None)], "august": [(34, 20, 2020)]}, (None, None), ()),
        # A copy with its opening row says which way 30 June runs; the other copy does not.
        (
            {"plain": JULY_ONLY, "rows": [(0, None, 1500), (0, 500, 1500), (0, -500, 1000)], "copy": [(0, 500, 1500), (0, -500, 1000)]},
            (1500, 1500),
            ("rows",),
        ),
        # The run stands without all others. But without that of 7 July there is a gap, and it may as well lie between 8 and 9 July.
        (
            {
                "6": [(6, -75, 1000), (6, 75, 1075), (3, None, 1000)],
                "7": [(7, -500, 500)],
                "8": [(8, -500, 500), (8, 500, 1000)],
                "9": [(9, -200, 300), (9, 200, 500)],
            },
            (500, 500),
            ("7",),
        ),
    ],
    ids=["alone", "by-way-of-a-day", "both", "either", "runs-on", "only-checks", "a-copy", "a-gap"],
)  # fmt: skip
def test_the_statements_that_a_balance_rests_on(
    files: dict[str, list[Row]], balances: tuple[int | None, int | None], used: tuple[str, ...]
) -> None:
    period = (date(2026, 7, 8), date(2026, 7, 9)) if "8" in files else JULY
    for order in permutations(files):
        r = run(period, **{name: files[name] for name in order})
        assert (r.usable, ends(r)) == (True, balances), order
        assert sorted(r.rests_on) == sorted(used), order


def test_an_unknown_run_rests_on_nothing() -> None:
    r = run(june=JUNE, july=[(2, 500, 1500), (2, -500, 1000), (3, 1, 7)])
    assert (r.usable, r.rests_on) == (False, ())


def daily(days: int, in_and_out: int) -> dict[str, list[Row]]:
    """A statement for each day up to 31 July; the balance comes back on each of the last ones."""
    files: dict[str, list[Row]] = {}
    balance = 1000
    for n in range(days):
        day, amount = 31 - days + 1 + n, 1 + n
        if days - n <= in_and_out:
            files[f"d{day}"] = [(day, 500, balance + 500), (day, -500, balance)]
        else:
            balance += amount
            files[f"d{day}"] = [(day, amount, balance)]
    return files


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int | None, int]]:
    """For each run that is made: its statements, the steps it may take (None: MAX_STEPS), and what it left."""
    calls: list[tuple[int, int | None, int]] = []
    build = balance_rows.build_run

    def counted(statements: Sequence[Any], *args: Any) -> StatementRun:
        r = build(statements, *args)
        calls.append((len(statements), args[3], r.steps_left))
        return r

    monkeypatch.setattr(balance_rows, "build_run", counted)
    return calls


def test_three_years_of_daily_statements_cost_one_more_small_run(
    made: list[tuple[int, int | None, int]],
) -> None:
    r = run(**daily(1096, 0))
    assert (r.usable, r.rests_on) == (True, ())
    assert [statements for statements, _, _ in made] == [1096, 31]


def test_what_a_balance_rests_on_is_found_among_three_years_of_daily_statements(
    made: list[tuple[int, int | None, int]],
) -> None:
    files = daily(1096, 41)
    r = run(**files)
    before = 31 - 41
    assert r.rests_on == (f"d{before}",)
    # Not one run for each statement, nor of all of them.
    assert len(made) < 100 and max(statements for statements, _, _ in made[1:]) < 200


@pytest.mark.parametrize("limit", [0, 3000, 30000])
def test_when_the_work_is_used_up_too_many_are_named_never_too_few(
    limit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settled_by, "MAX_WORK", limit)
    files = daily(60, 36)
    r = run(**files)
    assert f"d{31 - 36}" in r.rests_on
    outside = {name for name, rows in files.items() if rows[0][0] < 1}
    assert set(r.rests_on) <= outside
    assert limit or set(r.rests_on) == outside


def test_all_runs_together_take_no_more_than_the_steps_of_one(
    made: list[tuple[int, int | None, int]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fee(day: int, count: int) -> list[Row]:
        return [(day, -5, None)] * count

    monkeypatch.setattr(statement_run, "MAX_STEPS", 20_000)
    # Every run has to look at how these two overlap.
    files = {"june": JUNE, "july": [*JULY_ONLY, *fee(3, 30)], "more": [*fee(3, 30), (4, -1, 849)]}
    assert run(**files).usable
    assert made[0][1] is None and 0 < made[0][2] < 20_000
    assert [steps for _, steps, _ in made[1:]] == [left for _, _, left in made[:-1]]
    assert len({left for _, _, left in made}) == len(made)


def test_of_several_that_would_do_the_nearest_is_named() -> None:
    files: dict[str, list[Row]] = {"14": [(-16, 5, 1500)], "21": [(-9, 5, 1500)], "28": [(-2, 5, 1500)]}
    assert run(july=JULY_ONLY, **files).rests_on == ("28",)
    # Of two equal files it is the first uploaded.
    assert run(again=files["28"], july=JULY_ONLY, **files).rests_on == ("again",)
