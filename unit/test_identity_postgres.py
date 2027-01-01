"""Identity on real PostgreSQL.

- Membership uniqueness (ISS-0035): a request racing another transaction for the same membership gets
  409, never 500.
- Gated writes (ISS-0049): a role change or a token revocation racing a request that authorised with
  the old role or token is one of the two serial orders; two changes that each wait for the other
  (two partners demoting each other at once) get 409 for one of them, never 500.
- A firm keeps a partner (ISS-0036): of two who step down at once one stays, and the lock on the firm
  that sees to it makes nobody wait in a circle.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import copy
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import make_settings
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from payloads import VALID_PAYLOADS
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session
from test_returns_postgres import PG, TIMEOUT, FormWithPause, Pauses, Racer, _race, _waits_for_a_lock
from test_returns_workflow import OTHER

from app import api as api_module
from app import identity
from app.api import create_app
from app.db import Base, init_db, make_engine, make_session_factory
from app.identity import MembershipBody, Role
from app.models import (
    ApiToken,
    AuditEvent,
    Client,
    ClientProfile,
    Document,
    DocumentWithdrawal,
    MembershipHolder,
    Return,
    ReturnApproval,
    Task,
    TaskRequester,
    Tenant,
    User,
)
from app.returns import drafting, service

pytestmark = pytest.mark.postgres


def _wait_until_a_backend_waits_for_a_lock(engine: Engine, timeout: float = 20.0) -> None:
    """Until another connection is blocked on a row or transaction lock: the request has passed its
    check_membership read (it found no holder) and its write now waits for the open transaction."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with engine.begin() as conn:  # a new transaction each time: pg_stat_activity is a snapshot
            waiting = conn.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                    " AND pid <> pg_backend_pid() AND wait_event_type = 'Lock'"
                )
            ).scalar_one()
        if waiting:
            return
        time.sleep(0.02)
    raise AssertionError("the request never waited for the other transaction's membership")


@pytest.mark.parametrize("number", ["990001", "99-0001"])
@pytest.mark.parametrize("via", ["post", "patch"])
def test_concurrent_duplicate_memberships_get_409_not_500(
    pg_url: str, tmp_path: Path, via: str, number: str
) -> None:
    engine = make_engine(pg_url)
    Base.metadata.drop_all(engine)
    app = create_app(make_settings(tmp_path, DATABASE_URL=pg_url))  # init_db creates the tables
    factory = make_session_factory(engine)
    tenant = f"t-{uuid.uuid4().hex[:8]}"
    with factory.begin() as s:
        s.add(Tenant(id=tenant, name="PG"))
        s.flush()
        partner = identity.create_user(
            s,
            tenant_id=tenant,
            name="Partner (synthetic)",
            role=Role.PARTNER,
            membership_body=MembershipBody.ICAI,
            membership_number="880001",
            client_id=None,
            actor="test",
        )
        token = identity.issue_token(s, partner, label=None, actor="test").token
        prep = identity.create_user(
            s,
            tenant_id=tenant,
            name="Preparer (synthetic)",
            role=Role.PREPARER,
            membership_body=None,
            membership_number=None,
            client_id=None,
            actor="test",
        )
        prep_id = prep.id
    membership: dict[str, Any] = {"membership_body": "ICAI", "membership_number": number}
    if via == "post":
        method, url, body = (
            "POST",
            "/api/users",
            {"name": "Twin (synthetic)", "role": "manager", **membership},
        )
    else:
        method, url, body = "PATCH", f"/api/users/{prep_id}", {"role": "manager", **membership}

    answers: list[httpx.Response] = []
    with TestClient(app, raise_server_exceptions=False) as client:
        # The other transaction takes ICAI 990001 and stays open while the request runs.
        first = factory()
        first.begin()
        try:
            identity.create_user(
                first,
                tenant_id=tenant,
                name="First (synthetic)",
                role=Role.MANAGER,
                membership_body=MembershipBody.ICAI,
                membership_number="990001",
                client_id=None,
                actor="test",
            )
            request = threading.Thread(
                target=lambda: answers.append(
                    client.request(method, url, headers={"Authorization": f"Bearer {token}"}, json=body)
                )
            )
            request.start()
            _wait_until_a_backend_waits_for_a_lock(engine)
            first.commit()
        finally:
            first.close()
        request.join(timeout=30)
    assert len(answers) == 1, "the request did not finish"
    assert answers[0].status_code == 409, answers[0].text

    with factory() as s:
        managers = s.scalars(select(User).where(User.tenant_id == tenant, User.role == "manager")).all()
        assert [m.name for m in managers] == ["First (synthetic)"]
        assert s.get_one(User, prep_id).role == "preparer"
        holders = s.scalars(select(MembershipHolder).where(MembershipHolder.tenant_id == tenant)).all()
        assert sorted((h.membership_body, h.membership_key) for h in holders) == [
            ("ICAI", "880001"),
            ("ICAI", "990001"),
        ]
        actions = s.scalars(select(AuditEvent.action).where(AuditEvent.tenant_id == tenant)).all()
        assert actions.count("user.created") == 3 and "user.role_changed" not in actions
    engine.dispose()


