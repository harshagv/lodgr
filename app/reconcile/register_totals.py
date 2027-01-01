"""Whether the Total of each line in a register is the sum of its amounts (ISS-0142): one rule for sales and purchases. The
contract is tests/scenarios/in/test_register_totals_in.py, rule 1.

A file that breaks off inside the Total of a line is still a register, and nothing but that Total shows that lines are gone. So
both readers show :class:`Totals` each line while they read it, and mark those whose Total is off (``total_off``). A Total
serves for nothing else: no figure is made of it, and registers are compared without it.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # the reader of purchases is there too, and takes this module
    from app.reconcile.gstr2b_documents import Amounts

# How far a Total may be from the sum: many programs round an invoice to whole rupees.
ROUNDED = Decimal("1.00")
_NUMBER = re.compile(r"-?[0-9]+(?:\.([0-9]*))?")


class Totals:
    """The Totals of one register, line by line as it is read."""

    def __init__(self) -> None:
        self._sums: list[Decimal] = []  # of each line
        self._no_number: set[int] = set()  # the lines whose Total is none, by index
        self._unequal: dict[int, Decimal] = {}  # the Totals that are not the sum of their own line
        # For the last one, how the amounts of the file are written:
        self._last = ""
        self._empty = 0  # Totals
        self._other_decimals = 0  # Totals that have more or fewer than two
        self._two_decimals = True  # whether all other amounts have two

    def add(self, kind: str, cells: Sequence[str], amounts: Amounts) -> None:
        """The next line: its Document Type, its ``cells`` from Taxable Value to Total, and the ``amounts`` in them."""
        taxable, igst, cgst, sgst, cess, total = map(str.strip, cells)
        own = amounts.taxable_value + amounts.itc
        line = len(self._sums)
        self._sums.append(own)
        self._last = total
        if self._two_decimals:
            points = taxable[-3:-2], igst[-3:-2], cgst[-3:-2], sgst[-3:-2], cess[-3:-2]
            self._two_decimals = points == (".", ".", ".", ".", ".")
        if total == str(own):  # with two decimals, and so it is on most lines
            return
        number = _NUMBER.fullmatch(total)
        if number is None:
            if total:
                self._no_number.add(line)
            else:
                self._empty += 1
            return
        self._other_decimals += len(number[1] or "") != 2
        value = Decimal(total)
        if kind.strip() == "Credit Note":  # some programs write a minus there
            value = abs(value)
        if abs(value - own) > ROUNDED:
            self._unequal[line] = value

    def off(self, documents: Iterable[tuple[str, str, str]]) -> set[int]:
        """The lines whose Total is off, by index. ``documents`` says of each line which document it is of: the type, the
        other party and the number. Many programs repeat the Total of an invoice on each of its lines."""
        off = set(self._no_number)
        if self._unequal:
            of_line = list(documents)
            sums: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
            for document, own in zip(of_line, self._sums, strict=True):
                sums[document] += own
            for line, value in self._unequal.items():
                document = of_line[line]
                if not document[2] or abs(value - sums[document]) > ROUNDED:
                    off.add(line)
        if self._cut_short:
            off.add(len(self._sums) - 1)
        return off

    @property
    def _cut_short(self) -> bool:
        """Whether the last Total of the file, where a cut shows, is written unlike everything else: empty though no other
        Total is, or with fewer than two decimals though every other amount has two."""
        if not self._last:
            return self._empty == 1
        number = _NUMBER.fullmatch(self._last)
        fewer = number is not None and len(number[1] or "") < 2
        return fewer and self._two_decimals and self._other_decimals == 1
