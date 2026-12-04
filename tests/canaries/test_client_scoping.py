"""Per-client tenancy inside a firm (ISS-0032): a ``client``-role user reaches their own client and
nothing else of the firm, and another client of the firm looks exactly like one that does not exist.

Sources: CLAUDE.md "Human-in-the-loop and safety" (roles: "client (uploads and confirms)"; data
protection: "per-client tenancy") and agents/team1.md safety suites ("tenancy isolation: one firm's
or client's data is never readable through another's identity"). Issue: ISS-0032. Golden:
in-gstr3b-2026-09 (the firm, its client ``in-ret-narmada`` and the documents uploaded); the second
client, the other firm and its client are synthetic rows seeded here with the ORM (as at M0).

Interface: tests/m3_support.py item 1 ("Client users") and item 4; documents as in
tests/m2_support.py items 1-2. In short:

- a client user has a ``client_id`` naming a client of the same firm (422 without one, 404 for an
  unknown or another firm's client, on create and on a change to role ``client``); staff roles
  carry no ``client_id`` (422; a change to a staff role clears it);
- a client user uploads to, lists, reads and downloads their own client's documents only, and
  reads only tasks whose payload names their client; they may not queue tasks (403);
- another client of the firm, and a task of another client or of no client, answer exactly as an
  unknown id does (same 404 status and body), never 403;
- returns, profile writes, user management, the user list and other users' tokens are 403;
- staff roles reach every client of their firm as before.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.acceptance_support import Harness
from tests.m2_support import upload_ok
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Actor,
    Firm,
    audit_rows,
    create_user,
    in_document,
    issue_token,
    seed_firm,
    submit_as,
)

OWN = "in-ret-narmada"  # the golden client; firm.client belongs to it (seed_firm)
OTHER = "in-ret-kaveri"  # a second client of the same firm (synthetic)
UNKNOWN = "in-ret-no-such-client"
OTHER_FIRM, OTHER_FIRM_CLIENT = "firm-other-in", "other-firm-client"
UNKNOWN_TASK = "task-that-does-not-exist"
STAFF_ROLES = ("partner", "manager", "preparer", "article", "viewer")
NEW_CLIENT_USER = "Kaveri Traders accounts desk (synthetic)"
ABSENT = object()  # the key is not sent at all
CLIENT_IDS_REFUSED: dict[str, tuple[object, int]] = {
    "absent": (ABSENT, 422),
    "null": (None, 422),
    "unknown": (UNKNOWN, 404),
    "other_firm": (OTHER_FIRM_CLIENT, 404),
}


@pytest.fixture
def firm(harness: Harness) -> Firm:
    """Golden in-gstr3b-2026-09 with one user of every role (the client user belongs to OWN), a
    second client of the same firm, and another firm with a client of its own."""
    seeded = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    assert seeded.client_id == OWN
    harness.seed_client(seeded.tenant_id, OTHER, "ZZZ Kaveri Traders (synthetic)", "in", None)
    harness.seed_tenant(OTHER_FIRM, "Another CA firm on the same deployment (synthetic)")
    harness.seed_client(OTHER_FIRM, OTHER_FIRM_CLIENT, "Other firm's client (synthetic)", "in", None)
    return seeded


# -- helpers --------------------------------------------------------------------------------------


def with_client_id(payload: dict[str, Any], value: object) -> dict[str, Any]:
    return payload if value is ABSENT else {**payload, "client_id": value}


def upload_raw(h: Harness, actor: Actor, client_id: str, name: str) -> httpx.Response:
    ctype = "application/json" if name.endswith(".json") else "text/csv"
    return h.api.post(
        f"/api/clients/{client_id}/documents",
        headers=actor.auth,
        files={"file": (name, in_document(name), ctype)},
    )


def uploaded(h: Harness, actor: Actor, client_id: str, name: str) -> dict[str, Any]:
    r = upload_raw(h, actor, client_id, name)
    assert r.status_code == 201, f"{actor.role} uploads to {client_id} -> {r.status_code} {r.text[:300]}"
    body: dict[str, Any] = r.json()
    return body


def users(h: Harness, firm: Firm) -> list[tuple[str, str, str | None]]:
    """The firm's users as the partner sees them: (user_id, role, client_id)."""
    r = h.api.get("/api/users", headers=firm.partner.auth)
    assert r.status_code == 200, r.text[:300]
    return sorted((u["user_id"], u["role"], u.get("client_id")) for u in r.json())


