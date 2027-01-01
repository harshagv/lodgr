"""What a GSTR-3B says that it was made from (ISS-0126): what is behind ``made_from`` in tests/m3_support.py item 6 and
tests/scenarios/in/test_made_from_in.py, whose rules the numbers here are. What is said of a register and of a GSTR-2B; which
uploads are left out, and why; what was counted on another register, held and not booked, and that the two sums come out; a
table without a figure; and how often a file is read for it. Then what is recorded with a draft and read with the return.
A record of another firm or return, and an answer that is not to be believed, are in test_later_documents.py."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import delete, event, select, update
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session
from test_gstr3b import PURCHASE_HEADER, SALES_HEADER, A, Stub, draft, flagged, stored
from test_later_documents import _by_an_old_worker
from test_withdrawals import Firm, _engine, firm  # noqa: F401 - ``firm`` is a fixture

from app.config import Settings
from app.models import Document, Return, ReturnMadeFrom, Task
from app.returns import drafting, gstr3b, service
from app.returns.later_documents import later_documents
from app.returns.made_from import MOST_LEFT_OUT

OWN, DELHI = "29ZZZFN4321K1ZH", "07ZZZFN4321K1ZN"
B = "29ZZZPV5005E1Z2"
MOST = "999999999999999.99"  # no register has a larger amount


def sold(
    number: str, day: str, taxable: str = "100.00", supply: str = "Nil Rated", kind: str = "Invoice"
) -> str:
    return f"{A},ZZZ Buyer,{kind},{number},{day},29,{supply},{taxable},0.00,0.00,0.00,0.00,{taxable}"


def cash(day: str, taxable: str = "100.00") -> str:
    return f",Cash,Invoice,,{day},29,Nil Rated,{taxable},0.00,0.00,0.00,0.00,{taxable}"


def bought(number: str, day: str, credit: str = "10.00", kind: str = "Invoice", gstin: str = A) -> str:
    return (
        f"{gstin},ZZZ Steel,{kind},{number},{day},29,100.00,{credit},0.00,0.00,0.00,{Decimal(credit) + 100}"
    )


def sales(tag: str, *lines: str) -> Any:
    return stored(tag, "sales_register", (SALES_HEADER + "".join(x + "\n" for x in lines)).encode())


def books(tag: str, *lines: str) -> Any:
    return stored(tag, "purchase_register", (PURCHASE_HEADER + "".join(x + "\n" for x in lines)).encode())


def gstr2b(tag: str, *documents: dict[str, Any], rtnprd: str = "092026", gstin: str | None = OWN) -> Any:
    b2b = [{"ctin": A, "inv": [d for d in documents if "inum" in d]}]
    cdnr = [{"ctin": A, "nt": [d for d in documents if "ntnum" in d]}]
    data = {"gstin": gstin, "rtnprd": rtnprd, "docdata": {"b2b": b2b, "cdnr": cdnr}}
    return stored(tag, "gstr2b", json.dumps({"data": data}).encode())


def reported(number: str, day: str, credit: int = 10, kind: str = "I", itcavl: str = "Y") -> dict[str, Any]:
    """An invoice (I), a credit note (C) or a debit note (D) as GSTR-2B has it."""
    of_kind = {"inum": number} if kind == "I" else {"ntnum": number, "typ": kind}
    amounts = {"txval": 100, "igst": credit, "cgst": 0, "sgst": 0, "cess": 0}
    return {**of_kind, "dt": day, "rev": "N", "itcavl": itcavl, **amounts}


def copy_of(tag: str, upload: Any) -> Any:
    return stored(tag, upload[0].doc_type, upload[1])


def told(settings: Settings, *uploads: Any, **how: Any) -> dict[str, Any]:
    made_from = draft(settings, list(uploads), **how)[0].made_from
    assert made_from is not None and list(made_from) == ["sales_register", "purchase_register", "gstr2b"]
    return made_from


def files(kind: dict[str, Any], *keys: str) -> dict[str, Any]:
    """Of each upload in ``files`` these keys; the one of them, if it is one."""
    return {
        x["document_id"]: x[keys[0]] if len(keys) == 1 else tuple(x[key] for key in keys)
        for x in kind["files"]
    }


def left_out(kind: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [(x["document_id"], x["reason"], x["same_as"]) for x in kind["left_out"]]


# -- the registers --------------------------------------------------------------------------------


def test_a_register_is_told_of_by_its_lines_in_the_period(settings: Settings) -> None:
    """Rule 4. A document is its type and number, in capitals or not, and of a purchase its supplier too; the lines of a sales
    register without a number are one. A credit note takes away. What is outside the period is summed apart, however large."""
    register = sales(
        "s",
        sold("S1", "02-09-2026"),
        sold("s1", "30-09-2026", "50.00"),
        sold("S1", "15-09-2026", "30.00", kind="Credit Note"),
        sold("S1", "15-09-2026", "7.00", kind="Debit Note"),
        cash("01-09-2026", "5.00"),
        cash("04-09-2026", "6.00"),
        sold("S1", "31-08-2026", MOST),
        sold("S9", "01-10-2026", MOST),
        sold("S8", "01-10-2026", "0.01", kind="Credit Note"),
    )
    of_purchases = books(
        "p",
        f"{A},ZZZ Steel,Invoice,P1,02-09-2026,29,100.00,1.00,2.00,4.00,8.00,115.00",
        bought("p1", "30-09-2026", "50.00"),
        bought("P1", "15-09-2026", "70.00", kind="Credit Note"),
        bought("P1", "03-09-2026", "1.50", gstin=B),
        bought("P9", "01-10-2026", "40.00", kind="Credit Note"),
    )
    made_from = told(settings, register, of_purchases)
    assert made_from["sales_register"] == {
        "files": [
            {
                "document_id": "s",
                "first_date": "2026-09-01",
                "last_date": "2026-09-30",
                "documents": 4,
                "lines": 6,
                "taxable_value": "138.00",
                "counted_on_another": None,
                "outside_period": {"lines": 3, "taxable_value": "1999999999999999.97"},
            }
        ],
        "left_out": [],
        "not_listed": 0,
    }
    assert made_from["purchase_register"] == {
        "files": [
            {
                "document_id": "p",
                "first_date": "2026-09-02",
                "last_date": "2026-09-30",
                "documents": 3,
                "lines": 4,
                "credit": "-3.50",
                "counted_on_another": None,
                "outside_period": {"lines": 1, "credit": "-40.00"},
            }
        ],
        "left_out": [],
        "not_listed": 0,
        "held": None,
    }


def test_a_number_of_two_financial_years_is_two_purchases_and_one_sale(settings: Settings) -> None:
    """Rule 4: a document is what it is where registers are compared."""
    days = ("31-03-2026", "01-04-2026")
    uploads = [sales("s", *(sold("1", day) for day in days)), books("p", *(bought("1", day) for day in days))]
    made_from = told(settings, *uploads, start=date(2026, 3, 1), end=date(2026, 4, 30))
    assert files(made_from["sales_register"], "documents", "lines") == {"s": (1, 2)}
    assert files(made_from["purchase_register"], "documents", "lines") == {"p": (2, 2)}


# -- what was left out ----------------------------------------------------------------------------


def test_why_a_register_is_left_out(settings: Settings) -> None:
    """Rule 5. Of a copy the dates of the whole file are given, like those of a register of another month, and the first one is
    named. Two shops can have the same file if it names no customer: then it is two registers. A file with the same lines and
    other bytes is no copy."""
    month = sales("month", sold("S1", "02-09-2026"), sold("S2", "31-08-2026"))
    august, till = sales("august", sold("S2", "31-08-2026")), sales("till", cash("30-09-2026"))
    saved_again = stored("saved-again", "sales_register", month[1].replace(b"\n", b"\r\n"))
    uploads = [
        month,
        august,
        copy_of("month-2", month),
        till,
        copy_of("till-2", till),
        copy_of("august-2", august),
    ]
    found = told(settings, *uploads, sales("empty"), copy_of("month-3", month), saved_again)["sales_register"]
    assert list(files(found, "lines")) == ["month", "till", "till-2", "saved-again"]
    assert left_out(found) == [
        ("august", "outside_period", None),
        ("month-2", "same_file", "month"),
        ("august-2", "outside_period", None),
        ("empty", "outside_period", None),
        ("month-3", "same_file", "month"),
    ]
    whole, other = ("2026-08-31", "2026-09-02"), ("2026-08-31", "2026-08-31")
    dates = [(x["first_date"], x["last_date"]) for x in found["left_out"]]
    assert dates == [other, whole, other, (None, None), whole]


def test_a_purchase_register_counts_once_whatever_is_in_it(settings: Settings) -> None:
    september, august = books("p", bought("P1", "02-09-2026")), books("august", bought("P1", "31-08-2026"))
    uploads = [august, september, copy_of("p-2", september), copy_of("august-2", august), books("empty")]
    found = told(settings, *uploads)["purchase_register"]
    assert files(found, "credit") == {"p": "10.00"}
    assert left_out(found) == [
        ("august", "outside_period", None),
        ("p-2", "same_file", "p"),
        ("august-2", "outside_period", None),
        ("empty", "outside_period", None),
    ]


def test_why_a_gstr2b_is_left_out(settings: Settings) -> None:
    """Rule 5. Of a copy of one that is left out the reason is the same. Two different ones for the month are both in the list."""
    own, delhi = gstr2b("own"), gstr2b("delhi", gstin=DELHI)
    other = gstr2b("other", reported("I1", "05-09-2026"))
    uploads = [
        gstr2b("none", gstin=None),
        own,
        delhi,
        copy_of("own-2", own),
        gstr2b("february", rtnprd="022028"),
    ]
    uploads += [other, copy_of("delhi-2", delhi), gstr2b("year-0", rtnprd="120000", gstin=DELHI)]
    found = told(settings, *uploads)["gstr2b"]
    september = ("2026-09-01", "2026-09-30")
    assert files(found, "first_date", "last_date") == {"own": september, "other": september}
    assert left_out(found) == [
        ("none", "other_gstin", None),
        ("delhi", "other_gstin", None),
        ("own-2", "same_file", "own"),
        ("february", "outside_period", None),
        ("delhi-2", "other_gstin", None),
        ("year-0", "outside_period", None),
    ]
    dates = [(x["first_date"], x["last_date"]) for x in found["left_out"]]
    assert dates[3] == ("2028-02-01", "2028-02-29") and dates[5] == ("0000-12-01", "0000-12-31")
    assert {*dates[:3], dates[4]} == {september}


def test_a_gstr2b_that_cannot_be_read_is_not_in_the_list(settings: Settings) -> None:
    """Rule 9, also if it says whose it is and for which month: a red flag names it. The documents of one that is not used are
    not looked at."""
    broken = reported("I1", "31-09-2026")
    uploads = [gstr2b("own", broken), gstr2b("august", broken, rtnprd="082026")]
    uploads += [gstr2b("delhi", broken, gstin=DELHI), stored("no-month", "gstr2b", b"{}")]
    result, _ = draft(settings, uploads)
    assert result.made_from is not None and result.unread == ("own", "no-month")
    found = result.made_from["gstr2b"]
    assert found["files"] == []
    assert left_out(found) == [("august", "outside_period", None), ("delhi", "other_gstin", None)]


def test_without_a_gstin_on_record_no_gstr2b_is_the_clients(settings: Settings) -> None:
    """The match uses none either, and ``missing`` says that there is no GSTIN."""
    found = told(settings, gstr2b("own"), gstr2b("none", gstin=None), gstin=None)["gstr2b"]
    assert (found["files"], left_out(found)) == (
        [],
        [("own", "other_gstin", None), ("none", "other_gstin", None)],
    )


def test_only_the_last_ten_are_listed_whatever_the_reasons(settings: Settings) -> None:
    month = books("p", bought("P1", "02-09-2026"))
    others = [
        copy_of(f"x{n}", month) if n % 3 == 0 else books(f"x{n}", bought(f"P{n}", "31-08-2026"))
        for n in range(12)
    ]
    found = told(settings, others[0], month, *others[1:])["purchase_register"]
    assert list(files(found, "lines")) == ["x0"]  # the first of its copies
    assert [x[0] for x in left_out(found)] == [f"x{n}" for n in range(2, 12)]
    assert (MOST_LEFT_OUT, found["not_listed"]) == (10, 2)


# -- what was counted on another register -----------------------------------------------------------

# Two parts, the whole, and a part once more. The second part is one document that comes to nothing.
SOLD = [
    sales("s1", sold("S1", "02-09-2026"), sold("S1", "03-09-2026", "5.00"), sold("S3", "03-09-2026", "7.00")),
    sales(
        "s",
        *(
            sold(*x)
            for x in (("s1", "02-09-2026"), ("S1", "03-09-2026", "5.00"), ("S3", "03-09-2026", "7.00"))
        ),
        sold("S2", "09-09-2026", "0.00"),
    ),
    sales("s2", sold("S2", "09-09-2026", "0.00")),
]
BOUGHT = [
    books("p1", bought("P1", "02-09-2026"), bought("P2", "03-09-2026", "3.00", kind="Credit Note")),
    books(
        "p",
        bought("P1", "02-09-2026"),
        bought("P2", "03-09-2026", "3.00", kind="Credit Note"),
        bought("P3", "09-09-2026"),
    ),
    books("p3", bought("P3", "09-09-2026")),
]
MATCHED = gstr2b(
    "g", reported("P1", "02-09-2026"), reported("P2", "03-09-2026", 3, "C"), reported("P3", "09-09-2026")
)
ON_ANOTHER_SALES = {
    "s1": None,
    "s": {"documents": 2, "taxable_value": "112.00"},
    "s2": {"documents": 1, "taxable_value": "0.00"},
}
ON_ANOTHER_BOOKS = {
    "p1": None,
    "p": {"documents": 2, "credit": "7.00"},
    "p3": {"documents": 1, "credit": "10.00"},
}
NOTHING_SALES, NOTHING_BOOKS = dict.fromkeys(ON_ANOTHER_SALES), dict.fromkeys(ON_ANOTHER_BOOKS)


def on_another(made_from: dict[str, Any], kind: str) -> dict[str, Any]:
    return files(made_from[kind], "counted_on_another")


def test_what_was_counted_on_an_earlier_register(settings: Settings) -> None:
    """Rules 4 and 6. The first register that has a document counts it, also if that is a part of the month."""
    made_from = told(settings, *SOLD, *BOUGHT, MATCHED)
    assert on_another(made_from, "sales_register") == ON_ANOTHER_SALES
    assert on_another(made_from, "purchase_register") == ON_ANOTHER_BOOKS
    assert made_from["purchase_register"]["held"] == {"documents": 0, "credit": "0.00"}
    made_from = told(settings, *SOLD[::-1], *BOUGHT[::-1], MATCHED)
    assert on_another(made_from, "sales_register") == {
        "s2": None,
        "s": {"documents": 1, "taxable_value": "0.00"},
        "s1": {"documents": 2, "taxable_value": "112.00"},
    }
    assert on_another(made_from, "purchase_register")["p1"] == {"documents": 2, "credit": "7.00"}


NOTE = {"kind": "Credit Note"}
EVERY_ROW = [
    sold(f"C{n}", "09-09-2026", supply=x, **NOTE)
    for n, x in enumerate(("Taxable", "Zero Rated", "Exempted", "Non-GST"))
]


def _without(
    case: str,
    *uploads: Any,
    sales: dict[str, Any] = ON_ANOTHER_SALES,
    books: dict[str, Any] = ON_ANOTHER_BOOKS,
) -> Any:
    return pytest.param(uploads, sales, books, id=case)


@pytest.mark.parametrize(
    ("uploads", "sales_say", "books_say"),
    [
        _without(
            "do-not-fit",
            *SOLD[:2],
            *BOUGHT[:2],
            MATCHED,
            sales={"s1": None, "s": None},
            books={"p1": None, "p": None},
        ),
        _without(
            "unread-sales",
            *SOLD,
            stored("bad", "sales_register", b"x"),
            *BOUGHT,
            MATCHED,
            sales=NOTHING_SALES,
        ),
        _without(
            "unread-books",
            *SOLD,
            *BOUGHT,
            stored("bad", "purchase_register", b"x"),
            MATCHED,
            books=NOTHING_BOOKS,
        ),
        _without("unread-2b", *SOLD, *BOUGHT, MATCHED, stored("bad", "gstr2b", b"x"), books=NOTHING_BOOKS),
        _without("no-2b", *SOLD, *BOUGHT, books=NOTHING_BOOKS),
        _without(
            "credit-note-in-doubt",
            *SOLD,
            *BOUGHT,
            gstr2b("g", reported("C9", "02-09-2026", kind="C")),
            books=NOTHING_BOOKS,
        ),
        _without(
            "ruling",
            *SOLD,
            *BOUGHT,
            gstr2b("g", reported("P1", "02-09-2026") | {"rev": "Y"}),
            books=NOTHING_BOOKS,
        ),
        _without(
            "no-row-of-3-1",
            *SOLD,
            sales("n", *EVERY_ROW),
            *BOUGHT,
            MATCHED,
            sales=NOTHING_SALES | {"n": None},
        ),
        _without(
            "one-row-unknown",
            *SOLD,
            sales("n", EVERY_ROW[0]),
            *BOUGHT,
            MATCHED,
            sales=ON_ANOTHER_SALES | {"n": None},
        ),
    ],
)
def test_nothing_is_counted_on_another_in_a_table_without_a_figure(
    settings: Settings, uploads: list[Any], sales_say: dict[str, Any], books_say: dict[str, Any]
) -> None:
    """Rule 7. Table 3.1 has four rows: while one of them has a figure, the registers were put together for it. Nor is anything
    said of what is held or not booked while 4(A)(5) has none (6), and a file that cannot be read is not there at all (9)."""
    result, figs = draft(settings, uploads)
    made_from = result.made_from
    assert made_from is not None and "bad" not in str(made_from)
    assert on_another(made_from, "sales_register") == sales_say
    assert on_another(made_from, "purchase_register") == books_say
    no_match = figs["4(A)(5).integrated_tax"].amount is None
    assert no_match is not any(books_say.values())
    assert [
        (made_from[a][b] is None) for a, b in (("purchase_register", "held"), ("gstr2b", "not_booked"))
    ] == [no_match] * 2


# -- what is held, and what is not booked ---------------------------------------------------------


def test_what_is_held_and_what_is_not_booked(settings: Settings) -> None:
    """Rule 6. Held is what a register has and the figure has not, whatever the match says of it: no such document in GSTR-2B, other
    amounts, no credit there, one line of two; and a credit note only in the books takes away. What has no credit is not held.
    Not booked are invoices and debit notes to take credit for, but for one that the note names, as it is booked in August."""
    register = books(
        "p",
        bought("OK", "02-09-2026", "100.00"),
        bought("ABSENT", "02-09-2026", "1.00"),
        bought("OTHER", "02-09-2026", "2.00"),
        bought("NO-CREDIT", "02-09-2026", "4.00"),
        bought("TWICE", "02-09-2026", "8.00"),
        bought("TWICE", "02-09-2026", "16.00"),
        bought("NOTE", "02-09-2026", "32.00", kind="Credit Note"),
        bought("EXEMPT", "02-09-2026", "0.00"),
        bought("LATE", "31-08-2026", "64.00"),
        bought("DIFFERS", "31-08-2026", "65.00"),
    )
    statement = gstr2b(
        "g",
        reported("OK", "02-09-2026", 100),
        reported("OTHER", "02-09-2026", 3),
        reported("NO-CREDIT", "02-09-2026", 4, itcavl="N"),
        reported("TWICE", "02-09-2026", 8),
        reported("LATE", "31-08-2026", 64),
        reported("DIFFERS", "31-08-2026", 128),
        reported("NEW", "02-09-2026", 256),
        reported("NEW-NOTE", "02-09-2026", 512, "D"),
        reported("NEW-N", "02-09-2026", 1024, itcavl="N"),
        reported("NEW-ZERO", "02-09-2026", 0),
        reported("NEW-CREDIT", "02-09-2026", 2048, "C", itcavl="N"),
    )
    result, figs = draft(settings, [register, statement])
    assert result.made_from is not None
    purchases = result.made_from["purchase_register"]
    assert figs["4(A)(5).integrated_tax"].amount == "108.00"
    assert purchases["held"] == {"documents": 5, "credit": "-9.00"}  # 1 + 2 + 4 + 16 - 32
    assert files(purchases, "documents", "credit") == {"p": (7, "99.00")}  # 108 - 9
    assert result.made_from["gstr2b"]["not_booked"] == {"documents": 3, "credit": "896.00"}  # 128 + 256 + 512


# -- how often a file is read ---------------------------------------------------------------------


@pytest.mark.parametrize("registers", ["fit", "do not fit"])
def test_no_file_is_read_again_for_it(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, registers: str
) -> None:
    """Each different file once, but one that two shops could have, and a GSTR-2B when something else stopped the match first: a
    draft looks at all of them then, to tell which cannot be read (ISS-0114). All that is as it was before there was a list."""
    till = sales("till", cash("30-09-2026"))
    uploads = [
        *SOLD,
        *BOUGHT[: 3 if registers == "fit" else 2],
        MATCHED,
        gstr2b("august", rtnprd="082026"),
        till,
    ]
    copies = [copy_of(f"{doc.id}-2", (doc, raw)) for doc, raw in uploads]
    read: Counter[str] = Counter()

    def counting(self: Stub, client_id: str, document_id: str) -> bytes | None:
        read[document_id] += 1
        return next(content for doc, content in self.docs if doc.id == document_id)

    monkeypatch.setattr(Stub, "document_content", counting)
    made_from = told(settings, *uploads, *copies)
    assert len(made_from["gstr2b"]["left_out"]) == 3
    gstr2bs = {"g": 1, "august": 1} | ({} if registers == "fit" else {"g-2": 1, "august-2": 1})
    others = {doc.id: 1 for doc, _ in uploads if doc.doc_type != "gstr2b"}
    assert read == others | gstr2bs | {"till-2": 1}


@pytest.mark.parametrize("bad", [(), (stored("bad", "gstr2b", b"x"),)], ids=["all-read", "one-unread"])
def test_a_period_without_a_rule_has_its_files_in_the_list(settings: Settings, bad: tuple[Any, ...]) -> None:
    """Somebody enters the amounts by hand, and from these files. Nothing was counted, held or not booked. A GSTR-2B that cannot
    be read is not there, and has no flag, as before: no figure needed it."""
    days = {"start": date(2017, 7, 1), "end": date(2017, 7, 31)}
    july = [
        stored(doc.id, doc.doc_type or "", raw.replace(b"-09-2026", b"-07-2017"))
        for doc, raw in (*SOLD, *BOUGHT)
    ]
    own = stored("g", "gstr2b", MATCHED[1].replace(b"-09-2026", b"-07-2017").replace(b"092026", b"072017"))
    others = [copy_of("g-2", own), copy_of("september", MATCHED), *bad]
    result, figs = draft(settings, [*july, own, *others], **days)
    made_from = result.made_from
    assert made_from is not None and {f.amount for f in figs.values()} == {None}
    assert on_another(made_from, "sales_register") == NOTHING_SALES
    assert on_another(made_from, "purchase_register") == NOTHING_BOOKS
    assert list(files(made_from["gstr2b"], "first_date")) == ["g"]
    assert left_out(made_from["gstr2b"]) == [("g-2", "same_file", "g"), ("september", "outside_period", None)]
    assert made_from["purchase_register"]["held"] is made_from["gstr2b"]["not_booked"] is None
    assert result.unread == () and flagged(figs, "document_not_read") == {}


# -- what is recorded, and what the return says ---------------------------------------------------


@pytest.fixture
def india(firm: Firm, monkeypatch: pytest.MonkeyPatch) -> Firm:  # noqa: F811
    """The firm of test_withdrawals.py, and a GSTR-3B is computed as it is."""
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), gstr3b.compute)
    return firm


def _recorded(india: Firm) -> list[tuple[str, str, str, dict[str, Any]]]:
    with india.factory() as s:
        rows = s.scalars(select(ReturnMadeFrom).order_by(ReturnMadeFrom.seq)).all()
        return [(r.tenant_id, r.return_id, r.task_id, r.made_from) for r in rows]


def test_each_draft_records_what_it_was_made_from_and_the_return_adds_the_times(india: Firm) -> None:
    """A draft that gives the same version has its own record. Nothing of it is on the task or in the content."""
    register = india.upload(SOLD[0][1])
    india.work()
    first, ret = india.draft()["id"], india.ret()
    august = india.upload(SOLD[0][1].replace(b"-09-2026", b"-08-2026"))
    india.work()
    assert india.ret()["made_from"] == ret["made_from"]
    second, again = india.draft()["id"], india.ret()
    assert again["version"] == ret["version"]
    records = _recorded(india)
    assert [r[:3] for r in records] == [("firm-a", ret["return_id"], task) for task in (first, second)]
    with india.factory() as s:
        uploaded = {d.id: f"{d.created_at.isoformat()}+00:00" for d in s.scalars(select(Document))}
        assert all("first_date" not in str(task.result) for task in s.scalars(select(Task)))
    for shown, (*_, recorded), ids in (
        (ret, records[0], [register]),
        (again, records[1], [register, august]),
    ):
        entries = [x for part in ("files", "left_out") for x in recorded["sales_register"][part]]
        assert [x["document_id"] for x in entries] == ids and "first_date" not in str(shown["content"])
        for x in entries:
            x["uploaded_at"] = uploaded[x["document_id"]]
        assert shown["made_from"] == recorded


def test_opening_a_return_reads_the_times_and_nothing_else_for_it(india: Firm) -> None:
    """One query for the record, and one for each 500 uploads in it, as a query takes only so many ids. Here they are 1,001. The
    last is another firm's, which no draft can name: nothing is told of it."""
    india.draft()
    ((_, return_id, _, made_from),) = _recorded(india)
    ids = [f"d{n}" for n in range(1001)]
    made_from["gstr2b"]["files"] = [{"document_id": i, "first_date": "2026-09-01"} for i in ids]
    whose = _by_an_old_worker(india)
    with india.factory.begin() as s:
        like = {"filename": "g.json", "content_type": "text/json", "source": "portal", "size": 1}
        whose_file = {"tenant_id": "firm-a", "client_id": "a-client"}
        s.add_all(Document(**like, **whose_file, id=i, sha256="1" * 64) for i in ids[:-1])
        whose_file = {"tenant_id": "firm-b", "client_id": "b-client"}
        s.add(Document(**like, **whose_file, id=ids[-1], sha256="1" * 64))
        s.add(ReturnMadeFrom(**whose, made_from=made_from))
    asked: list[str] = []
    engine = _engine(india.factory)

    def note(_conn: Any, _cursor: Any, sql: str, *_: Any) -> None:
        asked.append(sql)

    with india.factory() as s:
        ret = s.get_one(Return, return_id)
        current, _ = service.current_content(s, ret)
        event.listen(engine, "before_cursor_execute", note)
        _, shown = service.files_of(s, ret, current)
        event.remove(engine, "before_cursor_execute", note)
    assert shown is not None and [x["document_id"] for x in shown["gstr2b"]["files"]] == ids
    *times, foreign = [x["uploaded_at"] for x in shown["gstr2b"]["files"]]
    assert all(time.endswith("+00:00") for time in times) and foreign is None
    assert len(asked) == 1 + 3


