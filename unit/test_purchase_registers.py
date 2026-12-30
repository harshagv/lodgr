"""Several purchase registers combined into one set of rows (ISS-0063; app/reconcile/purchase_registers.py).

The contract and its golden figures are in tests/scenarios/in/test_itc_match_in.py ("Several purchase
registers"); these pin what it means for more than two registers. A register is written as a string of
documents: ``"a b"`` has a and b, ``"b2"`` is b with other amounts, ``"a a"`` books a twice.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from itertools import chain, combinations, product

import pytest

from app.reconcile.gstr2b_documents import Amounts, TaxDocument
from app.reconcile.purchase_registers import CombinedRegisters, combine, document_key, financial_year

GSTIN = "29ZZZCS1001A1ZG"
DAY = date(2026, 9, 5)


def row(
    number: str,
    register: str = "r0",
    line: int = 2,
    *,
    gstin: str = GSTIN,
    kind: str = "invoice",
    when: date = DAY,
    taxable: str = "1000.00",
    taxes: tuple[str, str, str, str] = ("0.00", "90.00", "90.00", "0.00"),
) -> TaxDocument:
    return TaxDocument(
        gstin=gstin,
        number=number,
        document_type=kind,  # type: ignore[arg-type]
        date=when,
        amounts=Amounts(Decimal(taxable), *(Decimal(tax) for tax in taxes)),
        document_id=register,
        locator=f"line:{line}",
    )


def register(name: str, documents: str) -> list[TaxDocument]:
    return [
        row(doc[0], name, line, taxable=f"{doc[1:] or 1}000.00")
        for line, doc in enumerate(documents.split(), start=2)
    ]


def together(*uploads: str) -> CombinedRegisters:
    """The uploads combined; one written exactly like an earlier one is the same file again."""
    files = list(dict.fromkeys(uploads))
    registers = [register(f"r{i}", documents) for i, documents in enumerate(files)]
    return combine(registers, [files.index(upload) for upload in uploads])


def at(rows: tuple[TaxDocument, ...]) -> list[str]:
    return [f"{r.number}@{r.document_id}:{r.locator.removeprefix('line:')}" for r in rows]


# -- What identifies a document, and what its values are -------------------------------------------


@pytest.mark.parametrize(
    ("day", "year"),
    [
        (date(2026, 3, 31), 2025),
        (date(2026, 4, 1), 2026),
        (date(2026, 12, 31), 2026),
        (date(2027, 1, 1), 2026),
    ],
)
def test_the_financial_year_starts_on_1_april(day: date, year: int) -> None:
    assert financial_year(day) == year


@pytest.mark.parametrize(
    "other",
    [
        row("SS/1", gstin="27ZZZCM2002B1ZL"),
        row("SS/1", kind="credit_note"),
        row("SS/1", kind="debit_note"),
        row("SS/1", when=date(2026, 3, 31)),
        row("SS/01"),
        row("SS /1"),
    ],
    ids=["gstin", "credit-note", "debit-note", "financial-year", "leading-zero", "spacing"],
)
def test_another_document(other: TaxDocument) -> None:
    this = row("SS/1")
    assert document_key(this) != document_key(other)
    found = combine([[this], [other]], [0, 1])
    assert (found.agreed, found.rows, found.repeated) == (True, (this, other), ())


def test_a_number_in_small_letters_is_the_same_document() -> None:
    """ISS-0069, as in the GSTR-2B match."""
    this, other = row("SS/1"), row("ss/1", "r1")
    assert document_key(this) == document_key(other)
    found = combine([[this], [other]], [0, 1])
    assert (found.agreed, found.rows, found.repeated) == (True, (this,), (other,))
    assert found.recased == {document_key(this)}


@pytest.mark.parametrize(
    ("registers", "recased"),
    [
        (["A B", "a B"], "A"),
        (["A", "A", "a"], "A"),  # the third writes it differently
        (["A", "B", "a b"], "AB"),
        (["A a"], ""),  # one register alone: booked twice
        (["A a", "a A"], ""),  # each of the two is on both registers as it is written
        (["A a", "A A"], "A"),
        (["A a2", "a A2"], "A"),  # A at both values, whichever way it is written
        (["A a2", "a2 A"], ""),
    ],
)
def test_documents_that_are_one_only_because_case_is_ignored(registers: list[str], recased: str) -> None:
    found = combine([register(f"r{i}", rows) for i, rows in enumerate(registers)], range(len(registers)))
    assert found.agreed
    assert sorted(key[2] for key in found.recased) == list(recased)


@pytest.mark.parametrize(
    "other",
    [
        row("a", when=date(2026, 9, 6)),
        row("a", taxable="1000.01"),
        row("a", taxes=("0.01", "90.00", "90.00", "0.00")),
        row("a", taxes=("0.00", "90.01", "90.00", "0.00")),
        row("a", taxes=("0.00", "90.00", "90.01", "0.00")),
        row("a", taxes=("0.00", "90.00", "90.00", "0.01")),
    ],
    ids=["date", "taxable", "igst", "cgst", "sgst", "cess"],
)
def test_the_same_document_with_another_value(other: TaxDocument) -> None:
    this = row("a")
    found = combine([[this], [other]], [0, 1])
    assert (found.agreed, found.differing, found.concerned) == (False, ((this, other),), (0, 1))


# -- Registers that fit together: rows kept, rows set aside ----------------------------------------


@pytest.mark.parametrize(
    ("uploads", "kept", "aside"),
    [
        (["a b"], ["a@r0:2", "b@r0:3"], []),
        # saved again twice, in another order
        (["a b c", "c b a", "b a c"], ["a@r0:2", "b@r0:3", "c@r0:4"],
         ["c@r1:2", "b@r1:3", "a@r1:4", "b@r2:2", "a@r2:3", "c@r2:4"]),
        # an extension, and an extension of that
        (["a", "a b", "a b c"], ["a@r0:2", "b@r1:3", "c@r2:4"], ["a@r1:2", "a@r2:2", "b@r2:3"]),
        # two branches, one saved again
        (["a b", "c d", "b a"], ["a@r0:2", "b@r0:3", "c@r1:2", "d@r1:3"], ["b@r2:2", "a@r2:3"]),
        # the whole month after its halves, and saved again
        (["a b", "c", "a b c", "c b a"], ["a@r0:2", "b@r0:3", "c@r1:2"],
         ["a@r2:2", "b@r2:3", "c@r2:4", "c@r3:2", "b@r3:3", "a@r3:4"]),
        # one register books a twice, in both of its copies: never merged
        (["a b a", "a a b"], ["a@r0:2", "b@r0:3", "a@r0:4"], ["a@r1:2", "a@r1:3", "b@r1:4"]),
        # booked twice at two values, the other way round
        (["a a2", "a2 a"], ["a@r0:2", "a@r0:3"], ["a@r1:2", "a@r1:3"]),
        # a register with no row in the period says nothing
        (["a", "", "a b"], ["a@r0:2", "b@r2:3"], ["a@r2:2"]),
        # the same file again is one register and is not set aside
        (["a b", "a b"], ["a@r0:2", "b@r0:3"], []),
        (["a", "b", "a"], ["a@r0:2", "b@r1:2"], []),
        (["a b", "b a", "a b"], ["a@r0:2", "b@r0:3"], ["b@r1:2", "a@r1:3"]),
    ],
)  # fmt: skip
def test_registers_that_fit_together(uploads: list[str], kept: list[str], aside: list[str]) -> None:
    found = together(*uploads)
    assert (found.agreed, found.differing, found.gone) == (True, (), ())
    assert (at(found.rows), at(found.repeated)) == (kept, aside)


def test_no_register_at_all() -> None:
    found = combine([], [])
    assert (found.agreed, found.rows, found.repeated) == (True, (), ())


# -- Registers that do not ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("uploads", "concerned", "gone"),
    [
        (["a b", "a"], (0, 1), ["b@r0:3"]),
        (["a b c", "b c d"], (0, 1), ["a@r0:2"]),
        # one register overlaps two others
        (["a b", "c d", "b c"], (0, 1, 2), ["a@r0:2", "d@r1:3"]),
        # the whole month, then one half of it; a separate branch is not concerned
        (["a b c", "z", "a b"], (0, 2), ["c@r0:4"]),
        # both copies of the earlier register are asked about
        (["a b", "b a", "a"], (0, 1, 2), ["b@r0:3", "b@r1:2"]),
        # b was taken out and is back: no register settles what another one meant
        (["a b", "a", "b a"], (0, 1), ["b@r0:3"]),
        # the halves fit the month, but the half exported again lacks what the month added to it
        (["a", "c", "a b c", "a b"], (2, 3), ["c@r2:4"]),
        # the older file uploaded again after the extension: as an older export uploaded last
        (["a", "a b", "a"], (0, 1), ["b@r1:3"]),
    ],
)
def test_a_document_gone_from_a_later_register(
    uploads: list[str], concerned: tuple[int, ...], gone: list[str]
) -> None:
    found = together(*uploads)
    assert not found.agreed
    assert (found.concerned, at(found.gone), found.differing) == (concerned, gone, ())


@pytest.mark.parametrize(
    ("uploads", "concerned", "differing"),
    [
        (["a b", "a b2"], (0, 1), [["b@r0:3", "b@r1:3"]]),
        (["a", "a a"], (0, 1), [["a@r0:2", "a@r1:2", "a@r1:3"]]),
        # a correction, and the correction saved again: two against one decides nothing
        (["a b", "a b2", "b2 a"], (0, 1, 2), [["b@r0:3", "b@r1:3", "b@r2:2"]]),
        # corrected and corrected back
        (["a b", "a b2", "b a"], (0, 1, 2), [["b@r0:3", "b@r1:3", "b@r2:2"]]),
        # the month disagrees with one half only
        (["a b", "c", "a b2 c"], (0, 2), [["b@r0:3", "b@r2:3"]]),
    ],
)
def test_a_document_with_several_values(
    uploads: list[str], concerned: tuple[int, ...], differing: list[list[str]]
) -> None:
    found = together(*uploads)
    assert not found.agreed
    assert (found.concerned, [at(rows) for rows in found.differing], found.gone) == (concerned, differing, ())


@pytest.mark.parametrize(
    ("uploads", "concerned", "again"),
    [
        (["a", "a b", "a"], (0, 1), {0}),
        (["a", "a b", "a", "a"], (0, 1), {0}),
        (["a b", "a", "a b"], (0, 1), set()),  # the first upload of "a b" is the one in question
        (["a b", "a", "a"], (0, 1), set()),  # "a" is the later one from its first upload on
        (["a", "a2", "a"], (0, 1), set()),  # other values: the order says nothing
        # later than "a z" from the start, than "a c" only as uploaded again
        (["a z", "a", "a c", "a"], (0, 1, 2), {1}),
        (["a", "b", "a b c", "b", "a"], (0, 1, 2), {0, 1}),
    ],
)
def test_a_register_that_is_later_only_as_it_was_uploaded_again(
    uploads: list[str], concerned: tuple[int, ...], again: set[int]
) -> None:
    found = together(*uploads)
    assert (found.concerned, found.again) == (concerned, again)


def test_both_kinds_of_disagreement_are_reported() -> None:
    found = together("a b c", "a2 b")
    assert [at(rows) for rows in found.differing] == [["a@r0:2", "a@r1:2"]]
    assert (at(found.gone), found.concerned) == (["c@r0:4"], (0, 1))


# -- Every set of registers, against the contract's rule for two applied to every two ---------------


def values(documents: str) -> dict[str, Counter[str]]:
    """Per document, how often the register books it at each value."""
    found: dict[str, Counter[str]] = {}
    for doc in documents.split():
        found.setdefault(doc[0], Counter())[doc] += 1
    return found


def by_pairs(uploads: Sequence[str]) -> tuple[set[str], set[str], set[int], set[int]]:
    """The slow way: each upload against each later one of another file. Documents with several
    values, documents gone from a later register, the files concerned, and those that lack documents of one
    that was not uploaded before them at first."""
    files = list(dict.fromkeys(uploads))
    differ: set[str] = set()
    gone: set[str] = set()
    concerned: set[int] = set()
    again: set[int] = set()
    for earlier, later in combinations(uploads, 2):
        old, new = values(earlier), values(later)
        shared = old.keys() & new.keys()
        if earlier == later or not shared:
            continue
        changed = {name for name in shared if old[name] != new[name]}
        lacking = old.keys() - new.keys()
        differ |= changed
        gone |= lacking
        if changed or lacking:
            concerned |= {files.index(earlier), files.index(later)}
        if lacking and uploads.index(later) < uploads.index(earlier):
            again.add(files.index(later))
    return differ, gone, concerned, again


def test_any_set_of_registers_is_judged_pair_by_pair() -> None:
    """Every sequence of up to four uploads out of these eleven files."""
    files = ["", "a", "a2", "a a", "b", "c", "a b", "b a", "a2 b", "b c", "c a b"]
    agreed = 0
    for uploads in chain.from_iterable(product(files, repeat=n) for n in range(1, 5)):
        found = together(*uploads)
        differ, gone, concerned, again = by_pairs(uploads)
        assert {rows[0].number for rows in found.differing} == differ, uploads
        assert {r.number for r in found.gone} == gone, uploads
        assert set(found.concerned) == concerned, uploads
        assert found.again == again, uploads
        if found.agreed:
            agreed += 1
            # each document from one register, as often as every register that has it books it
            booked = {name: n.total() for upload in uploads for name, n in values(upload).items()}
            assert Counter(r.number for r in found.rows) == booked, uploads
            assert len({(r.number, r.document_id) for r in found.rows}) == len(booked), uploads
    assert agreed > 1_000


def test_the_work_grows_with_the_rows_not_with_pairs_of_registers(monkeypatch: pytest.MonkeyPatch) -> None:
    """300 registers of 20 documents, all saved again: 12,000 rows are keyed a fixed number of times."""
    calls = 0

    def counted(tax_document: TaxDocument) -> tuple[str, str, str, int]:
        nonlocal calls
        calls += 1
        return document_key(tax_document)

    monkeypatch.setattr("app.reconcile.purchase_registers.document_key", counted)
    registers = [[row(f"{r % 300}/{n}", f"r{r}", n + 2) for n in range(20)] for r in range(600)]
    found = combine(registers, range(600))
    assert (found.agreed, len(found.rows), len(found.repeated)) == (True, 6_000, 6_000)
    assert calls <= 2 * 12_000
