"""Request admission (ISS-0051, app/admission.py) and the capacity settings, without PostgreSQL.

The counts (per caller and overall), the turn queue and every way a request can end are checked on
the Admission and its middleware directly; the app's use of them (429 / 503 with Retry-After, what is
exempt, which token counts as which user, an upload giving its turn back while its body streams, the
pool timeout's 503, the worker threads set at startup, the settings checks) through the API on
SQLite. tests in unit/test_capacity_postgres.py show the stalls themselves on PostgreSQL. ISS-0053
(a turn once the body has arrived, the body timeout, the unidentified callers' share) and ISS-0054
(the request body's size limit) are checked the same way, through a real server where it matters.
"""

from __future__ import annotations

import asyncio
import json
import re
import select as io_select
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio.to_thread
import httpx
import pytest
import uvicorn
from conftest import make_settings
from fastapi import Request
from fastapi.testclient import TestClient
from payloads import VALID_PAYLOADS
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from starlette.datastructures import Headers
from starlette.requests import Request as StarletteRequest
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import admission, identity
from app import api as api_module
from app.__main__ import _check_config
from app.admission import ANONYMOUS, Admission, AdmissionMiddleware, Refusal, Ticket, user_key
from app.api import StartupRefused, create_app
from app.config import ConfigError, Settings, check
from app.identity import MembershipBody, Role
from app.models import Document, Task

TIMEOUT = 30.0
TASK = {"task_type": "reconcile.requested", "payload": VALID_PAYLOADS["reconcile.requested"]}


def _admit(a: Admission, key: str, digest: str | None = None) -> Ticket:
    """A ticket taken from outside any server (the turn must be free, or this raises)."""
    return asyncio.run(a.admit(key, digest))


def _counts(a: Admission) -> tuple[dict[str, int], int, int]:
    with a.lock:
        return dict(a.in_flight), a.admitted, len(a.waiters)


async def _until_waiting(a: Admission, n: int) -> None:
    """Until ``n`` requests wait for a turn (the tasks waiting run on this loop meanwhile)."""
    async with asyncio.timeout(TIMEOUT):
        while _counts(a)[2] < n:
            await asyncio.sleep(0)


def _until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.005)
    raise AssertionError(f"never: {what}")


# -- the counts --------------------------------------------------------------------------------------


def test_a_caller_beyond_their_share_is_refused_at_once_and_others_are_not() -> None:
    a = Admission(total=5, per_caller=2, wait_seconds=0)
    tickets = [_admit(a, "user:x"), _admit(a, "user:x")]
    with pytest.raises(Refusal) as refused:
        _admit(a, "user:x")
    assert refused.value.status_code == 429
    assert refused.value.headers == {"Retry-After": "1"}
    assert "at most 2" in refused.value.detail
    other = _admit(a, "user:y")
    assert _counts(a) == ({"user:x": 2, "user:y": 1}, 3, 0)
    for t in (*tickets, other):
        t.close()
    assert _counts(a) == ({}, 0, 0)


def test_beyond_the_total_a_request_is_refused_at_once_when_it_may_not_wait() -> None:
    a = Admission(total=1, per_caller=1, wait_seconds=0)
    first = _admit(a, "user:x")
    with pytest.raises(Refusal) as refused:
        _admit(a, "user:y")
    assert (refused.value.status_code, refused.value.headers) == (503, {"Retry-After": "1"})
    assert _counts(a) == ({"user:x": 1}, 1, 0)  # the refused request left nothing behind
    first.close()
    assert _counts(a) == ({}, 0, 0)


def test_requests_beyond_the_total_wait_for_a_turn_first_come_first_served() -> None:
    async def run() -> list[str]:
        a = Admission(total=1, per_caller=3, wait_seconds=TIMEOUT)
        first = await a.admit("user:x", None)
        order: list[str] = []

        async def wait(key: str) -> None:
            ticket = await a.admit(key, None)
            order.append(key)
            ticket.close()

        waiting = [asyncio.create_task(wait(k)) for k in ("user:y", "user:z", "user:x")]
        await _until_waiting(a, 3)
        assert _counts(a) == ({"user:x": 2, "user:y": 1, "user:z": 1}, 1, 3)
        first.close()  # the turn passes on, never freed while anyone waits
        await asyncio.gather(*waiting)
        assert _counts(a) == ({}, 0, 0)
        return order

    assert asyncio.run(run()) == ["user:y", "user:z", "user:x"]


def test_a_request_that_waits_too_long_for_a_turn_gets_503_and_leaves_nothing_behind() -> None:
    async def run() -> None:
        a = Admission(total=1, per_caller=1, wait_seconds=0.01)
        first = await a.admit("user:x", None)
        with pytest.raises(Refusal) as refused:
            await a.admit("user:y", None)
        assert refused.value.status_code == 503
        assert _counts(a) == ({"user:x": 1}, 1, 0)
        first.close()
        assert _counts(a) == ({}, 0, 0)

    asyncio.run(run())


@pytest.mark.parametrize("granted", [False, True])
def test_a_request_cancelled_while_it_waits_for_a_turn_leaves_nothing_behind(granted: bool) -> None:
    """Cancelled (the server shutting down) before its turn came, or just after it was passed the
    turn but before it ran: either way the turn and its count are given back."""

    async def run() -> None:
        a = Admission(total=1, per_caller=1, wait_seconds=TIMEOUT)
        first = await a.admit("user:x", None)
        waiting = asyncio.create_task(a.admit("user:y", None))
        await _until_waiting(a, 1)
        if granted:
            first.close()  # the turn is passed to the waiter, which has not run yet
            assert _counts(a) == ({"user:y": 1}, 1, 0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        if not granted:
            first.close()
        assert _counts(a) == ({}, 0, 0)
        assert (await a.admit("user:z", None)).holds_turn

    asyncio.run(run())


def test_a_turn_passes_to_a_request_waiting_on_another_event_loop() -> None:
    """The counts are shared by requests on any loop and thread (the tests' clients run a loop per
    request): the turn given back in one thread wakes the waiter in another."""
    a = Admission(total=1, per_caller=1, wait_seconds=TIMEOUT)
    first = _admit(a, "user:x")
    got: list[Ticket] = []
    waiter = threading.Thread(target=lambda: got.append(_admit(a, "user:y")))
    waiter.start()
    _until(lambda: _counts(a)[2] == 1, "the second request waited")
    first.close()
    waiter.join(TIMEOUT)
    assert got and got[0].holds_turn
    got[0].close()
    assert _counts(a) == ({}, 0, 0)


def test_callers_are_users_once_their_token_is_known_and_tokens_until_then() -> None:
    a = Admission(total=9, per_caller=9, wait_seconds=0)
    token, other = identity.new_token(), identity.new_token()
    digest = identity.hash_token(token)
    assert a.caller(f"Bearer {token}", "firm-a") == (f"token:{digest}", digest)
    assert a.caller(f"bearer  {token} ", None) == (f"token:{digest}", digest)  # as app.api parses it
    assert a.caller(None, "firm-a") == ("tenant:firm-a", None)
    assert a.caller(None, None) == (ANONYMOUS, None)
    assert a.caller("Basic abc", "firm-a") == (ANONYMOUS, None)

    ticket = _admit(a, f"token:{digest}", digest)
    ticket.identify("u1")  # authenticated: this request, and the token from now on, are u1's
    assert _counts(a)[0] == {"user:u1": 1}
    assert a.caller(f"Bearer {token}", None) == (user_key("u1"), digest)
    ticket.identify("u1")
    assert _counts(a)[0] == {"user:u1": 1}
    ticket.close()

    a.learn(other, "u1")  # issued through the API: u1's before its first use
    assert a.caller(f"Bearer {other}", None)[0] == "user:u1"
    a.forget(identity.hash_token(other))  # revoked
    assert a.caller(f"Bearer {other}", None)[0] == f"token:{identity.hash_token(other)}"


def test_known_tokens_are_bounded_least_recently_used_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admission, "KNOWN_TOKENS_MAX", 2)
    a = Admission(total=1, per_caller=1, wait_seconds=0)
    t1, t2, t3 = (identity.new_token() for _ in range(3))
    a.learn(t1, "u1")
    a.learn(t2, "u2")
    assert a.caller(f"Bearer {t1}", None)[0] == "user:u1"  # used: now the most recent
    a.learn(t3, "u3")
    assert [a.caller(f"Bearer {t}", None)[0].split(":")[0] for t in (t1, t2, t3)] == ["user", "token", "user"]


