"""Numbers beside other digits (ISS-0077), and public numbers after their name (ISS-0078): rules 6 and 7 of the
contract (tests/canaries/test_number_spellings.py, module docstring), for many numbers where its cases have one.
The check digits are worked out here from their definitions, not by the masker: a fault in it would choose the
numbers that hide it (ISS-0080). All identifiers are synthetic."""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from urllib.parse import quote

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
        # the bank number takes the first digits of a date: 93 is still no part of an ABN, and 2026 may be one of
        # the Aadhaar number, as it is when masked again
        ("account 0012 3456 7890 1992/93 {tfn}", "account ••••••••••••1992/93 ••••••{end}"),
        ("A/c No. 0012 3456 7890 1234 56 01-2026 23456790", "A/c No. ••••••••••••••••••••-••••••••6790"),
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
        # percent-encoded in an address: only what may stand between the name and the number does
        ("/a?q=ACN%28876543001%29", "/a?q=ACN%28••••••001%29"),
        ("/a?q=ACN%2520876543202", "/a?q=ACN%2520••••••202"),
    ],
)
def test_what_only_looks_like_a_public_number_is_masked(raw: str, masked: str) -> None:
    assert mask_text(raw) == masked


def test_a_public_number_in_a_bank_fact_is_masked() -> None:
    """There any number of eight digits or more is one of the bank's (rule 2)."""
    fact = {"account_note": "ACN 876 543 001, ABN 11 900 000 017", "acn": "876543001"}
    assert mask_data(fact) == {"account_note": "ACN •••••3001, ABN •••••••0017", "acn": "••••••001"}


# -- what holds for every text ---------------------------------------------------------------------


def test_no_number_in_a_line_shows_more_than_its_end_and_masking_twice_changes_nothing() -> None:
    """A number, digits of any kind on both sides, and only a space between. The only one that may stay is a TFN
    that passes for an ABN with the two digits before it."""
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
        if size == 3 and re.fullmatch(r"\d\d", beside[0]) and _abn_ok(beside[0] + number):
            continue
        assert re.search(rf"•{{{2 * size}}}", shown), text
        assert number[:5] not in re.sub("[ -]", "", shown), text
