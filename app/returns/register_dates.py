"""Dates of a register that look wrong (ISS-0145): as if day and month were exchanged, or as if they had another year. The contract
is tests/scenarios/in/test_register_dates_in.py; the numbers in brackets below are its rules. They are the same for sales and
purchases, but for the years that come into question (2).

A spreadsheet that reads dates month first takes 02-09-2026 for 9 February and saves it as 09-02-2026. 18-09-2026 is no date for
it, and stays as it is. So a date after the 12th reads one way only, and shows which month a register is about. Only the dates are
looked at, each different one of a file once. Nothing is turned back, and no figure depends on it.

:func:`look_exchanged` and :func:`of_another_year` say it of the dates of one register, for a period. They know nothing of a
return, so that any form can ask them. :class:`RegisterDates` asks them about all registers of a table.
"""

from __future__ import annotations

from calendar import monthrange
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date
from typing import TYPE_CHECKING

from app.returns.content import DocumentLine

if TYPE_CHECKING:  # of their lines only the date is looked at
    from app.reconcile.gstr2b_documents import TaxDocument
    from app.returns.sales_register import SalesLine

type Period = tuple[date, date]  # its first day and its last


def _month(day: date) -> int:
    """Its month, counted through the years: the one before is one less, the one after one more."""
    return 12 * day.year + day.month


def _exchange(day: date) -> date:
    """With day and month exchanged, or as it is if that is no date."""
    return date(day.year, day.day, day.month) if day.day <= 12 else day


def _in_year(day: date, year: int) -> date:
    """The same day of another year; the 28th for a 29 February that it does not have."""
    return day.replace(year=year, day=min(day.day, monthrange(year, day.month)[1]))


def _is_in(period: Period, day: date) -> bool:
    return period[0] <= day <= period[1]


def _moves(day: date, other: date, period: Period) -> bool:
    """Whether a line of ``day`` would come into ``period`` or leave it if its date were ``other`` (3)."""
    return _is_in(period, day) != _is_in(period, other)


def after_the_12th(dates: Iterable[date]) -> Counter[int]:
    """How many of ``dates`` are after the 12th, for each month."""
    return Counter(_month(day) for day in dates if day.day > 12)


def look_exchanged(dates: set[date], period: Period, others: Counter[int] | None = None) -> bool:
    """Whether day and month look exchanged in ``dates``, those of one register (1). ``others``: what :func:`after_the_12th`
    says of the client's other registers, which counts if this one has no such date (1c)."""
    count = after_the_12th(dates) or others or Counter()

    def has_more(month: int, other: int) -> bool:
        """Whether it has more than three times as many as ``other``, and as each of the two next to that (1a)."""
        return count[month] > 3 * max(count[other - 1], count[other], count[other + 1])

    def speaks(day: date) -> int:
        """1 if it speaks for the exchange, -1 if against it, and 0 if it says nothing (1a)."""
        now, then = _month(day), _month(_exchange(day))
        return has_more(then, now) - has_more(now, then)

    moving = [day for day in dates if _moves(day, _exchange(day), period)]
    return sum(map(speaks, dates)) > 0 or sum(map(speaks, moving)) > 0  # (1b)


def of_another_year(dates: set[date], period: Period, purchases: bool) -> set[date]:
    """Those of ``dates``, which are of one register, that look as if they had another year, and with that would come into
    ``period`` or leave it (2). A bill can come a year late, but not a year early."""
    count = Counter(map(_month, dates))
    all_years = {day.year for day in dates}
    of_the_period = range(period[0].year, period[1].year + 1)

    def looks_wrong(day: date) -> bool:
        month = _month(day)
        if count[month - 1] or count[month + 1]:
            return False
        # Only a year of the period brings a line into it. So not every year is tried for every date: a file can have many of both.
        years = all_years if _is_in(period, day) else of_the_period
        return any(
            count[month + 12 * (year - day.year)] > count[month] and _moves(day, _in_year(day, year), period)
            for year in years
            if year < day.year or not purchases
        )

    return set(filter(looks_wrong, dates))


class RegisterDates:
    """The registers that one table of a return is made of, and what looks wrong in their dates (3). Each register is shown to
    it once, while the draft has it, and only the lines that may have to be named are kept."""

    def __init__(self, period: Period, purchases: bool) -> None:
        self._period = period
        self._purchases = purchases
        # Of each register its dates, and the lines to name if day and month look exchanged: the other registers decide too (1c).
        self._registers: list[tuple[set[date], list[SalesLine | TaxDocument]]] = []
        self._of_another_year: list[SalesLine | TaxDocument] = []

    def add(self, register: Sequence[SalesLine] | Sequence[TaxDocument]) -> None:
        """One more register, with all lines of the file."""
        dates = {line.date for line in register}
        moving = {day for day in dates if _moves(day, _exchange(day), self._period)}
        self._registers.append((dates, [line for line in register if line.date in moving]))
        wrong_years = of_another_year(dates, self._period, self._purchases)
        self._of_another_year += [line for line in register if line.date in wrong_years]

    def found(self) -> tuple[list[DocumentLine], list[DocumentLine]]:
        """Of all registers that were added: the lines in which day and month look exchanged, and those of which the year looks
        wrong. A line can be among both."""
        others = after_the_12th({day for dates, _ in self._registers for day in dates})
        exchanged = [
            line
            for dates, moving in self._registers
            if look_exchanged(dates, self._period, others)
            for line in moving
        ]
        return _cite(exchanged), _cite(self._of_another_year)


def _cite(lines: Iterable[SalesLine | TaxDocument]) -> list[DocumentLine]:
    return [DocumentLine(document_id=line.document_id, locator=line.locator) for line in lines]
