"""Per-client tenancy inside a firm (ISS-0032): app.identity.client_scope / check_client and the
scoped lookups of app.api (_client_or_404, _document_or_404, _task_or_404)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import identity, queue
from app.config import Settings
from app.identity import MembershipBody, Role
from app.models import AuditEvent, Client, Document, Task, User

OWN, OTHER, UNKNOWN = "a-client", "a-client-2", "no-such-client"
FOREIGN = "b-client"  # firm-b's client (conftest)
FILES = {"file": ("note.txt", b"hello", "text/plain")}


@pytest.fixture
def second_client(factory: sessionmaker[Session]) -> None:
    with factory.begin() as s:
        s.add(Client(id=OTHER, tenant_id="firm-a", name="A Client 2", jurisdiction="in"))


def _user(
    factory: sessionmaker[Session], role: Role, client_id: str | None = None, number: str | None = None
) -> str:
    with factory.begin() as s:
        return identity.create_user(
            s,
            tenant_id="firm-a",
            name=f"{role} (synthetic)",
            role=role,
            membership_body=MembershipBody.ICAI if number else None,
            membership_number=number,
            client_id=client_id,
            actor="test",
        ).id


def _auth(factory: sessionmaker[Session], user_id: str) -> dict[str, str]:
    with factory.begin() as s:
        issued = identity.issue_token(s, s.get_one(User, user_id), label=None, actor="test")
    return {"Authorization": f"Bearer {issued.token}"}


def _actions(factory: sessionmaker[Session], action: str) -> int:
    with factory() as s:
        return len(list(s.scalars(select(AuditEvent.seq).where(AuditEvent.action == action))))


def _answer(r: Any) -> tuple[int, Any]:
    return r.status_code, r.json()


# -- the scope helper -----------------------------------------------------------------------------


def _ids(factory: sessionmaker[Session], user: User | None) -> list[str]:
    with factory() as s:
        return list(
            s.scalars(
                select(Client.id)
                .where(Client.tenant_id == "firm-a", identity.client_scope(user, Client.id))
                .order_by(Client.id)
            )
        )


@pytest.mark.usefixtures("second_client")
def test_client_scope_is_every_client_for_staff_and_the_header_path(factory: sessionmaker[Session]) -> None:
    assert _ids(factory, None) == [OWN, OTHER]
    for role in identity.STAFF_ROLES:
        assert _ids(factory, User(role=role.value, client_id=None)) == [OWN, OTHER]
    assert Role.CLIENT not in identity.STAFF_ROLES and identity.PREPARING_ROLES < identity.STAFF_ROLES


@pytest.mark.usefixtures("second_client")
def test_client_scope_is_the_own_client_only_and_nothing_without_one(factory: sessionmaker[Session]) -> None:
    assert _ids(factory, User(role="client", client_id=OTHER)) == [OTHER]
    assert _ids(factory, User(role="client", client_id=None)) == []  # fails closed


def test_client_scope_on_task_payloads_tolerates_a_payload_without_client_id(
    factory: sessionmaker[Session],
) -> None:
    with factory.begin() as s:
        for payload in ({"as_of": "2026-12-20"}, {"client_id": OWN, "as_of": "2026-11-30"}):
            task_type = "digest.requested" if "client_id" not in payload else "calendar.build_requested"
            queue.enqueue(s, tenant_id="firm-a", task_type=task_type, payload=payload, actor="t")
    expr = Task.payload["client_id"].as_string()
    with factory() as s:
        found = {
            who: [t.task_type for t in s.scalars(select(Task).where(identity.client_scope(user, expr)))]
            for who, user in (
                ("staff", User(role="viewer", client_id=None)),
                ("own", User(role="client", client_id=OWN)),
                ("other", User(role="client", client_id=OTHER)),
            )
        }
    assert sorted(found["staff"]) == ["calendar.build_requested", "digest.requested"]
    assert found["own"] == ["calendar.build_requested"] and found["other"] == []


# -- check_client: create and change -------------------------------------------------------------


@pytest.mark.usefixtures("second_client")
def test_check_client_rules(factory: sessionmaker[Session]) -> None:
    with factory() as s:
        identity.check_client(s, "firm-a", Role.CLIENT, OTHER)
        for role in identity.STAFF_ROLES:
            identity.check_client(s, "firm-a", role, None)
            with pytest.raises(identity.ClientIdInvalid):
                identity.check_client(s, "firm-a", role, OWN)
        with pytest.raises(identity.ClientIdInvalid):
            identity.check_client(s, "firm-a", Role.CLIENT, None)
        for client_id in (UNKNOWN, FOREIGN):
            with pytest.raises(identity.UnknownClient):
                identity.check_client(s, "firm-a", Role.CLIENT, client_id)


@pytest.mark.parametrize(
    ("role", "client_id", "error"),
    [
        (Role.CLIENT, None, identity.ClientIdInvalid),
        (Role.CLIENT, UNKNOWN, identity.UnknownClient),
        (Role.CLIENT, FOREIGN, identity.UnknownClient),
        (Role.VIEWER, OWN, identity.ClientIdInvalid),
        (Role.PARTNER, OWN, identity.ClientIdInvalid),
    ],
)
def test_a_refused_create_writes_nothing(
    factory: sessionmaker[Session], role: Role, client_id: str | None, error: type[Exception]
) -> None:
    with factory() as s, pytest.raises(error):
        identity.create_user(
            s,
            tenant_id="firm-a",
            name="x",
            role=role,
            membership_body=MembershipBody.ICAI,
            membership_number="990099",
            client_id=client_id,
            actor="test",
        )
        s.commit()
    with factory() as s:
        assert s.scalars(select(User)).all() == []
    assert _actions(factory, "user.created") == 0


def _change(factory: sessionmaker[Session], user_id: str, role: Role, client_id: str | None) -> User:
    with factory.begin() as s:
        user = identity.change_role(
            s,
            s.get_one(User, user_id),
            role=role,
            membership_body=None,
            membership_number=None,
            client_id=client_id,
            actor="test",
        )
        s.expunge(user)
        return user


@pytest.mark.usefixtures("second_client")
def test_change_role_sets_keeps_moves_and_clears_the_client(factory: sessionmaker[Session]) -> None:
    uid = _user(factory, Role.ARTICLE)
    assert _change(factory, uid, Role.CLIENT, OWN).client_id == OWN
    assert _change(factory, uid, Role.CLIENT, None).client_id == OWN  # kept while a client user
    assert _change(factory, uid, Role.CLIENT, OTHER).client_id == OTHER  # moved
    assert (_change(factory, uid, Role.VIEWER, None).client_id, "cleared") == (None, "cleared")
    with factory() as s:
        events = s.scalars(
            select(AuditEvent).where(AuditEvent.action == "user.role_changed").order_by(AuditEvent.seq)
        ).all()
    assert [e.data["client_id"] for e in events] == [OWN, OWN, OTHER, None]


@pytest.mark.parametrize(
    ("role", "client_id", "error"),
    [
        (Role.CLIENT, None, identity.ClientIdInvalid),
        (Role.CLIENT, UNKNOWN, identity.UnknownClient),
        (Role.CLIENT, FOREIGN, identity.UnknownClient),
        (Role.VIEWER, OWN, identity.ClientIdInvalid),
    ],
)
def test_a_refused_change_changes_nothing(
    factory: sessionmaker[Session], role: Role, client_id: str | None, error: type[Exception]
) -> None:
    staff = _user(factory, Role.ARTICLE)
    client = _user(factory, Role.CLIENT, OWN)
    target = client if role is Role.VIEWER else staff
    with factory() as s, pytest.raises(error):
        identity.change_role(
            s,
            s.get_one(User, target),
            role=role,
            membership_body=None,
            membership_number=None,
            client_id=client_id,
            actor="test",
        )
    with factory() as s:
        assert (s.get_one(User, staff).role, s.get_one(User, staff).client_id) == ("article", None)
        assert (s.get_one(User, client).role, s.get_one(User, client).client_id) == ("client", OWN)
    assert _actions(factory, "user.role_changed") == 0


def test_a_legacy_client_user_without_a_client_must_be_given_one(factory: sessionmaker[Session]) -> None:
    with factory.begin() as s:
        s.add(User(id="legacy", tenant_id="firm-a", name="old", role="client", client_id=None))
    with pytest.raises(identity.ClientIdInvalid):
        _change(factory, "legacy", Role.CLIENT, None)
    assert _change(factory, "legacy", Role.CLIENT, OWN).client_id == OWN


# -- the API: users ------------------------------------------------------------------------------


@pytest.mark.usefixtures("second_client")
def test_user_routes(api: TestClient, factory: sessionmaker[Session]) -> None:
    partner = _auth(factory, _user(factory, Role.PARTNER, number="990001"))
    client_id = _user(factory, Role.CLIENT, OWN)
    client = _auth(factory, client_id)
    assert api.get("/api/me", headers=client).json()["client_id"] == OWN
    assert api.get("/api/users", headers=client).status_code == 403
    assert api.get("/api/users", headers=partner).status_code == 200
    new = {"name": "c", "role": "client"}
    assert api.post("/api/users", headers=partner, json=new).status_code == 422
    assert api.post("/api/users", headers=partner, json=new | {"client_id": None}).status_code == 422
    unknown = api.post("/api/users", headers=partner, json=new | {"client_id": UNKNOWN})
    foreign = api.post("/api/users", headers=partner, json=new | {"client_id": FOREIGN})
    assert _answer(unknown) == _answer(foreign) and unknown.status_code == 404
    staff = {"name": "v", "role": "viewer", "client_id": OWN}
    assert api.post("/api/users", headers=partner, json=staff).status_code == 422
    url = f"/api/users/{client_id}"
    moved = api.patch(url, headers=partner, json={"role": "client", "client_id": OTHER})
    assert (moved.status_code, moved.json()["client_id"]) == (200, OTHER)
    kept = api.patch(url, headers=partner, json={"role": "client"})
    assert (kept.status_code, kept.json()["client_id"]) == (200, OTHER)
    assert api.patch(url, headers=partner, json={"role": "viewer", "client_id": OTHER}).status_code == 422
    cleared = api.patch(url, headers=partner, json={"role": "viewer"})
    assert (cleared.status_code, cleared.json()["client_id"]) == (200, None)


# -- the API: documents and tasks -----------------------------------------------------------------


@pytest.fixture
def scoped(api: TestClient, factory: sessionmaker[Session], second_client: None) -> dict[str, Any]:
    """A preparer's upload to each client of firm-a, a firm-level digest, and a client user of OWN."""
    del second_client
    preparer = _auth(factory, _user(factory, Role.PREPARER))
    docs = {}
    for cid in (OWN, OTHER):
        r = api.post(f"/api/clients/{cid}/documents", headers=preparer, files=FILES)
        assert r.status_code == 201, r.text
        docs[cid] = r.json()
    digest = api.post(
        "/api/tasks",
        headers=preparer,
        json={"task_type": "digest.requested", "payload": {"as_of": "2026-12-20"}},
    )
    assert digest.status_code == 202
    return {
        "docs": docs,
        "digest": digest.json()["id"],
        "client": _auth(factory, _user(factory, Role.CLIENT, OWN)),
        "preparer": preparer,
    }


