"""Four-eyes: the preparer of a return can never approve it, through any path, and only a partner
or manager can approve at all.

Sources: CLAUDE.md non-negotiable 2 ("the person who prepared a return or adjustment cannot
approve it"), "Human-in-the-loop and safety" (roles; "A preparer cannot approve their own work";
sign-off gates record name, membership number, timestamp and the exact version approved) and
agents/team1.md ("four-eyes: the preparer of a return or adjustment can never approve it, through
any path"). Golden: in-gstr3b-2026-09.

Interfaces: tests/m3_support.py items 1, 2, 6, 7. ``prepared_by`` is everyone who drafted or
edited any version; approval is refused (403) for each of them and for anyone sharing a
membership number with them, whatever token or role they hold at approval time. The export asks
the rule again for who approved (409).
"""

from __future__ import annotations

import pytest

from tests.acceptance_support import Harness
from tests.m3_support import (
    IN_DATASET,
    PEOPLE_IN,
    Actor,
    Firm,
    approve,
    audit_rows,
    bearer,
    dry_run,
    edit,
    export,
    get_return,
    india_draft,
    ingest_in,
    issue_token,
    new_actor,
    ok,
    reopen,
    request_draft,
    request_review,
    return_id_of,
    seed_firm,
    to_approved,
    to_review,
)


def no_approval(h: Harness, firm: Firm, return_id: str) -> None:
    ret = get_return(h, firm.partner, return_id)
    assert ret["state"] == "in_review"
    assert [a for a in ret["approvals"] if a["status"] == "valid"] == []
    assert not any(
        action == "return.approved" for _, action, subject, _ in audit_rows(h) if subject == return_id
    )


def test_preparer_cannot_approve_own_draft(harness: Harness) -> None:
    """Source: CLAUDE.md non-negotiable 2. The preparer requests review, then tries to approve:
    403, nothing recorded."""
    firm, return_id = india_draft(harness)
    version, _ = to_review(harness, firm, return_id)
    assert approve(harness, firm.preparer, return_id, version).status_code == 403
    no_approval(harness, firm, return_id)


@pytest.mark.parametrize("role", ["preparer", "article", "client", "viewer"])
def test_only_partners_and_managers_approve(harness: Harness, role: str) -> None:
    """Source: CLAUDE.md roles (partner signs, manager approves). A user who did not prepare the
    draft but holds role article, client, viewer or preparer still cannot approve (403)."""
    firm, return_id = india_draft(harness)
    if role == "preparer":  # a second preparer who never touched this draft
        other = new_actor(harness, firm.partner, ("Second preparer (synthetic)", None, None), "preparer")
    else:
        other = getattr(firm, role)
    version, _ = to_review(harness, firm, return_id)
    assert approve(harness, other, return_id, version).status_code == 403
    no_approval(harness, firm, return_id)


