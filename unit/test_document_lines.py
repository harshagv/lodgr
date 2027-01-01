"""Which lines of a document in the books are the GSTR-2B document (ISS-0137; app/reconcile/document_lines.py).

The cases of the contract are in tests/scenarios/in/test_document_in_several_lines_in.py. These pin what lies between them, on lines without
files: every choice of lines against a slow version of the rule, equal lines, two financial years, and many thousand lines.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from random import Random

import pytest

from app.reconcile.document_lines import bookings, same_documents, together
from app.reconcile.gstr2b_documents import Amounts, TaxDocument

# Taxable value and IGST of a line: goods at 5, 18 and 40 %, exempt goods, a line without any amount, tax without a value, and
# goods at 5 and at 18 % in one line.
LINE = {
    "5": (400, 20),
    "18": (500, 90),
    "40": (100, 40),
    "exempt": (300, 0),
    "free": (0, 0),
    "tax": (0, 20),
    "whole": (900, 110),
}
MARCH, APRIL, MAY = date(2026, 3, 31), date(2026, 4, 1), date(2026, 5, 1)


def one(taxable: int, igst: int, number: str = "N1", day: date = APRIL, at: str = "/0") -> TaxDocument:
    zero = Decimal("0.00")
    amounts = Amounts(Decimal(f"{taxable}.00"), Decimal(f"{igst}.00"), zero, zero, zero)
    return TaxDocument("29ZZZCS1001A1ZG", number, "invoice", day, amounts, "doc", at)


def books(text: str, day: date = APRIL, number: str = "N1") -> list[TaxDocument]:
    return [one(*LINE[name], number, day, f"line:{i}") for i, name in enumerate(text.split(), start=2)]


def total(text: str, number: str = "N1", day: date = APRIL) -> TaxDocument:
    """GSTR-2B's document with the sums of these lines."""
    values = [LINE[name] for name in text.split()]
    return one(sum(v for v, _ in values), sum(t for _, t in values), number, day)


def places(lines: Sequence[TaxDocument]) -> list[int]:
    return sorted(int(line.locator.removeprefix("line:")) for line in lines)


@pytest.mark.parametrize(
    ("lines", "reported", "taken"),
    [
        ("5 18 40", "5 18 40", [2, 3, 4]),
        ("18 free free", "18", [2, 3, 4]),  # all lines together come to it too, and that goes first
        ("free free", "free", [2, 3]),
        ("18 18 free", "18", [2]),
        ("exempt whole 5 18", "whole", [3]),
        ("5 exempt free 18", "5 18", [2, 5]),  # those with tax: without the other two
        ("5 5 5 5 5 5", "5 5", [2, 3]),  # one of three sets
        ("5 5 5 5 5 5", "5 5 5", [2, 3, 4]),  # one of two
        ("5 5 5 5 5 5", "5 5 5 5", []),  # one and a half times is no set
        ("5 5 18 5 5 18", "5 5 18", [2, 3, 4]),
        ("18 5 5 18 exempt", "5 18", [2, 3]),
        (
            "5 18 exempt 5 18",
            "5 18 exempt",
            [],
        ),  # all lines are not two sets with exempt goods, and no other choice is tried
        ("5 18 5", "5 18", []),
        ("5 5 18 18 18", "5 18", []),  # nor two sets and a line more
        ("5 tax", "5", [2]),
        ("5 tax 5 tax", "5 tax", [2, 3]),
    ],
)
def test_which_lines_are_taken(lines: str, reported: str, taken: list[int]) -> None:
    found = same_documents(books(lines), [total(reported)])
    assert [places(own) for own, _ in found] == ([taken] if taken else [])


