"""How numbers are recognised in text and in audit data (ISS-0071): what the contract promises
(tests/canaries/test_number_spellings.py, module docstring) and its cases do not show, and what holds for
every text. All identifiers are synthetic."""

from __future__ import annotations

import json
import random
import re
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import quote, unquote

import pytest

from app.identifiers import abn_is_valid
from app.masking import is_aadhaar, is_tfn, mask_data, mask_text

PAN = "ZZZPA2001Q"
AADHAAR = "2345 6789 0130"
TFN = "876 543 202"
TOKEN = "lodgr_" + "a" * 40 + "123"


def bullets(digits: str) -> str:
    """A bank number as it is shown."""
    return "•" * (len(digits) - 4) + digits[-4:]


# -- bank numbers in text: which words and signs, and from how many digits (rule 1) -----------------

FROM_6 = [
    # with a number word: any signs
    "account no ", "Account No. ", "A/c No: ", "ACNO ", "ac no ", "Acc. No. ", "acc_no=", "acct_num_", "A/c-No ", "acno",
    "account no#", "account number; ", "account nos, ", "accountNumbers|", "Account No. [", "a/c num. is ", "acct #",
    "A-c No. ", "A_c_No_", "a-c no.", "bsb number: ", "BSB No.", "bank accounts no. ", "Account No.\r\n",
    # an account word alone
    "account ", "account", "account: ", "account - ", "account=", "account_", "account\n\t", "account :- ",
    "a/c ", "a/c:", "acct_", "acct", "bsb ", "BSB", "bsb=", "clientBsb: ", "client_bsb ", "bank accounts ", "bankAccounts=",
    "bank_account ", "bankAccount=", "BANKACCOUNT ", "savings_acct:", "myAcct ",
    'account="', "account = '", '"account": "', "account':'", r"{\"account\": \"", r"\\\"account\\\": \\\"", "account:`",
    # and a count
    "account_2: ", "account_12=", "bank_account_2: ", 'bank_account_99": "', "account2:", "acct 3 = ", "account_no_2: ",
    "A/c No.2: ",
    # after "BSB" any signs: the word has no other meaning
    "bsb;", "BSB (", "BSB, ", "BSB | ", "BSB is ", "BSB * ",
    # Markdown, brackets and arrows; "no's" with either apostrophe
    "**Account No.:** ", "**A/c No.** | ", "| **Account number** | ", "**Account:** ", "**Account** ", "*Account:* ",
    "**Account 2:** ", "**Account**: ", "Account **", "**Acc:** ", "[account_number] => ", "[account] => ", "['account'] = ",
    "[account_2] => ", "'account' => '", "account=>", "a/c no's ", "A/c No’s. ", "account nos. ",
    # a short word alone
    "acc: ", "ac: ", "acc=", "ac = ", 'acc="', "acc:- ", "acc_2: ", "SB ac:",
]  # fmt: skip
FROM_8 = [
    *(f"account{sign}" for sign in (";", ".", "[", "(", ">", '"', "'", "`", ",", "|", " (", ". ", ' "', " is ", "; is ")),
    *(f"{word}{sign}" for word in ("acc", "ac") for sign in (" ", ";", ".", "[", "(", ">", '"', "'", ",", "|", "_", "-")),
    "a/c, ", "account * ", "* account * ", "[account] ", "account] ", "*acc* ", "[acc] ", "account > ", "acct (", "bank accounts, ", "<account>", 'account","', "Account – (", "account “",
]  # fmt: skip
NEVER = [
    "", "accounts ", "accounts: ", "accountant ", "account_code: ", "AccountID ", "account id=", "accounting: ", "account_ref_",
    "account not ", "account now", "account is not ", "account isn't ", "account 100: ", "account_0: ", "account of ",
    "account/", "acc", "ac", "Mac ", "HVAC ", "ABSB", "tacc: ", "a-c ", "A_c: ", "a c no", "vacc no ", "4ac no ", "accno1x",
    "* ", "5 * ", "**", "] ", "[1] ", "=> ", "no's ", "account's ", "IFSC ZZZZ0001234 ", "account\0", "account\1", "account %", "account + ", "card no ",
]  # fmt: skip


