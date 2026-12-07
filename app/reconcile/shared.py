"""Money and lineage helpers shared by every reconcile kind (ISS-0018).

Money is a ``Decimal`` held exactly to the cent (paise or cents), never a float, and is never
rounded here: a value two decimals cannot hold exactly is refused, so no figure is made to fit.
What a source cell may look like (a sign, grouping commas, how many digits) stays each kind's own
rule, passed in as a pattern; this module only turns text that passed it into a ``Decimal``.

A lineage entry points at where a figure came from: ``{"document_id", "locator"}`` for an uploaded
document, ``{"connector", "locator"}`` for a connector's answer.
"""

from __future__ import annotations

import re
from decimal import Decimal

CENT = Decimal("0.01")
Lineage = dict[str, str]


class InexactAmount(ValueError):
    """A value that two decimals cannot hold without rounding it."""


def read_amount(text: str, pattern: re.Pattern[str]) -> Decimal | None:
    """The amount ``text`` spells, exactly as written (grouping commas dropped), when ``text``
    matches the kind's ``pattern``; None when it does not."""
    if not pattern.match(text):
        return None
    return Decimal(text.replace(",", ""))


def to_cents(value: Decimal) -> Decimal | None:
    """``value`` with exactly two decimals; None (never a rounded value) when that would change it,
    or when it is NaN. Infinity, or a value too large for the context, raises InvalidOperation."""
    exact = value.quantize(CENT)
    return exact if exact == value else None


def money(value: Decimal) -> str:
    """``value`` as a two-decimal string (``-22420.50``); zero is always ``0.00``, never ``-0.00``.
    Raises :class:`InexactAmount` rather than rounding, and TypeError for a float (or anything else
    that is not a Decimal)."""
    if not isinstance(value, Decimal):
        raise TypeError("money is a Decimal, never a float")
    exact = to_cents(value)
    if exact is None:
        raise InexactAmount("amount is not in whole paise or cents")
    return f"{exact:f}" if exact else "0.00"


def line_locator(line: int) -> str:
    """The locator of a 1-based physical line in a CSV (the header is line 1)."""
    return f"line:{line}"


def document_ref(document_id: str, locator: str) -> Lineage:
    return {"document_id": document_id, "locator": locator}


def connector_ref(connector: str, locator: str) -> Lineage:
    return {"connector": connector, "locator": locator}
