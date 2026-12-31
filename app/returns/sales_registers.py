"""One set of sales register lines out of a client's uploaded registers (ISS-0105), and what a firm is told of it.

The contract, with its reasons, is tests/scenarios/in/test_sales_registers_in.py, items 1 to 12; the numbers below are
its items. This module reads no file: it is given the lines dated in the period, a list for each register.

**What it guards against.** First a tax that is too low, because two sales are taken for one; then one that is too high,
because one sale is counted twice. Every two registers must fit (5), or nothing is counted and the registers that do not
are named. The order of the uploads decides only which copy of a line is counted and cited.

- **Separate:** no document in common, and nothing that shows one sale under two numbers (6, :func:`_signs`).
- **The same:** all documents in common and said the same, and enough of them to prove one register (4,
  :func:`prove_one_register`).
- **A part and the whole:** the same, but one lacks documents of the other, and each of these is on a third register that
  has nothing in common with the one that lacks it.

Two registers that each lack documents of the other are not a part and the whole, even if third registers have all of
these: the contract does not say that such registers fit, so there is no figure.

A register is one bit of an int, so the registers that have a document are one int. Two registers are compared by what
their lines say, a small int for all lines that say the same, so a comparison is a few operations on sets.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import cached_property
from itertools import combinations, permutations
from typing import Any, Literal

from app.reconcile.gstr2b_documents import MAX_DOCUMENT_NUMBER, REGISTER_TYPES
from app.returns.sales_register import SalesLine

Document = tuple[str, str]  # its type, and its number as numbers are compared, "" for none (2)

DAY_TOTALS = 6  # a month has no more than five of any weekday, so what comes once a week proves nothing (4b)
_SPACES = re.compile(r"\s+")
_FIRST_ZEROS = re.compile(r"(?<![0-9])0+(?=[0-9])")  # of a group of digits, but for its last digit
_AMOUNTS = ("taxable_value", "igst", "cgst", "sgst", "cess")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")  # control characters, and all that ends a line


def _document(line: SalesLine) -> Document:
    return (line.document_type, line.compared_number)


def _says(line: SalesLine) -> Hashable:
    """All that is compared of a line but its number (3), with its type."""
    place = line.place_of_supply
    if place.isdigit():
        place = _FIRST_ZEROS.sub("", place)
    return (line.document_type, line.date, line.customer, place, line.supply_type, line.amounts)


def prove_one_register(lines: Iterable[SalesLine]) -> bool:
    """Whether two registers that both have these lines are one (4): a numbered document names a registered customer, or
    the lines come to enough different totals by day."""
    by_day: dict[date, Decimal] = defaultdict(Decimal)
    for line in lines:
        if line.compared_number and line.registered_customer:
            return True
        by_day[line.date] += line.amounts.taxable_value
    return len(set(by_day.values())) >= DAY_TOTALS


class _Register:
    """One register as it is compared. A line is known by its place in ``lines``."""

    def __init__(self, lines: Sequence[SalesLine], known: dict[Hashable, int]) -> None:
        """``known`` has the int of everything a line said so far, on any register."""
        self.lines = lines
        self.says = [known.setdefault(_says(line), len(known)) for line in lines]
        self.documents: dict[Document, list[int]] = defaultdict(list)
        for place, line in enumerate(lines):
            self.documents[_document(line)].append(place)
        self.said = {
            document: sorted(self.says[place] for place in places)
            for document, places in self.documents.items()
        }
        self.apart = 0  # the registers that have no document in common with this one, as bits

    def places(self, documents: Iterable[Document]) -> list[int]:
        return [place for document in documents for place in self.documents[document]]

    # What the signs of item 6 compare.

    @cached_property
    def bare_numbers(self) -> list[Document]:
        """Each line's document, its number without spaces and without the zeros a group of digits begins with."""
        return [
            (kind, _FIRST_ZEROS.sub("", _SPACES.sub("", number)))
            for kind, number in map(_document, self.lines)
        ]

    @cached_property
    def distinct_bare_numbers(self) -> frozenset[Document]:
        return frozenset(self.bare_numbers)

    @cached_property
    def said_of_registered(self) -> frozenset[int]:
        return frozenset(says for says, x in zip(self.says, self.lines, strict=True) if x.registered_customer)

    @cached_property
    def how_often(self) -> Counter[int]:
        return Counter(self.says)

    @cached_property
    def unregistered_total(self) -> tuple[Decimal, ...]:
        lines = [line for line in self.lines if not line.registered_customer]
        return tuple(sum((getattr(x.amounts, name) for x in lines), Decimal(0)) for name in _AMOUNTS)


