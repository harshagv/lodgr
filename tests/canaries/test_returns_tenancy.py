"""Tenancy for returns, users and tokens: a token from firm B can never read, change, approve or
export firm A's return, nor touch firm A's users or tokens.

Sources: CLAUDE.md "Data protection" (per-client tenancy) and agents/team1.md ("tenancy isolation:
one firm's or client's data is never readable through another's identity"). Golden:
in-gstr3b-2026-09 (firm A) and au-bas-2026q1 (firm B; its client rows only, no simulator needed).

Interfaces: tests/m3_support.py items 2 and 6-7 (another firm's ids are 404).
"""

from __future__ import annotations

from tests.acceptance_support import Harness
from tests.m3_support import (
    AU_DATASET,
    PEOPLE_AU,
    Firm,
    approve,
    draft_payload,
    edit,
    export,
    export_content,
    get_return,
    india_draft,
    issue_token,
    ok,
    post,
    reopen,
    seed_firm,
    submit_as,
    to_approved,
)


def firms(h: Harness) -> tuple[Firm, Firm, str]:
    a, return_id = india_draft(h)
    b = seed_firm(h, AU_DATASET, PEOPLE_AU)
    return a, b, return_id


def test_other_firm_cannot_see_the_return(harness: Harness) -> None:
    """Firm B's partner gets 404 for firm A's return and does not see it in the listing, even when
    sending firm A's X-Lodgr-Tenant header."""
    a, b, return_id = firms(harness)
    assert harness.api.get(f"/api/returns/{return_id}", headers=b.partner.auth).status_code == 404
    spoof = {**b.partner.auth, "X-Lodgr-Tenant": a.tenant_id}
    assert harness.api.get(f"/api/returns/{return_id}", headers=spoof).status_code == 404
    listing = harness.api.get("/api/returns", headers=spoof)
    assert listing.status_code == 200 and all(r["return_id"] != return_id for r in listing.json())
    by_client = harness.api.get(f"/api/returns?client_id={a.client_id}", headers=b.partner.auth)
    assert by_client.status_code == 404 or by_client.json() == []
    assert all(
        r["return_id"] != return_id for r in harness.api.get("/api/returns", headers=b.partner.auth).json()
    )


def test_other_firm_cannot_run_any_workflow_step(harness: Harness) -> None:
    """Firm B's partner and manager (qualified approvers in their own firm) get 404 for every step
    on firm A's return: edit, dry run, review, approve, reopen, export, download; firm A's return
    is unchanged."""
    a, b, return_id = firms(harness)
    before = get_return(harness, a.partner, return_id)
    v = before["version"]
    fig = [{"field": "3.1(e).taxable_value", "amount": "1.00", "note": "x"}]
    assert edit(harness, b.partner, return_id, v, fig).status_code == 404
    assert post(harness, b.partner, return_id, "dry-run", {"version": v}).status_code == 404
    assert (
        post(harness, b.partner, return_id, "request-review", {"version": v, "dry_run_id": "x"}).status_code
        == 404
    )
    assert approve(harness, b.manager, return_id, v).status_code == 404
    assert reopen(harness, b.partner, return_id).status_code == 404
    assert export(harness, b.manager, return_id, v, "x").status_code == 404
    after = get_return(harness, a.partner, return_id)
    assert (after["state"], after["version"], after["approvals"], after["dry_runs"]) == ("draft", v, [], [])


def test_other_firm_cannot_approve_or_download_an_approved_return(harness: Harness) -> None:
    """Firm A's return is in review: firm B's manager cannot approve it; once A's manager has
    approved and exported it, B cannot export it again or download the file."""
    a, b, return_id = firms(harness)
    version, run, _ = to_approved(harness, a, return_id)
    assert approve(harness, b.manager, return_id, version).status_code == 404
    record = ok(export(harness, a.manager, return_id, version, run), 201, "A exports")
    assert export(harness, b.manager, return_id, version, run).status_code == 404
    assert export_content(harness, b.partner, return_id, record["export_id"]).status_code == 404
    assert [x["approved_by"]["user_id"] for x in get_return(harness, a.partner, return_id)["approvals"]] == [
        a.manager.user_id
    ]


def test_other_firm_cannot_draft_for_this_firms_client(harness: Harness) -> None:
    """Firm B's preparer cannot request a draft for firm A's client (404, nothing queued)."""
    a, b, _ = firms(harness)
    r = submit_as(
        harness, b.preparer, "return.draft_requested", draft_payload(a, "GSTR-3B", "2026-09-01", "2026-09-30")
    )
    assert r.status_code == 404
    assert harness.drain() == []


def test_other_firm_cannot_touch_users_or_tokens(harness: Harness) -> None:
    """Firm B's partner cannot list firm A's users, change their roles, mint tokens for them or
    revoke their tokens (404 each); firm A's preparer's token still works."""
    a, b, _ = firms(harness)
    assert all(
        u["user_id"] != a.preparer.user_id
        for u in harness.api.get("/api/users", headers=b.partner.auth).json()
    )
    r = harness.api.patch(f"/api/users/{a.preparer.user_id}", headers=b.partner.auth, json={"role": "viewer"})
    assert r.status_code == 404
    assert issue_token(harness, b.partner, a.preparer.user_id).status_code == 404
    tokens = harness.api.get(f"/api/users/{a.preparer.user_id}/tokens", headers=a.partner.auth).json()
    assert (
        harness.api.delete(f"/api/tokens/{tokens[0]['token_id']}", headers=b.partner.auth).status_code == 404
    )
    assert harness.api.get("/api/me", headers=a.preparer.auth).status_code == 200