def _document_routes(doc: dict[str, Any]) -> list[Callable[[str], str]]:
    return [
        lambda c: f"/api/clients/{c}/documents",
        lambda c: f"/api/clients/{c}/documents/{doc['document_id']}",
        lambda c: f"/api/clients/{c}/documents/{doc['document_id']}/content",
    ]


def test_document_routes_are_scoped_and_another_client_looks_unknown(
    api: TestClient, scoped: dict[str, Any]
) -> None:
    client, own, other = scoped["client"], scoped["docs"][OWN], scoped["docs"][OTHER]
    for path in _document_routes(own):
        assert api.get(path(OWN), headers=client).status_code == 200
    for path in _document_routes(other):
        refused, unknown = api.get(path(OTHER), headers=client), api.get(path(UNKNOWN), headers=client)
        assert refused.status_code == 404 and _answer(refused) == _answer(unknown)
        assert api.get(path(OTHER), headers=scoped["preparer"]).status_code == 200  # staff: unscoped
    # Another client's document id through the user's own client path is 404 too.
    assert api.get(_document_routes(other)[1](OWN), headers=client).status_code == 404


def test_tasks_are_scoped_by_the_client_their_payload_names(api: TestClient, scoped: dict[str, Any]) -> None:
    client = scoped["client"]
    own_task, other_task = scoped["docs"][OWN]["task_id"], scoped["docs"][OTHER]["task_id"]
    assert api.get(f"/api/tasks/{own_task}", headers=client).status_code == 200
    unknown = api.get("/api/tasks/no-such-task", headers=client)
    for task_id in (other_task, scoped["digest"]):
        r = api.get(f"/api/tasks/{task_id}", headers=client)
        assert r.status_code == 404 and _answer(r) == _answer(unknown)
        assert api.get(f"/api/tasks/{task_id}", headers=scoped["preparer"]).status_code == 200


