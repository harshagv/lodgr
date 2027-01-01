"""Mask PAN, Aadhaar, TFN and bank account numbers before text reaches logs, alerts or audit data.

Lodgr API tokens are masked too, as defence in depth only: no code path hands a token to a log
(app.identity).

Matching errs towards masking: a masked invoice number in a log is harmless, a leaked TFN is not.
Aadhaar and TFN matches are confirmed with their check digits to keep ordinary amounts readable.

How a number is written does not matter (ISS-0071): in lower case, with any space or dash between its groups,
joined to an underscore, percent-encoded, with the "+" of a query for its spaces, or with the escapes of quoted
data (\\n, \\xa0). ``_read`` undoes all that, and the numbers are looked for in what it returns. In the text
itself only the number is replaced; the rest stays as it came, encoded where it was. A PAN, an Aadhaar number
and a TFN are also found joined to a name of them (PAN, Form16; Aadhaar, Aadhaar card, UID; TFN, tax file number).

A bank number has no check digits, so it needs a word directly before it that calls it one (``_BANK``):
"account", "a/c", "acct" or "BSB", also at the end of a longer name (bank_account), or "acc" or "ac"; with or
without "no", "number", "#" and the like, and in the signs of Markdown or a key (**Account:**, [account] =>;
ISS-0078). It has 6 digits or more; 8 where the word may mean something else ("paid on account, 120000", "AC 230000
units"). A whole amount of that length is masked with it: nothing tells the two apart. "BSB" also names the account
number behind the BSB, of 5 to 10 digits, after one of , / ; : | or a tab or a line break (ISS-0084), and may be joined
to one of the other words before the two ("BSB/Account: 062-000/12345678"). A figure behind that number, a balance say,
does not keep it readable ("BSB 062-000: 12345678 1200"; ISS-0087).

An amount with commas or a date behind a bank number is no part of it (``_figures``; ISS-0089). It stays whole, and the
digits before it are judged by themselves: "account 4010 12,000.50" has a ledger code. But the comma may be one of a list
("12 345 678,200.50"): ``_apart`` and ``_no_lists`` say where such digits are read together all the same.

"_" between the groups of an Aadhaar number or a TFN counts only directly after a name of it, or signs and "no" after
that (TFN_876_543_202.pdf, "Aadhaar card (2345_6789_0130)"; ISS-0085, ISS-0087): names of files have it between digits
of any kind.

What is masked before it is stored is lost, so these stay readable, also after such a word: dates, months,
financial years, amounts with two decimals (``_NO_ACCOUNT``), ids and hashes (``_ID``).

What stands beside a number does not matter either (ISS-0077). All numbers are looked for, also those that begin
inside another, and the masks are laid over each other (``_find``): digits that two numbers could share are
hidden, but for the last three or four of the one that ends last. Dates, times, amounts (``_COMPLETE``) and
public numbers (``_PUBLIC``) are taken out before, as their digits are no part of another number: an ABN with its
check digits, in one piece, in its groups or directly after "ABN", and an ACN with its own directly after "ACN".
An ABN does not count where a bank number is.

In data (the audit log) the name of a fact counts as the word before its value, for JSON numbers too, and
names are masked as well (``mask_data``).

Logs (ISS-0068): ``install_log_masking`` puts this on every line the process logs, whoever logs it, and
on what Python would print by itself: warnings, and errors nothing caught.

Not masked: a GSTIN, an ACN after its name, or an ABN that does not follow such a word (public register numbers),
and so one in 89 TFNs behind two digits (10 to 99) that no date explains, which pass for an ABN with them; a bank
number with no such word directly before it, as the second of two (but for the one behind a BSB), or with letters in it;
a number joined to any other word (INV876543202), or with "_" between its groups and no name of it directly before
(ZZZ_876_543_202.pdf); names and other words, which an error may quote. A database statement's values stay out of its
error altogether (``hide_parameters``, app.db), but PostgreSQL may still quote a row in its own words.
"""

from __future__ import annotations

import contextlib
import logging
import re
import sys
import threading
import traceback
import unicodedata
from bisect import bisect_left
from collections.abc import Callable, Iterable
from enum import Flag, auto
from functools import partial
from types import TracebackType
from typing import Any

from app.identifiers import abn_adds_up, acn_is_valid

# Anyone can choose the address that is logged, so no pattern may take more than linear time: what repeats
# without a limit is possessive ("*+" never gives back what it took), or cannot begin inside itself.

# -- how a text is read ----------------------------------------------------------------------------

# Put where nothing is to be found, and in place of what was found already or is known to be no number. Either
# one that came with the text is harmless: no pattern takes it for a sign before a number that is to be masked.
_NOTHING = "\0"
_TAKEN = "\1"

# Unicode's own categories say what a space, a dash and a quotation mark is; it files the minus sign and the
# soft hyphen elsewhere.
_SIGN_OF = {"Zs": " ", "Pd": "-", "Pi": '"', "Pf": '"'}
_PLAIN = {
    code: _SIGN_OF[kind]
    for code in range(0xA0, 0x10000)
    if (kind := unicodedata.category(chr(code))) in _SIGN_OF
} | {ord("\N{MINUS SIGN}"): "-", ord("\N{SOFT HYPHEN}"): "-"}