# Places in the one and in the other of two registers.
_Places = tuple[Sequence[int], Sequence[int]]
_NONE: _Places = ((), ())


def _signs(one: _Register, other: _Register) -> _Places:
    """The lines that show that two registers without a common document may have a sale in common all the same, under two
    numbers (6)."""
    numbers = one.distinct_bare_numbers & other.distinct_bare_numbers
    says = set(one.said_of_registered & other.said_of_registered)
    both = one.how_often & other.how_often
    if 2 * both.total() >= min(len(one.lines), len(other.lines)):
        says |= both.keys()
    same_total = one.unregistered_total == other.unregistered_total and any(one.unregistered_total)
    if not (numbers or says or same_total):
        return _NONE

    def of(register: _Register) -> list[int]:
        return [
            place
            for place, line in enumerate(register.lines)
            if register.bare_numbers[place] in numbers
            or register.says[place] in says
            or (same_total and not line.registered_customer)
        ]

    return of(one), of(other)


@dataclass(frozen=True)
class _Misfit:
    """Why two registers do not fit; nothing at all if they do."""

    differing: Set[Document] = frozenset()  # what they do not say the same of
    lacking: _Places = _NONE  # the lines of documents that the other one lacks
    doubtful: _Places = _NONE  # perhaps one sale, perhaps two

    def __bool__(self) -> bool:
        return bool(self.differing) or any(self.lacking) or any(self.doubtful)


def _compare(one: _Register, other: _Register, holders: Mapping[Document, int]) -> _Misfit:
    """Whether two registers fit in one of the three ways (5). ``holders``: the registers that have a document, as bits."""
    common = one.documents.keys() & other.documents.keys()
    if not common:
        return _Misfit(doubtful=_signs(one, other))
    same = [document for document in common if one.said[document] == other.said[document]]
    differing = common.difference(same)
    if not prove_one_register(one.lines[place] for place in one.places(same)):
        return _Misfit(differing, doubtful=(one.places(same), other.places(same)))
    only_one, only_other = one.documents.keys() - common, other.documents.keys() - common
    unexplained_one = {document for document in only_one if not holders[document] & other.apart}
    unexplained_other = {document for document in only_other if not holders[document] & one.apart}
    if only_one and only_other and not (unexplained_one or unexplained_other):
        unexplained_one, unexplained_other = only_one, only_other  # neither is the whole
    return _Misfit(differing, lacking=(one.places(unexplained_one), other.places(unexplained_other)))


Lines = tuple[SalesLine, ...]


@dataclass(frozen=True)
class CombinedRegisters:
    """What the registers come to, all lines in upload order. Where they fit, ``lines`` to ``recased`` are filled; where
    they do not, only the rest, which is the reason."""

    registers: int  # how many there are
    lines: Lines = ()  # each document once, from the first register that has it
    behind: tuple[int, ...] = ()  # the registers that these rest on, by their place (11)
    repeated: Lines = ()  # the lines of those documents on later registers, not counted
    recased: tuple[
        Lines, ...
    ] = ()  # each document that is one, on several registers, only as case is ignored
    concerned: tuple[int, ...] = ()  # the registers that do not fit with another, by their place
    differing: tuple[Lines, ...] = ()  # each document that two registers do not say the same of
    lacking: Lines = ()  # of documents that one register lacks, though what they have in common proves one register
    doubtful: Lines = ()  # perhaps one sale, perhaps two

    @property
    def counted_once(self) -> int:
        """How many documents are on more than one register."""
        return len({_document(line) for line in self.repeated})


