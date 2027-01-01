"""The audit event of a refused approval or export (ISS-0042), where the acceptance cases
(tests/scenarios/test_refused_sign_offs.py) cannot look: what happens when it cannot be written, what the id it
names may be, that its reason is masked, and that it needs no second connection while the refused transaction has
one. And that neither the answer nor the event says whether there is such a return, when it is refused for the role
(ISS-0131). Several refusals at once on PostgreSQL are in test_refusal_events_postgres.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select, text
from sqlalchemy.orm import Session, sessionmaker
from test_returns_workflow import (  # noqa: F401 - ``flow`` and ``form`` are fixtures
    Flow,
    _auth,
    _user,
    flow,
    form,
)

from app import audit, identity
from app.api import create_app
from app.identity import Role
from app.models import AuditEvent, Client, Return, User
from app.returns import workflow

VERSION = "0" * 64
PAN = "ZZZPK1234Q"  # synthetic
BODIES: dict[str, dict[str, Any]] = {
    "approve": {"version": VERSION, "acknowledged_flags": []},
    "exports": {"version": VERSION, "dry_run_id": "0" * 32, "format": "json"},
}
ACTIONS = {"approve": "return.approval_refused", "exports": "return.export_refused"}
REFUSED = tuple(ACTIONS.values())
STEPS = tuple(ACTIONS)


def _events(factory: sessionmaker[Session]) -> list[AuditEvent]:
    with factory() as s:
        return list(
            s.scalars(select(AuditEvent).where(AuditEvent.action.in_(REFUSED)).order_by(AuditEvent.seq))
        )


def _send(api: TestClient, auth: dict[str, str], step: str, return_id: str) -> httpx.Response:
    return api.post(f"/api/returns/{quote(return_id)}/{step}", headers=auth, json=BODIES[step])


# -- when the event cannot be written ---------------------------------------------------------------


def _row_refused(engine: Engine) -> Callable[[], None]:
    """The database refuses the row, and its error goes on to show it, as PostgreSQL's does."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TRIGGER test_refuses BEFORE INSERT ON audit_events"
                " BEGIN SELECT RAISE(ABORT, 'the test refuses it\nDETAIL: the row that was refused'); END"
            )
        )

    def undo() -> None:
        with engine.begin() as conn:
            conn.execute(text("DROP TRIGGER test_refuses"))

    return undo


def _commit_fails(engine: Engine) -> Callable[[], None]:
    """The refused transaction rolls back, so the first commit is the event's."""

    def refuse(_conn: Any) -> None:
        raise RuntimeError("the test refuses it")

    event.listen(engine, "commit", refuse)
    return lambda: event.remove(engine, "commit", refuse)


def _no_second_transaction(engine: Engine) -> Callable[[], None]:
    """The database goes away between the refusal's transaction and the event's."""
    begun = 0

    def refuse(_conn: Any) -> None:
        nonlocal begun
        begun += 1
        if begun % 2 == 0:
            raise sqlite3.OperationalError("the test refuses it")

    event.listen(engine, "begin", refuse, insert=True)
    return lambda: event.remove(engine, "begin", refuse)


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("fails", [_row_refused, _commit_fails, _no_second_transaction])
def test_a_refusal_that_cannot_be_recorded_is_answered_as_ever_and_the_log_says_so(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
    fails: Callable[[Engine], Callable[[], None]],
    step: str,
) -> None:
    """The same status, body and headers. One line in the server's log names the step and the return, and neither who
    asked nor the row. The next refusal is recorded again."""
    viewer = _user(factory, Role.VIEWER)
    auth = _auth(factory, viewer)
    api = TestClient(flow.api.app, raise_server_exceptions=False)
    recorded = _send(api, auth, step, flow.return_id)
    assert recorded.status_code == 403 and len(_events(factory)) == 1

    app: Any = flow.api.app
    undo = fails(app.state.factory.kw["bind"])
    caplog.clear()
    answer = _send(api, auth, step, flow.return_id)
    undo()
    assert (answer.status_code, answer.json(), answer.headers) == (403, recorded.json(), recorded.headers)
    assert len(_events(factory)) == 1
    (line,) = [r for r in caplog.records if r.name == "lodgr.api"]
    said = logging.Formatter().format(line)  # with the traceback, if there were one
    assert line.levelno == logging.ERROR and "the test refuses it" in said
    assert ACTIONS[step] in said and flow.return_id in said
    token = auth["Authorization"].removeprefix("Bearer ")
    assert [x for x in (viewer, "synthetic", token, "DETAIL", "\n") if x in said] == []

    assert _send(api, auth, step, flow.return_id).status_code == 403
    assert len(_events(factory)) == 2
    assert app.state.admission.admitted == 0
    with factory() as s:
        assert audit.verify(s).ok