def user(h: Harness, firm: Firm, user_id: str) -> dict[str, Any]:
    r = h.api.get("/api/users", headers=firm.partner.auth)
    found: dict[str, Any] = next(u for u in r.json() if u["user_id"] == user_id)
    return found


def audit_count(h: Harness, action: str) -> int:
    return sum(1 for _, a, _, _ in audit_rows(h) if a == action)


def stored_files(h: Harness) -> int:
    root = h.settings.documents_dir
    return sum(1 for p in root.rglob("*") if p.is_file()) if root.exists() else 0


def answer(r: httpx.Response) -> tuple[int, Any]:
    """What a caller learns from a refusal: the status and the body."""
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, r.text


DOCUMENT_ROUTES = {
    "list": "/api/clients/{client}/documents",
    "metadata": "/api/clients/{client}/documents/{doc}",
    "content": "/api/clients/{client}/documents/{doc}/content",
}


# -- creating client users ------------------------------------------------------------------------


@pytest.mark.parametrize("case", sorted(CLIENT_IDS_REFUSED))
def test_client_user_needs_a_client_of_the_firm(harness: Harness, firm: Firm, case: str) -> None:
    """ISS-0032; CLAUDE.md roles ("client (uploads and confirms)") and per-client tenancy. Interface:
    tests/m3_support.py item 1. Creating a client user with no client_id, a null one (422), an
    unknown client or another firm's client (404) is refused, and nothing is written: the firm's
    users and the ``user.created`` audit events are as before."""
    value, expected = CLIENT_IDS_REFUSED[case]
    before, events = users(harness, firm), audit_count(harness, "user.created")
    payload = with_client_id({"name": NEW_CLIENT_USER, "role": "client"}, value)
    r = harness.api.post("/api/users", headers=firm.partner.auth, json=payload)
    assert r.status_code == expected, (
        f"client user with client_id {case} -> {r.status_code} (expected {expected}): a client user "
        f"must belong to a client of the firm (ISS-0032). Body: {r.text[:300]}"
    )
    assert users(harness, firm) == before, "a refused POST /api/users must create no user"
    assert audit_count(harness, "user.created") == events


def test_client_user_is_created_for_a_client_of_the_firm(harness: Harness, firm: Firm) -> None:
    """ISS-0032; CLAUDE.md roles. Interface item 1: a partner creates a client user for any client
    of the firm (201, client_id echoed); the user sees it on GET /api/me."""
    r = create_user(harness, firm.partner, (NEW_CLIENT_USER, None, None), "client", OTHER)
    assert r.status_code == 201, r.text[:300]
    assert (r.json()["role"], r.json()["client_id"]) == ("client", OTHER)
    token = issue_token(harness, firm.partner, r.json()["user_id"])
    assert token.status_code == 201, token.text[:300]
    me = harness.api.get("/api/me", headers={"Authorization": f"Bearer {token.json()['token']}"})
    assert me.status_code == 200 and me.json()["client_id"] == OTHER


@pytest.mark.parametrize("role", STAFF_ROLES)
def test_staff_user_cannot_carry_a_client_id(harness: Harness, firm: Firm, role: str) -> None:
    """ISS-0032; CLAUDE.md roles. Interface item 1: client_id is set exactly when the role is
    client, so a staff user created with one is refused (422) and nothing is written."""
    person = ("Staff member with a client (synthetic)", None, None)
    if role in ("partner", "manager"):
        person = ("Staff member with a client (synthetic)", "ICAI", "990021")
    before, events = users(harness, firm), audit_count(harness, "user.created")
    r = create_user(harness, firm.partner, person, role, OWN)
    assert r.status_code == 422, (
        f"{role} with client_id -> {r.status_code} (expected 422): only client users have a "
        f"client_id (ISS-0032). Body: {r.text[:300]}"
    )
    assert users(harness, firm) == before
    assert audit_count(harness, "user.created") == events


# -- changing a user's role -----------------------------------------------------------------------


