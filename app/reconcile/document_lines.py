"""Which lines of a document in the books are the GSTR-2B document (ISS-0137).

An invoice with goods at 5 % and at 18 % is two lines in many a purchase register, one for each rate. GSTR-2B has one set of
amounts for it, so the lines are compared together. The contract is tests/scenarios/in/test_document_in_several_lines_in.py, and
:func:`ways` is its rule 2. This module is pure: no I/O, and no text for the user.

What decides is how often each set of amounts is there, and nothing else. So the order of the lines decides no amount, and
many thousand lines of one document take a few steps each, never a search.

GSTR-2B has a number of a supplier once in a financial year (CGST Rules rule 46(b)). Where a period has more documents of one
number, as in March and April together, :func:`same_documents` gives each its own lines.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal
from itertools import islice
from math import gcd, isqrt
from typing import Any, NamedTuple

from app.reconcile.gstr2b_documents import TAX_HEADS, Amounts, TaxDocument
from app.reconcile.purchase_registers import document_key, financial_year


class Way(NamedTuple):
    """Lines of a document that are ``times`` equal sets, and what each of these comes to."""

    amounts: Amounts
    one_set: Mapping[Amounts, int]  # how many lines with which amounts
    times: int


def _total(counts: Mapping[Amounts, int]) -> Amounts:
    return Amounts(
        *(
            sum((getattr(amounts, name) * count for amounts, count in counts.items()), Decimal("0.00"))
            for name in ("taxable_value", *TAX_HEADS)
        )
    )


def _times(count: int) -> list[int]:
    """Into how many equal parts, more than one, ``count`` things can be dealt, the fewest first."""
    parts = [part for part in range(1, isqrt(count) + 1) if count % part == 0]
    return sorted({*parts, *(count // part for part in parts)} - {1})


def ways(lines: Mapping[Amounts, int]) -> Iterator[Way]:
    """Every choice of the lines of one document that can be a GSTR-2B document. ``lines``: how many there are with which
    amounts. The first way that comes to the amounts of the GSTR-2B document counts:

    a. all lines together;
    b. one line by itself;
    c. all lines with tax together;
    d. one of several equal sets, of all lines or of those with tax: the document is booked more than once."""
    if not lines:
        return
    yield Way(_total(lines), lines, 1)
    yield from (Way(amounts, {amounts: 1}, count) for amounts, count in lines.items())
    taxed = {amounts: count for amounts, count in lines.items() if amounts.itc}
    some_without = 0 < len(taxed) < len(lines)
    if some_without:
        yield Way(_total(taxed), taxed, 1)
    for some in (lines, taxed) if some_without else (lines,):
        for times in _times(gcd(*some.values())):
            one_set = {amounts: count // times for amounts, count in some.items()}
            yield Way(_total(one_set), one_set, times)


def together(lines: Sequence[TaxDocument]) -> TaxDocument:
    """The document that these lines are, in the order of the register: the sums of their amounts, the number as the first of
    them writes it, and the earliest date."""
    if len(lines) == 1:
        return lines[0]
    amounts = _total(Counter(line.amounts for line in lines))
    return replace(lines[0], date=min(line.date for line in lines), amounts=amounts)


def bookings(lines: Sequence[TaxDocument]) -> dict[Amounts, Sequence[TaxDocument]]:
    """For all amounts with which a GSTR-2B document is these lines of one document: the lines that are it, of every booking if
    it is there more than once. So each of many GSTR-2B documents with one number can look its lines up (ISS-0158)."""
    equal = group(lines, lambda line: line.amounts)
    taxed = [line for line in lines if line.amounts.itc]
    found: dict[Amounts, Sequence[TaxDocument]] = {}
    for way in ways({amounts: len(some) for amounts, some in equal.items()}):
        if way.amounts in found:
            continue
        if len(way.one_set) == 1:
            found[way.amounts] = equal[next(iter(way.one_set))]
        else:  # all of them, or those with tax
            found[way.amounts] = lines if len(way.one_set) == len(equal) else taxed
    return found


def group[T](items: Iterable[T], key: Callable[[T], Hashable]) -> dict[Any, list[T]]:
    """The items by what ``key`` says of each, in their order."""
    groups: dict[Any, list[T]] = defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    return groups


def _year(doc: TaxDocument) -> int:
    return financial_year(doc.date)


def hand_out(
    lines: Iterable[TaxDocument], wanted: Sequence[tuple[TaxDocument, int]]
) -> list[list[TaxDocument]]:
    """For each document the number of lines it wants, of ``lines``, which all have the same amounts. Those of its financial
    year go first, and of these the ones that write the number as it does, and of these the first."""
    given: list[list[TaxDocument]] = [[] for _ in wanted]
    left = sorted(lines, key=_year)
    alike: tuple[Callable[[TaxDocument], Hashable], ...] = (
        lambda doc: (_year(doc), doc.number),
        _year,
        lambda doc: doc.number,
        lambda _: None,
    )
    for same in alike:
        if not left:
            break
        waiting = {what: iter(some) for what, some in group(left, same).items()}
        for (document, count), has in zip(wanted, given, strict=True):
            has += islice(waiting.get(same(document), iter(())), count - len(has))
        taken = {id(line) for has in given for line in has}
        left = [line for line in left if id(line) not in taken]
    return given


MatchKey = tuple[str, str, str]


def match_key(document: TaxDocument) -> MatchKey:
    """What a match pairs rows and GSTR-2B documents by: supplier GSTIN, number and type. It does not look at the financial year."""
    return document.gstin, document.compared_number, document.document_type


# The lines in the books, and the GSTR-2B document that they are.
Found = list[tuple[list[TaxDocument], TaxDocument]]


def _of_one(lines: Iterable[TaxDocument], documents: Iterable[TaxDocument]) -> Found:
    """Which of these lines of one document in the books are which of ``documents``. Of equal ones the first are taken."""
    equal = group(lines, lambda line: line.amounts)
    counts = {amounts: len(some) for amounts, some in equal.items()}
    waiting = group(documents, lambda document: document.amounts)
    found: Found = []
    wanted: dict[Amounts, list[tuple[int, int]]] = defaultdict(list)  # which of ``found``, and how many lines
    while way := next((way for way in ways(counts) if waiting.get(way.amounts)), None):
        taken = waiting[way.amounts][: way.times]
        del waiting[way.amounts][: way.times]
        for document in taken:
            for amounts, count in way.one_set.items():
                wanted[amounts].append((len(found), count))
            found.append(([], document))
        gone = {amounts: count * len(taken) for amounts, count in way.one_set.items()}
        counts = {a: left for a, count in counts.items() if (left := count - gone.get(a, 0))}
    for amounts, some in wanted.items():
        given = hand_out(equal[amounts], [(found[i][1], count) for i, count in some])
        for (i, _), its_lines in zip(some, given, strict=True):
            found[i][0].extend(its_lines)
    return found


def same_documents(rows: Sequence[TaxDocument], documents: Sequence[TaxDocument]) -> Found:
    """Which lines of the books are which GSTR-2B document: ``rows`` and ``documents`` of one :func:`match_key`."""
    if not documents:
        return []
    # First one line for one document, the first ones in the statement, whatever year the line is of: that is how it was before
    # ISS-0137, and nothing that was matched then may be lost.
    found: Found = []
    by_amounts = group(documents, lambda document: document.amounts)
    for amounts, equal in group(rows, lambda row: row.amounts).items():
        taken = by_amounts.get(amounts, [])[: len(equal)]
        found += zip(hand_out(equal, [(document, 1) for document in taken]), taken, strict=True)
    if len(found) == len(rows):
        return found

    def left[T: TaxDocument](some: Iterable[T]) -> list[T]:
        used = {id(side) for lines, document in found for side in (*lines, document)}
        return [one for one in some if id(one) not in used]

    books = sorted(group(rows, document_key).items())
    for own_year in (True, False):  # the document of its own year first, but the match compares no dates
        for (*_, year), lines in books:
            if waiting := left(documents):
                found += _of_one(left(lines), (d for d in waiting if not own_year or _year(d) == year))
    # Lines without any amount change no sum. If nothing else is left of a document, it is all lines together that are matched.
    last = {document_key(lines[0]): lines for lines, _ in found}
    for key, lines in books:
        rest = left(lines)
        if key in last and not any(line.amounts.taxable_value or line.amounts.itc for line in rest):
            last[key] += rest
    return found
