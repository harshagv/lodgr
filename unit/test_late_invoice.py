"""An invoice that the supplier reports a month late (ISS-0116), or that has a wrong date in the books (ISS-0150): the finding and
the note ``booked_in_another_month``.

The contract is tests/scenarios/in/test_late_invoice_in.py. Here: which rows of other months count, runs over other periods
than a month, each advice followed to its end, and that rows of other months change nothing but what is said. The other side, a
document of the books that GSTR-2B has for another month, is in test_other_months.py.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from random import Random
from typing import Any

import pytest
from test_gstr3b import SALES, amounts, codes, draft, locators
from test_reconcile_gstr2b_itc import (
    A,
    B,
    b2b,
    booked,
    cdnr,
    inv,
    note,
    refs,
    register_csv,
    run,
    statement,
    stored,
)

from app.config import Settings
from app.reconcile.gstr2b_itc import (
    AMOUNTS_FIRST,
    CLAIM,
    DATE_AND_AMOUNTS_FIRST,
    DATE_FIRST,
    DATED_OUTSIDE_FIX,
    DATES_FIRST,
    LATE_CREDIT_NOTE_FIX,
    ONLY_BOOKED_FIX,
    OTHER_MONTH_AND_AMOUNTS_FIX,
    OTHER_MONTH_FIX,
    SEE_NOT_MATCHED,
    SUGGESTED_FIX,
)

CODE = "booked_in_another_month"
AUGUST, SEPTEMBER, OCTOBER = "28-08-2026", "05-09-2026", "03-10-2026"
LOW, HIGH, WHOLE, EXEMPT = ("400.00", "10.00"), ("600.00", "80.00"), ("1000.00", "90.00"), ("300.00", "0.00")
NOT_BOOKED = SUGGESTED_FIX["missing_in_register"]


def row(day: str, number: str = "L1", kind: str = "Invoice", taxable: str = "1000.00") -> str:
    """A register row of supplier A with 90.00 CGST and 90.00 SGST."""
    return booked(number, kind, taxable=taxable).replace(SEPTEMBER, day)


def files(reported: bytes, *registers: list[str]) -> list[Any]:
    """The registers r1, r2, ..., the first with I1 of September too, and September's GSTR-2B."""
    first, *others = registers or ([],)
    books = [register_csv(booked("I1"), *first), *(register_csv(*rows) for rows in others)]
    uploads = [stored(f"r{n}", "purchase_register", raw) for n, raw in enumerate(books, start=1)]
    return [*uploads, stored("g", "gstr2b", reported)]


def late(**kw: Any) -> bytes:
    """September's GSTR-2B: I1, and L1 of 28 August."""
    return statement(b2b=b2b(inv("I1"), inv("L1", **{"dt": AUGUST} | kw)))


def named(result: Any) -> list[tuple[str, list[str], str]]:
    """What the finding lists: number, months and ITC."""
    found = [f for f in result.data["register_findings"] if f["finding"] == CODE]
    return [
        (d["document_number"], d["booked_in"], d["credit"]["total"]) for f in found for d in f["documents"]
    ]


def advice(result: Any, number: str = "L1") -> list[str]:
    return [m["suggested_fix"] for m in result.data["mismatches"] if m["document_number"] == number]


def eligible(result: Any) -> str:
    return str(result.data["totals"]["eligible_itc"]["total"])


# -- Which rows count ------------------------------------------------------------------------------------


def test_rows_of_every_other_month_with_the_same_amounts_are_named_and_cited(settings: Settings) -> None:
    """r3 has L1 with other amounts, which says nothing beside rows that have the same."""
    docs = files(
        late(), [row(OCTOBER)], [row(AUGUST), row("29-08-2026")], [row("01-07-2026", taxable="900.00")]
    )
    result = run(settings, docs)
    assert named(result) == [("L1", ["2026-08", "2026-10"], "180.00")]
    (finding,) = result.data["register_findings"]
    in_2b = {"document_id": "g", "locator": "/data/docdata/b2b/0/inv/1"}
    assert finding["lineage"] == [*refs("r1:3", "r2:2", "r2:3"), in_2b]
    assert advice(result) == [OTHER_MONTH_FIX.format(months="August 2026 and October 2026") + CLAIM]
    assert " 1 document(s) of GSTR-2B are in the purchase register under another month" in result.summary


