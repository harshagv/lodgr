"""Users, roles, API tokens, the bootstrap CLI and the pre-M3 compatibility rule (app.identity)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import os
import sqlite3
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from conftest import make_settings
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, sessionmaker
from test_anchors import NOT_BY_LODGR, _unlock, _write

from app import audit, identity
from app.__main__ import main
from app.api import _resolve_caller, create_app
from app.config import Settings
from app.db import Base, init_db, make_engine
from app.masking import mask_text
from app.models import ApiToken, AuditEvent, MembershipHolder, TaskRequester, User
from app.schemas import TokenIssued

DIGEST = {"task_type": "digest.requested", "payload": {"as_of": "2026-12-20"}}
DATABASES = ["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)]


@pytest.fixture
def settings(request: pytest.FixtureRequest, tmp_path: Path) -> Settings:
    """On SQLite, or on the database that a test asks for: ``parametrize("settings", DATABASES, indirect=True)``."""
    if getattr(request, "param", "sqlite") == "sqlite":
        return make_settings(tmp_path)
    url = request.getfixturevalue("pg_url")
    Base.metadata.drop_all(make_engine(url))
    return make_settings(tmp_path, DATABASE_URL=url)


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


# -- a membership is unique in a firm however formatted, also under a race (ISS-0035) -------------


def test_membership_numbers_are_unique_however_formatted(
    api: TestClient, settings: Settings, factory: sessionmaker[Session]
) -> None:
    """CLAUDE.md "Approval policy" (2026-12-04): the same body and number is the same person,
    however formatted; tests/m3_support.py item 1: a (body, number) pair is unique within a firm."""
    partner = boot(settings)  # ICAI 990001
    p = bearer(partner["token"])
    for number in ("99-0001", "990 001", "99/00.01", " 990001 "):
        dup = {
            "name": "Twin (synthetic)",
            "role": "manager",
            "membership_body": "ICAI",
            "membership_number": number,
        }
        assert api.post("/api/users", headers=p, json=dup).status_code == 409, number
    prep = add_user(api, partner["token"], "preparer")
    promote = {"role": "manager", "membership_body": "ICAI", "membership_number": "99 00-01"}
    assert api.patch(f"/api/users/{prep['user_id']}", headers=p, json=promote).status_code == 409
    # Another body is another membership, and another firm may hold the same one.
    cpa = add_user(api, partner["token"], "manager", membership_body="CPA", membership_number="99-0001")
    assert cpa["membership_number"] == "99-0001"  # kept as entered
    boot(settings, "firm-b", "99-0001")
    # The holder may write their own number differently; it stays theirs.
    mine = {"role": "partner", "membership_body": "ICAI", "membership_number": "990-001"}
    assert api.patch(f"/api/users/{partner['user_id']}", headers=p, json=mine).status_code == 200
    with factory() as s:
        firm_a = s.scalars(select(User).where(User.tenant_id == "firm-a")).all()
        assert sorted(u.role for u in firm_a) == ["manager", "partner", "preparer"]
        held = identity.memberships_held(s, "firm-a", [partner["user_id"]])
    assert held == {("ICAI", "990001")}


def test_a_number_without_letter_or_digit_is_compared_as_entered(api: TestClient, settings: Settings) -> None:
    token = boot(settings)["token"]
    first = add_user(api, token, "manager", membership_body="ICAI", membership_number="--")
    second = {"name": "Second (synthetic)", "role": "manager", "membership_body": "ICAI"}
    r = api.post("/api/users", headers=bearer(token), json={**second, "membership_number": "--"})
    assert (r.status_code, f" user {first['user_id']} " in r.json()["detail"]) == (409, True)
    for membership in ({"membership_number": "---"}, {"membership_body": "CPA", "membership_number": "--"}):
        r = api.post("/api/users", headers=bearer(token), json={**second, **membership})
        assert r.status_code == 201, r.text


def test_a_membership_taken_between_check_and_write_is_409_and_writes_nothing(
    api: TestClient, settings: Settings, factory: sessionmaker[Session]
) -> None:
    """What PostgreSQL does when another transaction commits the membership after this one's
    check_membership read: the write is refused by the database and answered 409, never 500."""
    partner = boot(settings)
    p = bearer(partner["token"])
    prep = add_user(api, partner["token"], "preparer")
    real = identity.check_membership

    def stale_first_read(*args: Any, **kwargs: Any) -> None:
        stale_first_read.calls += 1  # type: ignore[attr-defined]
        if stale_first_read.calls > 1:  # type: ignore[attr-defined]
            real(*args, **kwargs)

    for method, url, body in (
        ("post", "/api/users", {"name": "Twin (synthetic)", "role": "manager"}),
        ("patch", f"/api/users/{prep['user_id']}", {"role": "manager"}),
    ):
        for number in ("990001", "99-0001"):
            stale_first_read.calls = 0  # type: ignore[attr-defined]
            with mock.patch.object(identity, "check_membership", stale_first_read):
                json_body = {**body, "membership_body": "ICAI", "membership_number": number}
                r = api.request(method, url, headers=p, json=json_body)
            assert r.status_code == 409, (method, number, r.text)
            assert stale_first_read.calls == 2  # type: ignore[attr-defined]
    with factory() as s:
        assert len(s.scalars(select(User).where(User.tenant_id == "firm-a")).all()) == 2
        assert s.get_one(User, prep["user_id"]).role == "preparer"
        actions = s.scalars(select(AuditEvent.action).order_by(AuditEvent.seq)).all()
    assert actions.count("user.created") == 1 and "user.role_changed" not in actions


def test_init_db_gives_existing_users_their_holder_and_reports_twins_without_merging(
    settings: Settings, factory: sessionmaker[Session], caplog: pytest.LogCaptureFixture
) -> None:
    """A database from before ISS-0035: no membership_holders table, and two users of one firm
    whose numbers differ only in formatting."""
    engine = make_engine(settings.database_url)
    MembershipHolder.__table__.drop(engine)  # type: ignore[attr-defined]
    rows = [
        ("first", "firm-a", "ICAI", "990001"),
        ("twin", "firm-a", "ICAI", "99-0001"),
        ("cpa", "firm-a", "CPA", "99-0001"),
        ("other-firm", "firm-b", "ICAI", "99-0001"),
        ("dashes", "firm-a", "TPB", "--"),
        ("no-membership", "firm-a", None, None),
    ]
    with factory.begin() as s:
        for i, (user_id, tenant, body, number) in enumerate(rows):
            at = datetime(2026, 12, 1, 9, i)
            s.add(
                User(
                    id=user_id,
                    tenant_id=tenant,
                    name="x",
                    role="manager",
                    membership_body=body,
                    membership_number=number,
                    created_at=at,
                )
            )
    caplog.set_level(logging.WARNING, "lodgr.identity")
    init_db(engine)
    init_db(engine)  # again: nothing new, the twin is reported again
    with factory() as s:
        held = {
            (h.user_id, h.tenant_id, h.membership_body, h.membership_key)
            for h in s.scalars(select(MembershipHolder))
        }
        assert held == {
            ("first", "firm-a", "ICAI", "990001"),
            ("cpa", "firm-a", "CPA", "990001"),
            ("other-firm", "firm-b", "ICAI", "990001"),
        }
        twin = s.get_one(User, "twin")
        assert (twin.membership_body, twin.membership_number) == ("ICAI", "99-0001")  # not merged
    reports = [r.getMessage() for r in caplog.records if "user twin" in r.getMessage()]
    assert len(reports) == 2 and "user first" in reports[0]
    assert not any(n in r for r in reports for n in ("990001", "99-0001"))  # ids only, no numbers
    with factory.begin() as s, pytest.raises(identity.MembershipTaken):
        identity.create_user(
            s,
            tenant_id="firm-a",
            name="Third (synthetic)",
            role=identity.Role.MANAGER,
            membership_body=identity.MembershipBody.ICAI,
            membership_number="990 001",
            client_id=None,
            actor="test",
        )
    # The twin keeps their membership until a partner gives them their own; then they hold it.
    with factory.begin() as s:
        twin = s.get_one(User, "twin")
        with pytest.raises(identity.MembershipTaken):
            identity.change_role(
                s,
                twin,
                role=identity.Role.PARTNER,
                membership_body=None,
                membership_number=None,
                actor="test",
            )
    with factory.begin() as s:
        identity.change_role(
            s,
            s.get_one(User, "twin"),
            role=identity.Role.MANAGER,
            membership_body=identity.MembershipBody.ICAI,
            membership_number="990002",
            actor="test",
        )
    with factory() as s:
        assert s.get_one(MembershipHolder, "twin").membership_key == "990002"
        assert identity.backfill_membership_holders(s) == []


# -- nor does the script or the form of its digits and letters make another number (ISS-0130) -------

ZEROS = [ch for ch in map(chr, range(sys.maxunicode + 1)) if unicodedata.decimal(ch, None) == 0]
DEVANAGARI, KANNADA, FULL_WIDTH = "\u0966", "\u0ce6", "\uff10"  # three of them


def in_script(zero: str, number: str) -> str:
    """``number`` in the digits of the script that has this 0; the ten of each stand in a row in Unicode."""
    return "".join(chr(ord(zero) + int(ch)) for ch in number)


@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_a_membership_number_is_the_same_in_every_script(api: TestClient, settings: Settings) -> None:
    partner = boot(settings)  # ICAI 990001
    prep = add_user(api, partner["token"], "preparer")
    numbers = [in_script(zero, "990001") for zero in ZEROS]
    assert len(set(numbers)) >= 68 and {int(number) for number in numbers} == {990001}
    numbers += [  # digits that are of no such ten
        "\u2079\u2079\u2070\u2070\u2070\u00b9",  # superscript
        "\u2468\u2468\u24ea\u24ea\u24ea\u2460",  # in circles
        "\u1371\u1371000\u1369",  # Ethiopic, which has no 0
        "\u4e5d\u4e5d\u3007\u3007\u3007\u4e00",  # Han
    ]
    for number in numbers:
        membership = {"role": "manager", "membership_body": "ICAI", "membership_number": number}
        second = {"name": "Second account (synthetic)", **membership}
        for r in (
            api.post("/api/users", headers=bearer(partner["token"]), json=second),
            api.patch(f"/api/users/{prep['user_id']}", headers=bearer(partner["token"]), json=membership),
        ):
            assert r.status_code == 409, (ascii(number), r.text)
            assert partner["user_id"] in r.json()["detail"]  # a partner sees whose number it is
    # Whoever has a number of their own is taken, in any script, and it is kept as entered.
    for number, zero in enumerate(ZEROS, start=990002):
        own = in_script(zero, str(number))
        user = add_user(api, partner["token"], "manager", membership_body="ICAI", membership_number=own)
        assert user["membership_number"] == own


def test_every_way_to_write_a_letter_or_digit_is_the_same() -> None:
    """All there are: taken apart or in one piece, small or large, full width, raised or plain. And whatever could be
    used as a number still can."""
    for ch in filter(str.isalnum, map(chr, range(sys.maxunicode + 1))):
        key = identity.membership_key("ICAI", ch)
        assert key is not None, ascii(ch)
        forms = {unicodedata.normalize(form, ch) for form in ("NFC", "NFD", "NFKC", "NFKD")}
        for form in (forms | {ch.lower(), ch.upper(), ch.casefold()}) - {ch}:
            # None: a few Arabic letters are an accent on nothing.
            assert identity.membership_key("ICAI", form) in (key, None), ascii(ch)
        digit = unicodedata.digit(ch, None)
        assert digit is None or key == ("ICAI", str(digit)), ascii(ch)


@pytest.mark.parametrize(
    ("number", "key"),
    [
        ("\u2116 990001", "990001"),  # as before: the sign is left out, and does not become the letters NO
        ("\uff26\uff23\uff21-990001", "FCA990001"),  # full width
        ("e\u0301-1", "E1"),  # an accent of its own was left out before
        ("\u00c9 1", "E1"),
        ("stra\u00dfe 7", "STRASSE7"),
        ("\u2167", "VIII"),  # the Roman number as one character
        ("\u0bf0", "\u0bf0"),  # Tamil ten: a number, but not a digit
    ],
)
def test_a_number_is_compared_in_plain_letters_and_digits(number: str, key: str) -> None:
    assert identity.membership_key("ICAI", number) == ("ICAI", key)


@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_a_number_that_is_long_in_plain_letters_is_taken(api: TestClient, settings: Settings) -> None:
    """One character can stand for 15 letters; membership_holders has room for 96."""
    partner = boot(settings)
    for number in ("\ufdfa" * 32, "\ufdfa" * 31 + "1", "\u2167" * 25):
        add_user(api, partner["token"], "manager", membership_body="ICAI", membership_number=number)
    second = {"name": "Second account (synthetic)", "role": "manager", "membership_body": "ICAI"}
    for number in ("\ufdfa" * 32, "\u2167" * 24 + "viii"):
        r = api.post(
            "/api/users", headers=bearer(partner["token"]), json={**second, "membership_number": number}
        )
        assert r.status_code == 409, ascii(number)


def from_before(factory: sessionmaker[Session], entered: dict[str, str]) -> dict[str, str]:
    """Partners of firm-a with these numbers, the oldest first, as they were stored before ISS-0130, when the digits of
    another script were another membership. Returns a token of each."""
    tokens = {}
    with factory.begin() as s:
        for minute, (user_id, number) in enumerate(entered.items()):
            user = User(id=user_id, tenant_id="firm-a", name="x", role="partner")
            user.membership_body, user.membership_number = "ICAI", number
            user.created_at = datetime(2026, 12, 1, 9, minute)
            s.add(user)
            s.flush()
            before = "".join(ch for ch in number.upper() if ch.isalnum())
            s.add(
                MembershipHolder(
                    user_id=user_id, tenant_id="firm-a", membership_body="ICAI", membership_key=before
                )
            )
            tokens[user_id] = identity.issue_token(s, user, label=None, actor="test").token
    return tokens


@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_a_start_puts_the_keys_of_an_earlier_version_right_and_nobody_loses_access(
    settings: Settings, factory: sessionmaker[Session], caplog: pytest.LogCaptureFixture
) -> None:
    """A firm can have two users with one membership, from before ISS-0130."""
    entered = {
        "second": in_script(DEVANAGARI, "990001"),
        "partner": "99-0001",
        "early": in_script(DEVANAGARI, "990002"),
        "late": in_script(FULL_WIDTH, "990002"),
        "alone": in_script(KANNADA, "990003"),
    }
    tokens = from_before(factory, entered)

    def start() -> tuple[TestClient, dict[str, str], list[str]]:
        caplog.clear()
        api = TestClient(create_app(settings))
        with factory() as s:
            stored = {h.user_id: h.membership_key for h in s.scalars(select(MembershipHolder))}
        return api, stored, [r.getMessage() for r in caplog.records if r.name == "lodgr.identity"]

    for _ in range(2):  # it is said at every start
        api, stored, said = start()
        # Who held 990001 as it is compared now keeps it; of two who did not, the older one gets it.
        assert stored == {"partner": "990001", "early": "990002", "alone": "990003"}
        assert len(said) == 2
        assert "user second " in said[0] and "user partner;" in said[0]
        assert "user late " in said[1] and "user early;" in said[1]
        for token in tokens.values():
            users = api.get("/api/users", headers=bearer(token)).json()
            assert {u["user_id"]: (u["role"], u["membership_number"]) for u in users} == {
                user_id: ("partner", number) for user_id, number in entered.items()
            }
    third = {"name": "x", "role": "manager", "membership_body": "ICAI", "membership_number": "990003"}
    r = api.post("/api/users", headers=bearer(tokens["partner"]), json=third)
    assert (r.status_code, "user alone " in r.json()["detail"]) == (409, True)
    # A partner gives one of the two their own number, whichever it is.
    for user_id, number in (("late", "990004"), ("partner", "990005")):
        own = {"role": "partner", "membership_body": "ICAI", "membership_number": number}
        r = api.patch(f"/api/users/{user_id}", headers=bearer(tokens["second"]), json=own)
        assert r.status_code == 200, r.text
    _, stored, said = start()
    assert said == []
    assert stored == {
        "second": "990001",
        "partner": "990005",
        "early": "990002",
        "late": "990004",
        "alone": "990003",
    }


@pytest.mark.parametrize(("changed", "left"), [("holder", "older"), ("older", "holder")])
@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_a_membership_that_two_users_had_belongs_to_the_one_who_is_left(
    settings: Settings, factory: sessionmaker[Session], changed: str, left: str
) -> None:
    """A partner gives one of them their own number, as README says. Nobody gets the old one then, however it is
    written, also if the one who is left has no row before the next start."""
    entered = {
        "partner": "990001",
        "older": in_script(DEVANAGARI, "990015"),
        "holder": "990015",  # has the row
        "third": in_script(FULL_WIDTH, "990015"),
        "other": "990002",
    }
    p = bearer(from_before(factory, entered)["partner"])
    api = TestClient(create_app(settings), raise_server_exceptions=False)

    def give(number: str, user_id: str | None) -> tuple[int, str]:
        user = {"role": "partner", "membership_body": "ICAI", "membership_number": number}
        if user_id is None:
            r = api.post("/api/users", headers=p, json={"name": "New (synthetic)", **user})
        else:
            r = api.patch(f"/api/users/{user_id}", headers=p, json=user)
        return r.status_code, r.json().get("detail", "")

    assert give("99-0015", "holder")[0] == 200  # theirs, also while others have it
    assert give("990017", changed)[0] == 200
    for number in ("990015", "99-0015", entered["older"]):
        for user_id in (None, "other", "third", changed):
            status, detail = give(number, user_id)
            assert (status, f" user {left} " in detail) == (409, True), (ascii(number), user_id, detail)
    assert give(entered[left], left)[0] == 200
    with factory() as s:
        assert {h.user_id: h.membership_key for h in s.scalars(select(MembershipHolder))} == {
            "partner": "990001",
            left: "990015",
            changed: "990017",
            "other": "990002",
        }


# -- a number is as long as it is stored (ISS-0098) -------------------------------------------------


@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_a_membership_number_too_long_in_upper_case_is_refused(api: TestClient, settings: Settings) -> None:
    """It is stored in capital letters, where \u00df is SS and \u0390 three characters. PostgreSQL has room for 32 and
    refuses more; SQLite does not look."""
    partner = boot(settings)
    p = bearer(partner["token"])
    prep = add_user(api, partner["token"], "preparer")

    def give(number: str, method: str) -> Any:
        user = {"role": "manager", "membership_body": "ICAI", "membership_number": number}
        if method == "POST":
            return api.post("/api/users", headers=p, json={"name": "Manager (synthetic)", **user})
        return api.patch(f"/api/users/{prep['user_id']}", headers=p, json=user)

    before = api.get("/api/users", headers=p).json()
    for number in ("\u00df" * 17, "\u00df" * 16 + "1", "\u0390" * 11):
        for method in ("POST", "PATCH"):
            r = give(number, method)
            assert (r.status_code, r.json()) == (422, give("1" * 33, method).json()), ascii(number)
        code, out, err = cli(settings, boot_argv("firm-b", number))
        assert (code, out) == (1, "") and err.startswith("bootstrap-partner refused: ")
    assert api.get("/api/users", headers=p).json() == before
    for number, method, status in (("\u00df" * 16, "PATCH", 200), ("\u0390" * 10 + "12", "POST", 201)):
        r = give(number, method)
        assert (r.status_code, len(r.json()["membership_number"])) == (status, 32)


# -- a firm keeps a partner, and the command line makes only its first one (ISS-0036) ---------------

KEEP_ONE = "make somebody else a partner first"


def stored(factory: sessionmaker[Session]) -> list[Any]:
    """Every user, who holds which membership, every token and every event."""
    with factory() as s:
        return [
            sorted(
                (u.id, u.role, str(u.membership_body), str(u.membership_number), str(u.client_id))
                for u in s.scalars(select(User))
            ),
            sorted((h.user_id, h.membership_key) for h in s.scalars(select(MembershipHolder))),
            sorted((t.id, t.revoked_at is None) for t in s.scalars(select(ApiToken))),
            [(e.action, e.subject, e.data) for e in s.scalars(select(AuditEvent).order_by(AuditEvent.seq))],
        ]


@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_the_last_partner_cannot_be_demoted(
    api: TestClient, settings: Settings, factory: sessionmaker[Session]
) -> None:
    """To no role, whatever else the request says. A manager is no partner, and one of another firm does not count."""
    partner = boot(settings)
    boot(settings, "firm-b")
    add_user(api, partner["token"], "manager", membership_body="ICAI", membership_number="990002")
    p, url = bearer(partner["token"]), f"/api/users/{partner['user_id']}"
    own = {"membership_body": "ICAI", "membership_number": "990003"}
    before = stored(factory)
    for role in ("manager", "preparer", "article", "client", "viewer"):
        for more in ({}, own, {"client_id": "a-client"}):
            r = api.patch(url, headers=p, json={"role": role, **more})
            assert (r.status_code, KEEP_ONE in str(r.json()["detail"])) == (409, True), (role, more, r.text)
    assert stored(factory) == before
    r = api.patch(url, headers=p, json={"role": "partner", **own})  # they stay one
    assert (r.status_code, r.json()["membership_number"]) == (200, "990003")


@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_a_partner_can_be_demoted_once_somebody_else_is_one(api: TestClient, settings: Settings) -> None:
    """Somebody who was added or who was promoted. Who is left then is the last one."""
    first = boot(settings)
    prep = add_user(api, first["token"], "preparer")["user_id"]

    def change(by: str, user_id: str, role: str, **membership: str) -> int:
        r = api.patch(f"/api/users/{user_id}", headers=bearer(by), json={"role": role, **membership})
        assert r.status_code != 409 or KEEP_ONE in r.json()["detail"], r.text
        return r.status_code

    assert change(first["token"], first["user_id"], "manager") == 409
    new = add_user(api, first["token"], "partner", membership_body="ICAI", membership_number="990002")
    second = new["user_id"], token_for(api, first["token"], new["user_id"])["token"]
    assert change(first["token"], first["user_id"], "manager") == 200
    assert change(second[1], second[0], "manager") == 409
    assert change(second[1], prep, "partner", membership_body="ICAI", membership_number="990003") == 200
    # In two steps: the other one first, then themselves.
    assert change(second[1], prep, "preparer") == 200
    assert change(second[1], second[0], "preparer") == 409


@pytest.mark.parametrize(
    "steps",
    [
        [
            ("holder", "manager", None, KEEP_ONE),
            ("twin", "partner", None, " user holder "),
            ("twin", "partner", "990002", ""),
            ("holder", "manager", None, ""),
        ],
        [
            ("twin", "manager", None, KEEP_ONE),
            ("holder", "partner", None, ""),
            ("twin", "manager", None, " user holder "),
            ("twin", "manager", "990002", ""),
        ],
    ],
    ids=["the last partner holds it", "the other one holds it"],
)
@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_what_the_refusals_say_can_be_done_when_two_users_have_one_membership(
    settings: Settings, factory: sessionmaker[Session], steps: list[tuple[str, str, str | None, str]]
) -> None:
    """From before ISS-0130: who does not hold the number is changed only together with a number of their own. So the
    last of them who is a partner can still make the other one a partner, and then step down."""
    tokens = from_before(factory, {"twin": in_script(DEVANAGARI, "990001"), "holder": "990001"})
    last = steps[0][0]
    with factory.begin() as s:
        s.get_one(User, "twin" if last == "holder" else "holder").role = "manager"
    api = TestClient(create_app(settings), raise_server_exceptions=False)
    for user_id, role, number, refusal in steps:
        body = {"role": role} | ({"membership_body": "ICAI", "membership_number": number} if number else {})
        r = api.patch(f"/api/users/{user_id}", headers=bearer(tokens[last]), json=body)
        assert r.status_code == (409 if refusal else 200), r.text
        assert refusal in r.json().get("detail", "")
    assert api.get("/api/me", headers=bearer(tokens[last])).json()["role"] == "manager"


@pytest.mark.parametrize("way", ["command line", "added", "promoted", "an earlier version"])
@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_a_firm_that_had_a_partner_gets_none_from_the_command_line(
    settings: Settings, factory: sessionmaker[Session], way: str
) -> None:
    """However that one became a partner: of each only one event says so. Until ISS-0036 a firm could lose its last
    partner, so the role is taken away here without another word."""
    partner: dict[str, Any] = {"role": identity.Role.PARTNER, "membership_body": identity.MembershipBody.ICAI}
    nobody: dict[str, Any] = {"membership_body": None, "membership_number": None}
    if way == "command line":
        boot(settings)
    with factory.begin() as s:
        if way == "added":
            new = {"tenant_id": "firm-a", "name": "x", "client_id": None, "actor": "test"}
            identity.create_user(s, **partner, **new, membership_number="990001")
        elif way == "promoted":
            new = {"tenant_id": "firm-a", "name": "x", "client_id": None, "actor": "test"}
            user = identity.create_user(s, role=identity.Role.ARTICLE, **nobody, **new)
            identity.change_role(s, user, **partner, membership_number="990001", actor="test")
    if way == "an earlier version":  # stored without an event; one of the two was demoted there
        from_before(factory, {"first": "990001", "second": "990002"})
        with factory.begin() as s:
            first = s.get_one(User, "first")
            identity.change_role(s, first, role=identity.Role.VIEWER, **nobody, actor="test")
    with factory.begin() as s:
        for user in s.scalars(select(User).where(User.role == "partner")):
            user.role = "manager"
    before = stored(factory)
    code, out, err = cli(settings, boot_argv("firm-a", "990005"))
    assert (code, out) == (1, ""), err
    assert "bootstrap-partner refused: firm 'firm-a' had a partner" in err
    assert stored(factory) == before


@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_a_firm_that_never_had_a_partner_gets_its_first_from_the_command_line(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    """Also when it has other users whose roles changed, and another firm had a partner."""
    boot(settings, "firm-b")
    new: dict[str, Any] = {"tenant_id": "firm-a", "name": "partner", "client_id": None, "actor": "test"}
    nobody: dict[str, Any] = {"membership_body": None, "membership_number": None}
    with factory.begin() as s:
        user = identity.create_user(s, role=identity.Role.PREPARER, **nobody, **new)
        identity.change_role(s, user, role=identity.Role.VIEWER, **nobody, actor="partner")
        for one in s.scalars(select(User).where(User.tenant_id == "firm-b")):
            one.role = "manager"
    assert boot(settings)["tenant_id"] == "firm-a"


UNSURE = (
    "bootstrap-partner refused: the audit log of firm 'firm-a' has an entry that cannot be read, so nobody can say"
    " whether the firm had a partner before; see GET /api/audit/verify\n"
)


def _no_partner_left(settings: Settings, factory: sessionmaker[Session], tenant: str) -> int:
    """The firm had one, as it could be before ISS-0036. The number of the only entry that says so."""
    partner = boot(settings, tenant)["user_id"]
    with factory.begin() as s:
        s.get_one(User, partner).role = "manager"
        return s.scalars(select(AuditEvent.seq).where(AuditEvent.subject == partner)).one()


def _somebody_writes(factory: sessionmaker[Session], changes: dict[int, str]) -> None:
    """Somebody with access to the database, into these entries. Each start of Lodgr puts the guard of the log back."""
    with factory.begin() as s:
        _unlock(s)
        for seq, data in changes.items():
            _write(s, seq, data)


def _refusal(settings: Settings, factory: sessionmaker[Session]) -> str:
    """What the command says instead of making a partner for firm-a. Nor does it make anything else."""

    def rows() -> list[int | None]:
        with factory() as s:
            return [s.scalar(select(func.count()).select_from(kind)) for kind in (User, ApiToken, AuditEvent)]

    before = rows()
    code, out, err = cli(settings, boot_argv("firm-a", "990005"))
    assert (code, out, rows()) == (1, "", before), err
    return err


@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_a_firm_whose_log_cannot_be_read_is_refused_and_told_why(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    """ISS-0163: the one entry that says the firm had a partner is now one that Lodgr cannot have written. If there is
    another that says so, that is the better reason, whichever is older."""
    seq = _no_partner_left(settings, factory, "firm-a")
    for data in (*NOT_BY_LODGR.values(), r'{"role": "\ud800"}', "[]", "null", '"partner"'):
        _somebody_writes(factory, {seq: data})
        assert _refusal(settings, factory) == UNSURE, data[:80]
    with factory.begin() as s:
        roles = {"from": "partner", "to": "manager"}
        audit.append(s, tenant_id="firm-a", actor="u", action="user.role_changed", subject="u", data=roles)
    assert "firm 'firm-a' had a partner before" in _refusal(settings, factory)


@pytest.mark.parametrize("settings", DATABASES, indirect=True)
def test_only_the_firms_own_entries_have_to_be_readable(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    """All of them: whoever changed one can have changed what kind of entry it is as well. Nothing is said of another
    firm's."""
    others = _no_partner_left(settings, factory, "firm-b")
    with factory.begin() as s:
        own = audit.append(s, tenant_id="firm-a", actor="u", action="document.uploaded", subject="d").seq
    _somebody_writes(factory, dict.fromkeys((others, own), NOT_BY_LODGR["half of a character"]))
    assert _refusal(settings, factory) == UNSURE
    _somebody_writes(factory, {own: "{}"})
    assert boot(settings)["tenant_id"] == "firm-a"


def test_no_column_of_an_entry_may_be_unreadable(settings: Settings, factory: sessionmaker[Session]) -> None:
    """SQLite keeps anything in any column, also in the one that says what kind of entry it is."""
    seq = _no_partner_left(settings, factory, "firm-a")
    entry = select(AuditEvent.__table__).where(AuditEvent.seq == seq)
    with factory() as s:
        written = dict(s.execute(entry).mappings().one())
    for column in written.keys() - {"seq", "tenant_id"}:
        for value in (f"CAST({column} AS BLOB)", "CAST(X'ff' AS TEXT)"):
            change = f"UPDATE audit_events SET {column} = {value} WHERE seq = {seq}"  # noqa: S608
            with factory.begin() as s:
                _unlock(s)
                s.execute(update(AuditEvent).where(AuditEvent.seq == seq).values(written))
                s.execute(text(change))
            assert _refusal(settings, factory) == UNSURE, change