@pytest.mark.parametrize("before", FROM_6)
def test_from_6_digits_where_the_words_are_clear(before: str) -> None:
    for digits in ("123456", "1234567", "001234567801", "12345678901234567890"):
        assert mask_text(before + digits + " end") == before + bullets(digits) + " end"
    assert mask_text(before + "123-456") == before + "••3456"
    for few in ("12345", "12 345", "123-45", "404", "4010 "):
        assert mask_text(before + few) == before + few


@pytest.mark.parametrize("before", FROM_8)
def test_from_8_digits_where_the_words_may_mean_something_else(before: str) -> None:
    for digits in ("12345678", "001234567801"):
        assert mask_text(before + digits + " end") == before + bullets(digits) + " end"
    assert mask_text(before + "1234 5678") == before + "••••5678"
    for few in ("1234567", "123 4567", "404100"):
        assert mask_text(before + few) == before + few


@pytest.mark.parametrize("before", NEVER)
def test_not_after_other_words(before: str) -> None:
    assert mask_text(before + "001234567801 end") == before + "001234567801 end"


@pytest.mark.parametrize(
    "before", ["account ", "account: ", "A/c No. ", "BSB-", "acc=", "account, ", "account (", "ac "]
)
@pytest.mark.parametrize(
    "readable",
    [
        *("2026-09-01", "01-09-2026", "1-9-2026", "31-12-1999", "2026–09–01", "2026-09-01 10:30:15", "2026-09-01T10:30"),
        *("2026-07-01-2026-09-30", "01-04-2026 - 31-03-2027", "2026-09-01 to 2026-09-30", "2026-07-01/2026-09-30"),
        *("2026-09", "2026-27", "2026-2027", "2026–27", "1999-00", "1999-2000", "2026-09.pdf", "2026-27_v2"),
        *("120000.50", "1200000000.00", "-120000.50", "120000.50.", "120000.50/-", "120000.50, 7", "1,20,000.50"),
        *("12345678-1234-4abc-8abc-123456789abc", "12345678-1234-1234-1234-123456789012", "1234567890abcdef" * 2),
        *("1234567890ABCDEF" * 2, "1234567890abcdef" * 4),
    ],
)  # fmt: skip
def test_dates_amounts_and_ids_are_no_bank_numbers(before: str, readable: str) -> None:
    assert mask_text(before + readable) == before + readable


@pytest.mark.parametrize(
    ("number", "masked"),
    [
        # like one of them, but not one
        ("2026-28", "••2628"),
        ("2026-13-01", "••••1301"),
        ("2026-2028", "••••2028"),
        ("2026-0027", "••••0027"),
        ("32-01-2026", "••••2026"),
        ("1826-27", "••2627"),
        ("0012-2026-09", "••••••2609"),
        ("2026-09-012", "•••••9012"),
        ("120000.5", "••0000.5"),
        ("120000.505", "••0000.505"),
        ("120000.50.12", "••0000.50.12"),
        ("20260901", "••••0901"),
        ("12345678901234567890123456789012", bullets("12345678901234567890123456789012")),
        ("1234567890abcdef", "••••••7890abcdef"),
        ("1234567890abcdef" * 2 + "0", "••••••7890abcdef1234567890abcdef0"),
        # one of them behind the number. No digit is shown that could be read together with it.
        ("001234567801 2026-09-01", "•••••••••••• 2026-09-01"),
        ("001234567801 120000.50", "•••••••••••• 120000.50"),
        ("001234567801, 2026-09-01", "••••••••7801, 2026-09-01"),
        ("001234567801 for 2026-27", "••••••••7801 for 2026-27"),
        ("4010 2026-09-01 120000.50", "4010 2026-09-01 120000.50"),
    ],
)
def test_what_only_looks_like_a_date_amount_or_id_is_masked(number: str, masked: str) -> None:
    assert mask_text(f"account no. {number}") == f"account no. {masked}"


