"""Signs that a sale stands on more than one sales register, under two numbers or in another form (ISS-0105).

Registers without a common document are added up as separate sales. If one of these signs says that they may have a sale
in common all the same, there is no figure: the files do not show whether it is one sale or two. So a sign never decides
which register is right, and never changes one figure into another.

This is item 6 of the contract, tests/scenarios/in/test_sales_registers_in.py; the letters and numbers below are its own.

- **a to c, the same lines** (:func:`_same_lines`), of two registers: numbers that a spreadsheet makes of one (0041 and
  41); the same line for the same registered customer; half of the lines of the shorter register.
- **d, the same totals** (:func:`_same_totals`): one register comes to as much as another one, or as several others
  together. So do the books beside the bills of a till, and one month out of two programs that date it differently.
- **e, lines that are totals**, in books that have other sales to consumers as well: the cash line of a till
  (:func:`_totals_of_all`), or a line for each day's takings (:func:`_totals_of_days`).

Registers, and sets of them, are the bits of an int: ``1 << 3`` is the fourth. Money is in whole paisa.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from calendar import monthrange
from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cached_property, reduce
from itertools import combinations, repeat
from math import inf
from operator import attrgetter, or_, sub
from typing import Literal

from app.returns.sales_register import SalesLine, without_first_zeros

Period = tuple[date, date]  # its first day and its last
Place = tuple[int, int]  # a line: its register, and its place there
# Which lines of a register are added up: all, or those without a customer's GSTIN; of which supply type, "" for every one.
Added = tuple[Literal["all", "no GSTIN"], str]
# Lines that were added up: of which registers, which lines of theirs, and of which date, None for every one.
Part = tuple[int, Added, date | None]
# What d and e find: lines that are totals, and the lines that were added up.
Found = tuple[list[Place], list[Part]]

# Totals are the same if they differ by no more than this, or by this for each line where one side can be a total or a copy
# of the other (d3): tills cut the tax off on every article, and shops round a bill to the full rupee.
ROUNDING, ROUNDING_OF_A_LINE = 500, 25
A_TOTAL_OF = 4  # as many lines, or more, can have their total in fewer lines somewhere else (d iii, d1, e1)
EVERY_SET = 8  # of so many other registers every set is looked at: 255 for each register (d7)
DATES = 4  # on so many dates it is not by chance that a line comes to the takings of the day (e2)

_SPACES = re.compile(r"\s+")
_five = attrgetter("taxable_value", "igst", "cgst", "sgst", "cess")


def _amounts(line: SalesLine) -> tuple[Decimal, ...]:
    """Its five amounts. A credit note takes away, as in the table (d4)."""
    amounts: tuple[Decimal, ...] = _five(line.amounts)
    return tuple([-x for x in amounts]) if line.document_type == "Credit Note" else amounts


def _supply_type(line: SalesLine) -> str:
    """Nil Rated and Exempted are one: both are row 3.1(c), and two programs may not agree which a sale is."""
    return "Exempted" if line.supply_type == "Nil Rated" else line.supply_type


def _bare_number(line: SalesLine) -> Hashable:
    """Its document, the number without spaces and without the zeros a group of digits begins with."""
    return (line.document_type, without_first_zeros(_SPACES.sub("", line.compared_number)))


def _sold(line: SalesLine) -> Hashable:
    """What is compared of two lines under different numbers. The place of supply is not: two programs may write it in two
    ways, and also what stands for no GSTIN."""
    customer = line.customer if line.registered_customer else ""
    return (line.document_type, line.date, customer, _supply_type(line), line.amounts)


def _ends_a_month(day: date) -> bool:
    return day.day == monthrange(day.year, day.month)[1]


def _can_be_total(few: float, many: float) -> bool:
    """Whether ``few`` lines can be the total of ``many``."""
    return many >= A_TOTAL_OF and 2 * few <= many


def _each(registers: int) -> Iterator[int]:
    while registers:
        yield (registers & -registers).bit_length() - 1
        registers &= registers - 1


@dataclass(frozen=True)
class _Sum:
    """Lines of one register, by their places, and the five amounts that they come to."""

    amounts: tuple[int, ...]
    places: tuple[int, ...]


@dataclass(frozen=True)
class _Total(_Sum):
    """All lines of a kind on a register, which stands for the days from its ``first`` line to its ``last``."""

    latest: date  # of the lines that were added up
    first: date
    last: date
    month: date  # the first day of their month if they all have one date, else ``first``
    whole: date  # that of their months, or of the period, if each is dated the last day of a month, else ``first``

    def since(self, lines: float) -> date:
        """The first day that it stands for, beside so many lines on the other side: the total of a month, a quarter or a
        till is booked on its last day (d1)."""
        mine = len(self.places)
        first = self.whole if mine < lines else self.first
        return min(first, self.month) if _can_be_total(mine, lines) else first

    def has_a_day_in_common_with(self, other: _Total, lines: float = inf) -> bool:
        """``other`` is on the other side, alone or with more: there are ``lines`` on that side."""
        return self.since(lines) <= other.last and other.since(len(self.places)) <= self.last


class _Register:
    """One register as it is compared. A line is known by its place in ``lines``."""

    def __init__(
        self, lines: Sequence[SalesLine], apart: int, period: Period, known: dict[Hashable, int]
    ) -> None:
        """``known`` has the int of everything that a line said so far, on any register."""
        self.lines = lines
        self.apart = apart  # the registers that have no document in common with this one
        self._period = period
        self._known = known
        self._customers_off: dict[int, float] = {}

    # What a to c compare.

    def _ints(self, values: Iterable[Hashable]) -> list[int]:
        known = self._known
        return [known.setdefault(value, len(known)) for value in values]

    @cached_property
    def numbers(self) -> list[int]:
        return self._ints(map(_bare_number, self.lines))

    @cached_property
    def distinct_numbers(self) -> frozenset[int]:
        return frozenset(self.numbers)

    @cached_property
    def sold(self) -> list[int]:
        return self._ints(map(_sold, self.lines))

    @cached_property
    def sold_to_registered(self) -> frozenset[int]:
        return frozenset(sold for sold, x in zip(self.sold, self.lines, strict=True) if x.registered_customer)

    @cached_property
    def how_often(self) -> Counter[int]:
        return Counter(self.sold)

    # What d and e compare.

    def sum_of(self, places: Iterable[int]) -> tuple[int, ...]:
        """The five amounts of these lines."""
        columns = zip(*(_amounts(self.lines[place]) for place in places), strict=True)
        return tuple(int(100 * sum(column)) for column in columns)

    @cached_property
    def taxable(self) -> list[int]:
        """The taxable value of each line."""
        return [int(100 * _amounts(line)[0]) for line in self.lines]

    @cached_property
    def days(self) -> dict[Added, dict[date, _Sum]]:
        """What the lines of a supply type come to on each date."""
        places: dict[tuple[str, date, bool], list[int]] = defaultdict(list)
        for place, line in enumerate(self.lines):
            places[_supply_type(line), line.date, line.registered_customer].append(place)
        found: dict[Added, dict[date, _Sum]] = defaultdict(dict)
        for (supply, day, registered), lines in places.items():
            x = _Sum(self.sum_of(lines), tuple(lines))
            if not registered:
                found["no GSTIN", supply][day] = x
            y = found["all", supply].get(day)
            found["all", supply][day] = (
                _Sum(_together([x.amounts, y.amounts]), x.places + y.places) if y else x
            )
        return dict(found)

    @cached_property
    def totals(self) -> dict[Added, _Total]:
        """What its lines come to, but for what comes to nothing."""
        everything = [x for (which, _), days in self.days.items() if which == "all" for x in days.items()]
        first, last = min(day for day, _ in everything), max(day for day, _ in everything)

        def total(days: Iterable[tuple[date, _Sum]]) -> _Total:
            dates, sums = zip(*days, strict=True)
            month = whole = first
            if len(set(dates)) == 1:
                month = min(first, dates[0].replace(day=1))
            if all(map(_ends_a_month, dates)):
                begins, ends = self._period
                whole = begins if ends in dates else min(first, min(dates).replace(day=1))
            places = tuple(place for x in sums for place in x.places)
            return _Total(_together(x.amounts for x in sums), places, max(dates), first, last, month, whole)

        found = {added: total(days.items()) for added, days in self.days.items()}
        found["all", ""] = total(everything)
        return {added: x for added, x in found.items() if any(x.amounts)}

    @cached_property
    def by_customer(self) -> Counter[str]:
        """The taxable value of each customer with a GSTIN."""
        found: Counter[str] = Counter()
        for line, taxable in zip(self.lines, self.taxable, strict=True):
            if line.registered_customer:
                found[line.customer] += taxable
        return found

    def customers_are_off_by(self, registers: int, others: Iterable[_Register]) -> float:
        """The least rounding with which half or more of the customers on the side that names fewer, if it names any,
        bought as much on the other side (d8). That side is ``others``, as bits ``registers``. Two branches with the same
        few prices can come to the same total, but hardly with the same customers."""
        if registers not in self._customers_off:  # which is asked for each supply type
            ours, theirs = self.by_customer, [other.by_customer for other in others]
            names = set[str]().union(*theirs)
            both = ours.keys() & names
            values = map(sum, zip(*(map(x.get, both, repeat(0)) for x in theirs), strict=True))
            off = [0, *sorted(abs(ours[gstin] - x) for gstin, x in zip(both, values, strict=True))]
            half = (min(len(ours), len(names)) + 1) // 2
            self._customers_off[registers] = off[half] if half < len(off) else inf
        return self._customers_off[registers]

    @cached_property
    def without_gstin(self) -> dict[str, dict[date, _Lines]]:
        """The lines without a customer's GSTIN, by supply type and date."""
        return {
            supply: {day: _Lines(self, x.places) for day, x in days.items()}
            for (which, supply), days in self.days.items()
            if which == "no GSTIN"
        }


