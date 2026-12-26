"""A figure behind a bank number or a ledger code is no part of it (ISS-0089): rule 1 ("A figure behind the number") and
rule 6 of the contract (tests/canaries/test_number_spellings.py, module docstring), for many numbers and in the cases
that its own do not show. The check digits are worked out here from their definitions (unit/test_masking_side_by_side.py).
All identifiers are synthetic."""

from __future__ import annotations

import random
import re
import time
from typing import Any

import pytest

from app.masking import mask_data, mask_text
from unit.test_masking_side_by_side import (
    BEFORE_A_BSB,
    BETWEEN,
    COLONS,
    ENCODED,
    _aadhaar_ok,
    _digits,
    _grouped,
    _some,
    _tfn_ok,
)

AMOUNTS = [
    "1,200",
    "1,200.50",
    "250,000",
    "1,00,000",
    "1,25,000.00",
    "12,345,678",
    "10,00,000",
    "9,999,999,999.99",
]
WITH_A_NAME = ["15 Sep 2026", "5 Sep 26", "15-Sep-26", "5-sept-2026", "30 September 2026"]
IN_DIGITS = [
    *("15/09/2026", "5/9/2026", "15/09/26", "15.09.2026", "15.09.26", "15/09", "09/2026", "2026/09/15", "2026/27"),
    *("10:30", "10:30:15"),
]  # fmt: skip
WITH_DASHES = ["2026-09-15", "15-09-2026", "15-09-26", "2026-09", "09-2026", "2026-27", "2026-2027"]
FIGURES = [*AMOUNTS, *WITH_A_NAME, *IN_DIGITS, *WITH_DASHES]
WORDS = [
    "account ",
    "A/c No. ",
    "acct: ",
    "bank_account=",
    "Account no. is ",
    "BSB No. 062-000 account ",
    "acc no ",
]
GAPS = [" ", "  ", " -", " - ", "- ", "\u00a0", " \u2212"]


@pytest.mark.parametrize("figure", FIGURES)
def test_a_figure_stays_whole_and_the_number_before_it_is_masked(figure: str) -> None:
    rand = random.Random(figure)  # noqa: S311 - a sample, the same each time
    for word in [*WORDS, *(f"{before}062-000{rand.choice(BETWEEN + COLONS)}" for before in BEFORE_A_BSB)]:
        behind_a_bsb = word not in WORDS
        for gap in GAPS if behind_a_bsb or figure in WITH_DASHES else [*GAPS, "-"]:
            length = rand.randrange(5 if behind_a_bsb else 6, 11 if behind_a_bsb else 15)
            # none that passes for a TFN with the first digits of 250,000: that one would be masked
            number = _some(rand, length, lambda n: not _tfn_ok(n[-6:] + "250") and not _aadhaar_ok(n))
            groups = rand.choice([number, _grouped(number, 4, " "), _grouped(number, 5, "-")])
            after = rand.choice(["", " CR", ".pdf", ", 45", "; 2026-09-15"])
            for encode in ENCODED:
                shown = mask_text(encode(f"{word}{groups}{gap}{figure}{after}"))
                assert shown.endswith(encode(f"{gap}{figure}{after}").removeprefix("/a?q=")), (
                    word,
                    groups,
                    gap,
                )
                assert number[:5] not in shown and number[-5:] not in shown
                assert "•" * (length - 4) in shown
                assert mask_text(shown) == shown


