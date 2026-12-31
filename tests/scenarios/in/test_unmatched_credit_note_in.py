"""A supplier's credit note that GSTR-2B has and the books do not have as reported: no eligible ITC for the month, in
the match and in Table 4(A)(5) of the GSTR-3B draft, until a person has settled it (ISS-0104).

Decided by the user on 2026-12-31, for the time until a practising CA has ruled. Asked what Table 4(A)(5) should show
then, the user answered: "No figure, with reason". Source of the doubt: GSTN, FAQs on Form GSTR-2B
(https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm): the credit of a credit note "shall be reversed under
Table 4(A)(5) of FORM GSTR-3B"; it does not speak of a note that the recipient has not booked. So the credit is too high
without the note, and whose values reduce it is a CA's to say. CLAUDE.md non-negotiable 5: unknown means unknown.

The rule is in the docstring of tests/scenarios/in/test_itc_match_in.py, "Credit notes that are not matched"; the
figures are in the README of golden in-reco-2026q2, section 2a. Golden: in-reco-2026q2, in-gstr3b-2026-09.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pytest

from tests.acceptance_support import Harness
from tests.m2_support import document_bytes, require_list, result_data
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Firm,
    dry_run,
    expected,
    figures,
    get_return,
    in_document,
    post,
    put_documents,
    reconciled,
    request_draft,
    return_id_of,
    seed_firm,
    to_review,
    withdraw_ok,
)

SEPTEMBER = ("2026-09-01", "2026-09-30")
GOLDEN_FIGURES = {f["field"]: f["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
TABLE_4 = [field for field in GOLDEN_FIGURES if field.startswith("4(A)(5)")]
STEEL, TOOLS, TOOLS_KARNATAKA = "29ZZZCS1001A1ZG", "27ZZZCM2002B1ZL", "29ZZZCM2002B1ZH"
NOT_MATCHED = f"match.gstr2b_credit_note:{STEEL}/SS/CN/0032"

HEADER, *ROWS = in_document(PURCHASE_REGISTER).decode().splitlines()
NOTE = f"{STEEL},ZZZ Steel Traders,Credit Note,SS/CN/0032,20-09-2026,29,10000.00,0.00,900.00,900.00,0.00,11800.00"
OTHER_ROWS = [row for row in ROWS if row != NOTE]
assert len(OTHER_ROWS) == len(ROWS) - 1, "the golden register has the credit note as GSTR-2B has it"


def _register(*notes: str) -> bytes:
    """The September register with these rows in place of the credit note's."""
    return "\n".join([HEADER, *OTHER_ROWS, *notes, ""]).encode()


def _statement(change: Callable[[dict[str, Any]], object], name: str = GSTR2B) -> bytes:
    """A golden GSTR-2B with ``change`` made to its ``docdata``."""
    body = json.loads(document_bytes("in-reco-2026q2", name))
    change(body["data"]["docdata"])
    return json.dumps(body).encode()


def _note(docdata: dict[str, Any]) -> dict[str, Any]:
    """SS/CN/0032 of ZZZ Steel Traders in GSTR-2B."""
    note: dict[str, Any] = docdata["cdnr"][0]["nt"][0]
    assert (docdata["cdnr"][0]["ctin"], note["ntnum"], note["typ"]) == (STEEL, "SS/CN/0032", "C")
    return note


def _add_note(docdata: dict[str, Any], gstin: str, **change: Any) -> None:
    """One more credit note in GSTR-2B: SS/CN/0032 with ``change``, of the supplier ``gstin``."""
    docdata["cdnr"].append(docdata["cdnr"][0] | {"ctin": gstin, "nt": [_note(docdata) | change]})


def _heads(igst: str, cgst: str, sgst: str, total: str) -> dict[str, str]:
    return {"igst": igst, "cgst": cgst, "sgst": sgst, "cess": "0.00", "total": total}


