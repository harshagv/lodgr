"""Canaries for the details of a task: a document number that is an identity number is shown masked.

Decided by the user on 2027-01-02. They were shown, among seven points: "Identity numbers used as invoice numbers are also hidden in the details of
a task." Asked "Accept the twelve GSTR-1 rules and the seven points, with 200 registers as the limit?", they answered: "Yes, accept all". Until then
it was open whether the details may show one (ISS-0007). What is written below in more detail is Team 1's.

Sources: CLAUDE.md "Data protection" (PAN, Aadhaar, TFN and bank account numbers masked in the UI) and "Canary tests". A supplier or a shop can
number its bills in any way, and a cell can hold anything: a person without a GSTIN may be booked with the PAN in the place of the number.

Rules (Team 1, 2027-01-02)
==========================

1. **One rule for every agent.** The details of a task (``result.data`` of ``GET /api/tasks/{id}``) show no PAN, Aadhaar number, TFN or bank account
   number that stands in a file as the number of a document. It is masked as in the task's ``summary`` and ``missing`` and in a return: as
   app/masking.py finds it, whatever is beside it, and at most the last four characters of it are left.
2. **What is beside it stays**, such as ``INV/`` before it or ``/01`` behind it, and a number without one is shown as it is written. Where another
   contract says that a number is shown as the file has it, this is the exception.
3. **It is hidden where it is shown, and not where it is compared.** Nothing else of the result is another one: pairs, counts, amounts, dates,
   lines and advice are those of the same files with harmless numbers. Two documents whose numbers look alike once they are masked are two.
   An amount is no identity number, whatever its digits are: 87,65,43,229.00 stays.
4. **The line leads to the document.** Every entry and every finding has its ``lineage``, with the file and the line of it, and the file is shown as
   it was uploaded to whoever may open it.
5. **Nothing is stored unmasked**, as with ``summary`` and ``missing``: the files are encrypted at rest, so their text is not in the database either
   (tests/m2_support.py item 3).

Where details show document numbers today: the result of a match with GSTR-2B (``matched``, ``mismatches``, ``not_matched``, ``register_findings``:
tests/scenarios/in/test_itc_match_in.py), and ``register_findings`` of the draft of a GSTR-3B or a GSTR-1
(tests/scenarios/in/test_sales_registers_in.py; the GSTR-1 in test_gstr1_rows.py).

What it costs: some numbers that are none are masked too. By their check digits one of ten numbers with twelve digits could be an Aadhaar number,
and one of eleven with nine digits a TFN. No figure depends on it. That is so for the twelve digits that a GSTR-1 takes over as well (item 7 of
tests/scenarios/in/test_gstr1_draft_in.py): there the form needs the number, here the line says which one it is.

NOT COVERED: a GSTIN, which has the PAN of its holder in it, is public and is how a supplier is found; it stays. Results that were stored before
this was built: they keep what they have, and the match or the draft can be run again.
"""

from __future__ import annotations

import copy
import io
import json
import logging
import re
from collections.abc import Iterator
from typing import Any

import pytest

from tests.acceptance_support import Harness
from tests.gstr1_support import FIRM, SEPTEMBER, Filers, register, sale
from tests.m3_support import (
    GSTR2B,
    PURCHASE_REGISTER,
    Firm,
    audit_text,
    database_bytes,
    get_return,
    in_document,
    reconciled,
)

PAN, AADHAAR, TFN, BANK = "ZZZPK1234Q", "234567890124", "876543210", "001234567890"
LIKE_IT = "234567910124"  # another Aadhaar number with the same last four digits
RAW = [PAN, PAN.lower(), AADHAAR, LIKE_IT, "2345-6789-0124", "2345 6789 0124", TFN, BANK, AADHAAR[:8]]
AMOUNT = "876543229.00"  # its digits would be right for a TFN too

# Document numbers in two sets: a harmless one, and in its place what is before an identity number, that number, and what is behind it.
NUMBERS = {
    "N-01": ("", PAN, ""),
    "N-02": ("", AADHAAR, ""),
    "N-03": ("", LIKE_IT, ""),
    "N-04": ("", TFN, ""),
    "N-05": ("A/C-", BANK, ""),
    "N-06": ("PAN ", PAN, "/7"),
    "N-07": ("INV/", "2345-6789-0124", ""),
    "N-08": ("", PAN, "/RC"),
    "N-09": ("", PAN, "/01"),
    "n-09": ("", PAN.lower(), "/01"),
    "N-10": ("", "2345 6789 0124", "/8"),
    "N-11": ("", PAN, "/CN"),
    "N-12": ("INV/", AADHAAR, ""),
    "n-12": ("inv/", AADHAAR, ""),
    "N-13": ("", PAN, "/13"),
}
ORDINARY = "SS/26-27/0451"  # in both
STEEL, TOOLS, OTHER_TOOLS = "29ZZZCS1001A1ZG", "27ZZZCM2002B1ZL", "29ZZZCM2002B1ZH"  # of in-reco-2026q2


