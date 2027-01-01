"""GSTR-2B vs purchase register ITC match internals (ISS-0011): readers, matching, totals, unknowns.

The acceptance tests (tests/scenarios/in/test_itc_match_in.py) cover the golden figures; these pin
the edge cases around them with small synthetic documents (ZZZ-prefixed, not real GSTINs).
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
import tracemalloc
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from random import Random
from typing import Any

import pytest
from test_gstr3b import SALES, draft

import app
from app.agents.base import AgentContext
from app.config import Settings
from app.reconcile.gstr2b_documents import (
    Amounts,
    TaxDocument,
    UnreadableDocument,
    gstr2b_documents,
    own_gstin,
    read_gstr2b,
    read_purchase_register,
)
from app.reconcile.gstr2b_itc import (
    ALSO_IN_ANOTHER_MONTH,
    CREDIT_NOTE_FIX,
    LATE_CREDIT_NOTE_FIX,
    LINES_LEFT_FIX,
    LINES_WITHOUT_TAX_LEFT_FIX,
    ONLY_BOOKED_FIX,
    SEVERAL_LINES,
    SUGGESTED_FIX,
    WrittenDifferently,
    credit_notes_in_doubt,
    match,
    months,
    reconcile,
    totals,
)
from app.task_types import ReconcileRequested
from app.tenant_data import ClientFacts, DocumentInfo

HEADER = (
    "Supplier GSTIN,Supplier Name,Document Type,Document Number,Document Date,Place of Supply,"
    "Taxable Value,IGST,CGST,SGST,Cess,Total\n"
)
APP = Path(app.__file__).parent
A = "29ZZZCS1001A1ZG"
B = "27ZZZCM2002B1ZL"


def register_csv(*rows: str) -> bytes:
    return (HEADER + "".join(row + "\n" for row in rows)).encode()


OWN = "29ZZZFN4321K1ZH"  # the client's registration (synthetic)


def statement(rtnprd: str = "092026", gstin: str | None = OWN, **docdata: Any) -> bytes:
    data: dict[str, Any] = {"gstin": gstin, "rtnprd": rtnprd, "docdata": docdata}
    if gstin is None:
        del data["gstin"]
    return json.dumps({"data": data}).encode()


def inv(number: str, **kw: Any) -> dict[str, Any]:
    base = {"inum": number, "dt": "05-09-2026", "rev": "N", "itcavl": "Y", "txval": 1000, "igst": 0}
    return base | {"cgst": 90, "sgst": 90, "cess": 0} | kw


def doc(
    number: str,
    gstin: str = A,
    taxable: str = "1000.00",
    igst: str = "0.00",
    cgst: str = "90.00",
    kind: str = "invoice",
    day: int = 5,
    locator: str = "line:2",
    itc_available: bool = True,
) -> TaxDocument:
    d = Decimal
    return TaxDocument(
        gstin=gstin,
        number=number,
        document_type=kind,  # type: ignore[arg-type]
        date=date(2026, 9, day),
        amounts=Amounts(d(taxable), d(igst), d(cgst), d(cgst), d("0.00")),
        document_id="doc",
        locator=locator,
        itc_available=itc_available,
    )


# -- Purchase register ----------------------------------------------------------------------------


def test_register_rows_have_physical_line_locators_and_types() -> None:
    raw = register_csv(
        f"{A},ZZZ Steel,Invoice,SS/1,05-09-2026,29,100000.00,0.00,9000.00,9000.00,0.00,118000.00",
        "",
        f'{A},"ZZZ Steel\nUnit 2",Credit Note,SS/CN/1,20-09-2026,29,10000,0,900.5,900.5,0,11801.00',
        f"{B.lower()},ZZZ Tools,Invoice, MT-1 ,08-09-2026,29,250000.00,45000.00,0.00,0.00,0.00,295000.00",
    )
    rows = read_purchase_register(raw, "reg-1")
    assert [(r.locator, r.document_type, r.number, r.gstin) for r in rows] == [
        ("line:2", "invoice", "SS/1", A),
        ("line:4", "credit_note", "SS/CN/1", A),  # its quoted name spans lines 4-5
        ("line:6", "invoice", "MT-1", B),
    ]
    assert rows[1].amounts.cgst == Decimal("900.50") and str(rows[1].amounts.taxable_value) == "10000.00"
    assert rows[1].signed_itc == Decimal("-1801.00")
    assert rows[0].document_id == "reg-1" and rows[0].date == date(2026, 9, 5)


@pytest.mark.parametrize(
    ("row", "where"),
    [
        (f"{A},X,Bill of Entry,N1,05-09-2026,29,1.00,0,0,0,0,1.00", "line 2"),
        (f"{A},X,Invoice,N1,31-09-2026,29,1.00,0,0,0,0,1.00", "line 2"),
        (f"{A},X,Invoice,N1,2026-09-05,29,1.00,0,0,0,0,1.00", "line 2"),
        (f'{A},X,Invoice,N1,05-09-2026,29,"1,000.00",0,0,0,0,1.00', "line 2"),
        (f"{A},X,Invoice,N1,05-09-2026,29,-1.00,0,0,0,0,1.00", "line 2"),
        (f"{A},X,Invoice,N1,05-09-2026,29,1.001,0,0,0,0,1.00", "line 2"),
        ("ZZZ,X,Invoice,N1,05-09-2026,29,1.00,0,0,0,0,1.00", "line 2"),
        (f"{A},X,Invoice,,05-09-2026,29,1.00,0,0,0,0,1.00", "line 2"),
        (f"{A},X,Invoice,N1,05-09-2026,29,1.00,0,0,0,0", "line 2"),
    ],
)
def test_a_malformed_register_row_makes_the_document_unreadable(row: str, where: str) -> None:
    with pytest.raises(UnreadableDocument, match=where) as caught:
        read_purchase_register(register_csv(row), "reg")
    assert "N1" not in str(caught.value)  # the message never quotes the document


@pytest.mark.parametrize("raw", [b"Date,Narration\n", b"\xff\xfe\x00", b"", HEADER.encode() + b'"unclosed\n'])
def test_a_file_that_is_not_a_register_is_unreadable(raw: bytes) -> None:
    with pytest.raises(UnreadableDocument):
        read_purchase_register(raw, "reg")


# -- GSTR-2B --------------------------------------------------------------------------------------


def test_gstr2b_documents_are_exact_decimals_with_json_pointers() -> None:
    raw = statement(
        b2b=[
            {"ctin": A, "inv": [inv("I1")]},
            {"ctin": B, "inv": [inv("I2"), inv("I3", txval=13245.6, itcavl="N")]},
        ],
        cdnr=[{"ctin": A, "nt": [{"ntnum": "CN1", "typ": "C"} | inv("CN1")]}],
        b2ba=[],
        impg=[],
    )
    parsed = read_gstr2b(raw)
    assert (parsed.year, parsed.month, parsed.rtnprd) == (2026, 9, "092026")
    found = gstr2b_documents(parsed, "g1")
    docs = found.to_match
    assert found.set_aside == []
    assert [(d.locator, d.number, d.document_type, d.gstin, d.itc_available) for d in docs] == [
        ("/data/docdata/b2b/0/inv/0", "I1", "invoice", A, True),
        ("/data/docdata/b2b/1/inv/0", "I2", "invoice", B, True),
        ("/data/docdata/b2b/1/inv/1", "I3", "invoice", B, False),
        ("/data/docdata/cdnr/0/nt/0", "CN1", "credit_note", A, True),
    ]
    assert str(docs[2].amounts.taxable_value) == "13245.60"


@pytest.mark.parametrize(
    "docdata",
    [
        {"b2b": [{"ctin": A, "inv": [inv("I1", cgst=True)]}]},
        {"b2b": [{"ctin": A, "inv": [inv("I1", cgst=9.001)]}]},
        {"b2b": [{"ctin": A, "inv": [inv("I1", cgst=-9)]}]},
        {"b2b": [{"ctin": A, "inv": [inv("I1", cgst="9.00")]}]},
        {"b2b": [{"ctin": A, "inv": [inv("I1", cgst=1e20)]}]},
        {"b2b": [{"ctin": A, "inv": [{k: v for k, v in inv("I1").items() if k != "cess"}]}]},
        {"b2b": [{"ctin": A, "inv": [inv("I1", itcavl="T")]}]},
        {"b2b": [{"ctin": A, "inv": [inv("I1", dt="2026-09-05")]}]},
        {"b2b": [{"ctin": "29ZZZ", "inv": [inv("I1")]}]},
        {"b2b": [{"ctin": A, "inv": [inv("")]}]},
        {"b2b": [{"ctin": A, "inv": "I1"}]},
        {"b2b": ["supplier"]},
        {"b2b": [{"ctin": A, "inv": ["I1"]}]},
        {"cdnr": [{"ctin": A, "nt": [{"ntnum": "D1", "typ": "R"} | inv("D1")]}]},
        {"cdnr": [{"ctin": A, "nt": [{"ntnum": "D1", "typ": ["D"]} | inv("D1")]}]},
        {"isd": [{"ctin": A}]},
    ],
)
def test_gstr2b_documents_outside_the_supported_shape_are_unreadable(docdata: dict[str, Any]) -> None:
    with pytest.raises(UnreadableDocument, match=r"^/data/docdata"):
        gstr2b_documents(read_gstr2b(statement(**docdata)), "g1")


@pytest.mark.parametrize(
    "raw",
    [
        b"{",
        b'{"data": {"rtnprd": "132026", "docdata": {}}}',
        b'{"data": {"rtnprd": 92026, "docdata": {}}}',
        b'{"data": {"rtnprd": "092026", "docdata": []}}',
        b'{"data": {"rtnprd": "092026", "docdata": {"b2b": [{"ctin": "x", "inv": [{"txval": NaN}]}]}}}',
        b"[]",
    ],
)
def test_a_file_that_is_not_a_gstr2b_is_unreadable(raw: bytes) -> None:
    with pytest.raises(UnreadableDocument):
        read_gstr2b(raw)


def test_json_minus_zero_is_zero() -> None:
    found = gstr2b_documents(read_gstr2b(statement(b2b=[{"ctin": A, "inv": [inv("I1", igst=-0.0)]}])), "g")
    assert str(found.to_match[0].amounts.igst) == "0.00"


# -- Matching and totals --------------------------------------------------------------------------


def categories(pairs: list[Any]) -> list[tuple[str, str, str]]:
    return [(p.category, p.document.number, f"{p.amount:.2f}") for p in pairs]


def test_match_categories_amounts_and_order() -> None:
    register = [
        doc("M1", locator="line:2"),
        doc("AM", taxable="1000.00", cgst="90.00", locator="line:3"),
        doc("CN", kind="credit_note", cgst="10.00", locator="line:4"),
        doc("GM", gstin=B, igst="180.00", cgst="0.00", locator="line:5"),
        doc("R1", locator="line:6"),
    ]
    gstr2b = [
        doc("G1", locator="/0"),
        doc("CN", kind="credit_note", cgst="10.00", locator="/1"),
        doc("AM", taxable="1100.00", cgst="99.00", locator="/2"),
        doc("GM", gstin=A, locator="/3"),
        doc("M1", locator="/4"),
    ]
    assert categories(match(register, gstr2b)) == [
        ("matched", "M1", "180.00"),
        ("amount_mismatch", "AM", "18.00"),
        ("matched", "CN", "-20.00"),
        ("gstin_mismatch", "GM", "180.00"),
        ("missing_in_gstr2b", "R1", "180.00"),
        ("missing_in_register", "G1", "180.00"),
    ]


def test_an_invoice_and_a_credit_note_with_one_number_never_pair() -> None:
    pairs = match([doc("N1")], [doc("N1", kind="credit_note", locator="/0")])
    assert categories(pairs) == [
        ("missing_in_gstr2b", "N1", "180.00"),
        ("missing_in_register", "N1", "-180.00"),
    ]


def test_a_credit_note_amount_mismatch_is_its_effect_on_itc() -> None:
    pairs = match(
        [doc("CN", kind="credit_note", cgst="10.00")], [doc("CN", kind="credit_note", cgst="15.00")]
    )
    assert categories(pairs) == [("amount_mismatch", "CN", "-10.00")]


def test_a_debit_note_counts_like_an_invoice_and_is_another_document_than_one() -> None:
    register = [
        doc("N1"),
        doc("N1", kind="debit_note", cgst="10.00"),
        doc("D2", kind="debit_note", cgst="5.00"),
    ]
    gstr2b = [
        doc("N1", kind="debit_note", cgst="10.00"),
        doc("D2", kind="debit_note", cgst="7.00"),
        doc("N1"),
    ]
    pairs = match(register, gstr2b)
    assert [(p.document.document_type, *c) for p, c in zip(pairs, categories(pairs), strict=True)] == [
        ("invoice", "matched", "N1", "180.00"),
        ("debit_note", "matched", "N1", "20.00"),
        ("debit_note", "amount_mismatch", "D2", "4.00"),
    ]
    got = totals(register, gstr2b, pairs)
    assert {name: heads["total"] for name, heads in got.items()} == {
        "register_itc": "210.00",
        "gstr2b_itc": "214.00",
        "eligible_itc": "200.00",
        "itc_on_hold": "10.00",
    }


def test_ambiguous_pairings_are_never_guessed() -> None:
    # two different-value GSTR-2B documents for one register key: not an amount mismatch
    pairs = match([doc("N1")], [doc("N1", cgst="1.00", locator="/0"), doc("N1", cgst="2.00", locator="/1")])
    assert [p.category for p in pairs] == ["missing_in_gstr2b", "missing_in_register", "missing_in_register"]
    # two possible GSTIN-mismatch partners: neither is chosen
    other = "33ZZZFK3003C1ZJ"
    pairs = match([doc("N2")], [doc("N2", gstin=B, locator="/0"), doc("N2", gstin=other, locator="/1")])
    assert [p.category for p in pairs] == ["missing_in_gstr2b", "missing_in_register", "missing_in_register"]


def test_a_duplicate_register_row_is_missing_in_gstr2b_not_matched_twice() -> None:
    pairs = match([doc("N1", locator="line:2"), doc("N1", locator="line:3")], [doc("N1", locator="/0")])
    assert [(p.category, p.document.locator) for p in pairs] == [
        ("matched", "line:2"),
        ("missing_in_gstr2b", "line:3"),
    ]


def test_totals_count_only_exact_matches_with_itc_available_as_eligible() -> None:
    register = [doc("Y1"), doc("N1"), doc("CN", kind="credit_note", cgst="10.00"), doc("R1", igst="5.00")]
    gstr2b = [doc("Y1"), doc("N1", itc_available=False), doc("CN", kind="credit_note", cgst="10.00")]
    got = totals(register, gstr2b, match(register, gstr2b))
    assert got == {
        "register_itc": {
            "igst": "5.00",
            "cgst": "260.00",
            "sgst": "260.00",
            "cess": "0.00",
            "total": "525.00",
        },
        "gstr2b_itc": {"igst": "0.00", "cgst": "80.00", "sgst": "80.00", "cess": "0.00", "total": "160.00"},
        "eligible_itc": {"igst": "0.00", "cgst": "80.00", "sgst": "80.00", "cess": "0.00", "total": "160.00"},
        "itc_on_hold": {
            "igst": "5.00",
            "cgst": "180.00",
            "sgst": "180.00",
            "cess": "0.00",
            "total": "365.00",
        },
    }


def test_months_overlapping_a_period() -> None:
    assert months(date(2026, 9, 1), date(2026, 9, 30)) == [(2026, 9)]
    assert months(date(2026, 11, 15), date(2027, 2, 1)) == [(2026, 11), (2026, 12), (2027, 1), (2027, 2)]


# -- The handler: inputs read through ctx.data -----------------------------------------------------


@dataclass
class Stub:
    """A stand-in for the firm-scoped TenantReader: one client and its stored documents."""

    docs: list[tuple[DocumentInfo, bytes | None]]
    has_client: bool = True
    registration_id: str | None = OWN  # the GSTIN statement() is generated for (ISS-0014)

    def client(self, client_id: str) -> ClientFacts | None:
        return ClientFacts(client_id, "in", None, self.registration_id) if self.has_client else None

    def documents(self, client_id: str) -> list[DocumentInfo]:
        return [d for d, _ in self.docs]

    def document_content(self, client_id: str, document_id: str) -> bytes | None:
        return next(content for d, content in self.docs if d.id == document_id)


def stored(doc_id: str, doc_type: str | None, content: bytes | None) -> tuple[DocumentInfo, bytes | None]:
    sha = hashlib.sha256(content or doc_id.encode()).hexdigest()
    info = DocumentInfo(
        doc_id, "c1", f"{doc_id}.bin", "text/plain", len(content or b""), sha, "portal", doc_type
    )
    return info, content


def run(
    settings: Settings,
    docs: list[tuple[DocumentInfo, bytes | None]],
    start: str = "2026-09-01",
    end: str = "2026-09-30",
    **kw: Any,
) -> Any:
    ctx = AgentContext("firm-a", "t1", settings, Stub(docs, **kw))  # type: ignore[arg-type]
    payload = ReconcileRequested(client_id="c1", kind="gstr2b_itc", period_start=start, period_end=end)  # type: ignore[arg-type]
    return reconcile(ctx, payload)


REGISTER = register_csv(f"{A},ZZZ Steel,Invoice,I1,05-09-2026,29,1000.00,0.00,90.00,90.00,0.00,1180.00")
GSTR2B = statement(b2b=[{"ctin": A, "inv": [inv("I1")]}])


def test_an_exact_match_is_ok_with_lineage_into_both_documents(settings: Settings) -> None:
    result = run(settings, [stored("r", "purchase_register", REGISTER), stored("g", "gstr2b", GSTR2B)])
    assert result.outcome == "ok", result.summary
    assert result.data["matched"][0]["lineage"] == [
        {"document_id": "r", "locator": "line:2"},
        {"document_id": "g", "locator": "/data/docdata/b2b/0/inv/0"},
    ]
    assert (result.data["matched_count"], result.data["mismatches"]) == (1, [])
    assert result.data["totals"]["eligible_itc"]["total"] == "180.00"
    assert result.data["period"] == "2026-09-01/2026-09-30"


def test_unclassified_other_type_and_reuploaded_documents_are_handled(settings: Settings) -> None:
    docs = [
        stored("r", "purchase_register", REGISTER),
        stored("r-again", "purchase_register", REGISTER),  # same bytes: the same document
        stored("pending", None, REGISTER),  # not classified yet: not used
        stored("bank", "bank_statement", b"x"),
        stored("g", "gstr2b", GSTR2B),
    ]
    result = run(settings, docs)
    assert (result.outcome, result.data["matched_count"], result.data["mismatches"]) == ("ok", 1, [])


def test_unknown_client(settings: Settings) -> None:
    result = run(settings, [], has_client=False)
    assert (result.outcome, result.missing) == ("unknown", ["client"])


def test_both_documents_missing_are_both_named(settings: Settings) -> None:
    result = run(settings, [])
    assert (result.outcome, result.missing) == ("unknown", ["document.purchase_register", "document.gstr2b"])


def test_a_register_with_no_row_in_the_period_is_missing(settings: Settings) -> None:
    result = run(
        settings,
        [stored("r", "purchase_register", REGISTER), stored("g", "gstr2b", statement("102026"))],
        "2026-10-01",
        "2026-10-31",
    )
    assert (result.outcome, result.missing) == ("unknown", ["document.purchase_register"])


def test_every_month_of_the_period_needs_its_gstr2b(settings: Settings) -> None:
    docs = [stored("r", "purchase_register", REGISTER), stored("g", "gstr2b", GSTR2B)]
    result = run(settings, docs, "2026-07-01", "2026-09-30")
    assert (result.outcome, result.missing) == ("unknown", ["document.gstr2b"])
    assert "07/2026, 08/2026" in result.summary


def test_two_different_statements_for_one_month_are_not_chosen_between(settings: Settings) -> None:
    other = statement(b2b=[{"ctin": A, "inv": [inv("I1", cgst=91, sgst=91)]}])
    docs = [
        stored("r", "purchase_register", REGISTER),
        stored("g1", "gstr2b", GSTR2B),
        stored("g2", "gstr2b", other),
    ]
    result = run(settings, docs)
    assert (result.outcome, result.missing) == ("unknown", ["document:g1", "document:g2"])


@pytest.mark.parametrize(
    "docs",
    [
        [stored("bad", "purchase_register", b"not,a,register\n"), stored("g", "gstr2b", GSTR2B)],
        [stored("r", "purchase_register", REGISTER), stored("bad", "gstr2b", b"{")],
        [stored("r", "purchase_register", REGISTER), stored("bad", "gstr2b", statement(isd=[{"ctin": A}]))],
        [stored("r", "purchase_register", REGISTER), stored("bad", "gstr2b", None)],
    ],
)
def test_an_unreadable_document_makes_the_run_unknown(settings: Settings, docs: list[Any]) -> None:
    result = run(settings, docs)
    assert (result.outcome, result.missing, result.data) == ("unknown", ["document:bad"], {})


def test_an_unreadable_gstr2b_of_another_month_still_counts(settings: Settings) -> None:
    """Its month cannot be known, so it might be this period's: unknown, never ignored."""
    docs = [
        stored("r", "purchase_register", REGISTER),
        stored("g", "gstr2b", GSTR2B),
        stored("bad", "gstr2b", b"[]"),
    ]
    assert run(settings, docs).missing == ["document:bad"]