def _september(h: Harness, register: bytes, statement: bytes) -> Firm:
    firm = seed_firm(h, IN_DATASET, PEOPLE_IN)
    sales = in_document(SALES_REGISTER)
    put_documents(h, firm, {SALES_REGISTER: sales, PURCHASE_REGISTER: register, GSTR2B: statement})
    return firm


def _match_and_draft(h: Harness, firm: Firm) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """September matched and drafted: the task of the match, the task of the draft, the return. The match and the
    draft lack the same."""
    match = reconciled(h, firm, "gstr2b_itc", SEPTEMBER)
    draft = request_draft(h, firm.preparer, firm, "GSTR-3B", *SEPTEMBER)
    ret = get_return(h, firm.preparer, return_id_of(draft))
    assert match["outcome"] == draft["outcome"] == ret["outcome"], (match["summary"], draft["summary"])
    lacking = [sorted(what["missing"]) for what in (match["result"], draft["result"], ret)]
    assert lacking[0] == lacking[1] == lacking[2]
    return match, draft, ret


def _amounts(ret: dict[str, Any]) -> dict[str, str | None]:
    return {field: f["amount"] for field, f in figures(ret).items()}


def _has_no_itc(
    match: dict[str, Any], draft: dict[str, Any], ret: dict[str, Any], missing: list[str]
) -> None:
    """Unknown for exactly these reasons: Table 4(A)(5) has no figure, Table 3.1 is the golden one, and the
    one line that is read first gives no eligible ITC and says how many credit notes are the reason."""
    assert match["outcome"] == "unknown", f"a credit note was passed over: {match['summary']}"
    assert sorted(ret["missing"]) == sorted(missing)
    assert _amounts(ret) == GOLDEN_FIGURES | dict.fromkeys(TABLE_4)
    figs = figures(ret)
    assert {(figs[f]["status"], figs[f]["computed_amount"]) for f in TABLE_4} == {("unknown", None)}
    eligible = result_data(match)["totals"]["eligible_itc"]["total"]
    assert eligible not in match["summary"].replace(",", ""), "an amount that is too high reads as the result"
    notes = sum(entry.startswith("match.gstr2b_credit_note:") for entry in missing)
    for task in (match, draft):
        said = [s for s in re.split(r"(?<=\.)\s+", task["summary"]) if "credit note" in s.lower()]
        assert re.search(rf"\b{notes}\b", " ".join(said)), task["summary"]
        assert "by hand" in task["summary"].lower(), task["summary"]


def _advises(text: str, book_it: bool) -> None:
    """The way on for a credit note: what it does to the credit, then to book it and upload the register again, if
    that can help, or to enter the figure by hand. Never that its ITC is held or not taken, which is right for an
    invoice only: for a credit note it would mean that nothing is lost by waiting."""
    text = text.lower()
    assert "credit note" in text and re.search("reduc|revers", text), text
    assert "by hand" in text, text
    assert not re.search("no itc is taken|itc is held", text), text
    if book_it:
        assert "upload" in text and "register" in text, text


# -- 1. no figure, with the reason -----------------------------------------------------------------