@pytest.mark.parametrize(
    ("registers", "months", "cited"),
    [
        ([[(AUGUST, *LOW), (AUGUST, *HIGH)]], ["2026-08"], "r1:3 r1:4"),
        ([[(AUGUST, *HIGH), (AUGUST, *EXEMPT), ("01-08-2026", *LOW)]], ["2026-08"], "r1:3 r1:5"),
        ([[(AUGUST, *LOW), (OCTOBER, *WHOLE), (AUGUST, *HIGH)]], ["2026-08", "2026-10"], "r1:3 r1:4 r1:5"),
        ([[(AUGUST, *LOW), (AUGUST, *HIGH)], [(AUGUST, *WHOLE)]], ["2026-08"], "r1:3 r1:4 r2:2"),
        ([[(AUGUST, *WHOLE), (AUGUST, *LOW)]], ["2026-08"], "r1:3"),
        (
            [[(AUGUST, *LOW), (OCTOBER, *HIGH)]],
            [],
            "August 2026 and October 2026",
        ),  # not added up over months
        ([[(AUGUST, *LOW)], [(AUGUST, *HIGH)]], [], "August 2026"),  # nor over registers
        ([[(AUGUST, *LOW), ("28-08-2025", *HIGH)]], [], "August 2026"),  # nor over financial years
    ],
)
def test_lines_are_added_up_for_each_register_and_each_month_by_itself(
    settings: Settings, registers: list[list[tuple[str, str, str]]], months: list[str], cited: str
) -> None:
    """ISS-0137, rule 8: the document is named if its lines there are what GSTR-2B has, and only these are cited."""
    books = [
        [
            f"{A},ZZZ Steel,Invoice,L1,{day},29,{taxable},0.00,{half},{half},0.00,0.00"
            for day, taxable, half in rows
        ]
        for rows in registers
    ]
    result = run(settings, files(late(), *books))
    if not months:
        held = OTHER_MONTH_AND_AMOUNTS_FIX.format(months=cited) + AMOUNTS_FIRST
        assert (named(result), advice(result)) == ([], [held])
        return
    assert named(result) == [("L1", months, "180.00")]
    (finding,) = result.data["register_findings"]
    assert finding["lineage"][:-1] == refs(*cited.split())


def test_a_document_that_gstr2b_lists_twice_is_named_once(settings: Settings) -> None:
    twice = statement(b2b=b2b(inv("I1"), inv("L1", dt=AUGUST), inv("l1", dt=AUGUST)))
    result = run(settings, files(twice, [row(AUGUST)]))
    assert [(months, credit) for _, months, credit in named(result)] == [(["2026-08"], "180.00")]
    assert " 1 document(s) of GSTR-2B are in the purchase register" in result.summary


def test_a_document_whose_amendment_awaits_a_ruling_is_not_named(settings: Settings) -> None:
    """Which amounts count is not decided, so its ITC is not left out for the month alone. Its entry points at the amendment."""
    amendment = b2b(inv("L1", oinum="L1", dt=AUGUST, txval=900, cgst=81, sgst=81))
    reported = statement(b2b=b2b(inv("I1"), inv("L1", dt=AUGUST)), b2ba=amendment)
    result = run(settings, files(reported, [row(AUGUST)]))
    assert result.missing == ["ruling.gstr2b_amendments"]
    assert (named(result), advice(result)) == ([], [DATED_OUTSIDE_FIX + SEE_NOT_MATCHED])


