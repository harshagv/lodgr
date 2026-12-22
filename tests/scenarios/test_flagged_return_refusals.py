"""A return that used a withdrawn document goes no further until it is redrafted (ISS-0062).

Source of every test here: the USER DECISIONS of 2026-12-23 in ISS-0062 (issues/). The second:
1. a draft or a return in review whose current version used a withdrawn document may not be sent for
   review or approved until it is redrafted;
2. a return approved before the withdrawal may not be exported until it is reopened, redrafted and
   approved again; the old approval stays in the history;
3. for a return already exported the flag is enough: what was exported stays as it is.
The third, on two questions Team 1 brought back:
6. a flagged return that is already exported may not be exported once more, in either format, until it is
   reopened, redrafted and approved again; the file already made can still be downloaded, and its record
   stays with its flag;
7. where the document gave no figure and was only the reason some were unknown, entering those by hand
   lifts the refusal; each stays red-flagged and is acknowledged by the approver. Where the document
   gave any figure, only a redraft lifts it.
Interface and rulings: tests/scenarios/test_document_withdrawal.py, items 5 and 6. Also CLAUDE.md
non-negotiables 1, 2 and 5, "Sign-off gates" (the exact version approved), "Audit trail", "Data
protection" and "Redrafting over hand edits". Golden: in-gstr3b-2026-09 (expected/gstr3b_draft.json,
expected/gstr3b_export.json), au-bas-2026q1.

Not tested, because the flag and decision 7 do not agree there: see the end of item 6. Not testable
through the public interface: a return recorded before withdrawals existed (``sources_recorded`` false),
and which of two steps at the same moment comes first.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest

from app.orchestrator import Orchestrator
from tests.acceptance_support import Harness, golden
from tests.m2_support import document_bytes
from tests.m3_support import (
    AU_DATASET,
    GSTR2B,
    IN_DATASET,
    IN_DOCS,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Actor,
    Firm,
    approve,
    audit_rows,
    australia_draft,
    bootstrap_partner,
    draft_payload,
    dry_run,
    during,
    edit,
    expected,
    export,
    export_content,
    figures,
    flagged_fields,
    get_return,
    golden_figure,
    in_document,
    india_draft,
    nil_gstr2b,
    ok,
    post,
    project_figure,
    put_documents,
    reopen,
    request_draft,
    return_id_of,
    seed_firm,
    submit_as,
    task_as,
    to_approved,
    to_review,
    upload_as,
    withdraw,
    withdraw_ok,
    withdrawn_ids,
)

SEPTEMBER = ("2026-09-01", "2026-09-30")
UNKNOWN_ID = "0" * 32
PAN = "ZZZPK1234Q"  # synthetic, as in tests/canaries/test_document_pii.py
# The step each state allows next (an exported return may be exported again): its status when it succeeds,
# and who may take it.
STEP = {"draft": 200, "in_review": 201, "approved": 201, "exported": 201}
MAY = {
    "draft": ("partner", "manager", "preparer", "article"),
    "in_review": ("partner", "manager", "partner2", "manager2"),
    "approved": ("partner", "manager", "preparer", "article"),
    "exported": ("partner", "manager", "preparer", "article"),
}
EVENT = {
    "draft": "return.review_requested",
    "in_review": "return.approved",
    "approved": "return.exported",
    "exported": "return.exported",
}
WRONG_SALES = in_document(SALES_REGISTER).replace(b"240000.00", b"204000.00")
UNREADABLE_SALES = in_document(SALES_REGISTER).replace(b"240000.00", b"24OOOO.OO")
ITC = [f"4(A)(5).{column}" for column in ("integrated_tax", "central_tax", "state_ut_tax", "cess")]


def _draft(h: Harness, actor: Actor, firm: Firm) -> dict[str, Any]:
    return request_draft(h, actor, firm, "GSTR-3B", *SEPTEMBER)


def _seeded(h: Harness, files: dict[str, bytes]) -> tuple[Firm, dict[str, str], str]:
    """The golden firm with ``files`` uploaded in order and September drafted from them: the firm, the
    document ids by name and the return id."""
    firm = seed_firm(h, IN_DATASET, PEOPLE_IN)
    ids = put_documents(h, firm, files)
    return firm, ids, return_id_of(_draft(h, firm.preparer, firm))


def _bring_to(h: Harness, firm: Firm, return_id: str, state: str) -> str:
    """Take the draft to ``state``; the dry run of its version."""
    if state == "draft":
        version = get_return(h, firm.preparer, return_id)["version"]
        return str(dry_run(h, firm.preparer, return_id, version)["dry_run_id"])
    if state == "in_review":
        return to_review(h, firm, return_id)[1]
    version, run_id, _ = to_approved(h, firm, return_id)
    if state == "exported":
        ok(export(h, firm.manager, return_id, version, run_id), 201, "export")
    return run_id


def _step(
    h: Harness, actor: Actor, ret: dict[str, Any], run_id: str, state: str | None = None, **change: Any
) -> httpx.Response:
    """The request that takes a return in ``state`` (its own, unless given) one state on, complete and
    correct for the version in ``ret`` unless ``change`` says otherwise."""
    state = state or ret["state"]
    body = {"version": ret["version"]}
    if state == "draft":
        return post(h, actor, ret["return_id"], "request-review", body | {"dry_run_id": run_id} | change)
    if state == "in_review":
        return post(
            h, actor, ret["return_id"], "approve", body | {"acknowledged_flags": flagged_fields(ret)} | change
        )
    return post(
        h, actor, ret["return_id"], "exports", body | {"dry_run_id": run_id, "format": "json"} | change
    )


def _refused(r: httpx.Response, state: str, documents: list[str]) -> str:
    """409, naming the ``documents`` and what to do next; the text."""
    assert r.status_code == 409, f"a flagged return in state {state} went on: {r.status_code} {r.text[:200]}"
    detail = r.json()["detail"]
    assert isinstance(detail, str)
    assert [d for d in documents if d not in detail] == [], detail
    steps = {"draft": ["redraft"], "in_review": ["reopen", "redraft"]}.get(
        state, ["reopen", "redraft", "approv"]
    )
    assert [word for word in steps if word not in detail.lower()] == [], detail
    return detail


def _refused_now(h: Harness, firm: Firm, return_id: str, run_id: str, documents: list[str]) -> None:
    """The step the return is waiting for is refused to a partner who prepared nothing."""
    ret = get_return(h, firm.partner2, return_id)
    _refused(_step(h, firm.partner2, ret, run_id), ret["state"], documents)


def _projected(ret: dict[str, Any], firm: Firm) -> dict[str, Any]:
    return {field: project_figure(f, firm.files) for field, f in figures(ret).items()}


def _golden_draft() -> dict[str, Any]:
    return {f["field"]: golden_figure(f) for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}


def _exported_file(h: Harness, firm: Firm, return_id: str, export_id: str) -> bytes:
    r = export_content(h, firm.preparer, return_id, export_id)
    assert r.status_code == 200, r.text[:300]
    return r.content


def _exported_files(h: Harness, firm: Firm, ret: dict[str, Any]) -> dict[str, bytes]:
    return {e["export_id"]: _exported_file(h, firm, ret["return_id"], e["export_id"]) for e in ret["exports"]}


def _is_golden_export(file: bytes) -> bool:
    body = json.loads(file)
    projected = {k: v for k, v in body.items() if k not in {"notice", "not_prepared"}}
    projected |= {"return_id": "<return_id>", "version": "<version>"}
    projected["figures"] = [{k: v for k, v in f.items() if k != "label"} for f in body["figures"]]
    return bool(projected == expected(IN_DATASET, "gstr3b_export.json"))


def _amounts(file: bytes) -> dict[str, str]:
    return {f["field"]: f["amount"] for f in json.loads(file)["figures"]}


def _without_itc() -> dict[str, str]:
    """The golden amounts, with no credit in Table 4(A)(5)."""
    return {field: f["amount"] for field, f in _golden_draft().items()} | dict.fromkeys(ITC, "0.00")


def _finish(h: Harness, firm: Firm, return_id: str) -> tuple[bytes, dict[str, Any]]:
    """The whole way out of a draft: dry run, review, approval by someone who did not prepare it and who
    acknowledges its red flags, never by the one who did, and export. The exported file and the new
    approval."""
    version, run_id = to_review(h, firm, return_id)
    ret = get_return(h, firm.manager, return_id)
    assert _step(h, firm.preparer, ret, run_id).status_code == 403, "nobody approves their own work"
    assert _step(h, firm.manager, ret, run_id, "approved").status_code == 409, "not approved again yet"
    if flagged_fields(ret):
        assert _step(h, firm.manager, ret, run_id, acknowledged_flags=[]).status_code == 409, "red flags"
    approval = ok(_step(h, firm.manager, ret, run_id), 201, "approve")
    record = ok(export(h, firm.preparer, return_id, version, run_id), 201, "export")
    assert record["approval_id"] == approval["approval_id"]
    assert withdrawn_ids(record) == []
    return _exported_file(h, firm, return_id, record["export_id"]), approval


def _export_again(h: Harness, firm: Firm, return_id: str) -> None:
    """An exported return that is not flagged is exported once more in each format, as always."""
    ret = get_return(h, firm.partner2, return_id)
    assert (ret["state"], withdrawn_ids(ret)) == ("exported", [])
    for fmt in ("csv", "json"):
        ok(_step(h, firm.partner2, ret, ret["dry_runs"][-1]["dry_run_id"], format=fmt), 201, "export again")


# -- 1. the refusal --------------------------------------------------------------------------------


@pytest.mark.parametrize("state", list(STEP))
@pytest.mark.parametrize("used", ["cited", "nothing-to-cite", "both"])
def test_flagged_return_goes_no_further(harness: Harness, state: str, used: str) -> None:
    """Golden: in-gstr3b-2026-09, with a September GSTR-2B that has no document in it (4(A)(5) is 0.00 and
    cites nothing). Source: decisions 1, 2, 3 and 6; CLAUDE.md "Audit trail", "Data protection". The sales
    register, that GSTR-2B, or both are withdrawn. The next step, for an exported return another export,
    is 409 for everyone who could take it, a partner too, and for either export format. The answer names each
    withdrawn document the version used (not October's register, withdrawn as well) and what to do, and
    holds neither the reason, a file name nor a person. The return, its approvals, its dry runs, the
    stored files, the log and the queue are as they were, and an export made before is flagged and
    downloads as before. A dry run may be made, and does not help."""
    names = [f"Kaveri {PAN}.csv", PURCHASE_REGISTER, "nil.json", "october.csv"]
    lines = in_document(SALES_REGISTER).splitlines(keepends=True)
    assert b"-10-2026," in lines[-1]
    contents = [in_document(SALES_REGISTER), in_document(PURCHASE_REGISTER), nil_gstr2b(), lines[0] + lines[-1]]  # fmt: skip
    firm, ids, return_id = _seeded(harness, dict(zip(names, contents, strict=True)))
    run_id = _bring_to(harness, firm, return_id, state)
    files = _exported_files(harness, firm, get_return(harness, firm.partner, return_id))
    gone = {"cited": names[:1], "nothing-to-cite": names[2:3], "both": [names[0], names[2]]}[used]
    for name in [*gone, "october.csv"]:
        withdraw_ok(harness, firm.manager, firm.client_id, ids[name], f"Belongs to ZZZ Kaveri, PAN {PAN}")
    before = get_return(harness, firm.partner, return_id)
    assert (before["state"], withdrawn_ids(before)) == (state, [ids[name] for name in gone])
    assert [withdrawn_ids(e) for e in before["exports"]] == [withdrawn_ids(before)] * (state == "exported")
    log = audit_rows(harness)
    stored = {p: p.read_bytes() for p in harness.settings.documents_dir.rglob("*") if p.is_file()}

    answers = [_step(harness, getattr(firm, who), before, run_id) for who in MAY[state]]
    if state in ("approved", "exported"):
        answers.append(_step(harness, firm.partner2, before, run_id, format="csv"))
    details = " ".join(_refused(r, state, [ids[name] for name in gone]) for r in answers)
    people = [p for a in (firm.manager, firm.partner, firm.preparer) for p in (a.user_id, a.name)]
    private = ["Kaveri", PAN, *names, *people, *(i for n, i in ids.items() if n not in gone)]
    assert [text for text in private if text in details] == []
    assert get_return(harness, firm.partner, return_id) == before
    assert _exported_files(harness, firm, before) == files
    assert audit_rows(harness) == log
    assert harness.drain() == []
    assert {p: p.read_bytes() for p in harness.settings.documents_dir.rglob("*") if p.is_file()} == stored

    again = dry_run(harness, firm.preparer, return_id, before["version"])["dry_run_id"]
    _refused_now(harness, firm, return_id, again, [ids[name] for name in gone])


@pytest.mark.parametrize("state", list(STEP))
def test_refusal_tells_nobody_more_than_before(harness: Harness, state: str) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decisions 1, 2 and 6; CLAUDE.md "Human-in-the-loop" (roles),
    non-negotiable 2, "Data protection" (tenancy). Whoever was refused before the withdrawal gets the
    same answer, word for word, after it: no token, a viewer, a client user, another firm's partner,
    an unknown return, a version that is not the current one, a step of another state, a preparer who
    approves (by role, and a manager who prepared it too). Someone who may take the step is told of
    the document, also when the dry run or the acknowledged flags are wrong as well: putting those
    right would lead nowhere."""
    firm, return_id = india_draft(harness)
    _draft(harness, firm.manager, firm)
    harness.seed_tenant("firm-other-in", "Another CA firm on the same deployment (synthetic)")
    stranger = bootstrap_partner(harness, "firm-other-in", PEOPLE_IN["partner"])
    nobody = Actor("", "lodgr_made-up", "partner", "")
    target = next(i for i, name in firm.files.items() if name == SALES_REGISTER)
    run_id = _bring_to_prepared_by_two(harness, firm, return_id, state)
    ret = get_return(harness, firm.partner, return_id)
    assert ret["state"] == state

    def others() -> list[tuple[int, str]]:
        answers = [_step(harness, a, ret, run_id) for a in (nobody, firm.viewer, firm.client, stranger)]
        answers.append(_step(harness, firm.partner, ret | {"return_id": UNKNOWN_ID}, run_id))
        answers.append(_step(harness, firm.partner2, ret, run_id, version="0" * 64))
        elsewhere = [s for s in ("draft", "in_review", "approved") if EVENT[s] != EVENT[state]]
        answers += [_step(harness, firm.partner2, ret, run_id, other) for other in elsewhere]
        if state == "in_review":
            answers += [_step(harness, a, ret, run_id) for a in (firm.preparer, firm.article, firm.manager)]
        return [(r.status_code, r.text) for r in answers]

    before = others()
    assert [status for status, _ in before[:8]] == [401, 403, 403, 404, 404, 409, 409, 409]
    assert [status for status, _ in before[8:]] == ([403] * 3 if state == "in_review" else [])
    withdraw_ok(harness, firm.partner, firm.client_id, target, "Register replaced")
    assert others() == before
    wrong: dict[str, Any] = (
        {"acknowledged_flags": ["3.1(a).cess"]} if state == "in_review" else {"dry_run_id": UNKNOWN_ID}
    )
    _refused(_step(harness, firm.partner2, ret, run_id, **wrong), state, [target])


def _bring_to_prepared_by_two(h: Harness, firm: Firm, return_id: str, state: str) -> str:
    """As ``_bring_to``, for a return the manager prepared too, so that another manager approves it."""
    run_id = _bring_to(h, firm, return_id, "draft" if state == "draft" else "in_review")
    if state in ("approved", "exported"):
        version = get_return(h, firm.manager2, return_id)["version"]
        ok(approve(h, firm.manager2, return_id, version), 201, "the other manager approves")
    if state == "exported":
        ok(export(h, firm.manager2, return_id, version, run_id), 201, "export")
    return run_id


# -- 2. the way out --------------------------------------------------------------------------------


@pytest.mark.parametrize("state", list(STEP))
def test_redraft_is_the_way_out(harness: Harness, state: str) -> None:
    """Golden: in-gstr3b-2026-09 (expected/gstr3b_draft.json, gstr3b_export.json). Source: decisions 1 to 3
    and 6; CLAUDE.md non-negotiables 1 and 2. A sales register with a wrong amount is behind a return that is a
    draft, in review, approved or exported. A manager withdraws it and the right one is uploaded.
    Reopening alone does not help: the draft is still the old version. The redraft has every golden
    figure, goes through dry run, review and approval by the manager (to withdraw a document is not to
    prepare the return), and exports the golden file. The old approval stays, invalidated, and an
    export made before the withdrawal can be downloaded throughout, the same to the byte. It stays
    flagged, which does not stop the new version from being exported again."""
    firm, ids, return_id = _seeded(
        harness, {n: in_document(n) for n in IN_DOCS} | {SALES_REGISTER: WRONG_SALES}
    )
    run_id = _bring_to(harness, firm, return_id, state)
    old = get_return(harness, firm.partner, return_id)
    files = _exported_files(harness, firm, old)
    gone = [ids[SALES_REGISTER]]
    withdraw_ok(harness, firm.manager, firm.client_id, gone[0], "3 September invoice was wrong")
    put_documents(harness, firm, {SALES_REGISTER: in_document(SALES_REGISTER)})
    _refused_now(harness, firm, return_id, run_id, gone)
    if state != "draft":
        ok(reopen(harness, firm.preparer, return_id), 200, "reopen a flagged return")
        _refused_now(harness, firm, return_id, run_id, gone)

    task = _draft(harness, firm.preparer, firm)
    assert (return_id_of(task), task["outcome"]) == (return_id, "ok")
    ret = get_return(harness, firm.preparer, return_id)
    assert _projected(ret, firm) == _golden_draft()
    assert (ret["version"] != old["version"], withdrawn_ids(ret)) == (True, [])
    history = [a | {"status": "invalidated"} for a in old["approvals"]]
    assert ret["approvals"] == history and len(history) == (state in ("approved", "exported"))

    file, approval = _finish(harness, firm, return_id)
    assert _is_golden_export(file)
    done = get_return(harness, firm.partner, return_id)
    assert (done["state"], done["approvals"]) == ("exported", [*history, approval])
    assert _exported_files(harness, firm, old) == files
    assert [withdrawn_ids(e) for e in done["exports"]] == [gone] * len(files) + [[]]
    _export_again(harness, firm, return_id)


@pytest.mark.parametrize("name", [SALES_REGISTER, GSTR2B], ids=["new-version", "same-version"])
def test_same_file_uploaded_again_and_redrafted(harness: Harness, name: str) -> None:
    """Golden: in-gstr3b-2026-09, with the empty September GSTR-2B. Sources: decision 4 (uploading the file
    again is the way back) and decision 2 (approved again). An approved return's document was withdrawn by
    mistake. The upload alone changes nothing: the version still rests on the withdrawn copy. A
    redraft lifts the refusal, also when it gives the very same version, because nothing of an empty
    GSTR-2B is in the figures. The approval of that same version from before is not used again."""
    firm, ids, return_id = _seeded(harness, {n: in_document(n) for n in IN_DOCS} | {GSTR2B: nil_gstr2b()})
    run_id = _bring_to(harness, firm, return_id, "approved")
    old = get_return(harness, firm.partner, return_id)
    withdraw_ok(harness, firm.manager, firm.client_id, ids[name], "Wrong client, I thought")
    put_documents(harness, firm, {name: nil_gstr2b() if name == GSTR2B else in_document(name)})
    _refused_now(harness, firm, return_id, run_id, [ids[name]])
    ok(reopen(harness, firm.preparer, return_id), 200, "reopen")
    _refused_now(harness, firm, return_id, run_id, [ids[name]])

    _draft(harness, firm.preparer, firm)
    ret = get_return(harness, firm.preparer, return_id)
    assert (ret["version"] == old["version"], withdrawn_ids(ret)) == (name == GSTR2B, [])
    assert _step(harness, firm.partner2, ret, run_id, "approved").status_code == 409
    file, approval = _finish(harness, firm, return_id)
    assert _amounts(file) == _without_itc()
    [first] = old["approvals"]
    done = get_return(harness, firm.partner, return_id)
    assert done["approvals"] == [first | {"status": "invalidated"}, approval]


def test_redraft_without_the_document_is_an_ordinary_draft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decision 1; CLAUDE.md non-negotiable 5. The purchase register is
    withdrawn and nothing takes its place. The redraft no longer uses it, so what stands in the way is
    only what always did: 4(A)(5) is unknown, and the answer names those figures, not the document. With
    the four entered by hand (red-flagged, and acknowledged) the return goes through to export."""
    firm, ids, return_id = _seeded(harness, {n: in_document(n) for n in IN_DOCS})
    run_id = _bring_to(harness, firm, return_id, "draft")
    gone = ids[PURCHASE_REGISTER]
    withdraw_ok(harness, firm.manager, firm.client_id, gone, "Another client's")
    _refused_now(harness, firm, return_id, run_id, [gone])
    task = _draft(harness, firm.preparer, firm)
    assert (task["outcome"], task["result"]["missing"]) == ("unknown", ["document.purchase_register"])

    ret = get_return(harness, firm.preparer, return_id)
    run_id = _bring_to(harness, firm, return_id, "draft")
    unknown = _step(harness, firm.preparer, ret, run_id)
    assert unknown.status_code == 409 and gone not in unknown.text
    assert [field for field in ITC if field not in unknown.text] == []
    by_hand = [{"field": field, "amount": "0.00", "note": "No credit claimed"} for field in ITC]
    ok(edit(harness, firm.preparer, return_id, ret["version"], by_hand), 200, "enter by hand")
    file, approval = _finish(harness, firm, return_id)
    assert approval["acknowledged_flags"] == sorted(ITC)
    assert _amounts(file) == _without_itc()


# -- 3. what is not a redraft ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "table"),
    [(SALES_REGISTER, "4(A)(5)"), (SALES_REGISTER, "3.1"), (GSTR2B, "4(A)(5)")],
    ids=["figures-of-another-table", "every-figure-it-gave", "every-figure-of-a-nil-gstr2b"],
)
def test_hand_edit_is_not_a_redraft(harness: Harness, name: str, table: str) -> None:
    """Golden: in-gstr3b-2026-09, with the empty September GSTR-2B. Sources: decisions 1 ("until it is
    redrafted") and 7; CLAUDE.md "Redrafting over hand edits". The sales register or that GSTR-2B is withdrawn
    and the preparer edits the draft: the figures of another table, or every figure the document gave,
    also when no line of it is cited. Edits are allowed, but review stays refused: the computed
    amounts beside them are still the document's. The redraft is refused over hand-set figures, and
    that changes nothing either; neither does clearing them, which gives the first version back. The
    redraft that then goes ahead, from the file uploaded again, has the golden figures and goes to review."""
    contents = {n: in_document(n) for n in IN_DOCS} | {GSTR2B: nil_gstr2b()}
    firm, ids, return_id = _seeded(harness, contents)
    gone = [ids[name]]
    withdraw_ok(harness, firm.manager, firm.client_id, gone[0], "Not the final one")
    first = get_return(harness, firm.preparer, return_id)
    fields = [field for field in figures(first) if field.startswith(table)]
    entries = [{"field": f, "amount": "1.00", "note": "As per books"} for f in fields]

    def still_refused() -> None:
        run_id = _bring_to(harness, firm, return_id, "draft")
        _refused_now(harness, firm, return_id, run_id, gone)

    changed = ok(edit(harness, firm.preparer, return_id, first["version"], entries), 200, "edit")
    assert changed["version"] != first["version"]
    still_refused()
    put_documents(harness, firm, {name: contents[name]})
    assert _draft(harness, firm.preparer, firm)["outcome"] == "refused"
    still_refused()
    cleared = [{"field": f, "clear": True} for f in fields]
    back = ok(edit(harness, firm.preparer, return_id, changed["version"], cleared), 200, "clear")
    assert back["version"] == first["version"]
    still_refused()

    assert _draft(harness, firm.preparer, firm)["outcome"] == "ok"
    drafted = figures(get_return(harness, firm.preparer, return_id))
    assert {field: f["amount"] for field, f in drafted.items()} == _without_itc()
    to_review(harness, firm, return_id)


def test_redraft_that_had_read_the_document_does_not_lift_it(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: decision 1 ("whose current version used a withdrawn document"). The
    sales register is withdrawn while a redraft that has read it is running. That redraft is recorded
    after the withdrawal, but it used the register, so review is refused. The next one is not."""
    firm, ids, return_id = _seeded(harness, {n: in_document(n) for n in IN_DOCS})
    gone = ids[SALES_REGISTER]
    payload = draft_payload(firm, "GSTR-3B", *SEPTEMBER)
    task_id = submit_as(harness, firm.preparer, "return.draft_requested", payload).json()["id"]
    agents = during(
        "returns_prep", lambda: withdraw_ok(harness, firm.manager, firm.client_id, gone, "Not the final one")
    )
    assert Orchestrator(harness.factory, harness.settings, agents=agents).run_once() == task_id
    assert task_as(harness, firm.preparer, task_id)["outcome"] == "ok"
    run_id = _bring_to(harness, firm, return_id, "draft")
    _refused_now(harness, firm, return_id, run_id, [gone])
    put_documents(harness, firm, {SALES_REGISTER: in_document(SALES_REGISTER)})
    _draft(harness, firm.preparer, firm)
    assert _is_golden_export(_finish(harness, firm, return_id)[0])


def test_draft_unknown_because_of_the_document_is_sent_to_redraft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decision 1; CLAUDE.md "Redrafting over hand edits". Two different
    sales registers left Table 3.1 unknown. With the wrong one withdrawn the answer to a review request
    is to redraft, not to enter the unknown figures by hand, which would block that very redraft."""
    firm, ids, return_id = _seeded(harness, {"wrong.csv": WRONG_SALES} | {n: in_document(n) for n in IN_DOCS})
    assert get_return(harness, firm.preparer, return_id)["outcome"] == "unknown"
    withdraw_ok(harness, firm.manager, firm.client_id, ids["wrong.csv"], "Superseded")
    run_id = _bring_to(harness, firm, return_id, "draft")
    _refused_now(harness, firm, return_id, run_id, [ids["wrong.csv"]])
    _draft(harness, firm.preparer, firm)
    assert _is_golden_export(_finish(harness, firm, return_id)[0])


# -- 4. figures the document had only made unknown --------------------------------------------------


def _older_gstr2b() -> bytes:
    """The golden GSTR-2B as generated before one supplier had filed."""
    body = json.loads(in_document(GSTR2B))
    del body["data"]["docdata"]["b2b"][0]
    return json.dumps(body).encode()


def _enter(h: Harness, firm: Firm, return_id: str, amounts: dict[str, str]) -> dict[str, Any]:
    version = get_return(h, firm.preparer, return_id)["version"]
    entries = [{"field": f, "amount": amount, "note": "As per books"} for f, amount in amounts.items()]
    return ok(edit(h, firm.preparer, return_id, version, entries), 200, "enter by hand")


@pytest.mark.parametrize(
    ("other", "table"),
    [(WRONG_SALES, "3.1"), (_older_gstr2b(), "4(A)(5)"), (UNREADABLE_SALES, "3.1")],
    ids=["one-of-two-registers", "one-of-two-gstr2bs", "register-that-cannot-be-read"],
)
def test_figures_the_document_only_made_unknown_can_be_entered_by_hand(
    harness: Harness, other: bytes, table: str
) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decision 7; CLAUDE.md non-negotiable 5 and "Model guardrails" (a
    number that matches no computation is flagged red). A golden draft is drafted again after a second,
    different register or GSTR-2B arrived, or a register with an amount nobody can read, so one table is
    unknown. That document is withdrawn. With all but one of the unknown figures entered by hand it is
    still why the last is unknown, so the answer names it. With the last one entered the flag is gone
    and the return goes through, exporting exactly those amounts, each red-flagged as untraced; the
    approver has to acknowledge them all."""
    firm, _, return_id = _seeded(harness, {n: in_document(n) for n in IN_DOCS})
    [gone] = put_documents(harness, firm, {"wrong": other}).values()
    assert _draft(harness, firm.preparer, firm)["outcome"] == "unknown"
    withdraw_ok(harness, firm.manager, firm.client_id, gone, "Not the right one")
    ret = get_return(harness, firm.preparer, return_id)
    unknown = [field for field, f in figures(ret).items() if f["status"] == "unknown"]
    assert unknown == [field for field in figures(ret) if field.startswith(table)]
    amounts = {field: f"{n}.00" for n, field in enumerate(unknown, start=1)}
    last = unknown[-1]

    some = _enter(harness, firm, return_id, {f: a for f, a in amounts.items() if f != last})
    assert withdrawn_ids(some) == [gone]
    run_id = _bring_to(harness, firm, return_id, "draft")
    _refused_now(harness, firm, return_id, run_id, [gone])

    assert withdrawn_ids(_enter(harness, firm, return_id, {last: amounts[last]})) == []
    file, approval = _finish(harness, firm, return_id)
    assert approval["acknowledged_flags"] == sorted(unknown)
    assert _amounts(file) == {field: f["amount"] for field, f in _golden_draft().items()} | amounts
    exported = {f["field"]: (f["status"], f["flags"]) for f in json.loads(file)["figures"]}
    by_hand = dict.fromkeys(unknown, ("preparer_entered", ["untraced"]))
    assert exported == dict.fromkeys(exported, ("computed", [])) | by_hand


@pytest.mark.parametrize("case", ["gave-some-made-others-unknown", "one-document-of-each-kind"])
def test_hand_entry_does_not_lift_it_when_a_document_gave_a_figure(harness: Harness, case: str) -> None:
    """Golden: in-gstr3b-2026-09. Source: decision 7 ("gave any figure, only a redraft lifts it"). Either the
    withdrawn sales register gave rows of Table 3.1, and its credit note is why 3.1(a) is unknown (until
    ISS-0038 is built, when these entries become edits); or two documents were withdrawn, the sales
    register, which gave Table 3.1, and one of two GSTR-2Bs that only left 4(A)(5) unknown. Those
    figures are entered by hand. The register still stands in the way, and in the second case it alone:
    the GSTR-2B is no longer named. With the entries cleared and the right register there, the redraft
    is golden and goes through."""
    register = in_document(SALES_REGISTER)
    files = {n: in_document(n) for n in IN_DOCS}
    if case == "gave-some-made-others-unknown":
        line = next(x for x in register.splitlines(keepends=True) if b",Invoice," in x and b",Taxable," in x)
        files[SALES_REGISTER] = register + line.replace(b",Invoice,", b",Credit Note,")
        withdrawn, table = [SALES_REGISTER], "3.1(a)"
    else:
        files["older.json"] = _older_gstr2b()
        withdrawn, table = [SALES_REGISTER, "older.json"], "4(A)(5)"
    firm, ids, return_id = _seeded(harness, files)
    for name in withdrawn:
        withdraw_ok(harness, firm.manager, firm.client_id, ids[name], "Not the final one")
    ret = get_return(harness, firm.preparer, return_id)
    assert withdrawn_ids(ret) == [ids[name] for name in withdrawn]
    amounts = {field: "1.00" for field in figures(ret) if field.startswith(table)}
    entered = _enter(harness, firm, return_id, amounts)
    assert withdrawn_ids(entered) == [ids[SALES_REGISTER]]
    run_id = _bring_to(harness, firm, return_id, "draft")
    answer = _refused(_step(harness, firm.partner2, entered, run_id), "draft", [ids[SALES_REGISTER]])
    assert [name for name in withdrawn[1:] if ids[name] in answer] == []

    cleared = [{"field": field, "clear": True} for field in amounts]
    ok(edit(harness, firm.preparer, return_id, entered["version"], cleared), 200, "clear")
    put_documents(harness, firm, {SALES_REGISTER: register})
    assert _draft(harness, firm.preparer, firm)["outcome"] == "ok"
    assert _is_golden_export(_finish(harness, firm, return_id)[0])


@pytest.mark.parametrize("state", list(STEP))
def test_figures_entered_before_the_withdrawal_block_nothing(harness: Harness, state: str) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decisions 1 ("whose current version used") and 7. Two registers left
    Table 3.1 unknown and the preparer entered it by hand. Only then, with the return in each state, is
    the wrong register withdrawn. The version does not use it, so the return is not flagged and its next
    step goes ahead."""
    firm, ids, return_id = _seeded(harness, {n: in_document(n) for n in IN_DOCS} | {"wrong.csv": WRONG_SALES})
    ret = get_return(harness, firm.preparer, return_id)
    _enter(harness, firm, return_id, {field: "1.00" for field in figures(ret) if field.startswith("3.1")})
    run_id = _bring_to(harness, firm, return_id, state)
    withdraw_ok(harness, firm.manager, firm.client_id, ids["wrong.csv"], "Superseded")
    ret = get_return(harness, firm.partner2, return_id)
    assert (ret["state"], withdrawn_ids(ret)) == (state, [])
    ok(_step(harness, firm.partner2, ret, run_id), STEP[state], "the next step")


# -- 5. what is not blocked ------------------------------------------------------------------------


@pytest.mark.parametrize("jurisdiction", ["in", "au"])
def test_document_the_return_did_not_use_blocks_nothing(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str], jurisdiction: str
) -> None:
    """Golden: in-gstr3b-2026-09 and au-bas-2026q1. Source: decisions 1 ("whose current version
    used") and 6. Withdrawn before the review: October's sales register, a file of no known type and another client's register;
    in Australia the client's bank statement, which a BAS does not read (its figures come from Xero, so
    no uploaded document can block one). The return goes through review, approval and export, and is
    exported again."""
    if jurisdiction == "in":
        h = harness_factory()
        firm, return_id = india_draft(h)
        lines = in_document(SALES_REGISTER).splitlines(keepends=True)
        files = {"october.csv": lines[0] + lines[-1], "scan.bin": b"\x00\x01"}
    else:
        h = harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_DATASET) / "sim"))
        firm, return_id = australia_draft(h)
        name = "bank_statement_2026q1.csv"
        files = {name: document_bytes("au-reco-2026q1", name)}
    targets = [(firm.client_id, document_id) for document_id in put_documents(h, firm, files).values()]
    if jurisdiction == "in":
        h.seed_client(firm.tenant_id, "in-ret-kaveri", "ZZZ Kaveri Traders (synthetic)", "in", None)
        other = upload_as(h, firm.preparer, "in-ret-kaveri", SALES_REGISTER, in_document(SALES_REGISTER))
        targets.append(("in-ret-kaveri", other))
    # Drafted again with the other documents there to be read, or not.
    period = ("GSTR-3B", *SEPTEMBER) if jurisdiction == "in" else ("BAS", "2026-07-01", "2026-09-30")
    assert request_draft(h, firm.preparer, firm, *period)["outcome"] == "ok"
    for client_id, document_id in targets:
        withdraw_ok(h, firm.manager, client_id, document_id, "Uploaded by mistake")
    file, _ = _finish(h, firm, return_id)
    if jurisdiction == "in":
        assert _is_golden_export(file)
    else:
        want = expected(AU_DATASET, "bas_draft.json")["figures"]
        assert _amounts(file) == {f["field"]: f["amount"] for f in want}
    _export_again(h, firm, return_id)


def test_new_results_say_what_they_used_is_on_record(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: CLAUDE.md non-negotiable 5; interface item 5
    (``sources_recorded``). Every new task, return, list entry and export record says true, before and after
    a withdrawal, an edit and an export, so that an empty ``withdrawn_documents`` can be relied on.
    (False is for results from before withdrawals existed, which no API can create.)"""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    for name in IN_DOCS:
        firm.files[upload_as(harness, firm.preparer, firm.client_id, name, in_document(name))] = name
    tasks = harness.drain()
    task = _draft(harness, firm.preparer, firm)
    return_id = return_id_of(task)
    by_hand = [{"field": ITC[0], "amount": "46000.00", "note": "As per books"}]
    version = get_return(harness, firm.preparer, return_id)["version"]
    edited = ok(edit(harness, firm.preparer, return_id, version, by_hand), 200, "edit")
    _bring_to(harness, firm, return_id, "exported")

    def recorded() -> list[Any]:
        ret = get_return(harness, firm.preparer, return_id)
        [listed] = harness.api.get("/api/returns", headers=firm.preparer.auth).json()
        shown = [task_as(harness, firm.preparer, i) for i in (*tasks, task["id"])]
        return [body.get("sources_recorded") for body in (*shown, ret, listed, *ret["exports"])]

    assert edited["sources_recorded"] is True
    assert set(recorded()) == {True}
    withdraw_ok(harness, firm.manager, firm.client_id, next(iter(firm.files)), "Not the final one")
    assert set(recorded()) == {True}


# -- 6. at the same moment -------------------------------------------------------------------------


@pytest.mark.parametrize("state", list(STEP))
def test_withdrawal_at_the_same_moment_leaves_one_outcome(harness: Harness, state: str) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decisions 1, 2 and 6; CLAUDE.md "Audit trail". The sales register is
    withdrawn at the moment the return is sent for review, approved, exported or exported again. The withdrawal always
    succeeds. Either the step came first (it is in the log before the withdrawal) or it is refused and
    is not in the log. Whichever it was, the return is flagged and goes no further. This does not force
    an order: that needs the fixer's PostgreSQL unit tests."""
    firm, ids, return_id = _seeded(harness, {n: in_document(n) for n in IN_DOCS})
    gone = ids[SALES_REGISTER]
    run_id = _bring_to(harness, firm, return_id, state)
    ret = get_return(harness, firm.partner2, return_id)
    log = audit_rows(harness)
    start = threading.Barrier(2)

    def at_once(act: Callable[[], httpx.Response]) -> httpx.Response:
        start.wait(timeout=10)
        return act()

    with ThreadPoolExecutor(2) as pool:
        step = pool.submit(at_once, lambda: _step(harness, firm.partner2, ret, run_id))
        withdrawal = pool.submit(
            at_once, lambda: withdraw(harness, firm.manager, firm.client_id, gone, "Wrong")
        )
    ok(withdrawal.result(), 200, "withdraw")
    new = [action for _, action, _, _ in audit_rows(harness)[len(log) :]]
    after = get_return(harness, firm.partner, return_id)
    assert withdrawn_ids(after) == [gone]
    if step.result().status_code == STEP[state]:
        assert new == [EVENT[state], "document.withdrawn"]
    else:
        _refused(step.result(), state, [gone])
        assert new == ["document.withdrawn"] and after["state"] == state
    _refused_now(harness, firm, return_id, run_id, [gone])
