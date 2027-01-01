"""Numbers beside other digits (ISS-0077), public numbers after their name (ISS-0078), "_" between the groups of a
number (ISS-0085) and the account number behind a BSB (ISS-0084), with more spellings of both (ISS-0087): rules 6, 7, 3,
4 and 1 of the contract
(tests/canaries/test_number_spellings.py, module docstring), for many numbers where its cases have one.
The check digits are worked out here from their definitions, not by the masker: a fault in it would choose the
numbers that hide it (ISS-0080). All identifiers are synthetic."""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, quote_plus

import pytest

from app.masking import mask_data, mask_text

PAN = "ZZZPA2001Q"


def _aadhaar_ok(number: str) -> bool:
    """Verhoeff: each digit is a turn or a flip of a pentagon, permuted once more for each place from the right."""
    permuted = {1: 5, 5: 8, 8: 9, 9: 4, 4: 2, 2: 7, 7: 0, 0: 1, 3: 6, 6: 3}
    turns, flipped = 0, False
    for place, sign in enumerate(reversed(number)):
        digit = int(sign)
        for _ in range(place % 8):
            digit = permuted[digit]
        turns = (turns - digit if flipped else turns + digit) % 5
        flipped ^= digit >= 5
    return len(number) == 12 and number[0] not in "01" and (turns, flipped) == (0, False)


def _tfn_ok(number: str) -> bool:
    weights = (1, 4, 3, 7, 5, 8, 6, 9, 10)
    return len(number) == 9 and sum(int(d) * w for d, w in zip(number, weights, strict=True)) % 11 == 0


def _abn_ok(number: str) -> bool:
    weights = (10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19)
    return (
        sum(int(d) * w for d, w in zip(number, weights, strict=True)) % 89 == 10
    )  # one less in the first place


def _digits(rand: random.Random, size: int) -> str:
    return "".join(rand.choices("0123456789", k=size))


def _some(rand: random.Random, size: int, *conditions: Callable[[str], bool]) -> str:
    while True:
        number = _digits(rand, size)
        if all(holds(number) for holds in conditions):
            return number


def _grouped(number: str, size: int, sign: str) -> str:
    return sign.join(number[i : i + size] for i in range(0, len(number), size))


def test_the_check_digits_of_this_file() -> None:
    assert _aadhaar_ok("234567890130") and _aadhaar_ok("499123456783") and not _aadhaar_ok("234567890131")
    assert _tfn_ok("123456782") and not _tfn_ok("123456789")
    assert _abn_ok("11900000017") and not _abn_ok("11900000018")


# -- dates, times and amounts beside a number -------------------------------------------------------

FORMS = [
    *("2026-09-15", "2026/09/15", "15-09-2026", "15/09/2026", "5/9/2026", "15.09.2026", "15/09/26", "15-09-26", "15.09.26"),
    *("15/09", "15/10", "15 Sep 2026", "15 Sep 26", "15-Sep-26", "Sep-26", "September 2026", "MAY 2026", "sept 26"),
    *("2026-09", "09/2026", "09-2026", "2026-27", "2026–27", "2026/27", "2026-2027", "1999-2000", "FY 26-27", "AY 2027-28"),
    *("10:30", "10:30:15", "120000.50", "1,200.50", "1,20,000.50", "0.75"),
]  # fmt: skip


@pytest.mark.parametrize("sign", [" ", "-", "  "])
@pytest.mark.parametrize("form", FORMS)
def test_a_date_a_time_or_an_amount_is_no_part_of_a_number_beside_it(form: str, sign: str) -> None:
    """With numbers chosen so that they and the digits beside them pass for another one."""
    rand = random.Random(form + sign)  # noqa: S311 - a sample, the same each time
    for _ in range(3):
        tfn = _some(rand, 9, _tfn_ok, lambda n: _abn_ok(form[-2:] + n))
        shown = f"{form}{sign}••••••{tfn[-3:]}"
        assert mask_text(f"{form}{sign}{_grouped(tfn, 3, sign)}") == shown
        assert mask_text(shown) == shown
        if re.search(r"(?:19|20)\d\d$", form):
            aadhaar = _some(rand, 12, _aadhaar_ok, lambda n: _aadhaar_ok(form[-4:] + n[:8]))
            shown = f"{form}{sign}••••••••{aadhaar[-4:]}"
            assert mask_text(f"{form}{sign}{_grouped(aadhaar, 4, sign)}") == shown
        if re.match(r"(?:19|20)\d\d", form):
            aadhaar = _some(rand, 12, _aadhaar_ok, lambda n: _aadhaar_ok(n[4:] + form[:4]))
            shown = f"••••••••{aadhaar[-4:]}{sign}{form}"
            assert mask_text(f"{_grouped(aadhaar, 4, sign)}{sign}{form}") == shown
        abn = _some(rand, 11, _abn_ok, lambda n: n[0] != "0" and _tfn_ok(n[2:]))
        text = f"{form} {abn[:2]} {_grouped(abn[2:], 3, ' ')} {form}"
        assert mask_text(text) == text


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        # a year that begins an Aadhaar number or ends one, with a sign that a date has as well
        ("2026-2027-4504", "••••••••4504"),
        ("09-2026-2345-6790", "09-••••••••6790"),
        ("2345 6789 2029-10-09-2026", "••••••••2029-10-09-2026"),
        ("2345-6789-2029-10/09/2026", "••••••••2029-10/09/2026"),
        ("2345 6789 2029-10.09.26", "••••••••2029-10.09.26"),
        ("2345 6789 2029-10-2026", "••••••••2029-10-2026"),
        ("2345-6789-2029-10 Sep 2026", "••••••••2029-10 Sep 2026"),
        ("2345 6789 2029-10:30", "••••••••2029-10:30"),
        # what is masked already still counts as the group it was, or masking twice would change more
        ("2026-2027-4504-4991-2345-6783", "2026-2027-4504-••••••••6783"),
        ("2345 6789 2029-30-10-876-543-202", "2345 6789 2029-30-10-••••••202"),
        # with a space it is a date beside a figure
        ("2026-2027 4504", "2026-2027 4504"),
        ("2026-28 876 543 202", "2026-28 ••••••202"),
        # a date with nothing but spaces, a compact one and a year on its own are digits like any others
        ("15 09 2026 2345 6790", "15 09 ••••••••6790"),
        ("20260912 3456 7890", "20260912 3456 7890"),
        # an amount in one piece that is an identifier: a spreadsheet writes one so
        ("876543202.00 and 234567890130.00", "••••••202.00 and ••••••••0130.00"),
        ("876543202.50 876 543 202", "••••••202.50 ••••••202"),
        ("876543202.15 876 543 742", "••••••202.15 ••••••742"),  # 15 876 543 742 passes for an ABN
        ("404 500 878.50, 404 500 878", "404 500 878.50, ••••••878"),
        # a month is a whole word
        ("mark 2026 2345 6790", "mark ••••••••6790"),
        ("codec 2026 2345 6790", "codec ••••••••6790"),
    ],
)
def test_what_a_date_or_an_amount_is(raw: str, masked: str) -> None:
    assert _aadhaar_ok("202620274504") and _aadhaar_ok("202623456790") and _aadhaar_ok("234567892029")
    assert _tfn_ok("404500878") and _tfn_ok("876543742") and _abn_ok("15876543742")
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


