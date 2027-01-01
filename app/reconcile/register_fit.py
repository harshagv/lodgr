"""Whether the registers of a period fit together: one rule for a client's sales registers (app/returns/sales_registers.py,
ISS-0105) and for its purchase registers (app/reconcile/purchase_registers.py, ISS-0115).

The contract is items 5 and 11 of tests/scenarios/in/test_sales_registers_in.py, and "Several purchase registers" of
tests/scenarios/in/test_itc_match_in.py. This module knows only which documents are on which register. What a document is,
when two registers say the same of it, and what else can speak against them is not the same for sales and for purchases, so
each of the two says that for itself. What a firm is told of withdrawing a register is one text (:func:`withdrawing`).

Two registers fit if they have no document in common, or the same ones, or if they are **a part and the whole:** one lacks
documents of the other, and each of these is on a third register that has no document in common with the one that lacks it.
Two that each lack documents of the other never fit, even if third registers have all of these: neither is the whole. The
order of the uploads plays no part in it.

A register is one bit of an int, so a set of registers is an int. Documents that are on the same registers are one kind, and
a set of kinds is an int as well. So two registers are compared with a few operations, however many lines they have, and a
client who uploads hundreds of small ones does not hold up the worker.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Hashable, Iterator, Sequence
from functools import reduce
from itertools import chain, combinations, compress
from operator import or_


def _bits(members: int) -> Iterator[int]:
    """1 or 0 for each place up to the last member's: what itertools.compress takes to pick the members."""
    return map(int, f"{members:b}"[::-1])


class Fit[Document: Hashable]:
    """Which of several registers have which documents. A register is known by its place, a set of them by their bits."""

    def __init__(self, registers: Sequence[Collection[Document]]) -> None:
        """``registers``: the documents of each, in upload order."""
        self.holders: dict[Document, int] = {}  # the registers that have a document
        for i, documents in enumerate(registers):
            for document in documents:
                self.holders[document] = self.holders.get(document, 0) | 1 << i
        self._kinds: dict[int, list[Document]] = defaultdict(list)  # those that just these registers have
        for document, holders in self.holders.items():
            self._kinds[holders].append(document)
        place = {holders: k for k, holders in enumerate(self._kinds)}
        holders_of = [set(map(self.holders.__getitem__, documents)) for documents in registers]
        # For each register: those that have no document in common with it, the kinds it has, and the kinds that those have.
        everyone = (1 << len(registers)) - 1
        self.apart = [everyone & ~reduce(or_, several, 1 << i) for i, several in enumerate(holders_of)]
        self._has = [sum(1 << place[holders] for holders in several) for several in holders_of]
        self._apart_have = [reduce(or_, compress(self._has, _bits(apart)), 0) for apart in self.apart]

    def pairs(self) -> Iterator[tuple[int, int]]:
        """Every two registers with a document in common."""
        for one, other in combinations(range(len(self.apart)), 2):
            if not self.apart[one] >> other & 1:
                yield one, other

    def lacking(self, one: int, other: int) -> tuple[int, int]:
        """The kinds of documents (:meth:`documents`) for which two registers with others in common do not fit: those of the
        one that the other lacks, and those of the other that the one lacks. 0 and 0 if they are the same, or a part and the
        whole."""
        only_one, only_other = self._has[one] & ~self._has[other], self._has[other] & ~self._has[one]
        on_no_third = only_one & ~self._apart_have[other], only_other & ~self._apart_have[one]
        if only_one and only_other and not any(on_no_third):
            return only_one, only_other  # neither is the whole
        return on_no_third

    def documents(self, kinds: int) -> Iterator[Document]:
        return chain.from_iterable(compress(self._kinds.values(), _bits(kinds)))

    def behind(self) -> tuple[int, ...]:
        """The registers that what is counted rests on, if all fit: of every document the first one that has it; and those that
        make a part and the whole fit, as they have what the part lacks. Where several do, one is enough, so a copy is not
        among them."""
        behind = reduce(or_, (holders & -holders for holders in self._kinds), 0)
        # For each document that a part lacks of a whole, the registers of which one is needed.
        needed = {
            holders & apart
            for part, apart in enumerate(self.apart)
            for holders in self._kinds
            if not holders >> part & 1 and holders & ~apart
        }
        # Those without a choice come first: what they bring can be enough for others.
        for several in sorted(needed, key=lambda registers: (registers.bit_count(), registers)):
            if not several & behind:
                behind |= several & -several
        return tuple(i for i in range(len(self.apart)) if behind >> i & 1)


def withdrawing(what: str) -> str:
    """How a register of ``what``, "sale" or "purchase", is withdrawn (item 12 a to c): word for word in every text that
    speaks of it, and in README; only the red flag ``dates_look_wrong`` has no room for it, and says the same in short.
    Whoever withdraws a register whose sales or purchases are on no other gets a wrong tax, and nothing says so."""
    return (
        f"A partner or manager can withdraw a register, with a reason. Once a register is withdrawn, none of its {what}s "
        f"count, in any month. So withdraw one only if every {what} on it that is right is also on a register that stays. If "
        "not, correct it and upload it again first, and then withdraw the old one."
    )