HALF = NOTE.replace("10000.00,0.00,900.00,900.00,0.00,11800.00", "5000.00,0.00,450.00,450.00,0.00,5900.00")
LATE = NOTE.replace("20-09-2026", "28-08-2026")
WITHOUT_IT = _heads("59422.21", "12600.00", "12600.00", "84622.21")
# How the books have the note, the GSTR-2B, the category and the amount of the note's entry, the register's ITC and
# the ITC on hold.
Way = tuple[list[str], bytes, str, str, dict[str, str], dict[str, str]]
WAYS: dict[str, Way] = {
    "not-booked": (
        [],
        in_document(GSTR2B),
        "missing_in_register",
        "-1800.00",
        WITHOUT_IT,
        _heads("13022.21", "3600.00", "3600.00", "20222.21"),
    ),
    "other-amounts": (
        [HALF],
        in_document(GSTR2B),
        "amount_mismatch",
        "-900.00",
        _heads("59422.21", "12150.00", "12150.00", "83722.21"),
        _heads("13022.21", "3150.00", "3150.00", "19322.21"),
    ),
    "other-supplier": (
        [NOTE.replace(STEEL, TOOLS_KARNATAKA)],
        in_document(GSTR2B),
        "gstin_mismatch",
        "-1800.00",
        _heads("59422.21", "11700.00", "11700.00", "82822.21"),
        _heads("13022.21", "2700.00", "2700.00", "18422.21"),
    ),
    "booked-in-october": (
        [NOTE.replace("20-09-2026", "02-10-2026")],
        in_document(GSTR2B),
        "missing_in_register",
        "-1800.00",
        WITHOUT_IT,
        _heads("13022.21", "3600.00", "3600.00", "20222.21"),
    ),
    "reported-late": (
        [LATE],
        _statement(lambda docdata: _note(docdata).update(dt="28-08-2026")),
        "missing_in_register",
        "-1800.00",
        WITHOUT_IT,
        _heads("13022.21", "3600.00", "3600.00", "20222.21"),
    ),
}


@pytest.mark.parametrize("way", list(WAYS))
def test_month_with_an_unmatched_credit_note_has_no_eligible_itc(harness: Harness, way: str) -> None:
    """Golden: in-reco-2026q2 README section 2a, in-gstr3b-2026-09. GSTR-2B has the credit note SS/CN/0032 (CGST 900.00,
    SGST 900.00). The books do not have it; have it with half the amounts, under the supplier's other GSTIN, or dated
    2 October; or have it as reported, but dated 28 August, so that it is no row of September. Each time the match
    and Table 4(A)(5) are unknown and missing names the note, where they had 64,400.00 and 9,000.00 each. What is matched
    keeps its entries and totals. The advice is one for a credit note; for the one of August it does not have to speak of
    the register, because booking it again changes nothing.
    Sources: the user's decision of 2026-12-31 ("No figure, with reason"); GSTN GSTR-2B FAQ,
    https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm."""
    booked, statement, category, amount, register_itc, on_hold = WAYS[way]
    firm = _september(harness, _register(*booked), statement)
    match, draft, ret = _match_and_draft(harness, firm)
    _has_no_itc(match, draft, ret, [NOT_MATCHED])

    assert result_data(match)["totals"] == {
        "register_itc": register_itc,
        "gstr2b_itc": _heads("48784.21", "14220.00", "14220.00", "77224.21"),
        "eligible_itc": _heads("46400.00", "9000.00", "9000.00", "64400.00"),
        "itc_on_hold": on_hold,
    }
    mismatches = require_list(result_data(match), "mismatches", match)
    notes = [m for m in mismatches if m["document_type"] == "credit_note"]
    assert [(m["category"], m["amount"]) for m in notes] == [(category, amount)]
    _advises(notes[0]["suggested_fix"], book_it=way != "reported-late")
    if way != "reported-late":
        assert "upload" in draft["summary"].lower(), draft["summary"]