# -- digits that two numbers could share -----------------------------------------------------------


def _shown(groups: list[str], is_one: Callable[[str], bool]) -> str:
    """The rule itself: any three groups that are a number are hidden; those that share a group are hidden as
    one, whose last group stays; the others stay."""
    spans: list[list[int]] = []
    for i in range(len(groups) - 2):
        if is_one("".join(groups[i : i + 3])):
            if spans and i < spans[-1][1]:
                spans[-1][1] = i + 3
            else:
                spans.append([i, i + 3])
    parts, at = [], 0
    for start, end in spans:
        parts += [*groups[at:start], "•" * sum(map(len, groups[start : end - 1])) + groups[end - 1]]
        at = end
    return " ".join([*parts, *groups[at:]])


@pytest.mark.parametrize(("size", "is_one"), [(3, _tfn_ok), (4, _aadhaar_ok)])
def test_digits_that_two_numbers_could_share_are_hidden(size: int, is_one: Callable[[str], bool]) -> None:
    rand = random.Random(size)  # noqa: S311 - a sample, the same each time
    shared = 0
    for _ in range(3000):
        groups = [_digits(rand, size) for _ in range(rand.randrange(3, 8))]
        for i in range(2, len(groups)):
            if rand.random() < 0.4:  # by chance alone, two that share digits would be rare
                wanted = "".join(groups[i - 2 : i])
                groups[i] = next(
                    (g for g in (_digits(rand, size) for _ in range(60)) if is_one(wanted + g)), groups[i]
                )
        shown = _shown(groups, is_one)
        shared += "•" * 3 * size in shown
        assert mask_text(" ".join(groups)) == shown, groups
        assert mask_text(shown) == shown
        assert mask_text("/a?q=" + quote(" ".join(groups))) == "/a?q=" + shown.replace(" ", "%20")
    assert shared > 500


def test_digits_that_two_numbers_share_are_hidden_in_an_address_too() -> None:
    """A browser encodes a space and never a dash. As the address stands, only what has dashes throughout is found
    then, and masked by itself it would hide the rest of the other number."""
    rand = random.Random(20)  # noqa: S311 - a sample, the same each time
    for size, is_one in ((3, _tfn_ok), (4, _aadhaar_ok)) * 100:
        # the second one begins with the last group of the first, and no Aadhaar number with 0 or 1
        first = _grouped(_some(rand, 3 * size, is_one, lambda n, at=-size: n[at] not in "01"), size, " ")  # type: ignore[misc]
        last = first[-size:]
        second = _some(rand, 2 * size, lambda n, last=last, is_one=is_one: is_one(last + n))  # type: ignore[misc]
        shown = "•" * 4 * size + second[-size:]
        text = f"{first}-{second[:size]}-{second[size:]}"
        assert mask_text(text) == shown
        for encoded in (
            quote(text),
            quote(quote(text)),
            text.replace(" ", "+"),
            text.replace(" ", "+").replace("-", "%2D"),
            text.replace(" ", "%20", 1),
        ):
            assert mask_text("/a?q=" + encoded) == "/a?q=" + shown, encoded


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        # Aadhaar numbers and TFNs from the review of b3afa91
        ("/a?q=5696%202963%208429-4184-7612-5049", "/a?q=••••••••••••••••••••5049"),
        ("/a?q=080%20715%20265-665-854-386%203235", "/a?q=•••••••••••••••386%203235"),
        ("/a?q=349%20593%20539-107-844-863-748-790", "/a?q=••••••••••••844-••••••790"),
        # What is found only as the text stands ("%45" is an E) may bring out what is found only decoded
        (f"%C2%A0{PAN}%456-509-440", "%C2%A0••••••001Q%••••••440"),
        (f"%25C2%25A0{PAN}%456-509-440", "%25C2%25A0••••••001Q%••••••440"),
    ],
)
def test_every_reading_of_an_address_counts(raw: str, masked: str) -> None:
    assert _tfn_ok("456509440")
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


@pytest.mark.parametrize("sign", ["%20", "+", "%2520"])
def test_dates_and_public_numbers_in_an_address_stay_readable(sign: str) -> None:
    rand = random.Random(sign)  # noqa: S311 - a sample, the same each time
    for form in FORMS:
        abn = _some(rand, 11, _abn_ok, lambda n: n[0] != "0" and _tfn_ok(n[2:]))
        public = [f"{abn[:2]} {_grouped(abn[2:], 3, ' ')}", f"ABN {abn[:2]} {abn[2:]}", "ACN 876 543 001"]
        identifier = f"{rand.getrandbits(128):032x}"
        text = f"/a?q={form} {rand.choice(public)} {form} {identifier} {form}".replace(" ", sign)
        assert mask_text(text) == text


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("876  543 202", "••••••202"),
        ("876 543  202", "••••••202"),
        ("2026  2345 6790", "••••••••6790"),
        ("404  876 543  202", "404  ••••••202"),
    ],
)
def test_two_spaces_in_one_place_only(raw: str, masked: str) -> None:
    assert mask_text(raw) == masked