def combine(registers: Sequence[Sequence[SalesLine]]) -> CombinedRegisters:
    """The lines of ``registers`` put together, given in upload order, each with at least one line."""
    known: dict[Hashable, int] = {}
    held = [_Register(lines, known) for lines in registers]
    holders: dict[Document, int] = defaultdict(int)
    for i, register in enumerate(held):
        for document in register.documents:
            holders[document] |= 1 << i
    pairs = list(combinations(enumerate(held), 2))
    for (i, one), (j, other) in pairs:
        if one.documents.keys().isdisjoint(other.documents):
            one.apart |= 1 << j
            other.apart |= 1 << i

    concerned: set[int] = set()
    differing: set[Document] = set()
    lacking: set[tuple[int, int]] = set()  # a line: its register, and its place there
    doubtful: set[tuple[int, int]] = set()
    for (i, one), (j, other) in pairs:
        if misfit := _compare(one, other, holders):
            concerned |= {i, j}
            differing |= misfit.differing
            for found, places in ((lacking, misfit.lacking), (doubtful, misfit.doubtful)):
                found.update((i, place) for place in places[0])
                found.update((j, place) for place in places[1])

    def lines_of(document: Document) -> Lines:
        return tuple(x.lines[place] for x in held for place in x.documents.get(document, ()))

    if concerned:
        return CombinedRegisters(
            registers=len(held),
            concerned=tuple(sorted(concerned)),
            differing=tuple(lines_of(document) for document in holders if document in differing),
            lacking=tuple(held[i].lines[place] for i, place in sorted(lacking)),
            doubtful=tuple(held[i].lines[place] for i, place in sorted(doubtful)),
        )

    lines: list[SalesLine] = []
    repeated: list[SalesLine] = []
    for i, register in enumerate(held):
        for line in register.lines:
            earlier = holders[_document(line)] & ((1 << i) - 1)
            (repeated if earlier else lines).append(line)
    several = [document for document, bits in holders.items() if bits & (bits - 1)]
    return CombinedRegisters(
        registers=len(held),
        lines=tuple(lines),
        behind=_behind(held, holders),
        repeated=tuple(repeated),
        recased=tuple(lines_of(document) for document in several if _recased(document, held)),
    )


def _behind(held: Sequence[_Register], holders: Mapping[Document, int]) -> tuple[int, ...]:
    """The registers that what is counted rests on, of registers that fit (11): those of which a line is counted, and those
    that make a part and the whole fit, as they have what the part lacks. Where several do, one is enough, so a copy is not
    among them."""
    behind = 0  # as bits
    for bits in holders.values():
        behind |= bits & -bits  # the first register that has the document
    needed: set[int] = set()  # for each document that a part lacks, the registers of which one is needed
    for (i, part), (_, whole) in permutations(enumerate(held), 2):
        if not whole.apart >> i & 1:
            lacking = whole.documents.keys() - part.documents.keys()
            needed |= {holders[document] & part.apart for document in lacking}
    # Those without a choice come first: what they bring can be enough for others.
    for bits in sorted(needed, key=lambda bits: (bits.bit_count(), bits)):
        if not bits & behind:
            behind |= bits & -bits
    return tuple(i for i in range(len(held)) if behind >> i & 1)


def _recased(document: Document, held: Iterable[_Register]) -> bool:
    """Whether the registers that have ``document`` do not all write its number alike, line for line."""
    ways = [
        sorted((x.says[place], x.lines[place].number) for place in x.documents[document])
        for x in held
        if document in x.documents
    ]
    return any(way != ways[0] for way in ways)


# -- What a firm is told (12) ---------------------------------------------------------------------

Finding = Literal[
    "repeated_documents",
    "number_written_differently",
    "document_differs",
    "not_on_every_register",
    "perhaps_one_sale",
]

# How a register is withdrawn: word for word in every text below, in the summary and in README. A firm that withdraws a
# register whose sales are on no other gets a tax that is too low, and nothing says so.
WITHDRAWING = (
    "A partner or manager can withdraw a register, with a reason. Once a register is withdrawn, none of its sales count, in "
    "any month. So withdraw one only if every sale on it that is right is also on a register that stays. If not, correct it "
    "and upload it again first, and then withdraw the old one."
)
_ONE_REGISTER = (
    "upload one register that has each sale of these registers once, and then withdraw those it replaces: all lines of one "
    "register are counted."
)
_DIFFERENT_SALES = f"If these are different sales, {_ONE_REGISTER}"
_AGAIN = "Then draft the return again."
_UNTIL_THEN = "Then draft the return again; until then Table 3.1 has no figure."
FIX: dict[Finding, str] = {
    "repeated_documents": (
        "These lines repeat documents of a sales register uploaded earlier, with the same values, and were not counted "
        "again. Nothing to do if a register was saved or exported again, or parts of the month were uploaded beside the "
        f"whole. {_DIFFERENT_SALES} {WITHDRAWING} {_AGAIN}"
    ),
    "number_written_differently": (
        "The number of each of these documents is not written alike on every sales register, but only upper and lower "
        "case differ. That is ignored, so it was counted as one document. Nothing to do if that is right. "
        f"If the numbers belong to different sales, correct the wrong one, {_ONE_REGISTER} {WITHDRAWING} {_AGAIN}"
    ),
    "document_differs": (
        "The sales registers do not say the same of this document: its date, customer GSTIN, place of supply, supply type "
        "or amounts differ, or it has more lines on one of them. Check the document: every register that is wrong or out "
        f"of date has to be corrected or withdrawn. {WITHDRAWING} {_DIFFERENT_SALES} {_UNTIL_THEN}"
    ),
    "not_on_every_register": (
        "These documents are on only one of two sales registers that were taken for one, because they have other documents "
        "in common. If one is the whole month and the other a part of it, withdraw the part if all its sales are on the "
        "whole, or upload the other parts. Never withdraw the whole while a part is missing. If documents were added or "
        "cancelled since, withdraw the older register. If documents in common are on one of them by mistake, or because two "
        "parts of the month overlap, that register is the one to correct. Take them out of it. If a document in common is "
        f"two different sales, {_ONE_REGISTER} {WITHDRAWING} {_UNTIL_THEN}"
    ),
    "perhaps_one_sale": (
        "These lines can be the same sales on two sales registers, or different sales that only look alike; the files do "
        "not show which. If all sales of a register are on one that stays, withdraw it. That is so for a copy, and for "
        "every part of the month beside the whole. If only some sales of a register are on another one too, that register "
        f"is the one to correct. Take them out of it. {WITHDRAWING} {_DIFFERENT_SALES} {_UNTIL_THEN}"
    ),
}