def test_a_malformed_document_of_a_month_outside_the_period_is_not_read(settings: Settings) -> None:
    october = statement("102026", isd=[{"ctin": A}])
    docs = [
        stored("r", "purchase_register", REGISTER),
        stored("g", "gstr2b", GSTR2B),
        stored("oct", "gstr2b", october),
    ]
    assert run(settings, docs).outcome == "ok"


# -- ISS-0014: only the client's own GSTR-2B is used ----------------------------------------------

SISTER = "29ZZZFN4322L1ZE"  # another registration (synthetic)


@pytest.mark.parametrize(
    ("value", "found"),
    [
        (OWN, OWN),
        (f"  {OWN.lower()}\n", OWN),
        (None, None),
        ("", None),
        ("   ", None),
        (OWN[:-1], None),
        (OWN + "X", None),
        ("29-ZZZFN4321K1Z", None),
        (29, None),
        (["29ZZZFN4321K1ZH"], None),
    ],
)
def test_own_gstin_is_trimmed_upper_cased_or_none(value: Any, found: str | None) -> None:
    assert own_gstin(value) == found


def test_the_statement_gstin_is_read_and_absent_is_none() -> None:
    assert read_gstr2b(statement(gstin=f" {SISTER.lower()} ")).gstin == SISTER
    assert read_gstr2b(statement(gstin=None)).gstin is None
    assert read_gstr2b(statement(gstin=12)).gstin is None  # type: ignore[arg-type]