@pytest.fixture
def logged() -> Iterator[io.StringIO]:
    """All that is logged, on every level."""
    buffer, root = io.StringIO(), logging.getLogger()
    handler, level = logging.StreamHandler(buffer), root.level
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
    yield buffer
    root.removeHandler(handler)
    root.setLevel(level)


def with_identities(files: dict[str, bytes]) -> dict[str, bytes]:
    """The same files, with an identity number in each document number that is in NUMBERS."""
    changed = {}
    for name, content in files.items():
        text = content.decode()
        for harmless, parts in NUMBERS.items():
            text = text.replace(harmless, "".join(parts))
        changed[name] = text.encode()
    return changed


def leaks(**seen: Any) -> dict[str, list[str]]:
    texts = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in seen.items()}
    found = {place: [raw for raw in RAW if raw in text] for place, text in texts.items()}
    return {place: raws for place, raws in found.items() if raws}


def masked(harmless: str, shown: str) -> bool:
    """Rules 1 and 2: at most the last four characters of the identity number are left, and all that is beside it."""
    before, identity, behind = NUMBERS[harmless]
    left = re.sub(r"[^0-9A-Za-z]", "", shown[len(before) : len(shown) - len(behind)])
    return (
        shown.startswith(before)
        and shown.endswith(behind)
        and len(shown) > len(before + behind) + len(left)
        and len(left) <= 4
        and identity.endswith(left)
    )


def numbers_shown(mine: Any, plain: Any, place: str = "") -> Iterator[tuple[str, str]]:
    """Every place in ``plain``, the result with harmless numbers, where one of NUMBERS stands, with that number. ``mine`` has it masked
    there, and is the same in all else (rules 2 and 3)."""
    if isinstance(plain, dict):
        assert list(mine) == list(plain), place
        for key, value in plain.items():
            yield from numbers_shown(mine[key], value, f"{place}.{key}".lstrip("."))
    elif isinstance(plain, list):
        assert len(mine) == len(plain), place
        for one, other in zip(mine, plain, strict=True):
            yield from numbers_shown(one, other, place)
    elif plain in NUMBERS:
        assert masked(plain, mine), f"{place} shows {mine!r} for {''.join(NUMBERS[plain])!r}"
        yield place, plain
    else:
        assert mine == plain, place


def by_file(firm: Firm, value: Any) -> Any:
    """``value`` with the names of the files in place of their ids."""
    text = json.dumps(value)
    for document_id, name in firm.files.items():
        text = text.replace(document_id, name)
    return json.loads(text)


# -- The result of a match with GSTR-2B ------------------------------------------------------------


def booked(gstin: str, number: str, day: str, value: str, half: str, kind: str = "Invoice") -> str:
    return f"{gstin},ZZZ Supplier,{kind},{number},{day},29,{value},0.00,{half},{half},0.00,{value}\n"


def reported(**changes: Any) -> dict[str, Any]:
    """An invoice of the golden GSTR-2B with other cells."""
    invoice = copy.deepcopy(json.loads(in_document(GSTR2B))["data"]["docdata"]["b2b"][0]["inv"][0])
    return {**invoice, **changes}


def statement(invoices: dict[str, list[dict[str, Any]]], note: str) -> bytes:
    """A GSTR-2B with these invoices of each supplier, and the golden credit note under the number ``note``."""
    body = json.loads(in_document(GSTR2B))
    supplier = body["data"]["docdata"]["b2b"][0]
    body["data"]["docdata"]["b2b"] = [
        {**supplier, "ctin": gstin, "inv": listed} for gstin, listed in invoices.items()
    ]
    body["data"]["docdata"]["cdnr"][0]["nt"][0]["ntnum"] = note
    return json.dumps(body).encode()