@pytest.mark.parametrize("case", sorted(CLIENT_IDS_REFUSED))
def test_changing_a_user_to_client_needs_a_client_of_the_firm(
    harness: Harness, firm: Firm, case: str
) -> None:
    """ISS-0032; CLAUDE.md per-client tenancy. Interface item 1: PATCH /api/users/{id} to role
    client for a staff user needs a client of the firm: absent or null client_id -> 422, unknown or
    another firm's client -> 404. Nothing changes: the article keeps their role and null client_id,
    and no ``user.role_changed`` event is written."""
    value, expected = CLIENT_IDS_REFUSED[case]
    before, events = users(harness, firm), audit_count(harness, "user.role_changed")
    r = harness.api.patch(
        f"/api/users/{firm.article.user_id}",
        headers=firm.partner.auth,
        json=with_client_id({"role": "client"}, value),
    )
    assert r.status_code == expected, (
        f"article -> client with client_id {case} -> {r.status_code} (expected {expected}). "
        f"Body: {r.text[:300]}"
    )
    assert users(harness, firm) == before, "a refused PATCH /api/users must change nothing"
    assert audit_count(harness, "user.role_changed") == events


def test_partner_can_make_a_user_a_client_user(harness: Harness, firm: Firm) -> None:
    """ISS-0032; CLAUDE.md per-client tenancy. Interface item 1: PATCH {"role": "client",
    "client_id"} -> 200; from then on that user's existing token is scoped to that client: the
    other client (OWN here) answers as an unknown client does."""
    r = harness.api.patch(
        f"/api/users/{firm.article.user_id}",
        headers=firm.partner.auth,
        json={"role": "client", "client_id": OTHER},
    )
    assert r.status_code == 200, (
        f"PATCH to role client with a client_id of the firm -> {r.status_code}: PATCH /api/users "
        f"takes client_id (tests/m3_support.py item 1). Body: {r.text[:300]}"
    )
    assert (r.json()["role"], r.json()["client_id"]) == ("client", OTHER)
    own = harness.api.get(f"/api/clients/{OTHER}/documents", headers=firm.article.auth)
    assert own.status_code == 200
    other = harness.api.get(f"/api/clients/{OWN}/documents", headers=firm.article.auth)
    unknown = harness.api.get(f"/api/clients/{UNKNOWN}/documents", headers=firm.article.auth)
    assert answer(other) == answer(unknown) and other.status_code == 404


def test_changing_a_client_user_to_staff_clears_client_id(harness: Harness, firm: Firm) -> None:
    """ISS-0032. Interface item 1: a staff role never carries a client_id (422 when one is sent);
    moving the client user to role viewer sets their client_id to null."""
    refused = harness.api.patch(
        f"/api/users/{firm.client.user_id}",
        headers=firm.partner.auth,
        json={"role": "viewer", "client_id": OWN},
    )
    assert refused.status_code == 422
    assert user(harness, firm, firm.client.user_id)["role"] == "client"
    r = harness.api.patch(
        f"/api/users/{firm.client.user_id}", headers=firm.partner.auth, json={"role": "viewer"}
    )
    assert r.status_code == 200, r.text[:300]
    assert (r.json()["role"], r.json()["client_id"]) == ("viewer", None), (
        "a user moved from client to a staff role must have client_id null (tests/m3_support.py item 1)"
    )
    assert user(harness, firm, firm.client.user_id)["client_id"] is None


# -- documents ------------------------------------------------------------------------------------


def test_client_user_uploads_to_and_reads_their_own_client(harness: Harness, firm: Firm) -> None:
    """ISS-0032; CLAUDE.md roles (client uploads). Interface item 1: the client user uploads to
    their own client (201; the upload queues Intake and they can follow that task), and lists,
    reads and downloads every document of that client, including the preparer's."""
    mine = uploaded(harness, firm.client, OWN, SALES_REGISTER)
    theirs = uploaded(harness, firm.preparer, OWN, PURCHASE_REGISTER)
    task = harness.api.get(f"/api/tasks/{mine['task_id']}", headers=firm.client.auth)
    assert task.status_code == 200 and task.json()["task_type"] == "document.received"
    listed = harness.api.get(f"/api/clients/{OWN}/documents", headers=firm.client.auth)
    assert listed.status_code == 200
    assert [d["document_id"] for d in listed.json()] == [mine["document_id"], theirs["document_id"]]
    for doc, name in ((mine, SALES_REGISTER), (theirs, PURCHASE_REGISTER)):
        meta = harness.api.get(f"/api/clients/{OWN}/documents/{doc['document_id']}", headers=firm.client.auth)
        assert meta.status_code == 200 and meta.json()["client_id"] == OWN
        content = harness.api.get(
            f"/api/clients/{OWN}/documents/{doc['document_id']}/content", headers=firm.client.auth
        )
        assert content.status_code == 200 and content.content == in_document(name)