@pytest.mark.parametrize("figure", FIGURES)
@pytest.mark.parametrize("code", ["610", "4010", "40100", "4-1010", "0404"])
def test_a_ledger_code_before_a_figure_stays_readable(code: str, figure: str) -> None:
    for word in WORDS:
        for gap in GAPS:
            text = f"{word}{code}{gap}{figure} and more"
            assert mask_text(text) == text.replace("062-000", "••2000")
    fact = {
        "drawings_account": [f"{code} {figure}", f"ledger {code} - {figure}"],
        "account_code": f"{code}  {figure}",
    }
    assert mask_data(fact) == fact


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        # too few digits by themselves: the comma may be one of a list
        ("account 12 345 678,200.50", "account ••••5678,200.50"),
        ("account -12 345 678,200", "account -••••5678,200"),
        ("account 4-10 12 345,200", "account ••••2345,200"),
        ("Account, 123 456 789,200", "Account, •••••6789,200"),  # there it takes eight
        ("account 1 2 3,200", "account 1 2 3,200"),  # and with those they are still too few
        # one group is a code, and before a date there is no such exception
        ("account 1234 567,200.50", "account 1234 567,200.50"),
        ("account 12 34 15/09/2026", "account 12 34 15/09/2026"),
        ("account 2026-09-15 40100 123,000.50", "account 2026-09-15 40100 123,000.50"),
        # but not behind a BSB; dates count there too
        ("BSB 062-000, 1234 567,200.50", "BSB ••2000, ••••567,200.50"),
        ("BSB 062-000, 4010 12,000.50", "BSB ••2000, •••012,000.50"),
        ("BSB 062-000, 40 1,200.50", "BSB ••2000, 40 1,200.50"),
        ("BSB 062-000, 4010 15 Sep 2026", "BSB ••2000, 4010 15 Sep 2026"),
        ("BSB 062-000 account 1234 567,200.50", "BSB ••2000 account 1234 567,200.50"),
        # enough digits: what the amount shows may be the number's as well, so nothing else is shown
        ("account 123 456 789,200.50", "account •••••• 789,200.50"),
        ("account 123 456 - 789,200.50", "account •••••• - 789,200.50"),
        ("account 123 456   789,200.50", "account ••••••   789,200.50"),
        ("account 123456   789,200.50", "account ••3456   789,200.50"),
        # after a dash alone it takes enough digits
        ("account 123456-1,200.50", "account ••••••-1,200.50"),
        ("account 4010-12,000.50", "account ••1012,000.50"),
        ("account 4010-15 Sep 2026", "account ••1015 Sep 2026"),
        ("account 12345678-2026-09-15", "account ••••••••••••0915"),
        ("account 20922-01-2026/09/15", "account •••••••-2026/09/15"),  # not 01-2026
        ("BSB 062-000, 84708-09-2026BSB 062000", "BSB ••2000, •••••-09-2026BSB 062000"),
        ("BSB 062-000, 123-456-1,200.50", "BSB ••2000, ••••••-1,200.50"),
        # the six digits of a BSB come first
        ("BSB 062 123,456 789", "BSB ••2123,•••789"),
        ("BSB/Account: 062 123,456 789", "BSB/Account: ••2123,•••789"),
        ("BSB 062 123 456,789.00", "BSB •••••• 456,789.00"),
        # so does a TFN, on either side of the comma
        ("account 876 543 202,500.50", "account ••••••202,500.50"),
        ("account 1234 56,876 543 202", "account ••3456,••••••202"),
        ("account 1234 56,876 543 203", "account 1234 56,876 543 203"),
        # what looks like a figure and is none: 2026-28, no amount, a date that goes on
        ("account 1234 2026/28", "account ••••2026/28"),
        ("account 1234 064,200", "account •••4064,200"),
        ("account 1234 56,78", "account ••3456,78"),
        ("account 1234 2026-09-606-140", "account ••••••••••••6140"),
        ("account 1234 15-09-26-10", "account ••••••••2610"),
        ("account 1234 15-Sep-26-30-Sep-26", "account 1234 15-Sep-26-30-Sep-26"),
        # what stands behind the figure: an ABN is none of the number's digits, and a word joined to the figure is one,
        # whether another number stands in the text or not
        ("account 5 15-09-26 11 900 000 017", "account 5 15-09-26 11 900 000 017"),
        ("4010 1,200BSB 062-000", "4010 1,200BSB ••2000"),
        ("4010 15/09/2026a/c 12345678", "4010 15/09/2026a/c ••••5678"),
        # several figures
        ("account 12345678 15/09/2026 1,200.50 45,300.75", "account •••••••• 15/09/2026 1,200.50 45,300.75"),
        ("account 12 345 678,200 1,200.50", "account ••••5678,200 1,200.50"),
        # nothing tells a whole amount from the number, as before
        ("account 4010 1200", "account ••••1200"),
    ],
)  # fmt: skip
def test_where_a_number_ends_before_a_figure(raw: str, masked: str) -> None:
    assert _tfn_ok("876543202") and not _tfn_ok("876543203")
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        # the last two digits begin another figure, so it is no month or financial year
        *(
            (f"account 1234 2029-{figure}", f"account ••••••••-{figure}")
            for figure in ("12,000", "12,50,000.00", "12.50", "12 Sep 2026", "10-Sep-26", "12/09/2026", "12.09.26", "10:30")
        ),
        ("a/c 1234 2029-30,000.50", "a/c ••••••••-30,000.50"),
        ("ref 2345 6789 2029-12,000.50", "ref ••••••••2029-12,000.50"),
        ("ref 2345 6789 2029/30,000.50", "ref ••••••••2029/30,000.50"),
        ("account 2029-12,000.50", "account ••2912,000.50"),  # as 4010-12,000.50
        # else it is one, and so is every whole date
        *(
            (same, same)
            for same in (
                *("account 4010 2026-10,2026-11", "account 2026-10, 12,000", "account 2026-09,250.50", "account 2026-10,25"),
                *("account 2026-09-12,500.50", "account 12-09-2026,500", "account 2026-10/2026-11", "account 2026-27/2027-28"),
                *("account 2026-10.pdf", "account 2026-10 12,000.50", "account 2026-12, 12 Sep 2026"),
            )
        ),
        # directly after its name the check digits decide, in whatever groups
        ("UID: 2345 6789 2029-12", "UID: ••••••••2029-12"),
        ("aadhaar_card 23456789 2029/30", "aadhaar_card ••••••••2029/30"),
        ("uid_2345-6789-2029-2030.pdf", "uid_••••••••2029-2030.pdf"),
        *(
            (same, same)
            for same in (
                *("UID: 2345 6789 2030-12", "ref 2345 6789 2029-12", "UID of 2345 6789 2029-12", "UID 2026-2027 4504"),
            )
        ),
    ],
)  # fmt: skip
def test_a_number_that_ends_like_a_year(raw: str, masked: str) -> None:
    assert _aadhaar_ok("234567892029") and not _aadhaar_ok("234567892030")
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