def signs(registers: Sequence[Sequence[SalesLine]], apart: Sequence[int], period: Period) -> set[Place]:
    """The lines that are perhaps one sale and perhaps two. ``registers`` have at least one line each, dated in ``period``;
    ``apart`` has for each of them those without a common document."""
    known: dict[Hashable, int] = {}
    held = [_Register(lines, bits, period, known) for lines, bits in zip(registers, apart, strict=True)]
    found: set[Place] = set()
    for i, j in combinations(range(len(held)), 2):
        if apart[i] >> j & 1:
            for register, places in zip((i, j), _same_lines(held[i], held[j]), strict=True):
                found.update((register, place) for place in places)
    parts: dict[tuple[Added, date | None], int] = defaultdict(int)  # the registers whose lines were added up
    for i, one in enumerate(held):
        if one.apart:
            for look in (_same_totals, _totals_of_all, _totals_of_days):
                for totals, added_up in look(i, held):
                    found.update(totals)
                    for several, added, day in added_up:
                        parts[added, day] |= several
    for (added, day), several in parts.items():
        for i in _each(several):
            if lines := held[i].days[added].get(day) if day else held[i].totals[added]:
                found.update((i, place) for place in lines.places)
    return found


# -- a to c: the same lines ------------------------------------------------------------------------


