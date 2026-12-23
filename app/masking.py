"""Mask PAN, Aadhaar, TFN and bank account numbers before text reaches logs, alerts or audit data.

Lodgr API tokens are masked too, as defence in depth only: no code path hands a token to a log
(app.identity).

Matching errs towards masking: a masked invoice number in a log is harmless, a leaked TFN is not.
Aadhaar and TFN matches are confirmed with their check digits to keep ordinary amounts readable.
A number written otherwise is the same number: in lower case, joined to an underscore, after the
backslash-n of quoted data, percent-encoded, or with the "+" of a query for its spaces. Only the number
is replaced; the text around it stays as it came, encoded where it was.

Logs (ISS-0068): ``install_log_masking`` puts this on every line the process logs, whoever logs it, and
on what Python would print by itself: warnings, and errors nothing caught.

Not masked: a GSTIN or an ABN (public register numbers); a bank number with no word before it that calls
it one; names and other words, which an error may quote. A database statement's values stay out of its
error altogether (``hide_parameters``, app.db), but PostgreSQL may still quote a row in its own words.
"""

from __future__ import annotations

import contextlib
import logging
import re
import sys
import threading
import traceback
from bisect import bisect_left
from collections.abc import Callable
from functools import partial
from types import TracebackType
from typing import Any

from app.identifiers import abn_is_valid

# A number starts where no letter or digit stands before it, or after an escape of quoted data (\n, \xa0,
# \u2028), which ends in one. No pattern takes any character for a sign of ours: whatever stands beside a
# number, the text may have come with it.
_START = r"(?:(?<![A-Za-z\d])|(?<=\\[abfnrtv])|(?<=\\x[0-9A-Fa-f]{2})|(?<=\\u[0-9A-Fa-f]{4}))"
_END = r"(?![A-Za-z\d])"


def _grouped(first: str, *others: str) -> re.Pattern[str]:
    """A number of digits in groups. "more" is what would make another one with its last group."""
    rest = "".join(rf"[ -]?{group}" for group in others)
    return re.compile(rf"(?=\d){_START}(?P<num>{first}{rest}){_END}(?=(?P<more>{rest})?)")


# Anyone can choose the address that is logged, so no pattern may take more than linear time (never two
# "\s*" that can share the same spaces), and each looks at the first character before anything else.
_API_TOKEN = re.compile(r"(?P<num>lodgr_[A-Za-z0-9_-]{43,})(?P<more>)")  # app.identity.new_token
_BANK = re.compile(
    r"(?=[ABab])" + _START + r"(?i:a/c|acct|account|bsb)(?:\s*(?i:no\.?|number|num|#))?\s*(?:[:#-]\s*)?"
    r"(?P<num>\d[\d -]{4,22}\d+)(?=(?P<more>[ -]\d)?)"
)
_ABN = _grouped(r"\d{2}", r"\d{3}", r"\d{3}", r"\d{3}")
_PAN = re.compile(
    r"(?=[A-Za-z])" + _START + r"(?P<num>(?i:[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]))(?P<more>)" + _END
)
_AADHAAR = _grouped(r"\d{4}", r"\d{4}", r"\d{4}")
_TFN = _grouped(r"\d{3}", r"\d{3}", r"\d{3}")

_ENCODED = re.compile(r"%([0-9A-Fa-f]{2})")
_ENCODED_AGAIN = re.compile(r"%(?:25)*([0-9A-Fa-f]{2})")  # %5A, and %255A or %25255A
# An address goes on over the spaces inside a number: they are gone once it is masked.
_UNSPACED = r"(?:\S|(?<=[\d•-]) +(?=[^\s%]))*"
_ADDRESS = re.compile(r"[/?]" + _UNSPACED)
_QUERY = re.compile(r"\?" + _UNSPACED)
# Put where nothing is to be found. No pattern names it, so one that came with the text is harmless.
_NOTHING = "\0"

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
    return "•" * max(len(value) - keep, 0) + value[max(len(value) - keep, 0) :]


def _bank_shown(num: str, more: str | None) -> str | None:
    digits = _digits(num)
    return _tail(digits, 0 if more else 4) if len(digits) > 4 else None


def _checked(is_one: Callable[[str], bool], keep: int) -> Callable[[str, str | None], str | None]:
    """What to show for a number with check digits: its last ``keep`` digits, unless they and the digits
    that follow are a number too. That one would be left whole, or masked only when masked again."""

    def shown(num: str, more: str | None) -> str | None:
        digits = _digits(num)
        if not is_one(digits):
            return None
        return _tail(digits, 0 if more and is_one(digits[-keep:] + more) else keep)

    return shown


# What to look for, in this order, and what to show for what was found: itself if it stays readable, None
# if it only looks like one. Text found by one is not looked at by the next.
_KINDS: tuple[tuple[re.Pattern[str], Callable[[str, str | None], str | None]], ...] = (
    (_API_TOKEN, lambda num, more: "lodgr_[token]"),
    (_BANK, _bank_shown),
    (_ABN, lambda num, more: num if abn_is_valid(_digits(num)) else None),  # its last nine may pass for a TFN
    (_PAN, lambda num, more: _tail(num, 4)),
    (_AADHAAR, _checked(is_aadhaar, 4)),
    (_TFN, _checked(is_tfn, 3)),
)

_Found = list[tuple[int, int, str]]  # start, end, what to show there


def _replace(text: str, found: _Found) -> str:
    parts, at = [], 0
    for start, end, shown in found:
        parts += [text[at:start], shown]
        at = end
    return "".join([*parts, text[at:]])


