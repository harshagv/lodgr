"""What a firm is told of its bank statements, done to its end (ISS-0103: app/reconcile/statement_findings.py, and README).

A firm does what the first finding of its run says, runs it again and reads on, until there is nothing left to do. The
accounts are random, of both countries, and cut into statements anywhere; one statement may be missing, lack a line or be of
another account. In the end every run is ok, and where a statement for the whole period was uploaded, it has the lines of the
bank, which only this file knows. No text tells a firm to do anything that is not followed here. Whoever changes an advice
changes it here too.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from itertools import pairwise

import pytest
from test_reconcile_ledger_vs_feed import findings_in_the_readme
from test_sales_register_advice import says_only

from app.reconcile.balance_rows import run_of
from app.reconcile.ledger_vs_feed_sources import StatementLine
from app.reconcile.statement_findings import fix_for, india_fix
from app.reconcile.statement_run import (
    BREAK,
    EMPTY,
    ORDER,
    PLACED,
    REPEATED,
    UNCHECKED,
    UNSETTLED,
    Finding,
    StatementRun,
)

type Row = tuple[int, int, int | None]  # the day of July, the amount, and the balance if the statement has it
type Files = dict[str, list[Row]]
type Step = Callable[[Firm, Finding], Files | None]  # what is uploaded then; None where it does not apply


@dataclass
class Firm:
    bank: list[Row]  # every line of the account
    files: Files
    india: bool = False
    period: tuple[int, int] = (2, 4)
    other_account: str = ""  # the file that is of another account
    incomplete: str = ""  # the file that lacks a line, and what it should be
    complete: list[Row] = field(default_factory=list)
    repeats: frozenset[str] = frozenset()  # the files that are a part of another one

    def run(self) -> StatementRun:
        july = date(2026, 7, 1).replace
        statements = [
            [
                StatementLine(name, n, july(day=day), Decimal(amount), None if b is None else Decimal(b))
                for n, (day, amount, b) in enumerate(rows, 2)
            ]
            for name, rows in self.files.items()
        ]
        return run_of(statements, july(day=self.period[0]), july(day=self.period[1]))

    def text(self, finding: Finding) -> str:
        return (india_fix if self.india else fix_for)(finding)

    def without(self, names: set[str]) -> Files:
        return {name: rows for name, rows in self.files.items() if name not in names}


# -- What it does -----------------------------------------------------------------------------------------

WHOLE = "for the whole period"  # the name of that file


def for_the_whole_period(bank: list[Row], period: tuple[int, int]) -> list[Row]:
    """Whole days, from the last one with a line before the period to the first one with a line after it."""
    first = max((day for day, _, _ in bank if day < period[0]), default=period[0])
    last = min((day for day, _, _ in bank if day > period[1]), default=period[1])
    return [row for row in bank if first <= row[0] <= last]


def all_on(rows: list[Row], other: list[Row]) -> bool:
    """Whether every line of a file is on the other one too, each once."""
    left = list(other)
    for day, amount, balance in sorted(rows, key=lambda row: row[2] is None):
        found = next((x for x in left if x[:2] == (day, amount) and balance in (None, x[2])), None)
        if found is None:
            return False
        left.remove(found)
    return True


def wrong_here(firm: Firm, finding: Finding) -> set[str]:
    """Of the two statements and those with a line between, the one that is incomplete or of another account."""
    first, last = (line.date.day for line in finding.lines)
    here = {name for name, rows in firm.files.items() if any(first <= day <= last for day, _, _ in rows)}
    return here & {firm.other_account, firm.incomplete}


def upload_what_is_missing_here(firm: Firm, finding: Finding) -> Files | None:
    first, last = (line.date.day for line in finding.lines)
    here = [row for row in firm.bank if first <= row[0] <= last]
    return None if wrong_here(firm, finding) else {**firm.files, "for these days": here}


def replace_the_wrong_one_here(firm: Firm, finding: Finding) -> Files | None:
    wrong = wrong_here(firm, finding)
    again = {"complete": firm.complete} if firm.incomplete in wrong else {}
    return firm.without(wrong) | again if wrong else None


def upload_it_again(firm: Firm, finding: Finding) -> Files | None:
    incomplete = finding.lines[0].document_id == firm.incomplete
    return {**firm.files, "complete": firm.complete} if incomplete else None


def withdraw_the_incomplete_one(firm: Firm, finding: Finding) -> Files | None:
    incomplete = finding.lines[0].document_id == firm.incomplete
    return firm.without({firm.incomplete}) if incomplete else None


def withdraw_the_other_account(firm: Firm, finding: Finding) -> Files | None:
    wrong = {firm.other_account} & set(firm.files)
    return firm.without(wrong) if wrong else None


def withdraw_a_repeat_or_another_account(firm: Firm, finding: Finding) -> Files | None:
    wrong = {firm.other_account} & set(firm.files)
    wrong |= {line.document_id for line in finding.lines} & firm.repeats
    return firm.without(wrong) if wrong else None


def compare_with_the_bank(firm: Firm, finding: Finding) -> Files | None:
    """Lines that are right stay as they are, and so does the finding."""
    wrong = {line.document_id for line in finding.lines} & {firm.other_account}
    return firm.without(wrong) if wrong else None


def upload_the_period(firm: Firm, finding: Finding) -> Files | None:
    first, last = firm.period
    return {**firm.files, "of the period": [row for row in firm.bank if first <= row[0] <= last]}


def upload_the_whole_period(firm: Firm, finding: Finding) -> Files | None:
    return {**firm.files, WHOLE: for_the_whole_period(firm.bank, firm.period)}


def withdraw_those_without_balances(firm: Firm, finding: Finding) -> Files | None:
    blank = {name for name, rows in firm.files.items() if all(balance is None for _, _, balance in rows)}
    return firm.without({name for name in blank if all_on(firm.files[name], firm.files[WHOLE])})


def withdraw_all_that_are_on_it(firm: Firm, finding: Finding) -> Files | None:
    others = [name for name in firm.files if name != WHOLE]
    return firm.without({name for name in others if all_on(firm.files[name], firm.files[WHOLE])})


def take_it_from_the_bank(firm: Firm, finding: Finding) -> Files | None:
    """Where a statement of all lines does not settle it either: they are of one day and run on both ways."""
    alone = replace(firm, files={WHOLE: firm.files[WHOLE]}).run()
    return firm.files if [f.name for f in alone.findings] == [ORDER] else None


# -- What the texts say ---------------------------------------------------------------------------------

WHOLE_DAYS = (
    "that holds whole days, for the whole period, with a day before it and a day after it (days with lines)"
)
SHORTER = "; a shorter one, from a line of an earlier day than these to one of a later day, is mostly enough, but can make the run unknown"
SHORTER_FOR_A_REPEAT = (
    "; a shorter one is mostly enough if it starts with a line of an earlier day and goes on past these lines to one of a "
    "later day."
)
IN_ONE_FILE = "a break in one file"
WAYS: dict[str, tuple[tuple[str, Step], ...]] = {
    BREAK: (
        (
            "Check whether a statement between these two lines is missing, and upload it.",
            upload_what_is_missing_here,
        ),
        (
            "Or one of the two statements, or another one with a line between them, lacks lines (upload it again with all its "
            "lines) or is of another bank account: a partner or manager can withdraw the incomplete one, or the one that does "
            "not belong here, with a reason.",
            replace_the_wrong_one_here,
        ),
        (
            "If the balances still do not run on, the cause is elsewhere: upload a statement with all its balances "
            f"{WHOLE_DAYS}",
            upload_the_whole_period,
        ),
        (", and withdraw each other statement whose lines are all on it.", withdraw_all_that_are_on_it),
    ),
    IN_ONE_FILE: (
        (
            "Mostly lines between them are missing from the file: export the statement again with all its lines and upload it.",
            upload_it_again,
        ),
        (
            "The incomplete file stays in the way until a partner or manager withdraws it, with a reason.",
            withdraw_the_incomplete_one,
        ),
        (
            "Or another statement that has a line between these rows is of another bank account, or this file is: withdraw the "
            "one that does not belong here.",
            withdraw_the_other_account,
        ),
    ),
    UNSETTLED: (
        (
            f"Upload a statement that shows the balance after each line. Best is one {WHOLE_DAYS}",
            upload_the_whole_period,
        ),
        (
            "Or a partner or manager can withdraw a statement, with a reason: one that is a repeat or of another account "
            "(check with the client)",
            withdraw_a_repeat_or_another_account,
        ),
        (
            ", or each one without balances, once a statement with balances has all its lines.",
            withdraw_those_without_balances,
        ),
        (
            "If it is still unknown then, withdraw each other statement too whose lines are all on the one with balances.",
            withdraw_all_that_are_on_it,
        ),
    ),
    EMPTY: (("Upload the statement for the period", upload_the_period),),
    UNCHECKED: (
        (
            f"upload a statement that shows the balance after each line. Best is one {WHOLE_DAYS}",
            upload_the_whole_period,
        ),
        (
            "then a partner or manager also has to withdraw each statement without balances whose lines are all on it, with a "
            "reason.",
            withdraw_those_without_balances,
        ),
        (
            "If the run is still unknown then, withdraw each other statement too whose lines are all on it.",
            withdraw_all_that_are_on_it,
        ),
        ("Compare them with the bank's own record", compare_with_the_bank),
    ),
    ORDER: (
        (
            f"upload a statement that shows the balance after each line. Best is one {WHOLE_DAYS}",
            upload_the_whole_period,
        ),
        ("Take the opening or closing balance from the bank", take_it_from_the_bank),
    ),
    PLACED: (
        (
            "Upload one statement that shows the balance after each line for the whole period, with a day before it and a day "
            "after it.",
            upload_the_whole_period,
        ),
    ),
    REPEATED: (),
}
WAYS_IN_INDIA = WAYS | {
    UNSETTLED: (
        (
            f"Upload one statement that has all lines of these days. Best is one {WHOLE_DAYS}",
            upload_the_whole_period,
        ),
        WAYS[UNSETTLED][1],
        (
            "If it is still unknown then, withdraw each other statement too whose lines are all on the one you uploaded.",
            withdraw_all_that_are_on_it,
        ),
    ),
    ORDER: (
        (
            f"upload one statement that has all lines of that day. Best is one {WHOLE_DAYS}",
            upload_the_whole_period,
        ),
        WAYS[ORDER][1],
    ),
}


def kind(finding: Finding) -> str:
    one_file = finding.name == BREAK and len({line.document_id for line in finding.lines}) == 1
    return IN_ONE_FILE if one_file else finding.name


def follow(firm: Firm) -> Iterator[tuple[str, str, bool]]:
    """Each step that the firm takes: the finding, what it does, and whether that settles the finding."""
    for _ in range(10):
        run = firm.run()
        told = next((f for f in run.findings if f.name != REPEATED), None)
        if told is None:
            return
        for words, step in (WAYS_IN_INDIA if firm.india else WAYS)[kind(told)]:
            files = step(firm, told)
            if files is None:
                continue
            assert words in firm.text(told), (words, firm.text(told))
            firm.files, now = files, replace(firm, files=files).run()
            settled = told.name not in {f.name for f in now.findings}
            if told.name != BREAK:  # of a break the advice goes on only if the balances still do not run on
                settled &= now.usable or not run.usable
            yield kind(told), step.__name__, settled
            if settled:
                break
            if step is take_it_from_the_bank and now.usable:
                return
    raise AssertionError(firm)


# -- Firms ------------------------------------------------------------------------------------------------

AMOUNTS = (
    (5, -5),
    (10, 10, -20),
    (20, -20, -50, -5),
    (1, 2, 3, -4, 7, 11, -13),
    (*range(-99, 0), *range(1, 99)),
)
DAYS = (range(7), range(2, 7), range(5), range(2, 5), (3,))  # with lines before and after the period, or not


def statement(rng: random.Random, rows: list[Row], blank: float) -> list[Row]:
    """Oldest or newest first, and some without balances."""
    if rng.random() < blank:
        rows = [(day, amount, None) for day, amount, _ in rows]
    return rows[:: rng.choice((1, -1))]


def account(
    rng: random.Random,
    amounts: tuple[int, ...],
    days: range | tuple[int, ...],
    lines: int,
    balance: int = 100,
) -> list[Row]:
    rows: list[Row] = []
    for day in sorted(rng.choice(days) + 1 for _ in range(lines)):
        amount = rng.choice(amounts)
        balance += amount
        rows.append((day, amount, balance))
    return rows


def firm_of(rng: random.Random, india: bool) -> Firm:
    amounts, days = rng.choice(AMOUNTS), rng.choice(DAYS)
    wrong = rng.choice(("nothing", "one is missing", "one lacks a line", "one is of another account"))
    # Only balances show that a statement lacks a line: others without them can hide it, or nobody can tell which it is.
    blank = 0 if india or wrong == "one lacks a line" else 0.4
    bank = account(rng, amounts, days, rng.randint(3, 10))
    while not any(3 <= day <= 5 for day, _, _ in bank):  # no upload shows that an account had no movement
        bank = account(rng, amounts, days, rng.randint(3, 10))
    edges = sorted({0, len(bank), *(rng.randrange(1, len(bank)) for _ in range(rng.randint(1, 5)))})
    cuts = [(max(0, a - rng.choice((0, 0, 1, 2))), b) for a, b in pairwise(edges)]
    files = {f"{a}-{b}": statement(rng, bank[a:b], blank) for a, b in cuts}
    firm = Firm(bank, files, india, period=(3, 5))
    long = [name for name, rows in files.items() if len(rows) > 2]
    if wrong == "one is missing" and len(files) > 1:
        del files[rng.choice(list(files))]
    elif wrong == "one lacks a line" and long:
        name = rng.choice(long)
        firm.incomplete, firm.complete, n = name, files[name], rng.randrange(1, len(files[name]) - 1)
        files[name] = [*files[name][:n], *files[name][n + 1 :]]
    elif wrong == "one is of another account":
        firm.other_account = "another account"
        files["another account"] = statement(rng, account(rng, amounts, days, rng.randint(1, 4), 9000), blank)
    if rng.random() < 0.5:  # a firm that looks for a repeat to withdraw before it uploads anything
        slices = {name: tuple(map(int, name.split("-"))) for name in files if name != firm.other_account}
        firm.repeats = frozenset(
            name
            for name, (a, b) in slices.items()
            for other, (x, y) in slices.items()
            if other != name and x <= a and b <= y and all_on(files[name], files[other])
        )
    firm.files = dict(rng.sample(list(files.items()), len(files)))
    return firm


def lines(run: StatementRun) -> list[tuple[int, int]]:
    return sorted((line.date.day, int(line.amount)) for line in run.lines)


@pytest.mark.parametrize("india", [False, True], ids=["Australia", "India"])
def test_a_firm_that_does_what_it_is_told_has_a_settled_run(india: bool) -> None:
    rng = random.Random(103)  # noqa: S311 - test data, not a secret
    settled: Counter[tuple[str, str]] = Counter()
    left: Counter[tuple[str, str]] = Counter()
    whole = 0
    for _ in range(1500):
        firm = firm_of(rng, india)
        for name, step, done in follow(firm):
            (settled if done else left)[name, step] += 1
        run = firm.run()
        assert run.usable and {f.name for f in run.findings} <= {REPEATED, ORDER}, firm
        outside = any(not 3 <= day <= 5 for day, _, _ in firm.bank)
        if WHOLE in firm.files and outside and not {firm.other_account, firm.incomplete} & set(firm.files):
            assert lines(run) == sorted((day, x) for day, x, _ in firm.bank if 3 <= day <= 5), firm
            whole += 1
    assert whole > 10
    # Each of these steps is what settles it for some of them, and what is missing is mostly where the break is named.
    here = (BREAK, upload_what_is_missing_here.__name__)
    assert settled[here] > 20 * left[here]
    steps = [
        (IN_ONE_FILE, withdraw_the_incomplete_one),
        (BREAK, upload_what_is_missing_here),
        (BREAK, replace_the_wrong_one_here),
        (UNSETTLED, upload_the_whole_period),
        (UNSETTLED, withdraw_a_repeat_or_another_account),
        (UNSETTLED, withdraw_all_that_are_on_it),
        (EMPTY, upload_the_period),
    ]
    if not india:
        steps += [
            (IN_ONE_FILE, withdraw_the_other_account),
            (UNSETTLED, withdraw_those_without_balances),
            (UNCHECKED, upload_the_whole_period),
            (UNCHECKED, withdraw_those_without_balances),
            (UNCHECKED, compare_with_the_bank),
        ]
    assert all(settled[name, step.__name__] > 3 for name, step in steps), settled


# -- Firms whose way is longer, or seldom -----------------------------------------------------------------

# A payment of 4 July is reversed on that day, and two files have no balance.
REVERSED: list[Row] = [(1, -50, 2818), (2, -5, 2813), (4, -50, 2763), (4, -20, 2743), (4, 20, 2763)]
# The 20 of 2 July is on no file. Read the other way round, 3 July runs on from 1 July, but then not to 4 July.
ROUND: list[Row] = [(1, -20, 80), (2, 20, 100), (3, -20, 80), (3, 20, 100), (4, -50, 50)]
APART: list[Row] = [(1, -5, 95), (3, -7, 88), (4, 3, 91), (6, 2, 93), (8, -5, 88)]
# The first statement ends as the third begins, so these are taken for one, and the second has no place then.
BACK_AND_FORTH: list[Row] = [
    *((3, -5, 95), (3, -5, 90), (3, -5, 85), (3, -5, 80), (3, 5, 85)),
    *((3, -5, 80), (3, 5, 85), (3, 5, 90), (3, 5, 95)),
]
JULY = (1, 31)
EXAMPLES: dict[str, tuple[Firm, str, list[tuple[Step, bool]]]] = {
    "also a statement with balances has to go": (  # the example of ISS-0103
        Firm(REVERSED, {"a": [(2, -5, None)], "b": [(4, -50, None)], "c": REVERSED[3:4]}, period=JULY),
        UNCHECKED,
        [
            (upload_the_whole_period, False),
            (withdraw_those_without_balances, False),
            (withdraw_all_that_are_on_it, True),
        ],
    ),
    "the gap is on other days": (
        Firm(ROUND, {"a": ROUND[:1], "b": ROUND[2:4], "c": ROUND[4:]}),
        BREAK,
        [(upload_what_is_missing_here, False), (upload_the_whole_period, True)],
    ),
    "nothing is missing": (
        Firm(BACK_AND_FORTH, {"a": BACK_AND_FORTH[:5], "b": BACK_AND_FORTH[3:7], "c": BACK_AND_FORTH[5:]}),
        BREAK,
        [
            (upload_what_is_missing_here, False),
            (upload_the_whole_period, False),
            (withdraw_all_that_are_on_it, True),
        ],
    ),
    "a statement between the two is of another account": (
        Firm(
            [(1, -5, 95), (8, -5, 90)],
            {"a": [(1, -5, 95)], "b": [(8, -5, 90)], "other": [(3, -7, None)]},
            period=JULY,
            other_account="other",
        ),
        BREAK,
        [(replace_the_wrong_one_here, True)],
    ),
    "a statement between the two lacks a line": (
        Firm(
            APART,
            {"a": APART[:1], "m": [(3, -7, None), (6, 2, None)], "b": APART[4:]},
            period=JULY,
            incomplete="m",
            complete=[(3, -7, None), (4, 3, None), (6, 2, None)],
        ),
        BREAK,
        [(replace_the_wrong_one_here, True)],
    ),
    "a statement between two rows of a complete file": (
        Firm(
            [(1, -5, 95), (8, -5, 90)],
            {"a": [(1, -5, 95), (8, -5, 90)], "other": [(3, -7, None)]},
            period=JULY,
            other_account="other",
        ),
        IN_ONE_FILE,
        [(withdraw_the_other_account, True)],
    ),
    "a statement that fits a gap": (
        Firm(
            [(1, 5, 105), (3, 7, 112), (3, 9, 121), (3, 2, 123), (5, -3, 120)],
            {"a": [(3, 7, 112)], "b": [(3, 9, None)], "c": [(3, 2, 123)]},
        ),
        PLACED,
        [(upload_the_whole_period, True)],
    ),
    "a day that runs on both ways": (
        Firm([(1, 2, 100), (3, 5, 105), (3, -5, 100), (5, 1, 101)], {"a": [(3, 5, 105), (3, -5, 100)]}),
        ORDER,
        [(upload_the_whole_period, True)],
    ),
    "the only day of an account runs on both ways": (
        Firm([(3, 5, 105), (3, -5, 100)], {"a": [(3, 5, 105), (3, -5, 100)]}),
        ORDER,
        [(upload_the_whole_period, False), (take_it_from_the_bank, False)],
    ),
}


@pytest.mark.parametrize(("firm", "name", "way"), EXAMPLES.values(), ids=EXAMPLES)
def test_a_firm_follows_an_advice_to_its_end(firm: Firm, name: str, way: list[tuple[Step, bool]]) -> None:
    for india in (False, True):
        if india and any(row[2] is None for rows in firm.files.values() for row in rows):
            continue  # every row has a balance there
        here = replace(firm, india=india)
        assert list(follow(here)) == [(name, step.__name__, settles) for step, settles in way]
        run, (first, last) = here.run(), here.period
        assert (run.usable, lines(run)) == (
            True,
            sorted((d, x) for d, x, _ in here.bank if first <= d <= last),
        )
        said = {f.name for f in run.findings} - {REPEATED}
        assert said == ({ORDER} if way[-1][0] is take_it_from_the_bank else set())


def test_a_shorter_statement_is_mostly_enough() -> None:
    rng = random.Random(95)  # noqa: S311 - test data, not a secret
    asked: Counter[str] = Counter()
    enough: Counter[str] = Counter()
    for _ in range(3000):
        firm = firm_of(rng, india=False)
        told = next((f for f in firm.run().findings if f.name != REPEATED), None)
        if told is None or told.name not in (UNSETTLED, UNCHECKED) or firm.other_account or firm.incomplete:
            continue
        these = [line.date.day for line in told.lines]
        earlier = [n for n, (day, _, _) in enumerate(firm.bank) if day < min(these)]
        later = [n for n, (day, _, _) in enumerate(firm.bank) if day > max(these)]
        if not earlier or not later:
            continue
        firm.files = {**firm.files, "shorter": firm.bank[rng.choice(earlier) : rng.choice(later) + 1]}
        run = firm.run()
        asked[told.name] += 1
        enough[told.name] += run.usable and told.name not in {f.name for f in run.findings}
        assert (SHORTER if told.name == UNCHECKED else SHORTER_FOR_A_REPEAT) in firm.text(told)
    assert all(asked[name] > 40 and enough[name] > 0.8 * asked[name] for name in (UNSETTLED, UNCHECKED)), (
        asked,
        enough,
    )


# -- The texts --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("india", [False, True], ids=["Australia", "India"])
@pytest.mark.parametrize("name", WAYS)
def test_a_text_asks_for_nothing_that_is_not_followed_here(name: str, india: bool) -> None:
    one = StatementLine("a", 2, date(2026, 7, 1), Decimal(1), None)
    other = one if name == IN_ONE_FILE else replace(one, document_id="b")
    finding = Finding(BREAK if name == IN_ONE_FILE else name, (one, other))
    assert kind(finding) == name
    says_only(
        (india_fix if india else fix_for)(finding),
        [words for words, _ in (WAYS_IN_INDIA if india else WAYS)[name]],
    )


def test_readme_asks_for_nothing_that_is_not_followed_here() -> None:
    asks = {
        BREAK: [
            "Mostly a statement is missing there: upload it.",
            "Or one of the two statements, or (Australia) one without balances that has a line between them, is of another "
            "account: withdraw it.",
            "Or one lacks lines, as mostly where both lines are in one file: upload a complete one, then withdraw the "
            "incomplete one.",
            "If the balances still do not run on, the cause is elsewhere: upload one statement with all its balances for the "
            "whole period, a day before it and a day after it (days with lines), and withdraw each other one whose lines are "
            "all on it.",
        ],
        UNSETTLED: [
            "Or withdraw the statement that is a repeat or of another account, or (Australia) each one without balances once "
            "a statement with balances has all its lines.",
            "If the run is still `unknown` then, withdraw each other one too whose lines are all on that statement.",
        ],
    }
    for name, text in findings_in_the_readme().items():
        says_only(text, asks.get(name, []))