def test_an_abn_directly_after_an_account_word_is_masked() -> None:
    """One in 89 account numbers with eleven digits, as Indian banks have them, passes for an ABN."""
    assert mask_text("account 11900000017, ABN 11900000017") == "account •••••••0017, ABN 11900000017"


# -- spaces, dashes, and ways to write them (rule 3) ------------------------------------------------

SPACES = [chr(c) for c in range(0x10000) if unicodedata.category(chr(c)) == "Zs"]
DASHES = [chr(c) for c in range(0x10000) if unicodedata.category(chr(c)) == "Pd"] + ["\u2212", "\u00ad"]


def _twice_quoted(text: str) -> str:
    return quote(quote(text, safe=""), safe="")


def _escaped(text: str) -> str:
    return ascii(text)[1:-1]


def _escaped_twice(text: str) -> str:
    return ascii(ascii(text)[1:-1])[1:-1]


def _as_bytes(text: str) -> str:
    return repr(text.encode())[2:-1]


WRITTEN: list[Callable[[str], str]] = [
    str,
    quote,
    lambda s: quote(s).lower(),
    _twice_quoted,
    _escaped,
    _escaped_twice,
    _as_bytes,
    lambda s: json.dumps(s)[1:-1],
    lambda s: quote(_escaped(s)),
]


@pytest.mark.parametrize("sign", [*SPACES, *DASHES, "  ", "\u00a0 "], ids=ascii)
def test_every_space_and_dash_counts_however_it_is_written(sign: str) -> None:
    """What stands around the number comes back as it was: no position is lost to an encoding."""
    assert len(SPACES) == 17 and len(DASHES) == 27
    for written in WRITTEN:
        s = written(sign)
        for number, masked in ((TFN, "••••••202"), (AADHAAR, "••••••••0130")):
            for before, after in (
                ("/a?q=%C3%A9%zz:", "&r=%ff%A0"),
                (r"\\ \xe9 ' ", r"\n\u2028\q"),
                ("é–", "–é"),
            ):
                assert mask_text(before + number.replace(" ", s) + after) == before + masked + after
        account = f"/a?q=A%2Fc{s}No.{s}"
        assert mask_text(f"{account}{s.join(('0012', '3456', '7801'))}&p=2") == f"{account}••••••••7801&p=2"
        abn = s.join(("20", "004", "085", "004"))  # its last nine digits would pass for a TFN
        assert mask_text(f"/a?abn={abn}&p=2") == f"/a?abn={abn}&p=2"


@pytest.mark.parametrize("sign", ["\t", "\n", "   ", ",", ".", "/", " - ", "\u200b", r"\n", "%0A", "+"])
def test_other_signs_do_not_group_a_tfn(sign: str) -> None:
    assert mask_text(TFN.replace(" ", sign)) == TFN.replace(" ", sign)


@pytest.mark.parametrize(
    "bad",
    ["%C2", "%A0", "%E2%80", "%E2%28%A1", "%C0%80", "%ED%A0%80", "%F0%9F%98%80", "%ff%fe", "%", "%2", r"\xc2", r"\xe2\x80", r"\u20"],
)  # fmt: skip
def test_bytes_that_are_no_text_shift_nothing(bad: str) -> None:
    for before, after in ((bad, bad), (bad * 3 + " ", " " + bad * 2), ("/?" + bad + "&q=", "&" + bad)):
        text = f"{before}|{PAN}|A/c No. 001234567801|{after}"
        assert mask_text(text) == f"{before}|••••••001Q|A/c No. ••••••••7801|{after}"


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        (r"{'note': 'A/c No.\r\n001234567801'}", r"{'note': 'A/c No.\r\n••••••••7801'}"),
        (r"'Account Number\t123456\r'", r"'Account Number\t••3456\r'"),
        (
            r'{"note": "{\"account_no\": \"001234567801\"}"}',
            r'{"note": "{\"account_no\": \"••••••••7801\"}"}',
        ),
        (r'{"A\/c No": "001234567801"}', r'{"A\/c No": "••••••••7801"}'),
        # Python and JSON never escape a letter or a digit, so one is not read as part of what follows
        (rf"\x41{PAN} \u0031{TFN}", r"\x41••••••001Q \u0031••••••202"),
        (r"C:\accounts\new\001234567801.pdf", r"C:\accounts\new\001234567801.pdf"),
        (f"{TOKEN}—expired, {TOKEN}\u00ad{TFN}", "lodgr_[token]—expired, lodgr_[token]\u00ad••••••202"),
        (
            f"{PAN}{TOKEN} {TFN}{TOKEN} {AADHAAR}{TOKEN}",
            "••••••001Qlodgr_[token] ••••••202lodgr_[token] ••••••••0130lodgr_[token]",
        ),
        ("“account_no”: “001234567801”", "“account_no”: “••••••••7801”"),
    ],
)
def test_quoted_data(raw: str, masked: str) -> None:
    assert mask_text(raw) == masked