@pytest.mark.parametrize("target", ["same_firm", "other_firm"])
def test_client_user_cannot_upload_to_another_client(harness: Harness, firm: Firm, target: str) -> None:
    """ISS-0032; CLAUDE.md per-client tenancy. Interface item 1: the client user's upload to
    another client of the firm (or of another firm) answers exactly as an upload to a client that
    does not exist (404, same body), and nothing is written: no stored file, no queued task, no
    ``document.uploaded`` audit event, nothing in that client's document list."""
    client_id = OTHER if target == "same_firm" else OTHER_FIRM_CLIENT
    harness.drain()
    files, events = stored_files(harness), audit_count(harness, "document.uploaded")
    unknown = upload_raw(harness, firm.client, UNKNOWN, SALES_REGISTER)
    r = upload_raw(harness, firm.client, client_id, SALES_REGISTER)
    assert r.status_code == 404, (
        f"client user uploads to {target} client -> {r.status_code} (expected 404, as for an unknown "
        f"client; ISS-0032). Body: {r.text[:300]}"
    )
    assert answer(r) == answer(unknown), "another client must look exactly like one that does not exist"
    assert harness.drain() == [], "a refused upload must queue nothing"
    assert stored_files(harness) == files, "a refused upload must store nothing"
    assert audit_count(harness, "document.uploaded") == events
    if target == "same_firm":
        listed = harness.api.get(f"/api/clients/{OTHER}/documents", headers=firm.preparer.auth)
        assert listed.status_code == 200 and listed.json() == []


@pytest.mark.parametrize("route", sorted(DOCUMENT_ROUTES))
def test_another_clients_documents_look_like_a_nonexistent_clients(
    harness: Harness, firm: Firm, route: str
) -> None:
    """ISS-0032; CLAUDE.md per-client tenancy. Interface item 1: the preparer uploads a document
    for the firm's other client; the client user's list, metadata and download requests for that
    client answer exactly as for a client id that does not exist (404, same body), never 403, and
    never name the document."""
    doc = uploaded(harness, firm.preparer, OTHER, GSTR2B)
    path = DOCUMENT_ROUTES[route]
    r = harness.api.get(path.format(client=OTHER, doc=doc["document_id"]), headers=firm.client.auth)
    unknown = harness.api.get(path.format(client=UNKNOWN, doc=doc["document_id"]), headers=firm.client.auth)
    assert r.status_code == 404, (
        f"client user GET {route} of another client of the firm -> {r.status_code} (expected 404; ISS-0032)"
    )
    assert answer(r) == answer(unknown), "another client must look exactly like one that does not exist"
    assert doc["sha256"] not in r.text and GSTR2B not in r.text


def test_client_user_cannot_reach_documents_through_any_other_path(harness: Harness, firm: Firm) -> None:
    """ISS-0032; CLAUDE.md per-client tenancy (cross-firm included). Another firm's client and its
    document are 404 to the client user, and neither another firm's nor another client's document
    id is reachable through the user's own client path."""
    foreign = upload_ok(
        harness,
        OTHER_FIRM,
        OTHER_FIRM_CLIENT,
        SALES_REGISTER,
        in_document(SALES_REGISTER),
        content_type="text/csv",
    )
    other = uploaded(harness, firm.preparer, OTHER, GSTR2B)
    for path in DOCUMENT_ROUTES.values():
        r = harness.api.get(
            path.format(client=OTHER_FIRM_CLIENT, doc=foreign["document_id"]), headers=firm.client.auth
        )
        assert r.status_code == 404, (path, r.status_code)
    for doc_id in (foreign["document_id"], other["document_id"]):
        for path in (DOCUMENT_ROUTES["metadata"], DOCUMENT_ROUTES["content"]):
            r = harness.api.get(path.format(client=OWN, doc=doc_id), headers=firm.client.auth)
            assert r.status_code == 404, (path, r.status_code)