def test_two_spaces_on_both_sides_of_a_group_are_as_good_as_one() -> None:
    """The first nine digits are a TFN, and so are the last nine: whichever is written with two spaces."""
    rand = random.Random(6)  # noqa: S311 - a sample, the same each time
    for _ in range(200):
        a, b, c = _grouped(_some(rand, 9, _tfn_ok), 3, " ").split()
        d, e = _grouped(_some(rand, 6, lambda n, c=c: _tfn_ok(c + n)), 3, " ").split()  # type: ignore[misc]
        assert mask_text(f"{a}  {b}  {c} {d} {e}") == f"••••••••••••{e}"
        assert mask_text(f"{a} {b} {c}  {d}  {e}") == f"••••••••••••{e}"


# -- behind a bank number --------------------------------------------------------------------------


@pytest.mark.parametrize("size", [2, 3, 4, 6, 30])
def test_a_number_behind_a_bank_number_is_masked_however_long_that_is(size: int) -> None:
    rand = random.Random(size)  # noqa: S311 - a sample, the same each time
    for length in range(6, 31):
        bank = _grouped(_digits(rand, length), size, " ")
        for sign in (" ", "-"):
            tfn = _some(rand, 9, _tfn_ok, lambda n, two=bank[-2:]: " " in two or _abn_ok(two + n))  # type: ignore[misc]
            aadhaar = _some(rand, 12, _aadhaar_ok)
            for number, groups in ((tfn, 3), (aadhaar, 4)):
                text = f"{bank}{sign}{_grouped(number, groups, ' ')}"
                places = [
                    mask_text(f"A/c No. {text}"),
                    mask_data({"bank_account": text})["bank_account"],
                    mask_data({"account_note": text})["account_note"],
                ]
                end = rf"•{{{len(number) - 4}}}(?:{number[-4:]}|•{number[-3:]})$"
                assert [place for place in places if not re.search(end, place)] == [], text
                assert mask_text(places[0]) == places[0]
            assert mask_text(f"A/c No. {bank}{sign}{PAN}").endswith("••••••001Q")
    assert mask_text(f"account no. 001234567801{PAN}") == "account no. ••••••••7801••••••001Q"


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        # the date is no part of the bank number before it (ISS-0089), nor 93 one of an ABN or 2026 one of an Aadhaar number
        ("account 0012 3456 7890 1992/93 {tfn}", "account •••••••••••• 1992/93 ••••••{end}"),
        ("A/c No. 0012 3456 7890 1234 56 01-2026 23456790", "A/c No. •••••••••••••••••• 01-2026 23456790"),
    ],
)
def test_a_date_that_a_bank_number_begins(raw: str, masked: str) -> None:
    tfn = _some(random.Random(93), 9, _tfn_ok, lambda n: _abn_ok("93" + n))  # noqa: S311 - always the same
    text, shown = raw.format(tfn=_grouped(tfn, 3, " ")), masked.format(end=tfn[-3:])
    assert mask_text(text) == shown
    assert mask_text(shown) == shown


# -- public numbers --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "readable",
    [
        *("11 900 000 017", "11-900-000-017", "11  900  000  017", "11900000017", "404 11 900 000 017 101"),
        *("ABN 53 900000033", "abn: 32 900000025", "ABN no. 17 900 000076", "ABN53 900000033", "ABN 52 876543131"),
        *("ACN 876 543 001", "acn:876543001", "A.C.N. No. 876-543-190", "ACN no 876 543 001 876", "ACN  876\u2009543\u2009190"),
        "2026-09-15 ACN 876 543 001 2026-09-15",
    ],
)  # fmt: skip
def test_public_numbers_stay_readable(readable: str) -> None:
    assert _tfn_ok("876543001") and _tfn_ok("876543190") and _tfn_ok("876543131") and _abn_ok("52876543131")
    assert mask_text(readable) == readable
    for encoded in (quote(readable), quote(quote(readable)), readable.replace(" ", "+")):
        assert mask_text("/a?q=" + encoded) == "/a?q=" + encoded


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        # eleven digits in other groups than an ABN has, and no "ABN" directly before them
        ("52 876543131", "52 ••••••131"),
        ("52-876 543 131", "52-••••••131"),
        ("20260152 876 543 131", "20260152 ••••••131"),
        ("ABN of 52 876543131", "ABN of 52 ••••••131"),
        # nine that are no ACN, or not directly after "ACN"
        ("ACN 876 543 202", "ACN ••••••202"),
        ("ACN 876 543 001, 876 543 001", "ACN 876 543 001, ••••••001"),
        ("ACN 876 543 001 876 543 202", "ACN 876 543 001 ••••••202"),
        ("ACN (876 543 001)", "ACN (••••••001)"),
        ("ACN number 876 543 001", "ACN number ••••••001"),
        ("acn_876543001.pdf", "acn_••••••001.pdf"),
        ("VACN 876 543 001", "VACN ••••••001"),
        ("ABN 876 543 001", "ABN ••••••001"),
        ("१५ ८७६ ५४३ ७४२", "१५ ••••••७४२"),  # the digits of an ABN, but not those of ASCII
        # percent-encoded in an address: only what may stand between the name and the number does
        ("/a?q=ACN%28876543001%29", "/a?q=ACN%28••••••001%29"),
        ("/a?q=ACN%2520876543202", "/a?q=ACN%2520••••••202"),
    ],
)
def test_what_only_looks_like_a_public_number_is_masked(raw: str, masked: str) -> None:
    assert mask_text(raw) == masked


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        *(("01 876 543 210", "01 ••••••210"), ("05-876-543-454", "05-••••••454"), ("00  876  543  793", "00  ••••••793")),
        *(("ABN 01 876 543 210", "ABN 01 ••••••210"), ("abn no. 05 876543454", "abn no. 05 ••••••454")),
        # what is beside them stays as it was: an ABN, an ACN that begins with 0, an amount
        ("11 900 000 017, 05 876 543 454", "11 900 000 017, 05 ••••••454"),
        ("ACN 000 000 019, 05 876 543 454", "ACN 000 000 019, 05 ••••••454"),
        ("05 876 543 454, 876 543 202.50", "05 ••••••454, 876 543 202.50"),
        # without a TFN in them they are digits like any others
        *(("00 900 000 022", "00 900 000 022"), ("01876543210", "01876543210"), ("ABN 018765 43210", "ABN 018765 43210")),
        # one may begin in them
        ("01 100 100 876 543 202", "01 100 100 ••••••202"),
        # and hides no less of the one behind them, which has two spaces in one place only
        ("01 100 120 301 876  543 202", "01 100 ••••••••••••202"),
        ("01 100 120 301 2345 6789  0130", "01 100 120 301 ••••••••0130"),
    ],
)  # fmt: skip
def test_eleven_digits_that_begin_with_0_are_no_abn(raw: str, masked: str) -> None:
    """Though all of these have the sum of one (ISS-0083)."""
    eleven = re.search(r"0(?:[ -]*\d){10}(?!\d)", raw)
    assert eleven and _abn_ok(re.sub("[ -]", "", eleven[0]))
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


