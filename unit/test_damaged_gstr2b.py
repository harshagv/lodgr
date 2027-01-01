"""A GSTR-2B with half of a character in a document's number, or with a number that no sum can count (ISS-0127). It cannot
be read, so the match and the GSTR-3B draft are unknown and name it. A file with a NUL in a number is read.

What happens to half of a character that comes from anywhere else is in test_queue_state.py.
"""

from __future__ import annotations

from typing import Any

import pytest
from test_gstr3b import SALES, amounts, draft
from test_reconcile_gstr2b_itc import (
    A,
    b2b,
    booked,
    cdnr,
    inv,
    itc,
    note,
    register_csv,
    run,
    statement,
    stored,
)

from app.config import Settings
from app.reconcile.gstr2b_documents import SECTIONS, Section

HALF = rb'"SECRET\ud83d"'  # as the file has it: half of an emoji


def files(reported: bytes, register: bytes = register_csv(booked("I1"))) -> list[Any]:
    books = [stored("s", "sales_register", SALES), stored("r", "purchase_register", register)]
    return [*books, stored("g", "gstr2b", reported)]


def numbered(section: Section, number: bytes, **more: Any) -> bytes:
    """A GSTR-2B with I1 and one document of ``section``, whose number is written as ``number``."""
    document = inv("I1") | {"typ": "C", section.number: "@"} | more
    entry = document if section.documents is None else {"ctin": A, section.documents: [document]}
    sections = {"b2b": b2b(inv("I1")), section.name: [entry]}
    return statement(**sections).replace(b'"@"', number)


def assert_it_is_named(settings: Settings, reported: bytes, why: str) -> None:
    """By the match and by the draft, which has its other figures. What is wrong is said, and not quoted."""
    result = run(settings, files(reported))
    assert (result.outcome, result.missing, result.data) == ("unknown", ["document:g"], {})
    assert why in result.summary and "SECRET" not in result.summary
    made, figures = draft(settings, files(reported))
    assert made.missing == ("document:g",)
    assert amounts(figures, "4(A)(5)") == [None] * 4 and None not in amounts(figures, "3.1(a)")


@pytest.mark.parametrize("more", [{}, {"typ": "D"}, {"rev": "Y"}], ids=["", "debit note", "reverse charge"])
@pytest.mark.parametrize("section", SECTIONS, ids=[section.name for section in SECTIONS])
def test_half_of_a_character_in_any_documents_number_makes_the_file_unreadable(
    settings: Settings, section: Section, more: dict[str, str]
) -> None:
    place = "/".join(["", section.name, "0", *([section.documents, "0"] if section.documents else [])])
    why = f"/data/docdata{place}/{section.number}: the text holds half of a character"
    assert_it_is_named(settings, numbered(section, HALF, **more), why)


@pytest.mark.parametrize("key", ["txval", "cess", "val"])  # nobody reads the last one
@pytest.mark.parametrize(
    "number",
    [
        b"1e1000000000000000000",
        b"-1e1000000000000000000",
        b"0e1000000000000000000",
        b"1e-2000000000000000000",
    ],
)
def test_a_number_that_no_decimal_can_be_makes_the_file_unreadable(
    settings: Settings, number: bytes, key: str
) -> None:
    reported = statement(b2b=b2b(inv("I1", **{key: "@"}))).replace(b'"@"', number)
    assert_it_is_named(settings, reported, "a number in the file has an exponent that cannot be read")


def test_a_nul_in_a_number_changes_no_figure(settings: Settings) -> None:
    """In the file or in the register: an answer can carry it, and nothing fails by it. Whether such a file should be refused
    all the same is for the user to say, as its figures would be gone."""
    reported = statement(
        b2b=b2b(inv("I1"), inv("IN\x002"), inv("IN\x006")),
        cdnr=cdnr(note("CN\x007")),
        b2ba=b2b(inv("IN\x003")),
        cdnra=cdnr(note("IN\x004")),
    )
    register = register_csv(
        booked("I1"), booked("IN\x005"), booked("IN\x006"), booked("CN\x007", "Credit Note")
    )
    with_nul = run(settings, files(reported, register))
    without = run(settings, files(reported.replace(rb"\u0000", b"-"), register.replace(b"\0", b"-")))
    assert [m["document_number"] for m in with_nul.data["mismatches"]] == ["IN\x005", "IN\x002"]
    assert [n["document_number"] for n in with_nul.data["not_matched"]] == ["IN\x003", "IN\x004"]
    assert (with_nul.missing, with_nul.summary) == (without.missing, without.summary)
    assert itc(with_nul) == itc(without) == ("360.00", "360.00", "180.00", "180.00")


def test_a_credit_note_is_named_without_the_nul_in_its_number(settings: Settings) -> None:
    """``missing`` gets into the audit log for good, and PostgreSQL refuses every query by hand that meets a NUL there."""
    reported = statement(b2b=b2b(inv("I1")), cdnr=cdnr(note("CN\x007")))
    named = (f"match.gstr2b_credit_note:{A}/CN\ufffd7",)
    assert tuple(run(settings, files(reported)).missing) == named
    assert draft(settings, files(reported))[0].missing == named