# -- the middleware: every way a request ends gives its turn back --------------------------------------


def _scope(path: str = "/api/me", authorization: str | None = "Bearer t") -> Scope:
    headers = [(b"authorization", authorization.encode())] if authorization else []
    return {"type": "http", "method": "GET", "path": path, "headers": headers}


async def _receive() -> Message:
    return {"type": "http.disconnect"}


def _run(app: Callable[[Scope, Receive, Send], Any], scope: Scope, a: Admission) -> list[Message]:
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(AdmissionMiddleware(app, a)(scope, _receive, send))
    return sent


def test_a_streaming_response_holds_its_turn_until_its_last_chunk_is_sent() -> None:
    a = Admission(total=1, per_caller=1, wait_seconds=0)
    seen: list[tuple[dict[str, int], int, int]] = []

    async def streaming(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for chunk in (b"a", b"b"):
            seen.append(_counts(a))
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b""})

    _run(streaming, _scope(), a)
    key = f"token:{identity.hash_token('t')}"
    assert seen == [({key: 1}, 1, 0)] * 2
    assert _counts(a) == ({}, 0, 0)


@pytest.mark.parametrize("ending", ["error", "disconnect", "cancelled"])
def test_a_request_ending_in_an_error_a_disconnect_or_cancelled_gives_its_turn_back(ending: str) -> None:
    a = Admission(total=1, per_caller=1, wait_seconds=0)

    async def failing(scope: Scope, receive: Receive, send: Send) -> None:
        assert _counts(a)[1] == 1
        if ending == "error":
            raise RuntimeError("the endpoint failed")
        if ending == "disconnect":
            raise OSError("the client went away while the response was sent")
        raise asyncio.CancelledError

    expected = {"error": RuntimeError, "disconnect": OSError, "cancelled": asyncio.CancelledError}[ending]
    with pytest.raises(expected):
        _run(failing, _scope(), a)
    assert _counts(a) == ({}, 0, 0)


def test_exempt_routes_and_other_protocols_are_never_counted_or_refused() -> None:
    a = Admission(total=1, per_caller=1, wait_seconds=0)
    full = _admit(a, ANONYMOUS)
    reached: list[str] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append(scope["path"])
        assert admission.SCOPE_KEY not in scope

    for path in sorted(admission.EXEMPT_PATHS):
        _run(app, _scope(path, None), a)
    _run(app, {**_scope("/api/me", None), "type": "websocket"}, a)
    assert reached == [*sorted(admission.EXEMPT_PATHS), "/api/me"]
    refused = _run(app, _scope("/api/me", None), a)  # the same caller on a counted route
    assert refused[0]["status"] == 429
    assert (b"retry-after", b"1") in refused[0]["headers"]
    full.close()


# -- through the API, on SQLite ----------------------------------------------------------------------


def _partner(factory: sessionmaker[Session], tenant: str, number: str) -> tuple[str, str]:
    with factory.begin() as s:
        user = identity.create_user(
            s,
            tenant_id=tenant,
            name="Partner (synthetic)",
            role=Role.PARTNER,
            membership_body=MembershipBody.ICAI,
            membership_number=number,
            client_id=None,
            actor="test",
        )
        return user.id, identity.issue_token(s, user, label=None, actor="test").token


def _app(tmp_path: Path, factory: sessionmaker[Session], **env: str) -> Any:
    del factory  # the firms exist first
    return create_app(make_settings(tmp_path, **env))


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _assert_refused(answer: httpx.Response, status: int) -> None:
    assert answer.status_code == status, answer.text
    assert answer.headers["retry-after"] == "1"
    assert "after Retry-After seconds" in answer.json()["detail"]


def test_the_api_answers_429_for_a_user_beyond_their_share_and_does_nothing(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    app = _app(tmp_path, factory, LODGR_API_MAX_REQUESTS_PER_USER="2", LODGR_API_MAX_REQUESTS="4")
    a: Admission = app.state.admission
    pa, ta = _partner(factory, "firm-a", "990001")
    _, tb = _partner(factory, "firm-b", "990002")
    api = TestClient(app)
    assert api.get("/api/me", headers=_bearer(ta)).status_code == 200  # ta now known as pa's
    minted = api.post(f"/api/users/{pa}/tokens", headers=_bearer(ta), json={"label": "second"})
    assert minted.status_code == 201
    second = minted.json()["token"]

    in_flight = [_admit(a, user_key(pa)), _admit(a, user_key(pa))]
    for token in (ta, second):
        _assert_refused(api.post("/api/tasks", headers=_bearer(token), json=TASK), 429)
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(Task)) == 0
    assert api.get("/healthz").status_code == 200  # exempt
    assert api.get("/api/openapi.json").status_code == 200
    assert api.get("/api/me", headers=_bearer(tb)).status_code == 200  # another user, another firm
    for t in in_flight:
        t.close()
    assert api.post("/api/tasks", headers=_bearer(second), json=TASK).status_code == 202

    revoked = api.delete(f"/api/tokens/{minted.json()['token_id']}", headers=_bearer(ta))
    assert revoked.status_code == 204
    assert a.caller(f"Bearer {second}", None)[0].startswith("token:")  # no longer counted as pa's
    assert _counts(a) == ({}, 0, 0)


def test_the_header_path_is_counted_per_firm(tmp_path: Path, factory: sessionmaker[Session]) -> None:
    # 4 turns: the header path is not identified as a user, so it has 2 of them in all (ISS-0053).
    app = _app(tmp_path, factory, LODGR_API_MAX_REQUESTS_PER_USER="1", LODGR_API_MAX_REQUESTS="4")
    full = _admit(app.state.admission, "tenant:firm-a")
    api = TestClient(app)
    _assert_refused(api.get("/api/clients/a-client/documents", headers={"X-Lodgr-Tenant": "firm-a"}), 429)
    assert api.get("/api/clients/b-client/documents", headers={"X-Lodgr-Tenant": "firm-b"}).json() == []
    full.close()


