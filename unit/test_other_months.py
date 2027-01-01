"""A document that the books have in the period and GSTR-2B has for another month (ISS-0149): app/reconcile/other_months.py, and the
finding and the note ``reported_in_another_month``.

The contract is rules 7 to 12 of tests/scenarios/in/test_late_invoice_in.py, and the numbers below are its rules. Here: which line
of rule 10 fits where several could, and its whole text; what counts as on both sides; what is cited; runs over more than a month;
and that the GSTR-2Bs of other months change nothing but what is said. The other direction is in test_late_invoice.py.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from random import Random
from typing import Any

import pytest
from test_gstr3b import SALES, amounts, codes, draft, locators
from test_late_invoice import CODE as BOOKED
from test_late_invoice import advice, eligible, row
from test_reconcile_gstr2b_itc import (
    A,
    B,
    Docs,
    b2b,
    booked,
    cdnr,
    inv,
    line,
    note,
    refs,
    register_csv,
    run,
    statement,
    stored,
)

from app.config import Settings
from app.reconcile.gstr2b_documents import MONEY_LIMIT, gstr2b_documents, read_gstr2b
from app.reconcile.gstr2b_itc import (
    AMOUNTS_FIRST,
    BOOKED_TWICE_FIX,
    CLAIM,
    DATE_AND_AMOUNTS_FIRST,
    DATE_FIRST,
    DATES_FIRST,
    LINES_LEFT_FIX,
    ONLY_BOOKED_FIX,
    REPORTED_TWICE_FIX,
    SEVERAL_LINES,
    SUGGESTED_FIX,
    WHY_NOT,
)
from app.reconcile.shared import CENT, money
from app.returns.gstr3b import MATCH_NOTES

CODE = "reported_in_another_month"
BOOKING_DAY, IN_AUGUST, IN_JULY, LAST_YEAR = "03-09-2026", "28-08-2026", "28-07-2026", "03-09-2025"
AUGUST, SEPTEMBER = ("2026-08-01", "2026-08-31"), ("2026-09-01", "2026-09-30")
ASK = SUGGESTED_FIX["missing_in_gstr2b"]
OTHER_AMOUNTS = {"txval": 900}
Reported = dict[str, list[dict[str, Any]]]


def l1(day: str = IN_AUGUST, **kw: Any) -> dict[str, Any]:
    """L1 as a GSTR-2B has it: 1,000.00 with 90.00 CGST and 90.00 SGST, like ``row``."""
    return inv("L1", dt=day, **kw)


def gstr2b(month: str, *items: dict[str, Any], tag: str = "g", **sections: Any) -> Any:
    """The client's GSTR-2B for a month of 2026 ("08"), or another ("032027")."""
    rtnprd = month if len(month) == 6 else f"{month}2026"
    return stored(f"{tag}{month}", "gstr2b", statement(rtnprd, b2b=b2b(*items), **sections))


def client(register: list[str], *statements: Any, others: tuple[list[str], ...] = ()) -> Docs:
    """A register r1 with I1 of September and these rows, further ones r2, ..., September's GSTR-2B with I1, and ``statements``."""
    books = [register_csv(booked("I1"), *register), *(register_csv(*rows) for rows in others)]
    uploads = [stored(f"r{n}", "purchase_register", raw) for n, raw in enumerate(books, start=1)]
    return [*uploads, gstr2b("09", inv("I1")), *statements]


def named(result: Any, code: str = CODE) -> list[tuple[str, list[str], str]]:
    """What the finding lists: number, months and ITC."""
    months = "reported_in" if code == CODE else "booked_in"
    found = [f for f in result.data["register_findings"] if f["finding"] == code]
    return [(d["document_number"], d[months], d["credit"]["total"]) for f in found for d in f["documents"]]


def to_claim(months: str, then: str) -> str:
    return ONLY_BOOKED_FIX["to_claim"].format(months=months) + then


def not_to_claim(months: str, *whys: str) -> str:
    return (ONLY_BOOKED_FIX["not_to_claim"].format(months=months) + "".join(whys)).rstrip()


# -- Which line of rule 10 -----------------------------------------------------------------------------------