_HEX = "[0-9A-Fa-f]"


def _utf8(sign: str) -> str:
    """One character as its UTF-8 bytes, each as ``sign`` and two digits. (No space or dash has four bytes.)"""
    more = rf"{sign}[89ABab]{_HEX}"
    return rf"{sign}[CDcd]{_HEX}{more}|{sign}[Ee]{_HEX}{more}{more}|{sign}{_HEX}{{2}}"


_ENCODED = re.compile(_utf8("%"))
_ENCODED_AGAIN = re.compile(_utf8("%(?:25)*"))  # %5A, and %255A or %25255A
_BACKSLASH = r"(?<!\\)\\++"  # several when quoted data was quoted again
_ESCAPED = re.compile(rf"{_BACKSLASH}(?:[abfnrtv\"'/]|u{_HEX}{{4}})|" + _utf8(rf"{_BACKSLASH}x"))
_ESCAPES = dict(zip("abfnrtv\"'/", "\a\b\f\n\r\t\v\"'/", strict=True))
_BYTE = re.compile(rf"{_HEX}{{2}}(?=[%\\]|$)")

# An address goes on over the spaces inside a number: they are gone once it is masked.
_UNSPACED = r"(?:\S|(?<=[\d•-]) +(?=[\d•-]))*"
_ADDRESS = re.compile(r"[/?]" + _UNSPACED)
_QUERY = re.compile(r"\?" + _UNSPACED)


def _decoded(written: str) -> str:
    """The one character that ``_utf8`` found: one also where the bytes are not UTF-8."""
    raw = bytes.fromhex("".join(_BYTE.findall(written)))
    return chr(raw[0]) if len(raw) == 1 else raw.decode("utf-8", "replace")[0]


def _unescaped(written: str) -> str:
    """The one character that ``_ESCAPED`` found. Nothing escapes A or 1: these are no part of a number."""
    what = written.lstrip("\\")
    char = _ESCAPES.get(what) or (chr(int(what[1:], 16)) if what[0] == "u" else _decoded(written))
    return _NOTHING if char.isascii() and char.isalnum() else char


_Origin = Callable[[int], int]


def _same(i: int) -> int:
    return i


def _decode(text: str, encoded: re.Pattern[str], character: Callable[[str], str]) -> tuple[str, _Origin]:
    """``text`` with ``encoded`` characters decoded, and where a position in that is in ``text``."""
    at: list[int] = []
    longer = [0]  # by how much ``text`` is ahead after each of them

    def decode(m: re.Match[str]) -> str:
        at.append(m.start() - longer[-1])
        longer.append(longer[-1] + len(m[0]) - 1)
        return character(m[0]).translate(_PLAIN)

    return encoded.sub(decode, text), lambda i: i + longer[bisect_left(at, i)]


def _read(text: str, encoded: re.Pattern[str] | None) -> tuple[str, _Origin]:
    """``text`` as the patterns below look at it, and where a position in that is in ``text``: with plain
    spaces and dashes, and with ``encoded`` characters and the escapes of quoted data decoded."""
    plain = text if text.isascii() else text.translate(_PLAIN)
    if encoded is None and "%" in plain:
        # As it stands: the digits of %20 are no part of a number in an address, but "%" may be a sign.
        plain = _ADDRESS.sub(lambda a: _ENCODED_AGAIN.sub(lambda e: _NOTHING * len(e[0]), a[0]), plain)
    if "+" in plain:
        plain = _QUERY.sub(lambda m: m[0].replace("+", " "), plain)
    plain, origin = _decode(plain, encoded, _decoded) if encoded else (plain, _same)
    if "\\" not in plain:
        return plain, origin
    plain, before = _decode(plain, _ESCAPED, _unescaped)
    return plain, lambda i: origin(before(i))


# -- what an identifier looks like -----------------------------------------------------------------

_WIDE = "(?:  ?|-)?"  # between the groups of a number: nothing, one or two spaces, or a dash
_START = r"(?<![A-Za-z\d])"
_END = r"(?!(?!lodgr_\[)[A-Za-z\d])"  # or directly before a token, which is masked by then