@pytest.mark.parametrize("gstin", [SISTER, None, "", "not a gstin"])
def test_a_statement_not_of_the_clients_gstin_is_not_used(settings: Settings, gstin: str | None) -> None:
    other = statement(gstin=gstin, b2b=[{"ctin": A, "inv": [inv("I1")]}])
    result = run(settings, [stored("r", "purchase_register", REGISTER), stored("other", "gstr2b", other)])
    assert (result.outcome, result.missing, result.data) == ("unknown", ["document.gstr2b"], {})
    assert "1 GSTR-2B statement(s)" in result.summary


def test_another_gstins_statement_beside_the_clients_own_is_not_a_duplicate(settings: Settings) -> None:
    sister = statement(gstin=SISTER, b2b=[{"ctin": A, "inv": [inv("I1", cgst=91, sgst=91)]}])
    docs = [
        stored("r", "purchase_register", REGISTER),
        stored("sister", "gstr2b", sister),
        stored("g", "gstr2b", GSTR2B),
    ]
    result = run(settings, docs)
    assert result.outcome == "ok", result.summary
    assert (result.data["matched_count"], result.data["mismatches"]) == (1, [])
    assert "sister" not in str(result.data)
    assert result.data["totals"]["gstr2b_itc"]["total"] == "180.00"
    assert "1 GSTR-2B statement(s)" in result.summary


def test_registration_and_statement_gstin_compare_after_trimming_and_upper_casing(
    settings: Settings,
) -> None:
    raw = statement(gstin=OWN.lower(), b2b=[{"ctin": A, "inv": [inv("I1")]}])
    docs = [stored("r", "purchase_register", REGISTER), stored("g", "gstr2b", raw)]
    result = run(settings, docs, registration_id=f" {OWN.lower()} ")
    assert result.outcome == "ok", result.summary
    assert "not used" not in result.summary


def test_another_gstins_statement_outside_the_period_is_not_mentioned(settings: Settings) -> None:
    october = statement("102026", gstin=SISTER)
    docs = [
        stored("r", "purchase_register", REGISTER),
        stored("g", "gstr2b", GSTR2B),
        stored("o", "gstr2b", october),
    ]
    result = run(settings, docs)
    assert result.outcome == "ok" and "not used" not in result.summary


@pytest.mark.parametrize("registration_id", [None, "", "  ", "45900000029"])
def test_a_client_without_a_gstin_on_record_is_unknown(
    settings: Settings, registration_id: str | None
) -> None:
    docs = [stored("r", "purchase_register", REGISTER), stored("g", "gstr2b", GSTR2B)]
    result = run(settings, docs, registration_id=registration_id)
    assert (result.outcome, result.missing, result.data) == ("unknown", ["client.registration_id"], {})


def test_without_a_gstin_on_record_every_gap_is_named(settings: Settings) -> None:
    result = run(settings, [], registration_id=None)
    assert result.missing == ["client.registration_id", "document.purchase_register"]


def test_without_a_gstin_on_record_an_unreadable_statement_is_still_named(settings: Settings) -> None:
    docs = [stored("r", "purchase_register", REGISTER), stored("bad", "gstr2b", b"[]")]
    assert run(settings, docs, registration_id=None).missing == ["document:bad"]


# -- ISS-0063: several purchase registers ----------------------------------------------------------

ROW_1 = f"{A},ZZZ Steel,Invoice,I1,05-09-2026,29,1000.00,0.00,90.00,90.00,0.00,1180.00"
ROW_2 = f"{B},ZZZ Tools,Invoice,I2,06-09-2026,29,500.00,90.00,0.00,0.00,0.00,590.00"
BOTH_2B = statement(
    b2b=[
        {"ctin": A, "inv": [inv("I1")]},
        {"ctin": B, "inv": [inv("I2", dt="06-09-2026", txval=500, igst=90, cgst=0, sgst=0)]},
    ]
)


def registers(*contents: bytes) -> list[tuple[DocumentInfo, bytes | None]]:
    """The contents uploaded in order as r1, r2, ..., then the GSTR-2B with I1 and I2."""
    uploads = [stored(f"r{n}", "purchase_register", raw) for n, raw in enumerate(contents, start=1)]
    return [*uploads, stored("g", "gstr2b", BOTH_2B)]


def refs(*rows: str) -> list[dict[str, str]]:
    return [{"document_id": doc_id, "locator": f"line:{n}"} for doc_id, n in (r.split(":") for r in rows)]


def test_a_repeated_register_is_counted_once_and_said_so(settings: Settings) -> None:
    result = run(settings, registers(register_csv(ROW_1), register_csv(ROW_2, ROW_1), register_csv(ROW_2)))
    assert (result.outcome, result.missing) == ("ok", [])
    assert result.data["totals"]["register_itc"]["total"] == "270.00"
    assert result.data["totals"]["eligible_itc"]["total"] == "270.00"
    assert [m["lineage"][0] for m in result.data["matched"]] == refs("r1:2", "r2:2")
    (finding,) = result.data["register_findings"]
    assert (finding["finding"], finding["lineage"]) == ("repeated_documents", refs("r2:3", "r3:2"))
    assert "A purchase register was repeated: 2 row(s)" in result.summary


def test_one_register_or_separate_ones_leave_nothing_to_say(settings: Settings) -> None:
    for contents in ([register_csv(ROW_1, ROW_2)], [register_csv(ROW_1), register_csv(ROW_2)]):
        result = run(settings, registers(*contents))
        assert (result.outcome, result.data["register_findings"]) == ("ok", [])
        assert result.data["totals"]["register_itc"]["total"] == "270.00"
        assert "repeated" not in result.summary


def test_registers_that_disagree_are_unknown_with_the_findings_only(settings: Settings) -> None:
    corrected = ROW_1.replace("1000.00", "1100.00")
    contents = [register_csv(ROW_1, ROW_2), register_csv(ROW_2, ROW_1), register_csv(corrected)]
    result = run(settings, registers(*contents))
    assert (result.outcome, result.missing) == ("unknown", ["document:r1", "document:r2", "document:r3"])
    assert list(result.data) == ["register_findings"]
    differs, lacking = result.data["register_findings"]
    assert {k: v for k, v in differs.items() if k != "suggested_fix"} == {
        "finding": "document_differs",
        "gstin": A,
        "document_type": "invoice",
        "document_number": "I1",
        "lineage": refs("r1:2", "r2:3", "r3:2"),
    }
    assert (lacking["finding"], lacking["lineage"]) == ("not_on_every_register", refs("r1:3", "r2:2"))
    assert differs["suggested_fix"] and lacking["suggested_fix"]
    assert "3 of the client's purchase registers for the period disagree" in result.summary
    assert A not in result.summary and "I1" not in result.summary


def test_an_extension_is_unknown_in_whatever_order_and_however_often_the_files_come(
    settings: Settings,
) -> None:
    """ISS-0115: until it was built, the longer one counted if the last file uploaded was not the shorter. ``missing`` names
    the first upload of each."""
    first, extended = register_csv(ROW_1), register_csv(ROW_1, ROW_2)
    for contents, missing, longer in (
        ([first, extended], ["document:r1", "document:r2"], "r2:3"),
        ([extended, first], ["document:r1", "document:r2"], "r1:3"),
        ([first, extended, first], ["document:r1", "document:r2"], "r2:3"),
        ([first, first, extended], ["document:r1", "document:r3"], "r3:3"),
    ):
        result = run(settings, registers(*contents))
        assert (result.outcome, result.missing) == ("unknown", missing)
        assert [f["lineage"] for f in result.data["register_findings"]] == [refs(longer)]
        assert result.documents_used == tuple(f"r{n}" for n in range(1, len(contents) + 1))


def test_a_register_that_dates_a_row_outside_the_period_lacks_it(settings: Settings) -> None:
    moved = register_csv(ROW_1, ROW_2.replace("06-09-2026", "01-10-2026"))
    result = run(settings, registers(register_csv(ROW_1, ROW_2), moved))
    assert result.outcome == "unknown"
    assert [f["finding"] for f in result.data["register_findings"]] == ["not_on_every_register"]


def test_an_unreadable_row_outside_the_period_still_makes_the_run_unknown(settings: Settings) -> None:
    bad = register_csv(ROW_1, ROW_2.replace("06-09-2026", "06-08-2026").replace("500.00", "5OO"))
    result = run(settings, registers(register_csv(ROW_1, ROW_2), bad))
    assert (result.outcome, result.missing, result.data) == ("unknown", ["document:r2"], {})


# -- ISS-0062: what a match used though it has no line of it to cite ------------------------------


def test_the_periods_own_gstr2b_is_used_even_when_it_has_no_document(settings: Settings) -> None:
    docs = [
        stored("r", "purchase_register", REGISTER),
        stored("aug-r", "purchase_register", REGISTER.replace(b"05-09-2026", b"05-08-2026")),
        stored("empty", "gstr2b", statement()),
        stored("aug", "gstr2b", statement("082026")),
        stored("not-own", "gstr2b", statement(gstin="27ZZZFN4321K1ZL")),
    ]
    result = run(settings, docs)
    assert result.outcome == "ok", result.summary
    assert result.documents_used == ("empty", "r")  # not those of another month or registration


def test_every_upload_of_a_disputed_register_is_a_reason_it_is_disputed(settings: Settings) -> None:
    two = register_csv(
        f"{A},ZZZ Steel,Invoice,I1,05-09-2026,29,1000.00,0.00,90.00,90.00,0.00,1180.00",
        f"{A},ZZZ Steel,Invoice,I2,06-09-2026,29,1000.00,0.00,90.00,90.00,0.00,1180.00",
    )
    # The short register lacks I2. It is there twice, so it is gone only when both uploads are.
    s1, longer, s2 = (
        stored(n, "purchase_register", c) for n, c in (("s1", REGISTER), ("l", two), ("s2", REGISTER))
    )
    gstr2b = stored("g", "gstr2b", GSTR2B)
    result = run(settings, [s1, longer, s2, gstr2b])
    assert set(result.missing) == {"document:s1", "document:l"}
    assert set(result.documents_used) == {"s1", "s2", "l"}
    assert run(settings, [longer, s2, gstr2b]).outcome == "unknown"
    assert run(settings, [longer, gstr2b]).outcome == run(settings, [s1, s2, gstr2b]).outcome == "ok"