EMPTY = gstr2b("08")
TWICE_IN_AUGUST = BOOKED_TWICE_FIX.format(months="August 2026")
LOOK_IN_AUGUST = ONLY_BOOKED_FIX["look_there_first"].format(months="August 2026")
THERE = "There "


@pytest.mark.parametrize(
    ("statements", "want"),
    [
        ([EMPTY], ASK),
        ([], LOOK_IN_AUGUST),
        ([gstr2b("07"), gstr2b("10")], LOOK_IN_AUGUST),
        ([gstr2b("08", l1())], to_claim("August 2026 (an earlier month)", DATE_FIRST)),
        ([gstr2b("08", l1(IN_JULY))], to_claim("August 2026 (an earlier month)", CLAIM)),
        ([gstr2b("10", l1(BOOKING_DAY))], to_claim("October 2026 (a later month)", CLAIM)),
        (
            [gstr2b("10", l1(IN_JULY)), gstr2b("08", l1(itcavl="N")), gstr2b("07", l1(IN_JULY))],
            to_claim("July 2026 (an earlier month) and October 2026 (a later month)", DATE_FIRST),
        ),
        ([gstr2b("08", l1(itcavl="N"))], not_to_claim("August 2026", THERE, WHY_NOT["not_available"])),
        (
            [gstr2b("08", l1(**OTHER_AMOUNTS))],
            not_to_claim("August 2026", THERE, WHY_NOT["other_amounts"], DATE_AND_AMOUNTS_FIRST),
        ),
        (
            [gstr2b("08", l1(IN_JULY, **OTHER_AMOUNTS))],
            not_to_claim("August 2026", THERE, WHY_NOT["other_amounts"], AMOUNTS_FIRST),
        ),
        (
            [gstr2b("10", l1(**OTHER_AMOUNTS, cgst=0, sgst=0)), gstr2b("08", l1(itcavl="N", cgst=0, sgst=0))],
            not_to_claim(
                "August 2026 and October 2026",
                "For August 2026 ",
                WHY_NOT["not_available"],
                "For August 2026 and October 2026 ",
                WHY_NOT["no_tax"],
                "For August 2026 and October 2026 ",
                WHY_NOT["other_amounts"],
            ),
        ),
        ([gstr2b("08", l1(rev="Y"))], not_to_claim("August 2026", THERE, WHY_NOT["set_aside"])),
        ([gstr2b("08", b2ba=b2b(l1(oinum="L0")))], not_to_claim("August 2026", THERE, WHY_NOT["set_aside"])),
        (
            [gstr2b("08", isd=[{"ctin": A, "doclist": [{"docnum": "l1"}]}])],  # of no day that can be read
            not_to_claim("August 2026", THERE, WHY_NOT["set_aside"]),
        ),
        (
            [gstr2b("08", l1(), b2ba=b2b(l1(oinum="L0")))],  # nobody knows which of the two is booked
            not_to_claim("August 2026", THERE, WHY_NOT["set_aside"]),
        ),
        ([gstr2b("08", l1(LAST_YEAR, rev="Y"))], ASK),
        ([gstr2b("08", l1(LAST_YEAR, **OTHER_AMOUNTS))], ASK),
        (
            [EMPTY, gstr2b("08", inv("L10"), tag="h"), gstr2b("08", inv("L2"), b2ba=b2b(inv("L3")), tag="i")],
            ASK,
        ),
        ([gstr2b("08", cdnr=cdnr(note("L1"), note("L1", "D")))], ASK),
        ([stored("s08", "gstr2b", statement("082026", "29ZZZFN4322L1ZE", b2b=b2b(l1())))], LOOK_IN_AUGUST),
        ([gstr2b("08", l1(), inv("bad", dt="1OO"))], LOOK_IN_AUGUST),
        ([gstr2b("08", l1()), EMPTY], to_claim("August 2026 (an earlier month)", DATE_FIRST)),
        ([gstr2b("08", l1(LAST_YEAR), l1())], to_claim("August 2026 (an earlier month)", DATE_FIRST)),
    ],
    ids=[
        "in none",
        "none for August",
        "none for August, but for July and October",
        "in August's",
        "in August's, of July",
        "in October's",
        "in three, to take in two",
        "no ITC available",
        "other amounts",
        "other amounts, of July",
        "another reason in each of two months",
        "reverse charge",
        "amended",
        "from a distributor, without a date",
        "amended, and in that GSTR-2B as well",
        "set aside, of another financial year",
        "other amounts, of another financial year",
        "other documents only",
        "other types only",
        "another registration's",
        "in one that cannot be read",
        "two for August",
        "in August's beside one of another financial year",
    ],
)
def test_the_first_line_that_fits_is_what_the_entry_says(
    settings: Settings, statements: Docs, want: str
) -> None:
    result = run(settings, client([row(BOOKING_DAY)], *statements))
    assert advice(result) == [want]
    assert (result.outcome, result.missing) == ("ok", [])
    assert result.documents_used == ("g09", "r1")  # no figure rests on another month's (9)
    is_named = (
        want.startswith(ONLY_BOOKED_FIX["to_claim"].split("{")[0]) and "and not for the period. Only" in want
    )
    assert bool(named(result)) is is_named
    assert ("in GSTR-2B for another month" in result.summary) is is_named