# -- joined to the word that names it (rule 4) ------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        (f"PAN{PAN} pan{PAN.lower()}", "PAN••••••001Q pan••••••001q"),
        (
            f"Form16{PAN}, form_16{PAN}, Form-16A{PAN}",
            "Form16••••••001Q, form_16••••••001Q, Form-16A••••••001Q",
        ),
        (f"Form\u00a016{PAN}2026-27.pdf", "Form\u00a016••••••001Q2026-27.pdf"),
        (f"form16a{PAN} Aadhar234567890130", "form16a••••••001Q Aadhar••••••••0130"),
        ("UID234567890130 uid2345-6789-0130", "UID••••••••0130 uid••••••••0130"),
        ("clientTfn876543202 AADHAAR234567890130.", "clientTfn••••••202 AADHAAR••••••••0130."),
    ],
)
def test_joined_to_its_name(raw: str, masked: str) -> None:
    assert mask_text(raw) == masked


@pytest.mark.parametrize(
    "raw",
    [
        *(f"INV{PAN}", f"{PAN}1999", f"{PAN}2", f"form26{PAN}", "uuid234567890130", "liquid234567890130"),
        *("INV876543202", "TFN8765432021", "aadhaar876543202x", "form16876543202", "pan876543202"),
    ],
)
def test_joined_to_anything_else(raw: str) -> None:
    assert mask_text(raw) == raw


# -- audit data (rule 2) ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fact", "audited"),
    [
        # 6 digits where the name ends with the word, for text and for numbers
        *(({name: 123456}, {name: "••3456"}) for name in ("acct", "bsb", "ac_no", "a_c_no", "account", "acc", "accNo")),
        *(({name: "123456"}, {name: "••3456"}) for name in ("a_c_no", "bank_account_2", "bank_accounts", "A/c No.")),
        ({"bank_account_2": 1234567}, {"bank_account_2": "•••4567"}),
        ({"account_no": "# 123456 (savings)"}, {"account_no": "# ••3456 (savings)"}),
        ({"account_no": "Savings 123456"}, {"account_no": "Savings 123456"}),
        # 8 digits wherever the word and the number stand
        ({"account_code": "4010000"}, {"account_code": "4010000"}),
        ({f"{TOKEN}–acct": "123456"}, {"lodgr_[token]–acct": "••3456"}),
        ({"account_code": "40100000"}, {"account_code": "••••0000"}),
        ({"account_code": 40100000}, {"account_code": "••••0000"}),
        ({"ac_of_firm": "ZZZ Bank 0012-3456 and 99887766"}, {"ac_of_firm": "ZZZ Bank ••••3456 and ••••7766"}),
        ({"account_note": "INV876543202 of 2026-09-01, 120000.50"}, {"account_note": "INV876543202 of 2026-09-01, 120000.50"}),
        ({"account_id": "12345678-1234-4abc-8abc-123456789abc"}, {"account_id": "12345678-1234-4abc-8abc-123456789abc"}),
        # lists, nested dicts: what is said around a value holds inside
        ({"bank_accounts": [123456, "123457", [12345678], None]}, {"bank_accounts": ["••3456", "••3457", ["••••5678"], None]}),
        ({"bank_account": {"number": 12345678, "code": 404100}}, {"bank_account": {"number": "••••5678", "code": 404100}}),
        ({"clients": [{"acct": 123456}, {"units": 123456789}]}, {"clients": [{"acct": "••3456"}, {"units": 123456789}]}),
        ({"accounts": ({"tfn": 876543202},)}, {"accounts": [{"tfn": "••••••202"}]}),
        # numbers: whole floats are what a spreadsheet makes of an account number, others are amounts
        ({"bank_account": 1234567801.0}, {"bank_account": "••••••7801"}),
        ({"bank_account": -1234567801}, {"bank_account": "-••••••7801"}),
        ({"account_balance": 12000000.25}, {"account_balance": 12000000.25}),
        ({"bank_account": 10**30 + 7801}, {"bank_account": "•" * 27 + "7801"}),
        # a number that is not what its name says, or whose name says something else
        ({"tfn": [876543203, 234567890130]}, {"tfn": [876543203, 234567890130]}),
        ({"uid": 876543202, "aadhaar": 234567890131}, {"uid": 876543202, "aadhaar": 234567890131}),
        ({"liquid_assets": 234567890130}, {"liquid_assets": 234567890130}),
        ({"guideline_value": 234567890130}, {"guideline_value": 234567890130}),
        ({"client_uid": 234567890130, "taxFileNo": 876543202}, {"client_uid": "••••••••0130", "taxFileNo": "••••••202"}),
        *(({name: 12345678}, {name: 12345678}) for name in ("accounts_payable", "accountant_id", "accounting_fee")),
        *(({name: 12345678}, {name: 12345678}) for name in ("unaccounted", "ACCOUNTS", "accruals", "ACTUAL", "vacancy")),
    ],
)  # fmt: skip
def test_the_name_of_a_fact_counts(fact: dict[str, Any], audited: dict[str, Any]) -> None:
    assert repr(mask_data(fact)) == repr(audited)
    assert repr(mask_data(audited)) == repr(audited)