@pytest.mark.parametrize(
    ("reported", "register", "want"),
    [
        (late(), [row(AUGUST), row(SEPTEMBER)], []),
        (late(itcavl="N"), [row(AUGUST)], [NOT_BOOKED]),
        (late(cgst=0, sgst=0), [row(AUGUST)], [NOT_BOOKED]),
        (late(itcavl="N"), [], [NOT_BOOKED]),
        (late(), [], [DATED_OUTSIDE_FIX]),
        (late(dt=SEPTEMBER), [], [NOT_BOOKED]),
        (late(), [row(AUGUST, kind="Debit Note")], [DATED_OUTSIDE_FIX]),
        (late(), [row("28-08-2025")], [DATED_OUTSIDE_FIX]),
        (
            late(),
            [row(AUGUST, taxable="900.00")],
            [OTHER_MONTH_AND_AMOUNTS_FIX.format(months="August 2026") + AMOUNTS_FIRST],
        ),
        (
            statement(b2b=b2b(inv("I1")), cdnr=cdnr(note("L1", dt=AUGUST))),
            [row(AUGUST, kind="Credit Note")],
            [LATE_CREDIT_NOTE_FIX],
        ),
    ],
    ids=[
        "booked in September too",
        "ITC not available",
        "no tax",
        "ITC not available, not booked",
        "not booked",
        "not booked, of September",
        "booked as a debit note",
        "booked a year earlier",
        "other amounts",
        "credit note",
    ],
)
def test_what_is_not_named_and_what_its_entry_advises(
    settings: Settings, reported: bytes, register: list[str], want: list[str]
) -> None:
    """Where there is no ITC to take, nobody is told to add any."""
    result = run(settings, files(reported, register))
    assert (named(result), advice(result)) == ([], want)
    assert "another month" not in result.summary


def test_an_invoice_of_march_that_is_reported_in_april_is_of_the_financial_year_before(
    settings: Settings,
) -> None:
    """The document's own date says the year, on both sides."""
    march = "28-03-2026"
    books = register_csv(booked("I1").replace(SEPTEMBER, "05-04-2026"), row(march))
    reported = statement("042026", b2b=b2b(inv("I1", dt="05-04-2026"), inv("L1", dt=march)))
    docs = [stored("r1", "purchase_register", books), stored("g", "gstr2b", reported)]
    result = run(settings, docs, "2026-04-01", "2026-04-30")
    assert (named(result), eligible(result)) == ([("L1", ["2026-03"], "180.00")], "180.00")


def test_the_same_month_of_another_year_is_another_month(settings: Settings) -> None:
    """An invoice that the supplier reports a year late."""
    a_year_ago = "05-09-2025"
    result = run(settings, files(late(dt=a_year_ago), [row(a_year_ago)]))
    assert named(result) == [("L1", ["2025-09"], "180.00")]
    assert advice(result) == [OTHER_MONTH_FIX.format(months="September 2025") + CLAIM]
    assert advice(run(settings, files(late(dt=a_year_ago)))) == [DATED_OUTSIDE_FIX]


def test_over_a_quarter_only_a_month_outside_it_is_another_month(settings: Settings) -> None:
    others = [stored(f"g{month}", "gstr2b", statement(f"{month:02d}2026")) for month in (7, 8)]
    quarter = ("2026-07-01", "2026-09-30")
    booked_in_it = run(settings, [*files(late(), [row(AUGUST)]), *others], *quarter)
    assert (named(booked_in_it), eligible(booked_in_it)) == ([], "360.00")
    after_it = run(settings, [*files(late(), [row(OCTOBER)]), *others], *quarter)
    assert (named(after_it), eligible(after_it)) == ([("L1", ["2026-10"], "180.00")], "180.00")


def test_over_a_part_of_a_month_the_rest_of_it_is_no_other_month(settings: Settings) -> None:
    """The month's GSTR-3B takes the ITC of its 25th by itself, whether it is booked yet or not."""
    reported = statement(b2b=b2b(inv("I1"), inv("L1", dt="25-09-2026")))
    for register in ([row("25-09-2026")], []):
        result = run(settings, files(reported, register), "2026-09-01", "2026-09-15")
        assert (named(result), advice(result)) == ([], [NOT_BOOKED])


