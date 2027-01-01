"""Format and check-digit validation for registration identifiers. Pure functions, no lookups.

- GSTIN: 15 characters, a 2-digit state code (00 is none), 12 alphanumerics (PAN, entity number, default ``Z``)
  and a check character computed with the GSTN mod-36 scheme (a Luhn variant over base 36).
- ABN: 11 digits; subtract 1 from the first digit, weight the digits 10, 1, 3, 5, ..., 19 and the
  sum must be divisible by 89 (ABR, "Format of the ABN"). None begins with 0 (ISS-0083): the first two are the check
  digits, and by that sum a pair from 10 to 99 fits any other nine.
- ACN: 9 digits; weight the first eight 8, 7, ..., 1. The last digit of the sum, taken from ten, is the ninth
  (0 for ten): the weighted sum of all nine ends with 0 (ASIC, Datastream Messages Specification 2.80, Appendix B,
  https://download.asic.gov.au/media/ftefncyp/messspec.pdf).
"""

from __future__ import annotations

import re

_BASE36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN = re.compile(r"^(?!00)[0-9]{2}[0-9A-Z]{13}$")
_ABN = re.compile(r"^[0-9]{11}$")
_ABN_WEIGHTS = (10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19)
_ACN = re.compile(r"^[0-9]{9}$")


def normalize_gstin(raw: str) -> str:
    """Upper-case and trim; GSTINs are case-insensitive on the portal."""
    return raw.strip().upper()


def gstin_check_char(first14: str) -> str:
    """The check character for the first 14 characters of a GSTIN (all in ``0-9A-Z``)."""
    total = 0
    for i, ch in enumerate(first14):
        product = _BASE36.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _BASE36[(36 - total % 36) % 36]


def gstin_is_valid(raw: str) -> bool:
    gstin = normalize_gstin(raw)
    return bool(_GSTIN.match(gstin)) and gstin_check_char(gstin[:14]) == gstin[14]


def normalize_abn(raw: str) -> str:
    """Drop spaces, the way ABNs are commonly written (``51 824 753 556``)."""
    return raw.replace(" ", "")


def abn_is_valid(raw: str) -> bool:
    abn = normalize_abn(raw)
    return not abn.startswith("0") and abn_adds_up(abn)


def abn_adds_up(abn: str) -> bool:
    """Whether it is eleven digits with the sum of an ABN. Some have it that begin with 0, and are none."""
    if not _ABN.match(abn):
        return False
    digits = [int(d) for d in abn]
    digits[0] -= 1
    return sum(w * d for w, d in zip(_ABN_WEIGHTS, digits, strict=True)) % 89 == 0


def acn_is_valid(raw: str) -> bool:
    acn = raw.replace(" ", "")
    return (
        bool(_ACN.match(acn))
        and sum(w * int(d) for w, d in zip((*range(8, 0, -1), 1), acn, strict=True)) % 10 == 0
    )