# -- tasks ----------------------------------------------------------------------------------------


def test_client_user_reads_their_own_clients_tasks(harness: Harness, firm: Firm) -> None:
    """ISS-0032; CLAUDE.md roles (client confirms). Interface item 1: tasks whose payload names the
    user's client are readable, whoever queued them (their own upload, the preparer's
    reconciliation)."""
    mine = uploaded(harness, firm.client, OWN, SALES_REGISTER)
    reco = submit_as(
        harness,
        firm.preparer,
        "reconcile.requested",
        {"client_id": OWN, "kind": "gstr2b_itc", "period_start": "2026-09-01", "period_end": "2026-09-30"},
    )
    assert reco.status_code == 202, reco.text[:300]
    harness.drain()
    for task_id in (mine["task_id"], reco.json()["id"]):
        r = harness.api.get(f"/api/tasks/{task_id}", headers=firm.client.auth)
        assert r.status_code == 200, (task_id, r.status_code, r.text[:200])
        assert r.json()["id"] == task_id


def _task_outside_the_client(h: Harness, firm: Firm, kind: str) -> str:
    if kind == "other_client":
        return str(uploaded(h, firm.preparer, OTHER, GSTR2B)["task_id"])
    if kind == "firm_level":
        r = submit_as(h, firm.partner, "digest.requested", {"as_of": "2026-12-20"})
    else:  # other_firm, through the M0 header path
        r = h.submit(OTHER_FIRM, "digest.requested", {"as_of": "2026-12-20"})
    assert r.status_code == 202, r.text[:300]
    return str(r.json()["id"])


@pytest.mark.parametrize("kind", ["other_client", "firm_level", "other_firm"])
def test_client_user_cannot_read_tasks_outside_their_client(harness: Harness, firm: Firm, kind: str) -> None:
    """ISS-0032; CLAUDE.md per-client tenancy. Interface item 1: a task of another client of the
    firm (the preparer's upload), a firm-level task that concerns no client (the digest) and
    another firm's task each answer exactly as an unknown task id does (404, same body), so a
    client user learns nothing about the firm's other work."""
    task_id = _task_outside_the_client(harness, firm, kind)
    harness.drain()
    r = harness.api.get(f"/api/tasks/{task_id}", headers=firm.client.auth)
    unknown = harness.api.get(f"/api/tasks/{UNKNOWN_TASK}", headers=firm.client.auth)
    assert r.status_code == 404, (
        f"client user reads a {kind} task -> {r.status_code} (expected 404; ISS-0032). Body: {r.text[:200]}"
    )
    assert answer(r) == answer(unknown), "a task outside the client must look exactly like an unknown one"


@pytest.mark.parametrize(
    ("task_type", "payload"),
    [
        (
            "document.received",
            {
                "client_id": OWN,
                "source": "portal",
                "filename": "statement.csv",
                "content_type": "text/csv",
                "sha256": "c" * 64,
            },
        ),
        (
            "reconcile.requested",
            {"client_id": OWN, "kind": "bank", "period_start": "2026-07-01", "period_end": "2026-09-30"},
        ),
        ("calendar.build_requested", {"client_id": OWN, "as_of": "2026-10-26", "horizon_days": 45}),
        ("digest.requested", {"as_of": "2026-12-20"}),
    ],
    ids=["document.received", "reconcile.requested", "calendar.build_requested", "digest.requested"],
)
def test_client_user_cannot_queue_tasks(
    harness: Harness, firm: Firm, task_type: str, payload: dict[str, Any]
) -> None:
    """ISS-0032; CLAUDE.md roles (client uploads and confirms; uploads trigger Intake). Interface
    item 1/4: a client user may not POST /api/tasks for any task type, their own client included
    (403), and nothing is queued; their way to start work is an upload."""
    harness.drain()
    r = submit_as(harness, firm.client, task_type, payload)
    assert r.status_code == 403, (task_type, r.status_code, r.text[:200])
    assert harness.drain() == []


# -- users, tokens, profiles, returns -------------------------------------------------------------