# -- what the event says ----------------------------------------------------------------------------

KNOWN_FORM = "0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize(
    ("asked", "subject"),
    [
        (KNOWN_FORM, KNOWN_FORM),
        (KNOWN_FORM.upper(), "unknown"),
        (KNOWN_FORM[1:], "unknown"),
        (f"{KNOWN_FORM}0", "unknown"),
        (f"{KNOWN_FORM}\n", "unknown"),
        (f"{KNOWN_FORM[1:]}\N{ARABIC-INDIC DIGIT ONE}", "unknown"),
        ("A Client's name", "unknown"),
    ],
)
def test_the_subject_is_an_id_or_unknown(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    step: str,
    asked: str,
    subject: str,
) -> None:
    """What stands in the address may be any text, so only what looks like an id of Lodgr's is kept of it."""
    manager = _user(factory, Role.MANAGER, number="990002")
    answer = _send(flow.api, _auth(factory, manager), step, asked)
    assert answer.status_code == 404
    assert [(e.actor, e.action, e.subject, e.data) for e in _events(factory)] == [
        (manager, ACTIONS[step], subject, {"version": VERSION, "reason": "unknown return"})
    ]


NOT_THEIRS = [(step, role) for step in STEPS for role in (Role.CLIENT, Role.VIEWER)]
NOT_THEIRS += [("approve", Role.PREPARER), ("approve", Role.ARTICLE)]


def _others_returns(factory: sessionmaker[Session]) -> list[str]:
    """Two more returns: one of another client of the firm, one of another firm."""
    with factory.begin() as s:
        s.add(Client(id="a-client-2", tenant_id="firm-a", name="A Client 2", jurisdiction="in"))
        s.flush()
        more = [
            Return(
                tenant_id=tenant,
                client_id=client,
                jurisdiction="in",
                form="GSTR-3B",
                period_start=date(2026, 9, 1),
                period_end=date(2026, 9, 30),
                state="in_review",
                version=VERSION,
            )
            for tenant, client in (("firm-a", "a-client-2"), ("firm-b", "b-client"))
        ]
        s.add_all(more)
        s.flush()
        return [ret.id for ret in more]


@pytest.mark.parametrize(("step", "role"), NOT_THEIRS)
def test_a_role_that_may_not_sign_or_export_learns_nothing_of_a_return(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    step: str,
    role: Role,
) -> None:
    """ISS-0131: 403 in the same words for a return that is there, whoever's it is, for an id that nothing has and for
    a text that is no id. Each is an event in the audit log, and those are the same too but for what was asked for. A
    wrong body is still the first thing that is looked at, and then nothing is recorded, as no version was read."""
    user = _user(factory, role)
    auth = _auth(factory, user)
    there = [flow.return_id, *_others_returns(factory)]
    asked = [*there, "f" * 32, "a return"]
    answers = [_send(flow.api, auth, step, return_id) for return_id in asked]
    signs = "; a partner or manager signs" if step == "approve" else ""
    said = f"role {role} may not {'approve' if step == 'approve' else 'export'} returns{signs}"
    assert [(r.status_code, r.json()) for r in answers] == [(403, {"detail": said})] * len(asked)
    assert {tuple(r.headers) for r in answers} == {tuple(answers[0].headers)}
    event = ("firm-a", user, ACTIONS[step], {"version": VERSION, "reason": said})
    kept = [((e.tenant_id, e.actor, e.action, e.data), e.subject) for e in _events(factory)]
    assert kept == [(event, subject) for subject in (*there, "f" * 32, "unknown")]

    wrong = [flow.api.post(f"/api/returns/{i}/{step}", headers=auth, json={}) for i in (there[0], "f" * 32)]
    assert [r.status_code for r in wrong] == [422, 422] and wrong[0].json() == wrong[1].json()
    assert len(_events(factory)) == len(asked)


@pytest.mark.parametrize("step", STEPS)
def test_the_role_is_asked_again_once_the_return_is_locked(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    step: str,
) -> None:
    """Before the return is looked for, the role asked is that of the token's user (ISS-0131). The one that counts is
    the one in the database once it is locked (ISS-0048): here it was taken away in between."""
    manager = _user(factory, Role.MANAGER, number="990002")
    with factory() as s:
        before = s.get_one(User, manager)
    with factory.begin() as s:
        now = s.get_one(User, manager)
        identity.change_role(
            s, now, role=Role.VIEWER, membership_body=None, membership_number=None, actor="test"
        )
    assert before.role == Role.MANAGER
    with pytest.raises(workflow.Forbidden, match="role viewer may not"), factory.begin() as s:
        if step == "approve":
            workflow.approve(s, before, flow.return_id, VERSION, [])
        else:
            workflow.export(s, before, flow.return_id, VERSION, "0" * 32, "json")


