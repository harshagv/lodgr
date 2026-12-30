"""Money for the bank reconciliation: Decimal in, exact two-decimal strings out, never a float.

Amounts in a source document must already be whole paise (at most two decimals); anything else is
unreadable rather than rounded, so no figure is ever made to fit. Formatting is the shared
:func:`app.reconcile.shared.money`; only the India statement and Tally cell rule lives here.
"""

from __future__ import annotations

import re
from decimal import Decimal

from app.reconcile.shared import money as money
from app.reconcile.shared import read_amount

# Optional sign, digits, optional point and at most two decimals. No grouping commas, exponents,
# currency symbols or NaN/Infinity: those make the cell unreadable, never guessed. Nor more than 20 digits
# before the point: no account holds that much, and sums of longer ones would be rounded (Decimal keeps 28).
_AMOUNT = re.compile(r"^-?\d{1,20}(\.\d{1,2})?$")


class UnreadableAmount(ValueError):
    """A cell that should hold an amount does not hold an exact one."""


def parse_amount(text: str | None, *, blank_is_zero: bool = False) -> Decimal:
    """The exact amount in ``text``; a blank cell is zero only where the layout says so."""
    cell = (text or "").strip()
    if not cell and blank_is_zero:
        return Decimal("0.00")
    amount = read_amount(cell, _AMOUNT)
    if amount is None:
        raise UnreadableAmount("not an exact amount")
    return amount
