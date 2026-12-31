"""Request capacity on real PostgreSQL (ISS-0051): one burst of requests, held where they hold a
worker thread and a database connection, or queued on a lock, never stalls another firm.

The app runs under a real uvicorn server, in-process, on one event loop, so every request shares
one worker-thread limiter and one connection pool, as in production (the TestClient harness of the
other files gives each request a loop and a limiter of its own, which hides the cycle). Both are
shrunk through the settings, so a handful of requests reproduce what 60-100 did with the defaults.

Requests are held at two points, from the server's threads, by the test: "checked" (the token
checked: the request holds a worker thread, its connection and its user's shared advisory lock) and
"held" (its transaction written and still open at its end). No sleeps: the test waits on those
points, on pg_stat_activity (backends waiting for a lock) and on the admission queue.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio.to_thread
import httpx
import pytest
import uvicorn
from conftest import make_settings
from fastapi import FastAPI, Request
from payloads import VALID_PAYLOADS
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from test_identity_postgres import _until_waiting_for_locks
from test_returns_postgres import PG, TIMEOUT, FormWithPause, Pauses, Racer

from app import api as api_module
from app import identity
from app.api import create_app
from app.db import Base, init_db, make_engine, make_session_factory
from app.identity import Role
from app.models import ApiToken, AuditEvent, Client, Task, Tenant, User
from app.returns import drafting

pytestmark = pytest.mark.postgres

RACE = "X-Race"  # read by the test's session dependency only: hold at "held" under this name
POOL_TIMEOUT = 10.0  # a stalled request would be answered only after this


class Holds:
    """Hold points the server's threads stop at until the test lets them go; any number of requests
    can wait at one name, and the test can wait until ``n`` of them are there."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._armed: set[str] = set()
        self._there: dict[str, int] = {}

    def arm(self, name: str) -> None:
        with self._cond:
            self._armed.add(name)

    def at(self, name: str) -> None:
        with self._cond:
            if name not in self._armed:
                return
            self._there[name] = self._there.get(name, 0) + 1
            self._cond.notify_all()
            self._cond.wait_for(lambda: name not in self._armed, TIMEOUT)
            self._there[name] -= 1

    def until_there(self, name: str, n: int) -> None:
        with self._cond:
            assert self._cond.wait_for(lambda: self._there.get(name, 0) >= n, TIMEOUT), (
                f"{n} request(s) never reached {name}"
            )

    def release(self, name: str) -> None:
        with self._cond:
            self._armed.discard(name)
            self._cond.notify_all()

    def release_all(self) -> None:
        with self._cond:
            self._armed.clear()
            self._cond.notify_all()


@dataclass
class Server:
    """firm-a and firm-b behind the real app, served by uvicorn on one event loop."""

    pg: PG
    app: FastAPI
    holds: Holds
    url: str = ""
    ids: dict[str, str] = field(default_factory=dict)
    tokens: dict[str, str] = field(default_factory=dict)
    token_ids: dict[str, str] = field(default_factory=dict)

    def request(
        self, who: str, method: str, url: str, body: Any = None, hold: str | None = None
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.tokens[who]}"}
        if hold is not None:
            headers[RACE] = hold
        with httpx.Client(base_url=self.url, timeout=3 * TIMEOUT) as client:
            return client.request(method, url, headers=headers, json=body)

    def upload(self, who: str) -> httpx.Response:
        """An upload to a-client: its first step takes a thread and a connection at once."""
        with httpx.Client(base_url=self.url, timeout=3 * TIMEOUT) as client:
            return client.post(
                "/api/clients/a-client/documents",
                headers={"Authorization": f"Bearer {self.tokens[who]}"},
                files={"file": ("ledger.csv", b"date,amount\n2026-04-01,100.00\n", "text/csv")},
            )

    def timed(self, who: str, method: str, url: str, body: Any = None) -> tuple[httpx.Response, float]:
        start = time.monotonic()
        answer = self.request(who, method, url, body)
        return answer, time.monotonic() - start

    def token(self, name: str, user: str) -> None:
        """A token for ``user``, issued outside the API (so unknown to the admission counts)."""
        with self.pg.factory.begin() as s:
            issued = identity.issue_token(s, s.get_one(User, self.ids[user]), label=name, actor="test")
        self.tokens[name], self.token_ids[name] = issued.token, issued.token_id

    def threads(self) -> dict[str, int]:
        """The worker threads in use, and the requests waiting for one."""
        answer: dict[str, int] = httpx.get(f"{self.url}{THREADS}").json()
        return answer

    def waiting_for_a_turn(self) -> int:
        admission = self.app.state.admission
        with admission.lock:
            return len(admission.waiters)

    def checked_out(self) -> int:
        """Connections of the app's pool in use."""
        pool = self.app.state.factory.kw["bind"].pool
        return int(pool.checkedout())

    def tasks(self) -> int:
        with self.pg.factory() as s:
            return int(s.scalar(select(func.count()).select_from(Task)) or 0)