def test_a_tfn_behind_a_pair_that_begins_with_0_is_masked() -> None:
    rand, tried = random.Random(83), 0  # noqa: S311 - a sample, the same each time
    while tried < 200:
        tfn, pair = _some(rand, 9, _tfn_ok), f"0{rand.randrange(10)}"
        if not _abn_ok(pair + tfn):
            continue
        tried += 1
        for sign in (" ", "-", "  "):
            assert mask_text(f"{pair}{sign}{_grouped(tfn, 3, sign)}") == f"{pair}{sign}••••••{tfn[-3:]}"


def test_a_public_number_in_a_bank_fact_is_masked() -> None:
    """There any number of eight digits or more is one of the bank's (rule 2)."""
    fact = {"account_note": "ACN 876 543 001, ABN 11 900 000 017", "acn": "876543001"}
    assert mask_data(fact) == {"account_note": "ACN •••••3001, ABN •••••••0017", "acn": "••••••001"}


# -- "_" between the groups, directly after the word that names the number (ISS-0085) ---------------

AADHAAR_WORDS = ["Aadhaar", "aadhar", "UID", "customer_uid", "clientUid", "AADHAAR"]
TFN_WORDS = ["TFN", "tfn", "director_tfn", "clientTfn"]
ENCODED: list[Callable[[str], str]] = [
    str,
    lambda text: "/a?q=" + quote(text, safe=""),
    lambda text: "/a?q=" + quote(quote(text, safe=""), safe=""),
    lambda text: "/a?q=" + quote_plus(text).replace("_", "%5F"),
    lambda text: ascii(text)[1:-1],
]


@pytest.mark.parametrize(
    "naming",
    ["", "_", " ", "-", ": ", "=", " #", " No. #", '": "', "_no_", " No. ", " number: ", " num ", ":\n", "\u00a0", "__",
     " (", "(", ", ", ",", ":** ", " => ", "> ", " [", "'] => ('", ") * ", " No. (", " (no. ", "), num, ["],
)  # fmt: skip
def test_underscores_between_the_groups_count_after_the_word(naming: str) -> None:
    rand = random.Random(naming)  # noqa: S311 - a sample, the same each time
    for size, is_one, words in ((4, _aadhaar_ok, AADHAAR_WORDS), (3, _tfn_ok, TFN_WORDS)):
        for word in words:
            for gaps in ("__", "_ ", "-_", " _", "_-"):
                number = _some(rand, 3 * size, is_one)
                wrong = number[:-1] + str((int(number[-1]) + 1) % 10)
                after = rand.choice(["", ".pdf", "_2026_0915.pdf", ", ZZZ", " 2026-09-15"])
                line = f"{word}{naming}{{}}{number[2 * size : -1]}{{}}{after}"
                first = f"{number[:size]}{gaps[0]}{number[size : 2 * size]}{gaps[1]}"
                for encode in ENCODED:
                    shown = encode(line.format("MASK", number[-1])).replace("MASK", "•" * 2 * size)
                    assert mask_text(encode(line.format(first, number[-1]))) == shown
                    assert mask_text(shown) == shown
                    other = encode(line.format(first, wrong[-1]))
                    assert mask_text(other) == other


def test_underscores_count_nowhere_else() -> None:
    """What is masked before it is stored is lost, and names of files are full of such digits."""
    rand = random.Random(85)  # noqa: S311 - a sample, the same each time
    for size, is_one in ((3, _tfn_ok), (4, _aadhaar_ok)) * 50:
        number = _grouped(_some(rand, 3 * size, is_one), size, "_")
        for before in (
            "",
            "ZZZ_",
            "scan_",
            "INV ",
            "guid_",
            "fluid ",
            "account_",
            "BSB_",
            "tfn_ZZZ_",
            "UID of ",
        ):
            assert mask_text(f"{before}{number}.pdf") == f"{before}{number}.pdf"
        # each word names its own kind of number
        other = "aadhaar_" if size == 3 else "tfn_"
        assert mask_text(other + number) == other + number


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        # there the check digits alone decide, not what else the digits look like
        ("UID_2026_0915_1007.pdf", "UID_••••••••1007.pdf"),
        ("tfn_876_543_202.50", "tfn_••••••202.50"),
        ("aadhaar 2345_6789-2029-10-09", "aadhaar ••••••••2029-10-09"),
        ("aadhaar 2345-6789-2029-10-09", "aadhaar ••••••••2029-10-09"),  # also without "_" (ISS-0089)
        # digits shared with a number behind it, which counts with spaces or dashes
        ("tfn 876_543_202 876 543", "tfn ••••••202 876 543"),
        ("tfn 080_715 265-665-854", "tfn ••••••••••••854"),
        ("tfn_876_549_005_876_549_013", "tfn_••••••005_876_549_013"),
        ("TFN 876_543  202", "TFN ••••••202"),
        # a longer number, a sign missing or doubled, other signs before it: not what the rule names
        *((same, same) for same in ("tfn_876_543_2021", "tfn_876_543_202x", "tfn_876543_202", "tfn_876__543_202")),
        *((same, same) for same in ("tfn\0876_543_202", "tfn_876.543_202")),
        ("TFN (876_543_202)", "TFN (••••••202)"),
        ("TFN, 876_543_202", "TFN, ••••••202"),
        ("{uid: {2345_6789_0130}}", "{uid: {••••••••0130}}"),
        ("{tfn} 876_543_202", "{tfn} ••••••202"),
        # the number word of the longer name is a part of it: one more may follow, as after "TFN"
        ("tax file number no. 876_543_202", "tax file number no. ••••••202"),
        ("tax_file_no_no_876_543_202.pdf", "tax_file_no_no_••••••202.pdf"),
        ("Tax File No. (number: 876_543_202)", "Tax File No. (number: ••••••202)"),
        *((same, same) for same in ("TFN number no. 876_543_202", "tax file number no. no. 876_543_202")),
        # a word between, or a part of a name only
        *((same, same) for same in ("TFN (AU) 876_543_202", "TFN, see 876_543_202", "tax_file_number_x_876_543_202")),
        *((same, same) for same in ("tax_file_876_543_202", "tax file: 876_543_202", "file_number_876_543_202")),
        *((same, same) for same in ("tax file notes 876_543_202", "tax-return-file no. 876_543_202")),
        *((same, same) for same in ("UID card 2345_6789_0130", "card_2345_6789_0130", "Aadhaar cards 2345_6789_0130")),
    ],
)  # fmt: skip
def test_which_groups_with_underscores_are_a_number(raw: str, masked: str) -> None:
    assert _tfn_ok("080715265") and _tfn_ok("265665854") and _aadhaar_ok("202609151007")
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