def test_a_request_that_fails_inside_the_app_gives_its_turn_back(
    tmp_path: Path, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _app(tmp_path, factory)
    _, ta = _partner(factory, "firm-a", "990001")

    def broken(*_: Any) -> None:
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr("app.api.returns.list_returns", broken)
    answer = TestClient(app, raise_server_exceptions=False).get("/api/returns", headers=_bearer(ta))
    assert answer.status_code == 500
    assert _counts(app.state.admission) == ({}, 0, 0)


class _HeldBody:
    """A multipart upload body that stops after its first chunk until the test lets it go on."""

    def __init__(self) -> None:
        request = httpx.Request(
            "POST", "http://t/", files={"file": ("ledger.csv", b"date,amount\n2026-04-01,1.00\n", "text/csv")}
        )
        self.content_type = request.headers["content-type"]
        self.body = request.read()
        self.go = threading.Event()

    def __iter__(self) -> Iterator[bytes]:
        yield self.body[:10]
        assert self.go.wait(TIMEOUT)
        yield self.body[10:]


def _upload(app: Any, token: str, body: _HeldBody) -> httpx.Response:
    client = TestClient(app, raise_server_exceptions=False)  # its own loop: the body may block it
    return client.post(
        "/api/clients/a-client/documents",
        headers={**_bearer(token), "Content-Type": body.content_type},
        content=iter(body),
    )


@pytest.mark.parametrize("turn_comes", [True, False])
def test_an_upload_gives_its_turn_back_while_its_body_streams(
    tmp_path: Path, factory: sessionmaker[Session], turn_comes: bool
) -> None:
    """With two turns (the fewest there can be, ISS-0053): once authorised, an upload gives its turn
    back while its body streams (another request is served meanwhile) and still counts against its
    user; it then waits for a turn before it is recorded: recorded (201) when one comes, else 503
    with Retry-After and nothing stored."""
    app = _app(
        tmp_path,
        factory,
        LODGR_API_MAX_REQUESTS="2",
        LODGR_API_MAX_REQUESTS_PER_USER="1",
        LODGR_API_ADMISSION_WAIT_SECONDS=str(TIMEOUT if turn_comes else 0),
    )
    a: Admission = app.state.admission
    pa, ta = _partner(factory, "firm-a", "990001")
    _, tb = _partner(factory, "firm-b", "990002")
    body = _HeldBody()
    answers: list[httpx.Response] = []
    uploading = threading.Thread(target=lambda: answers.append(_upload(app, ta, body)))
    uploading.start()
    _until(lambda: _counts(a) == ({user_key(pa): 1}, 0, 0), "the upload gave its turn back")

    assert TestClient(app).get("/api/me", headers=_bearer(tb)).status_code == 200
    others = [_admit(a, "user:o1"), _admit(a, "user:o2")]  # both turns, taken while the body streams
    body.go.set()
    if turn_comes:
        _until(lambda: _counts(a)[2] == 1, "the upload waited for a turn again")
        others[0].close()
    uploading.join(TIMEOUT)
    for other in others[int(turn_comes) :]:
        other.close()

    assert len(answers) == 1
    with factory() as s:
        stored = s.scalar(select(func.count()).select_from(Document))
    if turn_comes:
        assert answers[0].status_code == 201, answers[0].text
        assert stored == 1
    else:
        _assert_refused(answers[0], 503)
        assert stored == 0
    assert _counts(a) == ({}, 0, 0)


@contextmanager
def _serving(app: ASGIApp, http: str = "auto") -> Iterator[str]:
    """``app`` under a real uvicorn server, in-process, on one event loop: its base URL. (The
    TestClient returns an answer only once the app has returned, which hides what happens to a
    request after its answer is sent.) ``http``: uvicorn's HTTP implementation (auto: httptools)."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    host, port = sock.getsockname()
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="on", http=http))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    _until(lambda: server.started, "the server started")
    try:
        yield f"http://{host}:{port}"
    finally:
        server.should_exit = True
        thread.join(TIMEOUT)


@dataclass(eq=False)
class _Exchange:
    """One request of one test client, and whether its answer has been sent in full."""

    client: str
    seq: int
    answered: bool = False


_EXCHANGE: ContextVar[_Exchange | None] = ContextVar("exchange", default=None)
_CLIENT = "X-Test-Client"


def test_a_user_with_exactly_their_share_in_flight_is_never_refused(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    """ISS-0052: 8 clients of one user (their share, LODGR_API_MAX_REQUESTS_PER_USER) each send their
    next request as soon as they have the answer to the previous one, so the user never has more
    than 8 requests outstanding: none is refused.

    Before, a request's transaction committed after its answer was sent, and the request counted
    against the share until then, so a client's next request could find the previous one still
    counted (429). To make that certain rather than likely, the app's commits are held, when they
    come after their request's answer has been sent, until every client's first request and that
    client's next request have reached the server: the first client to send its second request then
    finds all 8 first requests still counted. A commit that comes before the answer, as it must, is
    never held."""
    app = _app(tmp_path, factory)
    _, ta = _partner(factory, "firm-a", "990001")
    assert TestClient(app).get("/api/me", headers=_bearer(ta)).status_code == 200  # ta known as the user's
    per_user = app.state.settings.api_max_requests_per_user
    rounds = 25
    arrived: dict[str, int] = {}
    finished: set[str] = set()  # clients that have sent all their requests
    cond = threading.Condition()

    async def marking(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        client = Headers(scope=scope)[_CLIENT]
        with cond:
            arrived[client] = arrived.get(client, 0) + 1
            exchange = _Exchange(client, arrived[client])
            cond.notify_all()
        _EXCHANGE.set(exchange)  # seen by the request's worker threads (anyio copies the context)

        async def send_marking(message: Message) -> None:
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                exchange.answered = True

        await app(scope, receive, send_marking)

    def hold_a_commit_after_its_answer(_conn: Any) -> None:
        exchange = _EXCHANGE.get()
        if exchange is not None and exchange.answered:
            with cond:
                cond.wait_for(
                    lambda: (
                        len(arrived) == per_user
                        and (exchange.client in finished or arrived[exchange.client] > exchange.seq)
                    ),
                    TIMEOUT,
                )

    engine: Engine = app.state.factory.kw["bind"]
    event.listen(engine, "commit", hold_a_commit_after_its_answer)
    statuses: list[int] = []

    def client(name: str) -> None:
        with httpx.Client(base_url=url, headers={**_bearer(ta), _CLIENT: name}, timeout=TIMEOUT) as c:
            for _ in range(rounds):
                statuses.append(c.get("/api/me").status_code)
        with cond:
            finished.add(name)
            cond.notify_all()

    with _serving(marking) as url:
        clients = [threading.Thread(target=client, args=(f"c{i}",)) for i in range(per_user)]
        for t in clients:
            t.start()
        for t in clients:
            t.join(TIMEOUT)
    assert len(statuses) == per_user * rounds
    assert {s: statuses.count(s) for s in set(statuses)} == {200: per_user * rounds}
    assert _counts(app.state.admission) == ({}, 0, 0)


def test_no_connection_within_the_pool_timeout_is_503(tmp_path: Path, factory: sessionmaker[Session]) -> None:
    app = _app(
        tmp_path,
        factory,
        LODGR_DB_POOL_SIZE="2",
        LODGR_DB_POOL_TIMEOUT_SECONDS="0.1",
        LODGR_API_THREADS="3",
        LODGR_API_MAX_REQUESTS="2",  # the fewest there can be (ISS-0053)
        LODGR_API_MAX_REQUESTS_PER_USER="1",
    )
    _, ta = _partner(factory, "firm-a", "990001")
    engine: Engine = app.state.factory.kw["bind"]
    api = TestClient(app)
    with engine.connect(), engine.connect():  # the pool's connections, taken outside the API
        answer = api.get("/api/me", headers=_bearer(ta))
    _assert_refused(answer, 503)
    assert answer.json()["detail"].startswith("the database is busy")
    assert api.get("/api/me", headers=_bearer(ta)).status_code == 200
    assert _counts(app.state.admission) == ({}, 0, 0)


def test_the_worker_threads_are_set_when_the_app_starts(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    app = _app(
        tmp_path,
        factory,
        LODGR_API_THREADS="7",
        LODGR_API_MAX_REQUESTS="6",
        LODGR_API_MAX_REQUESTS_PER_USER="4",
    )
    with TestClient(app) as api:
        assert api.portal.call(lambda: anyio.to_thread.current_default_thread_limiter().total_tokens) == 7


# -- the settings -------------------------------------------------------------------------------------


def test_the_capacity_settings_default_to_what_check_config_documents(settings: Settings) -> None:
    assert (
        settings.db_pool_size,
        settings.db_pool_timeout_seconds,
        settings.api_threads,
        settings.api_max_requests,
        settings.api_max_requests_per_user,
        settings.api_admission_wait_seconds,
    ) == (20, 10.0, 40, 20, 8, 5.0)
    assert check(settings) == []


INCONSISTENT = {
    "over_the_pool": (
        {"LODGR_API_MAX_REQUESTS": "21"},
        "LODGR_API_MAX_REQUESTS (21) must not exceed LODGR_DB_POOL_SIZE (20)",
    ),
    "not_below_the_threads": (
        {"LODGR_API_THREADS": "20"},
        "LODGR_API_MAX_REQUESTS (20) must be less than LODGR_API_THREADS (20)",
    ),
    "per_user_over_the_total": (
        {"LODGR_API_MAX_REQUESTS_PER_USER": "21"},
        "LODGR_API_MAX_REQUESTS_PER_USER (21) must not exceed LODGR_API_MAX_REQUESTS (20)",
    ),
    "no_pool": ({"LODGR_DB_POOL_SIZE": "0", "LODGR_API_MAX_REQUESTS": "0"}, "LODGR_DB_POOL_SIZE must be at least 1"),
    "no_per_user": ({"LODGR_API_MAX_REQUESTS_PER_USER": "0"}, "LODGR_API_MAX_REQUESTS_PER_USER must be at least 1"),
    "one_thread": ({"LODGR_API_THREADS": "1", "LODGR_API_MAX_REQUESTS": "1"}, "LODGR_API_THREADS must be at least 2"),
    "no_pool_timeout": ({"LODGR_DB_POOL_TIMEOUT_SECONDS": "0"}, "LODGR_DB_POOL_TIMEOUT_SECONDS must be more than 0"),
    "negative_wait": ({"LODGR_API_ADMISSION_WAIT_SECONDS": "-1"}, "LODGR_API_ADMISSION_WAIT_SECONDS must be 0 or more"),
}  # fmt: skip


@pytest.mark.parametrize("case", list(INCONSISTENT))
def test_inconsistent_capacity_settings_are_refused_at_startup(tmp_path: Path, case: str) -> None:
    env, problem = INCONSISTENT[case]
    settings = make_settings(tmp_path, **env)
    assert any(p.startswith(problem) for p in check(settings)), check(settings)
    with pytest.raises(StartupRefused, match=problem.replace("(", r"\(").replace(")", r"\)")):
        create_app(settings)


@pytest.mark.parametrize("name", ["LODGR_DB_POOL_SIZE", "LODGR_API_THREADS", "LODGR_API_MAX_REQUESTS"])
def test_a_capacity_setting_that_is_not_a_number_is_a_config_error(tmp_path: Path, name: str) -> None:
    from app.config import ConfigError

    with pytest.raises(ConfigError, match=f"{name} must be a whole number"):
        make_settings(tmp_path, **{name: "many"})


def test_check_config_reports_the_capacity_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in {
        "LODGR_MODE": "test",
        "DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}",
        "LODGR_DB_POOL_SIZE": "12",
        "LODGR_DB_POOL_TIMEOUT_SECONDS": "7.5",
        "LODGR_API_THREADS": "16",
        "LODGR_API_MAX_REQUESTS": "12",
        "LODGR_API_MAX_REQUESTS_PER_USER": "4",
        "LODGR_API_ADMISSION_WAIT_SECONDS": "2",
    }.items():
        monkeypatch.setenv(key, value)
    assert _check_config() == 0
    out = capsys.readouterr().out.splitlines()
    assert "database pool: 12 connections, checkout timeout 7.5s" in out
    assert "api capacity: 16 worker threads, 12 requests at once, 4 per user, wait for a turn 2s" in out

    monkeypatch.setenv("LODGR_API_MAX_REQUESTS", "13")
    assert _check_config() == 1
    assert (
        "PROBLEM: LODGR_API_MAX_REQUESTS (13) must not exceed LODGR_DB_POOL_SIZE (12)"
        in capsys.readouterr().err
    )


# -- ISS-0053: a turn only once the body has arrived, a deadline on the body, a share for callers not
# yet identified as a user ---------------------------------------------------------------------------


def test_callers_not_yet_identified_hold_at_most_their_share_and_known_users_pass_them() -> None:
    """Unknown tokens, the tenant header and anonymous requests share one cap; a known user's request
    beyond it is admitted at once while there is a turn, and turns are still handed out first come
    first served among the requests that may take one."""

    async def run() -> list[str]:
        a = Admission(total=3, per_caller=3, wait_seconds=TIMEOUT, unidentified=1)
        unknown = await a.admit("token:d", "d")  # the share is full
        order: list[str] = []
        tickets: dict[str, Ticket] = {}

        async def wait(key: str) -> None:
            tickets[key] = await a.admit(key, None)
            order.append(key)

        waiting = [asyncio.create_task(wait(k)) for k in ("tenant:firm-a", ANONYMOUS)]
        await _until_waiting(a, 2)
        known = await a.admit("user:k", None)  # arrived later, admitted at once
        other = await a.admit("user:k2", None)
        assert _counts(a) == (
            {"token:d": 1, "tenant:firm-a": 1, ANONYMOUS: 1, "user:k": 1, "user:k2": 1},
            3,
            2,
        )
        assert a.unidentified_admitted == 1
        waiting.append(asyncio.create_task(wait("user:k3")))  # the total is full: waits too
        await _until_waiting(a, 3)

        async def served(n: int) -> None:
            async with asyncio.timeout(TIMEOUT):
                while len(order) < n:
                    await asyncio.sleep(0)

        unknown.close()  # an unidentified turn frees: the longest waiting request gets it
        await served(1)
        known.close()  # a turn frees while the share is full: the known user behind them gets it
        await served(2)
        tickets["tenant:firm-a"].close()
        await asyncio.gather(*waiting)
        assert order == ["tenant:firm-a", "user:k3", ANONYMOUS]
        for t in (other, tickets["user:k3"], tickets[ANONYMOUS]):
            t.close()
        assert _counts(a) == ({}, 0, 0)
        assert a.unidentified_admitted == 0
        return order

    asyncio.run(run())


def test_an_unidentified_request_that_authenticates_moves_its_count_and_its_turn_to_its_user() -> None:
    async def run() -> None:
        a = Admission(total=3, per_caller=2, wait_seconds=TIMEOUT, unidentified=1)
        ticket = await a.admit("token:d", "d")
        waiting = asyncio.create_task(a.admit("token:e", "e"))
        await _until_waiting(a, 1)
        ticket.identify("u1")  # its turn leaves the share: the waiting unknown token gets one
        other = await waiting
        assert _counts(a) == ({"user:u1": 1, "token:e": 1}, 2, 0)
        assert (a.unidentified_admitted, ticket.turn_unidentified, other.turn_unidentified) == (
            1,
            False,
            True,
        )
        ticket.identify("u1")  # again: nothing moves twice
        assert (_counts(a), a.unidentified_admitted) == (({"user:u1": 1, "token:e": 1}, 2, 0), 1)
        ticket.release_turn()  # an upload's body: the user's turn back, the share untouched
        assert (_counts(a)[1], a.unidentified_admitted) == (1, 1)
        await ticket.take_turn()
        assert (_counts(a)[1], a.unidentified_admitted, ticket.turn_unidentified) == (2, 1, False)

        # A token learnt (another of its requests authenticated) after this one arrived and before it
        # takes its turn: counted as the user's, and not against the share, which is full.
        late = a.enter("token:f", "f")
        with a.lock:
            a.remember_locked("f", "u2")
        await late.take_turn()
        assert (late.key, late.turn_unidentified) == ("user:u2", False)
        for t in (ticket, other, late):
            t.close()
        assert (_counts(a), a.unidentified_admitted) == (({}, 0, 0), 0)

    asyncio.run(run())


def _body_scope(headers: list[tuple[bytes, bytes]] | None = None) -> Scope:
    headers = [(b"content-length", b"9")] if headers is None else headers
    return {"type": "http", "method": "POST", "path": "/api/tasks", "headers": headers}


@pytest.mark.parametrize(
    ("headers", "waits"),
    [
        ([(b"content-length", b"9")], True),
        ([(b"transfer-encoding", b"chunked")], True),
        ([(b"content-length", b"0")], False),
        ([], False),
    ],
)
def test_only_a_request_with_a_body_takes_its_turn_after_the_door(
    headers: list[tuple[bytes, bytes]], waits: bool
) -> None:
    a = Admission(total=1, per_caller=1, wait_seconds=0)
    seen: list[bool] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(admission.ticket_of(scope).holds_turn)

    _run(app, _body_scope(headers=headers), a)
    assert seen == [not waits]
    assert _counts(a) == ({}, 0, 0)


@pytest.mark.parametrize("app_answers", [False, True])
def test_a_body_that_does_not_arrive_in_time_is_408_and_closes_the_connection(app_answers: bool) -> None:
    """The deadline is raised from ``receive``; the middleware answers it if the app does not, and
    closes the connection whatever the app answers after it."""
    a = Admission(total=1, per_caller=1, wait_seconds=0)
    seen: list[tuple[dict[str, int], int, int]] = []

    async def reading(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(_counts(a))
        try:
            await receive()
        except admission.BodyTimeout:
            if not app_answers:
                raise
            await send({"type": "http.response.start", "status": 400, "headers": []})
            await send({"type": "http.response.body", "body": b""})

    async def never() -> Message:  # the body does not come (a deadline that never fires fails the test)
        await asyncio.sleep(TIMEOUT)
        return {"type": "http.disconnect"}

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(AdmissionMiddleware(reading, a, body_timeout=0.01)(_body_scope(), never, send))
    key = f"token:{identity.hash_token('t')}"
    assert seen == [({ANONYMOUS: 1}, 0, 0)] or seen == [({key: 1}, 0, 0)]  # counted, no turn
    start = sent[0]
    headers = dict(start["headers"])
    if app_answers:
        assert (start["status"], headers[b"connection"]) == (400, b"close")
    else:
        assert start["status"] == 408
        assert (headers[b"retry-after"], headers[b"connection"]) == (b"1", b"close")
        assert b"the request body was not received in time (0.01 s)" in sent[1]["body"]
    assert _counts(a) == ({}, 0, 0)


def test_every_route_takes_its_turn_after_its_body_or_is_exempt(tmp_path: Path) -> None:
    from fastapi.routing import APIRoute

    app = create_app(make_settings(tmp_path))
    for route in app.routes:
        path = getattr(route, "path", "")
        if isinstance(route, APIRoute):
            assert route.dependant.dependencies[0].call is admission.wait_for_turn, path
        else:
            assert path in admission.EXEMPT_PATHS, path


# Through a real server (uvicorn in-process, on SQLite), with raw sockets for bodies that are slow.


def _connect(url: str) -> socket.socket:
    host, _, port = url.removeprefix("http://").partition(":")
    return socket.create_connection((host, int(port)), timeout=TIMEOUT)


def _head(method: str, path: str, headers: dict[str, str], length: int) -> bytes:
    lines = [f"{method} {path} HTTP/1.1", "Host: lodgr.test", *(f"{k}: {v}" for k, v in headers.items())]
    return "\r\n".join([*lines, f"Content-Length: {length}", "", ""]).encode()


def _answer(sock: socket.socket) -> tuple[int, dict[str, str], bytes]:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(65536)
        assert chunk, f"the connection was closed without an answer: {data!r}"
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    status, *lines = head.decode().split("\r\n")
    headers = {name.lower(): value.strip() for name, _, value in (line.partition(":") for line in lines)}
    while len(body) < int(headers.get("content-length", "0")):
        chunk = sock.recv(65536)
        assert chunk, "the connection was closed in the middle of the answer"
        body += chunk
    return int(status.split()[1]), headers, body


def _assert_closed(sock: socket.socket) -> None:
    """The server closed the connection (EOF), rather than waiting for the rest of the body."""
    assert sock.recv(1) == b""


def _json_body() -> bytes:
    return json.dumps(TASK).encode()


def _upload_body(rows: int = 20) -> tuple[str, bytes]:
    request = httpx.Request(
        "POST",
        "http://t/",
        files={"file": ("ledger.csv", b"date,amount\n2026-04-01,1.00\n" * rows, "text/csv")},
    )
    return request.headers["content-type"], request.read()


def _stored(factory: sessionmaker[Session]) -> tuple[int, int]:
    with factory() as s:
        tasks = s.scalar(select(func.count()).select_from(Task))
        documents = s.scalar(select(func.count()).select_from(Document))
    return int(tasks or 0), int(documents or 0)


def test_a_request_whose_body_is_still_arriving_holds_no_turn(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    """Four connections (two more than the server's turns) send a body route's headers with an
    unknown bearer token and one byte of a 1000-byte body, then nothing. They hold no turn: a known
    user's requests are served at once, with or without a body. Before ISS-0053 they took both turns
    and the known user got 503 after the admission wait."""
    app = _app(
        tmp_path,
        factory,
        LODGR_API_MAX_REQUESTS="2",
        LODGR_API_MAX_REQUESTS_PER_USER="2",
        LODGR_API_ADMISSION_WAIT_SECONDS="0.5",
        LODGR_API_BODY_TIMEOUT_SECONDS=str(TIMEOUT),  # never reached here
    )
    a: Admission = app.state.admission
    _, ta = _partner(factory, "firm-a", "990001")
    slow: list[socket.socket] = []
    with _serving(app) as url, httpx.Client(base_url=url, headers=_bearer(ta), timeout=TIMEOUT) as known:
        assert known.get("/api/me").status_code == 200  # ta known as its user from now on
        for _ in range(4):
            sock = _connect(url)
            sock.sendall(_head("POST", "/api/tasks", _bearer(identity.new_token()), 1000) + b"{")
            slow.append(sock)
        _until(lambda: len(_counts(a)[0]) == 4, "the slow requests reached the server")

        me = known.get("/api/me")
        assert me.status_code == 200, me.text
        assert me.json()["tenant_id"] == "firm-a"
        assert known.post("/api/tasks", json=TASK).status_code == 202
        assert _counts(a)[1:] == (0, 0)  # the slow requests: counted at the door, no turn
        for sock in slow:
            sock.close()
        _until(lambda: _counts(a) == ({}, 0, 0), "the slow requests were given up")
    assert _stored(factory) == (1, 0)


@pytest.mark.parametrize("route", ["json", "upload"])
def test_a_body_that_stalls_past_the_timeout_is_408_the_connection_closed_and_nothing_done(
    tmp_path: Path, factory: sessionmaker[Session], route: str
) -> None:
    app = _app(tmp_path, factory, LODGR_API_BODY_TIMEOUT_SECONDS="0.5")
    a: Admission = app.state.admission
    _, ta = _partner(factory, "firm-a", "990001")
    if route == "json":
        path, content_type, body = "/api/tasks", "application/json", _json_body()
    else:
        path, (content_type, body) = "/api/clients/a-client/documents", _upload_body()
    with _serving(app) as url, _connect(url) as sock:
        start = time.monotonic()
        sock.sendall(
            _head("POST", path, {**_bearer(ta), "Content-Type": content_type}, len(body)) + body[:20]
        )
        status, headers, answer = _answer(sock)
        took = time.monotonic() - start
        _assert_closed(sock)
        _until(lambda: _counts(a) == ({}, 0, 0), "the request was given up")
    assert status == 408, answer
    assert (headers["retry-after"], headers["connection"]) == ("1", "close")
    assert json.loads(answer)["detail"].startswith("the request body was not received in time (0.5 s)")
    assert took >= 0.49  # asyncio may run a timer up to its clock resolution early
    assert _stored(factory) == (0, 0)


@pytest.mark.parametrize("route", ["json", "upload"])
def test_a_body_is_timed_as_a_whole_but_an_upload_part_by_part(
    tmp_path: Path, factory: sessionmaker[Session], route: str
) -> None:
    """A body that keeps arriving, in 15 parts 0.1 s apart (1.4 s or more in all), against a 1 s
    timeout: a JSON body is refused (408) once 1 s has passed, an upload, which holds no turn while
    its body streams, is not cut while each part follows the previous one within the timeout (201).
    The pauses pace the client; nothing waits on them."""
    app = _app(tmp_path, factory, LODGR_API_BODY_TIMEOUT_SECONDS="1")
    a: Admission = app.state.admission
    _, ta = _partner(factory, "firm-a", "990001")
    if route == "json":
        path, content_type, body = "/api/tasks", "application/json", _json_body()
    else:
        path, (content_type, body) = "/api/clients/a-client/documents", _upload_body()
    parts = [body[i * len(body) // 15 : (i + 1) * len(body) // 15] for i in range(15)]
    with _serving(app) as url, _connect(url) as sock:
        sock.sendall(_head("POST", path, {**_bearer(ta), "Content-Type": content_type}, len(body)))
        for part in parts:
            if io_select.select([sock], [], [], 0.1)[0]:  # answered already: stop sending
                break
            sock.sendall(part)
        status, headers, answer = _answer(sock)
        if route == "json":
            _assert_closed(sock)
        _until(lambda: _counts(a) == ({}, 0, 0), "the request ended")
    if route == "json":
        assert status == 408, answer
        assert headers["connection"] == "close"
        assert _stored(factory) == (0, 0)
    else:
        assert status == 201, answer
        assert _stored(factory) == (1, 1)  # the document, and its document.received task


class _Hold:
    """Requests marked with the X-Test-Hold header stop in the session dependency, before it opens
    a transaction (holding their turn and a worker thread, no connection), until released."""

    HEADER = "X-Test-Hold"

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.there = 0
        self.released = False

    def session(self, request: Request) -> Iterator[Session]:  # app.api._session, held first
        if self.HEADER in request.headers:
            with self.cond:
                self.there += 1
                self.cond.notify_all()
                assert self.cond.wait_for(lambda: self.released, TIMEOUT)
        with request.app.state.factory.begin() as session:
            yield session

    def release(self) -> None:
        with self.cond:
            self.released = True
            self.cond.notify_all()


@contextmanager
def _released(hold: _Hold) -> Iterator[None]:
    try:
        yield
    finally:
        hold.release()


def test_unauthenticated_callers_cannot_take_every_turn(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    """Four turns, so two for callers not yet identified as a user. Five such requests are held
    inside the app (random bearer tokens, with and without a body, the tenant header and no
    credentials): two hold a turn, three wait for one. A known user's requests are served at once
    meanwhile, and so is a user whose token this process has not yet seen once its request has been
    served. Before ISS-0053 the unknown callers took all four turns and the known user waited."""
    app = _app(
        tmp_path,
        factory,
        LODGR_API_MAX_REQUESTS="4",
        LODGR_API_MAX_REQUESTS_PER_USER="4",
        LODGR_API_ADMISSION_WAIT_SECONDS=str(TIMEOUT),
    )
    hold = _Hold()
    app.dependency_overrides[api_module._session] = hold.session
    a: Admission = app.state.admission
    _, ta = _partner(factory, "firm-a", "990001")
    _, tb = _partner(factory, "firm-b", "990002")
    held = {**_bearer(tb), _Hold.HEADER: "1"}
    unknown = [
        ("GET", "/api/me", _bearer(identity.new_token()), None),
        ("GET", "/api/me", _bearer(identity.new_token()), None),
        ("POST", "/api/tasks", _bearer(identity.new_token()), TASK),
        ("GET", "/api/clients/a-client/documents", {"X-Lodgr-Tenant": "firm-a"}, None),
        ("GET", "/api/clients/a-client/documents", {}, None),
    ]
    answers: dict[int, int] = {}

    def send(n: int, method: str, path: str, headers: dict[str, str], body: Any) -> None:
        with httpx.Client(base_url=url, timeout=3 * TIMEOUT) as c:
            answers[n] = c.request(
                method, path, headers={**headers, _Hold.HEADER: "1"}, json=body
            ).status_code

    with (
        _serving(app) as url,
        httpx.Client(base_url=url, headers=_bearer(ta), timeout=TIMEOUT) as known,
        _released(hold),
    ):
        assert known.get("/api/me").status_code == 200  # ta known as its user from now on
        senders = [threading.Thread(target=send, args=(n, *r)) for n, r in enumerate(unknown)]
        for t in senders:
            t.start()
        _until(lambda: sum(_counts(a)[1:]) == len(unknown), "the unknown callers' requests arrived")
        admitted, waiting = _counts(a)[1:]
        _until(lambda: hold.there == admitted, "the admitted ones were held")
        assert admitted == 2, f"callers with no account took {admitted} of the 4 turns"
        assert a.unidentified_admitted == 2

        mine: list[httpx.Response] = []
        mine_thread = threading.Thread(target=lambda: mine.append(known.get("/api/me")))
        mine_thread.start()
        _until(lambda: bool(mine) or _counts(a)[2] > waiting, "the known user was answered or waited")
        assert mine, "the known user waited for a turn behind callers with no account"
        assert mine[0].status_code == 200
        assert known.post("/api/tasks", json=TASK).status_code == 202
        assert (_counts(a)[1:], a.unidentified_admitted) == ((2, 3), 2)

        hold.release()
        for t in senders:
            t.join(TIMEOUT)
        assert answers == {0: 401, 1: 401, 2: 401, 3: 200, 4: 422}
        # A user this process has not seen yet (as after a restart) is served once a turn of the
        # share comes, and is counted as a user from then on.
        unseen = httpx.get(f"{url}/api/me", headers=held, timeout=TIMEOUT)
        assert unseen.status_code == 200
        assert a.caller(f"Bearer {tb}", None)[0].startswith("user:")
        _until(lambda: _counts(a) == ({}, 0, 0), "every request ended")
    assert a.unidentified_admitted == 0


# -- the ISS-0053 settings ----------------------------------------------------------------------------


def test_the_admission_settings_default_to_half_the_turns_and_ten_seconds(
    tmp_path: Path, settings: Settings
) -> None:
    assert (settings.api_max_unidentified_requests, settings.api_body_timeout_seconds) == (10, 10.0)
    smaller = make_settings(tmp_path, LODGR_API_MAX_REQUESTS="9")
    assert smaller.api_max_unidentified_requests == 4
    assert check(smaller) == []
    app = create_app(
        make_settings(tmp_path, LODGR_API_MAX_UNIDENTIFIED_REQUESTS="4", LODGR_API_BODY_TIMEOUT_SECONDS="2.5")
    )
    assert app.state.admission.unidentified_share == 4


ADMISSION_INCONSISTENT = {
    "no_unidentified": ({"LODGR_API_MAX_UNIDENTIFIED_REQUESTS": "0"}, "(0) must be at least 1 and less than LODGR_API_MAX_REQUESTS (20)"),
    "every_turn": ({"LODGR_API_MAX_UNIDENTIFIED_REQUESTS": "20"}, "(20) must be at least 1 and less than LODGR_API_MAX_REQUESTS (20)"),
    "one_turn": ({"LODGR_API_MAX_REQUESTS": "1", "LODGR_API_MAX_REQUESTS_PER_USER": "1"}, "(0) must be at least 1 and less than LODGR_API_MAX_REQUESTS (1)"),
    "no_body_timeout": ({"LODGR_API_BODY_TIMEOUT_SECONDS": "0"}, "LODGR_API_BODY_TIMEOUT_SECONDS must be more than 0 (got 0)"),
    "endless_body_timeout": ({"LODGR_API_BODY_TIMEOUT_SECONDS": "inf"}, "LODGR_API_BODY_TIMEOUT_SECONDS must be more than 0 (got inf)"),
}  # fmt: skip


@pytest.mark.parametrize("case", list(ADMISSION_INCONSISTENT))
def test_inconsistent_admission_settings_are_refused_at_startup(tmp_path: Path, case: str) -> None:
    env, problem = ADMISSION_INCONSISTENT[case]
    if problem.startswith("("):
        problem = f"LODGR_API_MAX_UNIDENTIFIED_REQUESTS {problem}"
    settings = make_settings(tmp_path, **env)
    assert any(p.startswith(problem) for p in check(settings)), check(settings)
    with pytest.raises(StartupRefused, match=re.escape(problem)):
        create_app(settings)


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("LODGR_API_MAX_UNIDENTIFIED_REQUESTS", "must be a whole number"),
        ("LODGR_API_BODY_TIMEOUT_SECONDS", "must be a number of seconds"),
    ],
)
def test_an_admission_setting_that_is_not_a_number_is_a_config_error(
    tmp_path: Path, name: str, message: str
) -> None:
    from app.config import ConfigError

    with pytest.raises(ConfigError, match=f"{name} {message}"):
        make_settings(tmp_path, **{name: "many"})


def test_check_config_reports_the_admission_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in {
        "LODGR_MODE": "test",
        "DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}",
        "LODGR_API_MAX_REQUESTS": "12",
        "LODGR_API_BODY_TIMEOUT_SECONDS": "2.5",
    }.items():
        monkeypatch.setenv(key, value)
    assert _check_config() == 0
    out = capsys.readouterr().out.splitlines()
    assert (
        "api admission: 6 of those for callers not yet identified as a user, request body within 2.5s" in out
    )

    monkeypatch.setenv("LODGR_API_MAX_UNIDENTIFIED_REQUESTS", "12")
    assert _check_config() == 1
    assert (
        "PROBLEM: LODGR_API_MAX_UNIDENTIFIED_REQUESTS (12) must be at least 1 and less than"
        " LODGR_API_MAX_REQUESTS (12)" in capsys.readouterr().err
    )


# -- ISS-0054: a limit on the size of a request body ---------------------------------------------------

LIMIT = 2048  # LODGR_API_MAX_BODY_BYTES in these tests
TOO_LARGE = (
    f"the request body is larger than the limit ({LIMIT} bytes); nothing was done; do not send it again"
    " unchanged"
)


def _sized(size: int, task: dict[str, Any] = TASK) -> bytes:
    """``task`` as JSON, padded with spaces to exactly ``size`` bytes (the same JSON)."""
    body = json.dumps(task).encode()
    assert len(body) <= size
    return body + b" " * (size - len(body))


def _chunked_head(method: str, path: str, headers: dict[str, str]) -> bytes:
    lines = [f"{method} {path} HTTP/1.1", "Host: lodgr.test", *(f"{k}: {v}" for k, v in headers.items())]
    return "\r\n".join([*lines, "Transfer-Encoding: chunked", "", ""]).encode()


def _chunk(data: bytes) -> bytes:
    return b"%x\r\n" % len(data) + data + b"\r\n"


class _Reading:
    """``app``, counting the bytes of request bodies it reads from the server."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.read = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def counted() -> Message:
            message = await receive()
            if message["type"] == "http.request":
                self.read += len(message.get("body", b""))
            return message

        await self.app(scope, counted, send)


def _assert_too_large(status: int, headers: dict[str, str], answer: bytes) -> None:
    assert status == 413, answer
    assert headers["connection"] == "close"
    assert "retry-after" not in headers  # the same request would be refused again
    assert json.loads(answer) == {"detail": TOO_LARGE}


@pytest.mark.parametrize("http", ["h11", "httptools"])
@pytest.mark.parametrize("framing", ["declared", "chunked"])
def test_a_json_body_over_the_limit_is_413_and_nothing_is_done(
    tmp_path: Path, factory: sessionmaker[Session], framing: str, http: str
) -> None:
    """A known user's valid task, one byte over LODGR_API_MAX_BODY_BYTES. With a Content-Length it is
    refused from the headers alone, none of the body sent or read; chunked, as soon as the part that
    passes the limit is read, without waiting for the rest (the body is never ended here). 413, the
    connection closed, nothing stored, nothing left counted. Before ISS-0054 the server waited for
    the rest of the body (408 after the body timeout), and would have served it."""
    app = _app(tmp_path, factory, LODGR_API_MAX_BODY_BYTES=str(LIMIT))
    a: Admission = app.state.admission
    _, ta = _partner(factory, "firm-a", "990001")
    reading = _Reading(app)
    body = _sized(LIMIT + 1)
    headers = {**_bearer(ta), "Content-Type": "application/json"}
    with _serving(reading, http=http) as url, _connect(url) as sock:
        if framing == "declared":
            sock.sendall(_head("POST", "/api/tasks", headers, len(body)))
        else:
            sock.sendall(
                _chunked_head("POST", "/api/tasks", headers) + _chunk(body[:LIMIT]) + _chunk(body[LIMIT:])
            )
        status, answer_headers, answer = _answer(sock)
        _assert_closed(sock)
        _until(lambda: _counts(a) == ({}, 0, 0), "the request was given up")
    _assert_too_large(status, answer_headers, answer)
    assert reading.read == (0 if framing == "declared" else LIMIT + 1)
    assert _stored(factory) == (0, 0)


def test_a_body_at_the_limit_is_served_and_validated_as_before(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    """Exactly LODGR_API_MAX_BODY_BYTES, with a Content-Length or chunked: served (202); invalid or
    malformed: 422, as before ISS-0054."""
    app = _app(tmp_path, factory, LODGR_API_MAX_BODY_BYTES=str(LIMIT))
    a: Admission = app.state.admission
    _, ta = _partner(factory, "firm-a", "990001")
    body = _sized(LIMIT)
    headers = {**_bearer(ta), "Content-Type": "application/json"}
    with _serving(app) as url, httpx.Client(base_url=url, headers=headers, timeout=TIMEOUT) as client:
        declared = client.post("/api/tasks", content=body)
        assert declared.status_code == 202, declared.text
        chunked = client.post("/api/tasks", content=iter([body[:1000], body[1000:]]))
        assert chunked.status_code == 202, chunked.text
        assert chunked.request.headers["transfer-encoding"] == "chunked"
        invalid = client.post(
            "/api/tasks", content=_sized(LIMIT, {"task_type": "no.such.task", "payload": {}})
        )
        assert invalid.status_code == 422, invalid.text
        malformed = client.post("/api/tasks", content=b"{" + b" " * (LIMIT - 1))
        assert malformed.status_code == 422, malformed.text
        assert malformed.json()["detail"][0]["type"] == "json_invalid"
        _until(lambda: _counts(a) == ({}, 0, 0), "every request ended")
    assert _stored(factory) == (2, 0)


def test_an_upload_keeps_its_own_limit(tmp_path: Path, factory: sessionmaker[Session]) -> None:
    """A document larger than LODGR_API_MAX_BODY_BYTES is still stored (201), with a Content-Length or
    chunked; a declared body over the upload's own cap still gets the upload's own 413, after the
    caller is checked, as before ISS-0054."""
    app = _app(tmp_path, factory, LODGR_API_MAX_BODY_BYTES=str(LIMIT))
    a: Admission = app.state.admission
    _, ta = _partner(factory, "firm-a", "990001")
    path = "/api/clients/a-client/documents"
    content_type, body = _upload_body(rows=200)
    assert len(body) > 2 * LIMIT
    headers = {**_bearer(ta), "Content-Type": content_type}
    with _serving(app) as url:
        with httpx.Client(base_url=url, headers=headers, timeout=TIMEOUT) as client:
            declared = client.post(path, content=body)
            assert declared.status_code == 201, declared.text
            chunked = client.post(path, content=iter([body[: LIMIT + 1], body[LIMIT + 1 :]]))
            assert chunked.status_code == 201, chunked.text
        with _connect(url) as sock:
            sock.sendall(_head("POST", path, headers, api_module._MAX_UPLOAD_BODY + 1))
            status, answer_headers, answer = _answer(sock)
        _until(lambda: _counts(a) == ({}, 0, 0), "every request ended")
    assert status == 413, answer
    assert json.loads(answer) == {"detail": api_module._TOO_LARGE}
    assert "connection" not in answer_headers  # the upload's own 413, as it was
    assert _stored(factory) == (2, 2)  # the documents, and their document.received tasks


async def _no_endpoint(request: StarletteRequest) -> None:
    raise AssertionError("never routed here")


def test_a_declared_body_over_the_limit_is_refused_at_the_door_unread() -> None:
    """Before anything is counted or read, on every route (the exempt ones too), but not on a route
    with a limit of its own (the method must match too); a body of exactly the limit passes."""
    a = Admission(total=1, per_caller=1, wait_seconds=0)
    own = Route("/own", _no_endpoint, methods=["POST"])
    reached: list[str] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        reached.append(scope["path"])

    async def unread() -> Message:
        raise AssertionError("the body was read")

    def run(method: str, path: str, length: int) -> list[Message]:
        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [(b"content-length", b"%d" % length)],
        }
        sent: list[Message] = []

        async def send(message: Message) -> None:
            sent.append(message)

        middleware = AdmissionMiddleware(app, a, max_body_bytes=LIMIT, own_body_limit=[own])
        asyncio.run(middleware(scope, unread, send))
        return sent

    for method, path in [
        ("POST", "/api/tasks"),
        ("GET", "/own"),
        *(("GET", p) for p in sorted(admission.EXEMPT_PATHS)),
    ]:
        refused = run(method, path, LIMIT + 1)
        headers = dict(refused[0]["headers"])
        assert (refused[0]["status"], headers[b"connection"]) == (413, b"close"), path
        assert b"retry-after" not in headers
        assert json.loads(refused[1]["body"]) == {"detail": TOO_LARGE}
        assert _counts(a) == ({}, 0, 0)
    assert reached == []
    assert run("POST", "/api/tasks", LIMIT) == []
    assert run("POST", "/own", 100 * LIMIT) == []
    assert reached == ["/api/tasks", "/own"]
    assert _counts(a) == ({}, 0, 0)


@pytest.mark.parametrize("app_answers", [False, True])
def test_a_streamed_body_over_the_limit_is_413_unread_beyond_it_and_closes_the_connection(
    app_answers: bool,
) -> None:
    """Counted as it is read: the part that passes the limit is refused and nothing after it is read.
    The middleware answers if the app does not, and closes the connection whatever the app answers
    after it; the request's count is given back."""
    a = Admission(total=1, per_caller=1, wait_seconds=0)
    parts = [b"x" * (LIMIT - 1), b"xx", b"never read"]
    pulled: list[bytes] = []
    seen: list[tuple[dict[str, int], int, int]] = []

    async def receive() -> Message:
        pulled.append(parts[len(pulled)])
        return {"type": "http.request", "body": pulled[-1], "more_body": True}

    async def reading(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(_counts(a))
        try:
            while True:
                await receive()
        except admission.BodyTooLarge:
            if not app_answers:
                raise
            await send({"type": "http.response.start", "status": 400, "headers": []})
            await send({"type": "http.response.body", "body": b""})

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    scope = _body_scope([(b"transfer-encoding", b"chunked")])
    asyncio.run(
        AdmissionMiddleware(reading, a, body_timeout=TIMEOUT, max_body_bytes=LIMIT)(scope, receive, send)
    )
    assert seen == [({ANONYMOUS: 1}, 0, 0)]  # counted, no turn
    assert pulled == parts[:2]
    start = sent[0]
    headers = dict(start["headers"])
    assert headers[b"connection"] == b"close"
    if app_answers:
        assert start["status"] == 400
    else:
        assert start["status"] == 413
        assert b"retry-after" not in headers
        assert json.loads(sent[1]["body"]) == {"detail": TOO_LARGE}
    assert _counts(a) == ({}, 0, 0)


@pytest.mark.parametrize(("first", "status"), [("too_large", 413), ("too_slow", 408)])
def test_a_body_both_slow_and_too_large_is_refused_for_what_happens_first(first: str, status: int) -> None:
    """A body that passes the limit before its deadline is 413 at once; one that stalls below the
    limit is 408 at its deadline. Both close the connection and give back what the request held."""
    a = Admission(total=1, per_caller=1, wait_seconds=0)
    parts = [b"x" * (LIMIT + 1)] if first == "too_large" else [b"x" * (LIMIT - 1)]
    timeout = TIMEOUT if first == "too_large" else 0.01  # a deadline that is never reached fails it

    async def receive() -> Message:
        if parts:
            return {"type": "http.request", "body": parts.pop(), "more_body": True}
        await asyncio.sleep(TIMEOUT)  # the rest never comes
        return {"type": "http.disconnect"}

    async def reading(scope: Scope, receive: Receive, send: Send) -> None:
        while True:
            await receive()

    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    scope = _body_scope([(b"transfer-encoding", b"chunked")])
    asyncio.run(
        AdmissionMiddleware(reading, a, body_timeout=timeout, max_body_bytes=LIMIT)(scope, receive, send)
    )
    assert sent[0]["status"] == status
    assert dict(sent[0]["headers"])[b"connection"] == b"close"
    assert _counts(a) == ({}, 0, 0)


def test_the_body_limit_defaults_to_1_mib_and_must_be_a_whole_number_above_0(
    tmp_path: Path, settings: Settings
) -> None:
    assert settings.api_max_body_bytes == 1024 * 1024 == 1048576
    assert check(settings) == []
    for value in ("0", "-1"):
        problem = f"LODGR_API_MAX_BODY_BYTES must be at least 1 (got {value})"
        refused = make_settings(tmp_path, LODGR_API_MAX_BODY_BYTES=value)
        assert problem in check(refused)
        with pytest.raises(StartupRefused, match=re.escape(problem)):
            create_app(refused)
    for value in ("many", "1.5", "1MB"):
        with pytest.raises(ConfigError, match="LODGR_API_MAX_BODY_BYTES must be a whole number"):
            make_settings(tmp_path, LODGR_API_MAX_BODY_BYTES=value)


def test_check_config_reports_the_body_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in {
        "LODGR_MODE": "test",
        "DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}",
        "LODGR_API_MAX_BODY_BYTES": "65536",
    }.items():
        monkeypatch.setenv(key, value)
    assert _check_config() == 0
    out = capsys.readouterr().out.splitlines()
    assert "api request body: at most 65536 bytes, except a document upload (25 MB document)" in out

    monkeypatch.setenv("LODGR_API_MAX_BODY_BYTES", "0")
    assert _check_config() == 1
    assert "PROBLEM: LODGR_API_MAX_BODY_BYTES must be at least 1 (got 0)" in capsys.readouterr().err

    monkeypatch.setenv("LODGR_API_MAX_BODY_BYTES", "1 MiB")
    assert _check_config() == 1
    assert "config error: LODGR_API_MAX_BODY_BYTES must be a whole number" in capsys.readouterr().err