def _same_lines(one: _Register, other: _Register) -> tuple[list[int], list[int]]:
    """The places of the lines of the two that show it."""
    numbers = one.distinct_numbers & other.distinct_numbers  # a
    sold = set(one.sold_to_registered & other.sold_to_registered)  # b
    both = {x: n for x, n in one.how_often.items() if other.how_often.get(x) == n}  # c
    if 2 * sum(both.values()) >= min(len(one.lines), len(other.lines)):
        sold |= both.keys()
    if not (numbers or sold):
        return [], []

    def of(register: _Register) -> list[int]:
        said = zip(register.numbers, register.sold, strict=True)
        return [place for place, (number, what) in enumerate(said) if number in numbers or what in sold]

    return of(one), of(other)


# -- d and e: the same totals ----------------------------------------------------------------------


def _rounding(one: int, other: int) -> int:
    """How far totals of so many lines on the two sides may differ that are the same (d3)."""
    few, many = sorted((one, other))
    return max(ROUNDING, (ROUNDING_OF_A_LINE if 2 * few <= many or few == many else 1) * many)


def _is_same(one: Sequence[int], other: Sequence[int], rounding: int) -> bool:
    """Whether these amounts are the same, and none of the two is nothing (d3, d4)."""
    return any(one) and any(other) and all(abs(a - b) <= rounding for a, b in zip(one, other, strict=True))


def _together(amounts: Iterable[Sequence[int]]) -> tuple[int, ...]:
    return tuple(map(sum, zip(*amounts, strict=True)))


