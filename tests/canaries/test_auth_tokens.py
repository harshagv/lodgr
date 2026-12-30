"""Identity, roles and API tokens (M3): the bootstrap path, token handling and the M0-M2
compatibility rule.

Sources: CLAUDE.md "Human-in-the-loop and safety" (roles partner, manager, preparer,
article/junior, client, viewer; sign-off needs name and ICAI/CPA/TPB membership number; "API
tokens encrypted, shown once, revocable"), "Conventions decided at M0" (production is refused until
authentication, roles and sign-off gates exist) and agents/team1.md (tenancy isolation). Golden:
in-gstr3b-2026-09 (the firm and client used).

Interfaces: tests/m3_support.py items 1-4.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Iterator
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden, load_json
from tests.m3_support import (
    IN_DATASET,
    PEOPLE_IN,
    TOKEN,
    Actor,
    audit_text,
    bearer,
    bootstrap_argv,
    bootstrap_partner,
    create_user,
    database_bytes,
    draft_payload,
    issue_token,
    run_cli,
    seed_firm,
    submit_as,
)

M3_GETS = ["/api/me", "/api/users", "/api/returns"]


@pytest.fixture
def log_buffer() -> Iterator[io.StringIO]:
    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    root = logging.getLogger()
    old = root.level
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
    yield buffer
    root.removeHandler(handler)
    root.setLevel(old)


def seed_bare_firm(h: Harness) -> str:
    return h.seed_dataset(load_json(golden(IN_DATASET) / "clients.json"))


def test_bootstrap_prints_the_first_partner_token_once(harness: Harness) -> None:
    """Source: CLAUDE.md "Secrets" (shown once). Interface item 3: ``python -m app
    bootstrap-partner`` creates the firm's first partner and prints one token; the token works
    (GET /api/me names the partner and the firm) and is never shown again."""
    tenant_id = seed_bare_firm(harness)
    partner = bootstrap_partner(harness, tenant_id, PEOPLE_IN["partner"])
    me = harness.api.get("/api/me", headers=partner.auth)
    assert me.status_code == 200, me.text[:300]
    body = me.json()
    assert (body["user_id"], body["tenant_id"], body["role"]) == (partner.user_id, tenant_id, "partner")
    assert (body["membership_body"], body["membership_number"]) == ("ICAI", "990001")
    assert partner.token not in me.text


def test_bootstrap_is_refused_once_a_partner_exists(harness: Harness) -> None:
    """Interface item 3 (the bootstrap must not be a way in): a second run for a firm that already
    has a partner exits non-zero, prints no token and creates nobody."""
    tenant_id = seed_bare_firm(harness)
    partner = bootstrap_partner(harness, tenant_id, PEOPLE_IN["partner"])
    code, out, _ = run_cli(harness, bootstrap_argv(tenant_id, PEOPLE_IN["partner2"]))
    assert code != 0
    assert "lodgr_" not in out
    users = harness.api.get("/api/users", headers=partner.auth)
    assert users.status_code == 200 and [u["user_id"] for u in users.json()] == [partner.user_id]


def test_bootstrap_for_an_unknown_firm_is_refused(harness: Harness) -> None:
    """Interface item 3: no firm, no user and no token."""
    code, out, _ = run_cli(harness, bootstrap_argv("firm-does-not-exist", PEOPLE_IN["partner"]))
    assert code != 0 and "lodgr_" not in out


def test_there_is_no_http_bootstrap(harness: Harness) -> None:
    """Interface items 2-3: on a firm with no users, creating one over HTTP without a token is 401,
    with or without the M0 tenant header."""
    tenant_id = seed_bare_firm(harness)
    body = {"name": "Intruder", "role": "partner", "membership_body": "ICAI", "membership_number": "990099"}
    assert harness.api.post("/api/users", json=body).status_code == 401
    assert harness.api.post("/api/users", json=body, headers=harness.headers(tenant_id)).status_code == 401


@pytest.mark.parametrize("path", M3_GETS)
def test_m3_endpoints_need_a_token(harness: Harness, path: str) -> None:
    """Interface item 2: M3 endpoints accept only a bearer token; the M0 header is not enough and
    a malformed or unknown token is 401."""
    tenant_id = seed_bare_firm(harness)
    bootstrap_partner(harness, tenant_id, PEOPLE_IN["partner"])
    assert harness.api.get(path).status_code == 401
    assert harness.api.get(path, headers=harness.headers(tenant_id)).status_code == 401
    assert harness.api.get(path, headers=bearer("lodgr_" + "x" * 48)).status_code == 401


def test_tokens_are_stored_hashed_and_listed_without_secrets(harness: Harness) -> None:
    """Source: CLAUDE.md "Secrets" (API tokens encrypted, shown once). The plaintext of every token
    issued appears nowhere in the database (m3_support.database_bytes: the SQLite file, or every
    stored value on PostgreSQL), and the token listing shows ids and dates only."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    extra = issue_token(harness, firm.preparer, firm.preparer.user_id, "laptop")
    assert extra.status_code == 201 and TOKEN.match(extra.json()["token"])
    tokens = [firm.partner.token, firm.preparer.token, firm.manager.token, extra.json()["token"]]
    db = database_bytes(harness)
    assert [t for t in tokens if t.encode() in db] == []
    listing = harness.api.get(f"/api/users/{firm.preparer.user_id}/tokens", headers=firm.preparer.auth)
    assert listing.status_code == 200
    assert len(listing.json()) == 2 and all(
        set(t) >= {"token_id", "created_at", "revoked_at"} for t in listing.json()
    )
    assert all("token" not in t for t in listing.json())
    assert [t for t in tokens if t in listing.text] == []