HEADER = in_document(PURCHASE_REGISTER).decode().splitlines(keepends=True)[0]
PURCHASES = HEADER + "".join(
    [
        booked(STEEL, "N-01", "01-09-2026", "1000.00", "90.00"),
        booked(STEEL, "N-02", "02-09-2026", "2000.00", "180.00"),
        booked(STEEL, "N-03", "03-09-2026", "3000.00", "270.00"),
        booked(STEEL, ORDINARY, "04-09-2026", AMOUNT, "0.00"),
        booked(STEEL, "N-04", "05-09-2026", "4000.00", "360.00"),
        booked(TOOLS, "N-05", "06-09-2026", "5000.00", "450.00"),
        booked(STEEL, "N-06", "07-09-2026", "6000.00", "540.00"),
        booked(STEEL, "N-08", "08-09-2026", "8000.00", "720.00"),
        booked(STEEL, "n-09", "09-09-2026", "9000.00", "810.00"),
        booked(STEEL, "N-10", "28-08-2026", "10000.00", "900.00"),
        booked(STEEL, "N-13", "29-09-2026", "13000.00", "1170.00"),
    ]
)
STATEMENT = statement(
    {
        STEEL: [
            reported(inum="N-01", dt="01-09-2026", txval=1000, cgst=90, sgst=90),
            reported(inum="N-02", dt="02-09-2026", txval=2000, cgst=180, sgst=180),
            reported(inum="N-03", dt="03-09-2026", txval=3000, cgst=270, sgst=270),
            reported(inum=ORDINARY, dt="04-09-2026", txval=876543229, cgst=0, sgst=0),
            reported(inum="N-04", dt="05-09-2026", txval=4100, cgst=369, sgst=369),
            reported(inum="N-07", dt="07-09-2026", txval=7000, cgst=630, sgst=630),
            reported(inum="N-08", dt="08-09-2026", txval=8000, cgst=720, sgst=720, rev="Y"),
            reported(inum="N-09", dt="09-09-2026", txval=9000, cgst=810, sgst=810),
            reported(inum="N-10", dt="28-08-2026", txval=10000, cgst=900, sgst=900),
        ],
        OTHER_TOOLS: [reported(inum="N-05", dt="06-09-2026", txval=5000, cgst=450, sgst=450)],
    },
    note="N-11",
)
# The supplier reported the last of these purchases a month late.
OCTOBER = statement(
    {STEEL: [reported(inum="N-13", dt="29-09-2026", txval=13000, cgst=1170, sgst=1170)]}, note="CN/10"
).replace(b'"092026"', b'"102026"')


def test_an_identifier_as_a_document_number_in_a_match(harness: Harness, logged: io.StringIO) -> None:
    """Every place in the result of a match: matched, each of the four mismatches, set aside for a ruling, written in small letters in the
    books, booked in another month, and reported for another month (ISS-0149). The same files with harmless numbers give the same result in
    all else, the two numbers that end alike are two documents, and the amount whose digits would do for a TFN is there. In ``missing`` it is
    masked as ever, and in the same way."""
    filers = Filers(harness)
    files = {"books.csv": PURCHASES.encode(), "gstr2b.json": STATEMENT, "gstr2b for October.json": OCTOBER}
    plain_firm, firm = filers.client(files), filers.client(with_identities(files))
    plain = reconciled(harness, plain_firm, "gstr2b_itc", SEPTEMBER)
    task = reconciled(harness, firm, "gstr2b_itc", SEPTEMBER)
    data = by_file(firm, task["result"]["data"])
    assert AMOUNT in {m["gstr2b"]["taxable_value"] for m in data["matched"]}
    places = list(numbers_shown(data, by_file(plain_firm, plain["result"]["data"])))
    entries = [
        (place, number) for place, number in places if place.split(".")[0] in ("matched", "mismatches")
    ]
    assert sorted(entries) == [
        *(("matched.document_number", number) for number in ("N-01", "N-02", "N-03", "n-09")),
        *(
            ("mismatches.document_number", number)
            for number in ("N-04", "N-05", "N-06", "N-07", "N-10", "N-11", "N-13")
        ),
    ]
    assert {place for place, _ in places} == {
        "matched.document_number",
        "mismatches.document_number",
        "not_matched.document_number",
        "register_findings.documents.register",
        "register_findings.documents.gstr2b",
        "register_findings.documents.document_number",
    }, "the case is about every place that shows a number"
    (note,) = [entry for entry in data["mismatches"] if entry["document_type"] == "credit_note"]
    assert f"match.gstr2b_credit_note:{STEEL}/{note['document_number']}" in task["result"]["missing"]
    assert (task["summary"], task["outcome"]) == (plain["summary"], plain["outcome"])
    database = database_bytes(harness).decode(errors="replace")
    assert leaks(task=task, audit_log=audit_text(harness), log=logged.getvalue(), database=database) == {}