@pytest.mark.parametrize(
    ("fact", "audited"),
    [
        ({"tfn": "876_543_202"}, {"tfn": "••••••202"}),
        ({"tax_file_number": ["876_543_202.pdf"]}, {"tax_file_number": ["••••••202.pdf"]}),
        ({"tfn_us": {"form": "no. 876_543-202"}}, {"tfn_us": {"form": "no. ••••••202"}}),
        ({"client_uid": "2345_6789_0130"}, {"client_uid": "••••••••0130"}),
        # a fact may be named for both, or for a bank account as well
        (
            {"tfn_or_aadhaar": ["876_543_202", "2345_6789_0130"]},
            {"tfn_or_aadhaar": ["••••••202", "••••••••0130"]},
        ),
        ({"tfn_account": ["876_543_202", "123456"]}, {"tfn_account": ["••••••202", "••3456"]}),
        ({"tfn_or_bsb": ["876-543_202", "062-000/12345"]}, {"tfn_or_bsb": ["••••••202", "••2000/••345"]}),
        ({"tfn_account": "025-422%202026-27"}, {"tfn_account": "••••••%••••2627"}),  # as with "account" alone
        ({"uid_2345_6789_0130": "x"}, {"uid_••••••••0130": "x"}),
        ({"trustee_tax_file_no": "(876_543_202)"}, {"trustee_tax_file_no": "(••••••202)"}),
        ({"Tax  File  Number": ["876_543_202", 876543202]}, {"Tax  File  Number": ["••••••202"] * 2}),
        ({"spouse_aadhaar_card": "[2345_6789_0130]"}, {"spouse_aadhaar_card": "[••••••••0130]"}),
        ({"tax_file_number_876_543_202": "x"}, {"tax_file_number_••••••202": "x"}),
        ({"tax_file_no_no_876_543_202": "x"}, {"tax_file_no_no_••••••202": "x"}),
        ({"note": "tax file number no. 876_543_202"}, {"note": "tax file number no. ••••••202"}),
        # not directly behind the name, or behind another one
        ({"tfn": "ZZZ_876_543_202"}, {"tfn": "ZZZ_876_543_202"}),
        ({"guid": "2345_6789_0130"}, {"guid": "2345_6789_0130"}),
        ({"scan": "876_543_202"}, {"scan": "876_543_202"}),
        ({"tax_file": ["876_543_202", 876543202]}, {"tax_file": ["876_543_202", 876543202]}),
    ],
)
def test_underscores_after_the_name_of_a_fact(fact: dict[str, Any], audited: dict[str, Any]) -> None:
    assert mask_data(fact) == audited
    assert mask_data(audited) == audited


# -- the longer names, and numbers joined to a name (ISS-0087) --------------------------------------

LONGER_NAMES = {
    "TFN": [
        "tax file number", "Tax File No.", "tax_file_num", "TAX-FILE-NUMBER", "TaxFileNumber", "taxfileno", "tax  file\nno",
        "director_tax_file_number", "Tax\u00a0File\u00a0Number",
    ],
    "Aadhaar": ["Aadhaar card", "aadhar_card", "AADHAAR-CARD", "AadhaarCard", "aadharcard", "spouse_aadhaar  card"],
}  # fmt: skip


@pytest.mark.parametrize("name", LONGER_NAMES)
def test_a_longer_name_counts_as_the_short_one_does(name: str) -> None:
    """Whatever follows, with valid check digits and without, and in an address too."""
    rand = random.Random(name)  # noqa: S311 - a sample, the same each time
    size, is_one = (3, _tfn_ok) if name == "TFN" else (4, _aadhaar_ok)
    masked = 0
    for longer in LONGER_NAMES[name]:
        for _ in range(250):
            number = _some(rand, 3 * size, is_one) if rand.random() < 0.7 else _digits(rand, 3 * size)
            gaps = rand.choice(
                [("", ""), ("_", "_"), (" ", "-"), ("  ", " "), ("_", " "), ("", "_"), ("__", "_")]
            )
            groups = f"{number[:size]}{gaps[0]}{number[size : 2 * size]}{gaps[1]}{number[2 * size :]}"
            what = rand.choice([groups, groups, groups, rand.choice(FORMS), _digits(rand, 8)])
            sign = rand.choice(["", "", "_", " ", ": ", " (", ", ", " => ", " AU ", "/", "x"])
            sign += rand.choice(["", "", "no. ", "No", "num_", "number ", "number no. "])
            rest = f"{sign}{what}{rand.choice(['', '.pdf', ' 2026-09-15', '_2026', ' 543 876', 'x'])}"
            for encode in ENCODED:
                shown = mask_text(encode(name + rest))
                assert mask_text(encode(longer + rest)) == encode(longer) + shown[len(encode(name)) :], rest
                masked += "•" * 2 * size in shown
    assert masked > 1000


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("TaxFileNumber876543202.pdf", "TaxFileNumber••••••202.pdf"),
        ("tax_file_no876 543 202", "tax_file_no••••••202"),
        ("AadhaarCard2345-6789-0130", "AadhaarCard••••••••0130"),
        ("Tax File Number (TFN)876_543_202", "Tax File Number (TFN)••••••202"),
        # "no" and the like belong to the name, and "uid" may end a longer one
        ("tfn_no876543202", "tfn_no••••••202"),
        ("Aadhaar card No234567890130", "Aadhaar card No••••••••0130"),
        ("TaxFileNumberNo876543202", "TaxFileNumberNo••••••202"),
        ("/tax_file_no_no876%20543%20202", "/tax_file_no_no••••••202"),
        ("UID (number2345 6789 0130)", "UID (number••••••••0130)"),
        ("clientUid234567890130", "clientUid••••••••0130"),
        ("2026uid234567890130", "2026uid••••••••0130"),
        # what a date or an amount takes is no part of the number, as before
        *((same, same) for same in ("UID2026-2027 4504", "AadhaarCard2026-2027 4504", "TFN404 500 878.50")),
        ("TaxFileNumber404 500 878.50", "TaxFileNumber404 500 878.50"),
        # but not a date that seems to begin with the last four digits of an Aadhaar number (ISS-0089)
        ("aadhaar2345-6789-2029-10-09", "aadhaar••••••••2029-10-09"),
        # wrong check digits, a part of a name, or another word
        *((same, same) for same in ("TaxFileNumber876543203", "AadhaarCard234567890131", "tfn_no876543203")),
        *((same, same) for same in ("tax_file876543202", "TaxFile876543202", "FileNumber876543202")),
        *((same, same) for same in ("UIDcard234567890130", "guid_no234567890130", "TaxFileNumberX876543202")),
    ],
)  # fmt: skip
def test_a_number_joined_to_its_name(raw: str, masked: str) -> None:
    assert _aadhaar_ok("202620274504") and _tfn_ok("404500878") and _aadhaar_ok("234567892029")
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