def _find(text: str) -> _Found:
    found: _Found = []
    for pattern, shown_for in _KINDS:
        here: _Found = []
        at = 0
        while m := pattern.search(text, at):
            start, end = m.span("num")
            shown = shown_for(m["num"], m["more"])
            if shown is None:
                at = m.start() + 1  # not past it: the number may start inside, as in "404 876 543 202"
                continue
            here.append((start, end, shown))
            at = end
        found += [f for f in here if f[2] != text[f[0] : f[1]]]
        text = _replace(text, [(start, end, _NOTHING * (end - start)) for start, end, _ in here])
    return sorted(found)


def _decode(text: str, encoded: re.Pattern[str]) -> tuple[str, Callable[[int], int]]:
    """``text`` with ``encoded`` characters decoded, and where a position in that is in ``text``."""
    at: list[int] = []
    longer = [0]  # by how much ``text`` is ahead after each of them

    def decode(m: re.Match[str]) -> str:
        at.append(m.start() - longer[-1])
        longer.append(longer[-1] + len(m[0]) - 1)
        return chr(int(m[1], 16))

    return encoded.sub(decode, text), lambda i: i + longer[bisect_left(at, i)]


def _spaced(text: str) -> str:
    """``text``, as long as it was, with a space for each "+" of a query."""
    return _QUERY.sub(lambda m: m[0].replace("+", " "), text) if "+" in text else text


def mask_text(text: str) -> str:
    # First as it stands: the digits of %20 are no part of a number in an address, but "%" may be a sign.
    plain = _ADDRESS.sub(lambda a: _ENCODED_AGAIN.sub(lambda e: _NOTHING * len(e[0]), a[0]), text)
    text = _replace(text, _find(_spaced(plain)))
    for sign, encoded in (("%", _ENCODED), ("%25", _ENCODED_AGAIN)):
        if sign in text:
            decoded, origin = _decode(_spaced(text), encoded)
            text = _replace(
                text, [(origin(start), origin(end), shown) for start, end, shown in _find(decoded)]
            )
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


# -- logs ------------------------------------------------------------------------------------------


class MaskingFormatter(logging.Formatter):
    """Masks the text another formatter made of a record: its message, traceback and stack alike. The
    record keeps its arguments, which formatters may need (uvicorn's access log does)."""

    def __init__(self, formatter: logging.Formatter | None) -> None:
        super().__init__()
        self._formatter = formatter or logging.Formatter()

    def format(self, record: logging.LogRecord) -> str:
        return mask_text(self._formatter.format(record))


def _write_anyway(handler: logging.Handler, record: logging.LogRecord) -> None:
    """For ``Handler.handleError``, which prints the record and the errors around it unmasked. A line that
    could not be written where it belongs (an encoding without "•", a full disk) goes to stderr; for one that
    could not be made, only what cannot hold an identifier: who logged, where, and which kind of error."""
    try:
        line = mask_text(handler.format(record))
    except Exception as exc:  # noqa: BLE001 - a line must be left, whatever failed
        line = (
            f"{record.levelname} {record.name} log line withheld: {type(exc).__name__} while it was made,"
            f" logged at {record.pathname}:{record.lineno}"
        )
        with contextlib.suppress(Exception):  # an odd record may have anything there
            if record.exc_info and record.exc_info[1] is not None:
                line += f", about {type(record.exc_info[1]).__name__}"
                (frame,) = traceback.extract_tb(record.exc_info[2], limit=-1)
                line += f" raised at {frame.filename}:{frame.lineno}"
    with contextlib.suppress(Exception):  # nowhere left to say it
        sys.stderr.write(line + "\n")


def _log_uncaught(kind: type[BaseException], error: BaseException, trace: TracebackType | None) -> None:
    logging.getLogger("lodgr").critical("an unexpected error ends the process", exc_info=(kind, error, trace))


def _log_uncaught_in_thread(args: threading.ExceptHookArgs) -> None:
    if args.exc_value is not None and not isinstance(args.exc_value, SystemExit):
        logging.getLogger("lodgr").error(
            "an unexpected error ends the thread %s",
            args.thread and args.thread.name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )


def _log_unraisable(args: sys.UnraisableHookArgs) -> None:
    logging.getLogger("lodgr").error(
        "%s: %r (%s)",
        args.err_msg or "Exception ignored in",
        args.object,
        args.exc_type.__name__,
        exc_info=args.exc_value and (args.exc_type, args.exc_value, args.exc_traceback),
    )


def install_log_masking() -> None:
    """Mask all that this process logs, and log what Python would print by itself (warnings, errors nothing
    caught). The command line calls it first of all, and ``create_app`` again: the server sets up handlers of
    its own in between. Only what is new is touched, and nothing that a program replaced with its own."""
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    loggers = [root, *logging.Logger.manager.loggerDict.values()]
    handlers = [h for logger in loggers if isinstance(logger, logging.Logger) for h in logger.handlers]
    for handler in [*handlers, *filter(None, [logging.lastResort])]:
        if isinstance(handler.formatter, MaskingFormatter):
            continue
        handler.setFormatter(MaskingFormatter(handler.formatter))
        if type(handler).handleError is logging.Handler.handleError:
            handler.handleError = partial(_write_anyway, handler)  # type: ignore[method-assign]
    logging.captureWarnings(True)
    if sys.excepthook is sys.__excepthook__:
        sys.excepthook = _log_uncaught
    if threading.excepthook is threading.__excepthook__:
        threading.excepthook = _log_uncaught_in_thread
    if sys.unraisablehook is sys.__unraisablehook__:
        sys.unraisablehook = _log_unraisable