def test_a_document_of_the_next_financial_year_is_compared_by_its_date(settings: Settings) -> None:
    """Rule 10, line 5, and what it says where the books have the other one too: then nobody is sent for its credit."""
    books = [booked("I1").replace("05-09-2026", "05-04-2026"), row("03-04-2026")]
    of_march = [gstr2b("04", inv("I1", dt="05-04-2026")), gstr2b("03", l1("28-03-2026"))]
    april = "2026-04-01", "2026-04-30"
    first = run(settings, [stored("r", "purchase_register", register_csv(*books)), *of_march], *april)
    later = run(
        settings,
        [stored("r", "purchase_register", register_csv(*books, row("28-03-2026"))), *of_march],
        *april,
    )
    by_itself = "the return for the month of the right date takes the ITC by itself once it is drafted again."
    another = ONLY_BOOKED_FIX["another_year"].format(months="March 2026", then=by_itself)
    assert advice(first) == [another]
    assert advice(later) == [ONLY_BOOKED_FIX["another_year_booked"].format(months="March 2026")]
    assert named(first) == named(later) == []
    # An invoice of February in March's GSTR-2B is in no month's figure with the right date either.
    of_march[1] = gstr2b("03", l1("28-02-2026"))
    (said,) = advice(
        run(settings, [stored("r", "purchase_register", register_csv(*books)), *of_march], *april)
    )
    assert said == ONLY_BOOKED_FIX["another_year"].format(
        months="March 2026", then="run the match for that month again."
    )


def test_a_credit_note_is_looked_for_in_the_month_that_has_it(settings: Settings) -> None:
    """Rule 12: whatever its amounts, and not named. With no GSTR-2B that has it, it is as an invoice."""
    books = [row(BOOKING_DAY, kind="Credit Note")]
    for item in (note("L1", dt=IN_AUGUST), note("L1", dt=IN_AUGUST, **OTHER_AMOUNTS), note("L1", rev="Y")):
        result = run(settings, client(books, gstr2b("08", cdnr=cdnr(item))))
        assert advice(result) == [ONLY_BOOKED_FIX["credit_note"].format(months="August 2026")]
        assert named(result) == [] and "another month" not in result.summary
    assert advice(run(settings, client(books, gstr2b("08", l1())))) == [ASK]


def test_what_is_left_of_a_document_that_the_period_has_is_not_named(settings: Settings) -> None:
    """Rule 7: a second row of a document that September's GSTR-2B has, though August's has it too. Nor one of two with one number that
    September's GSTR-2B has with other amounts."""
    docs = client([row(BOOKING_DAY), row("04-09-2026")], gstr2b("08", l1()))
    docs[1] = gstr2b("09", inv("I1"), l1())
    result = run(settings, docs)
    assert (advice(result), named(result), eligible(result)) == ([LINES_LEFT_FIX], [], "360.00")
    docs[1] = gstr2b("09", inv("I1"), l1(txval=700), l1(txval=800))
    result = run(settings, docs)
    assert named(result) == [] and advice(result)[0] == (
        SEVERAL_LINES.format(count=2) + ONLY_BOOKED_FIX["in_this_gstr2b"]
    )


# -- On both sides (8) ---------------------------------------------------------------------------------------