def test_values_of_every_type_and_names_that_are_no_text() -> None:
    odd = [True, False, None, 0, -1, 1.5, float("inf"), 10**5000, "", (), {}]
    names = ("bank_account", "tfn", "uid", "x")
    for name in names:
        masked = mask_data({name: odd})[name]
        assert masked == [*odd[:-2], [], {}]
        assert [type(v) for v in masked[:-2]] == [type(v) for v in odd[:-2]]
    mixed = {1: "a", None: "b", 2.5: "c", (1, 2): "e", 876543202: "f", "account": 5}
    assert mask_data(mixed) == {1: "a", None: "b", 2.5: "c", (1, 2): "e", "••••••202": "f", "account": 5}
    entry = {"account": ["123456", {"no": 1}]}
    mask_data(entry)
    assert entry == {"account": ["123456", {"no": 1}]}  # what is stored elsewhere stays as it was entered


def test_names_that_become_the_same_stay_apart() -> None:
    """In the order they were entered, never by anything the number says, and never as a name really entered."""
    pans = ["zzzpn3013q", "zzzpp3013q", "zzzpc3013q"]
    entered = {pans[0]: 1, "••••••013q (2)": 2, pans[1]: 3, pans[2]: 4, "x": 5}
    masked = mask_data(entered)
    assert masked == {"••••••013q": 1, "••••••013q (2)": 2, "••••••013q (3)": 3, "••••••013q (4)": 4, "x": 5}
    assert list(masked.values()) == [1, 2, 3, 4, 5]
    assert mask_data(entered) == masked and mask_data(masked) == masked
    assert mask_data({"••••••013q": 1, pans[0]: 2}) == {"••••••013q": 1, "••••••013q (2)": 2}
    assert mask_data({pans[0]: 2, "••••••013q": 1}) == {"••••••013q (2)": 2, "••••••013q": 1}