def _until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError(f"never: {what}")


THREADS = "/_test/threads"  # answered by _with_thread_probe on the event loop, outside the app


def _with_thread_probe(app: FastAPI) -> ASGIApp:
    """The app, plus one path answered on the server's event loop before the app (so never counted
    or refused by it): the worker-thread limiter's busy and waiting counts."""

    async def probe(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == THREADS:
            stats = anyio.to_thread.current_default_thread_limiter().statistics()
            await JSONResponse({"busy": stats.borrowed_tokens, "waiting": stats.tasks_waiting})(
                scope, receive, send
            )
            return
        await app(scope, receive, send)

    return probe


def _serve(app: FastAPI) -> tuple[uvicorn.Server, threading.Thread, str]:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    host, port = sock.getsockname()
    server = uvicorn.Server(uvicorn.Config(_with_thread_probe(app), log_level="warning", lifespan="on"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    _until(lambda: server.started, "the server started")
    return server, thread, f"http://{host}:{port}"


@pytest.fixture
def serve(pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Server]]:
    """``serve(threads=, pool=, total=, per_user=, wait=, pool_timeout=)``: the app with those settings,
    running; users p1 (partner), x, y, z, w (preparers) of firm-a and b (partner) of firm-b, each
    with a token that has already authenticated once (so the admission counts know its user)."""
    engine = make_engine(pg_url)
    Base.metadata.drop_all(engine)
    init_db(engine)
    factory = make_session_factory(engine)
    with factory.begin() as s:
        s.add_all([Tenant(id="firm-a", name="Firm A"), Tenant(id="firm-b", name="Firm B")])
        s.flush()
        s.add(Client(id="a-client", tenant_id="firm-a", name="A Client", jurisdiction="in"))
    holds = Holds()
    pauses = Pauses()
    form = FormWithPause(pauses)
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), form)
    token_user = api_module._token_user

    def token_user_then_hold(s: Session, authorization: str) -> User:  # the "checked" point
        user = token_user(s, authorization)
        holds.at(f"checked:{authorization.partition(' ')[2]}")
        return user

    monkeypatch.setattr(api_module, "_token_user", token_user_then_hold)
    running: list[tuple[uvicorn.Server, threading.Thread]] = []

    def start(
        *,
        threads: int,
        pool: int,
        total: int,
        per_user: int,
        wait: float = TIMEOUT,
        pool_timeout: float = POOL_TIMEOUT,
    ) -> Server:
        settings = make_settings(
            tmp_path,
            DATABASE_URL=pg_url,
            LODGR_API_THREADS=str(threads),
            LODGR_DB_POOL_SIZE=str(pool),
            LODGR_DB_POOL_TIMEOUT_SECONDS=str(pool_timeout),
            LODGR_API_MAX_REQUESTS=str(total),
            LODGR_API_MAX_REQUESTS_PER_USER=str(per_user),
            LODGR_API_ADMISSION_WAIT_SECONDS=str(wait),
        )
        app = create_app(settings)

        def session(request: Request) -> Iterator[Session]:  # app.api._session, with "held"
            with request.app.state.factory.begin() as s:
                try:
                    yield s
                finally:
                    race = request.headers.get(RACE)
                    if race is not None:
                        holds.at(race)

        app.dependency_overrides[api_module._session] = session
        srv = Server(PG(engine, factory, settings, pauses, form), app, holds)
        for name, role, number, tenant in [
            ("p1", Role.PARTNER, "990001", "firm-a"),
            ("x", Role.PREPARER, None, "firm-a"),
            ("y", Role.PREPARER, None, "firm-a"),
            ("z", Role.PREPARER, None, "firm-a"),
            ("w", Role.PREPARER, None, "firm-a"),
            ("b", Role.PARTNER, "990009", "firm-b"),
        ]:
            srv.ids[name] = srv.pg.user(role, number, tenant)
            srv.token(name, name)
        server, thread, srv.url = _serve(app)
        running.append((server, thread))
        for name in list(srv.tokens):
            assert srv.request(name, "GET", "/api/me").status_code == 200
        return srv

    yield start
    holds.release_all()
    pauses.release_all()
    for server, thread in running:
        server.should_exit = True
        thread.join(TIMEOUT)
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_requests_holding_connections_while_queued_for_a_thread_do_not_stall_another_firm(
    serve: Callable[..., Server],
) -> None:
    """4 worker threads, 2 connections. Two requests of firm-a hold a thread and a connection each
    (token checked, endpoint not run yet); four uploads of firm-a and a request of firm-b follow.
    Before ISS-0051, two uploads took the last two threads and blocked in a pool checkout, the other
    two queued for a thread ahead of the held requests' next step, so when the held requests went
    on, the threads they gave back went to those two uploads, which blocked in a checkout too, and
    nothing moved until a checkout timed out (500): firm-b waited for the pool timeout. Now the
    uploads and firm-b's request wait for a turn on the event loop, holding nothing, and every
    request is answered as soon as the held ones go on."""
    s = serve(threads=4, pool=2, total=2, per_user=2)
    for who in ("x", "y"):
        s.holds.arm(f"checked:{s.tokens[who]}")
    held = [Racer(who, lambda who=who: s.request(who, "GET", "/api/me")) for who in ("x", "y")]
    for who in ("x", "y"):
        s.holds.until_there(f"checked:{s.tokens[who]}", 1)
    assert s.checked_out() == 2
    uploads = [Racer(who, lambda who=who: s.upload(who)) for who in ("z", "z", "w", "w")]
    # Parked: waiting for a turn, holding nothing (ISS-0051), or, without admission, two blocked in
    # a checkout on the last two threads and two waiting for a thread.
    _until(
        lambda: s.waiting_for_a_turn() == 4 or s.threads() == {"busy": 4, "waiting": 2},
        "the uploads were parked",
    )
    bystander = Racer("b", lambda: s.timed("b", "GET", "/api/me"))
    _until(
        lambda: s.waiting_for_a_turn() == 5 or s.threads()["waiting"] == 3,
        "firm-b's request was parked",
    )

    for who in ("x", "y"):
        s.holds.release(f"checked:{s.tokens[who]}")
    assert [r.done().value.status_code for r in held] == [200, 200]
    assert [r.done().value.status_code for r in uploads] == [201] * 4, [r.value.text for r in uploads]
    answer, took = bystander.done().value
    assert answer.status_code == 200, answer.text
    assert answer.json()["tenant_id"] == "firm-b"
    assert took < POOL_TIMEOUT, f"firm-b's request took {took:.1f}s: it waited for a pool timeout"