def test_a_credit_that_a_month_has_is_missing_in_no_other(settings: Settings) -> None:
    """August's GSTR-2B and its books have L1, and September has it once more: booked, or reported, or both with other amounts.
    Whichever register has it in August, and whichever of two GSTR-2Bs for August."""
    statements = [gstr2b("08", l1())]
    for docs in (
        client([row(BOOKING_DAY), row(IN_AUGUST)], *statements),
        client([row(BOOKING_DAY)], *statements, others=([row(IN_AUGUST)],)),
        client([row(BOOKING_DAY), row(IN_AUGUST, taxable="900.00")], *statements, others=([row(IN_AUGUST)],)),
        client([row(BOOKING_DAY), row(IN_AUGUST)], EMPTY, gstr2b("08", l1(), tag="h")),
        client([row(BOOKING_DAY), row(IN_AUGUST), row("29-08-2026", taxable="900.00")], *statements),
    ):
        result = run(settings, docs)
        assert (advice(result), named(result)) == ([TWICE_IN_AUGUST], [])
    august = run(settings, docs, *AUGUST)
    assert named(august) == named(august, BOOKED) == []

    docs = client([row(IN_AUGUST)], *statements)
    docs[1] = gstr2b("09", inv("I1"), l1())
    result = run(settings, docs)
    assert advice(result) == [REPORTED_TWICE_FIX.format(months="August 2026")]
    assert named(result, BOOKED) == [] and "another month" not in result.summary

    for again, item in (  # booked here too, with other amounts or under another GSTIN
        (row(BOOKING_DAY, taxable="700.00"), l1(txval=800)),
        (row(BOOKING_DAY).replace(A, "27ZZZCS1001A1ZK"), l1(BOOKING_DAY)),
    ):
        docs = client([row(IN_AUGUST), again], *statements)
        docs[1] = gstr2b("09", inv("I1"), item)
        assert advice(run(settings, docs)) == [TWICE_IN_AUGUST]


def test_the_lines_of_two_registers_are_not_one_document_in_another_month_either(settings: Settings) -> None:
    """Rule 2. August has no figure then, and its own match says why."""
    halves = [[line("L1", taxable, "45.00", IN_AUGUST)] for taxable in ("400.00", "600.00")]
    docs = client([row(BOOKING_DAY)], gstr2b("08", l1()), others=(halves[0], halves[1]))
    assert named(run(settings, docs)) == [("L1", ["2026-08"], "180.00")]
    assert run(settings, docs, *AUGUST).outcome == "unknown"
    docs = client([row(BOOKING_DAY)], gstr2b("08", l1()), others=([*halves[0], *halves[1]],))
    assert (named(run(settings, docs)), run(settings, docs, *AUGUST).outcome) == ([], "ok")


def test_a_document_that_gstr2b_lists_twice_for_one_month_is_as_before(settings: Settings) -> None:
    """Rule 8 is about other months."""
    docs = client([])
    docs[1] = gstr2b("09", inv("I1"), inv("i1"))
    assert advice(run(settings, docs), "i1") == [SUGGESTED_FIX["missing_in_register"]]


@pytest.mark.parametrize(
    ("item", "of_august"),
    [
        (l1(itcavl="N"), row(IN_AUGUST)),
        (l1(), row(IN_AUGUST, taxable="900.00")),
        (l1(rev="Y"), row(IN_AUGUST)),
        (l1(), row(IN_AUGUST, kind="Debit Note")),
    ],
    ids=["no ITC available", "other amounts", "set aside", "another type"],
)
def test_a_month_without_the_credit_does_not_have_it(
    settings: Settings, item: dict[str, Any], of_august: str
) -> None:
    """August's GSTR-2B has L1 and its books have a row for it, but no credit comes of that. October's has it to take."""
    docs = client([row(BOOKING_DAY), of_august], gstr2b("08", item), gstr2b("10", l1(IN_JULY)))
    (said,) = named(run(settings, docs))
    assert said == ("L1", ["2026-08", "2026-10"] if item == l1() else ["2026-10"], "180.00")