def _sets(others: Mapping[int, _Sum | None]) -> list[tuple[int, ...]]:
    """The sets of ``others`` that are looked at (d7): each with how many lines it has and the five amounts of these. They are
    worked out from one another: to add up so many registers for each set takes too long if there are many (ISS-0124)."""
    each = [
        (1 << i, len(x.places), *x.amounts) if x else (1 << i, 0, 0, 0, 0, 0, 0) for i, x in others.items()
    ]
    if len(each) > EVERY_SET:
        every = _together(each)
        return [*each, every, *(tuple(map(sub, every, one)) for one in each)]
    # Written out, as it is done for each date of each register, and takes half the time like this.
    sets: list[tuple[int, ...]] = [(0, 0, 0, 0, 0, 0, 0)]
    for i, n, t, u, v, w, x in each:
        sets += [(j + i, m + n, a + t, b + u, c + v, d + w, e + x) for j, m, a, b, c, d, e in sets]
    return sets[1:]


def _are_apart(registers: int, held: Sequence[_Register]) -> bool:
    """Whether no document is on two of ``registers``."""
    return all(registers & ~held[i].apart == 1 << i for i in _each(registers))


class _Smallest:
    """The sets that were found so far, the smaller ones first. One that has another in it says nothing more (d5)."""

    def __init__(self, held: Sequence[_Register]) -> None:
        self._held = held
        self._found: list[int] = []

    def add(self, registers: int) -> None:
        self._found.append(registers)

    def can_have(self, registers: int) -> bool:
        """Whether no other set is in this one, and no document on two of its registers."""
        return not any(registers & x == x for x in self._found) and _are_apart(registers, self._held)


def _by_size(found: tuple[int, ...]) -> int:
    return found[0].bit_count()


def _same_totals(i: int, held: Sequence[_Register]) -> Iterator[Found]:
    """Totals of register ``i`` that are those of others together (d)."""
    one = held[i]
    for ours, total in one.totals.items():
        which, supply = ours
        if which == "all" and supply:
            continue  # what others have of a supply type is compared with lines without a GSTIN only (iii)
        ways: list[Added] = [ours, ("all", supply)] if supply else [ours]
        for theirs in ways:
            others = {
                j: x
                for j in _each(one.apart)
                if (x := held[j].totals.get(theirs)) and total.has_a_day_in_common_with(x)
            }
            mine = len(total.places)
            same = [x for x in _sets(others) if _is_same(total.amounts, x[2:], _rounding(mine, x[1]))]
            smallest = _Smallest(held)
            for registers, *_ in sorted(same, key=_by_size):
                if smallest.can_have(registers) and _is_total_of(one, ours, registers, theirs, held):
                    smallest.add(registers)
                    yield [], [(1 << i, ours, None), (registers, theirs, None)]


def _is_total_of(
    one: _Register, ours: Added, registers: int, theirs: Added, held: Sequence[_Register]
) -> bool:
    """Whether a total of one register is that of others together, which come to the same."""
    others = [held[j] for j in _each(registers)]
    total, totals = one.totals[ours], [other.totals[theirs] for other in others]
    mine, count = len(total.places), sum(len(x.places) for x in totals)
    rounding = _rounding(mine, count)
    if not all(total.has_a_day_in_common_with(x, count) for x in totals):
        return False
    supply = ours[1]
    if supply and supply not in _largest(theirs, others):
        return False
    if theirs != ours:  # iii: a whole till
        return mine < count and count >= A_TOTAL_OF
    if not supply and mine == count == 1:
        return False  # a line each: a to c say whether they are alike (d6)
    return one.customers_are_off_by(registers, others) <= rounding


def _largest(added: Added, registers: Iterable[_Register]) -> set[str]:
    """The supply types in which such lines of ``registers`` come to the largest taxable value (d2). A few exempt sales that
    happen to come to the same say nothing."""
    values: Counter[str] = Counter()
    for register in registers:
        for (which, supply), total in register.totals.items():
            if supply and which == added[0]:
                values[supply] += total.amounts[0]
    largest = max(map(abs, values.values()))
    return {supply for supply, value in values.items() if abs(value) == largest}