# -- ISS-0049: a role change or a token revocation racing a gated write ---------------------------
#
# The races reuse test_returns_postgres's harness (pause points, racers, _race waiting on
# pg_stat_activity). A request runs in a server worker thread, not in its racer's, so it reaches a
# pause point by name: at "held" (the request's transaction, written and not yet committed) through
# the X-Race header read by the session dependency below, and at "checked" (its token checked,
# nothing else done) by the token it sends. Both hooks are in this file; the app has none.

RACE = "X-Race"  # read by _Gates' session dependency only; the app never looks at it


class _Gates(Pauses):
    """Pauses a request can reach by name (``<racer>:<point>``) from any thread."""

    def __init__(self) -> None:
        super().__init__()
        self.racer_of: dict[str, str] = {}  # bearer token -> racer name, for "checked"

    def at(self, key: str) -> None:
        gate = self._gates.get(key)
        if gate is not None:
            reached, go = gate
            reached.set()
            go.wait(TIMEOUT)


@dataclass
class Firm:
    """firm-a on PostgreSQL behind the real app: two partners (p1 makes the changes, p2 is the
    partner whose right is lost), a preparer, a manager and another preparer ("other", a target),
    each with a token; p1 has a second one."""

    pg: PG
    gates: _Gates
    app: FastAPI
    ids: dict[str, str] = field(default_factory=dict)
    tokens: dict[str, str] = field(default_factory=dict)
    token_ids: dict[str, str] = field(default_factory=dict)

    def request(
        self, who: str, method: str, url: str, body: Any = None, race: str | None = None
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.tokens[who]}"}
        if race is not None:
            headers[RACE] = race
        client = TestClient(self.app, raise_server_exceptions=False)  # a portal per request: threads ok
        return client.request(method, url, headers=headers, json=body)

    def footprint(self) -> dict[str, Any]:
        """What any of the gated writes or the changes can write."""
        with self.pg.factory() as s:

            def rows(query: Any) -> list[Any]:
                return sorted(tuple(r) for r in s.execute(query))

            return {
                "users": rows(select(User.id, User.role)),
                "tokens": sorted(
                    (t.id, t.user_id, t.revoked_at is not None) for t in s.scalars(select(ApiToken))
                ),
                "tasks": rows(select(Task.id, Task.task_type)),
                "requesters": rows(select(TaskRequester.task_id, TaskRequester.user_id)),
                "profiles": sorted((p.client_id, repr(p.facts)) for p in s.scalars(select(ClientProfile))),
                "approvals": rows(select(ReturnApproval.return_id, ReturnApproval.approved_by)),
                "returns": rows(select(Return.id, Return.state)),
                "withdrawals": rows(select(DocumentWithdrawal.document_id, DocumentWithdrawal.withdrawn_by)),
                "events": [
                    (e.action, e.actor, e.subject)
                    for e in s.scalars(select(AuditEvent).order_by(AuditEvent.seq))
                ],
            }