def test_the_credit_of_another_financial_year_is_of_another_document(settings: Settings) -> None:
    """A month pairs by supplier, number and type. So what it has is the credit of the document in its GSTR-2B, whatever year the row
    is of."""
    march, april = ("2026-03-01", "2026-03-31"), ("2026-04-01", "2026-04-30")
    i1 = [booked("I1").replace("05-09-2026", day) for day in ("05-03-2026", "05-04-2026")]

    def files(books: list[str], of_march: list[Any], of_april: list[Any], *more: Any) -> Docs:
        register = stored("r", "purchase_register", register_csv(*i1, *books))
        of_march = [inv("I1", dt="05-03-2026"), *of_march]
        return [register, gstr2b("03", *of_march), gstr2b("04", inv("I1", dt="05-04-2026"), *of_april), *more]

    # L1 of 28 March in April's GSTR-2B, paired there with a row of 3 April: April has the credit.
    both = files([row("28-03-2026"), row("03-04-2026")], [], [l1("28-03-2026")])
    result = run(settings, both, *march)
    assert (named(result), advice(result)) == ([], [BOOKED_TWICE_FIX.format(months="April 2026")])
    assert eligible(run(settings, both, *april)) == "360.00"
    # April's GSTR-2B has the L1 of the new year, and the books have that one too; L1 of March is reported in May.
    new = files(
        [row("28-03-2026"), row("03-04-2026")], [], [l1("03-04-2026")], gstr2b("05", l1("28-03-2026"))
    )
    assert named(run(settings, new, *march)) == [("L1", ["2026-05"], "180.00")]
    # And from the other side: what April has is the credit of the new one, so the old one in March's GSTR-2B is missing.
    old = files([row("28-02-2026"), row("03-04-2026")], [l1("28-03-2026")], [l1("03-04-2026")])
    assert named(run(settings, old, *march), BOOKED) == [("L1", ["2026-02"], "180.00")]


def test_over_a_quarter_only_what_is_outside_it_is_another_month(settings: Settings) -> None:
    quarter = "2026-07-01", "2026-09-30"
    docs = client([row(BOOKING_DAY)], gstr2b("07"), gstr2b("08", l1()), gstr2b("10", l1()))
    result = run(settings, docs, *quarter)
    assert (named(result), advice(result), eligible(result)) == ([], [], "360.00")
    docs = client([row(BOOKING_DAY)], gstr2b("07"), gstr2b("08"), gstr2b("06", l1("28-06-2026")))
    result = run(settings, docs, *quarter)
    assert named(result) == [("L1", ["2026-06"], "180.00")]
    docs.pop()
    look_in_june = ONLY_BOOKED_FIX["look_there_first"].format(months="June 2026")
    assert advice(run(settings, docs, *quarter)) == [look_in_june]
    # Reported in two months of it and booked once: one is matched, and the other is not missing.
    docs = client([row(BOOKING_DAY)], gstr2b("07", l1(IN_JULY)), gstr2b("08", l1(IN_JULY)))
    result = run(settings, docs, *quarter)
    assert (named(result, BOOKED), eligible(result)) == ([], "360.00")
    assert advice(result) == [REPORTED_TWICE_FIX.format(months="July 2026")]


# -- What is said of one that is named (9) -------------------------------------------------------------------


def test_every_row_and_every_gstr2b_document_is_cited_and_the_credit_is_there_once(
    settings: Settings,
) -> None:
    """Booked twice on one register and once more on another, in small letters; reported in August and in October. The number is as
    GSTR-2B writes it, and masked in the note."""
    pan = "ZZZPK1234Q"
    twice = [row(BOOKING_DAY, f"{pan}/7".lower()), row(BOOKING_DAY, f"{pan}/7".lower())]
    statements = [
        gstr2b("10", inv(f"{pan}/7", dt=IN_JULY)),
        gstr2b("08", inv("x"), inv(f"{pan}/7", dt=IN_JULY)),
    ]
    docs = client(twice, *statements, others=([*twice, booked("I1")],))
    result = run(settings, docs)
    assert named(result) == [(f"{pan}/7", ["2026-08", "2026-10"], "180.00")]
    (finding,) = [f for f in result.data["register_findings"] if f["finding"] == CODE]
    theirs = [
        {"document_id": "g08", "locator": "/data/docdata/b2b/0/inv/1"},
        {"document_id": "g10", "locator": "/data/docdata/b2b/0/inv/0"},
    ]
    assert finding["lineage"] == [*refs("r1:3", "r1:4", "r2:2", "r2:3"), *theirs]
    assert " 1 document(s) of the purchase register are in GSTR-2B for another month" in result.summary

    drafted, figures = draft(settings, [stored("s", "sales_register", SALES), *docs])
    (found,) = [n for n in drafted.notes if n.code == CODE]
    assert sorted(locators(found)) == sorted(f"{x['document_id']}@{x['locator']}" for x in finding["lineage"])
    (listed,) = found.model_dump(mode="json", exclude_none=True)["documents"]
    assert (listed["document_number"], listed["reported_in"]) == ("••••••234Q/7", ["2026-08", "2026-10"])
    assert set(listed) == {"gstin", "document_type", "document_number", "reported_in", "credit"}
    assert found.message.startswith("1 document(s) ") and " INR 180.00 " in found.message
    assert drafted.documents == ("g09", "r1", "s") and not any(figure.flags for figure in figures.values())
    assert amounts(figures, "4(A)(5)") == ["0.00", "90.00", "90.00", "0.00"]  # I1 alone