class _Lines:
    """Lines of one register without a customer's GSTIN, of one supply type and date: which of them is a total of others (e)."""

    def __init__(self, register: _Register, places: Iterable[int]) -> None:
        self._register = register
        self._lines = sorted((register.taxable[place], place) for place in places)

    def __len__(self) -> int:
        return len(self._lines)

    @cached_property
    def _amounts(self) -> list[tuple[int, ...]]:
        """The place of each and its five amounts."""
        return [(place, *self._register.sum_of([place])) for _, place in self._lines]

    def reach(self, lines: int) -> tuple[int, int]:
        """The least and the most that the taxable value of so many lines, or fewer, can be for one of these to be the total."""
        rounding = _rounding(1, lines)
        return self._lines[0][0] - rounding, self._lines[-1][0] + rounding

    def that_come_to(self, total: Sequence[int], lines: int) -> list[int]:
        """The places of those that are the ``total`` of so many lines."""
        rounding = _rounding(1, lines)
        first, end = (
            bisect_left(self._lines, (x, -1)) for x in (total[0] - rounding, total[0] + rounding + 1)
        )
        if first == end or not any(total):
            return []
        # As in _is_same, but written out: a register can have very many lines that are near to every set.
        _, (a, b), (c, d), (e, f), (g, h) = ((x - rounding, x + rounding) for x in total)
        return [
            place
            for place, taxable, igst, cgst, sgst, cess in self._amounts[first:end]
            if a <= igst <= b
            and c <= cgst <= d
            and e <= sgst <= f
            and g <= cess <= h
            and (taxable or igst or cgst or sgst or cess)
        ]


def _totals_of_all(i: int, held: Sequence[_Register]) -> Iterator[Found]:
    """Lines of register ``i`` that come to all lines of others in their supply type (e1)."""
    one = held[i]
    for supply, dates in one.without_gstin.items():
        ways: list[Added] = [("all", supply), ("no GSTIN", supply)]
        for theirs in ways:
            others = {j: x for j in _each(one.apart) if (x := held[j].totals.get(theirs))}
            latest = {x.latest for x in others.values()}
            for day, lines in dates.items():
                if day not in latest and not _ends_a_month(day):
                    continue
                not_later = {j: x for j, x in others.items() if x.latest <= day}
                # One of a set at least has a line on that date, but at the end of a month.
                there = sum(1 << j for j, x in not_later.items() if x.latest == day or _ends_a_month(day))
                least, most = lines.reach(sum(len(x.places) for x in not_later.values()))
                # The sets that were found so far, and the lines that each of them was found for (d5).
                found: list[tuple[int, list[int]]] = []
                for registers, count, *total in sorted(_sets(not_later), key=_by_size):
                    if count < A_TOTAL_OF or not least <= total[0] <= most or not registers & there:
                        continue
                    same = set(lines.that_come_to(total, count))
                    for smaller, places in found:
                        if registers & smaller == smaller:
                            same.difference_update(places)
                    if same and _are_apart(registers, held):
                        found.append((registers, list(same)))
                        yield [(i, place) for place in same], [(registers, theirs, None)]


def _totals_of_days(i: int, held: Sequence[_Register]) -> Iterator[Found]:
    """Lines of register ``i`` that come, on some dates, to the lines of others in their supply type on the same date (e2)."""
    one = held[i]
    for supply, dates in one.without_gstin.items():
        if len(dates) < DATES:
            continue
        ways: list[Added] = [("all", supply), ("no GSTIN", supply)]
        for theirs in ways:
            others: dict[int, dict[date, _Sum]] = {}
            for j in _each(one.apart):
                days = held[j].days.get(theirs, {})
                if any(any(days[day].amounts) for day in days.keys() & dates.keys()):
                    others[j] = days
            # For each set the dates on which it can be so, and what it is there (_sets).
            near: dict[int, list[tuple[date, tuple[int, ...]]]] = defaultdict(list)
            adding: dict[date, int] = {}  # the registers that add something on a date
            for day, lines in dates.items():
                there = {j: days.get(day) for j, days in others.items()}
                adding[day] = sum(1 << j for j, x in there.items() if x and any(x.amounts))
                least, most = lines.reach(sum(len(x.places) for x in there.values() if x))
                for one_set in _sets(there):
                    registers, count, value = one_set[:3]
                    if count > len(lines) and least <= value <= most:
                        near[registers].append((day, one_set))
            smallest = _Smallest(held)
            for registers in sorted(near, key=int.bit_count):
                if len(near[registers]) < DATES or not smallest.can_have(registers):
                    continue
                same = {
                    day: places
                    for day, (_, count, *total) in near[registers]
                    if (places := dates[day].that_come_to(total, count))
                }
                add_something = reduce(or_, (adding[day] for day in same), 0)
                if len(same) >= DATES and registers & add_something == registers:
                    smallest.add(registers)
                    totals = [(i, place) for places in same.values() for place in places]
                    yield totals, [(registers, theirs, day) for day in same]