def test_a_draft_that_is_recorded_while_a_return_is_opened_puts_no_file_in_two_places(
    india: Firm, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One that gives the same version: what the return says of the files is all of the one draft or all of the other."""
    india.upload(SOLD[0][1])
    india.work()
    india.draft()
    copy = india.upload(SOLD[0][1])
    india.work()

    def drafted_first(session: Session, *how: Any) -> Any:
        session.rollback()  # another transaction, as each statement has its own view on PostgreSQL
        india.draft()
        return later_documents(session, *how)

    with monkeypatch.context() as m, india.factory() as s:
        m.setattr(service, "later_documents", drafted_first)
        opened = service.return_view(s, s.scalars(select(Return)).one()).model_dump()
    now = india.ret()
    assert opened["version"] == now["version"]
    for shown, later, left in ((opened, [copy], []), (now, [], [copy])):
        assert [x["document_id"] for x in shown["later_documents"]] == later
        assert [x["document_id"] for x in shown["made_from"]["sales_register"]["left_out"]] == left


def test_after_a_draft_by_a_worker_that_keeps_no_record_nobody_knows(india: Firm) -> None:
    """What the draft before it was made from is not what the last one was."""
    india.draft()
    assert india.ret()["made_from"] is not None
    _by_an_old_worker(india)
    assert india.ret()["made_from"] is None


def test_nothing_changes_a_record(india: Firm) -> None:
    india.draft()
    before = _recorded(india)
    for change in (update(ReturnMadeFrom).values(made_from={}), delete(ReturnMadeFrom)):
        with pytest.raises(DatabaseError, match="append-only"), india.factory.begin() as s:
            s.execute(change)
    assert _recorded(india) == before != []