def test_a_refused_upload_is_404_before_the_body_is_read_and_writes_nothing(
    api: TestClient, factory: sessionmaker[Session], settings: Settings, scoped: dict[str, Any]
) -> None:
    client = scoped["client"]

    def counts() -> tuple[int, int, int, int]:
        root: Path = settings.documents_dir
        with factory() as s:
            documents, tasks = (
                len(s.scalars(select(Document.seq)).all()),
                len(s.scalars(select(Task.id)).all()),
            )
        files = sum(1 for p in root.rglob("*") if p.is_file())
        return files, documents, tasks, _actions(factory, "document.uploaded")

    before = counts()
    unknown = api.post(f"/api/clients/{UNKNOWN}/documents", headers=client, files=FILES)
    for target in (OTHER, FOREIGN):
        r = api.post(f"/api/clients/{target}/documents", headers=client, files=FILES)
        assert r.status_code == 404 and _answer(r) == _answer(unknown)
    # Not multipart at all: still 404 (not 422), so the client check ran before the body was read.
    raw = api.post(f"/api/clients/{OTHER}/documents", headers=client, content=b"not multipart")
    assert raw.status_code == 404
    assert counts() == before
    assert api.post(f"/api/clients/{OWN}/documents", headers=client, files=FILES).status_code == 201