def test_every_unmatched_credit_note_is_named(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 2a. Two suppliers have a credit note SS/CN/0032: the books lack the one, and
    have the other in small letters at half the amount. GSTR-2B also has the reverse-charge invoice of 3c. All three
    are reasons, each named once; the notes with their suppliers, as the number alone does not tell them apart, and
    with the number as GSTR-2B writes it. Source: the user's decision of 2026-12-31 ("No figure, with reason")."""
    two = _statement(lambda docdata: _add_note(docdata, TOOLS), "gstr2b_092026_reverse_charge.json")
    other = HALF.replace(STEEL, TOOLS).replace("SS/CN/0032", "ss/cn/0032")
    match, draft, ret = _match_and_draft(harness, _september(harness, _register(other), two))
    theirs = f"match.gstr2b_credit_note:{TOOLS}/SS/CN/0032"
    _has_no_itc(match, draft, ret, [NOT_MATCHED, theirs, "ruling.gstr2b_reverse_charge"])


# -- 2. the way back to a figure -------------------------------------------------------------------


def test_figure_comes_back_when_the_credit_note_is_booked_as_reported(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. The register lacks the credit note, so the draft has no Table 4(A)(5) and cannot be sent
    for review. The note is booked as the supplier reported it, the register uploaded again and the one it replaces
    withdrawn, as the two differ (test_itc_match_in.py, "Several purchase registers"): the match is ok, the redraft is the
    golden one (46,400.00 / 8,100.00 / 8,100.00 / 0.00), lacks nothing and goes to review. Source: the user's decision of
    2026-12-31 (unknown until it is settled, not for ever)."""
    firm = _september(harness, _register(), in_document(GSTR2B))
    match, draft, ret = _match_and_draft(harness, firm)
    _has_no_itc(match, draft, ret, [NOT_MATCHED])
    run = dry_run(harness, firm.preparer, ret["return_id"], ret["version"])
    step = {"version": ret["version"], "dry_run_id": run["dry_run_id"]}
    assert post(harness, firm.preparer, ret["return_id"], "request-review", step).status_code == 409

    (replaced,) = [document_id for document_id, name in firm.files.items() if name == PURCHASE_REGISTER]
    put_documents(harness, firm, {"booked.csv": _register(NOTE)})
    withdraw_ok(harness, firm.manager, firm.client_id, replaced, "Without the credit note")
    match, _, ret = _match_and_draft(harness, firm)
    assert (match["outcome"], ret["missing"]) == ("ok", [])
    assert _amounts(ret) == GOLDEN_FIGURES
    to_review(harness, firm, ret["return_id"])


# -- 3. what stays as it is ------------------------------------------------------------------------


def _without_tax(docdata: dict[str, Any]) -> None:
    _add_note(docdata, TOOLS, ntnum="MT/CN/0009", txval=1000, val=1000, igst=0, cgst=0, sgst=0, cess=0)


# The GSTR-2B, whether the books have SS/CN/0032, and whether the figures are the golden ones (None: not said here).
NO_DOUBT: dict[str, tuple[bytes, bool, bool]] = {
    "debit-note-not-booked": (document_bytes("in-reco-2026q2", "gstr2b_092026_debit_note.json"), True, True),
    "credit-note-without-tax": (_statement(_without_tax), True, True),
    "credit-note-only-in-the-books": (_statement(lambda docdata: docdata["cdnr"].clear()), True, False),
    "credit-note-with-itc-not-available": (
        _statement(lambda docdata: _note(docdata).update(itcavl="N")),
        False,
        False,
    ),
}


@pytest.mark.parametrize("case", list(NO_DOUBT))
def test_what_does_not_raise_the_credit_leaves_the_figure(harness: Harness, case: str) -> None:
    """Golden: in-reco-2026q2 README section 2a. No doubt of this kind, so no month loses its figure. A debit note that
    only GSTR-2B has is credit that is held, as for an invoice (VL/889 of the golden month); a credit note without tax
    takes nothing off: the golden figures. A credit note that only the books have, and one with itcavl "N", wait for a CA
    in ISS-0020: they still give a figure, and which one is not said here. Sources: CGST Rules rule 36(4)(b),
    https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html;
    the user's decision of 2026-12-31, which is about a note that is not matched and reduces the credit."""
    statement, booked, golden_figures = NO_DOUBT[case]
    firm = _september(harness, _register(*[NOTE] * booked), statement)
    match, _, ret = _match_and_draft(harness, firm)
    assert (match["outcome"], ret["missing"]) == ("ok", []), match["summary"]
    if golden_figures:
        assert _amounts(ret) == GOLDEN_FIGURES
    assert None not in _amounts(ret).values()