# The same two of a table that is given, for whoever signs the return: with how many documents they are, and how many lines
# were left out, as all lines without a number are one document.
NOTES: dict[Finding, str] = {
    "repeated_documents": (
        "{} document(s) are on more than one sales register, with the same values, and were counted once; {} line(s) that "
        "repeat them were left out. Nothing to do if a register was saved or exported again, or parts of the month were "
        f"uploaded beside the whole. {_DIFFERENT_SALES} {WITHDRAWING} {_AGAIN}"
    ),
    "number_written_differently": (
        "{} document(s) are on more than one sales register only because upper and lower case is ignored in a document "
        "number, and each was counted as one document. Nothing to do if that is right; the task of the draft shows how "
        "each number is written (register_findings). If the numbers belong to different sales, correct the wrong one, "
        f"{_ONE_REGISTER} {WITHDRAWING} {_AGAIN}"
    ),
}


def _shown(number: str) -> str:
    """A number as a finding has it: any text can stand in that column, also lines of the file between two stray quotation
    marks. No longer than a document number is, and with U+FFFD for what a text in the database or on a screen cannot be."""
    return _CONTROL.sub("\ufffd", number[:MAX_DOCUMENT_NUMBER])


def _finding(name: Finding, lines: Iterable[SalesLine], **extra: Any) -> dict[str, Any]:
    return {
        "finding": name,
        **extra,
        "lineage": [line.lineage() for line in lines],
        "suggested_fix": FIX[name],
    }


def register_findings(found: CombinedRegisters) -> tuple[dict[str, Any], ...]:
    """What there is to say of the registers; where they do not fit, only what is the reason."""
    findings = []
    if found.repeated:
        findings.append(_finding("repeated_documents", found.repeated))
    if found.recased:
        written = [
            {
                "document_type": REGISTER_TYPES[lines[0].document_type],
                "register": list(dict.fromkeys(_shown(line.number) for line in lines)),
            }
            for lines in found.recased
        ]
        cited = [line for lines in found.recased for line in lines]
        findings.append(_finding("number_written_differently", cited, documents=written))
    for lines in found.differing:
        kind, number = REGISTER_TYPES[lines[0].document_type], _shown(lines[0].number)
        findings.append(_finding("document_differs", lines, document_type=kind, document_number=number))
    if found.lacking:
        findings.append(_finding("not_on_every_register", found.lacking))
    if found.doubtful:
        findings.append(_finding("perhaps_one_sale", found.doubtful))
    return tuple(findings)


def remark(found: CombinedRegisters) -> str:
    """What the summary of the draft's task says of the registers, with a space before it. It says how many there were, also
    of one: only the firm knows how many the client sent."""
    if found.concerned:
        return (
            f" Table 3.1 has no figure: {len(found.concerned)} sales registers for the period do not fit together. See "
            f"register_findings for the lines and what to do. {WITHDRAWING}"
        )
    said = f" Table 3.1 was put together from {found.registers} sales register{'s' if found.registers > 1 else ''}."
    if found.repeated:
        said += (
            f" {found.counted_once} document(s) are on more than one of them and were counted once; "
            f"{len(found.repeated)} line(s) that repeat them were left out."
        )
    if found.recased:
        said += (
            f" {len(found.recased)} document(s) were recognised only because upper and lower case is ignored in a "
            "document number."
        )
    return said + (" See register_findings." if found.repeated else "")