@pytest.mark.parametrize(
    ("fact", "audited"),
    [
        ({"wages_account": "40101 120,000.50"}, {"wages_account": "40101 120,000.50"}),
        ({"account_code": "12 345 678,200.50"}, {"account_code": "••••5678,200.50"}),
        ({"account_note": "ZZZ 12345678 1,200 CR"}, {"account_note": "ZZZ •••••••• 1,200 CR"}),
        ({"rent_bsb": "062-000, 1234 567,200"}, {"rent_bsb": "••2000, ••••567,200"}),
        ({"rent_bsb": "062 123,456 789"}, {"rent_bsb": "••2123,•••789"}),
        ({"nominee_uid": "2345 6789 2029-12"}, {"nominee_uid": "••••••••2029-12"}),
        # the digits behind a figure do not count with it either, before and after the number is masked
        ({"account": "12345678-10/09 2026 345"}, {"account": "••••••••-10/09 2026 345"}),
        ({"account": "275 655 250,000-504 1"}, {"account": "••••••250,000-504 1"}),
        ({"uid_account": "2345 6789 2029/09/15 123456"}, {"uid_account": "••••••••2029/09/15 123456"}),
        # an amount whose last three digits begin a number: the comma is one of a list
        ({"bank_account": "063 123,456 789 012"}, {"bank_account": "••3123,•••••9012"}),
        ({"account": "275 655 250,000-504 134"}, {"account": "•••••5250,•••••4134"}),
        ({"account_note": "Branch 12 5,678-901-23 ZZZ"}, {"account_note": "Branch 12 5,••••0123 ZZZ"}),
        # but not of seven digits, nor where one stands behind the amount
        ({"account_note": "12 5,678 901 2"}, {"account_note": "12 5,678 901 2"}),
        ({"account_note": "12 5,678 12345678"}, {"account_note": "12 5,678 ••••5678"}),
        ({"account_note": "12 5,678 901 1,200"}, {"account_note": "12 5,678 901 1,200"}),
        ({"account_note": "12 5,678 2026-09-15"}, {"account_note": "12 5,678 2026-09-15"}),
        ({"account_note": "12 5,678.50 901 23"}, {"account_note": "12 5,678.50 901 23"}),
        (
            {"account_note": "12 10,00,000 334-30 September 2026"},
            {"account_note": "12 10,00,000 334-30 September 2026"},
        ),
        # a long number is masked to its end, also when the date before it is read with it
        ({"account_note": "4-1/4/26 -058 669 609 280 602 00"}, {"account_note": "4-1/4/•••••••••••••••0200"}),
        # any other name says nothing about its value
        ({"note": "1234 5678 250,000"}, {"note": "1234 5678 250,000"}),
    ],
)
def test_a_figure_in_a_fact(fact: dict[str, Any], audited: dict[str, Any]) -> None:
    assert _tfn_ok("275655250")
    assert mask_data(fact) == audited
    assert mask_data(audited) == audited


@pytest.mark.parametrize(
    "figure", ["200,000", "12,000.50", "1,25,000.00", "15 Sep 2026", "15/09/2026", "10:30"]
)
@pytest.mark.parametrize(
    "number", ["40175", "94 08 32", "5167 211", "697-58-52", "6975852", "12345678", "1234 5678 90"]
)
def test_a_figure_in_a_fact_with_a_bsb(number: str, figure: str) -> None:
    """Behind a BSB five digits are a number by themselves, also where the fact asks for eight."""
    for name in ("bank_account", "account_note", "refund_bsb"):
        for sign in (": ", ", ", "/", "\n"):
            for gap in (" ", "  ", " -", " - ", "-"):
                audited = str(mask_data({name: f"BSB 062-000{sign}{number}{gap}{figure} CR"})[name])
                masked = audited.removeprefix(f"BSB ••2000{sign}").removesuffix(f"{gap}{figure} CR")
                assert re.fullmatch(r"•+\d{0,4}", masked), audited
                assert len(masked) == len(re.sub(r"\D", "", number)), audited