def _later_until_refused(s: Server, who: str, waiting: int, room: int) -> tuple[list[Racer], httpx.Response]:
    """``who`` sends GET /api/me one at a time: each of the first ``room`` must be seen waiting for
    the lock (``waiting`` backends wait already), the next one must be answered 429 at once."""
    queued = []
    for _ in range(room):
        racer = Racer("later", lambda: s.request(who, "GET", "/api/me"))
        waiting += 1
        assert _until_waiting_for_locks(s.pg.engine, waiting, racer), (
            f"answered {racer.done().value.status_code} instead of queueing behind the change"
        )
        queued.append(racer)
    return queued, s.request(who, "GET", "/api/me")


def _assert_refused_at_once(answer: httpx.Response, status: int) -> None:
    assert answer.status_code == status, answer.text
    assert answer.headers["retry-after"] == "1"
    assert "Retry-After" in answer.json()["detail"]


@pytest.mark.parametrize("change", ["demote", "revoke", "revoke-self"])
def test_one_users_requests_queued_behind_their_role_change_or_revocation_do_not_stall_another_firm(
    serve: Callable[..., Server], change: str
) -> None:
    """x's request A holds x's shared lock (token checked, still open); p1 demotes x to viewer, or
    revokes x's token (or x revokes it with their other token), and waits for A. x keeps sending
    requests with that token: they queue behind the change on the lock, each holding a thread and a
    connection, until x's share (3) is full; the next is refused at once with 429. firm-b's request,
    sent while all of that is still held, is answered 200 at once. Before ISS-0051, x's queued
    requests took every thread and connection and firm-b waited for a pool timeout. Then A
    finishes, the change commits, x's queued requests get what a fresh request gets (ISS-0050)."""
    s = serve(threads=6, pool=5, total=5, per_user=3)
    s.token("x2", "x")
    assert s.request("x2", "GET", "/api/me").status_code == 200  # known as x's from now on

    s.holds.arm(f"checked:{s.tokens['x']}")
    a = Racer("A", lambda: s.request("x", "GET", "/api/me"))
    s.holds.until_there(f"checked:{s.tokens['x']}", 1)
    revoked = s.token_ids["x"]
    if change == "demote":
        c = Racer("C", lambda: s.request("p1", "PATCH", f"/api/users/{s.ids['x']}", {"role": "viewer"}))
    else:
        actor = "p1" if change == "revoke" else "x2"
        c = Racer("C", lambda: s.request(actor, "DELETE", f"/api/tokens/{revoked}"))
    assert _until_waiting_for_locks(s.pg.engine, 1, c), "the change never waited for request A"
    room = 1 if change == "revoke-self" else 2  # x's share less A (and less the change, if x's)
    queued, refused = _later_until_refused(s, "x", waiting=1, room=room)
    _assert_refused_at_once(refused, 429)

    answer, took = s.timed("b", "GET", "/api/me")
    assert answer.status_code == 200, answer.text
    assert answer.json()["tenant_id"] == "firm-b"
    assert took < POOL_TIMEOUT, f"firm-b's request took {took:.1f}s: it waited for a pool timeout"

    s.holds.release(f"checked:{s.tokens['x']}")
    assert a.done().value.status_code == 200, a.value.text
    assert c.done().value.status_code == (200 if change == "demote" else 204), c.value.text
    later = [r.done().value for r in queued]
    if change == "demote":
        assert [(r.status_code, r.json()["role"]) for r in later] == [(200, "viewer")] * room
    else:
        assert [r.status_code for r in later] == [401] * room
    with s.pg.factory() as db:
        assert db.get_one(User, s.ids["x"]).role == ("viewer" if change == "demote" else "preparer")
        assert (db.get_one(ApiToken, revoked).revoked_at is not None) == (change != "demote")
        actions = db.scalars(select(AuditEvent.action).order_by(AuditEvent.seq)).all()
    assert actions[-1] == ("user.role_changed" if change == "demote" else "token.revoked")
    s.pg.chain_ok()