@pytest.fixture
def firm(pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Firm]:
    engine = make_engine(pg_url)
    Base.metadata.drop_all(engine)
    init_db(engine)
    factory = make_session_factory(engine)
    with factory.begin() as s:
        s.add(Tenant(id="firm-a", name="Firm A"))
        s.flush()
        s.add(Client(id="a-client", tenant_id="firm-a", name="A Client", jurisdiction="in"))
        s.flush()
        s.add(
            Document(
                id="doc-1",
                tenant_id="firm-a",
                client_id="a-client",
                filename="s.csv",
                content_type="text/csv",
                size=1,
                sha256="0" * 64,
                source="portal",
                doc_type="bank_statement",  # one that Lodgr does not know is a red flag to acknowledge (ISS-0114)
            )
        )
    gates = _Gates()
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), FormWithPause(gates))
    pg = PG(engine, factory, make_settings(tmp_path, DATABASE_URL=pg_url), gates, FormWithPause(gates))
    app = create_app(pg.settings)

    def session(request: Request) -> Iterator[Session]:  # app.api._session, with a pause at "held"
        with request.app.state.factory.begin() as s:
            try:
                yield s
            finally:
                race = request.headers.get(RACE)
                if race is not None:
                    gates.at(race)

    app.dependency_overrides[api_module._session] = session
    token_user = api_module._token_user

    def token_user_then_pause(s: Session, authorization: str) -> User:
        user = token_user(s, authorization)
        racer = gates.racer_of.get(authorization.partition(" ")[2])
        if racer is not None:
            gates.at(f"{racer}:checked")
        return user

    monkeypatch.setattr(api_module, "_token_user", token_user_then_pause)
    f = Firm(pg, gates, app)
    for name, role, number in [
        ("p1", Role.PARTNER, "990001"),
        ("p2", Role.PARTNER, "990004"),
        ("preparer", Role.PREPARER, None),
        ("manager", Role.MANAGER, "990002"),
        ("other", Role.PREPARER, None),
    ]:
        f.ids[name] = pg.user(role, number)
    for name, user in [*((n, n) for n in f.ids), ("p1b", "p1")]:
        with factory.begin() as s:
            issued = identity.issue_token(s, s.get_one(User, f.ids[user]), label=name, actor="test")
        f.tokens[name], f.token_ids[name] = issued.token, issued.token_id
    yield f
    gates.release_all()
    engine.dispose()


@dataclass(frozen=True)
class Write:
    actor: str
    method: str
    url: str  # {<name>}: that user's id, {token_<name>}: their token's id, {return}: the return in review
    body: Any
    ok: int
    event: str
    touches: frozenset[str]  # Firm.footprint keys the write changes, beside "events"
    demote_to: Role  # out of the gate's roles
    what: str  # "role <role> may not <what>"


WRITES = {
    "issue_token_for_a_partner": Write(
        "p2", "POST", "/api/users/{p1}/tokens", {"label": "race"}, 201, "token.issued",
        frozenset({"tokens"}), Role.PREPARER, "issue tokens for another user",
    ),
    "patch_another_user": Write(
        "p2", "PATCH", "/api/users/{other}", {"role": "article"}, 200, "user.role_changed",
        frozenset({"users"}), Role.PREPARER, "manage users",
    ),
    "create_a_user": Write(
        "p2", "POST", "/api/users", {"name": "New (synthetic)", "role": "viewer"}, 201, "user.created",
        frozenset({"users"}), Role.PREPARER, "manage users",
    ),
    "revoke_anothers_token": Write(
        "p2", "DELETE", "/api/tokens/{token_other}", None, 204, "token.revoked",
        frozenset({"tokens"}), Role.PREPARER, "revoke another user's tokens",
    ),
    "queue_a_task": Write(
        "preparer", "POST", "/api/tasks",
        {"task_type": "reconcile.requested", "payload": VALID_PAYLOADS["reconcile.requested"]},
        202, "task.enqueued", frozenset({"tasks", "requesters"}), Role.VIEWER, "queue tasks",
    ),
    "set_a_client_profile": Write(
        "preparer", "PUT", "/api/clients/a-client/profile", {"profile": {"gst_registered": True}}, 200,
        "client.profile_set", frozenset({"profiles"}), Role.VIEWER, "change client profiles",
    ),
    "approve_a_return": Write(
        "manager", "POST", "/api/returns/{return}/approve", {"version": "{version}", "acknowledged_flags": [OTHER]},
        201, "return.approved", frozenset({"approvals", "returns"}), Role.PREPARER,
        "approve returns; a partner or manager signs",
    ),
    "withdraw_a_document": Write(
        "manager", "POST", "/api/clients/a-client/documents/doc-1/withdraw", {"reason": "wrong client"},
        200, "document.withdrawn", frozenset({"withdrawals"}), Role.PREPARER, "withdraw documents",
    ),
}  # fmt: skip


