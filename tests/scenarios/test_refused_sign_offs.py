"""Every refused approval and every refused export is in the audit log (ISS-0042).

Source: CLAUDE.md "Audit trail" ("every agent action ... and human decision") and the USER DECISION of 2026-12-11 in
ISS-0042: whatever the reason, one event per refusal, in a transaction of its own after the refused one has rolled back,
with the actor's user id, the return's id, the version and the reason (masked, no token); no rate limit; the HTTP answer
is unchanged and the refused approval or export is never written. The rule is tests/m3_support.py, item 9. Golden:
in-gstr3b-2026-09.

Not testable through the interface: that the answer is still the refusal when the event cannot be written.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.acceptance_support import Harness, upgraded_from_before_iss_0081
from tests.m3_support import (
    PEOPLE_IN,
    REFUSED_EVENT,
    SALES_REGISTER,
    UNKNOWN_ID,
    Actor,
    approve,
    audit_rows,
    bootstrap_partner,
    bring_to,
    bring_to_prepared_by_two,
    edit,
    events_since,
    export,
    export_content,
    exported_files,
    get_return,
    india_draft,
    ok,
    post,
    refusal_event,
    reopen,
    request_draft,
    take_step,
    withdraw_ok,
)

PAN = "ZZZPK1234Q"  # synthetic, as in tests/canaries/test_document_pii.py
OLD_VERSION = "0" * 64


def _chain(h: Harness, actor: Actor) -> dict[str, Any]:
    r = h.api.get("/api/audit/verify", headers=actor.auth)
    report = ok(r, 200, "verify the audit log")
    assert report["ok"] is True
    return report


def test_every_refused_approval_is_recorded(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: USER DECISION of 2026-12-11; CLAUDE.md "Human-in-the-loop" (roles, four-eyes).
    The return is refused approval because it is a draft, and then in review because of the role, the four eyes, an old
    version, the acknowledged flags (twice) and an id that no return has. Each is one event with the version that was
    asked for and the reason the person was given, and nothing else: no text they sent, no name, no token. The
    return is as it was, and is then approved as ever."""
    firm, return_id = india_draft(harness)
    request_draft(harness, firm.manager, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    version = get_return(harness, firm.partner, return_id)["version"]
    log = audit_rows(harness)
    r = approve(harness, firm.partner2, return_id, version, [])
    assert r.status_code == 409
    assert events_since(harness, log) == [
        refusal_event(firm.partner2, "return.approval_refused", return_id, version, r)
    ]

    bring_to_prepared_by_two(harness, firm, return_id, "in_review")
    before, log = get_return(harness, firm.partner, return_id), audit_rows(harness)
    flags = [f"PAN {PAN}"]
    asked: list[tuple[Actor, str, str, list[str], int]] = [
        *((who, return_id, version, [], 403) for who in (firm.viewer, firm.client, firm.preparer, firm.article)),
        (firm.manager, return_id, version, [], 403),
        (firm.partner2, return_id, OLD_VERSION, [], 409),
        (firm.partner2, return_id, version, flags, 409),
        (firm.partner2, return_id, version, flags, 409),
        (firm.partner2, UNKNOWN_ID, version, [], 404),
    ]  # fmt: skip
    events = []
    for who, wanted, asked_version, acknowledged, status in asked:
        r = approve(harness, who, wanted, asked_version, acknowledged)
        assert r.status_code == status, r.text
        events.append(refusal_event(who, "return.approval_refused", wanted, asked_version, r))
        assert events_since(harness, log) == events, "one event for each refusal, there with the answer"
    written = str(events_since(harness, log))
    people = [firm.partner2, firm.manager, firm.preparer, firm.viewer]
    assert [text for text in (PAN, *(x for p in people for x in (p.token, p.name))) if text in written] == []
    assert get_return(harness, firm.partner, return_id) == before

    ok(approve(harness, firm.partner2, return_id, version, []), 201, "approve")
    assert [event[1] for event in events_since(harness, log)[len(events) :]] == ["return.approved"]
    assert len(get_return(harness, firm.partner, return_id)["approvals"]) == 1
    _chain(harness, firm.partner)


def test_every_refused_export_is_recorded(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: USER DECISION of 2026-12-11. An export is refused because the return is in review,
    then approved because of the role, an old version, a dry run that does not exist and an id that no return has, once
    more after an export, and once it is reopened. Each is one event. No export is written but the one that was
    allowed, and its file stays the same."""
    firm, return_id = india_draft(harness)
    request_draft(harness, firm.manager, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    run_id = bring_to_prepared_by_two(harness, firm, return_id, "in_review")
    version, log = get_return(harness, firm.partner, return_id)["version"], audit_rows(harness)
    events = []

    def refused(status: int, who: Actor, wanted: str = return_id, **body: str) -> None:
        asked = {"version": version, "dry_run_id": run_id, "format": "json"} | body
        r = post(harness, who, wanted, "exports", asked)
        assert r.status_code == status, r.text
        events.append(refusal_event(who, "return.export_refused", wanted, asked["version"], r))
        assert events_since(harness, log) == events, "one event for each refusal, there with the answer"

    refused(409, firm.preparer)
    ok(approve(harness, firm.manager2, return_id, version), 201, "approve")
    before, log, events = get_return(harness, firm.partner, return_id), audit_rows(harness), []
    refused(403, firm.viewer)
    refused(403, firm.client, format="csv")
    refused(409, firm.partner, version=OLD_VERSION)
    refused(409, firm.partner, dry_run_id=f"PAN {PAN}")
    refused(404, firm.partner, UNKNOWN_ID)
    assert PAN not in str(events_since(harness, log))
    assert get_return(harness, firm.partner, return_id) == before

    ok(export(harness, firm.manager, return_id, version, run_id), 201, "export")
    exported, log, events = get_return(harness, firm.partner, return_id), audit_rows(harness), []
    files = exported_files(harness, firm, exported)
    refused(403, firm.viewer)
    ok(reopen(harness, firm.preparer, return_id), 200, "reopen")
    log, events = audit_rows(harness), []
    refused(409, firm.partner)
    after = get_return(harness, firm.partner, return_id)
    assert after["exports"] == exported["exports"] and exported_files(harness, firm, after) == files
    _chain(harness, firm.partner)


@pytest.mark.parametrize("state", ["in_review", "approved"])
@pytest.mark.parametrize("why", ["withdrawn-document", "older-computation"])
def test_a_refusal_until_a_redraft_is_recorded(harness: Harness, why: str, state: str) -> None:
    """Golden: in-gstr3b-2026-09. Sources: USER DECISIONS of 2026-12-11, of 2026-12-23 in ISS-0062 and in ISS-0081. A
    return rests on a withdrawn sales register, or was made by an older computation. The refused approval, and the refused
    export of an approved one, are in the log with the reason, which names the document, not why it was withdrawn."""
    firm, return_id = india_draft(harness)
    run_id = bring_to(harness, firm, return_id, state)
    gone = next(i for i, name in firm.files.items() if name == SALES_REGISTER)
    if why == "withdrawn-document":
        withdraw_ok(harness, firm.manager, firm.client_id, gone, f"Belongs to PAN {PAN}")
    else:
        upgraded_from_before_iss_0081(harness)
    ret, log = get_return(harness, firm.partner2, return_id), audit_rows(harness)
    r = take_step(harness, firm.partner2, ret, run_id)
    assert r.status_code == 409 and "redraft" in r.text
    event = refusal_event(firm.partner2, REFUSED_EVENT[state], return_id, ret["version"], r)
    assert events_since(harness, log) == [event]
    assert (gone in str(event)) == (why == "withdrawn-document") and PAN not in str(event)


def test_a_refused_try_at_another_firms_return_is_in_the_log_of_who_tried(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: USER DECISION of 2026-12-11 ("whatever the reason"); CLAUDE.md "Data protection"
    (tenancy). Another firm's partner asks to approve and to export our return: 404, as for one that does not exist.
    Their firm has the two events and ours none, by the count that each firm sees. An id that Lodgr never gave out may be
    any text; the event says ``unknown`` in its place."""
    firm, return_id = india_draft(harness)
    run_id = bring_to_prepared_by_two(harness, firm, return_id, "in_review")
    version = get_return(harness, firm.partner, return_id)["version"]
    harness.seed_tenant("firm-other-in", "Another CA firm on the same deployment (synthetic)")
    stranger = bootstrap_partner(harness, "firm-other-in", PEOPLE_IN["partner"])
    log = audit_rows(harness)
    ours, theirs = _chain(harness, firm.partner), _chain(harness, stranger)

    def both(wanted: str) -> list[httpx.Response]:
        answers = [
            approve(harness, stranger, wanted, version, []),
            export(harness, stranger, wanted, version, run_id),
        ]
        assert [r.status_code for r in answers] == [404, 404]
        return answers

    actions = ("return.approval_refused", "return.export_refused")
    events = [
        refusal_event(stranger, action, return_id, version, r)
        for action, r in zip(actions, both(return_id), strict=True)
    ]
    assert events_since(harness, log) == events
    events += [
        refusal_event(stranger, action, "unknown", version, r)
        for action, r in zip(actions, both(f"PAN {PAN}"), strict=True)
    ]
    assert events_since(harness, log) == events
    assert _chain(harness, firm.partner) == ours
    assert _chain(harness, stranger) == theirs | {"events": theirs["events"] + 4}


def test_nothing_else_that_is_refused_is_recorded(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: USER DECISION of 2026-12-11 (approvals and exports; request-review is not in it).
    A request without a valid token has no user to name, and one whose body is no approval or export is not understood
    (422). Neither is recorded, nor is a refused edit, dry run, request for review or reopening, or a file that is not
    there."""
    firm, return_id = india_draft(harness)
    version = get_return(harness, firm.partner, return_id)["version"]
    draft_log = audit_rows(harness)
    assert reopen(harness, firm.preparer, return_id).status_code == 409
    for action in ("dry-run", "request-review"):
        body = {"version": OLD_VERSION} | ({"dry_run_id": UNKNOWN_ID} if action != "dry-run" else {})
        assert post(harness, firm.preparer, return_id, action, body).status_code == 409
        assert post(harness, firm.viewer, return_id, action, body).status_code == 403
    assert events_since(harness, draft_log) == []

    run_id = bring_to_prepared_by_two(harness, firm, return_id, "in_review")
    log = audit_rows(harness)
    entry = [{"field": "3.1(a).cess", "amount": "1.00", "note": "As per books"}]
    assert edit(harness, firm.preparer, return_id, version, entry).status_code == 409
    approval: dict[str, Any] = {"version": version, "acknowledged_flags": []}
    wanted: dict[str, Any] = {"version": version, "dry_run_id": run_id, "format": "json"}
    nobody = Actor("", "lodgr_made-up", "partner", "")
    for action, body, wrong in (
        ("approve", approval, [{"version": f"PAN {PAN}"}, {"acknowledged_flags": None}]),
        ("exports", wanted, [{"version": f"PAN {PAN}"}, {"format": "xml"}]),
    ):
        assert post(harness, nobody, return_id, action, body).status_code == 401
        for change in wrong:
            assert post(harness, firm.partner2, return_id, action, body | change).status_code == 422
    assert export_content(harness, firm.partner, return_id, UNKNOWN_ID).status_code == 404
    assert events_since(harness, log) == []
