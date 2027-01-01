"""What a GSTR-3B says that it was made from, and what was left out (ISS-0126): ``made_from``, beside its notes and the files that
came later. The contract is tests/scenarios/in/test_made_from_in.py; the numbers below are its rules.

The draft knows all of it anyway, and it is kept while the draft works (app.returns.gstr3b.Sources): no file is read for it a
second time. Nor does this module decide anything. What was counted on another register is what was set aside as repeated
where the registers were put together (``combine`` in app.returns.sales_registers and app.reconcile.purchase_registers), a
document is what it is there, and whether a GSTR-2B is used, the match says (app.reconcile.gstr2b_itc).

It is recorded with the draft, but for the times of the uploads, which are read with the return (app.returns.service). No
name, GSTIN or document number is in it (8), and no file that cannot be read: ``missing`` and a red flag name that (9).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Collection, Hashable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from operator import attrgetter
from typing import Any

from app.reconcile import purchase_registers
from app.reconcile.gstr2b_documents import TaxDocument, UnreadableDocument
from app.reconcile.gstr2b_itc import Books, PeriodMatch, Statements
from app.returns import sales_registers
from app.returns.content import money
from app.returns.sales_register import SalesLine

# Of the uploads that nothing was counted from only the last ones are listed (5): every month brings files that have nothing
# for the others, and after two years nobody would look through them.
MOST_LEFT_OUT = 10

Entry = dict[str, Any]


@dataclass(frozen=True)
class Kind[Line]:
    """How one kind of register is told of."""

    worth: str  # what its amount is called
    value: Callable[[Line], Decimal]  # the amount of a line; a credit note takes away
    document: Callable[[Line], Hashable]  # lines with the same are one document

    def total(self, lines: Iterable[Line]) -> Entry:
        return {self.worth: money(sum(map(self.value, lines), Decimal()))}

    def documents(self, lines: Collection[Line]) -> Entry:
        return {"documents": len(set(map(self.document, lines))), **self.total(lines)}


def _taxable_value(line: SalesLine) -> Decimal:
    value = line.amounts.taxable_value
    return -value if line.document_type == "Credit Note" else value


SALES = Kind[SalesLine]("taxable_value", _taxable_value, sales_registers.document_key)
PURCHASES = Kind[TaxDocument]("credit", attrgetter("signed_itc"), purchase_registers.document_key)


def _dates(lines: Collection[SalesLine] | Collection[TaxDocument]) -> Entry:
    days = {line.date for line in lines}
    return {
        "first_date": min(days).isoformat() if days else None,
        "last_date": max(days).isoformat() if days else None,
    }


def _view(files: list[Entry], left_out: list[Entry]) -> Entry:
    return {
        "files": files,
        "left_out": left_out[-MOST_LEFT_OUT:],
        "not_listed": max(0, len(left_out) - MOST_LEFT_OUT),
    }


class Registers[Line: (SalesLine, TaxDocument)]:
    """The registers of one kind that a draft reads for the period from ``first`` to ``last``, told of in upload order."""

    def __init__(self, kind: Kind[Line], first: date, last: date) -> None:
        self._kind: Kind[Line] = kind
        self._first, self._last = first, last
        self._files: list[Entry] = []
        self._left_out: list[Entry] = []
        self._copies: dict[Hashable, Entry] = {}  # what is said of a copy of a file that counts once

    def add(self, document_id: str, file: Hashable, lines: Sequence[Line]) -> None:
        """An upload with these ``lines``. ``file`` is the same for all that are byte for byte the same."""
        inside = [line for line in lines if self._first <= line.date <= self._last]
        reason, same_as = ("same_file", document_id) if inside else ("outside_period", None)
        self._copies.setdefault(file, {**_dates(lines), "reason": reason, "same_as": same_as})
        if not inside:
            self.add_copy(document_id, file)
            return
        outside = [line for line in lines if not self._first <= line.date <= self._last]
        self._files.append(
            {
                "document_id": document_id,
                **_dates(inside),
                **self._kind.documents(inside),
                "lines": len(inside),
                "counted_on_another": None,
                "outside_period": {"lines": len(outside), **self._kind.total(outside)} if outside else None,
            }
        )

    def add_copy(self, document_id: str, file: Hashable) -> None:
        """Another upload of a file that counts once at most."""
        self._left_out.append({"document_id": document_id, **self._copies[file]})

    def view(self, repeated: Iterable[Line]) -> Entry:
        """``repeated``: the lines that were not counted because a register uploaded earlier has their documents too; none if
        the table has no figure, as nothing is counted then (7)."""
        on_another: dict[str, list[Line]] = defaultdict(list)
        for line in repeated:
            on_another[line.document_id].append(line)
        for entry in self._files:
            if again := on_another.get(entry["document_id"]):
                entry["counted_on_another"] = self._kind.documents(again)
        return _view(self._files, self._left_out)


def purchases_view(books: Books, first: date, last: date, repeated: Iterable[TaxDocument]) -> Entry:
    """The client's purchase registers, as :meth:`Registers.view`."""
    registers = Registers(PURCHASES, first, last)
    for document_id, i in books.uploads:
        if i in books.unreadable:
            continue
        if document_id == books.documents[i].id:
            registers.add(document_id, i, books.rows[i])
        else:
            registers.add_copy(document_id, i)
    return registers.view(repeated)


def statements_view(statements: Statements, unread: Collection[str]) -> Entry:
    """The client's GSTR-2Bs, but for the uploads ``unread``, which cannot be read."""
    files: dict[str, Entry] = {}  # by the hash of the file
    left_out: list[Entry] = []
    for doc in statements.uploads:
        if doc.id in unread:
            continue
        if doc.sha256 not in statements.seen:  # no rule is in effect for the table, so there was no match
            try:
                statements.read(doc)
            except UnreadableDocument:
                continue
        (first, last), reason = statements.seen[doc.sha256]
        entry = {"document_id": doc.id, "first_date": first, "last_date": last}
        if reason is not None:
            left_out.append({**entry, "reason": reason, "same_as": None})
        elif doc.sha256 in files:
            left_out.append({**entry, "reason": "same_file", "same_as": files[doc.sha256]["document_id"]})
        else:
            files[doc.sha256] = entry
    return _view(list(files.values()), left_out)


def held(found: PeriodMatch) -> Entry:
    """The documents of the purchase registers with credit that is not in the figure, whatever the match has against them (6)."""
    rows = [pair.register for pair in found.pairs if pair.register is not None and not pair.eligible]
    return PURCHASES.documents([row for row in rows if row.amounts.itc])


def not_booked(found: PeriodMatch) -> Entry:
    """The invoices and debit notes of GSTR-2B with credit to take that the registers do not have (6), but for those that
    they date in another month: of these there is a note."""
    return PURCHASES.documents(
        [pair.document for pair in found.pairs if pair.itc_left_out and not pair.booked_elsewhere]
    )