def test_two_gstr2bs_for_a_month_say_that_one_can_be_withdrawn(settings: Settings) -> None:
    docs = [stored("g1", "gstr2b", GSTR2B), stored("g2", "gstr2b", statement())]
    result = run(settings, [stored("r", "purchase_register", REGISTER), *docs])
    assert set(result.missing) == {"document:g1", "document:g2"}
    assert "partner or manager can withdraw" in result.summary


# -- ISS-0013: debit notes, and documents set aside for a CA's ruling ------------------------------

Docs = list[tuple[DocumentInfo, bytes | None]]
RCM, AMENDED = "ruling.gstr2b_reverse_charge", "ruling.gstr2b_amendments"
ISD, IMPORTS = "ruling.gstr2b_isd", "ruling.gstr2b_imports"
SEE = "see not_matched"


def note(number: str, typ: str = "C", **kw: Any) -> dict[str, Any]:
    return {"ntnum": number, "typ": typ} | {k: v for k, v in inv(number).items() if k != "inum"} | kw


def b2b(*items: dict[str, Any], gstin: str = A) -> list[dict[str, Any]]:
    return [{"ctin": gstin, "inv": list(items)}]


def cdnr(*items: dict[str, Any], gstin: str = A) -> list[dict[str, Any]]:
    return [{"ctin": gstin, "nt": list(items)}]


# One document of each section that is always set aside: number N1 of supplier A (an import names none).
SET_ASIDE_SECTIONS: dict[str, tuple[list[dict[str, Any]], str, str, str]] = {
    "b2ba": (b2b(inv("N1", oinum="N1")), "amendment", AMENDED, "/data/docdata/b2ba/0/inv/0"),
    "cdnra": (cdnr(note("N1", ontnum="N1")), "amendment", AMENDED, "/data/docdata/cdnra/0/nt/0"),
    "isd": ([{"ctin": A, "doclist": [{"docnum": "N1"}]}], "isd", ISD, "/data/docdata/isd/0/doclist/0"),
    "impg": ([{"boenum": "N1"}], "import_of_goods", IMPORTS, "/data/docdata/impg/0"),
    "impgsez": (
        [{"ctin": A, "boe": [{"boenum": "N1"}]}],
        "import_of_goods",
        IMPORTS,
        "/data/docdata/impgsez/0/boe/0",
    ),
}
# The Document Types a register row of A's N1 can have and still be that document's.
OWN_ROW_TYPES = {
    "b2ba": {"Invoice"},
    "cdnra": {"Credit Note"},
    "isd": {"Invoice", "Credit Note", "Debit Note"},
    "impg": set(),
    "impgsez": {"Invoice", "Credit Note", "Debit Note"},
}


def booked(number: str, kind: str = "Invoice", gstin: str = A, taxable: str = "1000.00") -> str:
    return f"{gstin},ZZZ Steel,{kind},{number},05-09-2026,29,{taxable},0.00,90.00,90.00,0.00,1180.00"


def itc(result: Any) -> tuple[str, str, str, str]:
    """Register, GSTR-2B, eligible and on-hold ITC in total."""
    t = result.data["totals"]
    return tuple(t[k]["total"] for k in ("register_itc", "gstr2b_itc", "eligible_itc", "itc_on_hold"))  # type: ignore[return-value]


def held(result: Any) -> list[tuple[str, str, str]]:
    return [(m["category"], m["document_type"], m["document_number"]) for m in result.data["mismatches"]]


def matched(result: Any) -> list[tuple[str, str]]:
    return [(m["document_type"], m["document_number"]) for m in result.data["matched"]]


def aside(result: Any) -> list[tuple[str, str, list[str]]]:
    return [
        (n["reason"], n["document_number"], [f"{r['document_id']}@{r['locator']}" for r in n["lineage"]])
        for n in result.data["not_matched"]
    ]


def one_register(statement_2b: bytes, *rows: str) -> Docs:
    return [stored("r", "purchase_register", register_csv(*rows)), stored("g", "gstr2b", statement_2b)]


@pytest.mark.parametrize("rev", ["Y", "y", " Y ", "\ty\n"])
@pytest.mark.parametrize(
    ("section", "kind", "pointer"),
    [
        ({"b2b": b2b(inv("I1"), inv("N1"))}, "Invoice", "b2b/0/inv/1"),
        ({"b2b": b2b(inv("I1")), "cdnr": cdnr(note("N1", "C"))}, "Credit Note", "cdnr/0/nt/0"),
        ({"b2b": b2b(inv("I1")), "cdnr": cdnr(note("N1", "D"))}, "Debit Note", "cdnr/0/nt/0"),
    ],
    ids=["invoice", "credit-note", "debit-note"],
)
def test_a_reverse_charge_document_is_in_no_figure(
    settings: Settings, rev: str, section: dict[str, Any], kind: str, pointer: str
) -> None:
    docdata = json.loads(json.dumps(section))
    *_, last = docdata.values()
    next(v for v in last[0].values() if isinstance(v, list))[-1]["rev"] = rev
    result = run(settings, one_register(statement(**docdata), booked("I1"), booked("N1", kind)))
    assert (result.outcome, result.missing) == ("unknown", [RCM])
    assert (matched(result), held(result)) == ([("invoice", "I1")], [])
    assert itc(result) == ("180.00", "180.00", "180.00", "0.00")
    assert result.data["matched_count"] == 1
    assert result.data["not_matched"] == [
        {
            "reason": "reverse_charge",
            "section": pointer.split("/")[0],
            "document_number": "N1",
            "lineage": [
                {"document_id": "g", "locator": f"/data/docdata/{pointer}"},
                {"document_id": "r", "locator": "line:3"},
            ],
        }
    ]


@pytest.mark.parametrize("rev", ["N", "n", " N "])
def test_a_document_that_says_it_is_not_reverse_charge_is_matched(settings: Settings, rev: str) -> None:
    result = run(settings, one_register(statement(b2b=b2b(inv("I1", rev=rev))), booked("I1")))
    assert (result.outcome, result.missing, itc(result)[2]) == ("ok", [], "180.00")
    assert "not_matched" not in result.data and "set aside" not in result.summary


@pytest.mark.parametrize("rev", ["", " ", "YES", "0", None, True, False, 1, ["Y"], {"Y": 1}, "<absent>"])
@pytest.mark.parametrize("section", ["b2b", "cdnr"])
def test_a_document_that_does_not_say_whether_it_is_reverse_charge_is_unreadable(
    settings: Settings, section: str, rev: Any
) -> None:
    """Neither N (a guess that claims the credit) nor Y (a statement the GSTR-2B does not make)."""
    items = {"b2b": b2b(inv("SECRET", rev=rev)), "cdnr": cdnr(note("SECRET", rev=rev))}[section]
    if rev == "<absent>":
        del next(v for v in items[0].values() if isinstance(v, list))[0]["rev"]
    result = run(settings, one_register(statement(**{section: items}), booked("SECRET")))
    assert (result.outcome, result.missing, result.data) == ("unknown", ["document:g"], {})
    assert "/rev: neither Y nor N" in result.summary
    assert "SECRET" not in result.summary and "YES" not in result.summary


@pytest.mark.parametrize("section", SET_ASIDE_SECTIONS)
@pytest.mark.parametrize("kind", ["Invoice", "Credit Note", "Debit Note"])
def test_a_set_aside_section_takes_its_own_register_rows_out(
    settings: Settings, section: str, kind: str
) -> None:
    items, reason, ruling, pointer = SET_ASIDE_SECTIONS[section]
    raw = statement(b2b=b2b(inv("I1")), **{section: items})
    result = run(settings, one_register(raw, booked("I1"), booked("N1", kind)))
    assert (result.outcome, result.missing) == ("unknown", [ruling])
    assert matched(result) == [("invoice", "I1")]
    own = kind in OWN_ROW_TYPES[section]
    assert aside(result) == [(reason, "N1", [f"g@{pointer}", *(["r@line:3"] if own else [])])]
    if own:
        assert (held(result), itc(result)) == ([], ("180.00", "180.00", "180.00", "0.00"))
    else:  # not known to be the document's: held like any row GSTR-2B does not have, never eligible
        assert held(result) == [("missing_in_gstr2b", kind.lower().replace(" ", "_"), "N1")]
        assert itc(result)[1:3] == ("180.00", "180.00")


@pytest.mark.parametrize(
    ("row", "said"),
    [
        (booked("N1", gstin=B), True),
        (booked("N1", "Debit Note"), True),
        (booked("n1", gstin=B), True),
        (booked("N1/A"), False),
        (booked("N 1"), False),
    ],
    ids=["other-gstin", "other-type", "other-gstin-in-small-letters", "other-number", "inner-space"],
)
def test_a_reverse_charge_document_booked_as_another_one_is_held(
    settings: Settings, row: str, said: bool
) -> None:
    raw = statement(b2b=b2b(inv("I1"), inv("N1", rev="Y")))
    result = run(settings, one_register(raw, booked("I1"), row))
    assert (result.missing, matched(result)) == ([RCM], [("invoice", "I1")])
    assert aside(result) == [("reverse_charge", "N1", ["g@/data/docdata/b2b/0/inv/1"])]
    (entry,) = result.data["mismatches"]
    assert (entry["category"], entry["lineage"]) == ("missing_in_gstr2b", refs("r:3"))
    assert itc(result) == ("360.00", "180.00", "180.00", "180.00")
    assert (SEE in entry["suggested_fix"]) == said


def test_a_reverse_charge_invoice_booked_twice_or_on_two_registers_is_in_no_figure(
    settings: Settings,
) -> None:
    raw = statement(b2b=b2b(inv("I1"), inv("N1", rev="Y")))
    twice = [booked("I1"), booked("N1"), booked("N1")]
    result = run(settings, one_register(raw, *twice))
    assert aside(result) == [
        ("reverse_charge", "N1", ["g@/data/docdata/b2b/0/inv/1", "r@line:3", "r@line:4"])
    ]
    assert itc(result) == ("180.00", "180.00", "180.00", "0.00")
    again = [stored("r2", "purchase_register", register_csv(*reversed(twice))), *one_register(raw, *twice)]
    result = run(settings, again)
    assert aside(result) == [
        ("reverse_charge", "N1", ["g@/data/docdata/b2b/0/inv/1", "r2@line:2", "r2@line:3"])
    ]
    assert itc(result) == ("180.00", "180.00", "180.00", "0.00")
    (finding,) = result.data["register_findings"]
    assert (finding["finding"], len(finding["lineage"])) == ("repeated_documents", 3)
    # Registers that give it different amounts disagree, as about any other document: no figure at all.
    differs = one_register(raw, booked("I1"), booked("N1", taxable="999.00"))
    result = run(settings, [stored("r2", "purchase_register", register_csv(*twice[:2])), *differs])
    assert (result.missing, list(result.data)) == (["document:r2", "document:r"], ["register_findings"])