def test_only_the_lines_that_are_the_document_are_cited(settings: Settings) -> None:
    """ISS-0137's rule 2, with a line of exempt goods beside the two with tax."""
    lines = [line("L1", *of) for of in (("400.00", "10.00"), ("300.00", "0.00"), ("600.00", "80.00"))]
    result = run(settings, client(lines, gstr2b("08", l1(IN_JULY))))
    (finding,) = result.data["register_findings"]
    assert finding["lineage"][:-1] == refs("r1:3", "r1:5")
    claim = to_claim("August 2026 (an earlier month)", CLAIM)
    assert (named(result), advice(result)) == (
        [("L1", ["2026-08"], "180.00")],
        [SEVERAL_LINES.format(count=3) + claim],
    )


def test_two_returns_name_one_credit_and_one_return_has_both_notes(settings: Settings) -> None:
    """L1 is in August's GSTR-2B and September's books, and L2 the other way round. Each return names both, each says that it is one
    credit, and the date is to be compared first only where that brings it."""
    docs = client([row(BOOKING_DAY), row(IN_AUGUST, "L2")], gstr2b("08", inv("I0", dt=IN_AUGUST), l1()))
    docs[0] = stored(
        "r1",
        "purchase_register",
        register_csv(booked("I1"), row(BOOKING_DAY), row(IN_AUGUST, "L2"), row(IN_AUGUST, "I0")),
    )
    docs[1] = gstr2b("09", inv("I1"), inv("L2", dt=IN_AUGUST))
    sales = stored("s", "sales_register", SALES)
    september, _ = draft(settings, [sales, *docs])
    august, _ = draft(settings, [sales, *docs], date(2026, 8, 1), date(2026, 8, 31))
    assert codes(september) == codes(august) == [BOOKED, CODE]
    l2_booked, l1_reported = september.notes
    l1_booked, l2_reported = august.notes
    for one, other in ((l1_reported, l1_booked), (l2_booked, l2_reported)):
        ((here,), (there,)) = one.documents or (), other.documents or ()
        assert (here.document_number, here.credit) == (there.document_number, there.credit)
    assert l1_reported.message.endswith(f" {DATES_FIRST[CODE]}")
    assert l1_booked.message.endswith(f" {DATES_FIRST[BOOKED]}")
    for l2 in (l2_reported, l2_booked):
        assert l2.message.endswith(f"is not in the figures. {CLAIM}")
    assert all("claim it once" in n.message for n in (*september.notes, *august.notes))


def test_the_finding_and_the_note_say_the_date_first_if_it_goes_for_one_of_their_documents(
    settings: Settings,
) -> None:
    """Rule 11. August's GSTR-2B has L1 of 28 August and L2 of 28 July: with their own dates in the books August takes L1's ITC by itself,
    and no month L2's."""
    l2, sales, date_first = inv("L2", dt=IN_JULY), stored("s", "sales_register", SALES), DATES_FIRST[CODE]
    for items, then in (([l1(), l2], date_first), ([l2, l1()], date_first), ([l2], CLAIM)):
        docs = client([row(BOOKING_DAY, item["inum"]) for item in items], gstr2b("08", *items))
        (finding,) = run(settings, docs).data["register_findings"]
        (found,) = draft(settings, [sales, *docs])[0].notes
        assert finding["suggested_fix"].endswith(f" {then}") and found.message.endswith(f" {then}")
        assert advice(run(settings, docs), "L2") == [to_claim("August 2026 (an earlier month)", CLAIM)]