def _url_of(f: Firm, url: str, return_id: str = "") -> str:
    return url.format(**f.ids, **{f"token_{k}": v for k, v in f.token_ids.items()}, **{"return": return_id})


def _change(f: Firm, change: str, who: str, to: Role) -> Callable[[], Any]:
    """p1 demotes ``who`` to ``to``, or revokes ``who``'s token, in one transaction (PG.tx: it
    pauses at "held" when it is the first racer)."""
    if change == "demote":
        return lambda: f.pg.tx(
            lambda s: identity.change_role(
                s, s.get_one(User, f.ids[who]), role=to, membership_body=None, membership_number=None,
                actor=f.ids["p1"],
            ).role
        )  # fmt: skip
    return lambda: f.pg.tx(
        lambda s: identity.revoke_token(s, s.get_one(ApiToken, f.token_ids[who]), actor=f.ids["p1"])
    )


def _changed(f: Firm, before: dict[str, Any], change: str, who: str, to: Role) -> dict[str, Any]:
    """``before`` with p1's change made (and recorded) and nothing else."""
    after = copy.deepcopy(before)
    if change == "demote":
        uid = f.ids[who]
        after["users"] = sorted((i, to.value if i == uid else r) for i, r in after["users"])
        after["events"].append(("user.role_changed", f.ids["p1"], uid))
    else:
        tid = f.token_ids[who]
        after["tokens"] = sorted((i, u, gone or i == tid) for i, u, gone in after["tokens"])
        after["events"].append(("token.revoked", f.ids["p1"], tid))
    return after


def _refusal(r: httpx.Response) -> tuple[int, Any, str | None]:
    return r.status_code, r.json(), r.headers.get("www-authenticate")


@pytest.mark.parametrize("first", ["write", "change"])
@pytest.mark.parametrize("change", ["demote", "revoke"])
@pytest.mark.parametrize("write", list(WRITES))
def test_a_role_change_or_revocation_racing_a_gated_write_never_acts_with_a_lost_right(
    firm: Firm, write: str, change: str, first: str
) -> None:
    """p1 demotes the writer out of the write's roles, or revokes the writer's token, while the
    writer's request is in flight. Either the write commits first and the change after it (in that
    order in the chain), or the change commits first and the write gets exactly what a fresh request
    gets (401 for the revoked token, 403 naming the role held now) and writes nothing."""
    f, spec = firm, WRITES[write]
    return_id, body = "", spec.body
    if write == "approve_a_return":
        return_id = f.pg.draft(f.ids["preparer"])
        body = {**spec.body, "version": f.pg.in_review(return_id, f.ids["preparer"])}
    url = _url_of(f, spec.url, return_id)
    before = f.footprint()

    f.gates.add("A:held")
    if first == "write":
        writing = Racer("A", lambda: f.request(spec.actor, spec.method, url, body, race="A:held"))
        changing = _race(f.pg, writing, "A:held", _change(f, change, spec.actor, spec.demote_to))
    else:
        changing = Racer("A", _change(f, change, spec.actor, spec.demote_to))
        writing = _race(f.pg, changing, "A:held", lambda: f.request(spec.actor, spec.method, url, body))

    assert changing.error is None, changing.error
    answer: httpx.Response = writing.value
    after = f.footprint()
    changed = _changed(f, before, change, spec.actor, spec.demote_to)
    if first == "write":  # the write, then the change, in that order in the chain
        assert answer.status_code == spec.ok, answer.text
        new_events = after["events"][len(before["events"]) :]
        assert [(a, actor) for a, actor, _ in new_events] == [
            (spec.event, f.ids[spec.actor]),
            changed["events"][-1][:2],
        ]
        assert new_events[1] == changed["events"][-1]
        assert {k for k in after if after[k] != changed[k]} == {*spec.touches, "events"}
    else:  # the change, then the write is refused as a fresh request is, and writes nothing
        if change == "revoke":
            assert answer.status_code == 401, answer.text
        else:
            assert answer.status_code == 403, answer.text
            assert answer.json()["detail"] == f"role {spec.demote_to} may not {spec.what}"
        assert after == changed
        fresh = f.request(spec.actor, spec.method, url, body)
        assert _refusal(answer) == _refusal(fresh)
        assert f.footprint() == changed
    f.pg.chain_ok()