ID, SHA = "876543229c04e6c9d3f1a2b3c4d5e6f0", "0d2c876543202abc" * 4
# Every entry the product writes today, with the names it uses (audit.append in app/), a client's profile aside.
ENTRIES: list[dict[str, Any]] = [
    {"task_type": "document.received", "agent": "intake", "parent_id": ID},
    {"agent": "intake", "attempt": 1},
    {"outcome": "ok", "summary": "14 of 15 lines matched", "missing": ["bank statement for 2026-09"]},
    {"attempt": 3, "error": "ValueError: line 12345678 has no date"},
    {"demo": True},
    {"count": 12345678},
    {"client_id": ID, "source": "upload", "content_type": "application/pdf", "size": 876543202, "sha256": SHA},
    {"client_id": ID, "reason": "uploaded twice"},
    {"client_id": ID, "doc_type": "bank_statement", "task_id": ID},
    {"role": "partner", "membership_body": "ICAI", "membership_number": "99000123", "client_id": None},
    {"from": "manager", "to": "partner", "membership_body": "CPA", "membership_number": "990001", "client_id": ID},
    {"user_id": ID, "label": "laptop"},
    {"client_id": ID, "form": "GSTR-3B", "period": "2026-09", "version": SHA, "outcome": "unknown", "missing": []},
    {"created": True, "new_version": False, "task_id": None},
    {"from_version": SHA, "version": SHA, "fields": ["3.1(a).igst", "G1"], "new_version": True, "cleared": ["G1"]},
    {"version": SHA, "dry_run_id": ID, "export_sha256": SHA},
    {"approval_id": ID, "version": SHA, "acknowledged_flags": ["3.1(a).igst"], "role": "partner"},
    {"reopening_id": ID, "from_state": "approved", "version": SHA, "invalidated_approvals": [ID]},
    {"export_id": ID, "approval_id": ID, "dry_run_id": ID, "format": "json", "sha256": SHA, "export_sha256": SHA},
]  # fmt: skip


def test_other_audit_entries_are_recorded_as_they_are() -> None:
    assert is_tfn("876543202")  # the size of a file is not masked for it
    assert repr(mask_data(ENTRIES)) == repr(ENTRIES)
    # None of these names says anything about its value, whatever that is.
    names = {name for entry in ENTRIES for name in entry} | {"profile"}
    numbers: dict[str, Any] = {name: [12345678, 876543202, 234567890130] for name in names}
    assert mask_data(numbers) == numbers


# -- what holds for every text ----------------------------------------------------------------------


def _valid(rand: random.Random, size: int, is_one: Callable[[str], bool]) -> str:
    while not is_one(digits := "".join(rand.choices("0123456789", k=size))):
        pass
    return digits


def _number(rand: random.Random) -> str:
    sign = rand.choice(["", " ", "-", "  ", "\u00a0", "\u2011", "\u2013", "\u202f\u202f"])
    size, digits = rand.choice(
        [
            (3, _valid(rand, 9, is_tfn)),
            (4, _valid(rand, 12, is_aadhaar)),
            (4, "".join(rand.choices("0123456789", k=rand.randrange(5, 17)))),
        ]
    )
    return sign.join(digits[i : i + size] for i in range(0, len(digits), size))


WORDS = [
    "account",
    "Account No.",
    "a/c",
    "acct",
    "acc",
    "bank_account_2",
    "bsb",
    "A_c_No",
    "PAN",
    "Form16",
    "TFN",
    "UID",
]
OTHERS = [
    PAN,
    PAN.lower(),
    TOKEN,
    "2026-09-01",
    "2026–27",
    "2026-2027",
    "120000.50",
    ID,
    "20 004 085 004",
    "••••••",
    "é",
    "x",
]
SIGNS = [" ", "  ", ":", "=", "-", "_", ".", ",", "(", '"', "\n", "\t", "“", "\u00a0", "–", "", ""]
ENCODINGS = ["%", "%20", "%2520", "%C2%A0", "%25C2%25A0", "%E2%80", "%ff", "%zz", r"\n", r"\xa0", r"\u202f", r"\x41", "\\", "/", "?", "+", "\0", "\1"]  # fmt: skip