@pytest.mark.parametrize("step", STEPS)
def test_the_reason_is_masked_in_the_log_and_not_in_the_answer(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    """No reason of today holds an identifier; one of tomorrow may."""

    def refuse(*_a: Any, **_k: Any) -> None:
        raise workflow.Conflict(f"the client's PAN {PAN} is on another return")

    monkeypatch.setattr(workflow, "approve" if step == "approve" else "export", refuse)
    answer = _send(flow.api, flow.auth, step, flow.return_id)
    assert (answer.status_code, answer.json()["detail"]) == (
        409,
        f"the client's PAN {PAN} is on another return",
    )
    (kept,) = _events(factory)
    assert PAN not in kept.data["reason"] and kept.data["reason"].endswith("is on another return")


# -- when there is one, and when none ---------------------------------------------------------------


@pytest.mark.parametrize("step", STEPS)
def test_the_event_needs_no_connection_beside_the_refused_transactions(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    tmp_path: Path,
    step: str,
) -> None:
    """The API admits as many requests as it has connections, so a refusal that wanted a second one before it gave
    back its first would wait for nothing (ISS-0051). Here one connection is left."""
    app = create_app(
        make_settings(  # the same database as flow's
            tmp_path,
            LODGR_DB_POOL_SIZE="2",
            LODGR_DB_POOL_TIMEOUT_SECONDS="0.5",
            LODGR_API_MAX_REQUESTS="2",
            LODGR_API_MAX_REQUESTS_PER_USER="2",
            LODGR_API_MAX_UNIDENTIFIED_REQUESTS="1",
        )
    )
    engine: Engine = app.state.factory.kw["bind"]
    manager = _auth(factory, _user(factory, Role.MANAGER, number="990002"))
    taken = engine.raw_connection()  # out of the pool, and in no transaction
    try:
        assert _send(TestClient(app), manager, step, "0" * 32).status_code == 404
        assert len(_events(factory)) == 1
        second = engine.raw_connection()
        try:
            busy = _send(TestClient(app), manager, step, "0" * 32)
        finally:
            second.close()
        assert busy.status_code == 503  # the server had no room for the request: nothing to record
        assert len(_events(factory)) == 1
    finally:
        taken.close()
        engine.dispose()


@pytest.mark.parametrize("step", STEPS)
def test_a_request_that_was_not_looked_at_or_broke_is_not_a_refusal(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    """Too many requests at once (429), a body that is too large (413), an id that is too long (422) and an error in
    Lodgr (500)."""
    api = TestClient(flow.api.app, raise_server_exceptions=False)
    app: Any = flow.api.app
    path = f"/api/returns/{flow.return_id}/{step}"
    assert api.get("/api/me", headers=flow.auth).status_code == 200  # the token's user is known from here on
    with monkeypatch.context() as nobody_may:
        nobody_may.setattr(app.state.admission, "per_caller", 0)
        assert api.post(path, headers=flow.auth, json=BODIES[step]).status_code == 429
    assert api.post(path, headers=flow.auth, content=b"x" * (1024 * 1024 + 1)).status_code == 413
    assert _send(api, flow.auth, step, "0" * 65).status_code == 422

    def breaks(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("a bug")

    monkeypatch.setattr(workflow, "approve" if step == "approve" else "export", breaks)
    assert _send(api, flow.auth, step, flow.return_id).status_code == 500
    assert _events(factory) == []


def test_every_refusal_is_an_event_of_its_own_and_changes_nothing_else(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
) -> None:
    """The same request ten times is ten events (no limit, as decided), in one sound chain."""
    with factory() as s:
        before = s.get_one(Return, flow.return_id)
    answers = [_send(flow.api, flow.auth, step, flow.return_id) for _ in range(10) for step in STEPS]
    assert {(r.status_code, r.json()["detail"]) for r in answers} == {
        (403, "role preparer may not approve returns; a partner or manager signs"),
        (409, "this return is draft; only an approved return can be exported"),
    }
    assert [(e.action, e.data["reason"]) for e in _events(factory)] == [
        (action, r.json()["detail"]) for r, action in zip(answers, REFUSED * 10, strict=True)
    ]
    with factory() as s:
        after = s.get_one(Return, flow.return_id)
        assert (after.state, after.version) == (before.state, before.version)
        assert audit.verify(s).ok
