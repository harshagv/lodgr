"""Request admission (ISS-0051): how many requests the API works on at once, overall and per caller.

Why. A request runs its sync dependencies, its endpoint and its response validation each in a worker
thread of its own (anyio's default limiter), and holds its database connection, and on PostgreSQL
its user's advisory lock and row locks, from its token check until its transaction ends, including
while it queues for its next thread. With more requests than connections or threads, requests
holding a connection (or a lock others wait on) can be queued for a thread that every busy thread,
itself waiting for a connection or that lock, will never give up: the whole process stalls until a
pool checkout times out.

What. This ASGI middleware runs on the event loop, before routing, so before the request takes a
worker thread or a connection, and decides whether it goes ahead:

- Per caller: at most ``per_caller`` requests in flight (waiting for a turn included). One more is
  refused at once with 429 and ``Retry-After``, nothing done. The caller is the user the bearer
  token belongs to, once this process has seen that token authenticate (or issued it); before that,
  the token itself. Without a token: the ``X-Lodgr-Tenant`` header's firm (demo and test modes), or
  one shared anonymous caller. The token-to-user map only decides what is counted together; it never
  authorises anything (the token is checked, from the database, by every request).
- Overall: at most ``total`` requests admitted. A request beyond that waits for a turn on the event
  loop, first come first served and holding nothing, for at most ``wait_seconds``, then gets 503 and
  ``Retry-After``.

``total`` is no more than the pool's connections and less than the worker threads (app.config
checks it): each admitted request holds at most one connection and one thread at a time, so it never
waits for a connection, and a request holding a connection or a lock always finds a thread to
finish with. An upload gives its turn back while its body streams (it holds no connection then) and
waits for one again before it is recorded (``Ticket.release_turn`` / ``Ticket.readmit``).

The counts are per process; several API processes would each count their own.
"""

from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict, deque
from dataclasses import dataclass

from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.identity import hash_token

RETRY_AFTER_SECONDS = 1
SCOPE_KEY = "lodgr.admission"  # the request's Ticket in its ASGI scope

# Routes that need neither the database nor a lock: never counted, never refused.
EXEMPT_PATHS = frozenset(
    {
        "/healthz",
        "/api/agents",
        "/api/task-types",
        "/api/trust",
        "/api/docs",
        "/docs/oauth2-redirect",  # where FastAPI serves it, whatever docs_url is
        "/api/openapi.json",
    }
)

# Token hashes remembered with their user, least recently used dropped first. A token not (or no
# longer) remembered is counted on its own until it authenticates again.
KNOWN_TOKENS_MAX = 10_000

ANONYMOUS = "anonymous"


class Refusal(HTTPException):
    """A request not admitted: 429 (its caller has too many in flight) or 503 (the server is full),
    with ``Retry-After``. Raised in a route (an upload waiting for its turn again), FastAPI answers
    it like any HTTPException; the middleware sends ``response()`` itself."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(status_code, detail, headers={"Retry-After": str(RETRY_AFTER_SECONDS)})

    def response(self) -> JSONResponse:
        return JSONResponse({"detail": self.detail}, status_code=self.status_code, headers=self.headers)


def bearer_digest(authorization: str | None) -> str | None:
    """The stored form (SHA-256) of an ``Authorization: Bearer`` token, parsed as app.api parses it;
    None for any other header or none."""
    if authorization is None:
        return None
    scheme, _, token = authorization.partition(" ")
    return hash_token(token.strip()) if scheme.lower() == "bearer" else None


def user_key(user_id: str) -> str:
    return f"user:{user_id}"


@dataclass(eq=False)
class _Waiter:
    loop: asyncio.AbstractEventLoop
    event: asyncio.Event
    granted: bool = False


@dataclass(eq=False)
class Ticket:
    """One admitted request: the caller it is counted for, and whether it holds a turn."""

    admission: Admission
    key: str
    digest: str | None
    holds_turn: bool = False

    def identify(self, user_id: str) -> None:
        """The request's token authenticated as ``user_id``: count this request, and from now on
        every request with that token, as that user's."""
        a = self.admission
        with a.lock:
            if self.digest is not None:
                a.remember_locked(self.digest, user_id)
            key = user_key(user_id)
            if key != self.key:
                a.uncount_locked(self.key)
                a.in_flight[key] = a.in_flight.get(key, 0) + 1
                self.key = key

    def release_turn(self) -> None:
        """Give the turn back while the request holds no thread or connection (an upload's body)."""
        with self.admission.lock:
            if self.holds_turn:
                self.holds_turn = False
                self.admission.pass_turn_locked()

    async def readmit(self) -> None:
        """Wait for a turn again (raises the 503 Refusal when none comes in time)."""
        await self.admission.take_turn()
        self.holds_turn = True

    def close(self) -> None:
        """The request is over, however it ended."""
        a = self.admission
        with a.lock:
            if self.holds_turn:
                self.holds_turn = False
                a.pass_turn_locked()
            a.uncount_locked(self.key)


