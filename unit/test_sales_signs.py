"""Signs that a sale stands on more than one sales register, under two numbers or in another form (ISS-0105): item 6 of the
contract in tests/scenarios/in/test_sales_registers_in.py, whose letters and numbers are used here."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from itertools import combinations, groupby, permutations
from operator import attrgetter
from typing import Any

import pytest
from test_sales_registers import FAR, HEADER, QUARTER, SEPTEMBER, A, B, bill, of, row, sale

from app.identifiers import gstin_check_char
from app.reconcile.gstr2b_documents import Amounts
from app.returns import sales_signs
from app.returns.sales_register import SalesLine, read_sales_register

C, D = "33ZZZCS3003C1ZH", "29ZZZCM2002B1ZH"
NO_GSTIN = ("", "URP", "NOTREGISTERED00", "0" * 15)
# A line that names no customer: one of these, or the client's own GSTIN (ISS-0123).
NOBODY = [*({"customer": text} for text in NO_GSTIN), {"customer": D, "own_gstin": D}]
FIVE = ("taxable_value", "igst", "cgst", "sgst", "cess")


def amounts(*five: str) -> Amounts:
    return Amounts(*map(Decimal, five))


def bills(tag: str, *taxable: int, day: int = 1) -> list[SalesLine]:
    """A bill for each of these amounts, a day apart."""
    return [bill(f"{tag}{n}", f"{x}.00", day + n) for n, x in enumerate(taxable)]


def into(
    count: int, lines: Iterable[SalesLine], tag: str, day: int = 30, days: int = 1, **more: Any
) -> list[SalesLine]:
    """So many bills of about one size that come to the same as ``lines``, on ``day`` or that many ``days`` from it."""
    sums = [Decimal(0)] * 5
    for line in lines:
        sign = -1 if line.document_type == "Credit Note" else 1
        sums = [x + sign * getattr(line.amounts, name) for x, name in zip(sums, FIVE, strict=True)]
    each = [(x / count).quantize(Decimal("0.01")) for x in sums]
    first = [x - (count - 1) * y for x, y in zip(sums, each, strict=True)]
    return [
        bill(f"{tag}{n}", day=day + n % days, amounts=Amounts(*(each if n else first)), **more)
        for n in range(count)
    ]


def off(by: str, lines: Sequence[SalesLine], name: str = "taxable_value") -> list[SalesLine]:
    """``lines``, with an amount of the first that is more by so much."""
    more = getattr(lines[0].amounts, name) + Decimal(by)
    return [replace(lines[0], amounts=replace(lines[0].amounts, **{name: more})), *lines[1:]]


def on(day: date, lines: Iterable[SalesLine]) -> list[SalesLine]:
    return [replace(x, date=day) for x in lines]


def later(lines: Iterable[SalesLine], days: int = 0, month: int = 9) -> list[SalesLine]:
    return [replace(x, date=date(2026, month, x.date.day + days)) for x in lines]


def numbers(*registers: Iterable[SalesLine]) -> list[list[str]]:
    return [[x.number for x in lines] for lines in registers]


def signs(*registers: Sequence[SalesLine], period: tuple[date, date] = SEPTEMBER) -> list[list[str]]:
    """The numbers of the lines in doubt, for each register that has any; and that the order of the uploads does not matter."""
    found = of(*registers, period=period)
    named = [[x.number for x in found.doubtful if x.document_id == f"r{i}"] for i in range(len(registers))]
    assert found.concerned == tuple(i for i, lines in enumerate(named) if lines)
    assert bool(found.lines) != bool(found.concerned) and not found.differing and not found.lacking
    every = range(len(registers))
    for order in permutations(every) if len(registers) < 5 else [every[::-1], (*every[3:], *every[:3])]:
        other = of(*(registers[i] for i in order), period=period)
        assert {order[i] for i in other.concerned} == set(found.concerned)
        assert Counter(x.number for x in other.doubtful) == Counter(x.number for x in found.doubtful)
    return [lines for lines in named if lines]


# -- A customer's GSTIN ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("customer", "real"),
    [
        *((gstin, True) for gstin in (A, B, C)),
        *((text, False) for text in NO_GSTIN),  # "0" * 15 has the right last one, but no State is 00
        ("CASH CUSTOMER 1", False),
        (f"{A[:-1]}H", False),
        (f"{A[1:]}{A[0]}", False),
        (A[:-1], False),
        (f"{A}1", False),
        (f"29ZZZß1001A1Z{gstin_check_char('29ZZZSS1001A1Z')}", False),  # "SS" when it is put in capitals
    ],
)
def test_only_a_real_gstin_is_a_customers(customer: str, real: bool) -> None:
    assert sale("1", customer=customer).registered_customer is real
    assert sale("1", customer=customer, own_gstin=D).registered_customer is real


def test_the_clients_own_gstin_is_no_customers() -> None:
    """ISS-0123. In capitals or not on the register, which keeps it as it is. Another registration of the same firm, in another
    State or in the same one, is a customer, and so is everybody if the client has none on record."""
    others = [f"{text}{gstin_check_char(text)}" for text in (f"27{A[2:14]}", f"{A[:12]}2Z", f"{A[:12]}AZ")]
    for own in (A, None):
        for text in (A, A.lower(), f" {A} ", *others):
            raw = f"{HEADER}{row(text)}".encode()
            (line,) = read_sales_register(raw, "r", own)
            assert line.customer == text.strip().upper()
            assert line.registered_customer is not (own == line.customer), (own, text)


# -- a: numbers that a spreadsheet makes of one --------------------------------------------------------


@pytest.mark.parametrize(
    ("one", "other", "sign"),
    [
        ("0041", "41", True),
        ("HSR/2026/007", "hsr / 2026 / 7", True),
        ("A 1", "A1", True),
        ("A\u00a01", "A\t1", True),
        ("000", "0", True),
        ("A0", "A", False),
        ("100", "1", False),
        ("10", "100", False),
        ("11", "101", False),
        ("1-10", "1-1", False),
        ("10", "010", True),
        ("HSR/01/007", "HSR/1/7", True),  # every group of digits
        ("A1", "A-1", False),
        ("ß1", "SS1", False),
    ],
)
def test_two_numbers_that_a_spreadsheet_makes_of_one(one: str, other: str, sign: bool) -> None:
    here, there = [*FAR, bill(one, "5.00", 1)], [bill(other, "8.00", 2), bill("own", "9.00", 3)]
    assert signs(here, there) == ([[one], [other]] if sign else [])


def test_an_invoice_and_a_note_with_alike_numbers_are_two_documents() -> None:
    note = bill("41", "8.00", 2, document_type="Credit Note")
    assert signs([*FAR, bill("0041", "5.00", 1)], [note, bill("own", "9.00", 3)]) == []
    assert signs([*FAR, sale("a", day=1)], [sale("b", day=1, document_type="Debit Note")]) == []


# -- b and c: the same lines ---------------------------------------------------------------------------


def test_a_sale_to_a_registered_customer_on_both_under_two_numbers() -> None:
    more = [bill(f"m{n}", f"{n}2.22", 10 + n) for n in range(1, 8)]
    assert signs([*FAR, sale("a")], [*more, sale("b")]) == [["a"], ["b"]]
    assert signs([*FAR, sale("a")], [*more, sale("b", place_of_supply="29-Karnataka")]) == [["a"], ["b"]]
    exempt, nil = sale("a", supply_type="Exempted"), sale("b", supply_type="Nil Rated")
    assert signs([*FAR, exempt], [*more, nil]) == [["a"], ["b"]]  # both are row 3.1(c)
    changes: list[dict[str, Any]] = [
        {"customer": B},
        {"customer": "URP"},
        {"date": date(2026, 9, 6)},
        {"supply_type": "Exempted"},
        {"amounts": replace(sale("b").amounts, cess=Decimal("0.01"))},
    ]
    for change in changes:
        assert signs([*FAR, sale("a")], [*more, sale("b", **change)]) == [], change
    # Two shops with one bill alike on one day: nothing, whatever stands for no GSTIN.
    for none in NOBODY:
        assert signs([*FAR, sale("a", **none)], [*more, sale("b", **none)]) == [], none


def test_half_of_the_lines_of_the_shorter_register_on_the_other() -> None:
    mine = [bill(f"m{n}", f"{n}1.00", n) for n in range(1, 8)]
    copy = [bill(f"c{n}", f"{n}1.00", n) for n in range(1, 4)]  # the first three
    own = [bill(f"o{n}", f"{n}2.00", n) for n in range(1, 5)]
    half = [["m1", "m2", "m3"], ["c1", "c2", "c3"]]
    assert signs(mine, [*copy, *own[:3]]) == half
    assert signs(mine, [*copy, *own]) == []  # three of seven
    # What two programs write in two ways does not count.
    for none in NOBODY:
        filled = [replace(x, place_of_supply="29-Karnataka", **none) for x in copy]
        assert signs(mine, [*filled, *own[:3]]) == half, none
    exempt = [replace(x, supply_type="Exempted") for x in mine]
    nil = [replace(x, supply_type="Nil Rated") for x in copy]
    assert signs(exempt, [*nil, *own[:3]]) == half


def test_a_line_that_is_there_more_than_once_counts_if_it_is_there_as_often() -> None:
    """Two busy counters with a few prices have many bills in common, but not as many of each."""
    three = [*(bill(f"e{n}", "3.00", 9) for n in range(3)), bill("x", "44.00", 9)]
    for count in range(1, 5):
        others = [bill(f"f{n}", "3.00", 9) for n in range(count)]
        found = signs(three, [*others, *FAR])
        assert found == ([["e0", "e1", "e2"], ["f0", "f1", "f2"]] if count == 3 else []), count
    # One of its four lines is there as often: "x". That is not half; of two of the three it would be.
    both = [bill("g", "44.00", 9), bill("f0", "3.00", 9), bill("f1", "3.00", 9)]
    assert signs(three, [*both, *FAR]) == []
    assert signs(three[1:], [*both, *FAR]) == [["e1", "e2", "x"], ["g", "f0", "f1"]]


# -- d: the same totals --------------------------------------------------------------------------------

TILL = bills("t", 100, 200, 300, 400)  # on the 1st to the 4th
SECOND, THIRD = bills("u", 1100, 1200, 1300, 1400), bills("v", 2500, 2600, 2700, 2900)
NOTHING = [bill("w", day=2, amounts=amounts("0", "0", "0", "0", "0"))]
OWN = sale("own", "7.00", 3, B)  # to a customer that no other register names
# A month and all its parts: each sale counts once.
MONTH = [sale(f"m{n}", f"{n}00.00", n, C) for n in range(1, 6)]
PARTS = MONTH[:4], MONTH[4:]


def test_two_registers_come_to_the_same_five_amounts() -> None:
    till = [replace(x, amounts=replace(x.amounts, igst=Decimal(50), cess=Decimal(50))) for x in TILL]
    books = into(2, till, "b", 4)
    assert signs(till, books) == numbers(till, books)
    for name in FIVE:
        for by, same in (("5.00", True), ("-5.00", True), ("5.01", False), ("-5.01", False)):
            assert signs(till, off(by, books, name)) == (numbers(till, books) if same else []), (name, by)


def test_the_sales_to_consumers_are_compared_by_themselves() -> None:
    books = into(2, TILL, "b", 4)
    assert signs([sale("a"), *TILL], books) == numbers(TILL, books)
    for none in NOBODY:  # on the one side or on the other
        assert signs([sale("a"), *(replace(x, **none) for x in TILL)], books) == numbers(TILL, books), none
        assert signs([sale("a"), *TILL], [replace(x, **none) for x in books]) == numbers(TILL, books), none
    # Of each supply type by itself.
    assert signs([bill("e", "50.00", 2, supply_type="Exempted"), *TILL], books) == numbers(TILL, books)


def test_the_books_have_a_whole_till_with_its_bills_to_firms() -> None:
    till = [sale("f", "5000.00", 2), *TILL[:3]]
    for count, same in ((2, True), (3, True), (4, False)):  # fewer lines than the till has
        books = into(count, till, "b", 3)
        assert signs(till, [*books, OWN]) == (numbers(till, books) if same else []), count
    assert signs(till[:3], [*into(2, till[:3], "b", 2), OWN]) == []  # a till of three lines


def test_one_line_and_one_line() -> None:
    """That two shops have an invoice of one amount says nothing; that all they sold to consumers comes to one does."""
    assert signs([sale("a", "500.00", 3)], [sale("b", "503.00", 3)]) == []
    assert signs([bill("a", "500.00", 3)], [bill("b", "503.00", 3)]) == [["a"], ["b"]]
    assert signs([sale("s", day=1), bill("a", "500.00", 6)], [bill("b", "500.00", 5)]) == [["a"], ["b"]]


def test_registers_with_a_document_in_common_are_compared_by_their_documents() -> None:
    found = of([sale("a"), *TILL], [sale("a"), *into(2, TILL, "b", 4)])
    assert found.lacking and not found.doubtful


# d1: days.


def test_the_registers_have_a_day_in_common() -> None:
    late = into(4, TILL, "l", 5, days=4)
    assert signs(TILL, late) == []  # the 1st to the 4th, and the 5th to the 8th
    # A register stands for all days from its first line to its last, whichever of its lines are added up.
    assert signs([*TILL, sale("a", day=5)], late) == numbers(TILL, late)
    assert signs(TILL, [*late, sale("a", day=4)]) == numbers(TILL, late)
    ends = [bill("x", "300.00", 1), bill("y", "700.00", 28)]
    between = into(2, ends, "m", 9)
    assert signs(ends, between) == numbers(ends, between)


def test_the_total_of_a_month_is_booked_on_its_last_day() -> None:
    three = into(3, TILL, "b", 30)
    assert signs(TILL, three) == numbers(TILL, three)
    assert signs(TILL, into(3, TILL, "b", 29)) == []
    assert signs(TILL, [*on(date(2026, 9, 29), three[:1]), *three[1:]]) == []  # not each of them
    for count in (4, 5):  # the same fees twice a month are as many lines
        assert signs(TILL, into(count, TILL, "b", 30)) == []
    # In a quarter it stands for its own month, or for all of them if it is dated the last day.
    july, end_of_july, end_of_august = later(TILL, month=7), date(2026, 7, 31), date(2026, 8, 31)
    assert signs(july, on(end_of_july, three), period=QUARTER) == numbers(TILL, three)
    assert signs(july, on(end_of_august, three), period=QUARTER) == []
    assert signs(july, three, period=QUARTER) == numbers(TILL, three)
    both = [*on(end_of_july, three[:1]), *on(end_of_august, three[1:])]
    assert signs(july, both, period=QUARTER) == numbers(TILL, three)


def test_the_total_of_a_till_is_booked_on_any_day() -> None:
    """It stands for the month up to that day."""
    two = into(2, TILL, "b", 29)
    assert signs(TILL, two) == numbers(TILL, two)
    assert signs(TILL, [*two, sale("s", day=20)]) == numbers(TILL, two)
    assert signs(TILL, into(2, TILL, "b", 28, days=2)) == []  # on two days
    assert signs(TILL, into(3, TILL, "b", 29)) == []  # more than half as many lines
    assert signs(TILL[:3], into(1, TILL[:3], "b", 29)) == []  # of three bills
    assert signs(later(TILL, month=8), two, period=QUARTER) == []  # of the month before
    assert signs(later(TILL, 2), into(2, TILL, "b", 2)) == []  # of bills that came after it


# d2: the supply type.


def test_only_the_largest_supply_type_of_the_others_counts() -> None:
    """A few exempt sales that happen to come to the same say nothing."""
    exempt = [bill(f"e{x}", f"{x}.00", 2, supply_type="Exempted") for x in (40, 60)]
    same = into(2, exempt, "s", 2, supply_type="Nil Rated")  # one type with Exempted: row 3.1(c)
    more = bill("o", "900.00", 3)
    assert signs([*TILL, *exempt], [*same, more]) == []
    assert signs(exempt, [*same, more]) == numbers(exempt, same)  # of these it is the largest


@pytest.mark.parametrize("supply", ["Exempted", "Taxable"])
def test_two_supply_types_that_come_to_the_same_are_both_the_largest(supply: str) -> None:
    even = [bill("Exempted", "300.00", 5, supply_type="Exempted"), bill("Taxable", "300.00", 5)]
    same = into(2, [x for x in even if x.supply_type == supply], "s", 5, supply_type=supply)
    larger = bill("o", "5000.00", 5, supply_type="Non-GST")
    assert signs(even, [*same, larger]) == [[supply], ["s0", "s1"]]


def test_the_largest_supply_type_is_that_of_the_lines_that_are_added_up_whatever_the_sign() -> None:
    to_firms = sale("f", "9000.00", 4, supply_type="Zero Rated")
    larger = bill("o", "5000.00", 4, supply_type="Zero Rated")
    books = into(2, TILL, "b", 4)
    assert signs([to_firms, *TILL], [*books, larger]) == numbers(TILL, books)
    whole = into(2, [sale("a"), *TILL], "b", 4)  # here all lines of the till are added up
    assert signs([sale("a"), *TILL], [*whole, larger, OWN]) == numbers([sale("a"), *TILL], whole)
    assert signs([to_firms, sale("a"), *TILL], [*whole, larger, OWN]) == []
    # More was returned than sold.
    returned, exempt = bills("r", 700, 800, 900), bill("e", "900.00", 3, supply_type="Exempted")
    notes, booked = (
        [replace(x, document_type="Credit Note") for x in lines]
        for lines in (returned, into(2, returned, "b", 3))
    )
    assert signs([*notes, exempt], [*booked, larger]) == numbers(notes, booked)


# d3: the same.


@pytest.mark.parametrize(
    ("mine", "theirs", "most"),
    [
        (1, 20, "5.00"),
        (1, 40, "10.00"),  # 0.25 for each bill where one side can be the total of the other
        (20, 40, "10.00"),  # half as many
        (21, 40, "5.00"),
        (39, 40, "5.00"),
        (40, 40, "10.00"),  # or its copy
        (400, 700, "7.00"),  # else 0.01 for each
    ],
)
def test_how_far_the_same_totals_may_differ(mine: int, theirs: int, most: str) -> None:
    many = [bill(f"m{n}", f"{1000 + n}.00", 1 + n % 9) for n in range(theirs)]
    less = into(mine, many, "l", 1, days=9)
    for sign in ("", "-"):
        assert of(many, off(f"{sign}{most}", less)).concerned == (0, 1)
        assert of(many, off(f"{sign}{Decimal(most) + Decimal('0.01')}", less)).concerned == ()


# d4: credit notes, and nothing.


def test_a_credit_note_takes_away() -> None:
    till = [*TILL, bill("n", "150.00", 3, document_type="Credit Note")]
    books = into(2, till, "b", 3)
    assert signs(till, books) == numbers(till, books)
    assert signs(till, into(2, TILL, "b", 3)) == []


def test_nothing_is_no_total() -> None:
    nothing = [replace(NOTHING[0], number=f"n{n}") for n in range(4)]
    assert signs(nothing, later([replace(x, number=f"m{x.number}") for x in nothing[:2]], 1)) == []
    little = [replace(x, amounts=amounts("1.00", "0", "0", "0", "0")) for x in nothing]
    books = into(2, little, "b", 3)
    assert signs(little, books) == numbers(little, books)
    assert signs(little, [replace(x, amounts=NOTHING[0].amounts) for x in books]) == []  # though within 5.00
    returned = [replace(x, document_type="Credit Note") for x in later(TILL, 1)]
    assert signs(little, TILL, returned) == []  # two that come to nothing together
    # A register that adds nothing does not make four lines of three.
    till = [sale("f", "5000.00", 2), *TILL[:2]]
    assert signs(till, NOTHING, [*into(2, till, "b", 3), OWN]) == []


# d5: several others.


def test_several_registers_together_come_to_one() -> None:
    both, all_three = into(2, [*TILL, *SECOND], "b", 4), into(2, [*TILL, *SECOND, *THIRD], "b", 4)
    assert signs(TILL, SECOND, both) == numbers(TILL, SECOND, both)
    assert signs(TILL, SECOND, THIRD, all_three) == numbers(TILL, SECOND, THIRD, all_three)
    # And no register that has nothing to do with it.
    assert signs(TILL, SECOND, THIRD, both) == numbers(TILL, SECOND, both)
    assert signs(TILL, SECOND, all_three) == signs(TILL, THIRD, both) == []
    assert signs(TILL, later(SECOND, 9), both) == []  # each has a day in common with the one


def test_several_registers_have_no_document_in_common() -> None:
    one_twice = into(2, [*MONTH, *PARTS[1]], "b", 5)
    assert signs(MONTH, *PARTS, one_twice) == []
    other = [replace(PARTS[1][0], number="other", customer=B)]
    assert signs(MONTH, other, one_twice) == numbers(MONTH, other, one_twice)


def test_a_set_says_nothing_more_if_a_smaller_one_in_it_comes_to_the_same() -> None:
    books = into(2, TILL, "b", 4)
    little = [replace(NOTHING[0], amounts=amounts("1.00", "0", "0", "0", "0"))]
    assert signs(TILL, books, little) == numbers(TILL, books)  # with it they are within 5.00 too
    # Two sets of which none is in the other.
    third, fourth = bills("x", 400, 600, 700, 800), bills("y", 600, 800, 900, 1200)
    both = into(2, [*TILL, *SECOND], "b", 4)
    assert signs(TILL, SECOND, third, fourth, both) == numbers(TILL, SECOND, third, fourth, both)


# d7: how many.

TILLS = [bills(chr(97 + n), 2**n, 3 * 2**n + 200 * n + 7, 11 + 40 * n * n, 5) for n in range(10)]


@pytest.mark.parametrize("count", [8, 9, 10])
def test_up_to_eight_others_are_looked_at_in_every_set(count: int) -> None:
    for some in (1, 2, 4, count - 2, count - 1, count):
        several = TILLS[count - some : count]
        books = into(2, [x for lines in several for x in lines], "B/", 4)
        looked_at = count == 8 or some in (1, count - 1, count)
        assert signs(*TILLS[:count], books) == (numbers(*several, books) if looked_at else []), some


@pytest.mark.parametrize("count", [0, 1, 2, 7, 8, 9, 12])
def test_every_set_has_what_its_registers_come_to(count: int) -> None:
    """The sets are worked out from one another (ISS-0124), and here each is added up. One of the others has nothing there."""
    others = {
        3 * n + 1: None if n == 1 else sales_signs._Sum((n, -7 * n, n**2, 5 - n, 2**n), tuple(range(n)))
        for n in range(count)
    }
    expected = []
    for size in range(1, count + 1) if count <= 8 else (1, count - 1, count):
        for some in combinations(others, size):
            sums = [x for i in some if (x := others[i])]
            columns = [sum(x.amounts[n] for x in sums) for n in range(5)]
            expected.append((sum(1 << i for i in some), sum(len(x.places) for x in sums), *columns))
    assert sorted(sales_signs._sets(others)) == sorted(expected)


def test_the_time_does_not_grow_with_the_cube_of_the_registers() -> None:
    """Two hundred shops with two bills of 0.01 on one day, whose IGST fits no other's. Counted is the time this process
    computes: some 0.4 seconds, and 18 if all registers of each set are added up (ISS-0124)."""
    registers = [
        [bill(f"{x}{n}", amounts=amounts("0.01", f"{n}000", *"000")) for x in "ab"] for n in range(1, 201)
    ]
    others = [((1 << 200) - 1) ^ (1 << n) for n in range(200)]
    began = time.process_time()
    assert sales_signs.signs(registers, others, SEPTEMBER) == set()
    assert time.process_time() - began < 5.0


def test_only_the_others_that_can_be_meant_are_counted() -> None:
    books = into(2, [x for lines in TILLS[:4] for x in lines], "B/", 4)
    assert signs(*TILLS[:8], [bill("z", "5000.00", 3)], books) == []
    # Not without a day in common, nor with nothing to add.
    for no_other in ([bill("z", "5000.00", 20)], NOTHING):
        assert signs(*TILLS[:8], no_other, books) == numbers(*TILLS[:4], books)


# d8: customers.


def test_two_branches_with_the_same_total_have_other_customers() -> None:
    fees = [sale("a", "100.00", 1, A), sale("b", "200.00", 2, B), sale("c", "300.00", 3, C)]

    def same(*other: tuple[str, str]) -> bool:
        lines = [sale(f"o{n}", taxable, 4 - n, who) for n, (taxable, who) in enumerate(other)]
        found = signs(fees, lines)
        assert found in ([], numbers(fees, lines))
        return bool(found)

    assert same(("300.00", C), ("200.00", B), ("100.00", A))
    assert not same(("300.00", A), ("200.00", C), ("100.00", B))
    # Half of the customers on the side that names fewer.
    assert same(("300.00", A), ("200.00", B), ("100.00", A))
    assert not same(("300.00", D), ("200.00", C), ("100.00", A))
    assert not same(("300.00", D), ("200.00", D), ("100.00", D))
    # They may be off by as much as the totals.
    assert same(("300.00", D), ("195.00", B), ("105.00", A))
    assert not same(("300.00", D), ("194.99", B), ("105.01", A))
    # Only one side names customers.
    assert same(("300.00", ""), ("200.00", "URP"), ("100.00", ""))
    # One whom the other side does not name is not the same, however little it is.
    little, other = [sale("d", "3.00", 1, D), fees[1]], [sale("x", "3.00", 2, A), sale("y", "200.00", 3, C)]
    assert signs(little, other) == []
    # Each register is asked by itself.
    other = [sale(f"x{n}", f"{n}00.00", 4 - n, D) for n in (1, 2, 3)]
    alike = [sale(f"o{n}", f"{n}00.00", day, who) for n, day, who in ((1, 3, A), (2, 1, B), (3, 2, C))]
    assert signs(fees, other, alike) == numbers(fees, alike)
    # If that one customer is the client itself, it is none: only one side names customers.
    own = [replace(x, own_gstin=D) for x in other]
    assert signs(fees, own) == numbers(fees, own)


def test_a_customer_has_what_all_lines_come_to() -> None:
    fees = [sale("a", "100.00", 1, A), sale("b", "500.00", 2, B)]
    lines = [
        sale("x", "80.00", 2, A),
        sale("y", "120.00", 3, A, supply_type="Zero Rated", amounts=amounts("120.00", "0", "0", "0", "0")),
        sale("z", day=2, document_type="Credit Note", amounts=amounts("100.00", "0", "0", "0", "0")),
        sale("w", "500.00", 3, C),
    ]
    assert signs(fees, lines) == numbers(fees, lines)
    assert signs(fees, lines[:2], lines[2:]) == numbers(fees, lines[:2], lines[2:])  # of several registers


def test_the_customers_of_several_registers_together() -> None:
    fees = [sale("a", "100.00", 1, A), sale("b", "200.00", 2, B), bill("c", "50.00", 3)]
    # B, who bought as much, is on one of the two.
    one, other = [sale("x", "90.00", 2, A), sale("y", "60.00", 3, A)], [sale("z", "200.00", 3, B)]
    assert signs(fees, one, other) == numbers(fees, one, other)
    assert signs(fees, one, [replace(x, customer=C) for x in other]) == []
    # The two name one of three customers: theirs is the side that names fewer.
    fees[2] = replace(fees[2], customer=C)
    one, other = [sale("x", "100.00", 2, A), bill("y", "50.00", 2)], [bill("z", "200.00", 3)]
    assert signs(fees, one, other) == numbers(fees, one, other)


@pytest.mark.parametrize(
    ("more", "taxable", "exempt"),
    [("5.00", True, True), ("5.01", True, False), ("10.00", True, False), ("10.01", False, False)],
)
def test_how_far_a_customer_may_be_off_is_asked_for_each_supply_type(
    more: str, taxable: bool, exempt: bool
) -> None:
    """0.25 for each line that is added up: 10.00 of forty bills, and 5.00, the least, of four."""

    def register(tag: str, *sizes: int) -> tuple[list[SalesLine], list[SalesLine]]:
        many = [bill(f"{tag}{n}", f"{sizes[n % 2]}.00", 1 + n % 28) for n in range(40)]
        return many, [
            bill(f"{tag}e{n}", f"{sizes[n % 2]}0.00", 1 + n, supply_type="Exempted") for n in range(4)
        ]

    till, books = register("t", 100, 100), register("b", 90, 110)
    customers = [sale("x", str(700 + Decimal(more)), 2, A), sale("y", "50.00", 3, C)]
    found = signs([*till[0], *till[1], sale("a", "700.00", 1)], [*books[0], *books[1], *customers])
    named = [[*(one if taxable else []), *(other if exempt else [])] for one, other in (till, books)]
    assert found == (numbers(*named) if taxable else [])


@pytest.mark.parametrize(
    ("who", "taxable", "same"),
    [(A, "700.00", True), (A, "705.00", True), (A, "705.01", False), (B, "700.00", False)],
)
def test_the_customers_are_asked_where_only_sales_to_consumers_are_compared(
    who: str, taxable: str, same: bool
) -> None:
    till, books = [sale("a", "700.00", 1), *TILL], into(2, TILL, "b", 4)
    more = [sale("x", taxable, 2, who), sale("y", "50.00", 3, C)]
    assert signs(till, [*books, *more]) == (numbers(TILL, books) if same else [])


# -- e: lines that are totals --------------------------------------------------------------------------

# The books have a sale to a consumer beside them, and one to a customer whom no till has.
BESIDE = [bill("o", "7000.00", 9), OWN]


def booked(lines: Iterable[SalesLine], day: int = 4, tag: str = "cash", **more: Any) -> list[SalesLine]:
    """What ``lines`` come to in one line."""
    return into(1, lines, tag, day, **more)


def test_the_cash_line_of_a_till_beside_other_sales() -> None:
    till, line = [sale("a", "900.00", 2), *TILL], booked(TILL)
    assert signs(till, [*line, *BESIDE]) == numbers(TILL, line)
    whole = booked(till)
    assert signs(till, [*whole, *BESIDE]) == numbers(till, whole)  # with its bills to firms
    for name in FIVE:
        for by, same in (("5.00", True), ("-5.00", True), ("5.01", False), ("-5.01", False)):
            found = signs(till, [*off(by, line, name), *BESIDE])
            assert found == (numbers(TILL, line) if same else []), (name, by)
    # Alike but for its tax.
    alike = bill("alike", "997.00", 4, amounts=amounts("997.00", "0", "90.00", "90.00", "0"))
    assert signs(till, [alike, *line, *BESIDE]) == numbers(TILL, line)
    assert signs([sale("a"), *TILL[:3]], [*booked(TILL[:3], 3), *BESIDE]) == []  # of three bills
    assert signs(till, [*(replace(x, customer=D) for x in line), *BESIDE]) == []  # an invoice to a firm
    for none in NOBODY:
        assert signs(till, [*(replace(x, **none) for x in line), *BESIDE]) == numbers(TILL, line), none


def test_the_supply_type_of_a_line_that_is_a_total() -> None:
    till = [sale("a", "9000.00", 2), *(replace(x, supply_type="Exempted") for x in TILL)]
    for supply, same in (("Exempted", True), ("Nil Rated", True), ("Non-GST", False), ("Taxable", False)):
        line = booked(TILL, supply_type=supply)
        assert signs(till, [*line, *BESIDE]) == (numbers(TILL, line) if same else []), supply
    # It need not be the largest, also of the sales to consumers.
    line = booked(TILL)
    large = bill("e", "9000.00", 4, supply_type="Exempted")
    assert signs([sale("a"), *TILL, large], [*line, *BESIDE]) == numbers(TILL, line)


def test_how_far_a_line_may_be_off_the_total() -> None:
    many = [bill(f"m{n}", f"{100 + n}.00", 1 + n % 9) for n in range(40)]
    for by, same in (("10.00", True), ("-10.00", True), ("10.01", False), ("-10.01", False)):  # 0.25 for each
        line = off(by, booked(many, 9))
        assert signs([sale("a"), *many], [*line, *BESIDE]) == (numbers(many, line) if same else []), by


@pytest.mark.parametrize(
    ("day", "same"),
    [
        (date(2026, 7, 4), True),  # of the last bill
        (date(2026, 7, 31), True),  # the last of a month
        (date(2026, 8, 31), True),
        (date(2026, 9, 30), True),
        (date(2026, 7, 3), False),
        (date(2026, 7, 5), False),
        (date(2026, 8, 30), False),
    ],
)
def test_the_day_of_a_line_that_is_a_total(day: date, same: bool) -> None:
    till, line = later(TILL, month=7), on(day, booked(TILL))
    assert signs([sale("a"), *till], [*line, *BESIDE], period=QUARTER) == (
        numbers(TILL, line) if same else []
    )


def test_no_bill_is_later_than_the_line_that_is_the_total() -> None:
    till, line = later(TILL, month=8), on(date(2026, 7, 31), booked(TILL))
    assert signs([sale("a"), *till], [*line, *BESIDE], period=QUARTER) == []


def test_a_line_that_is_a_total_can_be_less_than_nothing() -> None:
    returned = [replace(x, document_type="Credit Note") for x in TILL]
    line = booked(TILL)
    note = [replace(x, document_type="Credit Note") for x in line]
    assert signs([sale("a"), *returned], [*note, *BESIDE]) == numbers(TILL, line)
    assert signs([sale("a"), *returned], [*line, *BESIDE]) == []
    mixed = [*SECOND, *returned]
    assert signs([sale("a"), *mixed], [*booked(mixed), *BESIDE]) == numbers(mixed, line)
    # Nothing is no total here either.
    little = [replace(x, amounts=amounts("1.00", "0", "0", "0", "0")) for x in TILL]
    nothing = [replace(x, amounts=NOTHING[0].amounts) for x in line]
    assert signs([sale("a"), *little], [*booked(little), *BESIDE]) == numbers(TILL, line)
    assert signs([sale("a"), *little], [*nothing, *BESIDE]) == []
    # Nor are two registers that come to nothing together.
    assert signs(TILL, later(returned, 1), [*booked(little, 5), *BESIDE]) == []
    # A tax without a taxable value is not nothing.
    tax = [replace(x, amounts=amounts("0", "0", "9.00", "9.00", "0")) for x in TILL]
    assert signs([sale("a"), *tax], [*booked(tax), *BESIDE]) == numbers(TILL, line)


def test_a_line_for_each_of_several_tills_or_for_some_together() -> None:
    each = [
        line for tag, x in (("t", TILL), ("u", SECOND), ("v", THIRD)) for line in booked(x, tag=f"={tag}")
    ]
    assert signs(SECOND, [*each, *BESIDE]) == numbers(SECOND, each[1:2])
    assert signs(TILL, SECOND, THIRD, [*each, *BESIDE]) == numbers(TILL, SECOND, THIRD, each)
    both = booked([*TILL, *SECOND])
    assert signs(TILL, SECOND, THIRD, [*both, *BESIDE]) == numbers(TILL, SECOND, both)
    # Each line by itself, so the total of the one says nothing of that of both.
    assert signs(TILL, SECOND, [each[0], *both, *BESIDE]) == numbers(TILL, SECOND, [each[0], *both])
    # Four bills on two registers; the line has the date of the last of them.
    one, other = TILL[:3], TILL[3:]
    for day, same in ((4, True), (30, True), (3, False), (5, False)):
        line = booked(TILL, day)
        assert signs(one, other, [*line, *BESIDE]) == (numbers(one, other, line) if same else []), day
    # Of these, and not of any other.
    assert signs(TILL, [bill("z", "33.00", 6)], [*booked(TILL, 6), *BESIDE]) == []


def test_several_lines_that_are_near_to_several_tills() -> None:
    each = [*booked(TILL, tag="=t"), *booked(SECOND, tag="=u")]
    little = [replace(NOTHING[0], amounts=amounts("1.00", "0", "0", "0", "0"))]
    # Both lines are within 5.00 of the till, and of the till with a little more: that says nothing more of either.
    near = [each[0], *off("3.00", booked(TILL, tag="near"))]
    assert signs(TILL, little, [*near, *BESIDE]) == numbers(TILL, near)
    # Nor of any line if each has its own till.
    assert signs(TILL, SECOND, little, [*each, *BESIDE]) == numbers(TILL, SECOND, each)
    # A line can be the total of two tills in two ways: then all three are named.
    other = later((replace(x, number=f"o{x.number}") for x in TILL), 10)  # as much, without a day in common
    line = booked([*TILL, *SECOND], 30)
    assert signs(TILL, SECOND, other, [*line, *BESIDE]) == numbers(TILL, SECOND, other, line)


def test_several_tills_with_one_total_have_no_document_in_common_and_each_adds_something() -> None:
    assert signs(MONTH, *PARTS, [*booked([*MONTH, *PARTS[1]], 5), *BESIDE]) == []
    little = [replace(NOTHING[0], amounts=amounts("1.00", "0", "0", "0", "0"))]
    assert signs(TILL, little, [*booked(TILL), *BESIDE]) == numbers(TILL, booked(TILL))
    assert signs(TILL[:3], NOTHING, [*booked(TILL[:3], 3), *BESIDE]) == []  # that would be four lines


def test_how_many_tills_are_looked_at_for_a_line() -> None:
    tills = TILLS[:9]
    early = [later(tills[0], 5), *tills[1:]]  # with a bill that is later than the line, so it cannot be meant
    for some in (1, 2, 4, 7, 8, 9):
        line = booked([x for till in tills[9 - some :] for x in till])
        found = numbers(*tills[9 - some :], line)
        assert signs(*tills, [*line, *BESIDE]) == (found if some in (1, 8, 9) else []), some
        assert signs(*early, [*line, *BESIDE]) == (found if some < 9 else []), some


# Two bills on each of five days.
DAILY = [bill(f"d{day}{x}", f"{100 * day + n}.00", day) for day in range(10, 15) for n, x in enumerate("ab")]


def by_day(lines: Iterable[SalesLine]) -> list[SalesLine]:
    """The takings of each day in one line."""
    days = groupby(sorted(lines, key=attrgetter("date")), key=attrgetter("date"))
    return [line for day, x in days for line in booked(x, day.day, f"day{day.day}-")]


def test_a_line_for_each_days_takings_beside_other_sales() -> None:
    till, days = [sale("a"), *DAILY], by_day(DAILY)
    assert signs(till, [*days, *BESIDE]) == numbers(DAILY, days)
    assert signs(till, [*days[1:], *BESIDE]) == numbers(DAILY[2:], days[1:])
    assert signs(till, [*days[2:], *BESIDE]) == []  # three days
    # With the bills to firms.
    whole = [*DAILY, *(sale(f"f{day}", day=day, customer=C) for day in range(10, 15))]
    assert signs(whole, [*by_day(whole), *BESIDE]) == numbers(whole, by_day(whole))
    assert signs(whole, [*days, *BESIDE]) == numbers(DAILY, days)
    # On its own day, in its supply type, and off by no more than 5.00.
    assert signs(till, [*later(days, 1), *BESIDE]) == []
    four = [*days[1:], *BESIDE]
    assert signs(till, [replace(four[0], supply_type="Exempted"), *four[1:]]) == []
    for name in FIVE:
        for by, same in (("5.00", True), ("-5.00", True), ("5.01", False)):
            found = signs(till, [*off(by, days[1:], name), *BESIDE])
            assert found == (numbers(DAILY[2:], days[1:]) if same else []), (name, by)


def test_how_far_a_line_may_be_off_the_takings_of_the_day() -> None:
    many = [bill(f"m{day}/{n}", f"{100 + n}.00", day) for day in range(11, 15) for n in range(40)]
    for by, same in (("10.00", True), ("-10.00", True), ("10.01", False)):  # 0.25 for each bill
        days = off(by, by_day(many))
        assert signs([sale("a"), *many], [*days, *BESIDE]) == (numbers(many, days) if same else []), by


def test_on_which_days_a_line_is_the_total_of_the_day() -> None:
    """If the till has two bills or more, and more than the books have lines to consumers in that supply type."""
    till, four = [sale("a"), *DAILY], [*by_day(DAILY)[1:], *BESIDE]
    single = into(1, DAILY[-2:], "single", 14)
    assert signs([*till[:-2], *single], four) == []
    more = bill("more", "77.00", 14)
    assert signs(till, [*four, more]) == []
    found = numbers(DAILY[2:], four[:4])
    for other in (
        replace(more, customer=B),
        replace(more, supply_type="Exempted"),
        replace(more, date=date(2026, 9, 9)),
    ):
        assert signs(till, [*four, other]) == found
    third = bill("third", "88.00", 14)
    three = by_day([*DAILY, third])[1:]
    assert signs([*till, third], [*three, *BESIDE, more]) == numbers([*DAILY[2:], third], three)


def test_the_takings_of_several_tills_by_day() -> None:
    days = by_day(DAILY)[1:]
    halves = DAILY[2:6], DAILY[6:]  # the 11th and 12th, and the 13th and 14th
    assert signs(*halves, THIRD, [*days, *BESIDE]) == numbers(*halves, days)
    other = [bill(f"x{day}", f"{7 * day}.00", day) for day in range(11, 15)]
    both = by_day([*DAILY[2:], *other])
    assert signs(DAILY[2:], other, THIRD, [*both, *BESIDE]) == numbers(DAILY[2:], other, both)
    # The smallest set, and none of which two have a document in common.
    little = [bill("w", day=12, amounts=amounts("1.00", "0", "0", "0", "0"))]
    assert signs(DAILY[2:], little, [*days, *BESIDE]) == numbers(DAILY[2:], days)
    shared = [[sale("k", day=5), *half] for half in halves]
    assert of(*shared, [*days, *BESIDE]).concerned == (0, 1)


def test_what_comes_to_nothing_on_a_day() -> None:
    """A bill and its credit note are two lines of that day; a register with nothing else on these days adds nothing."""
    till = [*DAILY[2:8], *into(1, DAILY[8:], "single", 14)]
    pair = [bill("i", day=14), bill("c", day=14, document_type="Credit Note")]
    second = [bill("x", "55.00", 13), *pair]
    days = by_day([*till, *second])
    assert signs(till, second, [*days, *BESIDE]) == numbers(till, second, days)
    for nothing in (
        pair,
        [*pair, bill("y", "3.00", 9)],
    ):  # the books have a line of the 9th, but for another amount
        assert signs(till, nothing, [*by_day(till), *BESIDE]) == []


def test_how_many_tills_are_looked_at_for_each_day() -> None:
    tills = [
        [
            bill(f"{chr(97 + n)}{day}{x}", f"{10 * 2**n + day + x}.00", day)
            for day in range(11, 15)
            for x in range(2)
        ]
        for n in range(9)
    ]
    early = [later(tills[0], -6), *tills[1:]]  # without a line on any of the days, so it cannot be meant
    for some in (1, 2, 4, 7, 8, 9):
        days = by_day(x for till in tills[9 - some :] for x in till)
        found = numbers(*tills[9 - some :], days)
        assert signs(*tills, [*days, *BESIDE]) == (found if some in (1, 8, 9) else []), some
        assert signs(*early, [*days, *BESIDE]) == (found if some < 9 else []), some
    # Each of several has a line on one of the days that show it.
    days, others = by_day(DAILY)[1:], [[bill(f"n{n}", f"{n}00.00", 9)] for n in range(1, 8)]
    assert signs(DAILY[2:6], DAILY[6:], *others[1:], [*days, *BESIDE]) == numbers(DAILY[2:6], DAILY[6:], days)
    assert signs(DAILY[2:6], DAILY[6:], *others, [*days, *BESIDE]) == []
