"""One set of purchase register rows out of a client's uploaded registers (ISS-0063).

The contract is tests/scenarios/in/test_itc_match_in.py, "Several purchase registers"; this module is
pure: no I/O, no text for the user. It sees only the rows dated in the period.

- **A document** is supplier GSTIN, type, number and financial year (:func:`document_key`), the first
  three exactly as the GSTR-2B match compares them: a number in small letters is the same as in capitals
  (ISS-0069), one with other inner spaces or without its leading zeros is another document.
- **Several registers.** The contract is worded for two; every two of them must meet it. For each
  register and each one uploaded later that shares a document with it, the later one must have all of
  the earlier one's documents with the same values. One pair that does not leaves the whole period
  undecided, even if a third register agrees with one of the two: which one is right is not a majority
  vote, nor the last word's.
- **The same bytes again** are one register, but its last upload counts for what is "later": register
  A, then A with one more booking, then A's file again asks the same question as an older export
  uploaded last. ``again`` then says that only the last upload of A raises it.

A register is one bit of an int, so a document's holders are one int. For N rows on R registers the
cost is O(N) steps on R-bit ints, never a comparison of every register with every other.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from app.reconcile.gstr2b_documents import TaxDocument

DocumentKey = tuple[str, str, str, int]


@dataclass(frozen=True)
class CombinedRegisters:
    """``rows``: each document once, from the first register that has it, in upload order. When not
    ``agreed`` the rows must not be used: a person has to decide between the ``concerned`` registers.
    ``again`` are those of them that are later than one whose documents they lack only because their file was
    uploaded once more."""

    rows: tuple[TaxDocument, ...]
    repeated: tuple[TaxDocument, ...]  # the later copies of those documents, set aside
    differing: tuple[tuple[TaxDocument, ...], ...]  # per document with several values: its rows
    gone: tuple[TaxDocument, ...]  # rows whose document a later register of the same books lacks
    concerned: tuple[int, ...]  # indices into the registers given
    again: frozenset[int]
    recased: frozenset[DocumentKey]  # on several registers, and one document only as case is ignored

    @property
    def agreed(self) -> bool:
        return not self.concerned


def financial_year(day: date) -> int:
    """The calendar year in which the Indian financial year (April to March) of ``day`` starts."""
    return day.year if day.month >= 4 else day.year - 1


def document_key(row: TaxDocument) -> DocumentKey:
    """What identifies a supplier's document: its number is "unique for a financial year" (CGST Rules
    rules 46(b) and 53(1A)(c))."""
    return (row.gstin, row.document_type, row.compared_number, financial_year(row.date))


def _by_document(register: Iterable[TaxDocument]) -> dict[DocumentKey, list[TaxDocument]]:
    documents: dict[DocumentKey, list[TaxDocument]] = defaultdict(list)
    for row in register:
        documents[document_key(row)].append(row)
    return documents


def _same_values(some: list[TaxDocument], others: list[TaxDocument], *, as_written: bool = False) -> bool:
    """Whether two registers book a document with the same dates and amounts, equally often; ``as_written``:
    and also write its number alike."""
    a, b = (
        [(row.date, row.amounts, row.number if as_written else "") for row in rows] for rows in (some, others)
    )
    return a == b or Counter(a) == Counter(b)


def _uploaded_later(uploads: Sequence[int]) -> dict[int, int]:
    """For each register, the others (as bits) uploaded, or uploaded again, after its first upload."""
    later: dict[int, int] = {}
    seen = 0
    for register in reversed(uploads):
        later[register] = seen & ~(1 << register)
        seen |= 1 << register
    return later


def combine(registers: Sequence[Sequence[TaxDocument]], uploads: Sequence[int]) -> CombinedRegisters:
    """Combine the period's rows of each different register (``registers``, by first upload).
    ``uploads`` is every upload in order, as indices into ``registers``."""
    held = [_by_document(register) for register in registers]
    holders: dict[DocumentKey, int] = {}  # the registers that have the document, as bits
    for i, documents in enumerate(held):
        for key in documents:
            holders[key] = holders.get(key, 0) | 1 << i

    rows: list[TaxDocument] = []
    repeated: list[TaxDocument] = []
    first: dict[DocumentKey, list[TaxDocument]] = {}
    differing: dict[DocumentKey, list[TaxDocument]] = {}
    recased: set[DocumentKey] = set()
    for register, documents in zip(registers, held, strict=True):
        for key, copies in documents.items():
            if not _same_values(first.setdefault(key, copies), copies):
                differing[key] = []
            elif not _same_values(first[key], copies, as_written=True):
                recased.add(key)
        for row in register:
            key = document_key(row)
            (rows if first[key] is documents[key] else repeated).append(row)

    concerned = again = 0
    gone: list[TaxDocument] = []
    later = _uploaded_later(uploads)
    for i, documents in enumerate(held):
        same_books = 0  # the later registers that have any document of this one
        for key in documents:
            same_books |= holders[key] & later[i]
        for key, copies in documents.items():
            if key in differing:
                differing[key] += copies
                concerned |= 1 << i
            if lacking := same_books & ~holders[key]:
                gone += copies
                concerned |= lacking | 1 << i
                again |= lacking & ((1 << i) - 1)  # first uploaded before this one

    return CombinedRegisters(
        rows=tuple(rows),
        repeated=tuple(repeated),
        differing=tuple(tuple(copies) for copies in differing.values()),
        gone=tuple(gone),
        concerned=tuple(i for i in range(len(registers)) if concerned >> i & 1),
        again=frozenset(i for i in range(len(registers)) if again >> i & 1),
        recased=frozenset(recased),
    )
