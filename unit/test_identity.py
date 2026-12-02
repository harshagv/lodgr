"""Users, roles, API tokens, the bootstrap CLI and the pre-M3 compatibility rule (app.identity)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import os
import sqlite3
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from conftest import make_settings
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import identity
from app.__main__ import main
from app.api import _resolve_caller
from app.config import Settings
from app.masking import mask_text
from app.models import ApiToken, AuditEvent, TaskRequester, User
from app.schemas import TokenIssued

DIGEST = {"task_type": "digest.requested", "payload": {"as_of": "2026-12-20"}}


def cli(settings: Settings, argv: list[str]) -> tuple[int, str, str]:
    env = {
        "LODGR_MODE": settings.mode.value,
        "DATABASE_URL": settings.database_url,
        "LODGR_PACKS_DIR": str(settings.packs_dir),
        "LODGR_DOCUMENTS_DIR": str(settings.documents_dir),
    }
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def boot_argv(tenant: str, number: str = "990001", body: str = "ICAI") -> list[str]:
    return [
        "bootstrap-partner",
        "--tenant",
        tenant,
        "--name",
        "Partner (synthetic)",
        "--membership-body",
        body,
        "--membership-number",
        number,
    ]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def boot(settings: Settings, tenant: str = "firm-a", number: str = "990001") -> dict[str, str]:
    code, out, err = cli(settings, boot_argv(tenant, number))
    assert code == 0, err
    body: dict[str, str] = json.loads(out)
    return body


def add_user(api: TestClient, partner: str, role: str, **extra: Any) -> dict[str, Any]:
    r = api.post(
        "/api/users", headers=bearer(partner), json={"name": f"{role} (synthetic)", "role": role, **extra}
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def token_for(api: TestClient, by: str, user_id: str) -> dict[str, Any]:
    r = api.post(f"/api/users/{user_id}/tokens", headers=bearer(by), json={"label": "unit"})
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


# -- tokens and hashing ---------------------------------------------------------------------------


def test_new_token_is_256_bits_with_the_prefix_and_hashes_to_unkeyed_sha256() -> None:
    a, b = identity.new_token(), identity.new_token()
    assert a != b and a.startswith("lodgr_") and len(a) == len("lodgr_") + 43
    assert identity.hash_token(a) == hashlib.sha256(a.encode()).hexdigest()


def test_authenticate_rejects_malformed_unknown_and_revoked(factory: sessionmaker[Session]) -> None:
    with factory.begin() as s:
        user = identity.create_user(
            s,
            tenant_id="firm-a",
            name="P",
            role=identity.Role.PARTNER,
            membership_body=identity.MembershipBody.ICAI,
            membership_number="1",
            client_id=None,
            actor="test",
        )
        issued = identity.issue_token(s, user, label=None, actor="test")
    with factory() as s:
        found = identity.authenticate(s, issued.token)
        assert found is not None and found.id == issued.user_id
        for bad in ("", issued.token[:-1], issued.token + "x", "x" + issued.token[1:], identity.new_token()):
            assert identity.authenticate(s, bad) is None
    with factory.begin() as s:
        identity.revoke_token(s, s.get_one(ApiToken, issued.token_id), actor="test")
    with factory() as s:
        assert identity.authenticate(s, issued.token) is None
    assert issued.token not in repr(issued)


def test_mask_text_masks_tokens_as_defence_in_depth() -> None:
    token = identity.new_token()
    assert token not in mask_text(f"Authorization: Bearer {token}")
    assert mask_text("lodgr_export.csv") == "lodgr_export.csv"


# -- bootstrap CLI --------------------------------------------------------------------------------


def test_bootstrap_prints_one_json_line_and_audits_without_the_token(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    body = boot(settings)
    assert set(body) == {"tenant_id", "user_id", "token_id", "token"} and body["tenant_id"] == "firm-a"
    with factory() as s:
        user = s.get_one(User, body["user_id"])
        assert (user.role, user.membership_body, user.membership_number) == ("partner", "ICAI", "990001")
        events = list(s.scalars(select(AuditEvent).order_by(AuditEvent.seq)))
    assert [e.action for e in events] == ["user.bootstrapped", "token.issued"]
    assert body["token"] not in json.dumps([e.data for e in events])


def test_bootstrap_for_an_unknown_firm_is_refused_by_the_command(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    code, out, err = cli(settings, boot_argv("firm-does-not-exist"))
    assert code == 1 and out == "" and "unknown firm" in err
    with factory() as s:
        assert s.scalars(select(User)).all() == []


def test_bootstrap_is_refused_once_the_firm_has_a_partner(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    boot(settings)
    code, out, err = cli(settings, boot_argv("firm-a", "990002"))
    assert code == 1 and out == "" and "already has a partner" in err
    boot(settings, "firm-b", "990001")  # another firm may reuse the number
    with factory() as s:
        assert len(s.scalars(select(User)).all()) == 2
        assert len(s.scalars(select(ApiToken)).all()) == 2


def test_bootstrap_refuses_a_membership_already_held_in_the_firm(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    with factory.begin() as s:
        identity.create_user(
            s,
            tenant_id="firm-a",
            name="Preparer who is a CA",
            role=identity.Role.PREPARER,
            membership_body=identity.MembershipBody.ICAI,
            membership_number="990001",
            client_id=None,
            actor="test",
        )
    code, out, _ = cli(settings, boot_argv("firm-a", " 990001 "))
    assert code == 1 and out == ""


def test_bootstrap_validates_its_arguments(settings: Settings) -> None:
    code, out, _ = cli(settings, boot_argv("firm-a", "x" * 33))
    assert code == 1 and out == ""
    with pytest.raises(SystemExit):
        cli(settings, boot_argv("firm-a", body="ACCA"))


# -- the compatibility rule -----------------------------------------------------------------------


def test_header_path_only_without_authorization(api: TestClient, settings: Settings) -> None:
    token = boot(settings)["token"]
    a = {"X-Lodgr-Tenant": "firm-a"}
    assert api.post("/api/tasks", headers=a, json=DIGEST).status_code == 202
    for auth in ("Bearer", "Bearer lodgr_nope", f"Basic {token}", f"Bearer {token}x", ""):
        r = api.post("/api/tasks", headers={**a, "Authorization": auth}, json=DIGEST)
        assert r.status_code == 401, auth
        assert r.headers["WWW-Authenticate"] == "Bearer"
    assert (
        api.post("/api/tasks", headers={"Authorization": f"bearer {token}"}, json=DIGEST).status_code == 202
    )


@pytest.mark.parametrize("path", ["/api/me", "/api/users"])
def test_m3_endpoints_never_take_the_header(api: TestClient, path: str) -> None:
    assert api.get(path, headers={"X-Lodgr-Tenant": "firm-a"}).status_code == 401
    assert api.post("/api/users", headers={"X-Lodgr-Tenant": "firm-a"}, json={}).status_code == 401


@pytest.mark.parametrize("mode", ["demo", "test", "production"])
def test_header_fallback_by_mode(tmp_path: Path, factory: sessionmaker[Session], mode: str) -> None:
    settings = make_settings(tmp_path, LODGR_MODE=mode)
    with factory() as s:
        if mode == "production":
            with pytest.raises(HTTPException) as exc:
                _resolve_caller(s, settings, None, "firm-a")
            assert exc.value.status_code == 401
        else:
            caller = _resolve_caller(s, settings, None, "firm-a")
            assert (caller.tenant_id, caller.user) == ("firm-a", None)
        with pytest.raises(HTTPException) as exc:
            _resolve_caller(s, settings, "Bearer lodgr_bad", "firm-a")
        assert exc.value.status_code == 401


# -- roles and permissions ------------------------------------------------------------------------


def test_roles_on_users_tasks_profiles_and_uploads(api: TestClient, settings: Settings) -> None:
    partner = boot(settings)["token"]
    viewer = add_user(api, partner, "viewer")
    viewer_token = token_for(api, partner, viewer["user_id"])["token"]
    client = add_user(api, partner, "client", client_id="a-client")
    client_token = token_for(api, partner, client["user_id"])["token"]
    v, c = bearer(viewer_token), bearer(client_token)
    assert api.post("/api/users", headers=v, json={"name": "x", "role": "article"}).status_code == 403
    assert api.patch(f"/api/users/{client['user_id']}", headers=v, json={"role": "viewer"}).status_code == 403
    assert api.post("/api/tasks", headers=v, json=DIGEST).status_code == 403
    assert api.post("/api/tasks", headers=c, json=DIGEST).status_code == 403
    profile = {"profile": {"gst_registered": True}}
    assert api.put("/api/clients/a-client/profile", headers=v, json=profile).status_code == 403
    files = {"file": ("note.txt", b"hello", "text/plain")}
    assert api.post("/api/clients/a-client/documents", headers=v, files=files).status_code == 403
    assert api.post("/api/clients/a-client/documents", headers=c, files=files).status_code == 201
    assert api.get("/api/clients/a-client/documents", headers=v).status_code == 200
    # Any user may issue their own token, not someone else's; a partner may for anyone.
    assert api.post(f"/api/users/{viewer['user_id']}/tokens", headers=v, json={}).status_code == 201
    assert api.post(f"/api/users/{client['user_id']}/tokens", headers=v, json={}).status_code == 403
    assert api.get(f"/api/users/{client['user_id']}/tokens", headers=v).status_code == 403
    client_token_id = token_for(api, partner, client["user_id"])["token_id"]
    assert api.delete(f"/api/tokens/{client_token_id}", headers=v).status_code == 403
    assert api.delete(f"/api/tokens/{client_token_id}", headers=c).status_code == 204
    assert api.delete(f"/api/tokens/{client_token_id}", headers=c).status_code == 204  # idempotent


def test_membership_rules_on_create_and_promotion(api: TestClient, settings: Settings) -> None:
    partner = boot(settings)["token"]
    p = bearer(partner)
    assert api.post("/api/users", headers=p, json={"name": "M", "role": "manager"}).status_code == 422
    half = {"name": "M", "role": "preparer", "membership_body": "ICAI"}
    assert api.post("/api/users", headers=p, json=half).status_code == 422
    dup = {"name": "M", "role": "manager", "membership_body": "ICAI", "membership_number": " 990001 "}
    assert api.post("/api/users", headers=p, json=dup).status_code == 409
    prep = add_user(api, partner, "preparer")
    url = f"/api/users/{prep['user_id']}"
    assert api.patch(url, headers=p, json={"role": "manager"}).status_code == 422
    taken = {"role": "manager", "membership_body": "ICAI", "membership_number": "990001"}
    assert api.patch(url, headers=p, json=taken).status_code == 409
    ok = api.patch(
        url, headers=p, json={"role": "manager", "membership_body": "CPA", "membership_number": "7"}
    )
    assert ok.status_code == 200 and ok.json()["role"] == "manager"
    # Membership details are kept on a later role change unless replaced.
    again = api.patch(url, headers=p, json={"role": "partner"}).json()
    assert (again["role"], again["membership_body"], again["membership_number"]) == ("partner", "CPA", "7")
    unknown_client = {"name": "C", "role": "client", "client_id": "b-client"}
    assert api.post("/api/users", headers=p, json=unknown_client).status_code == 404


def test_role_change_takes_effect_on_the_next_request(api: TestClient, settings: Settings) -> None:
    partner = boot(settings)["token"]
    prep = add_user(api, partner, "preparer")
    prep_auth = bearer(token_for(api, partner, prep["user_id"])["token"])
    assert api.post("/api/tasks", headers=prep_auth, json=DIGEST).status_code == 202
    api.patch(f"/api/users/{prep['user_id']}", headers=bearer(partner), json={"role": "viewer"})
    assert api.post("/api/tasks", headers=prep_auth, json=DIGEST).status_code == 403


# -- tenancy --------------------------------------------------------------------------------------


def test_another_firms_users_and_tokens_are_404(api: TestClient, settings: Settings) -> None:
    a = boot(settings, "firm-a")
    b = bearer(boot(settings, "firm-b")["token"])
    a_token_id = a["token_id"]
    assert [u["user_id"] for u in api.get("/api/users", headers=b).json()] != [a["user_id"]]
    assert all(u["tenant_id"] == "firm-b" for u in api.get("/api/users", headers=b).json())
    assert api.patch(f"/api/users/{a['user_id']}", headers=b, json={"role": "viewer"}).status_code == 404
    assert api.post(f"/api/users/{a['user_id']}/tokens", headers=b, json={}).status_code == 404
    assert api.get(f"/api/users/{a['user_id']}/tokens", headers=b).status_code == 404
    assert api.delete(f"/api/tokens/{a_token_id}", headers=b).status_code == 404
    assert api.get("/api/me", headers=bearer(a["token"])).json()["tenant_id"] == "firm-a"
    # The firm comes from the token: firm B's token with firm A's header queues for firm B.
    r = api.post("/api/tasks", headers={**b, "X-Lodgr-Tenant": "firm-a"}, json=DIGEST)
    assert r.status_code == 202 and r.json()["tenant_id"] == "firm-b"
    task_id = api.post("/api/tasks", headers=bearer(a["token"]), json=DIGEST).json()["id"]
    assert api.get(f"/api/tasks/{task_id}", headers=b).status_code == 404


# -- the requesting user is recorded on the task --------------------------------------------------


def test_task_records_its_requester_from_the_token_only(
    api: TestClient, settings: Settings, factory: sessionmaker[Session]
) -> None:
    partner = boot(settings)
    by_token = api.post("/api/tasks", headers=bearer(partner["token"]), json=DIGEST).json()["id"]
    by_header = api.post("/api/tasks", headers={"X-Lodgr-Tenant": "firm-a"}, json=DIGEST).json()["id"]
    with factory() as s:
        row = s.get_one(TaskRequester, by_token)
        assert (row.user_id, row.tenant_id) == (partner["user_id"], "firm-a")
        assert s.get(TaskRequester, by_header) is None
        enqueued = select(AuditEvent.subject, AuditEvent.actor).where(AuditEvent.action == "task.enqueued")
        actors = {subject: actor for subject, actor in s.execute(enqueued)}
    assert actors == {by_token: partner["user_id"], by_header: "api"}


# -- the token never appears after creation -------------------------------------------------------


def test_token_appears_only_in_its_creation_response(
    api: TestClient, settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    partner = boot(settings)
    p = bearer(partner["token"])
    issued = token_for(api, partner["token"], partner["user_id"])
    tokens = [partner["token"], issued["token"]]
    seen = [
        api.get("/api/me", headers=p).text,
        api.get("/api/users", headers=p).text,
        api.get(f"/api/users/{partner['user_id']}/tokens", headers=p).text,
        api.post("/api/tasks", headers=p, json=DIGEST).text,
    ]
    listing = api.get(f"/api/users/{partner['user_id']}/tokens", headers=p).json()
    assert {tuple(sorted(t)) for t in listing} == {
        ("created_at", "label", "revoked_at", "token_id", "user_id")
    }
    api.delete(f"/api/tokens/{issued['token_id']}", headers=p)
    seen.append(api.get("/api/me", headers=bearer(issued["token"])).text)
    db_path = Path(settings.database_url.removeprefix("sqlite:///"))
    db = b"".join(f.read_bytes() for f in db_path.parent.glob(db_path.name + "*"))
    with sqlite3.connect(db_path) as conn:
        audit = json.dumps(conn.execute("SELECT actor, action, subject, data FROM audit_events").fetchall())
        tasks = json.dumps(conn.execute("SELECT payload, result FROM tasks").fetchall())
    hashes = [identity.hash_token(t) for t in tokens]
    for t in tokens:
        assert t.encode() not in db
        assert t not in caplog.text and t not in audit and t not in tasks
        assert all(t not in text for text in seen)
    for h in hashes:  # the stored hash is never shown either
        assert all(h not in text for text in seen) and h not in audit
    shown = TokenIssued.model_validate(issued)
    assert issued["token"] not in repr(shown)