_API_TOKEN = re.compile(r"(?P<num>lodgr_[A-Za-z0-9_-]{43,})")  # app.identity.new_token
# A UUID with or without its dashes, or a SHA-256 value. Some groups of digits in one would pass for a number.
_ID = re.compile(
    rf"(?<![A-Za-z\d\x01])(?P<num>{_HEX}{{8}}-(?:{_HEX}{{4}}-){{3}}{_HEX}{{12}}"
    rf"|(?!\d{{32}}){_HEX}{{32}}(?:{_HEX}{{32}})?)(?![A-Za-z\d\x01])"
)
_PAN = re.compile(
    rf"(?=[A-Za-z])(?:{_START}|(?i:(?<=pan)|(?<=form16)|(?<=form16a)|(?<=form[ _-]16)|(?<=form[ _-]16a)))"
    rf"(?P<num>(?i:[A-Z]{{3}}[ABCFGHJLPT][A-Z]\d{{4}}[A-Z]))(?:{_END}|(?=20\d\d))"  # or a year behind it
)
# The words that call the number after them a bank number. "bsb", "ac" and "acc" are also a part of codes
# ("ABSB0..." is an IFSC) and hexadecimal letters: they count at the start of a word, or of a part of a name
# (clientBsb).
_WORD = r"(?:(?<![A-Za-z\d])|(?<=[a-z])(?=[A-Z]))"
_NUMBER = r"(?:numbers?|num|no(?:[\"']?s)?)"
_NO = rf"[\s._-]*+(?i:{_NUMBER}|#)"
_SIGNS = r"[\s:;=,.#_(\[\]|>*\"'`-]*+"
_MORE = r"(?=(?P<more>[ -]++\d|(?:  ?|-)\x01)?)"
_DIGITS = rf"(?P<num>\d[\d -]{{4,22}}\d+){_MORE}"
_ACCOUNT_WORD = rf"(?:(?i:bank[\s_-]*+accounts|account|acct)|{_WORD}(?i:a/c))"
_SHORT_WORD = rf"{_WORD}(?i:acc?|a[-_]c(?={_NO}))"  # A-c, A_c: "A/c" in the name of a file
_TO_NUMBER = (
    rf"(?P<no>{_NO}\.?)?+"
    r"(?:[ _-]?[1-9]\d?(?=[\"'`*\]]*+\s*+[:=]))?+"  # the 2 of "bank_account_2: "
    rf"(?P<signs>{_SIGNS}(?:(?i:is)(?![A-Za-z]){_SIGNS})?+)"
)
# "BSB" may be joined to one of the other words, as forms ask for the two: "BSB/Account No.: ", "BSB and Acc ".
_AND = r"[\s_]*+(?:[/&+,;:|.-]|(?i:and))?+[\s_]*+"
_BSB_WORD = rf"{_WORD}(?i:bsb)(?P<joined>(?:{_NO}\.?)?+{_AND}(?:{_ACCOUNT_WORD}|{_SHORT_WORD}))?+"
_BSB = rf"\d{{3}}{_WIDE}\d{{3}}(?!\d)"
_BANK = re.compile(
    rf"(?=[ABab])(?:(?P<account>{_ACCOUNT_WORD})|(?P<bsb>{_BSB_WORD})|{_SHORT_WORD}){_TO_NUMBER}{_DIGITS}"
)
# The account number behind the BSB that such a word names, after one sign, a tab or a line break. It has 5 to 10
# digits: neither a second BSB (062-000) nor the first ten of more. Two spaces may stand in it, or end it. Of more than
# ten digits in groups the first group alone is one, if it has as many: a balance may stand behind it. The first digits
# of an amount with commas are none of its own either: of "123-456-1,200.50" only "1," is left here (_COMPLETE).
_NAMED_BSB = rf"(?=[Bb]){_BSB_WORD}{_TO_NUMBER}{_BSB}"
_BSB_AND_SIGN = re.compile(rf"{_NAMED_BSB}(?! *+\d)\s*+[,/;:|]?+\s*+")
_BEHIND_A_BSB = re.compile(
    rf"{_BSB_AND_SIGN.pattern}(?!\d{{3}}-\d{{3}}(?!-?\d))"
    rf"(?P<num>\d(?:{_WIDE}\d){{4,9}}(?=(?:  ?|-)\d{{1,3}}(?:,\d\d\d?)*,\x01)"
    rf"|\d(?:{_WIDE}\d){{4,9}}+(?!{_WIDE}\d)|\d(?:[ -]?\d){{4,9}}+(?![ -]?\d)|\d{{5,10}}(?!\d)){_MORE}"
)
_ANY_DIGITS = re.compile(rf"(?=\d){_START}{_DIGITS}")


def _three_groups(size: int, before: str, *gaps: str) -> re.Pattern[str]:
    """An Aadhaar number or a TFN: three groups of ``size`` digits, with one of ``gaps`` between them, after
    ``before``. "more" is what would make another one with its last group."""
    num = "|".join(rf"\d{{{size}}}(?:{gap}\d{{{size}}}){{2}}" for gap in gaps)
    return re.compile(rf"{before}(?P<num>{num}){_END}(?=(?P<more>(?:{_WIDE}\d{{{size}}}){{2}})?)")


# The names of the two, also at the end of a longer one. "tax file" is none without "number", "num" or "no", which is a
# part of the name: as after "TFN", one more may follow ("tax file number no. ").
_AADHAAR_WORD = rf"(?:(?i:aadhaar|aadhar)(?i:[\s_-]*+card)?+|{_WORD}(?i:uid))"
_TFN_WORD = rf"(?i:tfn|tax[\s_-]*+file[\s_-]*+{_NUMBER})"
# What may stand between such a name and a number with "_" between its groups, and what where the two are joined.
_NAMING_SIGN = r"[\s_:=#.,()\[\]{}*>\"'`-]"
_NAMING_SIGNS = rf"{_NAMING_SIGN}*+(?:{_NO}{_NAMING_SIGN}*+)?+"
_JOINED = rf"(?:{_NAMING_SIGN}*+{_NO})?+(?=\d)"