def test_manager_who_prepared_cannot_approve_even_with_a_second_token(harness: Harness) -> None:
    """Source: agents/team1.md (through any path). A manager drafts the return (so is its
    preparer), then mints a second token for themselves and tries to approve with each: 403 both
    times. Another manager can approve."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    ingest_in(harness, firm)
    return_id = return_id_of(
        request_draft(harness, firm.manager, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    )
    version = get_return(harness, firm.manager, return_id)["version"]
    run = dry_run(harness, firm.manager, return_id, version)
    request_review(harness, firm.manager, return_id, version, run["dry_run_id"])
    second = ok(issue_token(harness, firm.manager, firm.manager.user_id, "second"), 201, "second token")[
        "token"
    ]
    assert approve(harness, firm.manager, return_id, version).status_code == 403
    twin = Actor(firm.manager.user_id, second, "manager", firm.manager.name)
    assert approve(harness, twin, return_id, version).status_code == 403
    no_approval(harness, firm, return_id)
    assert approve(harness, firm.manager2, return_id, version).status_code == 201


def test_partner_who_prepared_cannot_sign_own_return(harness: Harness) -> None:
    """Source: CLAUDE.md non-negotiable 2 (applies to partners too). The partner drafts; the
    partner's approval is 403; the second partner's is accepted."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    ingest_in(harness, firm)
    return_id = return_id_of(
        request_draft(harness, firm.partner, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    )
    version = get_return(harness, firm.partner, return_id)["version"]
    run = dry_run(harness, firm.partner, return_id, version)
    request_review(harness, firm.partner, return_id, version, run["dry_run_id"])
    assert approve(harness, firm.partner, return_id, version).status_code == 403
    assert approve(harness, firm.partner2, return_id, version).status_code == 201


def test_promoting_the_preparer_does_not_let_them_approve(harness: Harness) -> None:
    """Source: agents/team1.md (through any path). The partner promotes the preparer to manager
    (with an ICAI number) after the draft was prepared; the new manager still cannot approve."""
    firm, return_id = india_draft(harness)
    r = harness.api.patch(
        f"/api/users/{firm.preparer.user_id}",
        headers=firm.partner.auth,
        json={"role": "manager", "membership_body": "ICAI", "membership_number": "990010"},
    )
    assert ok(r, 200, "promote preparer")["role"] == "manager"
    version, _ = to_review(harness, firm, return_id)
    assert approve(harness, firm.preparer, return_id, version).status_code == 403
    no_approval(harness, firm, return_id)


def test_a_manager_who_edits_becomes_a_preparer(harness: Harness) -> None:
    """Source: CLAUDE.md non-negotiable 2 ("prepared ... or adjustment"). The manager edits a
    figure of the draft (joining prepared_by), so cannot approve it; the other manager can."""
    firm, return_id = india_draft(harness)
    version = get_return(harness, firm.manager, return_id)["version"]
    r = edit(
        harness,
        firm.manager,
        return_id,
        version,
        [
            {
                "field": "3.1(c).taxable_value",
                "amount": "16000.00",
                "note": "one exempt sale was a sales return",
            }
        ],
    )
    edited = ok(r, 200, "manager edits")
    assert firm.manager.user_id in edited["prepared_by"]
    version, _ = to_review(harness, firm, return_id)
    ack = ["3.1(c).taxable_value"]
    assert approve(harness, firm.manager, return_id, version, ack).status_code == 403
    assert approve(harness, firm.manager2, return_id, version, ack).status_code == 201


def test_a_manager_who_redrafts_becomes_a_preparer(harness: Harness) -> None:
    """Source: agents/team1.md (through any path). Asking for the draft again while it is a draft
    adds the requester to prepared_by (interface item 5), so that manager cannot approve."""
    firm, return_id = india_draft(harness)
    again = request_draft(harness, firm.manager, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    assert return_id_of(again) == return_id
    assert firm.manager.user_id in get_return(harness, firm.partner, return_id)["prepared_by"]
    version, _ = to_review(harness, firm, return_id)
    assert approve(harness, firm.manager, return_id, version).status_code == 403


def test_editing_after_approval_needs_a_fresh_approval(harness: Harness) -> None:
    """Source: CLAUDE.md "Sign-off gates" (the exact version approved). The manager approves v1;
    the preparer reopens (the approval becomes invalidated) and edits to v2; export of v1 or v2 is
    refused until v2 is approved; the approval record keeps v1's hash."""
    firm, return_id = india_draft(harness)
    v1, run1 = to_review(harness, firm, return_id)
    first = ok(approve(harness, firm.manager, return_id, v1), 201, "approve v1")
    ok(reopen(harness, firm.preparer, return_id), 200, "reopen")
    ret = get_return(harness, firm.preparer, return_id)
    assert ret["state"] == "draft"
    assert [(a["approval_id"], a["version"], a["status"]) for a in ret["approvals"]] == [
        (first["approval_id"], v1, "invalidated")
    ]
    changed = ok(
        edit(
            harness,
            firm.preparer,
            return_id,
            v1,
            [{"field": "3.1(e).taxable_value", "amount": "7000.00", "note": "credit note"}],
        ),
        200,
        "edit",
    )
    v2 = changed["version"]
    assert v2 != v1
    assert export(harness, firm.preparer, return_id, v1, run1).status_code == 409
    run2 = dry_run(harness, firm.preparer, return_id, v2)
    request_review(harness, firm.preparer, return_id, v2, run2["dry_run_id"])
    assert export(harness, firm.preparer, return_id, v2, run2["dry_run_id"]).status_code == 409
    second = ok(approve(harness, firm.manager, return_id, v2, ["3.1(e).taxable_value"]), 201, "approve v2")
    assert second["version"] == v2
    assert export(harness, firm.preparer, return_id, v2, run2["dry_run_id"]).status_code == 201


def test_a_second_identity_with_the_same_membership_number_is_refused(harness: Harness) -> None:
    """Source: CLAUDE.md non-negotiable 2 (a person, not an account). The partner who prepared
    cannot create a manager account carrying their own ICAI number to approve with (409)."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    r = harness.api.post(
        "/api/users",
        headers=firm.partner.auth,
        json={
            "name": "Asha Rao again",
            "role": "manager",
            "membership_body": "ICAI",
            "membership_number": "990001",
        },
    )
    assert r.status_code == 409


@pytest.mark.parametrize("exported_before", [False, True])
def test_an_approval_by_who_holds_a_preparers_membership_lets_nothing_be_exported(
    harness: Harness, exported_before: bool
) -> None:
    """Source: CLAUDE.md non-negotiable 2 (a person, not an account) and "Approval policy" (the same body and number is the
    same person); ISS-0151, USER DECISION of 2027-01-01. The partner prepares and the manager approves. Then the manager is
    given the membership that the partner had when they prepared, so one person may have done both. The export asks the rule
    again: 409, recorded like every refused export, also for a return that was exported before. What was exported stays.
    Once the return is reopened and somebody else has approved it, it can be exported."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    ingest_in(harness, firm)
    return_id = return_id_of(
        request_draft(harness, firm.partner, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    )
    version, run_id, _ = to_approved(harness, firm, return_id)
    if exported_before:
        ok(
            export(harness, firm.preparer, return_id, version, run_id),
            201,
            "export, the approver is another person",
        )
    before = get_return(harness, firm.partner, return_id)

    for who, role, number in ((firm.partner, "partner", "990011"), (firm.manager, "manager", "990001")):
        body = {"role": role, "membership_body": "ICAI", "membership_number": number}
        r = harness.api.patch(f"/api/users/{who.user_id}", headers=firm.partner2.auth, json=body)
        assert ok(r, 200, f"the {role}'s new membership")["membership_number"] == number

    for fmt in ("json", "csv"):
        r = export(harness, firm.preparer, return_id, version, run_id, fmt)
        assert r.status_code == 409, r.text
        assert "990001" not in r.text
    refusals = [s for _, action, s, _ in audit_rows(harness) if action == "return.export_refused"]
    assert refusals == [return_id, return_id]
    after = get_return(harness, firm.partner, return_id)
    assert (after["state"], after["exports"]) == (before["state"], before["exports"])

    ok(reopen(harness, firm.preparer, return_id), 200, "reopen")
    version, run_id = to_review(harness, firm, return_id)
    assert approve(harness, firm.manager, return_id, version).status_code == 403
    ok(approve(harness, firm.partner2, return_id, version), 201, "somebody else approves")
    ok(export(harness, firm.preparer, return_id, version, run_id), 201, "export")


def test_approval_is_not_reachable_without_a_token(harness: Harness) -> None:
    """Interface item 4: the M0 tenant header never reaches the sign-off endpoints (401), and no
    task type approves or exports a return (agents prepare; humans sign)."""
    firm, return_id = india_draft(harness)
    version, run = to_review(harness, firm, return_id)
    headers = harness.headers(firm.tenant_id)
    body = {"version": version, "acknowledged_flags": []}
    assert (
        harness.api.post(f"/api/returns/{return_id}/approve", headers=headers, json=body).status_code == 401
    )
    assert (
        harness.api.post(
            f"/api/returns/{return_id}/approve", headers=bearer("lodgr_" + "z" * 44), json=body
        ).status_code
        == 401
    )
    task_types = harness.api.get("/api/task-types").json()
    assert not any(
        word in name for name in task_types for word in ("approv", "export", "file", "lodge", "sign")
    )
    no_approval(harness, firm, return_id)
    assert export(harness, firm.manager, return_id, version, run).status_code == 409