@pytest.mark.parametrize("change", ["demote", "revoke"])
def test_a_write_past_its_token_check_holds_off_a_role_change_or_revocation(firm: Firm, change: str) -> None:
    """The writer's request has checked its token and done nothing else (no event, so not the audit
    chain's lock): the change still waits for it (on the token and user rows the check share-locked),
    and neither deadlocks on the chain's advisory lock (each change locks its row before appending)."""
    f, spec = firm, WRITES["queue_a_task"]
    before = f.footprint()
    f.gates.add("A:checked")
    f.gates.racer_of[f.tokens[spec.actor]] = "A"
    writing = Racer("A", lambda: f.request(spec.actor, spec.method, spec.url, spec.body))
    changing = _race(f.pg, writing, "A:checked", _change(f, change, spec.actor, spec.demote_to))

    assert changing.error is None, changing.error
    assert writing.value.status_code == spec.ok, writing.value.text
    after, changed = f.footprint(), _changed(f, before, change, spec.actor, spec.demote_to)
    assert [(a, actor) for a, actor, _ in after["events"][len(before["events"]) :]] == [
        (spec.event, f.ids[spec.actor]),
        changed["events"][-1][:2],
    ]
    assert {k for k in after if after[k] != changed[k]} == {"tasks", "requesters", "events"}
    f.pg.chain_ok()


OWNER = {"p1b": "p1"}  # p1's second token

# Two changes that each wait for a row the other's request share-locked when it checked its token.
CYCLES = {
    "demote_each_other": (
        ("p1", "PATCH", "/api/users/{p2}", {"role": "preparer"}, 200),
        ("p2", "PATCH", "/api/users/{p1}", {"role": "preparer"}, 200),
    ),
    "revoke_each_others_token": (
        ("p1", "DELETE", "/api/tokens/{token_p2}", None, 204),
        ("p2", "DELETE", "/api/tokens/{token_p1}", None, 204),
    ),
    "demote_one_revoke_the_other": (
        ("p1", "PATCH", "/api/users/{p2}", {"role": "preparer"}, 200),
        ("p2", "DELETE", "/api/tokens/{token_p1}", None, 204),
    ),
    "change_own_row_twice": (
        ("p1", "PATCH", "/api/users/{p1}", {"role": "manager"}, 200),
        ("p1b", "PATCH", "/api/users/{p1}", {"role": "manager"}, 200),
    ),
}