# -- A wrong date in the books (ISS-0150) -----------------------------------------------------------------

MONTH, QUARTER = ("2026-09-01", "2026-09-30"), ("2026-07-01", "2026-09-30")


@pytest.mark.parametrize("taxable", ["1000.00", "900.00"], ids=["same amounts", "other amounts"])
@pytest.mark.parametrize(
    ("in_gstr2b", "in_the_books", "period", "brings_it"),
    [
        (SEPTEMBER, "05-08-2026", MONTH, True),
        ("01-09-2026", OCTOBER, MONTH, True),
        ("30-09-2026", OCTOBER, MONTH, True),
        (AUGUST, "28-07-2026", MONTH, False),
        (OCTOBER, AUGUST, MONTH, False),
        (AUGUST, OCTOBER, QUARTER, True),
        ("30-06-2026", OCTOBER, QUARTER, False),
    ],
    ids=[
        "the wrong month",
        "of the first, the day of booking",
        "of the last, the day of booking",
        "reported late",
        "of the month after",
        "reported late, in the same quarter",
        "reported late, in the next quarter",
    ],
)
def test_the_date_is_compared_first_where_the_right_one_brings_the_credit(
    settings: Settings,
    in_gstr2b: str,
    in_the_books: str,
    period: tuple[str, str],
    brings_it: bool,
    taxable: str,
) -> None:
    """Rule 11: the entry, and the finding and the note if the amounts agree. Whether the date brings the credit is known from the
    figure with GSTR-2B's date in the books."""
    others = [stored(f"g{month}", "gstr2b", statement(f"{month:02d}2026")) for month in (7, 8)]
    docs = [*files(late(dt=in_gstr2b), [row(in_the_books, taxable=taxable)]), *others]
    with_the_right_date = [*files(late(dt=in_gstr2b), [row(in_gstr2b)]), *others]
    assert eligible(run(settings, docs, *period)) == "180.00"  # I1's
    assert (eligible(run(settings, with_the_right_date, *period)) == "360.00") is brings_it

    result, month = run(settings, docs, *period), f"{date(2026, int(in_the_books[3:5]), 1):%B %Y}"
    if taxable == "900.00":
        then = DATE_AND_AMOUNTS_FIRST if brings_it else AMOUNTS_FIRST
        assert advice(result) == [OTHER_MONTH_AND_AMOUNTS_FIX.format(months=month) + then]
        assert named(result) == []
        return
    then = DATE_FIRST if brings_it else CLAIM
    assert advice(result) == [OTHER_MONTH_FIX.format(months=month) + then]
    (finding,) = result.data["register_findings"]
    sales = stored("s", "sales_register", SALES)
    (found,) = draft(settings, [sales, *docs], *map(date.fromisoformat, period))[0].notes
    for text in (finding["suggested_fix"], found.message):
        assert text.endswith(f" {DATES_FIRST[CODE] if brings_it else CLAIM}")


def test_over_a_part_of_a_month_the_right_date_is_any_of_the_month(settings: Settings) -> None:
    """The return of the month takes the ITC by itself then."""
    docs = files(late(dt="25-09-2026"), [row(AUGUST)])
    (fix,) = advice(run(settings, docs, "2026-09-01", "2026-09-15"))
    assert fix == OTHER_MONTH_FIX.format(months="August 2026") + DATE_FIRST


