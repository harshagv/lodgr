"""Whether the registers of a period fit together (app/reconcile/register_fit.py): one rule for sales and for purchases.

What it means for the figures is in test_sales_registers.py and test_purchase_registers.py; the contract is in
tests/scenarios/in/test_sales_registers_in.py and test_itc_match_in.py. A register is written as its documents, one letter
for each: ``"ab"`` has a and b.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from itertools import combinations, permutations, product

import pytest

from app.reconcile.register_fit import Fit, withdrawing


def misfits(registers: Sequence[str]) -> dict[tuple[int, int], tuple[str, str]]:
    """The pairs that do not fit, each with the documents that speak against it: those of the one, and those of the other."""
    fit = Fit(registers)
    found = {pair: fit.lacking(*pair) for pair in fit.pairs()}
    return {
        pair: ("".join(fit.documents(one)), "".join(fit.documents(other)))
        for pair, (one, other) in found.items()
        if one or other
    }


@pytest.mark.parametrize(
    "registers",
    [
        [],
        ["ab"],
        ["", ""],
        ["ab", "cd"],  # separate
        ["ab", "ba", "ab"],  # the same
        ["a", "ab", "b"],  # a part and the whole, whatever the order
        ["ab", "a", "b"],
        ["a", "b", "ab"],
        ["a", "b", "c", "abc", "abc", "c"],
        ["a", "bc", "abc", "b", "c"],  # the second branch has two parts of its own
        ["a", "", "b"],  # one without any document says nothing
    ],
)
def test_registers_that_fit(registers: list[str]) -> None:
    assert misfits(registers) == {}


@pytest.mark.parametrize(
    ("registers", "found"),
    [
        (["a", "ab"], {(0, 1): ("", "b")}),  # something was added, or taken out: either way
        (["ab", "a"], {(0, 1): ("b", "")}),
        (["ab", "bc"], {(0, 1): ("a", "c")}),  # they overlap
        # Of two that the first lacks, one is on a register of its own; only the other speaks against it.
        (["a", "abc", "b"], {(0, 1): ("", "c"), (1, 2): ("c", "")}),
        # b is on a third register, but that one has a as well: it is another state of the month, not its other part.
        (["a", "ab", "abc"], {(0, 1): ("", "b"), (0, 2): ("", "bc"), (1, 2): ("", "c")}),
        # The month by branch and by half-month. All is on third registers, and none of the four is the whole.
        (["ab", "cd", "ac", "bd"], {(0, 2): ("b", "c"), (0, 3): ("a", "d"), (1, 2): ("d", "a"), (1, 3): ("c", "b")}),
        # With the month in one file besides, that one fits with each of the four.
        (
            ["ab", "cd", "ac", "bd", "abcd"],
            {(0, 2): ("b", "c"), (0, 3): ("a", "d"), (1, 2): ("d", "a"), (1, 3): ("c", "b")},
        ),
        # Each lacks one of the other, and only c is on a third: a is what speaks against it. "c" is a part of "bc".
        (["ab", "bc", "c"], {(0, 1): ("a", "")}),
    ],
)  # fmt: skip
def test_registers_that_do_not_and_what_speaks_against_them(
    registers: list[str], found: dict[tuple[int, int], tuple[str, str]]
) -> None:
    assert misfits(registers) == found


SUBSETS = ["".join(some) for n in range(5) for some in combinations("abcd", n)]


def as_the_contract_says(registers: Sequence[str]) -> set[tuple[int, int]]:
    """The pairs that do not fit, by its three sentences, taken one after the other."""
    held = [set(register) for register in registers]

    def separate(one: set[str], other: set[str]) -> bool:
        return not one & other

    def part_and_whole(part: set[str], whole: set[str]) -> bool:
        return part < whole and all(
            any(document in third and separate(third, part) for third in held) for document in whole - part
        )

    return {
        (i, j)
        for i, j in combinations(range(len(held)), 2)
        if not separate(held[i], held[j])
        and held[i] != held[j]
        and not part_and_whole(held[i], held[j])
        and not part_and_whole(held[j], held[i])
    }


def test_every_set_of_registers_is_judged_two_by_two_as_the_contract_says() -> None:
    """Every sequence of up to four registers of four documents, 69,905 of them."""
    fitted = 0
    for registers in (x for n in range(5) for x in product(SUBSETS, repeat=n)):
        found = misfits(registers)
        assert found.keys() == as_the_contract_says(registers), registers
        for (i, j), (one, other) in found.items():
            assert set(one) <= set(registers[i]) - set(registers[j]), registers
            assert set(other) <= set(registers[j]) - set(registers[i]), registers
        fitted += not found
    assert fitted > 5_000


def test_the_order_of_the_uploads_plays_no_part() -> None:
    for registers in (["ab", "cd", "ac", "bd"], ["a", "abc", "b", "bc"], ["ab", "a", "b", "abc", "c"]):
        told = set()
        for order in permutations(range(len(registers))):
            told.add(
                frozenset(
                    frozenset({(order[i], frozenset(one)), (order[j], frozenset(other))})
                    for (i, j), (one, other) in misfits([registers[x] for x in order]).items()
                )
            )
        assert len(told) == 1, registers


def test_the_time_does_not_grow_with_the_documents_of_every_two_registers() -> None:
    """Six hundred registers, each with all that the one before has and one document more. Counted is the time this process
    computes: some 0.1 seconds, and 9 if two registers are compared document by document."""
    began = time.process_time()
    fit = Fit([range(size) for size in range(1, 601)])
    assert all(any(fit.lacking(*pair)) for pair in fit.pairs())
    assert time.process_time() - began < 3.0


@pytest.mark.parametrize(
    ("registers", "behind"),
    [
        (["ab", "ba", "c", "ab"], (0, 2)),  # a copy never is
        (
            ["ab", "a", "b"],
            (0, 1, 2),
        ),  # nothing of the parts is counted, but without one the other does not fit
        (["a", "b", "ab"], (0, 1)),  # nothing is counted of the whole, and nothing needs it
        (["ab", "abc", "c", "c"], (0, 1, 2)),  # one that has c is enough
        # The first part needs the whole second branch or both its parts: "c" and "d" are needed for each other as well.
        (["a", "acd", "c", "cd", "d"], (0, 1, 2, 4)),
        (["", "a"], (1,)),
        ([], ()),
    ],
)
def test_the_registers_that_the_figures_rest_on(registers: list[str], behind: tuple[int, ...]) -> None:
    assert Fit(registers).behind() == behind


def test_what_a_figure_does_not_rest_on_can_go_and_what_it_rests_on_is_there_once() -> None:
    """Every sequence of up to four registers that fit. A return says it is out of date if one of ``behind`` is withdrawn. So
    all others together can go: the same documents are counted, from the same registers, and all still fit."""
    fitted = needed = 0
    for registers in (x for n in range(5) for x in product(SUBSETS, repeat=n)):
        if misfits(registers):
            continue
        behind = Fit(registers).behind()
        first = {
            document: next(i for i, x in enumerate(registers) if document in x)
            for document in "".join(registers)
        }
        assert set(first.values()) <= set(behind), registers
        left = [registers[i] for i in behind]
        assert not misfits(left) and set("".join(left)) == set("".join(registers)), registers
        assert Fit(left).behind() == tuple(range(len(left))) and len(set(left)) == len(left), registers
        # And one of which nothing is counted is there because something does not fit without it and its like.
        for i in set(behind) - set(first.values()):
            needed += 1
            like_it = [x for x in registers if set(x) != set(registers[i])]
            others = [registers[k] for k in behind if k != i]
            assert misfits(others) or misfits(like_it), registers
        fitted += 1
    assert fitted > 5_000 and needed > 100


def test_the_words_on_withdrawing_are_the_same_for_sales_and_purchases() -> None:
    sales, purchases = withdrawing("sale"), withdrawing("purchase")
    assert "every sale on it" in sales and "none of its sales count" in sales
    assert sales.replace("sale", "purchase") == purchases