# -- the account number behind a BSB (ISS-0084, ISS-0087) ------------------------------------------

BEFORE_A_BSB = [
    "BSB ", "bsb=", "BSB No. ", "BSB: ", "client_bsb:", "**BSB:** ", "BSB|", "BSB\n",
    "BSB/Account: ", "BSB-Acc: ", "BSB Acc ", "BSB & A/c No. ", "BSB and account number: ", "BSB_ac=", "bsbAccount: ",
    "BSB No. / Account No.: ", "BSB,Acct\n", "BSB | Account number | ",
]  # fmt: skip
BETWEEN = [",", "/", ";", "|", "\t", "\n", "\r\n", ", ", " / ", " ; ", " | ", " \t ", ",\n", "\n\n  "]
COLONS = [":", ": ", " : ", ":\n"]


@pytest.mark.parametrize("before", BEFORE_A_BSB)
def test_the_account_number_behind_a_bsb_is_masked(before: str) -> None:
    rand = random.Random(before)  # noqa: S311 - a sample, the same each time
    for between in BETWEEN + COLONS:
        for length in range(4, 13):
            bsb, number = _digits(rand, 6), _some(rand, length, lambda n: not (_tfn_ok(n) or _aadhaar_ok(n)))
            groups = _grouped(number, size := rand.choice([4, 5, 20]), rand.choice([" ", "-"]))
            after = rand.choice(["", ", ZZZ Pty Ltd", ".pdf", "\n", " |", "; 2026-09-15"])
            shown = f"•{'•' * (length - 4)}{number[-3:]}" if 5 <= length <= 10 else groups
            if length > 10 and size == 5:  # the first group alone counts
                shown = "•••••" + groups[5:]
            for sign in ("-", " ", ""):
                text = f"{before}{bsb[:3]}{sign}{bsb[3:]}{between}{groups}{after}"
                assert mask_text(text) == f"{before}••{bsb[2:]}{between}{shown}{after}", text
                encoded = quote(text, safe="")
                assert number not in re.sub("%..|[ -]", "", mask_text(encoded)) or shown == groups
                assert mask_text(mask_text(encoded)) == mask_text(encoded)


@pytest.mark.parametrize("between", [", ", "/", ";", "|", "\t", "\n", *COLONS])
def test_a_figure_behind_the_account_number_stays_and_does_not_keep_that_readable(between: str) -> None:
    rand = random.Random(between)  # noqa: S311 - a sample, the same each time
    for length in range(5, 11):
        for sign in (" ", "-", "  ", " - ", "\u00a0"):
            before, number = rand.choice(BEFORE_A_BSB), _digits(rand, length)
            size = rand.randrange(11 - length, 9)
            # none that is a part of a number itself, with the 20 of "%2520" either
            figure = _some(
                rand, size, lambda n, number=number: not (_aadhaar_ok(number + n) or _tfn_ok("20" + n))
            )  # type: ignore[misc]
            after = rand.choice(["", " CR", " 45", " 2026-09-15", ".pdf"])
            for encode in ENCODED:
                shown = encode(f"{before}XX2000{between}{'X' * length}{sign}{figure}{after}").replace(
                    "X", "•"
                )
                assert mask_text(encode(f"{before}062-000{between}{number}{sign}{figure}{after}")) == shown
                assert mask_text(shown) == shown