def rule_2(lines: list[str], reported: tuple[int, int]) -> Counter[str] | None:
    """The contract's rule 2 by trying everything: what the lines are that it takes."""

    def adds_up(some: list[str]) -> bool:
        return bool(some) and tuple(map(sum, zip(*(LINE[x] for x in some), strict=True))) == reported

    with_tax = [x for x in lines if LINE[x][1]]
    for some in (lines, *([x] for x in lines), with_tax):
        if adds_up(some):
            return Counter(some)
    for some in (lines, with_tax):
        for times in range(2, len(some) + 1):
            if all(count % times == 0 for count in Counter(some).values()):
                part = [x for x, count in Counter(some).items() for _ in range(count // times)]
                if adds_up(part):
                    return Counter(part)
    return None


def test_the_choice_is_rule_2_of_the_contract_in_any_order_of_the_lines() -> None:
    random = Random(137)  # noqa: S311 - not a secret
    names = {values: name for name, values in LINE.items()}
    seen = Counter[str]()
    for _ in range(6000):
        few = random.sample(sorted(LINE), random.randint(1, 3))
        lines = [random.choice(few) for _ in range(random.randint(1, 6))] * random.choice((1, 1, 2, 3))
        random.shuffle(lines)
        part = random.sample(lines, random.randint(1, len(lines)))
        taxable, igst = (sum(LINE[x][i] for x in part) for i in (0, 1))
        reported = (taxable, igst + random.choice((0, 0, 0, 1)))
        found = same_documents(books(" ".join(lines)), [one(*reported)])
        got = [
            Counter(names[int(x.amounts.taxable_value), int(x.amounts.igst)] for x in own) for own, _ in found
        ]
        expected = rule_2(lines, reported)
        assert got == ([expected] if expected else []), (lines, reported)
        every = bookings(books(" ".join(lines))).get(one(*reported).amounts, [])  # of each booking
        assert places(every) == [n for n, x in enumerate(lines, 2) if expected and x in expected]
        size = "none" if expected is None else "all" if expected.total() == len(lines) else "some"
        seen[size] += 1
    assert min(seen[size] for size in ("none", "all", "some")) > 800


def test_of_equal_lines_those_go_first_that_write_the_number_as_gstr2b_does() -> None:
    lines = [
        *books("5 18", number="n1"),
        *(one(*LINE[name], "N1", at=f"line:{i}") for i, name in enumerate(("5", "18", "5", "18"), start=4)),
    ]
    assert [places(own) for own, _ in same_documents(lines, [total("5 18")])] == [[4, 5]]
    assert [places(own) for own, _ in same_documents(lines, [total("5 18", "n1")])] == [[2, 3]]
    # no line writes it so, or only one of those needed: the first
    assert [places(own) for own, _ in same_documents(lines[2:], [total("5 18", "n1")])] == [[4, 5]]
    assert [places(own) for own, _ in same_documents([lines[2], *lines[:2], lines[5]], [total("5 18")])] == [[4, 7]]  # fmt: skip


def test_a_document_of_each_year_gets_the_lines_of_its_year() -> None:
    """March and April together: a number that comes back in the next financial year (CGST Rules rule 46(b))."""
    march, april = books("5 18", MARCH), books("5 18", APRIL)
    for reported in ([total("5 18", day=MARCH), total("5 18", day=APRIL)], [total("5 18", day=APRIL), total("5 18", day=MARCH)]):  # fmt: skip
        found = {document.date: own for own, document in same_documents([*april, *march], reported)}
        assert found == {MARCH: march, APRIL: april}
    # one line each, and GSTR-2B has both with the same amounts
    rows = [*books("18", APRIL), *books("18", MARCH)]
    found = {
        document.date: [line.date for line in own]
        for own, document in same_documents(rows, [total("18", day=MARCH), total("18", day=APRIL)])
    }
    assert found == {MARCH: [MARCH], APRIL: [APRIL]}
    # the lines of two years are never added
    assert same_documents([*books("5", MARCH), *books("18", APRIL)], [total("5 18")]) == []


def test_the_match_compares_no_dates_and_loses_nothing_that_was_matched_by_one_line() -> None:
    """GSTR-2B has the number of March and of April, and the books have it only in April: the first in the statement is taken, as
    before lines were added up (ISS-0137), and a sum only where one line is not the document."""
    first, second = total("18", day=MARCH), total("18", day=APRIL)
    ((own, document),) = same_documents(books("18", APRIL), [first, second])
    assert (places(own), document) == ([2], first)
    ((own, document),) = same_documents(books("5 18", APRIL), [total("5 18", day=MARCH)])
    assert (places(own), document.date) == ([2, 3], MARCH)
    # its own year's document goes to the lines that are it, though the other one is first and has the same amounts
    found = same_documents([*books("5 18", APRIL), *books("5 18", MAY)], [total("5 18", day=MARCH), total("5 18")])  # fmt: skip
    assert [document.date for _, document in found] == [APRIL, MARCH]


def test_gstr2b_has_the_number_more_than_once() -> None:
    """That is against the rules, and no reason to lose anything: each is taken by lines that come to it, as often as it is there."""
    found = same_documents(books("5 18 5 18 5 18"), [total("5 18"), total("5 18")])
    assert [places(own) for own, _ in found] == [[2, 3], [4, 5]]
    found = same_documents(books("5 18 5 18 5 18 40"), [total("40"), total("5 18"), total("5 18")])
    assert [places(own) for own, _ in found] == [[8], [2, 3], [4, 5]]  # what is left are three sets
    found = same_documents(books("5 18 40"), [total("5 18"), total("40")])
    assert [places(own) for own, _ in found] == [[4], [2, 3]]  # what is left comes to the other one


def test_together_is_the_sums_the_first_number_and_the_earliest_date() -> None:
    lines = [*books("18", MAY, "n1"), *books("5", APRIL, "N1")]
    whole = together(lines)
    assert (whole.number, whole.date, whole.amounts) == ("n1", APRIL, total("5 18").amounts)
    assert together(lines[:1]) is lines[0]


@pytest.mark.parametrize(
    ("lines", "found"),
    [
        (
            "5 exempt 18 5 18 exempt",
            {
                "5 exempt 18 5 18 exempt": [2, 3, 4, 5, 6, 7],
                "5": [2, 5],
                "18": [4, 6],
                "exempt": [3, 7],
                "5 18 5 18": [2, 4, 5, 6],
                "5 exempt 18": [2, 3, 4, 5, 6, 7],
                "5 18": [2, 4, 5, 6],
            },
        ),
        ("18 free", {"18": [2, 3], "free": [3]}),  # all lines together come to it
        ("5 18 5", {"5 18 5": [2, 3, 4], "5": [2, 4], "18": [3]}),  # and not "5 18"
        ("18 18 18", {"18 18 18": [2, 3, 4], "18": [2, 3, 4]}),
        ("18 18 exempt", {"18 18 exempt": [2, 3, 4], "18": [2, 3], "exempt": [4], "18 18": [2, 3]}),
    ],
)
def test_every_booking_of_a_document_is_found(lines: str, found: dict[str, list[int]]) -> None:
    got = {amounts: places(some) for amounts, some in bookings(books(lines)).items()}
    assert got == {total(reported).amounts: taken for reported, taken in found.items()}


def test_many_thousand_lines_of_one_document_take_no_search() -> None:
    """50,000 lines, none of them equal; and 50,000 equal ones, where GSTR-2B has the number with 2, 3 and up to 299 of them in one."""
    began = time.process_time()
    different = [one(1000 + i, 50 + i, at=f"line:{i}") for i in range(50_000)]
    whole = one(sum(1000 + i for i in range(50_000)), sum(50 + i for i in range(50_000)))
    assert [len(own) for own, _ in same_documents(different, [whole])] == [50_000]
    equal = [one(10, 2, at=f"line:{i}") for i in range(50_000)]
    found = same_documents(equal, [one(10 * n, 2 * n) for n in range(2, 300)])
    assert (
        all(len(own) * 10 == document.amounts.taxable_value for own, document in found) and len(found) > 100
    )
    assert time.process_time() - began < 6.0