@pytest.mark.parametrize(
    ("raw", "audited"),
    [
        ("BSB 062-000: 5167 211 200,000", "BSB ••2000: ••••••• 200,000"),
        ("BSB 062-000: 94 08 32 12,000.50", "BSB ••2000: •••••• 12,000.50"),
        ("BSB 062-000: 6975852-12,000.50", "BSB ••2000: •••••••-12,000.50"),
        ("BSB 062-000, 313 8115-10:30", "BSB ••2000, •••••••-10:30"),
        # no code stands directly behind a BSB, so an amount is read with one group of too few digits there, as in a text
        ("BSB 062-000/925-938 - 12,345,678", "BSB ••2000/••••3812,345,678"),
        ("bsb=062-000: 5-2083 1,200", "bsb=••2000: ••••• 1,200"),
        # anywhere else it is one
        ("BSB 062-000 for 925-938 - 12,345,678", "BSB ••2000 for 925-938 - 12,345,678"),
        # a date is never read with it: 925-938 looks like a second BSB
        ("BSB 062-000/925-938 15 Sep 2026", "BSB ••2000/925-938 15 Sep 2026"),
        # the last digits of the amount begin a number: the comma is one of a list
        ("BSB 062-000: 5167 211 200,456 789 01", "BSB ••2000: ••••••1200,••••8901"),
    ],
)
def test_a_number_behind_a_bsb_in_a_fact(raw: str, audited: str) -> None:
    for name in ("bank_account", "account_note", "refund_bsb"):
        assert mask_data({name: raw}) == {name: audited}
        assert mask_data({name: audited}) == {name: audited}


def test_masking_figures_twice_changes_nothing_more() -> None:
    """Whatever stands around them, encoded in part or whole, and in facts."""
    rand = random.Random(89)  # noqa: S311 - a sample, the same each time
    signs = [*" - ", "  ", " - ", ", ", ",", ": ", "/", "\t", ""]
    codes = ["%20", "%2520", "%2C", "%2F", "%3A", "%2D", "+", r"\n"]
    names = ["account", "account_code", "refund_bsb", "tfn_account", "uid", "note"]
    for _ in range(4000):
        pieces = [
            rand.choice(
                [
                    lambda: rand.choice([*WORDS, *BEFORE_A_BSB, "UID: ", "TFN "]),
                    lambda: f"{rand.choice(BEFORE_A_BSB)}062-000{rand.choice(BETWEEN)}{_digits(rand, 7)}",
                    lambda: _grouped(_digits(rand, rand.randrange(3, 14)), rand.randrange(2, 6), rand.choice(" -")),
                    lambda: _grouped(_some(rand, 9, _tfn_ok), 3, rand.choice(" -")),
                    lambda: rand.choice(FIGURES),
                    lambda: rand.choice(FIGURES),
                ]
            )()
            for _ in range(rand.randrange(2, 7))
        ]  # fmt: skip
        some = signs if rand.random() < 0.5 else signs + codes
        text = rand.choice(["", "/a?q="]) + "".join(piece + rand.choice(some) for piece in pieces)
        once = mask_text(text)
        assert mask_text(once) == once, text
        fact = {rand.choice(names): text}
        assert mask_data(mask_data(fact)) == mask_data(fact), fact


def test_the_time_for_figures_grows_with_the_length() -> None:
    """Counted is the time this process computes: some 0.15 seconds for the longest."""
    parts = [
        *("20,", "1,20,", "1 1,20,20,", "1,200,", "1,200 ", "4 1,200.50 ", "12 345 ", "12 345 678,200 ", "1-", "1 -", "- "),
        *("4 15/09/2026 ", "4 15 Sep 2026 ", "15 Sep ", "4 10:30 ", "2029-12,", "2029-12,12,", "2029-12 Sep ", "• 1,200 ", "•"),
        *("BSB 062 123,456 ", "BSB 062-000, 1234 567,200 ", "account 4010 12,000.50 ", "UID: 2345 6789 2029-12 ", "UID 1234 "),
        *("1%2C200 ", "%201,200", "+1,200"),
    ]  # fmt: skip
    for length, seconds in ((4_000, 1.0), (65_000, 3.0)):
        for part in parts:
            for start in ("account ", "BSB 062-000, 1234 ", "/?q=account 12 345"):
                text = start + part * (length // len(part)) + "z"
                for mask in (mask_text, lambda t: mask_data({"bsb_account": t})):
                    began = time.process_time()
                    mask(text)
                    assert time.process_time() - began < seconds, (
                        f"{start!r} and {part!r} repeated to {length}"
                    )
