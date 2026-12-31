"""What a return says is missing, however its current version became the current one (ISS-0066).

The rule is ``missing`` in tests/m3_support.py, item 6; what it means for a withdrawn document is in
tests/scenarios/test_document_withdrawal.py, items 5 and 6. Sources: CLAUDE.md non-negotiable 5 ("if a document
is missing or unreadable, say so"), "Sign-off gates" (an approval names the exact version) and "Redrafting over hand
edits"; the user's decision of 2026-12-23 in ISS-0062 (item 7: figures a withdrawn document had only made unknown
may be entered by hand).
Golden: in-gstr3b-2026-09, in-reco-2026q2, au-bas-2026q1.

Unknown figures look the same whatever is missing. So these drafts have the figures the return had before, while what they
lack is something else, and ``missing`` cannot be told from the figures. A red flag says why a table has no figure (decided on
2027-01-01: tests/scenarios/test_drafted_without_figure.py); once that is built, only a draft that lacks the same gives the same version.
So the cases compare what is left without that flag (``but_why``). Files that could not be read or that do not fit together have
flags of their own, which name them (tests/scenarios/test_documents_not_read.py,
tests/scenarios/in/test_documents_that_do_not_fit_in.py).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden, load_json, upgraded_from_before_iss_0066
from tests.m2_support import document_bytes
from tests.m3_support import (
    AU_DATASET,
    GSTR2B,
    PEOPLE_AU,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Firm,
    September,
    bring_to,
    but_notes,
    but_why,
    edit,
    finish,
    get_return,
    in_document,
    lacks,
    ok,
    request_draft,
    return_id_of,
    seed_firm,
    take_step,
    unknown_fields,
)

SEPTEMBER, QUARTER = ("2026-09-01", "2026-09-30"), ("2026-07-01", "2026-09-30")
_REGISTER = in_document(SALES_REGISTER)
FILES = {
    # Sales registers of September that disagree with one another, by the amount of one invoice.
    "right.csv": _REGISTER,
    "wrong.csv": _REGISTER.replace(b"240000.00", b"204000.00"),
    PURCHASE_REGISTER: in_document(PURCHASE_REGISTER),
    GSTR2B: in_document(GSTR2B),
    # GSTR-2Bs of September that each have a document whose treatment awaits a CA's ruling.
    "isd.json": document_bytes("in-reco-2026q2", "gstr2b_092026_isd.json"),
    "reverse-charge.json": document_bytes("in-reco-2026q2", "gstr2b_092026_reverse_charge.json"),
}
TABLE_4 = [PURCHASE_REGISTER, GSTR2B]
NO_REGISTER = ["document.sales_register"]
TWO = ["right.csv", "wrong.csv"]
BOOKS = ["right.csv", PURCHASE_REGISTER]  # all but a GSTR-2B
NO_GSTR2B, ISD, REVERSE_CHARGE = ["document.gstr2b"], ["ruling.gstr2b_isd"], ["ruling.gstr2b_reverse_charge"]
NO_ORGANISATION, NO_ANSWER = ["profile.xero_organisation"], ["connector.xero"]


# -- 1. drafted again ------------------------------------------------------------------------------

# Each step: the files uploaded and those withdrawn before a draft, and what that draft lacks.
Step = tuple[list[str], list[str], list[str]]
IN_CASES: dict[str, list[Step]] = {
    "no-gstr2b-then-a-ruling": [(BOOKS, [], NO_GSTR2B), (["isd.json"], [], ISD)],
    "a-ruling-then-no-gstr2b": [([*BOOKS, "isd.json"], [], ISD), ([], ["isd.json"], NO_GSTR2B)],
    "one-ruling-then-another": [
        ([*BOOKS, "isd.json"], [], ISD),
        (["reverse-charge.json"], ["isd.json"], REVERSE_CHARGE),
    ],
    "an-earlier-version-again": [
        (TABLE_4, [], NO_REGISTER),
        (["right.csv"], [], []),
        (["wrong.csv"], [], TWO),
        ([], TWO, NO_REGISTER),
    ],
    "the-other-half-of-the-match": [
        (["right.csv", GSTR2B], [], ["document.purchase_register"]),
        ([PURCHASE_REGISTER], [GSTR2B], ["document.gstr2b"]),
    ],
}


@pytest.mark.parametrize("case", list(IN_CASES))
def test_a_redraft_says_what_is_missing_now(harness: Harness, case: str) -> None:
    """Golden: in-gstr3b-2026-09. Sources: CLAUDE.md non-negotiable 5; ISS-0066, point 1. September is drafted more than
    once while documents come and go. Each time the return lacks exactly what that draft's task says. The last
    draft has the figures of the first; where it also lacks the same, it is the same version."""
    steps = IN_CASES[case]
    september = September(harness, FILES, [])
    drafts = []
    for upload, gone, missing in steps:
        september.upload(upload)
        september.withdraw(gone)
        drafts.append(september.draft(missing))
    first, last = drafts[0], drafts[-1]
    assert but_why(last["content"]) == but_why(first["content"]), "the case is about figures that come again"
    if last["missing"] == first["missing"]:
        assert last["version"] == first["version"]


class Quarter:
    """The golden client's BAS for the September 2026 quarter; what is missing are facts and Xero."""

    def __init__(self, h: Harness) -> None:
        self.h, self.firm = h, seed_firm(h, AU_DATASET, PEOPLE_AU)

    def draft(self, organisation: str | None, missing: list[str]) -> dict[str, Any]:
        """The return drafted (again) with that Xero organisation in the client's profile, or none."""
        facts = dict(load_json(golden(AU_DATASET) / "clients.json")["clients"][0]["profile"])
        del facts["xero_organisation"]
        if organisation is not None:
            facts["xero_organisation"] = organisation
        r = self.h.put_profile(self.firm.tenant_id, self.firm.client_id, facts)
        assert r.status_code == 200, r.text[:300]
        task = request_draft(self.h, self.firm.preparer, self.firm, "BAS", *QUARTER)
        ret = get_return(self.h, self.firm.preparer, return_id_of(task))
        lacks(task, ret, missing)
        return ret