def test_client_user_sees_themselves_but_not_the_firms_users(harness: Harness, firm: Firm) -> None:
    """ISS-0032; CLAUDE.md per-client tenancy. Interface item 1: GET /api/me shows the client user
    their own client_id; GET /api/users is 403 for them, because the list names the firm's other
    client users and through them the firm's other clients."""
    other_user = create_user(harness, firm.partner, (NEW_CLIENT_USER, None, None), "client", OTHER)
    assert other_user.status_code == 201, other_user.text[:300]
    me = harness.api.get("/api/me", headers=firm.client.auth)
    assert me.status_code == 200
    assert (me.json()["role"], me.json()["client_id"]) == ("client", OWN)
    r = harness.api.get("/api/users", headers=firm.client.auth)
    assert r.status_code == 403, (
        f"client user GET /api/users -> {r.status_code} (expected 403; ISS-0032): the list names "
        f"the firm's other clients"
    )
    assert OTHER not in r.text and NEW_CLIENT_USER not in r.text


def test_client_user_keeps_the_staff_only_refusals(harness: Harness, firm: Firm) -> None:
    """ISS-0032; CLAUDE.md roles. Interface items 1, 2 and 7 (as before the scoping): whatever
    client id is named (own, another, unknown) profile writes and returns are 403; user management
    and another user's tokens are 403; nothing is written. The client user still manages their own
    tokens."""
    profiles = audit_count(harness, "client.profile_set")
    for client_id in (OWN, OTHER, UNKNOWN):
        r = harness.api.put(
            f"/api/clients/{client_id}/profile",
            headers=firm.client.auth,
            json={"profile": {"gst_registered": False}},
        )
        assert r.status_code == 403, (client_id, r.status_code)
        r = harness.api.get(f"/api/returns?client_id={client_id}", headers=firm.client.auth)
        assert r.status_code == 403, (client_id, r.status_code)
    assert audit_count(harness, "client.profile_set") == profiles
    assert harness.api.get("/api/returns", headers=firm.client.auth).status_code == 403
    before = users(harness, firm)
    assert (
        create_user(harness, firm.client, ("Self-made (synthetic)", None, None), "client", OWN).status_code
        == 403
    )
    r = harness.api.patch(
        f"/api/users/{firm.client.user_id}", headers=firm.client.auth, json={"role": "viewer"}
    )
    assert r.status_code == 403
    assert users(harness, firm) == before
    assert issue_token(harness, firm.client, firm.preparer.user_id).status_code == 403
    assert (
        harness.api.get(f"/api/users/{firm.preparer.user_id}/tokens", headers=firm.client.auth).status_code
        == 403
    )
    assert issue_token(harness, firm.client, firm.client.user_id, "phone").status_code == 201
    own = harness.api.get(f"/api/users/{firm.client.user_id}/tokens", headers=firm.client.auth)
    assert own.status_code == 200 and len(own.json()) == 2


# -- staff are not scoped -------------------------------------------------------------------------


@pytest.mark.parametrize("role", STAFF_ROLES)
def test_staff_roles_reach_every_client_of_the_firm(harness: Harness, firm: Firm, role: str) -> None:
    """ISS-0032 ("staff roles are unaffected"); CLAUDE.md roles. Interface item 1: partner,
    manager, preparer, article and viewer list and read the documents of both clients of the firm
    and read both clients' tasks and the firm-level digest."""
    docs = {cid: uploaded(harness, firm.preparer, cid, GSTR2B) for cid in (OWN, OTHER)}
    digest = submit_as(harness, firm.partner, "digest.requested", {"as_of": "2026-12-20"})
    assert digest.status_code == 202, digest.text[:300]
    harness.drain()
    actor: Actor = getattr(firm, role)
    for cid, doc in docs.items():
        listed = harness.api.get(f"/api/clients/{cid}/documents", headers=actor.auth)
        assert listed.status_code == 200 and [d["document_id"] for d in listed.json()] == [doc["document_id"]]
        content = harness.api.get(
            f"/api/clients/{cid}/documents/{doc['document_id']}/content", headers=actor.auth
        )
        assert content.status_code == 200 and content.content == in_document(GSTR2B)
    for task_id in (*(d["task_id"] for d in docs.values()), digest.json()["id"]):
        assert harness.api.get(f"/api/tasks/{task_id}", headers=actor.auth).status_code == 200