def test_one_user_gets_429_beyond_their_share_and_other_users_do_not(serve: Callable[..., Server]) -> None:
    """x has 8 requests in flight (each holding a thread and a connection, token checked). x's 9th
    is refused at once, 429 with Retry-After, and does nothing (no task, no connection taken),
    whichever of x's tokens it is sent with once that token is known: a token already used, and a
    token just issued through the API and never used. A token of x's the server has not yet seen
    authenticate is counted on its own until it has, then as x's. Another user of the same firm is
    served as usual meanwhile; once x's requests finish, x is too."""
    s = serve(threads=12, pool=10, total=10, per_user=8)
    task = {"task_type": "reconcile.requested", "payload": VALID_PAYLOADS["reconcile.requested"]}
    s.token("x2", "x")
    assert s.request("x2", "GET", "/api/me").status_code == 200
    minted = s.request("x", "POST", f"/api/users/{s.ids['x']}/tokens", {"label": "new"})
    assert minted.status_code == 201, minted.text
    s.tokens["minted"] = minted.json()["token"]
    s.token("unseen", "x")  # issued outside the API, never used
    tasks = s.tasks()

    s.holds.arm(f"checked:{s.tokens['x']}")
    held = [Racer(f"x{i}", lambda: s.request("x", "GET", "/api/me")) for i in range(8)]
    s.holds.until_there(f"checked:{s.tokens['x']}", 8)
    assert s.checked_out() == 8

    for token in ("x", "x2", "minted"):
        _assert_refused_at_once(s.request(token, "POST", "/api/tasks", task), 429)
    assert s.checked_out() == 8  # refused before taking a connection
    assert s.tasks() == tasks  # nothing done
    assert s.request("unseen", "GET", "/api/me").status_code == 200  # counted apart, until now
    _assert_refused_at_once(s.request("unseen", "GET", "/api/me"), 429)  # x's from now on

    assert s.request("y", "GET", "/api/me").status_code == 200
    assert s.request("y", "POST", "/api/tasks", task).status_code == 202

    s.holds.release(f"checked:{s.tokens['x']}")
    assert [r.done().value.status_code for r in held] == [200] * 8
    assert s.request("x", "POST", "/api/tasks", task).status_code == 202
    assert s.tasks() == tasks + 2


