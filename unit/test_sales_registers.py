"""Several sales registers put together (ISS-0105; app/returns/sales_registers.py).

The contract and its golden figures are in tests/scenarios/in/test_sales_registers_in.py; these pin its edges, and what
it means for more than two registers. Most registers here are written as a string of documents: ``"a b"`` has a and b,
``"a2"`` is a for another amount, ``"a a"`` books a twice. Every letter has an amount of its own. ``a`` to ``m`` are
invoices to a registered customer, so one of them in common proves one register; ``n`` to ``z`` are bills to consumers,
all of one day, which prove nothing.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import chain, combinations, permutations, product
from typing import Any

import pytest
from test_withdrawals import Firm, _flag, firm  # noqa: F401 - ``firm`` is a fixture

from app.reconcile.gstr2b_documents import Amounts
from app.returns import drafting, gstr3b, sales_registers
from app.returns.content import Note
from app.returns.sales_register import SalesLine, read_sales_register
from app.returns.sales_registers import (
    FIX,
    MOST_REGISTERS,
    NOTES,
    CombinedRegisters,
    combine,
    prove_one_register,
    register_findings,
    remark,
)

A, B = "29ZZZCS1001A1ZG", "27ZZZCM2002B1ZL"
HEADER = (
    "Customer GSTIN,Customer Name,Document Type,Document Number,Document Date,Place of Supply,"
    "Supply Type,Taxable Value,IGST,CGST,SGST,Cess,Total\n"
)


def sale(number: str, taxable: str = "1000.00", day: int = 5, customer: str = A, **more: Any) -> SalesLine:
    line = SalesLine(
        document_type="Invoice",
        supply_type="Taxable",
        date=date(2026, 9, day),
        amounts=Amounts(Decimal(taxable), *(Decimal(tax) for tax in ("0.00", "90.00", "90.00", "0.00"))),
        document_id="r0",
        locator="line:2",
        number=number,
        customer=customer,
        place_of_supply="29",
    )
    return replace(line, **more)


def bill(number: str, taxable: str = "1000.00", day: int = 5, **more: Any) -> SalesLine:
    """To a consumer."""
    return sale(number, taxable, day, "", **more)


SEPTEMBER, QUARTER = (date(2026, 9, 1), date(2026, 9, 30)), (date(2026, 7, 1), date(2026, 9, 30))


def of(*registers: Iterable[SalesLine], period: tuple[date, date] = SEPTEMBER) -> CombinedRegisters:
    """These registers put together, their lines numbered."""
    return combine(
        [
            [replace(x, document_id=f"r{i}", locator=f"line:{n}") for n, x in enumerate(lines, start=2)]
            for i, lines in enumerate(registers)
        ],
        period,
    )


FAR = [bill(f"far{n}", f"{n}1.11", 20 + n) for n in range(1, 8)]  # so that no other sign is met by chance


def written(documents: str) -> list[SalesLine]:
    out = []
    for doc in documents.split():
        name, amount = doc[0], 100 * 2 ** (ord(doc[0].lower()) - ord("a")) + int(doc[1:] or 0)
        out.append((sale if name.lower() <= "m" else bill)(name, f"{amount}.00"))
    return out


def together(*registers: str) -> CombinedRegisters:
    return of(*map(written, registers))


def at(lines: Iterable[SalesLine]) -> list[str]:
    return [f"{x.number}@{x.document_id}:{x.locator.removeprefix('line:')}" for x in lines]


def reasons(found: CombinedRegisters) -> tuple[list[str], list[str], list[list[str]]]:
    """Doubtful and lacking lines, and the documents that differ."""
    return at(found.doubtful), at(found.lacking), [at(lines) for lines in found.differing]


# -- What a line says ------------------------------------------------------------------------------


def row(gstin: str = A, number: str = "S1", place: str = "29") -> str:
    return f"{gstin},ZZZ Buyer,Invoice,{number},05-09-2026,{place},Taxable,1000.00,0.00,90.00,90.00,0.00,1180.00\n"


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        (row(), row(gstin=f" {A.lower()} "), True),
        (row(), row(number=" s1 "), True),
        (row(place="07"), row(place=" 7 "), True),
        (row(place="7"), row(place="70"), False),
        (row(place="00"), row(place="0"), True),
        (row(place="00"), row(place=""), False),
        (row(place="07-Delhi"), row(place="7-Delhi"), False),
        (row(), row(gstin=B), False),
        (row(), row(gstin=""), False),
        (row(gstin=""), row(gstin="URP"), False),
        (row(gstin=B), row(gstin=B.lower()), True),
        (row(gstin=B), row(gstin=""), False),
        (row(gstin=B), row(gstin="URP"), False),
    ],
)
def test_two_registers_say_the_same_of_a_document(one: str, other: str, same: bool) -> None:
    """``S9`` proves that the two are one register; the first line is the one in question. It is compared word for word, also
    if B is the client's own GSTIN, which is no customer's (ISS-0123)."""
    for own in (None, B):
        files = ((HEADER + x + row(number="S9")).encode() for x in (one, other))
        found = of(*(read_sales_register(raw, "r", own) for raw in files))
        assert (found.concerned == ()) is same
        assert [lines[0].compared_number for lines in found.differing] == ([] if same else ["S1"])


def test_what_only_the_comparison_reads_never_makes_a_register_unreadable() -> None:
    long = "9" * 5000
    for text in ("", " ", "?", "=1+1", long, '"two\nlines"', "ß" * 14, "\x00"):
        (line,) = read_sales_register((HEADER + row(text, text, text)).encode(), "r")
        assert line.registered_customer is False and line.amounts.taxable_value == 1000
    (line,) = read_sales_register((HEADER + row("29ZZZCS1001A1ß")).encode(), "r")
    assert not line.registered_customer  # 14 characters, though "ß" is "SS" to some


# -- What proves that two registers are one ---------------------------------------------------------

SIX = [bill("", f"{100 * day}.00", day) for day in range(1, 7)]


@pytest.mark.parametrize(
    ("lines", "proved"),
    [
        ([sale("a")], True),
        ([sale("")], False),  # no number
        ([sale("a", customer="URP")], False),
        ([sale("a", customer=A[:-1])], False),
        ([sale("a", customer=f"{A}1")], False),
        ([sale("a", customer="CASH CUSTOMER 1")], False),  # as long as a GSTIN
        ([sale("a", customer="NOTREGISTERED00")], False),
        ([sale("a", customer="0" * 15)], False),
        ([sale("a", own_gstin=B)], True),
        ([sale("a", own_gstin=A)], False),  # the client's own, which names no customer
        ([sale("a", own_gstin=A), sale("b", customer=B, own_gstin=A)], True),
        ([replace(x, customer=A, own_gstin=A) for x in SIX], True),
        (SIX, True),
        (SIX[:5], False),
        ([*SIX[:5], bill("x", "500.00", 20)], False),  # six days, but the total of the last is there already
        ([*SIX[:5], bill("x", "300.00", 20), bill("y", "300.00", 20)], True),  # 600.00
        ([*SIX[:5], bill("x", "600.00", 5)], False),  # a bill more on a day that is there
        ([*SIX[1:], bill("x", "0.00", 20)], True),
        ([bill(f"{n}", f"{n}.00") for n in range(1, 401)], False),  # one day, however long
        # one taxable total on each of six days, though every day has another tax
        (
            [
                replace(
                    x, amounts=replace(x.amounts, taxable_value=Decimal("50.00"), cess=Decimal(x.date.day))
                )
                for x in SIX
            ],
            False,
        ),
        ([], False),
    ],
)
def test_what_proves_one_register(lines: list[SalesLine], proved: bool) -> None:
    assert prove_one_register(lines, SEPTEMBER) is proved
    if lines:
        found = of(lines, lines)
        assert (found.concerned == ()) is proved
        both = [f"{x.number}@r{i}:{n}" for i in (0, 1) for n, x in enumerate(lines, start=2)]
        assert at(found.doubtful) == ([] if proved else both)


def on_days(days: Iterable[date]) -> list[SalesLine]:
    """A bill on each of these days, each for another amount."""
    return [bill("", f"{n}00.00", date=day) for n, day in enumerate(days, start=1)]


@pytest.mark.parametrize(
    ("first", "last", "period", "enough"),
    [
        # All in one month: six, whatever the period is, and also if it is not the month of the return.
        (date(2026, 9, 1), date(2026, 9, 30), SEPTEMBER, 6),
        (date(2026, 7, 1), date(2026, 7, 31), QUARTER, 6),
        (date(2025, 12, 3), date(2025, 12, 31), SEPTEMBER, 6),
        # In more than one: the period, here of 92 days, of 90 and of 91, however few days the lines are from ...
        (date(2026, 7, 1), date(2026, 9, 30), QUARTER, 15),
        (date(2026, 7, 25), date(2026, 8, 10), QUARTER, 15),
        (date(2026, 1, 1), date(2026, 3, 31), (date(2026, 1, 1), date(2026, 3, 31)), 14),
        (date(2026, 4, 1), date(2026, 6, 30), (date(2026, 4, 1), date(2026, 6, 30)), 14),
        # ... or the time from the first day to the last, both counted, if that is longer.
        (date(2026, 7, 1), date(2026, 9, 30), SEPTEMBER, 15),
        (date(2026, 8, 31), date(2026, 9, 10), SEPTEMBER, 6),
        (date(2026, 8, 27), date(2026, 9, 30), SEPTEMBER, 6),  # 35 days are five weeks,
        (date(2026, 8, 26), date(2026, 9, 30), SEPTEMBER, 7),  # and with the 36th the sixth begins
        (date(2026, 7, 1), date(2026, 10, 6), QUARTER, 15),  # 98 days
        (date(2026, 7, 1), date(2026, 10, 7), QUARTER, 16),
        (date(2025, 9, 15), date(2026, 9, 15), SEPTEMBER, 54),  # of one name, but not one month
        # Six at least: a February has four weeks.
        (date(2026, 1, 28), date(2026, 2, 5), (date(2026, 2, 1), date(2026, 2, 28)), 6),
    ],
)
def test_how_many_days_prove_one_register(
    first: date, last: date, period: tuple[date, date], enough: int
) -> None:
    """The first and the last day, and as many of those between as it takes."""
    days = [last, *(first + timedelta(n) for n in range(enough - 1))]
    lines = on_days(days)
    assert prove_one_register(lines, period) and prove_one_register(lines[::-1], period)
    assert not prove_one_register(lines[:-1], period)
    # It is the totals that have to differ, and not the days; and none counts for more by being from another month.
    assert not prove_one_register([*lines[:-1], replace(lines[0], date=days[-1])], period)


@pytest.mark.parametrize("period", [SEPTEMBER, QUARTER], ids=["month", "quarter"])
def test_what_comes_once_a_week_never_proves_one_register(period: tuple[date, date]) -> None:
    """From any day on, for up to half a year. But with one more bill on another day it does, unless the time is shorter than
    the period: that is the least that could be asked."""
    for start in range(40):
        first = period[0] + timedelta(start - 20)
        for weeks in range(1, 27):
            days = [first + timedelta(7 * n) for n in range(weeks)]
            assert not prove_one_register(on_days(days), period), days
            if days[-1] - first >= period[1] - period[0]:
                assert prove_one_register(on_days([*days, first + timedelta(1)]), period), days


def test_the_days_in_common_are_those_that_have_to_be_enough() -> None:
    """Two registers of a quarter, with other lines too. What they have in common is from July alone, so six days prove that they
    are one; with a bill of August in common as well, seven do not. What is not in common never makes it more."""
    july = on_days(date(2026, 7, n) for n in range(1, 7))
    numbered = [replace(x, number=f"J{n}") for n, x in enumerate(july)]
    august, september = bill("X", "9.00", date=date(2026, 8, 3)), bill("Y", "8.00", date=date(2026, 9, 4))
    found = of(numbered, [*numbered, august], [august, september], period=QUARTER)
    assert reasons(found) == (["X@r1:8", "X@r2:2"], [], [])
    found = of([*numbered, august], [*numbered, august], period=QUARTER)
    assert found.concerned == (0, 1) and len(found.doubtful) == 14
    assert of(numbered, numbered, period=QUARTER).concerned == ()


def test_only_the_documents_in_common_that_are_said_the_same_prove_it() -> None:
    """Six totals of its own say nothing of a register whose one line in common is a cash line; and nor does an invoice
    that the two do not say the same of."""
    own = [bill(f"o{n}", f"{n}7.00", n) for n in range(1, 9)]
    found = of([*SIX, bill("CASH", "1.00", 30)], [*own, bill("CASH", "1.00", 30)])
    assert reasons(found)[0] == ["CASH@r0:8", "CASH@r1:10"]
    found = together("a n", "a2 n")
    assert reasons(found) == (["n@r0:3", "n@r1:3"], [], [["a@r0:2", "a@r1:2"]])


# -- Registers that fit -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("registers", "counted", "aside"),
    [
        (["a b", "c"], ["a@r0:2", "b@r0:3", "c@r1:2"], []),
        (["a n", "o"], ["a@r0:2", "n@r0:3", "o@r1:2"], []),
        (["a b", "b a"], ["a@r0:2", "b@r0:3"], ["b@r1:2", "a@r1:3"]),
        (["a n", "n a", "a n"], ["a@r0:2", "n@r0:3"], ["n@r1:2", "a@r1:3", "a@r2:2", "n@r2:3"]),
        # a branch, the month, and the other branch
        (["a", "a b", "b"], ["a@r0:2", "b@r1:3"], ["a@r1:2", "b@r2:2"]),
        # three parts and the whole; one part is there twice, the whole too
        (["a", "b", "c", "a b c", "b", "c b a"], ["a@r0:2", "b@r1:2", "c@r2:2"],
         ["a@r3:2", "b@r3:3", "c@r3:4", "b@r4:2", "c@r5:2", "b@r5:3", "a@r5:4"]),
        # two parts and the whole, and a register of its own
        (["d", "a b", "a", "b"], ["d@r0:2", "a@r1:2", "b@r1:3"], ["a@r2:2", "b@r3:2"]),
        # one register books a twice, in both of its copies: never merged
        (["a b a", "a a b"], ["a@r0:2", "b@r0:3", "a@r0:4"], ["a@r1:2", "a@r1:3", "b@r1:4"]),
        # a register of its own books one twice
        (["a a", "b"], ["a@r0:2", "a@r0:3", "b@r1:2"], []),
    ],
)  # fmt: skip
def test_registers_that_fit(registers: list[str], counted: list[str], aside: list[str]) -> None:
    found = together(*registers)
    assert (found.concerned, reasons(found)) == ((), ([], [], []))
    assert (at(found.lines), at(found.repeated), found.registers) == (counted, aside, len(registers))
    assert found.counted_once == len({x.split("@")[0] for x in aside})


# -- Registers that do not --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("registers", "concerned", "lacking"),
    [
        (["a b", "a"], (0, 1), ["b@r0:3"]),
        (["a", "a b"], (0, 1), ["b@r1:3"]),
        # three states of one month, and the third register that has b is one of them
        (["a b c", "a c", "a b"], (0, 1, 2), ["b@r0:3", "c@r0:4", "c@r1:3", "b@r2:3"]),
        # one of the two that a lacks is on a register of its own
        (["a", "a b c", "b"], (0, 1, 2), ["c@r1:4"]),
        # b was cancelled, or is new: the month and one branch do not fit, the other branch does
        (["a", "b c", "a c"], (1, 2), ["b@r1:2"]),
    ],
)
def test_a_register_that_lacks_documents_of_another(
    registers: list[str], concerned: tuple[int, ...], lacking: list[str]
) -> None:
    found = together(*registers)
    assert (found.concerned, reasons(found)) == (concerned, ([], lacking, []))
    assert (found.lines, found.repeated, found.recased) == ((), (), ())


def test_two_registers_that_each_lack_documents_of_the_other_are_no_part_and_whole() -> None:
    """By branch, a b and c d; by half-month, a c and b d. Whatever one lacks is on a third that has nothing in common with
    it. The contract has a part and the whole only, and none of these is the whole of another: no figure."""
    halves = together("a b", "c d", "a c", "b d")
    assert (halves.concerned, len(halves.lacking), halves.registers) == ((0, 1, 2, 3), 8, 4)
    assert reasons(together("a b", "b c", "c", "a")) == ([], ["a@r0:2", "c@r1:3"], [])


def test_every_reason_is_given() -> None:
    found = together("a b n", "a b2", "a n c", "o", "o", "d")
    assert found.concerned == (0, 1, 2, 3, 4)
    assert reasons(found) == (
        ["o@r3:2", "o@r4:2"],
        ["b@r0:3", "n@r0:4", "b@r1:3", "n@r2:3", "c@r2:4"],
        [["b@r0:3", "b@r1:3"]],
    )


def test_a_document_that_differs_is_cited_on_every_register() -> None:
    found = together("a", "a2", "a a", "a", "b")
    assert (found.concerned, reasons(found)) == (
        (0, 1, 2, 3),
        ([], [], [["a@r0:2", "a@r1:2", "a@r2:2", "a@r2:3", "a@r3:2"]]),
    )


# -- Numbers written differently ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("registers", "recased"),
    [
        (["A b", "a b"], [["A", "a"]]),
        (["a b", "A b"], [["a", "A"]]),
        (["a", "a", "A"], [["a", "A"]]),  # only the third writes it otherwise
        (["A a", "b"], []),  # on one register only: nothing was left out for it
        (["A a", "a A"], []),  # each of the two is on both registers as it is written
        (["A a", "A A"], [["A", "a"]]),
        (["A a2", "a A2"], [["A", "a"]]),  # A at both amounts, whichever way it is written
        (["A a2", "a2 A"], []),
        (["A B", "a b"], [["A", "a"], ["B", "b"]]),
    ],
)
def test_documents_that_are_one_only_because_case_is_ignored(
    registers: list[str], recased: list[list[str]]
) -> None:
    found = together(*registers)
    assert found.concerned == ()
    findings = {f["finding"]: f for f in register_findings(found)}
    ways = findings.get("number_written_differently", {"documents": []})["documents"]
    assert ways == [{"document_type": "invoice", "register": way} for way in recased]
    assert ("lower case" in remark(found)) == bool(recased)


# -- Every set of registers, against the contract's rule for two applied to every two -----------------


def values(documents: str) -> dict[str, Counter[str]]:
    found: dict[str, Counter[str]] = {}
    for doc in documents.split():
        found.setdefault(doc[0], Counter())[doc] += 1
    return found


def by_pairs(
    registers: Sequence[str],
) -> tuple[set[int], set[str], set[tuple[str, int]], set[tuple[str, int]]]:
    """The slow way: which registers do not fit, the documents that differ, and those lacking or in doubt, each with the
    register it is on."""
    held = [values(x) for x in registers]
    concerned: set[int] = set()
    differ: set[str] = set()
    lacking: set[tuple[str, int]] = set()
    doubtful: set[tuple[str, int]] = set()
    for i, j in combinations(range(len(held)), 2):
        shared = held[i].keys() & held[j].keys()
        same = {name for name in shared if held[i][name] == held[j][name]}
        why: list[tuple[set[tuple[str, int]], set[tuple[str, int]]]] = []
        if not shared:
            continue  # every letter has its own amount, so there is never a sign
        if not any(name <= "m" for name in same):
            why.append((doubtful, {(name, x) for name in same for x in (i, j)}))
        else:
            gaps = [(name, i, j) for name in held[i].keys() - shared]
            gaps += [(name, j, i) for name in held[j].keys() - shared]
            on_a_third = [
                any(name in third and not third.keys() & held[lacks].keys() for third in held)
                for name, _, lacks in gaps
            ]
            if not all(on_a_third):
                gaps = [gap for gap, found in zip(gaps, on_a_third, strict=True) if not found]
            elif len({has for _, has, _ in gaps}) < 2:
                gaps = []
            why.append((lacking, {(name, has) for name, has, _ in gaps}))
        differ |= shared - same
        for into, found in why:
            into |= found
        if shared - same or any(found for _, found in why):
            concerned |= {i, j}
    return concerned, differ, lacking, doubtful


def test_any_set_of_registers_is_judged_pair_by_pair() -> None:
    """Every sequence of up to four registers out of these."""
    files = ["a", "a2", "a a", "b", "c", "a b", "a2 b", "b c", "c a b", "n", "n a", "n b"]
    fitted = 0
    for registers in chain.from_iterable(product(files, repeat=n) for n in range(1, 5)):
        found = together(*registers)
        concerned, differ, lacking, doubtful = by_pairs(registers)
        assert set(found.concerned) == concerned, registers
        assert {lines[0].number for lines in found.differing} == differ, registers
        assert {(x.number, int(x.document_id[1:])) for x in found.lacking} == lacking, registers
        assert {(x.number, int(x.document_id[1:])) for x in found.doubtful} == doubtful, registers
        if not concerned:
            fitted += 1
            first = {}  # each document from the first register that has it, as often as it is there
            for i, register in enumerate(registers):
                for name, booked in values(register).items():
                    first.setdefault(name, (i, booked.total()))
            counted = Counter((x.number, int(x.document_id[1:])) for x in found.lines)
            assert counted == {(name, i): n for name, (i, n) in first.items()}, registers
            assert len(found.lines) + len(found.repeated) == sum(len(x.split()) for x in registers)
    assert fitted > 1_000


def test_without_the_registers_that_are_not_behind_it_the_table_is_the_same() -> None:
    """Every sequence of up to five registers of three branches: each alone, two together, or all. What a draft says must not
    change when registers go that it is not flagged for, so all of these go at once here; and a copy is never behind it."""
    fitted = not_counted = 0
    for n in range(1, 6):
        for registers in product(["a", "b", "c", "a b", "b c", "a c", "a b c"], repeat=n):
            found = together(*registers)
            if found.concerned:
                continue
            behind = [registers[i] for i in found.behind]
            again = together(*behind)
            assert [x.number for x in again.lines] == [x.number for x in found.lines], registers
            assert again.behind == tuple(range(len(behind))) and len(set(behind)) == len(behind), registers
            fitted += 1
            not_counted += len(behind) > len({x.document_id for x in found.lines})
    assert fitted > 500 and not_counted > 100


def test_the_part_that_makes_another_one_fit_is_behind_the_figures() -> None:
    """Two branches and the month of both. Without the one branch, the other is not known to be only a part of the month; so
    each branch counts as used, also when both of its documents were counted from the month."""
    for registers in permutations(["a", "b", "a b"]):
        month = registers.index("a b")
        used = (0, 1) if month == 2 else (0, 1, 2)  # of a month that comes last nothing is counted
        assert together(*registers).behind == together(*registers, "a b", *registers).behind == used, (
            registers
        )
    assert together("a", "a b", "a b").concerned == (0, 1, 2)
    # Of c, which only the third and the fourth have beside the month, one is enough.
    assert together("a b", "a b c", "c", "c").behind == (0, 1, 2)
    # "c d" says nothing that "c" and "d" do not, and these are needed for each other.
    assert together("a", "a c d", "c", "c d", "d").behind == (0, 1, 2, 4)


def test_the_order_of_the_uploads_decides_only_which_copy_counts() -> None:
    signs = [[*FAR, bill("0041", "5.00", 1)], [bill("41", "8.00", 2)]]
    for registers in (["a b", "a", "b"], ["a b", "a", "c"], ["a", "a2", "n", "n"], ["a b", "b c", "c", "a"]):
        signs_too = [written(x) for x in registers] + (signs if "c" in registers else [])
        told = set()
        for order in permutations(range(len(signs_too))):
            found = of(*(signs_too[i] for i in order))
            told.add(
                (
                    frozenset(order[i] for i in found.concerned),
                    frozenset((x.number, x.amounts) for x in (*found.lines, *found.lacking, *found.doubtful)),
                    sum(x.amounts.taxable_value for x in found.lines),
                )
            )
        assert len(told) == 1, registers


def test_no_two_registers_are_compared_line_by_line_more_than_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """60 registers of 20 lines, three of each: what a line says is worked out once, whatever it is compared with."""
    calls = 0
    says = sales_registers._says

    def counted(line: SalesLine) -> Any:
        nonlocal calls
        calls += 1
        return says(line)

    monkeypatch.setattr(sales_registers, "_says", counted)
    registers = [[sale(f"{r % 20}/{n}", f"{r % 20}{n:02d}.00") for n in range(20)] for r in range(60)]
    found = of(*registers)
    assert (found.concerned, len(found.lines), len(found.repeated), calls) == ((), 400, 800, 1200)


def test_too_many_registers_are_not_compared(monkeypatch: pytest.MonkeyPatch) -> None:
    """Item 13 (ISS-0124). Nothing is said of them but how many they are, also if two of them contradict each other."""
    most, differs = MOST_REGISTERS, [sale("0/1", "5.00")]
    shops = [[sale(f"{n}/1", f"{n + 1}7.00", n % 30 + 1)] for n in range(most + 1)]
    found = of(*shops[:most])
    assert (len(found.lines), found.concerned, found.too_many) == (most, (), False)
    assert of(*shops[: most - 1], differs).concerned == (0, most - 1)

    monkeypatch.setattr(sales_registers, "_Register", None)  # without it none can be compared
    for registers in (shops, [*shops[:most], differs], shops * 7):
        found = of(*registers)
        assert found == CombinedRegisters(registers=len(registers)) and found.too_many
        assert register_findings(found) == ()
        assert remark(found).startswith(
            f" Table 3.1 has no figure: there are {len(registers)} sales registers for the period, and {most} is the most "
        )


# -- What a firm is told -----------------------------------------------------------------------------


def test_the_findings_say_which_lines_and_what_to_do() -> None:
    """Of registers that fit: what was counted once and what is written otherwise. Of others: only the reasons."""
    found = together("A b n", "a b n", "c")
    repeated, recased = register_findings(found)
    assert (repeated["finding"], recased["finding"]) == ("repeated_documents", "number_written_differently")
    assert repeated["lineage"] == [{"document_id": "r1", "locator": f"line:{n}"} for n in (2, 3, 4)]
    assert [(x["document_id"], x["locator"]) for x in recased["lineage"]] == [
        ("r0", "line:2"),
        ("r1", "line:2"),
    ]
    assert " 3 sales registers." in remark(found) and " 3 document(s) are on more than one " in remark(found)
    # Lines without a number are one document, so the lines are said too.
    cash = [bill("", f"{n}.00", n) for n in range(1, 7)]
    assert "1 document(s) are on more than one of them and were counted once; 6 line(s)" in remark(
        of(cash, cash)
    )

    found = together("A b n", "a b2", "o", "o")
    differs, lacks, doubt = register_findings(found)
    assert differs == {
        "finding": "document_differs",
        "document_type": "invoice",
        "document_number": "b",
        "lineage": [{"document_id": "r0", "locator": "line:3"}, {"document_id": "r1", "locator": "line:3"}],
        "suggested_fix": FIX["document_differs"],
    }
    assert (lacks["finding"], lacks["lineage"]) == (
        "not_on_every_register",
        [{"document_id": "r0", "locator": "line:4"}],
    )
    assert (doubt["finding"], [x["document_id"] for x in doubt["lineage"]]) == (
        "perhaps_one_sale",
        ["r2", "r3"],
    )
    assert ": 4 sales registers " in remark(found) and "withdraw" in remark(found)


def test_a_separate_register_is_nothing_to_report_but_how_many_there_were() -> None:
    """Also of one: a firm sees only here that the other one it was sent is not there."""
    for found, said in ((together("a", "b"), "2 sales registers"), (together("a a"), "1 sales register")):
        assert register_findings(found) == ()
        assert remark(found) == f" Table 3.1 was put together from {said}."


def test_a_document_that_differs_is_named_as_the_first_upload_writes_it() -> None:
    note = sale("Cn/1", "10.00", document_type="Credit Note")
    (finding,) = register_findings(of([note], [replace(note, number="CN/1", supply_type="Exempted")]))
    assert (finding["finding"], finding["document_type"]) == ("document_differs", "credit_note")
    assert finding["document_number"] == "Cn/1"


def test_every_document_that_differs_has_a_finding() -> None:
    one = [sale(f"{n}", "10.00") for n in range(120)]
    findings = register_findings(of(one, [replace(x, supply_type="Exempted") for x in one]))
    assert [f["document_number"] for f in findings] == [x.number for x in one]


@pytest.mark.parametrize(
    ("number", "shown"),
    [
        ("Cn/1", "Cn/1"),
        ("A\x00\r\n\t\x1f\x7f\x85\x9f\u2028\u2029b", "A" + "\ufffd" * 10 + "b"),
        ("क्\u200dष/७ <b>\xa0", "क्\u200dष/७ <b>\xa0"),  # a joiner is part of a word
        ("é" * 64, "é" * 64),
        ("9" * 131_000, "9" * 64),
    ],
)
def test_a_finding_shows_a_number_without_control_characters_and_at_most_64_of_it(
    number: str, shown: str
) -> None:
    (differs,) = register_findings(of([sale(number)], [sale(number, "7.00")]))
    assert differs["document_number"] == shown
    (_, written) = register_findings(of([sale(f"a{number}"), sale("b")], [sale(f"A{number}"), sale("b")]))
    assert written["documents"][0]["register"] == [f"{x}{shown}"[:64] for x in "aA"]
    # It is only shown like that: what tells two numbers apart is all of them.
    assert of([sale(f"{number}1")], [sale(f"{number}2", "7.00")]).concerned == ()


def test_the_advice_names_the_way_out_and_a_note_fits_the_return() -> None:
    for name, fix in FIX.items():
        assert "withdraw" in fix, name
        assert ("Table 3.1 has no figure" in fix) is (name not in NOTES)
    for name, text in NOTES.items():
        note = Note(code=name, message=text.format(123_456, 123_456), fields=("x",), lineage=())
        assert "123456 document(s)" in note.message and "Nothing to do if" in note.message
        assert "raft the return again" in note.message


# -- In the draft's task and on the return -----------------------------------------------------------


def test_the_task_keeps_the_findings_and_the_return_rests_on_what_was_counted(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The second register repeats the first, so withdrawing it changes nothing on the return; a draft over an entry by
    hand is refused, and says nothing of registers."""
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), gstr3b.compute)
    first = firm.upload((HEADER + row(number="S1") + row(number="S2")).encode())
    alone = firm.draft()
    assert "register_findings" not in alone["result"]["data"]
    again = firm.upload((HEADER + row(number="S2") + row(number="s1")).encode())
    task, ret = firm.draft(), firm.ret()
    data = task["result"]["data"]
    assert [f["finding"] for f in data["register_findings"]] == [
        "repeated_documents",
        "number_written_differently",
    ]
    assert data["register_findings"][0]["lineage"] == [
        {"document_id": again, "locator": "line:2"},
        {"document_id": again, "locator": "line:3"},
    ]
    # Nothing else of the draft: a client user may read the task, but not the return.
    assert data.keys() == {"return_id", "version", "state", "created", "new_version", "register_findings"}
    assert " 2 sales registers." in task["result"]["summary"]
    assert "register_findings" not in str(ret["content"])
    assert [note["code"] for note in ret["notes"]] == ["repeated_documents", "number_written_differently"]
    assert data["version"] == alone["result"]["data"]["version"] == ret["version"]

    firm.edit(known="5.00")
    refused = firm.draft()
    assert (refused["outcome"], "register_findings" in refused["result"]["data"]) == ("refused", False)
    firm.edit(known=None)

    assert firm.withdraw(again).status_code == 200
    assert _flag(firm.ret()) == ([], True)
    assert firm.withdraw(first).status_code == 200
    assert _flag(firm.ret()) == ([first], True)


