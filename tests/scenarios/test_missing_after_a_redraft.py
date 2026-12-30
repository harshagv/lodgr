"""What a return says is missing, however its current version became the current one (ISS-0066).

The rule is ``missing`` in tests/m3_support.py, item 6; what it means for a withdrawn document is in
tests/scenarios/test_document_withdrawal.py, items 5 and 6. Sources: CLAUDE.md non-negotiable 5 ("if a document
is missing or unreadable, say so"), "Sign-off gates" (an approval names the exact version) and "Redrafting over hand
edits"; the user's decision of 2026-12-23 in ISS-0062 (item 7: figures a withdrawn document had only made unknown
may be entered by hand).
Golden: in-gstr3b-2026-09, au-bas-2026q1.

A version is the hash of the figures, and unknown figures look the same whatever is missing. So these
drafts give a version the return had before, while what they lack is something else.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden, load_json, upgraded_from_before_iss_0066
from tests.m3_support import (
    AU_DATASET,
    GSTR2B,
    IN_DATASET,
    PEOPLE_AU,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Firm,
    bring_to,
    canonical_bytes,
    edit,
    figures,
    finish,
    get_return,
    in_document,
    ok,
    put_documents,
    request_draft,
    return_id_of,
    seed_firm,
    sha256_hex,
    take_step,
    withdraw_ok,
    withdrawn_ids,
)

SEPTEMBER, QUARTER = ("2026-09-01", "2026-09-30"), ("2026-07-01", "2026-09-30")
_REGISTER = in_document(SALES_REGISTER)
# Sales registers of September that disagree with one another, by the amount of one invoice.
FILES = {
    "right.csv": _REGISTER,
    "wrong.csv": _REGISTER.replace(b"240000.00", b"204000.00"),
    "third.csv": _REGISTER.replace(b"240000.00", b"240001.00"),
    "fourth.csv": _REGISTER.replace(b"240000.00", b"240002.00"),
    PURCHASE_REGISTER: in_document(PURCHASE_REGISTER),
    GSTR2B: in_document(GSTR2B),
}
TABLE_4 = [PURCHASE_REGISTER, GSTR2B]
NO_REGISTER = ["document.sales_register"]
TWO = ["right.csv", "wrong.csv"]
NO_ORGANISATION, NO_ANSWER = ["profile.xero_organisation"], ["connector.xero"]


def _lacks(task: dict[str, Any], ret: dict[str, Any], missing: list[str]) -> None:
    """The draft task and the return both say that ``missing`` is what the figures lack."""
    assert task["result"]["missing"] == missing, "the draft itself is not the one the case is about"
    assert ret["missing"] == missing, "the return says something else is missing than its draft did"
    assert ret["outcome"] == task["outcome"] == ("unknown" if missing else "ok")
    assert ret["version"] == sha256_hex(canonical_bytes(ret["content"]))


class September:
    """The golden firm's GSTR-3B for September 2026, with the files it is drafted from by name."""

    def __init__(self, h: Harness, names: list[str]) -> None:
        self.h, self.firm = h, seed_firm(h, IN_DATASET, PEOPLE_IN)
        self.ids: dict[str, str] = {}
        self.return_id = ""
        self.upload(names)

    def upload(self, names: list[str]) -> None:
        self.ids |= put_documents(self.h, self.firm, {name: FILES[name] for name in names})

    def withdraw(self, names: list[str]) -> None:
        for name in names:
            withdraw_ok(self.h, self.firm.manager, self.firm.client_id, self.ids[name], "Not the right one")

    def named(self, names: list[str]) -> list[str]:
        """``missing`` for these: a file by its document, anything else as it is."""
        return [f"document:{self.ids[name]}" if name in self.ids else name for name in names]

    def draft(self, missing: list[str]) -> dict[str, Any]:
        """The return once it was drafted (again), lacking ``missing`` and using no withdrawn document."""
        task = request_draft(self.h, self.firm.preparer, self.firm, "GSTR-3B", *SEPTEMBER)
        self.return_id = return_id_of(task)
        ret = self.now()
        _lacks(task, ret, self.named(missing))
        assert withdrawn_ids(ret) == []
        return ret

    def now(self) -> dict[str, Any]:
        return get_return(self.h, self.firm.preparer, self.return_id)

    def _edit(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        answer = edit(self.h, self.firm.preparer, self.return_id, self.now()["version"], entries)
        edited = ok(answer, 200, "edit")
        assert edited == self.now()
        return edited

    def enter(self, fields: list[str]) -> dict[str, Any]:
        return self._edit([{"field": f, "amount": "1.00", "note": "As per books"} for f in fields])

    def clear(self, fields: list[str]) -> dict[str, Any]:
        return self._edit([{"field": f, "clear": True} for f in fields])

    def says(self, ret: dict[str, Any], missing: list[str], flagged: list[str]) -> None:
        """What ``ret`` lacks, and the withdrawn documents it is flagged for; the list of returns agrees."""
        assert ret["missing"] == self.named(missing)
        assert ret["outcome"] == ("unknown" if missing else "ok")
        assert withdrawn_ids(ret) == [self.ids[name] for name in flagged]
        r = self.h.api.get("/api/returns", headers=self.firm.preparer.auth)
        assert [withdrawn_ids(entry) for entry in r.json()] == [withdrawn_ids(ret)]


def _unknown(ret: dict[str, Any]) -> list[str]:
    return [field for field, f in figures(ret).items() if f["status"] == "unknown"]


# -- 1. drafted again ------------------------------------------------------------------------------

# Each step: the files uploaded and those withdrawn before a draft, and what that draft lacks.
Step = tuple[list[str], list[str], list[str]]
IN_CASES: dict[str, list[Step]] = {
    "no-register-then-two": [(TABLE_4, [], NO_REGISTER), (TWO, [], TWO)],
    "two-registers-then-none": [([*TABLE_4, *TWO], [], TWO), ([], TWO, NO_REGISTER)],
    "two-registers-then-two-others": [
        ([*TABLE_4, *TWO], [], TWO),
        (["third.csv", "fourth.csv"], TWO, ["third.csv", "fourth.csv"]),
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
    draft gives a version the return had before, and it is that version: the same figures, the same hash."""
    steps = IN_CASES[case]
    september = September(harness, [])
    versions = []
    for upload, gone, missing in steps:
        september.upload(upload)
        september.withdraw(gone)
        versions.append(september.draft(missing)["version"])
    assert versions[-1] == versions[0], "the case is about a version that comes again"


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
        _lacks(task, ret, missing)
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
        assert quarter.draft("karri-joinery", [])["version"] != first["version"]
    assert quarter.draft("no-such-organisation", NO_ANSWER)["version"] == first["version"]


# -- 2. edited after that --------------------------------------------------------------------------


def test_figures_entered_after_the_redraft_lift_the_flag(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decision 7 in ISS-0062; ISS-0066, point 1. Drafted with no sales register, then
    with two that disagree, of which the wrong one is withdrawn: the draft stays as it is, flagged, and still lacks
    both. With every unknown figure entered at once nothing is missing and nothing flagged, and with all or one of them
    cleared both are back. While one is unknown review is refused for the document. With that one entered too, the
    return goes through to export."""
    september = September(harness, TABLE_4)
    first = september.draft(NO_REGISTER)
    september.upload(TWO)
    drafted = september.draft(TWO)
    assert drafted["version"] == first["version"]
    september.withdraw(["wrong.csv"])
    ret = september.now()
    september.says(ret, TWO, ["wrong.csv"])
    assert ret | {"withdrawn_documents": []} == drafted, "a withdrawal changes nothing but the flag"

    *some, last = _unknown(ret)
    assert len(some) == 19  # Table 3.1: four rows of five columns
    september.says(september.enter([*some, last]), [], [])
    september.says(september.clear([*some, last]), TWO, ["wrong.csv"])
    september.says(september.enter(some), TWO, ["wrong.csv"])
    run_id = bring_to(harness, september.firm, september.return_id, "draft")
    refused = take_step(harness, september.firm.partner2, september.now(), run_id)
    assert refused.status_code == 409 and september.ids["wrong.csv"] in refused.text
    september.says(september.enter([last]), [], [])
    september.says(september.clear([last]), TWO, ["wrong.csv"])
    september.says(september.enter([last]), [], [])
    _, approval = finish(harness, september.firm, september.return_id)
    assert approval["acknowledged_flags"] == sorted([*some, last])


def test_an_edit_after_the_redraft_does_not_bring_the_flag_back(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: CLAUDE.md "Redrafting over hand edits"; tests/m3_support.py item 7 (clearing);
    ISS-0066, point 2. Two registers disagreed, both are withdrawn and the draft is made again: it lacks a register and
    used neither. That stays so whatever is entered and cleared, also from a state with nothing unknown, and when a
    redraft is refused because of a figure entered by hand. Cleared, it is the drafted version again; and with the
    right register uploaded the next redraft lacks nothing."""
    september = September(harness, [*TABLE_4, *TWO])
    first = september.draft(TWO)
    september.withdraw(TWO)
    assert september.draft(NO_REGISTER)["version"] == first["version"]
    one, *others = _unknown(first)

    september.says(september.enter([one]), NO_REGISTER, [])
    september.upload(["right.csv"])
    task = request_draft(harness, september.firm.preparer, september.firm, "GSTR-3B", *SEPTEMBER)
    assert task["outcome"] == "refused"
    september.says(september.now(), NO_REGISTER, [])
    september.says(september.enter(others), [], [])
    september.says(september.clear([one]), NO_REGISTER, [])
    cleared = september.clear(others)
    september.says(cleared, NO_REGISTER, [])
    assert (cleared["version"], cleared["content"]) == (first["version"], first["content"])
    assert _unknown(september.draft([])) == []


def test_the_same_entry_after_another_draft_lacks_what_that_draft_lacks(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: tests/m3_support.py item 6 (a version is the hash of its content); ISS-0066. A
    figure is entered into a draft that lacks a sales register and cleared again; two registers arrive and the
    return is drafted again. The same entry then gives the same version as the first time, but what it lacks
    are the two registers, and it is flagged once one of them is withdrawn."""
    september = September(harness, TABLE_4)
    one = _unknown(september.draft(NO_REGISTER))[0]
    entered = september.enter([one])
    september.says(entered, NO_REGISTER, [])
    september.clear([one])
    september.upload(TWO)
    september.draft(TWO)
    again = september.enter([one])
    assert (again["version"], again["content"]) == (entered["version"], entered["content"])
    september.says(again, TWO, [])
    september.withdraw(["wrong.csv"])
    september.says(september.now(), TWO, ["wrong.csv"])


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
    september = September(harness, [*TABLE_4, *TWO])
    first = september.draft(TWO)
    september.withdraw(["wrong.csv"])
    before = september.now()
    upgraded_from_before_iss_0066(harness)
    assert september.now() == before
    september.says(before, TWO, ["wrong.csv"])
    one, *others = _unknown(first)
    september.says(september.enter([one]), TWO, ["wrong.csv"])
    september.says(september.enter(others), [], [])
    september.says(september.clear([one]), TWO, ["wrong.csv"])
    cleared = september.clear(others)
    september.says(cleared, TWO, ["wrong.csv"])
    assert cleared["version"] == first["version"]