@pytest.mark.parametrize(
    "behind",
    [
        *(f", {form}" for form in FORMS if not form.startswith(("120000", "FY", "AY"))),
        *("/120000.50", ", FY 26-27", " | AY 2027-28", ", 11 900 000 017", ";11900000017", ", ABN 11 900000017"),
        *(", ACN 876 543 001", ", 062-001", "/062-001 and 062-002", ", 062-001 12345", "; 062-001, 12345678"),
        *(", 1234", ", 12345678901", ", 1234 5678 9012", ", INV 1234567", ", INV1234567"),
        *(", $250000", ", 250,000", ". 12345678", " (12345678)", ',"12345678"', ", / 12345678"),
        *(") 12345678", " and 12345678", ", -12345678"),
        *(f": {form}" for form in FORMS), ":10:30", ":2026-09-15 1200", ": 11 900 000 017", ":11900000017",
        *(": 062-001", ": 062-001 12345678", ": 1234", ": 12345678901", ": 1234 5678 9012", ": INV 1234567", ": $250000"),
        # a figure behind what is no account number
        *(", 12345678901 1200", ", 123456789012-1200", ", 17 900 000 076 1200", ", 11900000017 1200", ", 1234 1200 450"),
    ],
)  # fmt: skip
def test_what_else_stands_behind_a_bsb(behind: str) -> None:
    for before in ("BSB ", "BSB/Account: ", "BSB Acc "):
        assert mask_text(f"{before}062-000{behind}") == f"{before}••2000{behind}"
    assert mask_text(f"062-000{behind}") == f"062-000{behind}"


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("062-000, 12345678", "062-000, 12345678"),
        ("BSB (062-000) 12345678", "BSB (••2000) 12345678"),
        ("BSB 062-000 12345678", "BSB ••••••••••5678"),
        ("BSB 062-000-1, 12345678", "BSB •••0001, 12345678"),
        (f"BSB 062-000{' ' * 20}12345678", f"BSB ••••••{' ' * 20}12345678"),  # as before: spaces are no such sign
        # an account number in threes is no second BSB
        ("BSB 062-000, 123-456-789", "BSB ••2000, ••••••789"),
        # two spaces may stand in it or set it apart; then no digit is shown that what follows could go on from
        ("BSB 062-000, 1234  5678", "BSB ••2000, •••••678"),
        ("BSB 062-000, 12345678  1200", "BSB ••2000, ••••••••  1200"),
        ("BSB 062-000, 12345678 2026-09-15", "BSB ••2000, •••••••• 2026-09-15"),
        # it may be a TFN as well, or have one in it
        ("BSB 062-000, 876 543 202", "BSB ••2000, ••••••202"),
        ("BSB 062-000, 1 876 543 202", "BSB ••2000, •••••••202"),
        ("BSB 062-000: 12345678", "BSB ••2000: •••••678"),
        # of more than ten digits the first group alone: what follows stays, or is masked as what it is itself
        ("BSB 062-000, 61412 345 678", "BSB ••2000, ••••• 345 678"),
        ("BSB 062-000, 14702-88106-83", "BSB ••2000, •••••-88106-83"),
        ("BSB 062-000: 12345678 17 900 000 076", "BSB ••2000: •••••••• 17 900 000 076"),
        ("BSB 062-000, 12345678 876 543 202", "BSB ••2000, •••••••• ••••••202"),
        ("BSB 062-000, 12345678 2345 6789 0130", "BSB ••2000, •••••••• ••••••••0130"),
        ("BSB 062-000, 876543 202 1200", "BSB ••2000, ••••••202 1200"),
        ("BSB 062-000, 12345678 45", "BSB ••2000, •••••••845"),  # ten digits in all are one number
        # but the first digits of an amount are none of it
        ("BSB 062-000, 12345678 1,200.50", "BSB ••2000, •••••••• 1,200.50"),
        ("BSB 062-000: 1234 5678  45,300.75", "BSB ••2000: ••••••••  45,300.75"),
        ("BSB 062-000, 1234567-1,20,000.50 CR", "BSB ••2000, •••••••-1,20,000.50 CR"),
        ("BSB 062-000, 1234 567,200.50", "BSB ••2000, ••••567,200.50"),  # four digits are too few without them
        ("BSB 062-000, 12345678; BSB 062-001, 12345", "BSB ••2000, •••••678; BSB ••2001, ••345"),
        # "ACN" joined to it begins no word, and an ABN does not begin inside it (900 000 017 passes for a TFN)
        ("BSB 062-000, 12345678ACN 876 543 001", "BSB ••2000, •••••678ACN ••••••001"),
        ("BSB 062-000, 1234 11  900  000  017", "BSB ••2000, ••••••  ••••••017"),
        # joined to a short word "BSB" names a BSB, and nothing else counts for less than it did
        ("BSB Acc 062-000", "BSB Acc ••2000"),
        ("BSB/Acc062 000", "BSB/Acc••2000"),
        ("BSB/Acc907 853  2345 6789 0130", "BSB/Acc••••••••••••••0130"),
        *((same, same) for same in ("BSB/Acc, 09-2026", "BSB Acc 1234567", "BSB according to 062-000, 12345678")),
        *((same, same) for same in ("BSB of 062-000, 12345678", "ABSB 062-000, 12345678", "bsbs 062-000, 12345678")),
    ],
)  # fmt: skip
def test_which_number_is_behind_a_bsb(raw: str, masked: str) -> None:
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


@pytest.mark.parametrize(
    ("fact", "audited"),
    [
        ({"refund_bsb": "062-000/123456"}, {"refund_bsb": "••2000/•••456"}),
        ({"bsb_and_account": ["062 000, 12345"]}, {"bsb_and_account": ["••2000, ••345"]}),
        ({"bsbAccountNo": "Acc 062-000; 12345"}, {"bsbAccountNo": "Acc ••2000; ••345"}),
        ({"bsb": "062-000, 2026-09-15"}, {"bsb": "••2000, 2026-09-15"}),
        ({"bsb": 62000123}, {"bsb": "••••0123"}),
        (
            {"payee_bsb": ["062-000: 123456", "062-000: 10:30"]},
            {"payee_bsb": ["••2000: •••456", "••2000: 10:30"]},
        ),
        ({"note": "BSB 062-000, 12345 678900"}, {"note": "BSB ••2000, ••••• 678900"}),
        # only the name directly before the value, and only a BSB
        ({"bsb": {"text": "062-000, 12345"}}, {"bsb": {"text": "062-000, 12345"}}),
        ({"bsb_register": "062-000, 12345"}, {"bsb_register": "062-000, 12345"}),
        ({"bank_account": "062-000, 12345"}, {"bank_account": "••2000, 12345"}),
    ],
)
def test_a_fact_named_for_a_bsb(fact: dict[str, Any], audited: dict[str, Any]) -> None:
    assert mask_data(fact) == audited
    assert mask_data(audited) == audited


# -- what holds for every text ---------------------------------------------------------------------


