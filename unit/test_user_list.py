"""What ``GET /api/users`` shows to whom (ISS-0033): partners and managers every user's whole record, any
other staff role ``user_id``, ``name`` and ``role`` only (app.identity.USER_RECORD_ROLES)."""

from __future__ import annotations

import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session, sessionmaker

from app import api as app_api
from app import identity
from app.identity import MembershipBody, Role
from app.models import User

SHORT = {"user_id", "name", "role"}
WHOLE = {*SHORT, "tenant_id", "membership_body", "membership_number", "client_id"}


def _user(
    factory: sessionmaker[Session], role: Role, number: str | None = None, *, firm: str = "firm-a"
) -> tuple[str, dict[str, str]]:
    """A new user of the firm: their id, and the header with a token of theirs."""
    with factory.begin() as s:
        user = identity.create_user(
            s,
            tenant_id=firm,
            name=f"{role} of {firm} (synthetic)",
            role=role,
            membership_body=MembershipBody.ICAI if number else None,
            membership_number=number,
            client_id="a-client" if role is Role.CLIENT else None,
            actor="test",
        )
        token = identity.issue_token(s, user, label=None, actor="test").token
        return user.id, {"Authorization": f"Bearer {token}"}


def _list(api: TestClient, auth: dict[str, str]) -> list[dict[str, Any]]:
    r = api.get("/api/users", headers=auth)
    assert r.status_code == 200, r.text
    users: list[dict[str, Any]] = r.json()
    return users


def _identity_with_a_new_role(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """app.identity as it would be with one more role, so that its sets of roles are made with it."""
    source, last = Path(str(identity.__file__)).read_text(encoding="utf-8"), '    VIEWER = "viewer"'
    assert source.count(last) == 1
    file = tmp_path / "identity_with_a_new_role.py"
    file.write_text(source.replace(last, f'    AUDITOR = "auditor"\n{last}'), encoding="utf-8")
    spec = spec_from_file_location(file.stem, file)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, file.stem, module)  # its dataclasses look themselves up there
    spec.loader.exec_module(module)
    return module


def test_a_role_added_later_gets_the_short_view(
    api: TestClient, factory: sessionmaker[Session], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail closed: nobody has decided that the new role sees memberships, so it does not."""
    later = _identity_with_a_new_role(tmp_path, monkeypatch)
    assert "auditor" in later.STAFF_ROLES
    monkeypatch.setattr(app_api, "STAFF_ROLES", later.STAFF_ROLES)
    monkeypatch.setattr(app_api, "USER_RECORD_ROLES", later.USER_RECORD_ROLES)
    _, partner = _user(factory, Role.PARTNER, "990001")
    auditor_id, auditor = _user(factory, Role.VIEWER)
    with factory.begin() as s:
        s.get_one(User, auditor_id).role = "auditor"
    assert [(u["role"], set(u)) for u in _list(api, auditor)] == [("partner", SHORT), ("auditor", SHORT)]
    assert [set(u) for u in _list(api, partner)] == [WHOLE, WHOLE]


def test_a_partner_made_a_viewer_sees_the_short_list_of_their_own_firm_only(
    api: TestClient, factory: sessionmaker[Session]
) -> None:
    """With the token they had as a partner. The membership stays on their record, not in the list."""
    first, partner = _user(factory, Role.PARTNER, "990001")
    demoted, auth = _user(factory, Role.PARTNER, "990002")
    client, _ = _user(factory, Role.CLIENT)
    _user(factory, Role.PARTNER, "990003", firm="firm-b")
    foreign, foreign_viewer = _user(factory, Role.VIEWER, firm="firm-b")
    assert [set(u) for u in _list(api, auth)] == [WHOLE] * 3
    r = api.patch(f"/api/users/{demoted}", headers=partner, json={"role": "viewer"})
    assert r.status_code == 200 and r.json()["membership_number"] == "990002"
    assert _list(api, auth) == [
        {"user_id": first, "name": "partner of firm-a (synthetic)", "role": "partner"},
        {"user_id": demoted, "name": "partner of firm-a (synthetic)", "role": "viewer"},
        {"user_id": client, "name": "client of firm-a (synthetic)", "role": "client"},
    ]
    of_firm_b = _list(api, foreign_viewer)
    assert [u["role"] for u in of_firm_b] == ["partner", "viewer"] and of_firm_b[1]["user_id"] == foreign


def test_the_short_list_reads_nothing_else_of_a_user(api: TestClient, factory: sessionmaker[Session]) -> None:
    """The other values are not read and then dropped: the query for the list does not ask for them."""
    _user(factory, Role.PARTNER, "990001")
    _, viewer = _user(factory, Role.VIEWER)
    engine: Engine = api.app.state.factory.kw["bind"]  # type: ignore[attr-defined]
    asked: list[str] = []

    def note(_c: Any, _cursor: Any, statement: str, *_: Any) -> None:
        asked.append(statement)

    event.listen(engine, "before_cursor_execute", note)
    try:
        assert len(_list(api, viewer)) == 2
    finally:
        event.remove(engine, "before_cursor_execute", note)
    # The caller's own row is read with their token (api_tokens); every other read of users is the list's.
    lists = [q for q in asked if "FROM users" in q]
    assert len(lists) == 1
    columns = lists[0].split("FROM users")[0]
    assert [c.split(".")[1].split()[0] for c in columns.split(",")] == ["id", "name", "role"]


def test_the_api_description_says_both_forms_of_the_list(api: TestClient) -> None:
    spec = api.get("/api/openapi.json").json()

    def answer(path: str) -> dict[str, Any]:
        schema: dict[str, Any] = spec["paths"][path]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        return schema

    forms = [form["items"]["$ref"].rsplit("/", 1)[1] for form in answer("/api/users")["anyOf"]]
    schemas = [spec["components"]["schemas"][name] for name in forms]
    assert [(set(s["properties"]), set(s["required"])) for s in schemas] == [(WHOLE, WHOLE), (SHORT, SHORT)]
    assert answer("/api/me") == {"$ref": "#/components/schemas/UserView"}