@pytest.mark.parametrize("cycle", list(CYCLES))
def test_two_changes_waiting_for_each_other_get_one_commit_and_one_409_never_500(
    firm: Firm, cycle: str
) -> None:
    """Request A checks its token (share-locking its token and user rows) and stops; request B then
    runs into A's rows and waits; A goes on into B's. PostgreSQL aborts one of the two (the cycle
    cannot be ordered): it answers 409 and writes nothing, the other commits as if alone, and a
    retry of the refused one gets the answer the state now gives."""
    f = firm
    reqs = [(who, method, _url_of(f, url), body, ok) for who, method, url, body, ok in CYCLES[cycle]]
    before = f.footprint()
    f.gates.add("A:checked")
    f.gates.racer_of[f.tokens[reqs[0][0]]] = "A"
    a = Racer("A", lambda: f.request(*reqs[0][:4]))
    f.gates.reached("A:checked")
    b = Racer("B", lambda: f.request(*reqs[1][:4]))
    assert _waits_for_a_lock(f.pg.engine, b), "B never waited for A's rows"
    f.gates.go("A:checked")
    answers = [a.done().value, b.done().value]

    codes = [r.status_code for r in answers]
    assert codes.count(409) == 1, [r.text for r in answers]
    refused = codes.index(409)
    won = 1 - refused
    assert codes[won] == reqs[won][4], answers[won].text
    assert "at the same time" in answers[refused].json()["detail"]

    # Exactly the winner's change, recorded once; nothing of the refused request.
    who, method, url, body, _ = reqs[won]
    target, actor = url.rsplit("/", 1)[1], f.ids[OWNER.get(who, who)]
    expected = copy.deepcopy(before)
    if method == "PATCH":
        expected["users"] = sorted((i, body["role"] if i == target else r) for i, r in before["users"])
        expected["events"].append(("user.role_changed", actor, target))
    else:
        expected["tokens"] = sorted((i, u, gone or i == target) for i, u, gone in before["tokens"])
        expected["events"].append(("token.revoked", actor, target))
    assert f.footprint() == expected
    f.pg.chain_ok()
    # Sent again, the refused request gets what the state now gives: its token revoked (401) or its
    # sender no longer a partner (403); nothing more is written.
    retry = f.request(*reqs[refused][:4])
    assert retry.status_code in {401, 403}, retry.text
    assert f.footprint() == expected


def test_a_partner_changes_their_own_row_and_revokes_their_own_token_on_postgres(firm: Firm) -> None:
    """The share locks a request takes on its own token and user rows never block that request's own
    change of them."""
    f, p1 = firm, firm.ids["p1"]
    r = f.request("p1", "PATCH", f"/api/users/{p1}", {"role": "partner", "membership_number": "990011",
                                                     "membership_body": "ICAI"})  # fmt: skip
    assert r.status_code == 200 and r.json()["membership_number"] == "990011", r.text
    r = f.request("p1", "DELETE", f"/api/tokens/{f.token_ids['p1']}")
    assert r.status_code == 204, r.text
    assert f.request("p1", "GET", "/api/me").status_code == 401
    assert f.request("p1b", "GET", "/api/me").json()["membership_number"] == "990011"
    f.pg.chain_ok()


def test_two_concurrent_revocations_of_one_token_record_it_once(firm: Firm) -> None:
    """The second revocation waits for the first, then finds the token revoked: 204, nothing more."""
    f = firm
    url = f"/api/tokens/{f.token_ids['other']}"
    before = f.footprint()
    f.gates.add("A:held")
    first = Racer("A", lambda: f.request("p1", "DELETE", url, race="A:held"))
    second = _race(f.pg, first, "A:held", lambda: f.request("p2", "DELETE", url))
    assert (first.value.status_code, second.value.status_code) == (204, 204)
    new_events = f.footprint()["events"][len(before["events"]) :]
    assert new_events == [("token.revoked", f.ids["p1"], f.token_ids["other"])]
    f.pg.chain_ok()


# -- ISS-0050: a waiting role change or revocation is not overtaken by later requests -------------


def _until_waiting_for_locks(engine: Engine, n: int, racer: Racer) -> bool:
    """True once at least ``n`` other backends wait for a lock; False if ``racer`` finished first
    (it never waited)."""
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        with engine.begin() as conn:  # a new transaction each time: pg_stat_activity is a snapshot
            waiting = conn.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                    " AND pid <> pg_backend_pid() AND wait_event_type = 'Lock'"
                )
            ).scalar_one()
        if waiting >= n:
            return True
        if not racer.thread.is_alive():
            return False
        time.sleep(0.01)
    return False


# What p2 sends after the change began waiting: (method, url, body, what) where "role viewer may not
# <what>" is the refusal after the demotion.
LATER = {
    "read": ("GET", "/api/users/{p1}/tokens", None, "list another user's tokens"),
    "write": (
        "POST", "/api/tasks",
        {"task_type": "reconcile.requested", "payload": VALID_PAYLOADS["reconcile.requested"]},
        "queue tasks",
    ),
    "issue_token_for_a_partner": ("POST", "/api/users/{p1}/tokens", {"label": "later"}, "issue tokens for another user"),
}  # fmt: skip