def test_masking_pairs_and_underscores_twice_changes_nothing_more() -> None:
    """Whatever stands around them, encoded in part or whole, and in facts."""
    rand = random.Random(84)  # noqa: S311 - a sample, the same each time
    codes = ["%20", "%2520", "%5F", "%2C", "%2F", "%09", "%0A", "%2D", "+", r"\n", r"\t", "%"]
    signs = [*" _-,/;|\t\n", ": ", "  ", ", "]
    names = ["tfn", "uid", "bsb", "refund_bsb", "bsb_account", "account_tfn", "note"]
    for _ in range(5000):
        pieces = [
            rand.choice(
                [
                    lambda: rand.choice([*BEFORE_A_BSB, *AADHAAR_WORDS, *TFN_WORDS]),
                    lambda: _grouped(_some(rand, 9, _tfn_ok), 3, rand.choice("_ -")),
                    lambda: _grouped(_some(rand, 12, _aadhaar_ok), 4, rand.choice("_ -")),
                    lambda: f"{_digits(rand, 3)}-{_digits(rand, 3)}{rand.choice(BETWEEN)}{_digits(rand, 8)}",
                    lambda: rand.choice([*FORMS, _digits(rand, rand.randrange(1, 9))]),
                ]
            )()
            for _ in range(rand.randrange(2, 7))
        ]
        some = signs if rand.random() < 0.5 else signs + codes
        text = rand.choice(["", "/a?q="]) + "".join(piece + rand.choice(some) for piece in pieces)
        once = mask_text(text)
        assert mask_text(once) == once, text
        fact = {rand.choice(names): text, text: [text]}
        assert mask_data(mask_data(fact)) == mask_data(fact), fact


def test_masking_more_spellings_twice_changes_nothing_more() -> None:
    """The same for the longer names, the signs before "_" and figures behind an account number."""
    rand = random.Random(87)  # noqa: S311 - a sample, the same each time
    names = [*LONGER_NAMES["TFN"], *LONGER_NAMES["Aadhaar"], "TFN", "tfn_no", "clientUid", *BEFORE_A_BSB]
    signs = [*" _-,:;(", "", "", ") ", " => ", ": ", "  "]
    codes = ["%20", "%5F", "%3A", "%28", "%252C", "+", r"\n"]
    for _ in range(2500):
        pieces = [
            rand.choice(
                [
                    lambda: rand.choice(names),
                    lambda: _grouped(_some(rand, 9, _tfn_ok), 3, rand.choice(["_", " ", "-", ""])),
                    lambda: _grouped(_some(rand, 12, _aadhaar_ok), 4, rand.choice(["_", " ", "-", ""])),
                    lambda: (
                        f"BSB {_digits(rand, 6)}{rand.choice(COLONS)}{_digits(rand, 8)} {_digits(rand, 4)}"
                    ),
                    lambda: rand.choice([*FORMS, _digits(rand, rand.randrange(1, 11))]),
                ]
            )()
            for _ in range(rand.randrange(2, 7))
        ]
        some = signs if rand.random() < 0.5 else signs + codes
        text = rand.choice(["", "/a?q="]) + "".join(piece + rand.choice(some) for piece in pieces)
        once = mask_text(text)
        assert mask_text(once) == once, text
        fact = {rand.choice(["tax_file_no", "aadhaar_card", "payee_bsb", "note"]): text, text: [text]}
        assert mask_data(mask_data(fact)) == mask_data(fact), fact


def test_the_time_for_more_spellings_grows_with_the_length() -> None:
    """Counted is the time this process computes: some 0.1 seconds for the longest."""
    parts = [
        "tax ", "tax file ", "tax_file_no", "tax file no ", "tax file no no no ", "no no_", "aadhaar card ", "aadhaar ",
        "tfn(", "tfn no(", "tfn_no876 ",
        "(", ",", "* ", "no ", "BSB 062-000: ", "BSB 062-000:12345 ", "BSB 062-000: 12345678 1200 ", "12345678 1200 ",
        "tax_file_number_876_549_005 ", "TaxFileNumber876543202", " ", "_", ".",
    ]  # fmt: skip
    for length, seconds in ((4_000, 1.0), (65_000, 3.0)):
        for part in parts:
            for start in ("", "/?q=tax file no", "aadhaar", "BSB 062-000: 12345678"):
                text = start + part * (length // len(part)) + "z"
                began = time.process_time()
                mask_text(text)
                assert time.process_time() - began < seconds, f"{start!r} and {part!r} repeated to {length}"


def test_the_time_for_pairs_and_underscores_grows_with_the_length() -> None:
    """Counted is the time this process computes: some 0.1 seconds for the longest."""
    parts = [
        "tfn_", "tfn no ", "tfn_876_", "876_", "_", "uid_no_", "BSB", "BSB ", "BSB/Acc ", "BSB and ", "BSB no. / ",
        "BSB 062-000,", "BSB 062-000/12345678;", "BSB 062-000, 062-000, ", "BSB/Acc 062-000\t", "12345678, ", ", ", "\n",
    ]  # fmt: skip
    for length, seconds in ((4_000, 1.0), (65_000, 10.0)):
        for part in parts:
            for start in ("", "/?q=tfn", "BSB 062-000", "BSB 062-000, 12345"):
                text = start + part * (length // len(part)) + "z"
                began = time.process_time()
                mask_text(text)
                assert time.process_time() - began < seconds, f"{start!r} and {part!r} repeated to {length}"


def test_the_time_for_eleven_digits_that_begin_with_0_grows_with_the_length() -> None:
    """Counted is the time this process computes: about a second. Anyone can choose what is logged."""
    text = "05 876 543 454 " * 60_000
    began = time.process_time()
    mask_text(text)
    assert time.process_time() - began < 8.0


def test_no_number_in_a_line_shows_more_than_its_end_and_masking_twice_changes_nothing() -> None:
    """A number, digits of any kind on both sides, and only a space between. The only one that may stay is a TFN
    that passes for an ABN with the two digits before it, the first no 0."""
    rand = random.Random(77)  # noqa: S311 - a sample, the same each time
    for _ in range(6000):
        beside = [
            rand.choice([*FORMS, PAN, *(_digits(rand, rand.randrange(1, 9)) for _ in FORMS)]) for _ in "ab"
        ]
        size, is_one = rand.choice([(3, _tfn_ok), (4, _aadhaar_ok)])
        number = _some(rand, 3 * size, is_one)
        text = f"{beside[0]} {_grouped(number, size, rand.choice(['', ' ', '-']))} {beside[1]}"
        shown = mask_text(text)
        assert mask_text(shown) == shown, text
        if size == 3 and re.fullmatch(r"[1-9]\d", beside[0]) and _abn_ok(beside[0] + number):
            continue
        assert re.search(rf"•{{{2 * size}}}", shown), text
        assert number[:5] not in re.sub("[ -]", "", shown), text