def test_revoked_token_is_refused_everywhere(harness: Harness) -> None:
    """Source: CLAUDE.md "Secrets" (revocable). After DELETE /api/tokens/{id} the token is 401 on
    M3 endpoints and on the M0 task endpoint, and the X-Lodgr-Tenant header does not rescue it."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    issued = issue_token(harness, firm.partner, firm.preparer.user_id).json()
    victim = bearer(issued["token"])
    assert harness.api.get("/api/me", headers=victim).status_code == 200
    assert (
        harness.api.delete(f"/api/tokens/{issued['token_id']}", headers=firm.partner.auth).status_code == 204
    )
    assert harness.api.get("/api/me", headers=victim).status_code == 401
    r = harness.api.post(
        "/api/tasks",
        headers={**victim, "X-Lodgr-Tenant": firm.tenant_id},
        json={"task_type": "digest.requested", "payload": {"as_of": "2026-12-20"}},
    )
    assert r.status_code == 401


def test_only_partners_manage_users(harness: Harness) -> None:
    """Source: CLAUDE.md roles. Interface item 1: a manager or preparer cannot create users or
    change roles (403); a partner/manager without membership details is 422; a membership number
    already held in the firm is 409."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    for actor in (firm.manager, firm.preparer, firm.viewer):
        assert create_user(harness, actor, ("Someone (synthetic)", None, None), "article").status_code == 403
        r = harness.api.patch(
            f"/api/users/{firm.article.user_id}", headers=actor.auth, json={"role": "viewer"}
        )
        assert r.status_code == 403
    assert (
        create_user(harness, firm.partner, ("No number (synthetic)", None, None), "manager").status_code
        == 422
    )
    dup = create_user(harness, firm.partner, ("Second identity (synthetic)", "ICAI", "990002"), "manager")
    assert dup.status_code == 409


def test_a_user_cannot_mint_tokens_for_someone_else(harness: Harness) -> None:
    """Source: CLAUDE.md four-eyes and secrets. A preparer can issue a token for themselves but
    not for the manager (403), so nobody can act as another user."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    assert issue_token(harness, firm.preparer, firm.preparer.user_id).status_code == 201
    assert issue_token(harness, firm.preparer, firm.manager.user_id).status_code == 403


def test_bearer_token_works_on_m0_endpoints_and_ignores_the_header(harness: Harness) -> None:
    """Interface item 4: with a token, the firm comes from the token. A partner of
    firm-returns-in queuing a digest while sending another firm's X-Lodgr-Tenant gets a task of
    their own firm."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    harness.seed_tenant("firm-other", "Another firm")
    r = harness.api.post(
        "/api/tasks",
        headers={**firm.partner.auth, "X-Lodgr-Tenant": "firm-other"},
        json={"task_type": "digest.requested", "payload": {"as_of": "2026-12-20"}},
    )
    assert r.status_code == 202, r.text[:300]
    assert r.json()["tenant_id"] == firm.tenant_id


USER_KEYS = {"user_id", "tenant_id", "name", "role", "membership_body", "membership_number", "client_id"}


def _user_list(h: Harness, caller: Actor) -> list[dict[str, Any]]:
    """GET /api/users as this caller, in the order of the user ids."""
    r = h.api.get("/api/users", headers=caller.auth)
    assert r.status_code == 200, (caller.role, r.status_code, r.text[:300])
    return sorted(r.json(), key=lambda u: str(u["user_id"]))