def test_the_finding_and_the_note_say_the_date_first_if_it_goes_for_one(settings: Settings) -> None:
    """Rule 11. L1 is of 28 August in September's GSTR-2B, and L2 of 5 September. The books have August for both."""
    l1, l2 = inv("L1", dt=AUGUST), inv("L2")
    for items, then in (([l1, l2], DATES_FIRST[CODE]), ([l2, l1], DATES_FIRST[CODE]), ([l1], CLAIM)):
        docs = files(
            statement(b2b=b2b(inv("I1"), *items)), [row("05-08-2026", item["inum"]) for item in items]
        )
        (finding,) = run(settings, docs).data["register_findings"]
        (found,) = draft(settings, [stored("s", "sales_register", SALES), *docs])[0].notes
        assert finding["suggested_fix"].endswith(f" {then}") and found.message.endswith(f" {then}")
        assert advice(run(settings, docs)) == [OTHER_MONTH_FIX.format(months="August 2026") + CLAIM]


# -- Each advice, followed to its end ---------------------------------------------------------------------


def test_the_credit_that_is_named_is_what_the_figure_lacks(settings: Settings) -> None:
    """A firm that adds it by hand has the ITC of every purchase, and the invoice is in its books once."""
    docs = [stored("s", "sales_register", SALES), *files(late(), [row(AUGUST)])]
    result, figures = draft(settings, docs)
    assert amounts(figures, "4(A)(5)") == ["0.00", "90.00", "90.00", "0.00"]
    assert codes(result) == [CODE]
    (noted,) = result.notes[0].documents or ()
    assert (noted.credit.cgst, noted.credit.sgst, noted.credit.total) == ("90.00", "90.00", "180.00")
    both = [*docs[:1], *files(late(dt=SEPTEMBER), [row(SEPTEMBER)])]  # as if it were all in one month
    assert amounts(draft(settings, both)[1], "4(A)(5)") == ["0.00", "180.00", "180.00", "0.00"]


@pytest.mark.parametrize("before", [[], [row(AUGUST, taxable="900.00")]], ids=["not booked", "other amounts"])
def test_booking_or_correcting_it_brings_the_note_and_not_the_credit(
    settings: Settings, before: list[str]
) -> None:
    held = run(settings, files(late(), before))
    then = run(settings, files(late(), [row(AUGUST)]))
    assert eligible(held) == eligible(then) == "180.00"
    assert (named(held), named(then)) == ([], [("L1", ["2026-08"], "180.00")])


def test_a_later_month_does_not_take_the_credit_of_this_one(settings: Settings) -> None:
    docs = [*files(late(), [row(AUGUST), row(AUGUST, "I0")])]
    docs.append(stored("g8", "gstr2b", statement("082026", b2b=b2b(inv("I0", dt=AUGUST)))))
    august, september = run(settings, docs, "2026-08-01", "2026-08-31"), run(settings, docs)
    in_september = ONLY_BOOKED_FIX["to_claim"].format(months="September 2026 (a later month)")
    assert (
        advice(august) == [in_september + CLAIM] and named(august) == []
    )  # it has the other finding (ISS-0149)
    assert (eligible(august), eligible(september)) == ("180.00", "180.00")  # I0's, and I1's
    assert named(september) == [("L1", ["2026-08"], "180.00")]


# -- Nothing else changes ---------------------------------------------------------------------------------


def test_the_draft_notes_each_document_with_its_number_masked(settings: Settings) -> None:
    """Two documents and the register of August apart: the return does not rest on it, and has no flag. The finding has the
    number as GSTR-2B writes it."""
    pan = "ZZZPK1234Q"
    debit = {k: v for k, v in inv("x", dt=AUGUST, txval=300, cgst=27, sgst=27, cess=5).items() if k != "inum"}
    reported = statement(
        b2b=b2b(inv("I1"), inv(f"{pan}/7", dt=AUGUST)), cdnr=cdnr(debit | {"ntnum": "D1", "typ": "D"})
    )
    of_debit = f"{A},ZZZ Steel,Debit Note,D1,30-08-2026,29,300.00,0.00,27.00,27.00,5.00,359.00"
    books = files(reported, [], [row(AUGUST, f"{pan.lower()}/7"), of_debit])
    result, figures = draft(settings, [stored("s", "sales_register", SALES), *books])
    (found,) = result.notes
    assert found.message.startswith("2 document(s) ") and " INR 239.00 " in found.message
    assert sorted(locators(found)) == [
        "g@/data/docdata/b2b/0/inv/1",
        "g@/data/docdata/cdnr/0/nt/0",
        "r2@line:2",
        "r2@line:3",
    ]
    listed = found.model_dump(mode="json")["documents"]
    assert [d["document_number"] for d in listed] == ["••••••234Q/7", "D1"]
    assert (listed[1]["document_type"], listed[1]["booked_in"]) == ("debit_note", ["2026-08"])
    assert listed[1]["credit"] == {
        "igst": "0.00",
        "cgst": "27.00",
        "sgst": "27.00",
        "cess": "5.00",
        "total": "59.00",
    }
    assert named(run(settings, books))[0][0] == f"{pan}/7"
    assert result.documents == ("g", "r1", "s") and not any(figure.flags for figure in figures.values())


