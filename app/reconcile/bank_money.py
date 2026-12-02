"""Money for the bank reconciliation: Decimal in, exact two-decimal strings out, never a float.

Amounts in a source document must already be whole paise (at most two decimals); anything else is
unreadable rather than rounded, so no figure is ever made to fit.
"""

from __future__ import annotations

import re
from decimal import Decimal

# Optional sign, digits, optional point and at most two decimals. No grouping commas, exponents,
# currency symbols or NaN/Infinity: those make the cell unreadable, never guessed.
_AMOUNT = re.compile(r"^-?\d+(\.\d{1,2})?$")


class UnreadableAmount(ValueError):
    """A cell that should hold an amount does not hold an exact one."""


def parse_amount(text: str | None, *, blank_is_zero: bool = False) -> Decimal:
    """The exact amount in ``text``; a blank cell is zero only where the layout says so."""
    cell = (text or "").strip()
    if not cell and blank_is_zero:
        return Decimal("0.00")
    if not _AMOUNT.match(cell):
        raise UnreadableAmount("not an exact amount")
    return Decimal(cell)


def money(value: Decimal) -> str:
    """``value`` as a two-decimal string (``-22420.50``); zero is always ``0.00``.

    Every value reaching here is a sum of whole-paise amounts, so the format never rounds.
    """
    if value == 0:
        return "0.00"
    if value != value.quantize(Decimal("0.01")):
        raise ValueError("amount is not in whole paise")
    return f"{value:.2f}"
