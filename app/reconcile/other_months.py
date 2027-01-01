"""What other months have of a document that a period has on one side only (ISS-0116, ISS-0149).

The match of a period compares the register rows dated in it with the GSTR-2B for it (app/reconcile/gstr2b_itc.py). If the books
have a document in one month and GSTR-2B has it for another, its ITC is in the figure of neither. What is found here changes no
figure: the match and the draft say where the other side is. The contract is tests/scenarios/in/test_late_invoice_in.py, and the
numbers below are its rules. This module is pure: no I/O, and no text for the user.

**A credit that one month has is missing in none** (8). What a month has on both sides is what its own match pairs, and that goes by
supplier, number and type and not by the financial year. So :class:`OtherMonths` pairs the rows and the GSTR-2Bs of each other month
as its match does, each register and each GSTR-2B by itself. The credit that the month has then is the one of the GSTR-2B document,
whatever year the row is of: a number that comes back in the next year is another document, and its credit can be missing all the
same.

What is asked of a document is found out once for all rows and all GSTR-2B documents with its number, and shared (ISS-0158).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from operator import attrgetter
from typing import Literal, NamedTuple

from app.reconcile.document_lines import MatchKey, bookings, group, match_key, same_documents
from app.reconcile.gstr2b_documents import Amounts, Month, StatementDocuments, TaxDocument
from app.reconcile.purchase_registers import DocumentKey, document_key, financial_year


def month_of(day: date) -> Month:
    return day.year, day.month


def month_before(month: Month) -> Month:
    return (month[0], month[1] - 1) if month[1] > 1 else (month[0] - 1, 12)


def in_order(months: Iterable[Month]) -> tuple[Month, ...]:
    """These months, each once."""
    return tuple(sorted(set(months)))


class Elsewhere:
    """The rows of one document in the books that are dated in other months than the period's. All GSTR-2B documents with its
    number share it, so what is asked of the rows is found out once, and not for each of them (ISS-0158)."""

    def __init__(self, rows: Sequence[TaxDocument]) -> None:
        self._rows = rows
        self._lines: dict[Amounts, list[Sequence[TaxDocument]]] = defaultdict(list)
        for lines in group(rows, lambda row: (row.document_id, month_of(row.date))).values():
            for amounts, those in bookings(lines).items():  # of each register and each month by itself
                self._lines[amounts].append(those)
        self._months = {
            amounts: in_order(month_of(lines[0].date) for lines in some)
            for amounts, some in self._lines.items()
        }
        self.months = in_order(month_of(row.date) for row in rows)

    def booked_in(self, amounts: Amounts) -> tuple[Month, ...]:
        """The months in which the rows are a GSTR-2B document with these amounts."""
        return self._months.get(amounts, ())

    def booked(self, amounts: Amounts) -> list[TaxDocument]:
        """The rows that are it then."""
        those = {id(line) for lines in self._lines.get(amounts, ()) for line in lines}
        return [row for row in self._rows if id(row) in those]


# The lines of rule 10, by what there is to say of a document that only the books have in the period. Beside them: a credit note
# that another month's GSTR-2B has (12), and "another_year_booked", if the books have that other document too.
Line = Literal[
    "on_both_sides",
    "in_this_gstr2b",
    "to_claim",
    "credit_note",
    "not_to_claim",
    "another_year",
    "another_year_booked",
    "look_there_first",
    "not_reported",
]
# Why no ITC is to be claimed of a document that another month's GSTR-2B has, or not before the amounts agree.
Why = Literal["set_aside", "not_available", "no_tax", "other_amounts"]


@dataclass(frozen=True)
class Reported:
    """What the GSTR-2Bs say of a document that only the books have in the period: the line of rule 10 that fits. ``months``: the
    other months that it speaks of. ``documents``: those of their GSTR-2Bs that are this document and have ITC to take, by month.
    ``why_not``: what keeps it out, and in which months. ``by_its_date``: if the books had GSTR-2B's date, a month would take the ITC
    by itself (11)."""

    line: Line
    months: tuple[Month, ...] = ()
    documents: tuple[TaxDocument, ...] = ()
    why_not: Mapping[Why, tuple[Month, ...]] = field(default_factory=dict)
    by_its_date: bool = False


class _InMonth(NamedTuple):
    """A document of the GSTR-2B for ``month``."""

    month: Month
    document: TaxDocument

    @property
    def to_take(self) -> bool:
        """Whether it has ITC to take."""
        return self.document.itc_available and self.document.amounts.itc > 0

    @property
    def by_its_date(self) -> bool:
        """Whether that month takes its ITC by itself, if the books have it under its own date."""
        return self.to_take and month_of(self.document.date) == self.month


def _months(some: Iterable[_InMonth]) -> tuple[Month, ...]:
    return in_order(one.month for one in some)


def _by_its_date(some: Iterable[_InMonth]) -> bool:
    return any(one.by_its_date for one in some)


class _Found(NamedTuple):
    """What the GSTR-2Bs for other months have of a document in the books."""

    same: list[_InMonth]  # this document, with the amounts of the books and ITC to take
    differ: list[_InMonth]  # with other amounts, and ITC to take
    like_it: list[_InMonth]  # the same but for the financial year, and so another document
    why_not: dict[Why, set[Month]]  # of this document

    @property
    def months(self) -> tuple[Month, ...]:
        """The months whose GSTR-2B has this document."""
        return in_order(
            (*(one.month for one in self.same), *(month for some in self.why_not.values() for month in some))
        )


class OtherMonths:
    """The books and the client's GSTR-2Bs for the months outside a period. ``asked``: the documents that the period has on one side
    only, or differently on both. Nothing is looked into of any other."""

    def __init__(
        self,
        asked: Collection[MatchKey],
        rows: Iterable[TaxDocument],
        statements: Iterable[StatementDocuments],
    ) -> None:
        self.rows = [row for row in rows if match_key(row) in asked]
        self._seen: set[Month] = set()
        self._documents: dict[MatchKey, list[_InMonth]] = defaultdict(list)
        self._set_aside: dict[MatchKey, list[tuple[Month, date | None]]] = defaultdict(list)
        self._credited: dict[DocumentKey, set[Month]] = defaultdict(set)  # of GSTR-2B
        self._credited_rows: dict[DocumentKey, set[Month]] = defaultdict(set)  # of the books
        in_month = group(self.rows, lambda row: (match_key(row), month_of(row.date)))
        for statement in sorted(statements, key=attrgetter("month")):
            month = statement.month
            self._seen.add(month)
            aside: set[MatchKey] = set()
            for document in statement.set_aside:
                for kind in document.types:
                    if (key := (document.gstin, document.compared_number, kind)) in asked:
                        aside.add(key)
                        self._set_aside[key].append((month, document.date))
            to_match = group((doc for doc in statement.to_match if match_key(doc) in asked), match_key)
            for key, documents in to_match.items():
                if key in aside:  # which of them is booked is not known, so that month's match pairs none
                    self._set_aside[key] += [(month, doc.date) for doc in documents]
                    continue
                self._documents[key] += [_InMonth(month, doc) for doc in documents]
                for register in group(in_month.get((key, month), ()), attrgetter("document_id")).values():
                    for lines, doc in same_documents(register, documents):
                        if _InMonth(month, doc).to_take:
                            self._credited[document_key(doc)].add(month)
                            self._credited_rows[document_key(lines[0])].add(month)

    def credited(self, document: DocumentKey) -> Collection[Month]:
        """The months that have the credit of this GSTR-2B document in their figure (8)."""
        return self._credited.get(document, ())

    def _look_for(self, lines: Sequence[TaxDocument]) -> _Found:
        """``lines`` of one document."""
        key, (*_, year), amounts = match_key(lines[0]), document_key(lines[0]), bookings(lines)
        found = _Found([], [], [], defaultdict(set))
        for month, day in self._set_aside.get(key, ()):
            if day is None or financial_year(day) == year:
                found.why_not["set_aside"].add(month)
        for one in self._documents.get(key, ()):
            month, document = one
            same = document.amounts in amounts
            if financial_year(document.date) != year:
                if same:
                    found.like_it.append(one)
                continue
            if one.to_take:
                (found.same if same else found.differ).append(one)
            if not document.itc_available:
                found.why_not["not_available"].add(month)
            if not document.amounts.itc:
                found.why_not["no_tax"].add(month)
            if not same:
                found.why_not["other_amounts"].add(month)
        return found

    def reported(self, lines: Sequence[TaxDocument], *, here: bool, first: date) -> Reported:
        """What there is to say of ``lines`` of one document, which only the books have in a period from ``first`` on. ``here``:
        the GSTR-2B for the period has the document too."""
        booked, credit_note = document_key(lines[0]), lines[0].document_type == "credit_note"
        credited, credited_rows = self.credited(booked), self._credited_rows.get(booked, ())
        same, differ, like_it, why_not = found = self._look_for(lines)
        if same and not (here or credited or credit_note):
            to_claim = tuple(one.document for one in same)
            return Reported("to_claim", _months(same), to_claim, by_its_date=_by_its_date(same))
        if credited or credited_rows:
            return Reported("on_both_sides", in_order((*credited, *credited_rows)))
        if here:
            return Reported("in_this_gstr2b")
        if found.months and credit_note:
            return Reported("credit_note", found.months)
        if found.months:
            whys = {why: in_order(months) for why, months in why_not.items()}
            held = tuple(one.document for one in differ)
            return Reported("not_to_claim", found.months, held, whys, _by_its_date(differ))
        if free := [one for one in like_it if not self.credited(document_key(one.document))]:
            by_its_date = _by_its_date(free) and not credit_note
            return Reported("another_year", _months(free), by_its_date=by_its_date)
        if like_it:
            theirs = (month for one in like_it for month in self.credited(document_key(one.document)))
            return Reported("another_year_booked", in_order(theirs))
        before = month_before(month_of(first))
        return Reported("not_reported") if before in self._seen else Reported("look_there_first", (before,))