def test_a_part_of_the_month_is_missed_when_it_goes(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In the order that the advice leads to: one part and the month, and then the other part, of which no line is counted.
    When it is withdrawn, a new draft has no figure, so the return goes no further. A copy of it does not matter."""
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), gstr3b.compute)
    one, other = row(number="S1"), row(number="S2").replace("05-09-2026", "06-09-2026")
    files = [HEADER + one, HEADER + one + other, HEADER + other, HEADER + other.replace("S2", "s2")]
    first, month, last, copy = (firm.upload(file.encode()) for file in files)
    assert firm.draft()["result"]["data"]["register_findings"][0]["finding"] == "repeated_documents"
    for gone, flagged in ((copy, []), (last, [last])):
        assert firm.withdraw(gone).status_code == 200
        assert _flag(firm.ret()) == (flagged, True)
    firm.draft()
    named = [x.removeprefix("document:") for x in firm.ret()["missing"] if x.startswith("document:")]
    assert named == [first, month]


def test_a_number_that_no_database_text_can_hold_does_not_get_into_the_task(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), gstr3b.compute)
    for number in ('"A\x00b\n\u2028<b>"', '"a\x00b\n\u2028<b>"'):
        firm.upload((HEADER + row(number=number) + row(number="S2")).encode())
    data = firm.draft()["result"]["data"]
    (written,) = [f for f in data["register_findings"] if f["finding"] == "number_written_differently"]
    assert written["documents"][0]["register"] == ["A\ufffdb\ufffd\ufffd<b>", "a\ufffdb\ufffd\ufffd<b>"]
