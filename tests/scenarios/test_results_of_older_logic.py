"""A result made by an older computation is flagged, and a return that rests on one goes no further (ISS-0081).

Decided by the user on 2026-12-25 (issues/, ISS-0081, USER DECISION): a result made by an older computation is
flagged; a return that rests on one is refused for review, approval and export until it is redrafted, as for a
withdrawn document (ISS-0062, ISS-0064); what was exported stays, with its flag. The rest follows from CLAUDE.md:
non-negotiables 1, 3 and 5, "Sign-off gates" (an approval names the exact version approved), "Audit trail",
"Redrafting over hand edits", and from tests/scenarios/test_document_withdrawal.py, items 5 and 6, which this goes
beside. Golden: in-gstr3b-2026-09, in-reco-2026q2, au-bas-2026q1, au-reco-2026q1.

Interface (Team 1, 2026-12-25)
==============================

1. **Computations and their revisions.** ``app.computations.REVISIONS`` is a dict with a whole number for each
   computation that gives figures: the reconciliations by their ``kind`` (``bank``, ``gstr2b_itc``,
   ``ledger_vs_feed``) and the returns by their ``form`` (``GSTR-3B``, ``BAS``); one built later is added with it. The
   dict is read each time a result is made and each time one is shown. That is how these tests make a result look
   old: they raise the number afterwards.
   A fix raises the number of a computation by one, whatever it changes in it, when for the same documents, facts and
   rules it changes

   - a figure, or whether there is one; or
   - which figures carry a red flag that has to be acknowledged, so that one carries a flag it did not carry before
     (the user's decision of 2026-12-25, ISS-0086: whoever approves an older draft would never see it). A new code
     does, and so does an old one on another figure, in more cases, or beside another flag: the approver
     acknowledges a figure for what it carries.

   No other change does: a flag taken away, the lines a flag cites, a wording, a longer ``not_prepared``, or a new category
   of mismatch or finding of a reconciliation whose figures stay, because nobody acknowledges those.

2. **Older.** A result is older when a computation that made it had a lower revision then than it has now, or when
   nothing about it is on record: then code from before ISS-0081 made it.
   - A match and a bank reconciliation are made by their own computation.
   - A BAS is made by ``BAS``.
   - A GSTR-3B is made by ``GSTR-3B`` **and** ``gstr2b_itc``: Table 4(A)(5) is that match, run again from the documents
     when the draft is made (app/returns/gstr3b.py). A stored match is never read. So a draft made today is not
     older, whatever older match there is for its month; and running the match again does nothing for an
     older draft.
   - What counts is the run, not the request: work queued before a correction and done after it is new.
   - A changed rule pack makes nothing older, for now (the user's decision of 2026-12-25): most changes of a pack touch
     no figure, and a flag on every return would soon mean nothing. After one that does, a person has to know that
     the return needs a redraft (README says so).
   The record is made with the result and stands beside it, never in what a version hashes, because approvals name
   the version. It is in a table of its own, so that an existing database needs no more than a start. All else about
   how it is kept is up to the build.

3. **Where it is seen.** One key, ``older_computation``, true or false, beside every ``withdrawn_documents``: on each
   task (``GET /api/tasks/{id}``), return (``GET /api/returns/{id}``, each entry of ``GET /api/returns``, and wherever else a
   return is answered) and export record (``exports[]`` and the answer to an export). For a return it is about the
   current version, for an export record about the version as it was exported: a redraft clears the one and leaves
   the other. Whoever may read the result sees it.
   False for a task with no figures of these computations: not finished, refused, not implemented, and Intake's.
   It is worked out when it is read. Outcome, summary, data, ``content``, ``version``, state, approvals, dry runs, exports
   and the exported bytes stay as they were, and nothing is written to the audit log.

4. **An older return goes no further.** While ``older_computation`` of the return is true:

   | state | refused, 409 | the way on |
   |---|---|---|
   | ``draft`` | ``request-review`` | redraft |
   | ``in_review`` | ``approve`` | reopen, redraft, send for review again |
   | ``approved`` | ``exports`` (any format) | reopen, redraft, have it approved again |
   | ``exported`` | ``exports`` once more | reopen, redraft, have it approved again |

   - **For everyone,** with no override. An approver who acknowledged the red flags before has not acknowledged this:
     the approval stays in ``approvals`` as it was, and nothing can be exported on it.
   - **Order.** In the place of the refusal for a withdrawn document: after who asks, which return, its state, its
     version and its approval, whose answers do not change; before the dry run, unknown figures and red flags. When
     the version also used a withdrawn document, the answer is that refusal, as it is without this one (it may say
     both): the way on is the same.
   - **``detail``** is a string with the words "older computation" and the steps on: "redraft", in review also "reopen",
     approved and exported also "approve", in any form. No file name and nobody's name or id.
   - **Figures set by hand** stand in the way of a redraft (CLAUDE.md "Redrafting over hand edits"), so the answer
     says so: while the version has any (``edited`` or ``preparer_entered``), it has the word "clear" and the field of each.
     With none it has neither. The redraft itself is refused as ever, naming them, and changes nothing.
   - **Nothing changes.** A refused approval or export is in the audit log, as for a withdrawn document
     (tests/m3_support.py item 9); a refused request for review is not.

5. **What clears it.** For a return only a redraft that was recorded, also when it gives the very same version again:
   the correction need not concern this client. The old approval does not come back with it. Not reopening, a
   dry run, an upload, a refused redraft, the redraft of another return, or an edit: the new version of an edit is as
   old as the one it was made from, also when every figure was set by hand or the edits are cleared again.
   A reconciliation is not redrafted. It is run again; the new result is not flagged and the old one stays so.

6. **Still allowed** on an older return: reading, dry runs, edits, reopening, redrafting, and downloading an export
   made before.

NOT COVERED: calendars, digests and health checks, whose key is false whatever made them: nothing of theirs is
approved or exported, and they are made again as a matter of course. Results of newer code read by older code (an
upgrade taken back). And that a fix raises the number: no test can tell that a figure was meant to change, or that
an old flag now stands in more cases. One can tell that a code is new: ``FLAG_CODES`` below; and a change that Team 1
ruled beforehand can be listed before it is built: ``RULED_CHANGES``.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.acceptance_support import ROOT, Harness, golden, upgraded_from_before_iss_0081
from tests.m2_support import document_bytes
from tests.m3_support import (
    AU_DATASET,
    IN_DATASET,
    IN_DOCS,
    MAY_TAKE_STEP,
    PEOPLE_AU,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    REFUSED_EVENT,
    SALES_REGISTER,
    STEP_STATUS,
    UNKNOWN_ID,
    Firm,
    answers_to_others,
    audit_rows,
    bootstrap_partner,
    bring_to,
    bring_to_prepared_by_two,
    but_notes,
    draft_payload,
    dry_run,
    edit,
    export_again,
    exported_files,
    figures,
    finish,
    flagged_fields,
    get_return,
    in_document,
    is_older,
    logged_at_most,
    ok,
    put_documents,
    reconciled,
    refusal_event,
    reopen,
    request_draft,
    return_id_of,
    seed_firm,
    submit_as,
    take_step,
    task_as,
    to_review,
    withdraw_ok,
    withdrawn_ids,
)

IN_RECO, AU_RECO = "in-reco-2026q2", "au-reco-2026q1"
AU_STATEMENT = "bank_statement_2026q1.csv"
SEPTEMBER, OCTOBER = ("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-10-31")
QUARTER = ("2026-07-01", "2026-09-30")
MONTH_OR_QUARTER = {"GSTR-3B": SEPTEMBER, "BAS": QUARTER}
BANK_DOCS = ["bank_2026-07.csv", "bank_2026-08.csv", "bank_2026-09.csv", "tally_daybook_2026q2.xml"]
# The ways a result comes to be older: made before there was a record of its computation, or made by a revision
# that has been raised since (then the computation's name).
NO_RECORD = "before-the-record"
AGES = {"GSTR-3B": (NO_RECORD, "GSTR-3B", "gstr2b_itc"), "BAS": (NO_RECORD, "BAS")}
EVERY_AGE = [(form, age) for form, ages in AGES.items() for age in ages]
BY_HAND = "3.1(e).taxable_value"
ITC = [f"4(A)(5).{column}" for column in ("integrated_tax", "central_tax", "state_ut_tax", "cess")]


def _raise_revision(monkeypatch: pytest.MonkeyPatch, computation: str) -> None:
    """A fix of ``computation`` was installed: its revision is one higher than when it made a result."""
    from app.computations import REVISIONS  # here, so that only the tests that need it fail without it

    monkeypatch.setitem(REVISIONS, computation, REVISIONS[computation] + 1)


def _make_older(h: Harness, monkeypatch: pytest.MonkeyPatch, age: str) -> None:
    """Every result there is becomes older (for a revision: every result of that computation)."""
    if age == NO_RECORD:
        upgraded_from_before_iss_0081(h)
    else:
        _raise_revision(monkeypatch, age)


Drafted = tuple[Harness, Firm, dict[str, Any]]


@pytest.fixture
def firm_for(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> Callable[[str], tuple[Harness, Firm]]:
    """The firm of a dataset, with every document its figures come from uploaded and classified."""

    def build(dataset: str) -> tuple[Harness, Firm]:
        if dataset in (AU_DATASET, AU_RECO):
            h = harness_factory(LODGR_SIM_URL=start_simulator(golden(dataset) / "sim"))
            firm = seed_firm(h, dataset, PEOPLE_AU)
            put_documents(h, firm, {AU_STATEMENT: document_bytes(AU_RECO, AU_STATEMENT)})
            return h, firm
        h = harness_factory()
        firm = seed_firm(h, dataset, PEOPLE_IN)
        files = {name: in_document(name) for name in IN_DOCS}
        if dataset == IN_RECO:
            files |= {name: document_bytes(IN_RECO, name) for name in BANK_DOCS}
        put_documents(h, firm, files)
        return h, firm

    return build


@pytest.fixture
def drafted(firm_for: Callable[[str], tuple[Harness, Firm]]) -> Callable[[str], Drafted]:
    """The golden draft of a form, and the task that made it."""

    def build(form: str) -> Drafted:
        h, firm = firm_for(IN_DATASET if form == "GSTR-3B" else AU_DATASET)
        return h, firm, _draft(h, firm, form)

    return build


def _draft(h: Harness, firm: Firm, form: str, period: tuple[str, str] | None = None) -> dict[str, Any]:
    """The task of a draft requested and made now: never older, also when it is refused."""
    task = request_draft(h, firm.preparer, firm, form, *(period or MONTH_OR_QUARTER[form]))
    assert is_older(task) is False
    return task


def _match(h: Harness, firm: Firm, kind: str, period: tuple[str, str]) -> dict[str, Any]:
    """The task of a reconciliation requested and made now: never older."""
    task = reconciled(h, firm, kind, period)
    assert is_older(task) is False
    return task


def _listed(h: Harness, firm: Firm) -> dict[str, dict[str, Any]]:
    r = h.api.get("/api/returns", headers=firm.partner.auth)
    assert r.status_code == 200, r.text[:300]
    return {entry["return_id"]: entry for entry in r.json()}


def _unflagged(body: dict[str, Any]) -> dict[str, Any]:
    """The task, return or entry of the list without this flag, to compare what must not change."""
    out = {k: v for k, v in body.items() if k != "older_computation"}
    if "exports" in out:
        out["exports"] = [_unflagged(e) for e in out["exports"]]
    return out


def _refused_as_older(r: httpx.Response, state: str, by_hand: list[str] | None = None) -> str:
    """409 for this reason, with the steps on, and with the figures ``by_hand`` to be cleared first; the text."""
    assert r.status_code == 409, f"an older return in state {state} went on: {r.status_code} {r.text[:200]}"
    detail = r.json()["detail"]
    assert isinstance(detail, str)
    steps = {"draft": ["redraft"], "in_review": ["reopen", "redraft"]}.get(
        state, ["reopen", "redraft", "approv"]
    )
    words = ["older computation", *steps, *(["clear"] if by_hand else [])]
    assert [word for word in words if word not in detail.lower()] == [], detail
    assert [field for field in by_hand or [] if field not in detail] == [], detail
    if not by_hand:
        assert "clear" not in detail.lower(), f"there is nothing to clear: {detail}"
    return detail


def _refused_now(
    h: Harness, firm: Firm, return_id: str, run_id: str, by_hand: list[str] | None = None
) -> str:
    """The step the return is waiting for is refused to a partner who prepared nothing."""
    ret = get_return(h, firm.partner2, return_id)
    assert is_older(ret) is True
    return _refused_as_older(take_step(h, firm.partner2, ret, run_id), ret["state"], by_hand)


# -- 1. what is flagged, and where -----------------------------------------------------------------


@pytest.mark.parametrize("form", list(AGES))
def test_no_result_of_todays_code_is_flagged(
    drafted: Callable[[str], Drafted], firm_for: Callable[..., Any], form: str
) -> None:
    """Golden: in-gstr3b-2026-09 and au-bas-2026q1. Source: ISS-0081 USER DECISION ("made by an older computation").
    A client's work from upload to a second export: every task, queued or done, the return in each state and in each
    answer that shows one, an edited version, the entry in the list and the export records say false. A flag
    that is there without a reason tells a reviewer nothing."""
    h, firm, task = drafted(form)
    kind = "gstr2b_itc" if form == "GSTR-3B" else "ledger_vs_feed"
    start, end = MONTH_OR_QUARTER[form]
    payload = {"client_id": firm.client_id, "kind": kind, "period_start": start, "period_end": end}
    queued = submit_as(h, firm.preparer, "reconcile.requested", payload).json()
    shown = [task, queued, task_as(h, firm.preparer, queued["id"])]
    shown += [task_as(h, firm.preparer, i) for i in h.drain()]

    return_id = return_id_of(task)
    ret = get_return(h, firm.preparer, return_id)
    field = next(field for field, f in figures(ret).items() if not f["flags"])
    by_hand = [{"field": field, "amount": "12.00", "note": "As per books"}]
    edited = ok(edit(h, firm.preparer, return_id, ret["version"], by_hand), 200, "edit")
    cleared = [{"field": field, "clear": True}]
    shown += [ret, edited, ok(edit(h, firm.preparer, return_id, edited["version"], cleared), 200, "clear")]
    for state in STEP_STATUS:
        ret = get_return(h, firm.partner2, return_id)
        run_id = dry_run(h, firm.preparer, return_id, ret["version"])["dry_run_id"]
        answer = ok(take_step(h, firm.partner2, ret, run_id), STEP_STATUS[state], "the next step")
        if state != "in_review":  # that one gives the record of an approval, which has no such key
            shown.append(answer)
        after = get_return(h, firm.viewer, return_id)
        shown += [after, _listed(h, firm)[return_id], *after["exports"]]
    assert (after["state"], len(after["exports"])) == ("exported", 2)
    shown.append(ok(reopen(h, firm.preparer, return_id), 200, "reopen"))
    shown += [_draft(h, firm, form), get_return(h, firm.preparer, return_id)]
    assert [body for body in shown if is_older(body)] == []


MATCHES = {
    "gstr2b_itc": (IN_RECO, SEPTEMBER),
    "bank": (IN_RECO, QUARTER),
    "ledger_vs_feed": (AU_RECO, QUARTER),
}


@pytest.mark.parametrize("age", ["before-the-record", "corrected-since"])
@pytest.mark.parametrize("kind", list(MATCHES))
def test_a_match_made_by_older_logic_is_flagged(
    firm_for: Callable[[str], tuple[Harness, Firm]], monkeypatch: pytest.MonkeyPatch, kind: str, age: str
) -> None:
    """Golden: in-reco-2026q2 and au-reco-2026q1. Source: ISS-0081 USER DECISION. A reconciliation was made before its
    computation was on record, or its computation has been corrected since. It says so to all who may read it, a
    client user too; nothing else of it changes, and nothing is written to the log. Run again, the new result is
    not flagged, and the old one still is."""
    dataset, period = MATCHES[kind]
    h, firm = firm_for(dataset)
    old = _match(h, firm, kind, period)
    log = audit_rows(h)
    _make_older(h, monkeypatch, kind if age == "corrected-since" else NO_RECORD)
    flagged = old | {"older_computation": True}
    for reader in (firm.partner, firm.viewer, firm.client):
        assert task_as(h, reader, old["id"]) == flagged
    assert audit_rows(h) == log

    new = _match(h, firm, kind, period)
    assert (new["outcome"], new["result"]) == (old["outcome"], old["result"])
    assert task_as(h, firm.partner, old["id"]) == flagged
    assert audit_rows(h)[: len(log)] == log


FLAGGED_CASES = [(form, age, "exported") for form, age in EVERY_AGE] + [
    ("GSTR-3B", NO_RECORD, state) for state in ("draft", "in_review", "approved")
]


@pytest.mark.parametrize(("form", "age", "state"), FLAGGED_CASES)
def test_a_return_made_by_older_logic_is_flagged_and_unchanged(
    drafted: Callable[[str], Drafted], monkeypatch: pytest.MonkeyPatch, form: str, age: str, state: str
) -> None:
    """Golden: in-gstr3b-2026-09 and au-bas-2026q1. Sources: ISS-0081 USER DECISION ("What was exported stays, with its
    flag"); CLAUDE.md "Sign-off gates" and "Audit trail". The return, its entry in the list, its export record and the
    task that drafted it are flagged. State, version, content, approvals (still valid), dry runs, exports, the
    exported file and the log are what they were, and no work is queued."""
    h, firm, task = drafted(form)
    return_id = return_id_of(task)
    bring_to(h, firm, return_id, state)
    before = get_return(h, firm.partner, return_id)
    listed = _listed(h, firm)[return_id]
    assert before["state"] == state
    assert [body for body in (before, listed, *before["exports"]) if is_older(body)] == []
    files, log = exported_files(h, firm, before), audit_rows(h)
    _make_older(h, monkeypatch, age)

    after = get_return(h, firm.partner, return_id)
    assert [is_older(body) for body in (after, *after["exports"])] == [True] * (1 + (state == "exported"))
    assert but_notes(_unflagged(after)) == but_notes(_unflagged(before))
    assert _listed(h, firm)[return_id] == listed | {"older_computation": True}
    assert task_as(h, firm.partner, task["id"]) == task | {"older_computation": True}
    assert exported_files(h, firm, after) == files
    assert audit_rows(h) == log
    assert h.drain() == []


# Which results a correction makes older. A GSTR-3B has the match in it; nothing else shares a computation.
CORRECTED = {
    IN_RECO: {"gstr2b_itc": {"gstr2b_itc", "GSTR-3B"}, "bank": {"bank"}, "GSTR-3B": {"GSTR-3B"}},
    AU_DATASET: {"ledger_vs_feed": {"ledger_vs_feed"}, "BAS": {"BAS"}},
}


@pytest.mark.parametrize("dataset", list(CORRECTED))
def test_a_correction_flags_what_its_computation_made_and_nothing_else(
    firm_for: Callable[[str], tuple[Harness, Firm]], monkeypatch: pytest.MonkeyPatch, dataset: str
) -> None:
    """Golden: in-reco-2026q2 and au-bas-2026q1. Source: item 1 (ISS-0081);
    app/returns/gstr3b.py (Table 4(A)(5) is the GSTR-2B match). One result of each computation, and each
    computation corrected in turn: a correction of the match flags the GSTR-3B too, whose credit it computed; one of
    the GSTR-3B, the bank reconciliation or an Australian computation flags only its own."""
    h, firm = firm_for(dataset)
    results: dict[str, Callable[[], dict[str, Any]]] = {}
    for name in CORRECTED[dataset]:
        if name in MATCHES:
            made = _match(h, firm, name, MATCHES[name][1])
            results[name] = lambda i=made["id"]: task_as(h, firm.partner, i)  # type: ignore[misc]
        else:
            return_id = return_id_of(_draft(h, firm, name))
            results[name] = lambda i=return_id: get_return(h, firm.partner, i)  # type: ignore[misc]

    def flagged() -> set[str]:
        return {name for name, read in results.items() if is_older(read())}

    assert flagged() == set()
    seen = {}
    for computation in CORRECTED[dataset]:
        with monkeypatch.context() as corrected:
            _raise_revision(corrected, computation)
            seen[computation] = flagged()
    assert seen == CORRECTED[dataset]


@pytest.mark.parametrize("jurisdiction", ["in", "au"])
def test_every_computation_has_a_revision(
    firm_for: Callable[[str], tuple[Harness, Firm]], jurisdiction: str
) -> None:
    """Golden: in-reco-2026q2 and au-bas-2026q1. Source: ISS-0081 (it "will come back with every fix that changes a
    figure"). Every kind of reconciliation in the queue's own contract and every form is asked for. Each that computes
    anything has a revision, a whole number, so one that is built later cannot be forgotten."""
    h, firm = firm_for({"in": IN_RECO, "au": AU_DATASET}[jurisdiction])
    schema = h.api.get("/api/task-types").json()["reconcile.requested"]["payload_schema"]
    computed = set()
    for kind in schema["properties"]["kind"]["enum"]:
        if reconciled(h, firm, kind, QUARTER)["outcome"] in ("ok", "unknown"):
            computed.add(kind)
    for form in {"in": ("GSTR-3B", "GSTR-1", "24Q", "26Q"), "au": ("BAS", "IAS")}[jurisdiction]:
        payload = draft_payload(firm, form, *QUARTER) | {"jurisdiction": jurisdiction}
        task_id = submit_as(h, firm.preparer, "return.draft_requested", payload).json()["id"]
        h.drain()
        if task_as(h, firm.preparer, task_id)["outcome"] in ("ok", "unknown"):
            computed.add(form)
    assert set(CORRECTED[{"in": IN_RECO, "au": AU_DATASET}[jurisdiction]]) <= computed
    try:
        from app.computations import REVISIONS
    except ImportError:
        REVISIONS = {}
    without = sorted(name for name in computed if type(REVISIONS.get(name)) is not int)
    assert without == [], "app.computations.REVISIONS has no whole number for these (item 1)"


# Each code a red flag can have (``app.returns.content.FlagCode``; what they mean: tests/m3_support.py, item 6), with the
# computations whose figures can carry it and the number each had, or will have, when the code was added. Team 1 adds
# the line with the tests of a new flag, before it is built: one more than the computation's number at that time.
# Whoever raises that number for another reason first asks Team 1 to raise the line of a code that is still to come.
FLAG_CODES: dict[str, dict[str, int]] = {
    "differs_from_computation": {"GSTR-3B": 1, "BAS": 1},
    "untraced": {"GSTR-3B": 1, "BAS": 1},
    "gst_coding_mismatch": {"BAS": 1},
    "gst_coding_unchecked": {"BAS": 1},
    # Files that Lodgr cannot read, files that contradict each other (2026-12-31), register lines whose Total is not the sum, and why a
    # table had no figure (2027-01-01): not built yet, 2 is ISS-0105. Built together, one number is enough for all of
    # them; for one that is built later the number is raised once more, and its line here first.
    "document_not_read": {"GSTR-3B": 3, "BAS": 2},
    "documents_do_not_fit": {"GSTR-3B": 3},
    "total_is_not_the_sum": {"GSTR-3B": 3},
    "drafted_without_figure": {"GSTR-3B": 3, "BAS": 2},
    # Register lines whose day and month look exchanged, or whose year looks wrong (ISS-0145, the user's decision of 2027-01-01). Built after
    # the rules on registers that gave too little (5, RULED_CHANGES below) and the limit of sixty sales registers (ISS-0124, 6).
    "dates_look_wrong": {"GSTR-3B": 7},
    # ISS-0038, not built yet, as it waits for a CA. It was 4, then 8: whatever is built before it takes a number, and if it kept its own, nobody
    # would have to raise the number for it, and a draft from before the flag would look like a new one. 7 is the flag on dates above, 8 the
    # limit of 200 sales registers (ISS-0166, RULED_CHANGES below).
    "tax_head_place_of_supply_mismatch": {"GSTR-3B": 9},
}


def test_a_new_red_flag_raises_the_number() -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0086: "a fix that adds a red flag to a figure raises the number of its
    computation too"). Item 1. Every code there is has its line above, and its computations have at least the number
    it came with. Otherwise a draft from before it goes through approval and nobody sees what the flag says."""
    from app.computations import REVISIONS
    from app.returns.content import FlagCode

    codes = {code.value for code in FlagCode}
    assert codes - FLAG_CODES.keys() == set(), (
        "a new code needs its line in FLAG_CODES (Team 1) and a raised number"
    )
    not_raised = {
        code: {name: number for name, number in FLAG_CODES[code].items() if REVISIONS[name] < number}
        for code in codes
    }
    assert {code: names for code, names in not_raised.items() if names} == {}, (
        "raise these in app.computations.REVISIONS"
    )


# Item 1, a figure or whether there is one: what Team 1 has ruled to change, and the number its computations have once
# it is built, as in FLAG_CODES. Whoever raises that number for another reason first asks Team 1 to raise the line.
# Each is a case of its own, so that a new line fails by itself until it is built.
RULED_CHANGES: dict[str, dict[str, int]] = {
    # ISS-0104: no eligible ITC while a credit note of GSTR-2B is not matched.
    "credit-note-not-matched": {"gstr2b_itc": 3},
    # The user's decision of 2026-12-31: no ITC figure while purchase registers do not fit, whatever the upload order.
    "purchase-registers-that-do-not-fit": {"gstr2b_itc": 4},
    # The user's decisions of 2027-01-01. No figure from a register in which a quotation mark hides lines
    # (tests/scenarios/in/test_register_quotes_in.py); the client's own GSTIN is no customer's, and it takes more days to prove one
    # register when they are from more than one month (tests/scenarios/in/test_sales_registers_in.py items 4a and 4b). Built
    # together, one number is enough for them; 3 of GSTR-3B is in FLAG_CODES, and nothing has 4.
    "quotation-mark-that-hides-lines": {"GSTR-3B": 5, "gstr2b_itc": 5},
    "own-gstin-is-no-customer": {"GSTR-3B": 5},
    "day-totals-of-several-months": {"GSTR-3B": 5},
    # ISS-0137, the user's decision of 2027-01-01: a purchase that the books have in several lines is matched by their sum. A GSTR-3B is
    # older with it (item 2). 5 is the number of a register in which a quotation mark hides lines (ISS-0122), which is built first.
    "purchase-in-several-lines": {"gstr2b_itc": 6},
    # The user's decision of 2027-01-01, ISS-0124: no figure in Table 3.1 from more than 60 sales registers (item 13 there).
    "more-than-sixty-sales-registers": {"GSTR-3B": 6},
    # The user's decision of 2027-01-02, ISS-0166: 200 in place of 60. A draft from 61 to 200 registers has figures now where it had none.
    "up-to-two-hundred-sales-registers": {"GSTR-3B": 8},
    # Team 1's rulings of 2027-01-02 on bank statements (tests/scenarios/in/test_bank_reco_in.py and the Australian contract). One step is enough
    # for those that come in one merge. Whoever builds one of them in a later merge asks Team 1 to raise its line first.
    # ISS-0157: no balance from a day that lacks a statement beside it, or that lies between two days that contradict each other.
    "balance-beside-a-missing-statement": {"bank": 5, "ledger_vs_feed": 8},
    # ISS-0136: no balance that a row of the day's own file contradicts, and both where rows stand at both ends of a day.
    "rows-of-a-day-against-another-file": {"bank": 5, "ledger_vs_feed": 8},
    # ISS-0146: no run on a statement with lines hidden in a cell.
    "lines-hidden-by-a-stray-mark": {"bank": 5, "ledger_vs_feed": 8},
    # ISS-0147: a voucher on two exports of the same Tally books counts once, or the run is unknown.
    "the-same-books-exported-twice": {"bank": 5},
    # ISS-0138, PROPOSED by Team 1 on 2027-01-02 and not decided: for a quarter of a client that files by the quarter one GSTR-2B is enough
    # (tests/scenarios/in/test_quarterly_gstr2b_in.py), so there is a figure where there was none. A GSTR-3B is older with it. 6 is ISS-0137's.
    "one-gstr2b-for-the-quarter": {"gstr2b_itc": 7},
}


@pytest.mark.parametrize("change", RULED_CHANGES)
def test_a_ruled_change_of_a_figure_raises_the_number(change: str) -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0081: a result made by an older computation is flagged). Item 1. No
    test can tell that a figure was meant to change, but where it was ruled beforehand the number can be. Without
    it a match and a Table 4(A)(5) that are too high look like new ones, and the return goes on."""
    from app.computations import REVISIONS

    assert {name: n for name, n in RULED_CHANGES[change].items() if REVISIONS[name] < n} == {}, (
        "raise these in app.computations.REVISIONS, in the commit that builds the change"
    )


def test_a_changed_rule_pack_makes_nothing_older(
    harness_factory: Callable[..., Harness], tmp_path: Path
) -> None:
    """Golden: in-gstr3b-2026-09. Source: the user's decision of 2026-12-25 (ISS-0086: "a changed rule pack marks no older
    result as old, for now"). Item 2. The rule of a row changes after the draft was made: the draft, its task and its
    entry in the list are not flagged, and it goes on. A redraft uses the changed pack."""
    packs = tmp_path / "packs"
    shutil.copytree(ROOT / "packs", packs)
    h = harness_factory(LODGR_PACKS_DIR=str(packs))
    firm = seed_firm(h, IN_DATASET, PEOPLE_IN)
    put_documents(h, firm, {name: in_document(name) for name in IN_DOCS})
    task = _draft(h, firm, "GSTR-3B")
    return_id = return_id_of(task)
    before = get_return(h, firm.preparer, return_id)

    rule = packs / "in/gst/gstr3b_tables/table_3_1_c.yaml"
    text = rule.read_text(encoding="utf-8")
    assert "supply_types: [Nil Rated, Exempted]" in text
    rule.write_text(text.replace("[Nil Rated, Exempted]", "[Nil Rated]"), encoding="utf-8")
    after = get_return(h, firm.preparer, return_id)
    assert after == before
    shown = (after, _listed(h, firm)[return_id], task_as(h, firm.preparer, task["id"]))
    assert [body for body in shown if is_older(body)] == []
    run_id = dry_run(h, firm.preparer, return_id, after["version"])["dry_run_id"]
    ok(take_step(h, firm.partner2, after, run_id), STEP_STATUS["draft"], "send for review")

    ok(reopen(h, firm.preparer, return_id), 200, "reopen")
    _draft(h, firm, "GSTR-3B")
    redrafted = get_return(h, firm.preparer, return_id)
    assert redrafted["content"]["pack_version"] != before["content"]["pack_version"]


def test_a_task_without_figures_is_not_flagged(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0081 USER DECISION ("a result made by an older computation"). Intake's
    classifications, a draft that was refused because nobody was named as its preparer, a form nobody has built and
    a match still waiting have no figure that could be wrong, so none is flagged on a database from before the
    record. The match runs after the upgrade, by today's computation."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    for name in IN_DOCS:
        files = {"file": (name, in_document(name), "text/plain")}
        url = f"/api/clients/{firm.client_id}/documents"
        assert harness.api.post(url, headers=firm.preparer.auth, files=files).status_code == 201
    september = draft_payload(firm, "GSTR-3B", *SEPTEMBER)
    refused = harness.submit(firm.tenant_id, "return.draft_requested", september).json()["id"]
    not_built = submit_as(
        harness, firm.preparer, "return.draft_requested", september | {"form": "24Q", "jurisdiction": "in"}
    ).json()["id"]
    done = harness.drain()
    match = {k: v for k, v in september.items() if k not in ("form", "jurisdiction")} | {"kind": "gstr2b_itc"}
    waiting = submit_as(harness, firm.preparer, "reconcile.requested", match).json()["id"]
    assert [i for i in (*done, waiting) if is_older(task_as(harness, firm.preparer, i))] == []
    upgraded_from_before_iss_0081(harness)

    tasks = {i: task_as(harness, firm.preparer, i) for i in (*done, waiting)}
    assert (tasks[refused]["outcome"], tasks[not_built]["outcome"]) == ("refused", "not_implemented")
    assert tasks[waiting]["status"] == "queued" and len(done) >= len(IN_DOCS) + 2
    assert [t["task_type"] for t in tasks.values() if is_older(t)] == []
    harness.drain()
    ran = task_as(harness, firm.preparer, waiting)
    assert (ran["outcome"], is_older(ran)) == ("ok", False)


# -- 2. the refusal --------------------------------------------------------------------------------


@pytest.mark.parametrize("state", list(STEP_STATUS))
@pytest.mark.parametrize(("form", "age"), [("GSTR-3B", NO_RECORD), ("GSTR-3B", "gstr2b_itc"), ("BAS", "BAS")])
def test_a_return_made_by_older_logic_goes_no_further(
    drafted: Callable[[str], Drafted], monkeypatch: pytest.MonkeyPatch, form: str, age: str, state: str
) -> None:
    """Golden: in-gstr3b-2026-09 and au-bas-2026q1. Sources: ISS-0081 USER DECISION ("refused for review, approval and
    export until it is redrafted"); CLAUDE.md non-negotiable 1, "Audit trail" and "Data protection". The next step, for
    an exported return another export, is 409 for everyone who could take it, a partner too, in either format, and
    with a dry run or acknowledged flags that are wrong as well. The answer says why and what to do, and names no
    person and no file. The return, the exported file and the queue are as they were, and nothing is in the log but the
    refused approvals or exports (ISS-0042). A new dry run may be made and does not help."""
    h, firm, task = drafted(form)
    return_id = return_id_of(task)
    run_id = bring_to(h, firm, return_id, state)
    _make_older(h, monkeypatch, age)
    before = get_return(h, firm.partner, return_id)
    assert (before["state"], is_older(before)) == (state, True)
    files, log = exported_files(h, firm, before), audit_rows(h)

    asked = [getattr(firm, who) for who in MAY_TAKE_STEP[state]]
    answers = [take_step(h, who, before, run_id) for who in asked]
    if state in ("approved", "exported"):
        asked.append(firm.partner2)
        answers.append(take_step(h, firm.partner2, before, run_id, format="csv"))
    wrong: dict[str, Any] = (
        {"acknowledged_flags": ["no such field"]} if state == "in_review" else {"dry_run_id": UNKNOWN_ID}
    )
    asked.append(firm.partner2)
    answers.append(take_step(h, firm.partner2, before, run_id, **wrong))
    details = " ".join(_refused_as_older(r, state) for r in answers)
    people = [p for a in (firm.manager, firm.partner, firm.preparer) for p in (a.user_id, a.name)]
    assert [text for text in (*people, *firm.files.values()) if text in details] == []
    assert get_return(h, firm.partner, return_id) == before
    assert exported_files(h, firm, before) == files
    refusals = [
        refusal_event(who, REFUSED_EVENT[state], return_id, before["version"], r)
        for who, r in zip(asked, answers, strict=True)
        if state in REFUSED_EVENT
    ]
    logged_at_most(h, log, refusals)
    assert h.drain() == []

    again = dry_run(h, firm.preparer, return_id, before["version"])["dry_run_id"]
    _refused_now(h, firm, return_id, again)


@pytest.mark.parametrize("state", list(STEP_STATUS))
def test_refusal_of_an_older_return_tells_nobody_more(
    drafted: Callable[[str], Drafted], monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    """Golden: in-gstr3b-2026-09. Sources: ISS-0081 ("The refusal in the one place that exists for a withdrawn document,
    and in its order"); CLAUDE.md non-negotiable 2 and "Human-in-the-loop" (roles). Whoever could not take the step
    gets the answer they got before the correction, word for word: no token, a viewer, a client user, another
    firm's partner, an unknown return, another version, a step of another state, a preparer who approves."""
    h, firm, task = drafted("GSTR-3B")
    return_id = return_id_of(task)
    request_draft(h, firm.manager, firm, "GSTR-3B", *SEPTEMBER)
    h.seed_tenant("firm-other-in", "Another CA firm on the same deployment (synthetic)")
    stranger = bootstrap_partner(h, "firm-other-in", PEOPLE_IN["partner"])
    run_id = bring_to_prepared_by_two(h, firm, return_id, state)
    ret = get_return(h, firm.partner, return_id)
    before = answers_to_others(h, firm, stranger, ret, run_id)
    assert [status for status, _ in before[:8]] == [401, 403, 403, 404, 404, 409, 409, 409]
    _make_older(h, monkeypatch, "GSTR-3B")
    assert answers_to_others(h, firm, stranger, ret, run_id) == before
    _refused_now(h, firm, return_id, run_id)


# -- 3. the way out --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("form", "age", "state"),
    [("GSTR-3B", NO_RECORD, state) for state in STEP_STATUS]
    + [("BAS", "BAS", "approved"), ("BAS", NO_RECORD, "exported"), ("GSTR-3B", "gstr2b_itc", "exported")],
)
def test_a_redraft_makes_the_return_new(
    drafted: Callable[[str], Drafted], monkeypatch: pytest.MonkeyPatch, form: str, age: str, state: str
) -> None:
    """Golden: in-gstr3b-2026-09 and au-bas-2026q1 (one label with a red flag). Sources: ISS-0081 USER DECISION ("until it
    is redrafted"); CLAUDE.md non-negotiables 1 and 2, "Sign-off gates". Reopening alone changes nothing. The redraft
    gives the same figures, so the very same version, and that version is now made by today's computation: the
    return and its entry in the list are not flagged. The task that drafted it first still is. The approval from
    before does not count again, whatever its approver had acknowledged: the way goes through dry run, review,
    acknowledged flags and approval to an export, and another one. An export made before stays flagged, although it
    is of the same version, and downloads as before. The log only grew, and verifies."""
    h, firm, first = drafted(form)
    return_id = return_id_of(first)
    run_id = bring_to(h, firm, return_id, state)
    old = get_return(h, firm.partner, return_id)
    assert (flagged_fields(old) != []) == (form == "BAS")
    assert all(a["acknowledged_flags"] == flagged_fields(old) for a in old["approvals"])
    files, log = exported_files(h, firm, old), audit_rows(h)
    _make_older(h, monkeypatch, age)
    _refused_now(h, firm, return_id, run_id)
    if state != "draft":
        assert is_older(ok(reopen(h, firm.preparer, return_id), 200, "reopen an older return")) is True
        _refused_now(h, firm, return_id, run_id)

    task = _draft(h, firm, form)
    assert (return_id_of(task), task["outcome"]) == (return_id, "ok")
    ret = get_return(h, firm.preparer, return_id)
    assert (ret["version"], ret["content"]) == (old["version"], old["content"])
    assert [is_older(ret), is_older(_listed(h, firm)[return_id])] == [False, False]
    assert is_older(task_as(h, firm.preparer, first["id"])) is True
    history = [a | {"status": "invalidated"} for a in old["approvals"]]
    assert ret["approvals"] == history and len(history) == (state in ("approved", "exported"))

    file, approval = finish(h, firm, return_id)
    assert all(old_file == file for old_file in files.values())
    done = get_return(h, firm.partner, return_id)
    assert (done["state"], done["approvals"]) == ("exported", [*history, approval])
    assert approval["acknowledged_flags"] == flagged_fields(old)
    assert exported_files(h, firm, old) == files
    assert [is_older(e) for e in done["exports"]] == [True] * len(files) + [False]
    export_again(h, firm, return_id)
    assert audit_rows(h)[: len(log)] == log
    assert h.api.get("/api/audit/verify", headers=firm.partner.auth).json()["ok"] is True


@pytest.mark.parametrize("age", [NO_RECORD, "gstr2b_itc"])
def test_a_draft_does_not_rest_on_a_stored_match(
    firm_for: Callable[[str], tuple[Harness, Firm]], monkeypatch: pytest.MonkeyPatch, age: str
) -> None:
    """Golden: in-gstr3b-2026-09. Source: app/returns/gstr3b.py (``match_period`` reads the documents, never a match that
    was stored) and ISS-0081 USER DECISION. September's match is older; the GSTR-3B drafted now, from the documents, is
    new, and goes to review. Once that draft is older too, a match run again is new and leaves the draft
    where it is: only a redraft helps."""
    h, firm = firm_for(IN_DATASET)
    match = _match(h, firm, "gstr2b_itc", SEPTEMBER)
    _make_older(h, monkeypatch, age)
    return_id = return_id_of(_draft(h, firm, "GSTR-3B"))
    assert is_older(task_as(h, firm.preparer, match["id"])) is True
    assert is_older(get_return(h, firm.preparer, return_id)) is False
    _, run_id = to_review(h, firm, return_id)

    _make_older(h, monkeypatch, age)
    _match(h, firm, "gstr2b_itc", SEPTEMBER)
    _refused_now(h, firm, return_id, run_id)


def test_work_queued_before_the_correction_and_done_after_it_is_new(
    firm_for: Callable[[str], tuple[Harness, Firm]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0081 ("which computation made it"). A match and a draft wait in the queue
    while the correction is installed. Today's computation makes them, so neither is flagged."""
    h, firm = firm_for(IN_DATASET)
    draft = draft_payload(firm, "GSTR-3B", *SEPTEMBER)
    match = {k: v for k, v in draft.items() if k not in ("form", "jurisdiction")} | {"kind": "gstr2b_itc"}
    queued = [
        submit_as(h, firm.preparer, "reconcile.requested", match).json(),
        submit_as(h, firm.preparer, "return.draft_requested", draft).json(),
    ]
    assert [is_older(task) for task in queued] == [False, False]
    _raise_revision(monkeypatch, "gstr2b_itc")
    h.drain()
    tasks = [task_as(h, firm.preparer, task["id"]) for task in queued]
    assert [(t["outcome"], is_older(t)) for t in tasks] == [("ok", False)] * 2
    assert is_older(get_return(h, firm.preparer, return_id_of(tasks[1]))) is False


def test_a_redraft_makes_no_other_return_new(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, with October from the same register, and in-reco-2026q2 with the same documents (the
    same business as a client of another firm). Sources: ISS-0081 USER DECISION; CLAUDE.md "Data protection" (tenancy).
    All returns are older. September's is redrafted. October's of the same client, and September's of the other firm,
    are as they were, flagged and refused. Neither firm finds the other's return, in the list or by its id."""
    firms = [seed_firm(harness, dataset, PEOPLE_IN) for dataset in (IN_DATASET, IN_RECO)]
    for firm in firms:
        put_documents(harness, firm, {name: in_document(name) for name in IN_DOCS})
    ours, theirs = firms
    september, october = (return_id_of(_draft(harness, ours, "GSTR-3B", p)) for p in (SEPTEMBER, OCTOBER))
    foreign = return_id_of(_draft(harness, theirs, "GSTR-3B"))
    others = {october: ours, foreign: theirs}
    assert not any(is_older(get_return(harness, firm.partner, i)) for i, firm in others.items())
    upgraded_from_before_iss_0081(harness)
    before = {i: get_return(harness, firm.partner, i) for i, firm in others.items()}
    log = [row for row in audit_rows(harness) if foreign in row]

    _draft(harness, ours, "GSTR-3B")
    assert is_older(get_return(harness, ours.partner, september)) is False
    to_review(harness, ours, september)
    assert {i: get_return(harness, firm.partner, i) for i, firm in others.items()} == before
    assert [row for row in audit_rows(harness) if foreign in row] == log
    for return_id, firm in others.items():
        run_id = dry_run(harness, firm.preparer, return_id, before[return_id]["version"])["dry_run_id"]
        _refused_now(harness, firm, return_id, run_id)
    assert {i: is_older(e) for i, e in _listed(harness, ours).items()} == {september: False, october: True}
    assert {i: is_older(e) for i, e in _listed(harness, theirs).items()} == {foreign: True}
    unknown = harness.api.get(f"/api/returns/{UNKNOWN_ID}", headers=theirs.partner.auth)
    hidden = harness.api.get(f"/api/returns/{september}", headers=theirs.partner.auth)
    assert (hidden.status_code, hidden.text) == (404, unknown.text)


# -- 4. figures set by hand, and withdrawn documents -----------------------------------------------

EVERY_FIGURE = "every figure"


@pytest.mark.parametrize(
    ("edited", "fields", "state"),
    [
        ("before", BY_HAND, "draft"),
        ("before", BY_HAND, "approved"),
        ("after", BY_HAND, "draft"),
        ("after", EVERY_FIGURE, "draft"),
    ],
    ids=["edited-before", "edited-before-and-approved", "edited-after", "every-figure-edited-after"],
)
def test_an_edit_is_not_a_redraft(
    drafted: Callable[[str], Drafted],
    monkeypatch: pytest.MonkeyPatch,
    edited: str,
    fields: str,
    state: str,
) -> None:
    """Golden: in-gstr3b-2026-09. Sources: ISS-0081 USER DECISION and notes ("A redraft is refused while figures are set
    by hand ...: the answer must say so"); CLAUDE.md "Redrafting over hand edits". One figure, or every one, was set by
    hand before or after the draft became older; in one case a manager approved it and acknowledged that red flag. The
    version an edit makes is as old as the one it changed. The refusal says which figures to clear first. The
    redraft is refused until then and changes nothing. With them cleared the draft is still older, and nothing is
    left to clear; then the redraft goes ahead and the return goes to review."""
    h, firm, task = drafted("GSTR-3B")
    return_id = return_id_of(task)
    first = get_return(h, firm.preparer, return_id)
    by_hand = list(figures(first)) if fields == EVERY_FIGURE else [fields]
    entries = [{"field": field, "amount": "12.00", "note": "As per books"} for field in by_hand]

    def set_by_hand(*, older: bool) -> None:
        answer = ok(edit(h, firm.preparer, return_id, first["version"], entries), 200, "edit")
        assert answer["version"] != first["version"] and is_older(answer) is older

    assert is_older(first) is False
    if edited == "before":
        set_by_hand(older=False)
    run_id = bring_to(h, firm, return_id, state)
    _make_older(h, monkeypatch, "GSTR-3B")
    if edited == "after":
        set_by_hand(older=True)
        run_id = bring_to(h, firm, return_id, state)
    _refused_now(h, firm, return_id, run_id, by_hand)
    if state != "draft":
        [approval] = get_return(h, firm.partner, return_id)["approvals"]
        assert (approval["status"], approval["acknowledged_flags"]) == ("valid", by_hand)
        ok(reopen(h, firm.preparer, return_id), 200, "reopen")
        _refused_now(h, firm, return_id, run_id, by_hand)

    before = get_return(h, firm.preparer, return_id)
    refused = _draft(h, firm, "GSTR-3B")
    assert refused["outcome"] == "refused"
    assert [field for field in by_hand if field not in refused["summary"]] == []
    assert get_return(h, firm.preparer, return_id) == before

    cleared = [{"field": field, "clear": True} for field in by_hand]
    back = ok(edit(h, firm.preparer, return_id, before["version"], cleared), 200, "clear")
    assert (back["version"], is_older(back)) == (first["version"], True)
    detail = _refused_now(h, firm, return_id, bring_to(h, firm, return_id, "draft"))
    assert [field for field in by_hand if field in detail] == []

    assert _draft(h, firm, "GSTR-3B")["outcome"] == "ok"
    assert is_older(get_return(h, firm.preparer, return_id)) is False
    to_review(h, firm, return_id)


def test_unknown_figures_are_not_entered_into_an_older_draft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 without its GSTR-2B. Sources: ISS-0081 (the refusal "in its order"); CLAUDE.md
    non-negotiable 5 and "Redrafting over hand edits". Table 4(A)(5) is unknown and the draft is older. The answer to a
    review request is to redraft, not to enter the unknown figures, which would stand in the way of that. When
    they were entered all the same, it says to clear them. The redraft is new, and figures entered into it by hand
    leave it so."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    put_documents(harness, firm, {n: in_document(n) for n in (SALES_REGISTER, PURCHASE_REGISTER)})
    task = _draft(harness, firm, "GSTR-3B")
    return_id = return_id_of(task)
    assert task["outcome"] == "unknown"
    entries = [{"field": field, "amount": "0.00", "note": "No credit claimed"} for field in ITC]

    def enter(*, older: bool) -> str:
        version = get_return(harness, firm.preparer, return_id)["version"]
        entered = ok(edit(harness, firm.preparer, return_id, version, entries), 200, "enter by hand")
        assert (entered["outcome"], is_older(entered)) == ("ok", older)
        return str(entered["version"])

    upgraded_from_before_iss_0081(harness)
    detail = _refused_now(harness, firm, return_id, bring_to(harness, firm, return_id, "draft"))
    assert [field for field in ITC if field in detail] == []
    version = enter(older=True)
    _refused_now(harness, firm, return_id, bring_to(harness, firm, return_id, "draft"), ITC)

    cleared = [{"field": field, "clear": True} for field in ITC]
    ok(edit(harness, firm.preparer, return_id, version, cleared), 200, "clear")
    assert _draft(harness, firm, "GSTR-3B")["outcome"] == "unknown"
    assert is_older(get_return(harness, firm.preparer, return_id)) is False
    assert enter(older=False) == version
    _, approval = finish(harness, firm, return_id)
    assert approval["acknowledged_flags"] == sorted(ITC)


@pytest.mark.parametrize("state", list(STEP_STATUS))
def test_an_older_return_that_used_a_withdrawn_document(
    drafted: Callable[[str], Drafted], monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    """Golden: in-gstr3b-2026-09. Sources: ISS-0081 USER DECISION ("as for a withdrawn document"); ISS-0064, whose answer
    names every withdrawn document the version used. Both reasons hold, and both flags are shown. The answer is the
    one for the document, with its id and the steps on, as without the correction. One redraft, from the
    register uploaded again, settles both."""
    h, firm, task = drafted("GSTR-3B")
    return_id = return_id_of(task)
    run_id = bring_to(h, firm, return_id, state)
    gone = next(i for i, name in firm.files.items() if name == SALES_REGISTER)
    withdraw_ok(h, firm.manager, firm.client_id, gone, "Not the final one")
    _make_older(h, monkeypatch, "GSTR-3B")
    ret = get_return(h, firm.partner2, return_id)
    assert (withdrawn_ids(ret), is_older(ret)) == ([gone], True)
    answer = take_step(h, firm.partner2, ret, run_id)
    assert answer.status_code == 409, answer.text[:300]
    steps = {"draft": ["redraft"], "in_review": ["reopen", "redraft"]}.get(
        state, ["reopen", "redraft", "approv"]
    )
    assert [w for w in (gone, *steps) if w not in answer.json()["detail"].lower()] == [], answer.text
    if state != "draft":
        ok(reopen(h, firm.preparer, return_id), 200, "reopen")

    put_documents(h, firm, {SALES_REGISTER: in_document(SALES_REGISTER)})
    _draft(h, firm, "GSTR-3B")
    ret = get_return(h, firm.preparer, return_id)
    assert (withdrawn_ids(ret), is_older(ret)) == ([], False)
    finish(h, firm, return_id)


def test_entering_figures_by_hand_settles_the_document_and_not_the_older_draft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: the user's decision of 2026-12-23 in ISS-0062 (item 7: entering the figures a
    withdrawn document only made unknown lifts its refusal) and ISS-0081 USER DECISION ("until it is redrafted"). Two
    sales registers left Table 3.1 unknown, the wrong one was withdrawn, and the draft is older. With the table entered
    by hand the document is out of the way, and the draft is still refused, now as older."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    wrong = in_document(SALES_REGISTER).replace(b"240000.00", b"204000.00")
    ids = put_documents(harness, firm, {"wrong.csv": wrong} | {n: in_document(n) for n in IN_DOCS})
    return_id = return_id_of(_draft(harness, firm, "GSTR-3B"))
    withdraw_ok(harness, firm.manager, firm.client_id, ids["wrong.csv"], "Superseded")
    ret = get_return(harness, firm.preparer, return_id)
    assert (withdrawn_ids(ret), is_older(ret)) == ([ids["wrong.csv"]], False)
    upgraded_from_before_iss_0081(harness)
    table = [field for field in figures(ret) if field.startswith("3.1")]
    entries = [{"field": field, "amount": "1.00", "note": "As per books"} for field in table]
    entered = ok(edit(harness, firm.preparer, return_id, ret["version"], entries), 200, "enter by hand")
    assert (withdrawn_ids(entered), is_older(entered)) == ([], True)
    detail = _refused_now(harness, firm, return_id, bring_to(harness, firm, return_id, "draft"), table)
    assert ids["wrong.csv"] not in detail
