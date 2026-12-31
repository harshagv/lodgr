"""One set of purchase register rows out of a client's uploaded registers (ISS-0063, ISS-0115).

The contract is tests/scenarios/in/test_itc_match_in.py, "Several purchase registers"; this module is
pure: no I/O, no text for the user. It sees only the rows dated in the period.

- **A document** is supplier GSTIN, type, number and financial year (:func:`document_key`), the first
  three exactly as the GSTR-2B match compares them: a number in small letters is the same as in capitals
  (ISS-0069), one with other inner spaces or without its leading zeros is another document.
- **Several registers.** Every two of them must fit: they have no document in common, or the same ones,
  or are a part and the whole. That is one rule for purchases and for sales, app/reconcile/register_fit.py.
  And they must give each document that both have the same values. One pair that does not leaves the whole
  period undecided, even if a third register agrees with one of the two: which one is right is not a
  majority vote, nor the last word's.
- **What sales registers need besides** (app/returns/sales_registers.py) is not asked here: any one document
  in common proves that two registers are one, as each names its supplier, and one purchase under two
  numbers gives no credit twice, as GSTR-2B has it once.
- **The upload order** decides only which copy of a document counts: the first.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from app.reconcile.gstr2b_documents import TaxDocument
from app.reconcile.register_fit import Fit

DocumentKey = tuple[str, str, str, int]


@dataclass(frozen=True)
class CombinedRegisters:
    """``rows``: each document once, from the first register that has it, in upload order. When not
    ``agreed`` the rows must not be used, and ``behind`` is empty: a person has to decide between the
    ``concerned`` registers."""

    rows: tuple[TaxDocument, ...]
    behind: tuple[str, ...]  # the uploads that they rest on: also a register that only makes others fit
    repeated: tuple[TaxDocument, ...]  # the later copies of those documents, set aside
    differing: tuple[tuple[TaxDocument, ...], ...]  # per document with several values: its rows
    lacking: tuple[TaxDocument, ...]  # rows whose document another register lacks that does not fit for it
    concerned: tuple[int, ...]  # the registers that do not fit with another, as indices into those given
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


def combine(registers: Sequence[Sequence[TaxDocument]]) -> CombinedRegisters:
    """Combine the period's rows of each different register (``registers``, by first upload)."""
    held = [_by_document(register) for register in registers]
    fit = Fit(held)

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

    concerned: set[int] = set()
    lacking = [0] * len(held)  # for each register: the kinds it has for which it does not fit with another
    for pair in fit.pairs():
        for i, kinds in zip(pair, fit.lacking(*pair), strict=True):
            if kinds:
                lacking[i] |= kinds
                concerned.update(pair)
    not_on_every_one: list[TaxDocument] = []
    for i, documents in enumerate(held):
        lacked = set(fit.documents(lacking[i]))
        for key, copies in documents.items():
            if key in differing:
                differing[key] += copies
                concerned.add(i)
            if key in lacked:
                not_on_every_one += copies

    return CombinedRegisters(
        rows=tuple(rows),
        behind=() if concerned else tuple(registers[i][0].document_id for i in fit.behind()),
        repeated=tuple(repeated),
        differing=tuple(tuple(copies) for copies in differing.values()),
        lacking=tuple(not_on_every_one),
        concerned=tuple(sorted(concerned)),
        recased=frozenset(recased),
    )