def test_only_that_note_has_documents(settings: Settings) -> None:
    again = [row(AUGUST), booked("I1")]
    docs = files(statement(b2b=b2b(inv("i1"), inv("L1", dt=AUGUST))), [row(AUGUST)], again)
    result, _ = draft(settings, [stored("s", "sales_register", SALES), *docs])
    has = {n.code: "documents" in n.model_dump(mode="json", exclude_none=True) for n in result.notes}
    assert has == {"repeated_documents": False, "number_written_differently": False, CODE: True}


def test_rows_of_other_months_change_only_what_is_said(settings: Settings) -> None:
    """Forty firms, with and without the rows of other months in their register. Which documents are to be named is known from
    how each firm was made: those that differ from GSTR-2B in nothing but the month."""
    seen = 0
    for seed in range(40):
        rng = Random(seed)  # noqa: S311 - test data
        rows, reported, want = [booked("I1")], {A: [inv("I1")], B: []}, {}
        for n in range(rng.randint(3, 12)):
            supplier, number, taxable = rng.choice([A, B]), f"N{n}", rng.randint(1, 9) * 100
            tax = Decimal(taxable) * 9 / 100
            day = rng.choice([AUGUST, SEPTEMBER, OCTOBER, "11-06-2026", None])
            of_2b = rng.choice([day or AUGUST, AUGUST, SEPTEMBER])
            available, same = rng.random() < 0.8, rng.random() < 0.8
            amounts_booked = f"{taxable if same else taxable + 1}.00,0.00,{tax:.2f},{tax:.2f},0.00,0.00"
            if day:
                rows.append(f"{supplier},ZZZ Seller,Invoice,{number},{day},29,{amounts_booked}")
            tax_2b = {"cgst": float(tax), "sgst": float(tax)}
            reported[supplier].append(
                inv(number, dt=of_2b, txval=taxable, itcavl="Y" if available else "N", **tax_2b)
            )
            if day not in (None, SEPTEMBER) and available and same:
                want[number] = ([f"{day[6:]}-{day[3:5]}"], f"{2 * tax:.2f}")
        in_2b = statement(b2b=[*b2b(*reported[A]), *b2b(*reported[B], gstin=B)])
        docs = [stored("r1", "purchase_register", register_csv(*rows)), stored("g", "gstr2b", in_2b)]
        # An empty line in place of a row, so that the other rows keep their line numbers.
        of_september = register_csv(*(line if SEPTEMBER in line else "" for line in rows))
        without = [stored("r1", "purchase_register", of_september), docs[1]]
        result, plain = run(settings, docs), run(settings, without)

        assert {number: (months, credit) for number, months, credit in named(result)} == want, seed
        assert (result.outcome, result.missing, result.documents_used) == ("ok", [], plain.documents_used)
        for data in (result.data, plain.data):
            del data["register_findings"]
            for mismatch in data["mismatches"]:
                del mismatch["suggested_fix"]
        assert result.data == plain.data, seed
        seen += len(want)
    assert seen > 40
