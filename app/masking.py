"""Mask PAN, Aadhaar, TFN and bank account numbers before text reaches logs, alerts or audit data.

Lodgr API tokens are masked too, as defence in depth only: no code path hands a token to a log
(app.identity).

Matching errs towards masking: a masked invoice number in a log is harmless, a leaked TFN is not.
Aadhaar and TFN matches are confirmed with their check digits to keep ordinary amounts readable.
"""

from __future__ import annotations

import logging
import re
from typing import Any

_PAN = re.compile(r"\b[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]\b")
_AADHAAR = re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b")
_TFN = re.compile(r"\b\d{3}[ -]?\d{3}[ -]?\d{3}\b")
_API_TOKEN = re.compile(r"lodgr_[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])")  # app.identity.new_token
_BANK = re.compile(
    r"(?i)\b(a/c|acct|account|bsb)(\s*(no\.?|number|num|#))?\s*[:#-]?\s*"
    r"(?P<num>\d[\d -]{4,22}\d)"
)

# Verhoeff tables (Aadhaar check digit).
_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 8, 5],
]
_TFN_WEIGHTS = (1, 4, 3, 7, 5, 8, 6, 9, 10)


def _digits(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def verhoeff_valid(number: str) -> bool:
    check = 0
    for i, ch in enumerate(reversed(number)):
        check = _D[check][_P[i % 8][int(ch)]]
    return check == 0


def is_aadhaar(text: str) -> bool:
    digits = _digits(text)
    return len(digits) == 12 and digits[0] not in "01" and verhoeff_valid(digits)


def is_tfn(text: str) -> bool:
    digits = _digits(text)
    return len(digits) == 9 and sum(int(d) * w for d, w in zip(digits, _TFN_WEIGHTS, strict=True)) % 11 == 0


def _tail(value: str, keep: int) -> str:
    return "•" * max(len(value) - keep, 0) + value[-keep:]


def mask_text(text: str) -> str:
    def bank(m: re.Match[str]) -> str:
        num = m.group("num")
        return m.group(0)[: m.start("num") - m.start(0)] + _tail(_digits(num), 4)

    text = _API_TOKEN.sub("lodgr_[token]", text)
    text = _BANK.sub(bank, text)
    text = _PAN.sub(lambda m: _tail(m.group(0), 4), text)
    text = _AADHAAR.sub(
        lambda m: _tail(_digits(m.group(0)), 4) if is_aadhaar(m.group(0)) else m.group(0), text
    )
    text = _TFN.sub(lambda m: _tail(_digits(m.group(0)), 3) if is_tfn(m.group(0)) else m.group(0), text)
    return text


def mask_data(value: Any) -> Any:
    """Recursively mask every string inside dicts, lists and tuples."""
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, dict):
        return {k: mask_data(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask_data(v) for v in value]
    return value


class MaskingFilter(logging.Filter):
    """Logging filter that masks the fully formatted message (args included)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_text(record.getMessage())
        record.args = None
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = mask_text(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


def install_log_masking() -> None:
    """Attach the masking filter to every root handler (call after logging is configured)."""
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for handler in root.handlers:
        if not any(isinstance(f, MaskingFilter) for f in handler.filters):
            handler.addFilter(MaskingFilter())