def test_writes_queued_on_one_return_leave_another_firm_answered_or_refused_at_once(
    serve: Callable[..., Server],
) -> None:
    """x's dry run of a return holds the return's row lock (written, transaction still open); y and
    z dry-run the same return and queue on the row lock, each holding a thread and a connection,
    until the server's capacity (4) is full. firm-b's request then waits for a turn holding nothing
    and, none coming within the admission wait, is refused with 503 and Retry-After, long before a
    pool timeout; nothing answers 500. Once x's dry run commits, the queue drains (every dry run
    201) and firm-b is served."""
    s = serve(threads=5, pool=4, total=4, per_user=2, wait=0.5)
    return_id = s.pg.draft(s.ids["x"])
    version = s.pg.ret(return_id).version
    url, body = f"/api/returns/{return_id}/dry-run", {"version": version}

    s.holds.arm("A")
    a = Racer("A", lambda: s.request("x", "POST", url, body, hold="A"))
    s.holds.until_there("A", 1)
    queued = []
    for n, who in enumerate(("y", "y", "z"), start=1):
        racer = Racer(who, lambda who=who: s.request(who, "POST", url, body))
        assert _until_waiting_for_locks(s.pg.engine, n, racer), "the dry run never queued on the return"
        queued.append(racer)

    answer, took = s.timed("b", "GET", "/api/me")
    _assert_refused_at_once(answer, 503)
    assert took < POOL_TIMEOUT, f"firm-b's request took {took:.1f}s"

    s.holds.release("A")
    assert [r.done().value.status_code for r in (a, *queued)] == [201] * 4
    assert s.request("b", "GET", "/api/me").status_code == 200
    s.pg.chain_ok()


def test_no_connection_within_the_pool_timeout_is_503_not_500(serve: Callable[..., Server]) -> None:
    """The pool's connections are taken outside the API's admission; a request then waits the pool
    timeout for a connection and is answered 503 with Retry-After (it was a 500 before). Two turns
    and two connections: the fewest there can be (ISS-0053)."""
    s = serve(threads=3, pool=2, total=2, per_user=1, pool_timeout=0.2)
    engine: Engine = s.app.state.factory.kw["bind"]
    with engine.connect(), engine.connect():
        answer = s.request("x", "GET", "/api/me")
    _assert_refused_at_once(answer, 503)
    assert answer.json()["detail"].startswith("the database is busy")
    assert s.request("x", "GET", "/api/me").status_code == 200


def test_wrong_bodies_of_one_user_do_not_keep_the_event_loop_from_another_firm(
    serve: Callable[..., Server],
) -> None:
    """ISS-0117. x sends eight wrong profiles at once, as many as one user may, and firm-b asks meanwhile. Every error
    of a body is made on the server's one event loop, which firm-b's request needs as well: eight times 100,000 errors
    kept it for seconds. What is measured is the loop's own processor time, which a busy machine does not change, and
    it is compared with that of eight valid profiles as long as the wrong ones."""
    s = serve(threads=12, pool=10, total=10, per_user=8)

    @s.app.get("/_test/loop")
    async def loop_time() -> float:
        return time.thread_time()  # of the thread that runs the loop, as this route is async

    def put(profile: dict[str, Any]) -> httpx.Response:
        return s.request("x", "PUT", "/api/clients/a-client/profile", {"profile": profile})

    def spent(item: Any, status: int) -> float:
        profile = {f"k{i}": [item] * 1000 for i in range(25)}
        before = httpx.get(f"{s.url}/_test/loop").json()
        sent = [Racer("x", lambda: put(profile)) for _ in range(8)]
        while any(racer.thread.is_alive() for racer in sent):
            assert s.request("b", "GET", "/api/me").status_code == 200
        assert [racer.done().value.status_code for racer in sent] == [status] * 8
        return float(httpx.get(f"{s.url}/_test/loop").json() - before)

    assert put({}).status_code == 200
    valid = spent("seven", 200)
    wrong = spent(1.5, 422)
    assert wrong < 5 * valid, (
        f"the wrong profiles kept the loop for {wrong:.2f}s, valid ones for {valid:.2f}s"
    )