class Admission:
    """The counts. Safe to use from any thread and event loop (one lock, never held across an
    await): the server runs one loop, but the tests' clients may run a loop per request."""

    def __init__(self, *, total: int, per_caller: int, wait_seconds: float) -> None:
        self.total = total
        self.per_caller = per_caller
        self.wait_seconds = wait_seconds
        self.lock = threading.Lock()
        self.in_flight: dict[str, int] = {}  # caller key -> requests in flight (waiting included)
        self.admitted = 0  # requests holding a turn
        self.waiters: deque[_Waiter] = deque()
        self.owners: OrderedDict[str, str] = OrderedDict()  # token hash -> user id (counting only)

    # -- who is calling ---------------------------------------------------------------------------

    def caller(self, authorization: str | None, tenant: str | None) -> tuple[str, str | None]:
        """The key a request is counted under, and its token's hash if it sent a bearer token."""
        digest = bearer_digest(authorization)
        if digest is not None:
            with self.lock:
                owner = self.owners.get(digest)
                if owner is not None:
                    self.owners.move_to_end(digest)
            return (user_key(owner) if owner is not None else f"token:{digest}"), digest
        if authorization is None and tenant is not None:
            return f"tenant:{tenant}", None
        return ANONYMOUS, None

    def learn(self, token: str, user_id: str) -> None:
        """A token just issued to ``user_id``: counted as theirs from its first use."""
        with self.lock:
            self.remember_locked(hash_token(token), user_id)

    def forget(self, digest: str) -> None:
        """A token just revoked: its requests (all refused now) no longer count as its user's."""
        with self.lock:
            self.owners.pop(digest, None)

    def remember_locked(self, digest: str, user_id: str) -> None:
        self.owners[digest] = user_id
        self.owners.move_to_end(digest)
        while len(self.owners) > KNOWN_TOKENS_MAX:
            self.owners.popitem(last=False)

    # -- admitting --------------------------------------------------------------------------------

    async def admit(self, key: str, digest: str | None) -> Ticket:
        """A ticket holding a turn for a request of ``key``; raises the 429 or 503 Refusal."""
        with self.lock:
            count = self.in_flight.get(key, 0)
            if count >= self.per_caller:
                raise Refusal(
                    429,
                    f"too many requests at once from this user or token (at most {self.per_caller});"
                    " send it again after Retry-After seconds",
                )
            self.in_flight[key] = count + 1
        ticket = Ticket(self, key, digest)
        try:
            await self.take_turn()
        except BaseException:
            ticket.close()
            raise
        ticket.holds_turn = True
        return ticket

    async def take_turn(self) -> None:
        with self.lock:
            if self.admitted < self.total:  # a turn is passed on, never freed, while anyone waits
                self.admitted += 1
                return
            if self.wait_seconds <= 0:
                raise _busy()
            waiter = _Waiter(asyncio.get_running_loop(), asyncio.Event())
            self.waiters.append(waiter)
        try:
            async with asyncio.timeout(self.wait_seconds):
                await waiter.event.wait()
        except TimeoutError:
            pass
        except BaseException:  # cancelled while waiting: give back the turn if it came meanwhile
            with self.lock:
                if waiter.granted:
                    self.pass_turn_locked()
                else:
                    self.waiters.remove(waiter)
            raise
        with self.lock:
            if waiter.granted:
                return
            self.waiters.remove(waiter)
        raise _busy()

    def pass_turn_locked(self) -> None:
        """A turn ends: the longest waiter gets it, or it is freed."""
        if self.waiters:
            waiter = self.waiters.popleft()
            waiter.granted = True
            waiter.loop.call_soon_threadsafe(waiter.event.set)
        else:
            self.admitted -= 1

    def uncount_locked(self, key: str) -> None:
        left = self.in_flight[key] - 1
        if left:
            self.in_flight[key] = left
        else:
            del self.in_flight[key]


def _busy() -> Refusal:
    return Refusal(503, "the server is at capacity; send the request again after Retry-After seconds")


def ticket_of(scope: Scope) -> Ticket:
    """The admitted request's ticket (every route but the exempt ones has one)."""
    ticket: Ticket = scope[SCOPE_KEY]
    return ticket


class AdmissionMiddleware:
    """Admits each request (module docstring) before it reaches the router; the ticket is closed
    when the app returns, raises or is cancelled. The request's transaction has ended (its
    connection back in the pool) before its response starts (ISS-0052, app.api._session), and
    nothing between the response's last body message being handed to the server and this close
    waits on the event loop, so a client that sends its next request once it has an answer never
    finds the previous one still counted against its share."""

    def __init__(self, app: ASGIApp, admission: Admission) -> None:
        self.app = app
        self.admission = admission

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        key, digest = self.admission.caller(headers.get("authorization"), headers.get("x-lodgr-tenant"))
        try:
            ticket = await self.admission.admit(key, digest)
        except Refusal as refusal:
            await refusal.response()(scope, receive, send)
            return
        scope[SCOPE_KEY] = ticket
        try:
            await self.app(scope, receive, send)
        finally:
            ticket.close()