def test_the_longest_note_has_room_for_the_largest_numbers() -> None:
    """A note has 1,000 characters (app.returns.content). A register of 25 MB has fewer documents than this, each with four taxes."""
    documents = 249_999
    itc = money(documents * 4 * (MONEY_LIMIT - CENT))
    for code, dates_first in DATES_FIRST.items():
        assert len(MATCH_NOTES[code].format(documents, itc) + dates_first) <= 1000


def test_the_date_of_a_document_that_is_set_aside_is_known_where_gstr2b_has_one() -> None:
    sections: dict[str, Any] = {
        "b2b": b2b(l1(rev="Y")),
        "b2ba": b2b(l1("1OO")),
        "isd": [{"ctin": A, "doclist": [{"docnum": "N1", "docdt": IN_JULY}, {"docnum": "N2"}]}],
        "impg": [{"boenum": "N1", "boedt": BOOKING_DAY}],
        "impgsez": [{"ctin": A, "boe": [{"boenum": "N1", "boedt": LAST_YEAR}]}],
    }
    found = gstr2b_documents(read_gstr2b(statement("082026", **sections)), "g")
    days = [date(2026, 8, 28), None, date(2026, 7, 28), None, date(2026, 9, 3), date(2025, 9, 3)]
    assert ([x.date for x in found.set_aside], found.month) == (days, (2026, 8))


# -- Nothing else changes ------------------------------------------------------------------------------------


def test_gstr2bs_of_other_months_change_only_what_is_said(settings: Settings) -> None:
    """Forty firms, with and without the GSTR-2Bs of other months. Which documents are to be named is known from how each firm was made:
    those of September's books that only another month's GSTR-2B has, with the same amounts and ITC to take."""
    seen = 0
    for seed in range(40):
        rng = Random(seed)  # noqa: S311 - test data
        rows, want = [booked("I1")], {}
        reported: dict[str, dict[str, list[Any]]] = {
            month: {A: [], B: []} for month in ("07", "08", "09", "10")
        }
        reported["09"][A].append(inv("I1"))
        for n in range(rng.randint(3, 12)):
            supplier, number, taxable = rng.choice([A, B]), f"N{n}", rng.randint(1, 9) * 100
            tax = Decimal(taxable) * 9 / 100
            day = rng.choice([BOOKING_DAY, BOOKING_DAY, IN_AUGUST, None])
            available, same, month = (
                rng.random() < 0.8,
                rng.random() < 0.8,
                rng.choice(["07", "08", "09", "10", None]),
            )
            if day:
                amounts_booked = f"{taxable if same else taxable + 1}.00,0.00,{tax:.2f},{tax:.2f},0.00,0.00"
                rows.append(f"{supplier},ZZZ Seller,Invoice,{number},{day},29,{amounts_booked}")
            if month:
                figures = {"txval": taxable, "cgst": float(tax), "sgst": float(tax)}
                reported[month][supplier].append(
                    inv(number, dt=IN_JULY, itcavl="Y" if available else "N", **figures)
                )
            if day == BOOKING_DAY and month not in ("09", None) and available and same:
                want[number] = ([f"2026-{month}"], f"{2 * tax:.2f}")
        books = stored("r", "purchase_register", register_csv(*rows))
        statements = [
            stored(
                f"g{month}", "gstr2b", statement(f"{month}2026", b2b=[*b2b(*of[A]), *b2b(*of[B], gstin=B)])
            )
            for month, of in reported.items()
        ]
        result = run(settings, [books, *statements])
        plain = run(settings, [books, statements[2]])

        assert {number: (months, credit) for number, months, credit in named(result)} == want, seed
        assert (result.outcome, result.missing, result.documents_used) == ("ok", [], plain.documents_used)
        for data in (result.data, plain.data):
            data["register_findings"] = [f for f in data["register_findings"] if f["finding"] != CODE]
            for finding in data["register_findings"]:
                del finding["suggested_fix"]
            for mismatch in data["mismatches"]:
                del mismatch["suggested_fix"]
        assert result.data == plain.data, seed
        seen += len(want)
    assert seen > 40