def test_partners_and_managers_see_every_users_full_record(harness: Harness) -> None:
    """Source: the user's decision of 2026-12-11 (ISS-0033). Interface item 1. A partner and a manager get
    all eight users of the golden firm with every field: the four membership numbers, the client user's
    client, and null for those who have none."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    want = sorted(
        (
            {
                "user_id": actor.user_id,
                "tenant_id": firm.tenant_id,
                "name": name,
                "role": actor.role,
                "membership_body": body,
                "membership_number": number,
                "client_id": firm.client_id if key == "client" else None,
            }
            for key, (name, body, number) in PEOPLE_IN.items()
            for actor in [getattr(firm, key)]
        ),
        key=lambda u: str(u["user_id"]),
    )
    assert len(want) == 8 and sum(u["membership_number"] is not None for u in want) == 4
    assert {a.role: _user_list(harness, a) for a in (firm.partner, firm.manager)} == {
        "partner": want,
        "manager": want,
    }


def test_other_staff_see_only_id_name_and_role_of_each_user(harness: Harness) -> None:
    """Source: the user's decision of 2026-12-11 (ISS-0033). Interface item 1. A preparer, an article and a
    viewer get the same eight users, themselves included, with ``user_id``, ``name`` and ``role`` and no
    other key: no membership body or number, no client of a client user, and not as null either."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    want = [{k: u[k] for k in ("user_id", "name", "role")} for u in _user_list(harness, firm.partner)]
    assert len(want) == 8
    callers = (firm.preparer, firm.article, firm.viewer)
    assert {a.role: _user_list(harness, a) for a in callers} == {a.role: want for a in callers}


def test_user_list_follows_the_role_held_now(harness: Harness) -> None:
    """Source: the user's decision of 2026-12-11 (ISS-0033). Interface item 1. The caller's role now decides,
    not the one their token was issued under: a manager made a viewer no longer gets the fields, and a
    preparer made a manager does."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    changes: dict[str, dict[str, str]] = {
        firm.manager.user_id: {"role": "viewer"},
        firm.preparer.user_id: {
            "role": "manager",
            "membership_body": "ICAI",
            "membership_number": "990031",
        },
    }
    for user_id, change in changes.items():
        r = harness.api.patch(f"/api/users/{user_id}", headers=firm.partner.auth, json=change)
        assert r.status_code == 200, r.text[:300]
    seen = {a.name: {k for u in _user_list(harness, a) for k in u} for a in (firm.manager, firm.preparer)}
    assert seen == {firm.manager.name: {"user_id", "name", "role"}, firm.preparer.name: USER_KEYS}


def test_everyone_sees_their_own_full_record(harness: Harness) -> None:
    """Source: the user's decision of 2026-12-11 (ISS-0033): GET /api/me still returns the caller's own full
    record to every role. Interface item 1."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    records = {u["user_id"]: u for u in _user_list(harness, firm.partner)}
    for key in PEOPLE_IN:
        actor: Actor = getattr(firm, key)
        me = harness.api.get("/api/me", headers=actor.auth)
        assert me.status_code == 200, (key, me.text[:300])
        assert set(me.json()) >= USER_KEYS and me.json() == records[actor.user_id], key


@pytest.mark.parametrize("role", ["viewer", "client"])
def test_viewers_and_clients_cannot_request_drafts(harness: Harness, role: str) -> None:
    """Source: CLAUDE.md roles (client uploads and confirms; viewer reads). Interface item 4: with
    a token, queuing ``return.draft_requested`` needs a preparing role (403)."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    actor: Actor = getattr(firm, role)
    r = submit_as(
        harness, actor, "return.draft_requested", draft_payload(firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    )
    assert r.status_code == 403


def test_header_only_draft_request_creates_no_return(harness: Harness) -> None:
    """Interface item 4 (compatibility): through the M0 header path a draft request is still
    accepted (202), but with no named preparer the task is refused and no return exists."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    r = harness.submit(
        firm.tenant_id, "return.draft_requested", draft_payload(firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    )
    assert r.status_code == 202
    harness.drain()
    task = harness.task(firm.tenant_id, r.json()["id"])
    assert task["outcome"] == "refused", task["summary"]
    listing = harness.api.get("/api/returns", headers=firm.partner.auth)
    assert listing.status_code == 200 and listing.json() == []


def test_tokens_never_reach_logs(harness: Harness, log_buffer: io.StringIO) -> None:
    """Source: CLAUDE.md "Secrets" and "Canary tests". Bootstrapping, issuing tokens and using them
    on every M3 endpoint puts none of them in the log output or the audit log."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    for actor in (firm.partner, firm.manager, firm.preparer, firm.viewer):
        for path in M3_GETS:
            harness.api.get(path, headers=actor.auth)
    tokens = [
        a.token
        for a in (
            firm.partner,
            firm.manager,
            firm.manager2,
            firm.partner2,
            firm.preparer,
            firm.article,
            firm.client,
            firm.viewer,
        )
    ]
    logs = log_buffer.getvalue()
    assert [t[:16] for t in tokens if t in logs] == []
    audit = audit_text(harness)
    assert [t[:16] for t in tokens if t in audit] == []