# Public numbers: an ABN in one piece or in its groups, or in any directly after "ABN"; an ACN after "ACN".
_ABN = re.compile(
    rf"(?=\d){_START}(?P<num>\d{{2}}(?P<gap>  ?|-|)\d{{3}}(?P=gap)\d{{3}}(?P=gap)\d{{3}}){_END}"
)
# "\0" is what _read leaves of a sign that is encoded in an address. Which sign it is counts when that is decoded.
_NAMING = r"[ :\0]*+(?i:no\.?)?+[ :\0]*+"
_NAMED_ABN = re.compile(rf"{_START}(?i:abn){_NAMING}(?P<num>\d(?:(?:{_WIDE}|\0++)\d){{10}}){_END}")
_NAMED_ACN = re.compile(
    rf"{_START}(?i:acn|a\.c\.n\.){_NAMING}(?P<num>\d{{3}}{_WIDE}\d{{3}}{_WIDE}\d{{3}}){_END}"
)

# -- dates, times and amounts ----------------------------------------------------------------------

_YEAR = r"(?:19|20)\d\d"
_MONTH, _ANY_MONTH = r"(?:0[1-9]|1[0-2])", r"(?:0?[1-9]|1[0-2])"
_DAY, _ANY_DAY = r"(?:0[1-9]|[12]\d|3[01])", r"(?:0?[1-9]|[12]\d|3[01])"
_MONTH_NAME = (
    "(?i:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?"
    "|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_AMOUNT = r"(?:(?<!\d)(?P<whole>\d++)|(?<=\d))\.\d\d(?!\.?\d)"
_WITH_COMMAS = (
    r"(?:[1-9]\d{0,2}(?:,\d{3}(?!\d))++|[1-9]\d?(?:,\d\d(?!\d))++,\d{3}(?!\d))"  # 12,345,678 or 1,00,000
)
_WITH_MONTH_NAME = rf"{_ANY_DAY}[ -]{_MONTH_NAME}[ -](?:{_YEAR}|\d\d)(?!\d)"  # 15 Sep 2026, 5-Sep-26
_DAYS_AND_TIMES = (
    rf"{_ANY_DAY}(?:-{_ANY_MONTH}-|/{_ANY_MONTH}/|\.{_ANY_MONTH}\.)(?:{_YEAR}|\d\d)",  # 15-09-2026, 5/9/26, 15.09.26
    rf"{_ANY_DAY}/{_ANY_MONTH}",  # 15/09
    r"(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?",  # 10:30, 10:30:15
)

# What follows a word for a bank number and is none: dates, months, financial years, amounts with two decimals. But no
# month or financial year whose last two digits begin another figure: "1234 2029-12,000.50" is a number and an amount.
_DATE = rf"(?:{_YEAR}-{_MONTH}-{_DAY}|{_ANY_DAY}-{_ANY_MONTH}-{_YEAR})"
_BEGINS_NO_OTHER = (
    rf"(?!{_WITH_COMMAS}|[1-9]\d\.\d\d(?!\.?\d)|{_WITH_MONTH_NAME}|(?:{'|'.join(_DAYS_AND_TIMES)})(?!\d))"
)
_NO_ACCOUNT = re.compile(
    rf"(?P<num>(?<!\d)(?<!\d-)(?:{_DATE}(?:-{_DATE})?|{_YEAR}-{_BEGINS_NO_OTHER}{_MONTH}"
    rf"|(?P<year>{_YEAR})-{_BEGINS_NO_OTHER}(?P<next>(?:\d\d)?\d\d))(?!-?\d)|{_AMOUNT})"
)
# What is no part of an Aadhaar number, a TFN or an ABN beside it. Not all of it counts behind a word for a bank
# number, where "15-09-26" and "09-2026" are as likely one.
# A year may also begin an Aadhaar number, with dashes throughout ("2026-2027-4504"), or end one before a dash and
# a date, a time or another year ("2345 6789 2009-10-09-2026"). Whether it does must not change once a number
# behind it is masked.
_FOUR, _THREE = (rf"(?:\d{{{size}}}(?!\d)|•)" for size in (4, 3))
_BEGINS_NONE = rf"(?!-\d{{4}}-\d{{4}}(?!\d|-{_FOUR}))"
_ENDS_NONE = rf"(?![-/.:]\d\d?(?!\d|-{_THREE})|[-/]{_YEAR}(?![\d-]|  ?{_FOUR})|[ -]{_MONTH_NAME}[ -]\d)"
_IN_DIGITS = (
    # 2026-09-15, 2026/09/15, 2026-09
    rf"{_YEAR}(?:-{_MONTH}-{_DAY}|/{_MONTH}/{_DAY}|-(?!{_WITH_COMMAS}){_MONTH}){_ENDS_NONE}",
    # 2026-27, 2026-2027
    rf"(?P<year>{_YEAR}){_BEGINS_NONE}[-/](?!{_WITH_COMMAS})(?P<next>\d\d{_ENDS_NONE}|\d{{4}}{_BEGINS_NONE})",
    *_DAYS_AND_TIMES,
    rf"{_MONTH}[-/]{_YEAR}{_BEGINS_NONE}",  # 09/2026, 09-2026
)
_COMPLETE = re.compile(
    rf"(?P<num>(?<!\d)(?:{'|'.join(_IN_DIGITS)})(?!\d)|{_AMOUNT}"
    rf"|(?<![A-Za-z]){_MONTH_NAME}[ -](?:{_YEAR}|\d\d)(?!\d)"  # 15 Sep 2026, Sep-26: the day is no part of a number
    rf"|{_START}(?i:[af]y)[ -]?\d\d[-/]\d\d(?!\d))"  # FY 26-27, AY 26-27
)
# The figure behind a bank number or a ledger code (ISS-0089): one behind digits or their mask, which may end with the
# figure's first digits. A dash alone may as well stand inside a number, and digits and dashes only (2026-09-15) go on
# with it. The digits of a BSB are its own in any case: there is no 123,456 in "BSB 062 123,456 789".
_FIGURE = re.compile(
    rf"(?P<bsb>{_NAMED_BSB})|(?:(?<=\d)(?P<dash>-)(?=\d++(?!-\d))|(?<=\d)(?!-\d)[ -]++|(?<=•)(?!-\d++-\d)[ -]*+)"
    rf"(?P<num>(?P<commas>{_WITH_COMMAS})|{_WITH_MONTH_NAME}|(?:{'|'.join(_IN_DIGITS)})(?!\d))"
)
_ROW = re.compile(r"\d[\d -]*+")
_NINE_DIGITS = re.compile(rf"\d{{3}}(?:{_WIDE}\d{{3}}){{2}}{_END}")


# -- check digits ----------------------------------------------------------------------------------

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
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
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
    """A mark for each character of a number but the last ``keep``, without what stands between its groups."""
    value = re.sub("[ _-]", "", value)
    return "•" * max(len(value) - keep, 0) + value[max(len(value) - keep, 0) :]


# -- where the numbers are, and what is shown of them ----------------------------------------------

_Number = tuple[int, int, int]  # start, end, how many of its last characters are shown
# What to look for, and that last figure for what was found; None if it only looks like one.
_Kind = tuple[re.Pattern[str], Callable[[re.Match[str]], int | None]]


def _bank_shown(m: re.Match[str], least: int = 8) -> int | None:
    if len(_digits(m["num"])) < least:
        return None
    return 0 if m["more"] else 4


def _bank_said(m: re.Match[str]) -> int | None:
    """For ``_BANK``: how many digits it takes depends on how clearly the words and signs before them say what
    they are."""
    if m["joined"] and not re.match(_BSB, m["num"]):
        return None  # what the other word says counts
    # The "*" of Markdown says nothing (**Account** 123456); one between spaces does (a fee per account * 120000).
    signs = re.sub(r"(?<!\s)\*|\*(?!\s)", "", m["signs"])
    if clear := ":" in signs or "=" in signs:
        signs = re.sub(r"[\"'`*\]]|(?<==)>", "", signs)  # account="123456", [account] => 123456
    if m["no"] or m["bsb"] or ((m["account"] or clear) and re.fullmatch(r"[\s:=_-]*+", signs)):
        return _bank_shown(m, 6)
    return _bank_shown(m) if m["account"] or m["signs"] else None  # not "acc12345678"


def _no_financial_year(m: re.Match[str]) -> bool:
    """Whether it only looks like one."""
    if not m["year"]:
        return False
    after = str(int(m["year"]) + 1)
    return m["next"] not in (after, after[2:])


def _complete(m: re.Match[str]) -> int | None:
    """Not what looks like a financial year and is none, nor the whole of an amount that is an identifier: a
    spreadsheet writes one as 876543202.00."""
    whole = m["whole"] or ""
    return None if _no_financial_year(m) or is_tfn(whole) or is_aadhaar(whole) else 0


def _checked(is_one: Callable[[str], bool], keep: int) -> Callable[[re.Match[str]], int | None]:
    """For a number with check digits: its last ``keep`` digits are shown, unless they and the digits that
    follow are a number too. That one would be masked only when masked again."""

    def shown(m: re.Match[str]) -> int | None:
        digits = _digits(m["num"])
        if not is_one(digits):
            return None
        return 0 if m["more"] and is_one(digits[-keep:] + m["more"]) else keep

    return shown


def _valid(is_one: Callable[[str], bool]) -> Callable[[re.Match[str]], int | None]:
    return lambda m: 0 if is_one(_digits(m["num"])) else None


def _aadhaar_and_tfn(*gaps: str) -> tuple[_Kind, _Kind]:
    """Anywhere, also joined to a name of it: here "uid" may stand behind a digit too (2026uid...)."""
    aadhaar = rf"(?:(?=\d)(?:{_START}|(?i:(?<=\duid)))|{_AADHAAR_WORD}{_JOINED})"
    tfn = rf"(?:(?=\d){_START}|{_TFN_WORD}{_JOINED})"
    return (
        (_three_groups(4, aadhaar, *gaps), _checked(is_aadhaar, 4)),
        (_three_groups(3, tfn, *gaps), _checked(is_tfn, 3)),
    )


def _only_by_name(shown: Callable[[re.Match[str]], int | None]) -> Callable[[re.Match[str]], int | None]:
    """For a number that is one only after its name: with "_" in it, or with a date, a month or a financial year that
    seems to begin with its last four digits ("UID: 2345 6789 2055-12")."""
    return lambda m: shown(m) if "_" in m["num"] or _YEAR_LAST.match(m.string, m.end("num") - 4) else None


_PUBLIC: tuple[_Kind, ...] = (
    *((abn, _valid(abn_adds_up)) for abn in (_ABN, _NAMED_ABN)),  # some begin with 0 and are none: see _find
    (_NAMED_ACN, _valid(acn_is_valid)),
)
_EVEN = _aadhaar_and_tfn("[ -]?", "  ")
# Two spaces in one place only. These come last: in "048  876 543 202" they set a number apart from other digits,
# though the first nine pass for a TFN too.
_UNEVEN = _aadhaar_and_tfn(_WIDE)
# "_" is what the names of files have between any digits (scan_2026_0915_1200), so between the groups of a number it
# counts only directly after a name of that. There the check digits alone decide, not what else the digits look like.
_YEAR_LAST = re.compile(rf"{_YEAR}[-/]\d\d")
_AFTER_ITS_NAME: tuple[_Kind, ...] = (
    (
        _three_groups(4, rf"{_AADHAAR_WORD}{_NAMING_SIGNS}", "(?:  ?|[_-])", _WIDE),
        _only_by_name(_checked(is_aadhaar, 4)),
    ),
    (
        _three_groups(3, rf"{_TFN_WORD}{_NAMING_SIGNS}", "(?:  ?|[_-])"),
        _only_by_name(_checked(is_tfn, 3)),
    ),
)


def _search(text: str, *kinds: _Kind, inside: bool = False) -> list[_Number]:
    """All of ``kinds`` in ``text``; with ``inside`` also those that begin inside another."""
    found: list[_Number] = []
    for pattern, shown_for in kinds:
        at = 0
        while m := pattern.search(text, at):
            shown = shown_for(m)
            if shown is not None:
                found.append((*m.span("num"), shown))
            # not past what is none: a number may start inside, as in "404 876 543 202"
            at = m.start() + 1 if shown is None or inside else m.end("num")
    return found


def _row_end(text: str, at: int) -> int:
    """Where the digits, spaces and dashes end that go on from ``at``."""
    while at < len(text) and (text[at].isdecimal() or text[at] in " -"):
        at += 1
    return at


def _covered(text: str, found: list[_Number]) -> str:
    """``text`` with a mark over all of ``found``, so that nothing is looked for there."""
    signs = list(text)
    for start, end, _ in found:
        signs[start:end] = _TAKEN * (end - start)
    return "".join(signs)


def _figures(text: str) -> list[re.Match[str]]:
    """What ``_FIGURE`` is meant to find: not digits and dashes that go on with more of them ("2026-09-606-140"), nor an
    amount whose last digits begin a TFN ("1234 56,876 543 202")."""
    figures = []
    for m in _FIGURE.finditer(text):
        if m["bsb"] or _no_financial_year(m):
            continue
        goes_on = re.match(r"-\d", text[m.end() : m.end() + 2]) and re.fullmatch(r"[\d-]+", m["num"])
        nine = _NINE_DIGITS.match(text, m.end() - 3) if m["commas"] else None
        if not goes_on and not (nine and is_tfn(nine[0])):
            figures.append(m)
    return figures


def _no_lists(no_dates: str, figures: list[re.Match[str]]) -> list[re.Match[str]]:
    """``figures`` for a fact named for a bank account, but for amounts whose last three digits begin a bank number there:
    one that has 8 digits with them and fewer without. The comma is one of a list then ("063 123,456 789 012")."""
    row = _covered(no_dates, [(*m.span("num"), 0) for m in figures])

    def begins_one(m: re.Match[str]) -> bool:
        behind = row[m.end() : _row_end(row, m.end())]
        return bool(m["commas"]) and 5 <= len(_digits(behind)) < 8

    return [m for m in figures if not begins_one(m)]


def _apart(
    text: str,
    figures: list[re.Match[str]],
    look: Callable[[str], list[_Number]],
    known: Iterable[_Number] = (),
) -> tuple[str, list[_Number]]:
    """What ``look`` finds in ``text`` where the digits of ``figures`` do not count for the number before them, and the
    text it looked at.

    If the digits before a figure are too few for a number by themselves, and no ``known`` one either, two kinds are read
    with them after all: a figure after a dash alone, and an amount whose comma may be one of a list ("12 345 678,200.50"
    in a CSV file). But one group before an amount is a code ("4010 12,000.50"), except directly behind a BSB."""

    def without(some: list[re.Match[str]]) -> str:
        return _covered(text, [(*m.span("num"), 0) for m in some])

    row = without(figures)
    found = look(row)
    ends = {end for _, end, _ in [*found, *known]}
    behind_a_bsb = {m.end() for m in _BSB_AND_SIGN.finditer(row)}
    no_code = {m.end() for m in _ROW.finditer(row) if " " in m[0].rstrip(" -") or m.start() in behind_a_bsb}
    listed = {m.start() for m in figures if m["commas"] and m.start("num") in no_code}
    apart = [m for m in figures if m.start() in ends or not (m["dash"] or m.start() in listed)]
    if len(apart) < len(figures):
        row = without(apart)
        found += look(row)
    # The first digits of such an amount may be the number's last ones, so no others are shown.
    return row, [(start, end, 0 if end in listed else shown) for start, end, shown in found]


def _united(found: list[_Number]) -> list[_Number]:
    """Numbers that share digits as one: nothing tells which is meant, so all of them is hidden but what is
    shown of the one that ends last."""
    united: list[_Number] = []
    for start, end, shown in sorted(found, key=lambda n: (n[0], -n[1])):
        if not united or start >= united[-1][1]:
            united.append((start, end, shown))
        elif end > united[-1][1]:
            united[-1] = (united[-1][0], end, shown)
    return united


_Found = list[tuple[int, int, str]]  # start, end, what to show there


def _find(plain: str, in_bank_fact: bool = False, or_before: Iterable[str] = ()) -> _Found:
    """The identifiers in ``plain``. Each is looked for whatever other number stands beside it or shares digits
    with it; only what stays readable is out of the way before. ``or_before``: what ``plain`` may as well begin with."""
    tokens = _search(plain, (_API_TOKEN, lambda m: 0))
    text = _covered(plain, tokens)
    text = _covered(text, _search(text, (_ID, lambda m: 0)))

    def banks(row: str) -> list[_Number]:
        said = _search(row, (_BANK, _bank_said))
        return said + _search(_covered(row, said), (_ANY_DIGITS, _bank_shown)) if in_bank_fact else said

    def behind_a_bsb(row: str) -> list[_Number]:
        # Three of its digits are shown, not four: it may have five only, or pass for a TFN as well.
        return _search(row, (_BEHIND_A_BSB, lambda m: 0 if m["more"] else 3))

    no_dates = _covered(text, _search(text, (_NO_ACCOUNT, _complete)))
    figures = _figures(text)
    if in_bank_fact:
        figures = _no_lists(no_dates, figures)
    dates = _search(text, (_COMPLETE, _complete))
    _, behind = _apart(_covered(no_dates, dates), figures, behind_a_bsb)
    row, found = _apart(no_dates, figures, banks, known=behind)
    # All the digits behind such a word, also those after the longest bank number, are no part of an ABN.
    no_abn = [(start, _row_end(row, end), 0) for start, end, _ in _search(row, (_BANK, _bank_said))]
    no_banks = _covered(text, found + behind)
    pans = _search(no_banks, (_PAN, lambda m: 4))

    # With ``behind`` uncovered: "ACN" joined to its last digit begins no word, now or when masked again.
    public = _search(_covered(text, no_abn + found + dates), *_PUBLIC)
    named = [n for word in ("", *or_before) for n in _search(word + text[len(word) :], *_AFTER_ITS_NAME)]
    found += behind
    # Not a date that a bank number has begun: what is left of it may be a part of the next number.
    taken = [n for n in public + dates if _TAKEN not in no_banks[n[0] : n[1]]]
    rows = [_covered(text, taken)]
    # No ABN begins with 0, whatever the sum is (ISS-0083): a number may stand in such eleven digits, or begin in them. That
    # is for a second look, as it may take the first digits of one behind them, which the first look finds.
    if with_0 := {n for n in public if text[n[0]] == "0" and len(_digits(text[n[0] : n[1]])) == 11}:
        rows.append(_covered(text, [n for n in taken if n not in with_0]))
    for row in rows:
        for kinds in (_EVEN, _UNEVEN) if "  " in row else (_EVEN,):
            numbers = _search(row, *kinds, inside=True)
            row = _covered(row, numbers)
            found += numbers
    found += named

    masks = [(start, end, _tail(plain[start:end], shown)) for start, end, shown in _united(found + pans)]
    return sorted([(start, end, "lodgr_[token]") for start, end, _ in tokens] + masks)


def _replace(text: str, found: _Found) -> str:
    parts, at = [], 0
    for start, end, shown in found:
        parts += [text[at:start], shown]
        at = end
    return "".join([*parts, text[at:]])


def _mask(text: str, in_bank_fact: bool = False, or_before: Iterable[str] = ()) -> str:
    # Before _read, which would take the last digits of a token for a part of the number behind it.
    text = _API_TOKEN.sub("lodgr_[token]", text)
    # Fully decoded first. A browser encodes a space but no dash: as it stands, only the second number is found in
    # "100%20006%20876-543-202", and its mask would hide the first, which shares 876 with it. And so again at the
    # end: what was masked in between may have stood in the way.
    for sign, encoded in (("%", _ENCODED_AGAIN), ("", None), ("%", _ENCODED), ("%25", _ENCODED_AGAIN)):
        if sign in text:
            plain, origin = _read(text, encoded)
            found = _find(plain, in_bank_fact, or_before)
            text = _replace(text, [(origin(start), origin(end), shown) for start, end, shown in found])
    return text


def mask_text(text: str) -> str:
    return _mask(text)


# -- data ------------------------------------------------------------------------------------------


class _Said(Flag):
    """What the name of a fact says its value is."""

    # A word of _BANK is somewhere in it: any number of 8 digits or more in the value is a bank number.
    BANK = auto()
    # It ends with one, as a text does before a number: so the value may begin with one of 6 digits.
    ACCOUNT = auto()
    # The same, and that word is "BSB": so an account number may stand behind that one.
    BSB = auto()
    TFN = auto()
    AADHAAR = auto()


_NAMES = {
    _Said.BANK: re.compile(
        # Not accounts_receivable, accountant, unaccounted.
        r"(?i:bank[\s_-]*+accounts)|(?i:account|acct)(?!s|an|ab|ed|ing|S(?![a-z])|AN|AB|ED|ING)"
        rf"|{_WORD}(?i:a/c|bsb|acc?|a[-_]c(?={_NO}))(?:(?![A-Za-z])|(?<=[a-z])(?=[A-Z])|(?={_NO}(?![A-Za-z])))"
    ),
    _Said.TFN: re.compile(_TFN_WORD),
    _Said.AADHAAR: re.compile(rf"(?i:aadhaar|aadhar)|{_WORD}(?i:uid)(?![a-z])"),
}
# What a text would have before such a value, all of one length: any of them may stand in the place of another.
_BEFORE = {
    _Said.BSB: "       bsb: ",
    _Said.ACCOUNT: "account no: ",
    _Said.TFN: "       tfn: ",
    _Said.AADHAAR: "   aadhaar: ",
}


def _said_by(name: str) -> _Said:
    plain, _ = _read(mask_text(name), None)  # as it is shown, so that masking twice changes nothing more
    said = _Said(0)
    for what, pattern in _NAMES.items():
        if pattern.search(plain):
            said |= what
    # Ask the rule for text, so that there is only one: would it mask a number of 6 digits after this name, and
    # another one behind that?
    if _Said.BANK in said:
        first = f"{plain}: 000000"
        ends = {end for _, end, _ in _find(f"{first}/000000")}
        if len(first) in ends:
            said |= _Said.ACCOUNT
        if len(f"{first}/000000") in ends:
            said |= _Said.BSB
    return said


def _mask_fact(text: str, said: _Said) -> str:
    before, *others = [word for what, word in _BEFORE.items() if what in said] or [""]
    return _mask(before + text, _Said.BANK in said, others)[len(before) :]


def _mask_number(value: int | float, said: _Said) -> int | float | str:
    """A JSON number stays one unless its name says that it is an identifier."""
    if isinstance(value, float) and not value.is_integer():
        return value  # an amount
    try:
        digits = str(int(value))
    except ValueError:  # more digits than Python writes, and so than JSON can hold
        return value
    if (
        _Said.BANK in said
        or (_Said.TFN in said and is_tfn(digits))
        or (_Said.AADHAAR in said and is_aadhaar(digits))
    ):
        masked = _mask_fact(digits, said)
        return value if masked == digits else masked
    return value


def _mask_names(names: Iterable[Any]) -> list[Any]:
    """``names`` masked, in their order. What more than one of them would become gets a count behind it, which
    says nothing about the number and is never what another name is."""
    masked = [(name, mask_text(str(name))) for name in names]
    taken = {shown for name, shown in masked if shown == str(name)}
    count: dict[str, int] = {}
    result = []
    for name, shown in masked:
        if shown == str(name):
            result.append(name)
            continue
        single = shown
        while shown in taken:
            count[single] = count.get(single, 1) + 1
            shown = f"{single} ({count[single]})"
        taken.add(shown)
        result.append(shown)
    return result


def _mask_value(value: Any, said: _Said) -> Any:
    if isinstance(value, str):
        return _mask_fact(value, said)
    if isinstance(value, int | float):  # True is 1: never masked
        return _mask_number(value, said)
    if isinstance(value, dict):
        within = said & ~(_Said.ACCOUNT | _Said.BSB)  # these are only for the name directly before a value
        return {
            shown: _mask_value(v, within | _said_by(str(name)))
            for shown, (name, v) in zip(_mask_names(value), value.items(), strict=True)
        }
    if isinstance(value, list | tuple):
        return [_mask_value(v, said) for v in value]
    return value


def mask_data(value: Any) -> Any:
    """Mask every text inside dicts, lists and tuples, the names in dicts, and the numbers whose name says
    that they are identifiers."""
    return _mask_value(value, _Said(0))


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