@pytest.mark.parametrize("between", ["nothing", "a-complete-draft"])
def test_a_redraft_of_a_bas_says_what_is_missing_now(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str], between: str
) -> None:
    """Golden: au-bas-2026q1. Sources: CLAUDE.md non-negotiable 5; ISS-0066, point 1. The first draft lacks the client's
    Xero organisation. In the last one it is there and Xero does not know it, so what is missing is an answer from
    Xero, for the same three unknown labels. In one case the BAS was complete in between."""
    quarter = Quarter(harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_DATASET) / "sim")))
    first = quarter.draft(None, NO_ORGANISATION)
    if between == "a-complete-draft":
        assert but_why(quarter.draft("karri-joinery", [])["content"]) != but_why(first["content"])
    last = quarter.draft("no-such-organisation", NO_ANSWER)
    assert but_why(last["content"]) == but_why(first["content"])


# -- 2. edited after that --------------------------------------------------------------------------


def test_figures_entered_after_the_redraft_lift_the_flag(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decision 7 in ISS-0062; ISS-0066, point 1. Drafted with no GSTR-2B, then with one
    that has a document awaiting a ruling and that is withdrawn: the draft stays as it is, flagged, and still lacks the
    ruling. With every unknown figure entered at once nothing is missing and nothing flagged, and with all or one of them
    cleared both are back. While one is unknown review is refused for the document. With that one entered too, the
    return goes through to export."""
    september, gone = September(harness, FILES, BOOKS), ["isd.json"]
    first = september.draft(NO_GSTR2B)
    september.upload(gone)
    drafted = september.draft(ISD)
    assert but_why(drafted["content"]) == but_why(first["content"])
    september.withdraw(gone)
    ret = september.now()
    september.says(ret, ISD, gone)
    assert ret | {"withdrawn_documents": []} == drafted, "a withdrawal changes nothing but the flag"

    *some, last = unknown_fields(ret)
    assert len(some) == 3  # Table 4(A)(5): one row of four columns
    september.says(september.enter([*some, last]), [], [])
    september.says(september.clear([*some, last]), ISD, gone)
    september.says(september.enter(some), ISD, gone)
    run_id = bring_to(harness, september.firm, september.return_id, "draft")
    refused = take_step(harness, september.firm.partner2, september.now(), run_id)
    assert refused.status_code == 409 and september.ids["isd.json"] in refused.text
    september.says(september.enter([last]), [], [])
    september.says(september.clear([last]), ISD, gone)
    september.says(september.enter([last]), [], [])
    _, approval = finish(harness, september.firm, september.return_id)
    assert approval["acknowledged_flags"] == sorted([*some, last])


def test_an_edit_after_the_redraft_does_not_bring_the_flag_back(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: CLAUDE.md "Redrafting over hand edits"; tests/m3_support.py item 7 (clearing);
    ISS-0066, point 2. A GSTR-2B awaited a ruling, it is withdrawn and the draft is made again: it lacks a GSTR-2B and
    used none. That stays so whatever is entered and cleared, also from a state with nothing unknown, and when a
    redraft is refused because of a figure entered by hand. Cleared, it is the drafted version again; and with the
    right GSTR-2B uploaded the next redraft lacks nothing."""
    september = September(harness, FILES, [*BOOKS, "isd.json"])
    first = september.draft(ISD)
    september.withdraw(["isd.json"])
    second = september.draft(NO_GSTR2B)
    assert but_why(second["content"]) == but_why(first["content"])
    one, *others = unknown_fields(second)

    september.says(september.enter([one]), NO_GSTR2B, [])
    september.upload([GSTR2B])
    task = request_draft(harness, september.firm.preparer, september.firm, "GSTR-3B", *SEPTEMBER)
    assert task["outcome"] == "refused"
    september.says(september.now(), NO_GSTR2B, [])
    september.says(september.enter(others), [], [])
    september.says(september.clear([one]), NO_GSTR2B, [])
    cleared = september.clear(others)
    september.says(cleared, NO_GSTR2B, [])
    assert (cleared["version"], cleared["content"]) == (second["version"], second["content"])
    assert unknown_fields(september.draft([])) == []


def test_the_same_entry_after_another_draft_lacks_what_that_draft_lacks(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: tests/m3_support.py item 6; ISS-0066. A figure is entered into a draft that lacks a GSTR-2B
    and cleared again; one arrives that awaits a ruling, and the return is drafted again. The same entry then gives the
    same figures as the first time, but what it lacks is the ruling, and it is flagged once that GSTR-2B is
    withdrawn."""
    september = September(harness, FILES, BOOKS)
    one = unknown_fields(september.draft(NO_GSTR2B))[0]
    entered = september.enter([one])
    september.says(entered, NO_GSTR2B, [])
    september.clear([one])
    september.upload(["isd.json"])
    september.draft(ISD)
    again = september.enter([one])
    assert but_why(again["content"]) == but_why(entered["content"])
    september.says(again, ISD, [])
    september.withdraw(["isd.json"])
    september.says(september.now(), ISD, ["isd.json"])


def test_an_edited_bas_lacks_what_its_last_draft_lacked(harness: Harness) -> None:
    """Golden: au-bas-2026q1. Sources: CLAUDE.md non-negotiable 5; ISS-0066. The last draft of the BAS lacks an answer from
    Xero, the one before it the organisation. With one label entered by hand it still lacks that answer, with all
    three nothing, and with one cleared the answer again."""
    quarter = Quarter(harness)  # its simulator address answers nobody
    quarter.draft(None, NO_ORGANISATION)
    ret = quarter.draft("karri-joinery", NO_ANSWER)
    firm: Firm = quarter.firm

    def change(ret: dict[str, Any], fields: list[str], change: dict[str, Any]) -> dict[str, Any]:
        entries = [{"field": field, **change} for field in fields]
        return ok(edit(harness, firm.preparer, ret["return_id"], ret["version"], entries), 200, "edit")

    by_hand, clear = {"amount": "1.00", "note": "As per books"}, {"clear": True}
    found = []
    for fields, how in ((["G1"], by_hand), (["1A", "1B"], by_hand), (["1A"], clear), (["G1", "1B"], clear)):
        ret = change(ret, fields, how)
        found.append(ret["missing"])
    assert found == [NO_ANSWER, [], NO_ANSWER, NO_ANSWER]


# -- 3. drafted before this was recorded -----------------------------------------------------------


def test_a_return_drafted_before_the_record_says_what_it_said(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: CLAUDE.md non-negotiable 5, "Sign-off gates"; ISS-0066. Two registers disagreed when
    an older installation drafted the return, and one was withdrawn. After the upgrade the return is what it was: it
    lacks both and is flagged for the one. Entering and clearing figures by hand gives what it always gave."""
    september = September(harness, FILES, [*TABLE_4, *TWO])
    first = september.draft(TWO)
    september.withdraw(["wrong.csv"])
    before = september.now()
    upgraded_from_before_iss_0066(harness)
    assert but_notes(september.now()) == but_notes(before)
    september.says(before, TWO, ["wrong.csv"])
    one, *others = unknown_fields(first)
    september.says(september.enter([one]), TWO, ["wrong.csv"])
    september.says(september.enter(others), [], [])
    september.says(september.clear([one]), TWO, ["wrong.csv"])
    cleared = september.clear(others)
    september.says(cleared, TWO, ["wrong.csv"])
    assert cleared["version"] == first["version"]