@pytest.mark.parametrize("rows", [1, 2])
@pytest.mark.parametrize(
    "docdata",
    [
        {"b2b": b2b(inv("N1"), inv("N1", rev="Y"))},
        {"b2b": b2b(inv("N1", rev="Y"), inv("N1"))},
        {"b2b": b2b(inv("N1")), "b2ba": b2b(inv("N1", txval=1100, cgst=99, sgst=99))},
    ],
    ids=["ordinary-first", "reverse-charge-first", "amendment"],
)
def test_an_ordinary_document_like_a_set_aside_one_is_never_eligible(
    settings: Settings, docdata: dict[str, Any], rows: int
) -> None:
    """Which of the two the register books is not known, so its rows stand with the set-aside one."""
    result = run(settings, one_register(statement(**docdata), *[booked("N1")] * rows))
    assert result.outcome == "unknown" and len(result.data["not_matched"]) == 1
    assert result.data["not_matched"][0]["lineage"][1:] == refs(*(f"r:{n + 2}" for n in range(rows)))
    assert (matched(result), held(result)) == ([], [("missing_in_register", "invoice", "N1")])
    assert itc(result) == ("0.00", "180.00", "0.00", "0.00")
    assert SEE in result.data["mismatches"][0]["suggested_fix"]


def test_one_number_as_invoice_and_as_debit_note_is_two_documents(settings: Settings) -> None:
    rows = [booked("N1"), booked("N1", "Debit Note")]
    for raw, kept in (
        (statement(b2b=b2b(inv("N1", rev="Y")), cdnr=cdnr(note("N1", "D"))), "debit_note"),
        (statement(b2b=b2b(inv("N1")), cdnr=cdnr(note("N1", "D", rev="Y"))), "invoice"),
        (statement(b2b=b2b(inv("N1")), cdnra=cdnr(note("N1", "D"))), "invoice"),
    ):
        result = run(settings, one_register(raw, *rows))
        assert (matched(result), held(result)) == ([(kept, "N1")], [])
        assert itc(result) == ("180.00", "180.00", "180.00", "0.00")
        assert len(result.data["not_matched"][0]["lineage"]) == 2


def test_a_row_is_listed_once_however_many_set_aside_documents_share_its_number(settings: Settings) -> None:
    """2,000 rows and 2,000 documents of one number: 4,000 references, not one for each combination."""
    many = 2_000
    raw = statement(b2b=b2b(*[inv("N1", rev="Y")] * many), b2ba=b2b(inv("N1")))
    result = run(settings, one_register(raw, *[booked("N1")] * many))
    listed = [len(n["lineage"]) for n in result.data["not_matched"]]
    assert listed == [1 + many] + [1] * many
    assert result.missing == [RCM, AMENDED]


def test_nothing_left_to_match_is_still_a_match_of_the_rest(settings: Settings) -> None:
    raw = statement(b2b=b2b(inv("N1", rev="Y")))
    only = run(settings, one_register(raw, booked("N1")))
    assert (only.missing, matched(only), held(only)) == ([RCM], [], [])  # the register is not missing
    assert itc(only) == ("0.00",) * 4
    assert only.documents_used == ("g", "r")
    unbooked = run(settings, one_register(raw, booked("I1")))
    assert (unbooked.missing, held(unbooked)) == ([RCM], [("missing_in_gstr2b", "invoice", "I1")])
    assert itc(unbooked) == ("180.00", "0.00", "0.00", "180.00")


def test_a_match_that_cannot_be_made_names_the_rulings_too(settings: Settings) -> None:
    raw = statement(b2b=b2b(inv("N1", rev="Y")), isd=SET_ASIDE_SECTIONS["isd"][0])
    result = run(settings, [stored("g", "gstr2b", raw)])
    assert (result.outcome, result.missing) == ("unknown", ["document.purchase_register", RCM, ISD])
    assert (list(result.data), len(result.data["not_matched"])) == (["not_matched"], 2)
    assert result.documents_used == ("g",)
    assert "2 GSTR-2B document(s) set aside" in result.summary and "totals" not in result.summary


def test_the_summary_counts_each_kind_and_says_who_decides(settings: Settings) -> None:
    october = statement("102026", b2b=b2b(inv("N9", rev="Y")))
    raw = statement(
        b2b=b2b(inv("I1"), inv("N1", rev="Y")),
        b2ba=b2b(inv("N2")),
        cdnra=cdnr(note("N3")),
        isd=[{"ctin": A, "doclist": [{"docnum": "N4"}]}],
        impg=[{"boenum": "N5"}],
        impgsez=[{"ctin": A, "boe": [{"boenum": "N6"}]}],
    )
    docs = [*one_register(raw, booked("I1"), booked("N1"), booked("N2")), stored("o", "gstr2b", october)]
    result = run(settings, docs, end="2026-10-31")
    assert result.missing == [RCM, AMENDED, ISD, IMPORTS]
    assert result.summary.startswith(
        "7 GSTR-2B document(s) set aside (reverse charge: 2, amendments: 2, ISD credits: 1, imports of "
        "goods: 2). Lodgr does not decide their ITC: a person has to. See not_matched. The matches and totals leave "
        "them and their 2 register row(s) out. Matched 1 documents; "
    )
    assert result.data["not_matched"][-1]["lineage"][0]["document_id"] == "o"
    assert A not in result.summary and "N1" not in result.summary


@pytest.mark.parametrize(
    "docdata",
    [
        {"b2ba": "SECRET"},
        {"b2ba": {"ctin": A}},
        {"b2ba": ["SECRET"]},
        {"b2ba": [{"ctin": "SECRET", "inv": [inv("N1")]}]},
        {"b2ba": [{"inv": [inv("N1")]}]},
        {"b2ba": [{"ctin": A}]},  # its documents are elsewhere: said, never passed over
        {"b2ba": [{"ctin": A, "inv": None}]},
        {"b2ba": [{"ctin": A, "inv": [None]}]},
        {"b2ba": b2b({"oinum": "SECRET"})},
        {"b2ba": b2b(inv(" "))},
        {"b2ba": b2b(inv("SECRET" * 11))},
        {"b2ba": b2b(inv(7))},  # type: ignore[arg-type]
        {"cdnra": cdnr(note("SECRET", "SECRET"))},
        {"cdnra": cdnr(note("SECRET", ["C"]))},  # type: ignore[arg-type]
        {"cdnra": cdnr({k: v for k, v in note("SECRET").items() if k != "typ"})},
        {"isd": [{"ctin": A, "inv": [inv("SECRET")]}]},
        {"isd": [{"ctin": A, "doclist": [{"docnum": None}]}]},
        {"impg": ["SECRET"]},
        {"impg": [{}]},
        {"impg": {"boenum": "SECRET"}},
        {"impgsez": [{"boenum": "SECRET"}]},
        {"impgsez": [{"ctin": A, "boe": {"boenum": "SECRET"}}]},
        {"b2b": b2b(inv("SECRET", rev="Y", cgst="SECRET"))},  # read in full, whatever rev says
        # sections of the GSTR-2B that no contract defines yet
        {"isda": [{"ctin": A, "doclist": [{"docnum": "SECRET"}]}]},
        {"impga": [{"boenum": "SECRET"}]},
        {"impgseza": [{"ctin": A, "boe": [{"boenum": "SECRET"}]}]},
        {"ecom": b2b(inv("SECRET"))},
        {"ecoma": b2b(inv("SECRET"))},
        {"SECRET": [1]},
    ],
)
def test_a_document_that_cannot_be_named_makes_the_statement_unreadable(
    settings: Settings, docdata: dict[str, Any]
) -> None:
    result = run(settings, one_register(statement(**({"b2b": b2b(inv("I1"))} | docdata)), booked("I1")))
    assert (result.outcome, result.missing, result.data) == ("unknown", ["document:g"], {})
    assert "/data/docdata" in result.summary and "SECRET" not in result.summary


@pytest.mark.parametrize("empty", [[], {}, None])
def test_a_section_with_nothing_in_it_changes_nothing(settings: Settings, empty: Any) -> None:
    plain = run(settings, one_register(statement(b2b=b2b(inv("I1"))), booked("I1")))
    sections = dict.fromkeys([*SET_ASIDE_SECTIONS, "isda"], empty)
    result = run(settings, one_register(statement(b2b=b2b(inv("I1")), **sections), booked("I1")))
    assert result == plain and plain.outcome == "ok"


def test_debit_notes_on_several_registers_are_read_like_any_document(settings: Settings) -> None:
    raw = statement(b2b=b2b(inv("I1")), cdnr=cdnr(note("D1", "D")))
    invoice, debit = register_csv(booked("I1")), register_csv(booked("D1", "Debit Note"))
    both = register_csv(booked("I1"), booked("D1", "Debit Note"))

    def with_registers(*contents: bytes) -> Any:
        uploads = [stored(f"r{n}", "purchase_register", c) for n, c in enumerate(contents, start=1)]
        return run(settings, [*uploads, stored("g", "gstr2b", raw)])

    for uploads, repeated in (
        ([both], 0),
        ([both, both.replace(b"\n", b"\r\n")], 2),
        ([invoice, debit], 0),
        ([invoice, both, debit], 2),
    ):
        result = with_registers(*uploads)
        assert (result.outcome, matched(result)) == ("ok", [("invoice", "I1"), ("debit_note", "D1")])
        assert itc(result) == ("360.00", "360.00", "360.00", "0.00")
        assert sum(len(f["lineage"]) for f in result.data["register_findings"]) == repeated
    corrected = with_registers(both, both.replace(b"D1,05-09-2026,29,1000.00", b"D1,05-09-2026,29,1001.00"))
    (finding,) = corrected.data["register_findings"]
    assert (finding["finding"], finding["document_type"]) == ("document_differs", "debit_note")


# -- ISS-0069: upper and lower case in document numbers --------------------------------------------


def test_a_number_is_compared_in_capitals_letter_by_letter() -> None:
    def same(one: str, other: str) -> bool:
        return doc(one).compared_number == doc(other).compared_number

    for one, other in (("SS/cn-01", "ss/CN-01"), ("é/1", "É/1"), ("ω1", "Ω1")):
        assert same(one, other)
    for one, other in (
        ("ß1", "SS1"),
        ("ß1", "ss1"),
        ("ı1", "I1"),
        ("ſ1", "S1"),
        ("N1", "N01"),
        ("N1", "N 1"),
    ):
        assert not same(one, other)
    for c in map(chr, range(0x20000)):  # nothing a file can hold is refused, or becomes longer
        compared = doc(c).compared_number
        assert len(compared) == 1 and doc(compared).compared_number == compared
        assert compared == c or compared.lower() == c