def _text(rand: random.Random, signs: list[str]) -> str:
    pieces = rand.choices(
        [_number(rand), _number(rand), *rand.choices(WORDS, k=4), *rand.choices(OTHERS, k=4)],
        k=rand.randrange(1, 8),
    )
    return "".join(piece + rand.choice(signs) for piece in pieces)


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        # An address goes on over the spaces of a number, or "%20" would be a "%" and the number 20.
        ("/7 1%2026 2345 6790", "/7 1%2026 2345 6790"),
        ("/ 1%2026 2345 6790", "/ 1%••••••••6790"),
        (f"/100 007%20{TFN}", "/100 007%20••••••202"),
        (f"/100 006%20{TFN}", "/••••••••••••202"),  # 100 006 876 is a TFN too (ISS-0077)
        # But not over any space, and not over one that follows a token, whose digits are gone then.
        ("/ 9%2020 004 085 004", "/ 9%2020 ••••••004"),
        (f"/{TOKEN}100 006%2020 004 085 004", "/lodgr_[token] 006%2020 ••••••004"),
    ],
)
def test_where_an_address_ends(raw: str, masked: str) -> None:
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


def test_masking_twice_changes_nothing_more() -> None:
    rand = random.Random(71)  # noqa: S311 - a sample, the same each time
    names = ["account", "bank_account", "account_code", "tfn", "uid", "note", "ac_no"]
    for _ in range(4000):
        once = mask_text(text := _text(rand, SIGNS + ENCODINGS))
        assert mask_text(once) == once, text
        digits = int("".join(rand.choices("123456789", k=rand.randrange(4, 14))))
        fact = {
            rand.choice(names): text,
            _text(rand, SIGNS): [digits, _text(rand, SIGNS)],
            rand.choice(names) + "_x": digits,
        }
        masked = mask_data(fact)
        assert mask_data(masked) == masked, fact


@pytest.mark.parametrize("gap", ["  ", "\u00a0\u00a0", "%20%20"])
def test_a_number_two_spaces_after_other_digits_is_masked_whole(gap: str) -> None:
    """Two spaces may stand inside a number, but then it does not begin in another one written with one."""
    assert is_tfn("048" + "876543") and abn_is_valid("11900000017")
    assert mask_text(f"/a?q=048{gap}{TFN}") == f"/a?q=048{gap}••••••202"
    assert mask_text(f"/a?q=11{gap}900 000 017") == f"/a?q=11{gap}••••••017"
    rand = random.Random(75)  # noqa: S311 - a sample, the same each time
    for _ in range(2000):
        tfn, aadhaar = _valid(rand, 9, is_tfn), _valid(rand, 12, is_aadhaar)
        before = "".join(rand.choices("0123456789", k=rand.randrange(1, 9))) + gap
        assert mask_text(f"{before}{tfn[:3]} {tfn[3:6]} {tfn[6:]}") == f"{before}••••••{tfn[6:]}"
        assert (
            mask_text(f"{before}{aadhaar[:4]}-{aadhaar[4:8]}-{aadhaar[8:]}")
            == f"{before}••••••••{aadhaar[8:]}"
        )


def test_masked_numbers_side_by_side_stay_masked() -> None:
    """What a mask leaves of a number must not make up another one with what follows it."""
    rand = random.Random(72)  # noqa: S311 - a sample, the same each time
    for _ in range(4000):
        numbers = [_number(rand) for _ in range(3)]
        text = rand.choice(["account ", "A/c No. ", "", "acc, "]) + rand.choice(
            [" ", "  ", "-", "\u00a0"]
        ).join(numbers)
        once = mask_text(text)
        assert mask_text(once) == once, text
        for name in ("account", "account_code"):
            fact = {name: text}
            assert mask_data(mask_data(fact)) == mask_data(fact), text


def test_the_text_around_a_number_stays_also_where_it_is_encoded() -> None:
    """The mask of a percent-encoded text is that of the text itself: nothing is shifted, lost or encoded again."""
    rand = random.Random(73)  # noqa: S311 - a sample, the same each time
    masks = re.compile("•+[0-9]*")
    for _ in range(3000):
        before, after = (
            "".join(rand.choices("é–\u00a0 xyz,;:()\n\u202f“ß漢", k=rand.randrange(6))) for _ in range(2)
        )
        number = _valid(rand, 9, is_tfn)
        sign = rand.choice(["", " ", "\u00a0", "–", "\u202f"])
        text = f"{before}:{sign.join((number[:3], number[3:6], number[6:]))};{after}"
        assert mask_text(text) == f"{before}:••••••{number[6:]};{after}"
        for encode in (quote, _twice_quoted):
            start, end = encode(before + ":"), encode(";" + after)
            masked = mask_text(f"/a?q={encode(text)}")
            assert masked == f"/a?q={start}••••••{number[6:]}{end}"
        assert len(masks.findall(unquote(masked))) == 1