def test_an_identifier_on_registers_that_do_not_fit(harness: Harness, logged: io.StringIO) -> None:
    """Two registers that do not say the same of a document, and of which one lacks another document: the first finding names the document that
    differs, for purchases in the match and for sales in the draft of the GSTR-3B. The second one names no document; once it says what the
    registers have in common (ISS-0134), the numbers are masked there too."""
    filers = Filers(harness)
    other = PURCHASES.replace("2000.00,0.00,180.00,180.00", "2000.01,0.00,180.00,180.00")
    sales = [sale(FIRM, number, "100.00", half="9.00") for number in ("N-01", "N-02", "N-03")]
    files = {
        "books.csv": PURCHASES.encode(),
        "other books.csv": "".join(x for x in other.splitlines(keepends=True) if "N-05" not in x).encode(),
        "gstr2b.json": STATEMENT,
        "one.csv": register(*sales),
        "two.csv": register(sales[0], sale(FIRM, "N-02", "100.01", half="9.00")),
    }
    firms = filers.client(files), filers.client(with_identities(files))
    for act in (
        lambda firm: reconciled(harness, firm, "gstr2b_itc", SEPTEMBER),
        lambda firm: filers.drafted(firm, files, "GSTR-3B").task,
    ):
        plain, mine = (act(firm) for firm in firms)
        findings = [
            by_file(firm, task["result"]["data"]["register_findings"])
            for firm, task in zip(firms, (plain, mine), strict=True)
        ]
        shown = list(numbers_shown(findings[1], findings[0]))
        assert [x["finding"] for x in findings[1]] == ["document_differs", "not_on_every_register"]
        assert shown[0] == ("document_number", "N-02") and len(findings[1][0]["lineage"]) == 2
        assert leaks(task=mine) == {}
    assert leaks(log=logged.getvalue(), audit_log=audit_text(harness)) == {}


# -- The findings of a draft -----------------------------------------------------------------------


def test_an_identifier_written_differently_on_two_sales_registers(
    harness: Harness, logged: io.StringIO
) -> None:
    """A GSTR-3B from two registers that have the same two documents, one with their numbers in small letters. The finding shows how each register
    writes them, masked. Two other shops have a sale each, whose numbers look alike once they are masked: they are two, and both count. A text
    that is longer than a number can be is cut short, and no part of an identity number is left where it is cut."""
    filers = Filers(harness)
    one, two = (
        register(*(sale(FIRM, number, "100.00", half="9.00") for number in numbers))
        for numbers in (("N-09", "N-12"), ("n-09", "n-12"))
    )
    shops = [
        register(sale(FIRM, "N-02", "300.00", half="27.00")),
        register(sale(FIRM, "N-03", "400.00", half="36.00")),
    ]
    files = {"one.csv": one, "two.csv": two, "three.csv": shops[0], "four.csv": shops[1]}
    plain_firm, firm = filers.client(files), filers.client(with_identities(files))
    plain, mine = (filers.drafted(x, files, "GSTR-3B") for x in (plain_firm, firm))
    findings = [by_file(got.firm, got.task["result"]["data"]["register_findings"]) for got in (plain, mine)]
    shown = list(numbers_shown(findings[1], findings[0]))
    assert shown == [("documents.register", number) for number in ("N-09", "n-09", "N-12", "n-12")], findings
    assert (mine.task["outcome"], mine.amounts) == (plain.task["outcome"], plain.amounts)
    assert mine.amounts["3.1(a).taxable_value"] == "900.00"

    long = [sale(FIRM, f"{letter * 55}-{AADHAAR}", "100.00", half="9.00") for letter in "Ll"]
    got = filers.drafted(
        filers.client({f"{i}.csv": register(line) for i, line in enumerate(long)}), {}, "GSTR-3B"
    )
    (finding,) = [
        x
        for x in got.task["result"]["data"]["register_findings"]
        if x["finding"] == "number_written_differently"
    ]
    assert [text[:56] for text in finding["documents"][0]["register"]] == [f"{x * 55}-" for x in "Ll"]
    database = database_bytes(harness).decode(errors="replace")
    returns = [get_return(harness, x.firm.partner, x.return_id) for x in (mine, got)]
    assert (
        leaks(
            draft=mine.task,
            other_draft=got.task,
            returns=returns,
            audit_log=audit_text(harness),
            log=logged.getvalue(),
            database=database,
        )
        == {}
    )