@pytest.mark.parametrize("later", list(LATER))
@pytest.mark.parametrize("change", ["demote", "revoke"])
def test_a_waiting_role_change_or_revocation_is_not_overtaken_by_a_later_request(
    firm: Firm, change: str, later: str
) -> None:
    """p2's request A has authenticated and is still open; p1 demotes p2 to viewer, or revokes p2's
    token, and waits for A; p2 then sends request B with the same token. B is ordered after the
    change: it waits for it (not only for A), then gets what a fresh request gets (403 naming the
    role now, 401 for the revoked token) and writes nothing. Before ISS-0050, B's share lock was
    granted at once while the change waited, so B acted with the right being taken away, and enough
    such requests postponed the change indefinitely."""
    f = firm
    method, url, body, what = LATER[later]
    url = _url_of(f, url)
    before = f.footprint()

    f.gates.add("A:held")
    a = Racer("A", lambda: f.request("p2", "GET", "/api/me", race="A:held"))
    f.gates.reached("A:held")  # A authenticated with p2's token and is still open
    c = Racer("C", _change(f, change, "p2", Role.VIEWER))
    assert _until_waiting_for_locks(f.pg.engine, 1, c), "the change never waited for request A"
    b = Racer("B", lambda: f.request("p2", method, url, body))
    b_waited = _until_waiting_for_locks(f.pg.engine, 2, b)
    overtaken = None if b_waited else b.done().value.status_code
    f.gates.go("A:held")
    for racer in (a, c, b):
        racer.done()

    assert overtaken is None, f"B was answered {overtaken} while the change waited for A"
    assert a.value.status_code == 200, a.value.text
    assert c.error is None, c.error
    answer: httpx.Response = b.value
    if change == "revoke":
        assert answer.status_code == 401, answer.text
    else:
        assert answer.status_code == 403, answer.text
        assert answer.json()["detail"] == f"role viewer may not {what}"
    changed = _changed(f, before, change, "p2", Role.VIEWER)
    assert f.footprint() == changed  # the change, recorded, and nothing of B
    assert _refusal(answer) == _refusal(f.request("p2", method, url, body))
    assert f.footprint() == changed
    f.pg.chain_ok()


def test_a_request_changing_its_own_users_token_goes_ahead_of_the_change_waiting_for_it(firm: Firm) -> None:
    """p1's request A (token p1) has checked its token; a demotion of p1 waits for A, and p1's
    request B (token p1b) waits behind the demotion. A then revokes p1b: its lock upgrade is granted
    ahead of the waiting demotion (which waits for A anyway), so nothing deadlocks and nothing
    answers 409 or 500. The order is A, the demotion, B: B finds p1b revoked (401)."""
    f, p1 = firm, firm.ids["p1"]
    before = f.footprint()
    f.gates.add("A:checked")
    f.gates.racer_of[f.tokens["p1"]] = "A"
    a = Racer("A", lambda: f.request("p1", "DELETE", f"/api/tokens/{f.token_ids['p1b']}"))
    f.gates.reached("A:checked")
    c = Racer("C", _change(f, "demote", "p1", Role.PREPARER))
    assert _until_waiting_for_locks(f.pg.engine, 1, c), "the demotion never waited for request A"
    b = Racer("B", lambda: f.request("p1b", "GET", "/api/me"))
    b_waited = _until_waiting_for_locks(f.pg.engine, 2, b)
    f.gates.go("A:checked")
    for racer in (a, c, b):
        racer.done()

    assert b_waited, f"B was answered {b.value.status_code} while the demotion waited for A"
    assert a.value.status_code == 204, a.value.text
    assert c.error is None, c.error
    assert b.value.status_code == 401, b.value.text
    expected = copy.deepcopy(before)
    revoked = f.token_ids["p1b"]
    expected["tokens"] = sorted((i, u, gone or i == revoked) for i, u, gone in before["tokens"])
    expected["users"] = sorted((i, "preparer" if i == p1 else r) for i, r in before["users"])
    expected["events"] += [("token.revoked", p1, revoked), ("user.role_changed", p1, p1)]
    assert f.footprint() == expected
    f.pg.chain_ok()