def test_a_client_user_without_a_client_reaches_nothing(
    api: TestClient, factory: sessionmaker[Session], scoped: dict[str, Any]
) -> None:
    with factory.begin() as s:
        s.add(User(id="legacy", tenant_id="firm-a", name="old", role="client", client_id=None))
    legacy = _auth(factory, "legacy")
    for cid in (OWN, OTHER):
        assert api.get(f"/api/clients/{cid}/documents", headers=legacy).status_code == 404
        assert api.post(f"/api/clients/{cid}/documents", headers=legacy, files=FILES).status_code == 404
    assert api.get(f"/api/tasks/{scoped['docs'][OWN]['task_id']}", headers=legacy).status_code == 404


def test_client_users_still_cannot_queue_tasks_or_write_profiles(
    api: TestClient, scoped: dict[str, Any]
) -> None:
    client = scoped["client"]
    body = {"task_type": "calendar.build_requested", "payload": {"client_id": OWN, "as_of": "2026-11-30"}}
    assert api.post("/api/tasks", headers=client, json=body).status_code == 403
    profile = {"profile": {"gst_registered": True}}
    assert api.put(f"/api/clients/{OWN}/profile", headers=client, json=profile).status_code == 403


@pytest.mark.usefixtures("second_client")
def test_the_header_path_is_not_scoped(api: TestClient) -> None:
    header = {"X-Lodgr-Tenant": "firm-a"}
    for cid in (OWN, OTHER):
        assert api.get(f"/api/clients/{cid}/documents", headers=header).status_code == 200
    assert api.get(f"/api/clients/{FOREIGN}/documents", headers=header).status_code == 404