def test_ids_and_hashes_stay_readable_beside_every_word() -> None:
    """Their letters may read "acc", "ac" and "a_c", and their digits may pass for an identifier."""
    rand = random.Random(74)  # noqa: S311 - a sample, the same each time

    def some(signs: str, size: int) -> str:
        return "".join(rand.choices(signs, k=size))

    def ids() -> Iterator[str]:
        yield some("0123456789abcdef", 32)
        yield (
            some("abcdef", 3)
            + "f"
            + some("abcdef", 1)
            + some("0123456789", 4)
            + "a2026"
            + some("0123456789abcdef", 18)
        )
        yield some("0123456789", 8) + _valid(rand, 12, is_aadhaar) + some("0123456789abcdef", 11) + "a"
        yield (
            some("0123456789", 4)
            + "acc"
            + some("0123456789", 8)
            + "a"
            + some("0123456789", 4)
            + _valid(rand, 12, is_aadhaar)
        )

    for _ in range(2000):
        for plain in ids():
            for shown in (plain, plain.upper(), plain + plain[::-1], str(uuid.UUID(plain))):
                text = f"task {shown} of /x/{shown}?account={shown}&account_id={shown} doc_{shown}_v2, uid {shown}: a/c {shown}"
                assert mask_text(text) == text
                facts = {"account": shown, "account_ids": [shown], "uid": shown}
                assert mask_data(facts) == facts


def test_the_time_grows_with_the_length_of_a_text_and_not_faster() -> None:
    """Texts that are bad for these patterns in particular. The short ones come first, so that a pattern that is
    far too slow fails here instead of running for hours. Counted is the time this process computes: some 0.1
    seconds for the longest."""
    words = [
        "account",
        "bank ",
        "bank_",
        "account ",
        "a-c ",
        "accno ",
        "account is ",
        "acc,123456 ",
        "a/c no.",
    ]
    words += ["account_1", "account:'", "PAN", "form 16", "uid", "tfn"]
    signs = [" ", "\n", "-", "- ", "_", ".", "#", '"', "`", "\u00a0", "\u2013"]
    numbers = [
        "1",
        "1 ",
        "1-",
        "12  ",
        "876 543 203  ",
        "876\u2011543\u2011202 ",
        "2345 6789 0130 ",
        "123456.",
    ]
    numbers += ["20", "2026-", "2026-09-01-", "12-09-2026", "a1", "abcdef12-", "0a" * 16 + "-"]
    encoded = [
        "\\",
        "\\\\n",
        r"\x",
        r"\xe2\x80",
        r"\u",
        r"\u202f",
        "\\'",
        "%C2",
        "%E2%80",
        "%25",
        "%25E2%2580",
    ]
    encoded += ["%25E2%25", "%2525252525C2%25"]
    bad = [*words, *signs, *numbers, *encoded]
    for length, seconds in ((4_000, 1.0), (65_000, 10.0)):
        for part in bad:
            for start in ("", "/?q=account", "bank"):
                text = start + part * (length // len(part)) + "z"
                began = time.process_time()
                mask_text(text)
                assert time.process_time() - began < seconds, f"{start!r} and {part!r} repeated to {length}"


def test_the_time_grows_with_the_size_of_a_profile_and_not_faster() -> None:
    for size, seconds in ((2_000, 1.0), (40_000, 20.0)):
        same = {f"account {i:08}7801": i for i in range(size)}  # names that all become the same
        long = {"account " * size: [1] * size, "uid" * size: {str(i): 1 for i in range(size)}}
        began = time.process_time()
        assert len(mask_data(same)) == size
        mask_data(long)
        assert time.process_time() - began < seconds