# -- ISS-0036: a firm keeps a partner -------------------------------------------------------------


def _patch(f: Firm, who: str, target: str, body: dict[str, Any], race: str | None = None) -> httpx.Response:
    return f.request(who, "PATCH", f"/api/users/{f.ids[target]}", body, race)


def test_two_partners_who_step_down_at_the_same_moment_leave_one(firm: Firm) -> None:
    """Each locks their own row only, so neither would see the other. The second waits for the first and then gets what
    a request sent after it gets; nothing of it is written."""
    f, manager = firm, {"role": "manager"}
    before = f.footprint()
    f.gates.add("A:held")
    first = Racer("A", lambda: _patch(f, "p1", "p1", manager, race="A:held"))
    second = _race(f.pg, first, "A:held", lambda: _patch(f, "p2", "p2", manager))

    assert first.value.status_code == 200, first.value.text
    assert second.value.status_code == 409, second.value.text
    assert "make somebody else a partner first" in second.value.json()["detail"]
    expected = copy.deepcopy(before)
    expected["users"] = sorted((i, "manager" if i == f.ids["p1"] else r) for i, r in before["users"])
    expected["events"].append(("user.role_changed", f.ids["p1"], f.ids["p1"]))
    assert f.footprint() == expected
    assert _refusal(_patch(f, "p2", "p2", manager)) == _refusal(second.value)
    assert f.footprint() == expected
    f.pg.chain_ok()


def test_a_demotion_that_waits_for_its_user_does_not_hold_up_the_firm(firm: Firm) -> None:
    """p2 has checked their token and is about to demote p3; p1 demotes p2 and waits for that request. It goes on, and
    both are done, in this order. If the firm were locked before the user, each would wait for the other."""
    f, manager = firm, {"role": "manager"}
    f.ids["p3"] = f.pg.user(Role.PARTNER, "990005")
    before = f.footprint()
    f.gates.add("A:checked")
    f.gates.racer_of[f.tokens["p2"]] = "A"
    first = Racer("A", lambda: _patch(f, "p2", "p3", manager))
    second = _race(f.pg, first, "A:checked", lambda: _patch(f, "p1", "p2", manager))

    assert [r.value.status_code for r in (first, second)] == [200, 200], (first.value.text, second.value.text)
    after = f.footprint()
    demoted = {f.ids["p2"], f.ids["p3"]}
    assert after["users"] == sorted((i, "manager" if i in demoted else r) for i, r in before["users"])
    assert after["events"][len(before["events"]) :] == [
        ("user.role_changed", f.ids["p2"], f.ids["p3"]),
        ("user.role_changed", f.ids["p1"], f.ids["p2"]),
    ]
    f.pg.chain_ok()


def test_a_draft_being_recorded_does_not_wait_for_a_demotion_that_waits_for_it(
    firm: Firm, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The draft has locked its client and is about to add its rows; p1 makes p2 a user of that client, which locks the
    firm and then waits for the client. The draft's rows belong to the firm too. If they waited for the lock on it, each
    would wait for the other."""
    f = firm
    checked = service._preparer_or_refusal

    def pause_then_check(*args: Any) -> Any:  # the client is locked when record_draft asks
        f.gates.here("client")
        return checked(*args)

    monkeypatch.setattr(service, "_preparer_or_refusal", pause_then_check)
    task_id = f.pg.queue_draft(f.ids["preparer"])
    f.gates.add("A:compute")
    drafting_it = Racer("A", lambda: f.pg.run_draft())
    f.gates.reached("A:compute")  # past the first check, which is not the one meant here
    f.gates.add("A:client")
    f.gates.go("A:compute")
    user = {"role": "client", "client_id": "a-client"}
    demotion = _race(f.pg, drafting_it, "A:client", lambda: _patch(f, "p1", "p2", user))

    assert demotion.value.status_code == 200, demotion.value.text
    task = f.pg.task(task_id)
    assert (task.status, task.attempts) == ("done", 1), task.error
    assert f.pg.actions("return.drafted", "user.role_changed") == ["return.drafted", "user.role_changed"]
    f.pg.chain_ok()