def test_nothing_but_what_is_shown_reads_a_number_as_written() -> None:
    """Whether two numbers are the same is asked of ``compared_number``. Code that reads ``number`` itself is
    named here; add to it only what shows a number, or tells how it is written."""
    reads = set()
    for path in sorted(APP.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if path.name != "gstr2b_documents.py" and "gstr2b_documents import" not in source:
            continue
        for function in ast.walk(ast.parse(source)):
            if isinstance(function, ast.FunctionDef):
                for node in ast.walk(function):
                    if isinstance(node, ast.Attribute) and node.attr == "number":
                        reads.add(f"{path.stem}.{function.name}")
    assert reads == {
        "document_lines.hand_out",  # of equal lines, those that write it as GSTR-2B does
        "gstr2b_documents.compared_number",
        "gstr2b_documents.gstr2b_documents",  # of a Section: under which name the file has it
        "gstr2b_itc._registers_disagree",
        "gstr2b_itc.credit_notes_in_doubt",
        "gstr2b_itc.entry",
        "gstr2b_itc.view",
        "gstr2b_itc.written_differently",
        "purchase_registers._same_values",
        "sales_registers._recased",
        "sales_registers.register_findings",
    }


WRITTEN = "number_written_differently"


def written(result: Any) -> list[tuple[str, str, list[str], str | None]]:
    """What the note says, after checking that finding and summary go together."""
    notes = [f for f in result.data["register_findings"] if f["finding"] == WRITTEN]
    assert ("lower case" in result.summary) == bool(notes) and len(notes) <= 1
    if not notes:
        return []
    documents = notes[0]["documents"]
    assert f" {len(documents)} document(s) were recognised only because" in result.summary
    return [(d["gstin"], d["document_type"], d["register"], d["gstr2b"]) for d in documents]


def note_refs(result: Any) -> list[str]:
    (found,) = [f for f in result.data["register_findings"] if f["finding"] == WRITTEN]
    return [f"{r['document_id']}@{r['locator'].removeprefix('/data/docdata/')}" for r in found["lineage"]]


def test_the_note_cites_all_of_a_document_and_shows_how_each_side_writes_it(settings: Settings) -> None:
    raw = statement(
        b2b=[
            {"ctin": A, "inv": [inv("AM1", txval=1100), inv("SAME"), inv("X1")]},
            {"ctin": B, "inv": [inv("GM1")]},
        ]
    )
    first = register_csv(booked("am1"), booked("SAME"), booked("gm1"), booked("only"), booked("X1"))
    again = register_csv(booked("Am1"), booked("SAME"), booked("GM1"), booked("ONLY"), booked("X1"))
    result = run(settings, [*one_register(raw), stored("r1", "purchase_register", first),
                            stored("r2", "purchase_register", again)])  # fmt: skip
    assert held(result) == [
        ("amount_mismatch", "invoice", "am1"),
        ("gstin_mismatch", "invoice", "gm1"),
        ("missing_in_gstr2b", "invoice", "only"),
    ]
    assert written(result) == [
        (A, "invoice", ["am1", "Am1"], "AM1"),
        (A, "invoice", ["gm1", "GM1"], "GM1"),  # the GSTIN is the register's
        (A, "invoice", ["only", "ONLY"], None),
    ]
    assert note_refs(result) == [
        *("r1@line:2", "r2@line:2", "g@b2b/0/inv/0"),
        *("r1@line:4", "r2@line:4", "g@b2b/1/inv/0"),
        *("r1@line:5", "r2@line:5"),
    ]
    assert [f["finding"] for f in result.data["register_findings"]] == ["repeated_documents", WRITTEN]


@pytest.mark.parametrize(
    ("rows", "in_2b", "matched_line", "note"),
    [
        (["N1", "n1"], ["N1"], 2, []),
        (["n1", "N1"], ["N1"], 3, []),  # the row that writes it as GSTR-2B does, whatever the order
        (["n1", "n1"], ["N1"], 2, [(["n1"], "N1")]),
        (["n1", "N1"], ["n1", "N1"], None, []),
        (["n1", "N1"], ["N1", "N1"], None, [(["n1", "N1"], "N1")]),
        (["N1", "N1"], ["N1", "n1"], None, [(["N1"], "n1")]),
    ],
)
def test_a_document_booked_twice_has_a_note_only_if_one_row_needs_it(
    settings: Settings,
    rows: list[str],
    in_2b: list[str],
    matched_line: int | None,
    note: list[tuple[list[str], str]],
) -> None:
    result = run(settings, one_register(statement(b2b=b2b(*map(inv, in_2b))), *map(booked, rows)))
    lines = [m["lineage"][0]["locator"] for m in result.data["matched"]]
    assert lines == (["line:2", "line:3"] if matched_line is None else [f"line:{matched_line}"])
    assert written(result) == [(A, "invoice", ways, number) for ways, number in note]
    if note:
        cited = [f"g@b2b/0/inv/{n}" for n in range(len(in_2b))]
        assert sorted(note_refs(result)) == [*cited, "r@line:2", "r@line:3"]


def test_how_a_number_is_written_never_decides_which_gstr2b_document_counts(settings: Settings) -> None:
    """GSTR-2B has it twice, first without ITC. As with one way of writing, the first is taken."""
    for number in ("N1", "n1"):
        raw = statement(b2b=b2b(inv("N1", itcavl="N"), inv(number)))
        assert itc(run(settings, one_register(raw, booked(number)))) == ("180.00", "180.00", "0.00", "180.00")


def test_all_of_a_documents_gstr2b_entries_are_cited_also_one_that_is_not_paired(settings: Settings) -> None:
    raw = statement(b2b=b2b(inv("N1"), inv("n1", txval=5)))
    result = run(settings, one_register(raw, booked("n1")))
    assert (matched(result), held(result)) == (
        [("invoice", "n1")],
        [("missing_in_register", "invoice", "n1")],
    )
    assert written(result) == [(A, "invoice", ["n1"], "N1")]
    assert note_refs(result) == ["r@line:2", "g@b2b/0/inv/0", "g@b2b/0/inv/1"]


@pytest.mark.parametrize(("books", "in_2b"), [("n1", "N1"), ("N1", "n1")])
@pytest.mark.parametrize("section", ["b2b", *(s for s, types in OWN_ROW_TYPES.items() if types)])
def test_a_set_aside_document_takes_its_row_in_any_case(
    settings: Settings, section: str, books: str, in_2b: str
) -> None:
    kind = "Credit Note" if section == "cdnra" else "Invoice"
    items = b2b(inv("N1", rev="Y")) if section == "b2b" else SET_ASIDE_SECTIONS[section][0]
    items = json.loads(json.dumps(items).replace("N1", in_2b))
    raw = statement(**{section: items}, cdnr=cdnr(note("C1")))
    rows = [booked("C1", "Credit Note"), booked(books, kind), booked(books, kind, gstin=B)]
    result = run(settings, one_register(raw, *rows))
    assert result.outcome == "unknown"
    assert [n["lineage"][1:] for n in result.data["not_matched"]] == [refs("r:3")]
    assert matched(result) == [("credit_note", "C1")]
    (other,) = result.data["mismatches"]  # booked under another GSTIN: held, with a hint
    assert (other["lineage"], SEE in other["suggested_fix"]) == (refs("r:4"), True)
    assert written(result) == [(A, kind.lower().replace(" ", "_"), [books], in_2b)]


def test_the_same_run_with_every_number_in_capitals_has_the_same_figures_and_no_note(
    settings: Settings,
) -> None:
    """300 random clients: a copy of the register, double bookings, set-aside documents, numbers in any case."""
    random = Random(69)  # noqa: S311 - not a secret
    numbers, kinds, values = ("AB1", "AB01", "CD/2"), ("Invoice", "Credit Note"), ("1000.00", "900.00")

    def any_case(number: str) -> str:
        return "".join(random.choice((c, c.lower())) for c in number)

    def client(books: list[list[str]], reported: list[tuple[str, str]], write: Callable[[str], str]) -> Docs:
        register = [booked(write(number), kind, gstin, taxable) for number, kind, gstin, taxable in books]
        again = [booked(write(number), kind, gstin, taxable) for number, kind, gstin, taxable in books[::-1]]
        sections: dict[str, list[dict[str, Any]]] = {"b2b": [], "cdnr": []}
        for (number, kind, gstin, taxable), rev in reported:
            values = {"txval": float(taxable), "rev": rev}
            if kind == "Invoice":
                sections["b2b"] += b2b(inv(write(number), **values), gstin=gstin)
            else:
                sections["cdnr"] += cdnr(note(write(number), **values), gstin=gstin)
        return [
            *one_register(statement(**sections), *register),
            stored("r2", "purchase_register", register_csv(*again)),
        ]

    noted = 0
    for _ in range(300):
        books = [
            [random.choice(of) for of in (numbers, kinds, (A, B), values)]
            for _ in range(random.randint(1, 5))
        ]
        reported = [(row, random.choice("NNNY")) for row in books if random.random() < 0.8]
        mixed, capitals = (run(settings, client(books, reported, write)) for write in (any_case, str))
        # A credit note in doubt is named as GSTR-2B writes it (ISS-0104).
        assert (mixed.outcome, [m.upper() for m in mixed.missing]) == (
            capitals.outcome,
            [m.upper() for m in capitals.missing],
        )
        assert mixed.data["totals"] == capitals.data["totals"]
        assert written(capitals) == []
        noted += bool(written(mixed))
    assert noted > 150


# -- ISS-0104: a supplier's credit note that is not matched ----------------------------------------

DOUBT = "match.gstr2b_credit_note:"
OTHER_A = "27ZZZCS1001A1ZK"  # another GSTIN of supplier A


@pytest.mark.parametrize("kind", ["credit_note", "debit_note", "invoice"])
@pytest.mark.parametrize("available", [True, False])
@pytest.mark.parametrize(
    ("register", "category", "taxed"),
    [
        ([{}], "matched", False),
        ([], "missing_in_register", True),
        ([{"cgst": "50.00"}], "amount_mismatch", True),
        ([{"gstin": OTHER_A}], "gstin_mismatch", True),
        ([{"number": "N2"}], "missing_in_register", True),
        ([{"cgst": "50.00"}, {"cgst": "50.00"}], "amount_mismatch", True),  # one document in two lines
        ([{"taxable": "500.00", "cgst": "45.00"}] * 2, "matched", False),
    ],
)
def test_a_credit_note_of_gstr2b_is_in_doubt_unless_it_is_matched(
    register: list[dict[str, str]], category: str, taxed: bool, available: bool, kind: str
) -> None:
    rows = [doc(**{"number": "N1", "kind": kind} | row) for row in register]  # type: ignore[arg-type]
    pairs = match(rows, [doc("N1", kind=kind, itc_available=available)])
    (own,) = [p for p in pairs if p.gstr2b is not None]
    assert own.category == category
    in_doubt = kind == "credit_note" and available and taxed
    assert (own.credit_note_in_doubt is own.gstr2b) is in_doubt
    assert credit_notes_in_doubt(pairs) == [f"{DOUBT}{A}/N1"] * in_doubt


@pytest.mark.parametrize("head", ["igst", "cgst", "sgst", "cess"])
@pytest.mark.parametrize("side", ["register", "gstr2b", "neither"])
def test_tax_of_any_head_on_either_side_makes_the_doubt(head: str, side: str) -> None:
    none = Amounts(Decimal(5), *[Decimal("0.00")] * 4)
    tax = {head: Decimal("0.01")}
    books, reported = (
        replace(doc("N1", kind="credit_note"), amounts=replace(none, **more))
        for more in (
            tax if side == "register" else {},
            {"taxable_value": Decimal(6)} | (tax if side == "gstr2b" else {}),
        )
    )
    (pair,) = match([books], [reported])
    assert pair.category == "amount_mismatch"
    assert (pair.credit_note_in_doubt is None) is (side == "neither")
    (alone,) = match([], [reported])
    assert (alone.credit_note_in_doubt is None) is (side != "gstr2b")


def test_each_credit_note_in_doubt_is_named_once_beside_the_rulings_and_no_amount_reads_as_the_result(
    settings: Settings,
) -> None:
    raw = statement(
        b2b=b2b(inv("I1"), inv("N8", rev="Y")),
        cdnr=[
            *cdnr(note("C1"), note("c2"), note("C2"), note("C3"), note("C4", itcavl="N"), note("D1", "D")),
            *cdnr(note("C1"), gstin=B),
        ],
    )
    rows = [booked("I1"), booked("C1", "Credit Note", taxable="900.00"), booked("C3", "Credit Note")]
    result = run(settings, one_register(raw, *rows))
    assert result.outcome == "unknown"
    assert result.missing == [RCM, f"{DOUBT}{A}/C1", f"{DOUBT}{A}/c2", f"{DOUBT}{B}/C1"]
    assert matched(result) == [("invoice", "I1"), ("credit_note", "C3")]
    assert itc(result) == ("-180.00", "-540.00", "0.00", "-180.00")  # by the rules there were before
    assert " 3 supplier's credit note(s) in GSTR-2B are not matched" in result.summary
    assert "Eligible ITC" not in result.summary and "INR" not in result.summary
    assert A not in result.summary and "C1" not in result.summary


def test_what_to_do_about_a_mismatch_is_for_a_credit_note_only_if_it_is_in_doubt(settings: Settings) -> None:
    late = {"dt": "28-08-2026"}
    reported = [note("C1"), note("C2", **late), note("C3", **late), note("C4", itcavl="N"), note("D1", "D")]
    rows = [booked("C3", "Credit Note", taxable="900.00"), booked("C5", "Credit Note"), booked("I1")]
    result = run(settings, one_register(statement(b2b=b2b(inv("I2")), cdnr=cdnr(*reported)), *rows))
    look_in_august = ONLY_BOOKED_FIX["look_there_first"].format(months="August 2026")  # ISS-0149, rule 10
    assert {m["document_number"]: m["suggested_fix"] for m in result.data["mismatches"]} == {
        "C1": CREDIT_NOTE_FIX,
        "C2": LATE_CREDIT_NOTE_FIX,
        "C3": LATE_CREDIT_NOTE_FIX,  # booked in September with other amounts
        "C4": SUGGESTED_FIX["missing_in_register"],
        "D1": SUGGESTED_FIX["missing_in_register"],
        "I2": SUGGESTED_FIX["missing_in_register"],
        "C5": look_in_august,
        "I1": look_in_august,
    }
    assert result.missing == [f"{DOUBT}{A}/{number}" for number in ("C3", "C1", "C2")]


@pytest.mark.parametrize(
    ("day", "end", "late"),
    [
        ("31-08-2026", "2026-09-30", True),
        ("01-09-2026", "2026-09-30", False),
        ("30-09-2026", "2026-09-30", False),
        ("01-10-2026", "2026-09-30", True),
        ("01-10-2026", "2026-10-31", False),  # reported in September, in a run for both months
    ],
)
def test_a_note_dated_in_the_period_can_be_booked_and_one_outside_cannot(
    settings: Settings, day: str, end: str, late: bool
) -> None:
    docs = [
        *one_register(statement(cdnr=cdnr(note("C1", dt=day))), booked("I1")),
        stored("o", "gstr2b", statement("102026")),
    ]
    result = run(settings, docs, end=end)
    advice = {m["document_number"]: m["suggested_fix"] for m in result.data["mismatches"]}
    assert advice["C1"] == (LATE_CREDIT_NOTE_FIX if late else CREDIT_NOTE_FIX)
    as_reported = booked("C1", "Credit Note").replace("05-09-2026", day)
    docs[0] = stored("r", "purchase_register", register_csv(booked("I1"), as_reported))
    assert (run(settings, docs, end=end).outcome == "unknown") is late  # the advice is right


def test_a_credit_note_like_a_set_aside_one_is_a_reason_of_its_own(settings: Settings) -> None:
    """The note and its amendment have one number, and the register's row could be either's (module docstring)."""
    raw = statement(cdnr=cdnr(note("N1")), cdnra=cdnr(note("N1", ontnum="N1")))
    result = run(settings, one_register(raw, booked("N1", "Credit Note")))
    assert result.missing == [AMENDED, f"{DOUBT}{A}/N1"]
    (own,) = result.data["mismatches"]
    assert own["suggested_fix"].startswith(CREDIT_NOTE_FIX) and SEE in own["suggested_fix"]


def test_what_is_in_doubt_is_what_the_register_does_not_have_as_reported() -> None:
    """2,000 random months of a few documents with few numbers, so that they meet. Which credit notes are in doubt is
    counted here from the documents alone: a register row settles one that has all it has, but for the case of the
    number, and the first in the statement."""
    random = Random(104)  # noqa: S311 - not a secret

    def some(taxes: tuple[str, ...], available: tuple[bool, ...]) -> list[TaxDocument]:
        return [
            doc(
                random.choice(("N1", "n1", "N2")),
                gstin=random.choice((A, B)),
                cgst=random.choice(taxes),
                kind=random.choice(("credit_note", "credit_note", "invoice", "debit_note")),
                itc_available=random.choice(available),
            )
            for _ in range(random.randint(0, 4))
        ]

    seen = Counter[bool]()
    for _ in range(2000):
        register, gstr2b = (
            some(("0.00", "9.00", "9.01"), (True,)),
            some(("9.00", "9.01"), (True, True, False)),
        )
        left = Counter((d.gstin, d.number.upper(), d.document_type, d.amounts) for d in register)
        expected = set()
        for d in gstr2b:
            as_reported = (d.gstin, d.number.upper(), d.document_type, d.amounts)
            left[as_reported] -= 1
            if left[as_reported] < 0 and d.document_type == "credit_note" and d.itc_available:
                expected.add(f"{DOUBT}{d.gstin}/{d.number.upper()}")
        named = credit_notes_in_doubt(match(register, gstr2b))
        assert sorted(name.replace("/n", "/N") for name in named) == sorted(expected)
        seen[bool(named)] += 1
    assert min(seen.values()) > 500


# -- ISS-0137: a document that the register has in several lines -----------------------------------


def line(
    number: str, taxable: str, half: str, day: str = "05-09-2026", kind: str = "Invoice", gstin: str = A
) -> str:
    """A register row with this CGST and as much SGST."""
    return f"{gstin},ZZZ Steel,{kind},{number},{day},29,{taxable},0.00,{half},{half},0.00,0.00"


def cited(entry: dict[str, Any]) -> list[str]:
    return [f"{r['document_id']}@{r['locator'].removeprefix('/data/docdata/')}" for r in entry["lineage"]]


def test_lines_of_a_document_are_one_entry_wherever_they_stand_in_the_register(settings: Settings) -> None:
    """Its number is as the first line writes it, its date the earliest, and it cites each line in the order of the register."""
    rows = [
        line("i1", "200.00", "5.00", "12-09-2026"),
        line("I2", "1000.00", "90.00"),
        line("I1", "500.00", "45.00", "10-09-2026"),
        line("I1", "100.00", "35.00", "28-08-2026"),  # of another month: not added
        line("I1", "200.00", "5.00", "30-09-2026"),
        line("I1", "100.00", "35.00", "30-09-2026"),
    ]
    result = run(settings, one_register(statement(b2b=b2b(inv("I2"), inv("I1"))), *rows))
    assert (result.outcome, result.data["matched_count"], result.data["mismatches"]) == ("ok", 2, [])
    assert result.summary.startswith("Matched 2 documents; 0 mismatches")
    first, second = result.data["matched"]
    assert (first["document_number"], first["document_date"]) == ("i1", "2026-09-10")
    values = {"taxable_value": "1000.00", "igst": "0.00", "cgst": "90.00", "sgst": "90.00", "cess": "0.00"}
    assert first["register"] == first["gstr2b"] == {"gstin": A, **values}
    assert cited(first) == [*(f"r@line:{n}" for n in (2, 4, 6, 7)), "g@b2b/0/inv/1"]
    assert cited(second) == ["r@line:3", "g@b2b/0/inv/0"]
    assert itc(result) == ("360.00", "360.00", "360.00", "0.00")


@pytest.mark.parametrize(
    ("rows", "count", "amount", "advice"),
    [
        ([("400.00", "20.00"), ("500.00", "45.00")], 2, "130.00", LINES_LEFT_FIX),
        ([("300.00", "0.00"), ("200.00", "0.00")], 2, "0.00", LINES_WITHOUT_TAX_LEFT_FIX),
        ([("300.00", "0.00")], 1, "0.00", LINES_WITHOUT_TAX_LEFT_FIX),
        ([("1000.00", "90.00")], 1, "180.00", LINES_LEFT_FIX),
    ],
)
def test_what_is_left_of_a_document_is_one_entry_and_nobody_is_sent_to_the_supplier(
    settings: Settings, rows: list[tuple[str, str]], count: int, amount: str, advice: str
) -> None:
    register = [line("I1", "1000.00", "90.00"), *(line("I1", *row) for row in rows)]
    result = run(settings, one_register(statement(b2b=b2b(inv("I1"))), *register))
    (left,) = result.data["mismatches"]
    assert (left["category"], left["amount"], left["gstr2b"]) == ("missing_in_gstr2b", amount, None)
    assert cited(left) == [f"r@line:{n}" for n in range(3, 3 + count)]
    assert left["suggested_fix"] == (SEVERAL_LINES.format(count=count) if count > 1 else "") + advice
    assert itc(result)[2:] == ("180.00", amount)


S400, S500, EXEMPT, NIL = ("400.00", "10.00"), ("500.00", "45.00"), ("300.00", "0.00"), ("0.00", "0.00")


@pytest.mark.parametrize(
    ("rows", "reported", "found"),
    [
        ([S400, S500], "900.00", [2, 3]),
        ([S500, NIL], "500.00", [2, 3]),  # all lines together before one by itself
        ([S400, S500], "500.00", [3]),
        ([S500, S500], "500.00", [2]),  # booked twice: of equal lines the first
        ([S400, EXEMPT, S500], "900.00", [2, 4]),  # those with tax
        ([S500, ("500.00", "0.00")], "500.00", [2]),  # two lines fit, and one has the tax
        ([S500, ("500.00", "15.00")], "500.00", []),  # which of the two would be a guess
        ([S400, S500, S400, S500], "900.00", []),  # one of two sets is not looked for under another GSTIN
        ([S400, S500], "901.00", []),
    ],
)
def test_which_lines_go_with_a_document_under_another_gstin(
    settings: Settings, rows: list[tuple[str, str]], reported: str, found: list[int]
) -> None:
    """ISS-0137, rules 3 and 4. Lines that are left say that the document is there, and not that the supplier did not report it."""
    raw = statement(b2b=b2b(inv("I1", txval=float(reported)), gstin=OTHER_A))
    result = run(settings, one_register(raw, *(line("I1", *row) for row in rows)))
    wrong = [m for m in result.data["mismatches"] if m["category"] == "gstin_mismatch"]
    assert [cited(m) for m in wrong] == (
        [[*(f"r@line:{n}" for n in found), "g@b2b/0/inv/0"]] if found else []
    )
    left = [m for m in result.data["mismatches"] if m["category"] == "missing_in_gstr2b"]
    places = [n for n in range(2, 2 + len(rows)) if n not in found]
    assert [cited(m) for m in left] == ([[f"r@line:{n}" for n in places]] if places else [])
    for m in left:
        assert (SUGGESTED_FIX["missing_in_gstr2b"] in m["suggested_fix"]) is (not found)
    assert itc(result)[2] == "0.00"


def test_two_documents_in_the_books_that_fit_one_under_another_gstin_are_a_guess() -> None:
    """Supplier B has it in two lines, another GSTIN of supplier A in one: as if both had it in one line."""
    halves = [
        doc("N1", gstin=B, taxable="500.00", cgst="45.00"),
        doc("N1", gstin=B, taxable="500.00", cgst="45.00"),
    ]
    reported = [doc("N1", locator="/0")]
    assert [p.category for p in match(halves, reported)] == ["gstin_mismatch"]
    pairs = match([*halves, doc("N1", gstin=OTHER_A)], reported)
    assert [(p.category, len(p.rows)) for p in pairs] == [
        ("missing_in_gstr2b", 2),
        ("missing_in_gstr2b", 1),
        ("missing_in_register", 0),
    ]


@pytest.mark.parametrize("kind", ["Invoice", "Credit Note"])
def test_lines_whose_amounts_differ_say_in_which_other_month_the_document_is(
    settings: Settings, kind: str
) -> None:
    """ISS-0137, rule 6: a line that is dated in another month by mistake is not added, and the advice says where it is. A line of
    another financial year is of another document."""
    rows = [
        line("N1", "400.00", "10.00", kind=kind),
        line("N1", "100.00", "35.00", kind=kind),
        line("N1", "500.00", "45.00", "05-10-2026", kind=kind),
        line("N1", "500.00", "45.00", "28-08-2026", kind=kind),
        line("N1", "500.00", "45.00", "05-09-2025", kind=kind),
    ]
    invoice = kind == "Invoice"
    raw = statement(b2b=b2b(inv("N1"))) if invoice else statement(cdnr=cdnr(note("N1")))
    (entry,) = run(settings, one_register(raw, *rows)).data["mismatches"]
    assert (entry["category"], entry["register"]["taxable_value"]) == ("amount_mismatch", "500.00")
    assert entry["suggested_fix"] == (
        SEVERAL_LINES.format(count=2)
        + ALSO_IN_ANOTHER_MONTH.format(months="August 2026 and October 2026")
        + (SUGGESTED_FIX["amount_mismatch"] if invoice else CREDIT_NOTE_FIX)
    )


@pytest.mark.parametrize(
    ("numbers", "ways"),
    [
        (["n1", "N1"], [["n1", "N1"]]),
        (["N1", "n1"], [["N1", "n1"]]),
        (["N1", "N1"], []),
        (["n1", "n1", "N1", "N1"], []),  # booked twice: the lines that write it as GSTR-2B does
        (["n1", "N1", "n1", "N1"], [["n1", "N1"]]),
    ],
)
def test_one_line_that_writes_the_number_in_another_way_is_enough_for_the_note(
    settings: Settings, numbers: list[str], ways: list[list[str]]
) -> None:
    rows = [line(number, *(S400, ("600.00", "80.00"))[i % 2]) for i, number in enumerate(numbers)]
    result = run(settings, one_register(statement(b2b=b2b(inv("N1"))), *rows))
    assert (matched(result), itc(result)[2]) == ([("invoice", numbers[0] if ways else "N1")], "180.00")
    assert written(result) == [(A, "invoice", way, "N1") for way in ways]
    if ways:
        assert note_refs(result) == [*(f"r@line:{n}" for n in range(2, 2 + len(numbers))), "g@b2b/0/inv/0"]


def test_a_credit_note_in_several_lines_cites_every_line_wherever_it_is_named(settings: Settings) -> None:
    """ISS-0137, rule 10. In three lines it is matched; without one of them it is in doubt, and the match cites both others. So it
    is where GSTR-2B has it without tax and one line of the register has some."""
    thirds = [
        line("C1", *row, kind="Credit Note") for row in (S400, ("500.00", "45.00"), ("100.00", "35.00"))
    ]
    raw = statement(cdnr=cdnr(note("C1")))
    result = run(settings, one_register(raw, *thirds))
    assert (result.outcome, itc(result)[2]) == ("ok", "-180.00")
    result = run(settings, one_register(raw, *thirds[:2]))
    assert result.missing == [f"{DOUBT}{A}/C1"]
    (entry,) = result.data["mismatches"]
    assert (entry["amount"], cited(entry)) == ("-70.00", ["r@line:2", "r@line:3", "g@cdnr/0/nt/0"])
    untaxed = line("C1", "500.00", "0.00", kind="Credit Note")
    raw = statement(cdnr=cdnr(note("C1", cgst=0, sgst=0)))
    assert run(settings, one_register(raw, untaxed, thirds[1])).missing == [f"{DOUBT}{A}/C1"]
    assert run(settings, one_register(raw, untaxed, untaxed)).missing == []


# -- ISS-0158: many lines and many documents with one number ---------------------------------------


def work(what: Callable[[], object]) -> tuple[int, int]:
    """How many calls ``what`` makes, and the most memory that it takes at one time. Counted, as a time is never the same twice."""
    calls = 0

    def count(_frame: object, event: str, _arg: object) -> None:
        nonlocal calls
        calls += event in ("call", "c_call")

    sys.setprofile(count)
    try:
        what()
    finally:
        sys.setprofile(None)
    tracemalloc.start()
    try:
        what()
        return calls, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_many_documents_and_many_lines_of_one_number_take_no_product(settings: Settings) -> None:
    """With three times as many of both, a match and a draft have three times as much to do, and not nine times. So it is for
    invoices, whose lines in other months are named, whether all amounts are equal, none is, or a document is some of the lines
    together; and for credit notes in doubt, where all lines are cited. And so it is where September's books have them and the
    GSTR-2B for August, whether that month has them in its books as well or not (ISS-0149)."""
    JULY_AND_AUGUST, AUGUST_AND_SEPTEMBER, SEPTEMBER = (7, 8), (8, 9), (9, 9)

    def files(
        size: int,
        kind: str,
        booked_in: tuple[int, int],
        booked_at: Callable[[int], int],
        reported_in: int,
        reported_at: Callable[[int], int],
    ) -> Docs:
        rows = [
            line("N1", f"{booked_at(i)}.00", "9.00", f"05-{booked_in[i % 2]:02d}-2026", kind)
            for i in range(2 * size)
        ]
        make = inv if kind == "Invoice" else note
        items = [make("N1", txval=reported_at(i), cgst=9, sgst=9) for i in range(size)]
        raw = statement(
            f"{reported_in:02d}2026", **({"b2b": b2b(*items)} if make is inv else {"cdnr": cdnr(*items)})
        )
        docs = one_register(raw, line("N2", "100.00", "9.00"), *rows)
        if reported_in != 9:
            docs.append(stored("g9", "gstr2b", statement(b2b=b2b(inv("I1")))))
        return [*docs, stored("s", "sales_register", SALES)]

    shapes: list[tuple[str, tuple[int, int], Callable[[int], int], int, Callable[[int], int]]] = [
        ("Invoice", JULY_AND_AUGUST, lambda i: 100, 9, lambda i: 100),
        ("Invoice", JULY_AND_AUGUST, lambda i: 100 + 2 * i, 9, lambda i: 101 + 2 * i),
        ("Invoice", JULY_AND_AUGUST, lambda i: 100, 9, lambda i: 100 * (i + 2)),
        ("Credit Note", JULY_AND_AUGUST, lambda i: 100 + 2 * i, 9, lambda i: 101 + 2 * i),
        ("Invoice", SEPTEMBER, lambda i: 100, 8, lambda i: 100),
        ("Invoice", SEPTEMBER, lambda i: 100 + 2 * i, 8, lambda i: 101 + 2 * i),
        ("Invoice", AUGUST_AND_SEPTEMBER, lambda i: 100 + i, 8, lambda i: 100 + 2 * i),
        ("Credit Note", AUGUST_AND_SEPTEMBER, lambda i: 100 + 2 * i, 8, lambda i: 101 + 2 * i),
    ]
    for n, shape in enumerate(shapes):
        some, many = (files(size, *shape) for size in (150, 450))
        for what in (run, draft):
            what(settings, some)  # for all that is made only once
            little, much = (work(lambda what=what, docs=docs: what(settings, docs)) for docs in (some, many))
            for unit, a, b in zip(("calls", "bytes"), little, much, strict=True):
                assert b < 3.5 * a, f"shape {n}, {what.__name__}: {a} {unit}, then {b}"


def test_how_gstr2b_writes_a_number_is_looked_up_in_the_books_and_not_searched_for() -> None:
    """Counted is how often two numbers are compared. Sixty rows and sixty documents write one number in ways of their own."""
    compared = 0

    class Number(str):
        def __eq__(self, other: object) -> bool:
            nonlocal compared
            compared += 1
            return super().__eq__(other)

        __hash__ = str.__hash__

    ways = ["".join(c.lower() if i >> n & 1 else c for n, c in enumerate("ABCDEF")) for i in range(60)]
    rows = tuple(doc(Number(way), locator=f"line:{i}") for i, way in enumerate(ways))
    theirs = tuple(doc(Number(way), locator=f"/{i}") for i, way in enumerate([*reversed(ways), "abcdef"]))
    view = WrittenDifferently(rows, theirs).view()
    assert (view["register"], view["gstr2b"]) == (ways, "abcdef")
    assert compared < 4 * len(ways)
