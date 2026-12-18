"""Request admission (ISS-0051, ISS-0053): how many requests the API works on at once, overall, per
caller and for callers not yet identified as a user, and how long a request's body may take.

Why. A request runs its sync dependencies, its endpoint and its response validation each in a worker
thread of its own (anyio's default limiter), and holds its database connection, and on PostgreSQL
its user's advisory lock and row locks, from its token check until its transaction ends, including
while it queues for its next thread. With more requests than connections or threads, requests
holding a connection (or a lock others wait on) can be queued for a thread that every busy thread,
itself waiting for a connection or that lock, will never give up: the whole process stalls until a
pool checkout times out. And a turn must not be something a caller can hold without being served:
requests whose body never finishes arriving, or callers with no account, must not be able to take
every turn (ISS-0053).

What. This ASGI middleware runs on the event loop, before routing. A request without a body takes
its turn there; a request with a body takes it in ``wait_for_turn``, the first dependency of every
route (app.api), which FastAPI resolves only once it has read the body. So a request takes its turn
once its body has arrived, and before it takes a worker thread or a connection:

- Per caller, at the door (before the body): at most ``per_caller`` requests in flight (waiting for
  their body or a turn included). One more is refused at once with 429 and ``Retry-After``, nothing
  done. The caller is the user the bearer token belongs to, once this process has seen that token
  authenticate (or issued it); before that, the token itself. Without a token: the
  ``X-Lodgr-Tenant`` header's firm (demo and test modes), or one shared anonymous caller. The
  token-to-user map only decides what is counted together; it never authorises anything (the token
  is checked, from the database, by every request).
- The body: it must have arrived in full within ``body_timeout`` seconds of the request's headers,
  or the request is refused with 408, ``Retry-After`` and ``Connection: close`` (the rest of the
  body may still be in flight, so the connection is closed), nothing done, and what it held given
  back. A request whose body is still arriving holds no turn. An upload's body is timed per chunk
  instead (``BodyDeadline.per_chunk``): it holds no turn while it streams, so a large document on a
  slow link is not cut while it keeps arriving; a stall of ``body_timeout`` seconds is 408.
- The body's size (ISS-0054): at most ``max_body_bytes`` (LODGR_API_MAX_BODY_BYTES), on every route
  but the document upload, which has a cap of its own (app.api ``_MAX_UPLOAD_BODY``, its own 413).
  A declared ``Content-Length`` over it is refused at the door, before anything is counted and
  without reading the body; a body without one (chunked) is counted as it is read and refused as
  soon as it passes it, so no more than the limit plus the part that passed it is ever held. Either
  is 413 and ``Connection: close`` (the rest of the body is never read), nothing done, and what the
  request held given back. A body that no route reads is never buffered (the server stops reading
  it once its buffer is full), so it is not counted.
- Overall: at most ``total`` requests hold a turn. A request beyond that waits for one on the event
  loop, first come first served and holding nothing, for at most ``wait_seconds``, then gets 503 and
  ``Retry-After``.
- Callers not yet identified as a user (a bearer token this process has not seen authenticate, the
  ``X-Lodgr-Tenant`` path, no credentials) together hold at most ``unidentified`` turns, fewer than
  ``total``, so a known user's request always finds a turn as soon as one is free, however many
  requests with unknown tokens arrive. Such a request beyond the share waits for a turn like any
  request beyond the total (passed over, while the share is full, by known users' requests behind
  it) and gets 503 and ``Retry-After`` after ``wait_seconds``; never 429, since its caller has not
  exceeded anything of its own. A request whose token authenticates moves its count, and its turn,
  to its user (``Ticket.identify``); requests of that token are counted as the user's from then on,
  including those that had arrived but not yet taken their turn. The map is per process and in
  memory: after a restart every token is unidentified until its first request is served, which
  identifies it.

``total`` is no more than the pool's connections and less than the worker threads (app.config
checks it): each admitted request holds at most one connection and one thread at a time, so it never
waits for a connection, and a request holding a connection or a lock always finds a thread to
finish with. An upload takes its turn before its body (it authorises first, from its headers), gives
it back while its body streams and waits for one again before it is recorded
(``Ticket.release_turn`` / ``Ticket.take_turn``).

The counts are per process; several API processes would each count their own.
"""

from __future__ import annotations

import asyncio
import itertools
import threading
from collections import OrderedDict, deque
from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute, Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import API_BODY_TIMEOUT_DEFAULT, API_MAX_BODY_BYTES_DEFAULT
from app.identity import hash_token

RETRY_AFTER_SECONDS = 1
SCOPE_KEY = "lodgr.admission"  # the request's Ticket in its ASGI scope
BODY_KEY = "lodgr.body"  # the request's BodyDeadline in its ASGI scope

# Routes that need neither the database nor a lock: never counted, never refused for capacity (a
# declared body over the size limit is refused on every route but the upload, ISS-0054).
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
_USER = "user:"


class Refusal(HTTPException):
    """A request not admitted: 429 (its caller has too many in flight), 503 (the server is full) or
    408 (its body did not arrive in time), with ``Retry-After``. Raised in a route (the turn taken
    once the body has arrived, an upload waiting for its turn again) or while the body is read,
    FastAPI answers it like any HTTPException; the middleware sends ``response()`` itself."""

    def __init__(self, status_code: int, detail: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(
            status_code, detail, headers={"Retry-After": str(RETRY_AFTER_SECONDS), **(headers or {})}
        )

    def response(self) -> JSONResponse:
        return JSONResponse({"detail": self.detail}, status_code=self.status_code, headers=self.headers)


class BodyTimeout(Refusal):
    """408: the request's body did not arrive in time. Raised from the request's ``receive``, so
    whatever reads the body stops there; the answer closes the connection, since the rest of the
    body may still be on its way."""

    def __init__(self, seconds: float) -> None:
        super().__init__(
            408,
            f"the request body was not received in time ({seconds:g} s); nothing was done; send the"
            " request again after Retry-After seconds",
            headers={"Connection": "close"},
        )


class BodyTooLarge(HTTPException):
    """413: the request's body is larger than the limit (ISS-0054). Raised at the door for a declared
    ``Content-Length`` over it, or from the request's ``receive`` once a body without one passes it;
    the answer closes the connection, since the rest of the body is never read. No ``Retry-After``:
    the same request would be refused again."""

    def __init__(self, limit: int) -> None:
        super().__init__(
            413,
            f"the request body is larger than the limit ({limit} bytes); nothing was done; do not send"
            " it again unchanged",
            headers={"Connection": "close"},
        )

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
    return f"{_USER}{user_id}"


@dataclass(eq=False)
class _Waiter:
    loop: asyncio.AbstractEventLoop
    event: asyncio.Event
    unidentified: bool
    seq: int  # arrival order, across both queues
    granted: bool = False


@dataclass(eq=False)
class Ticket:
    """One request in flight: the caller it is counted for, and whether it holds a turn (and, if so,
    whether that turn counts against the share of callers not yet identified as a user)."""

    admission: Admission
    key: str
    digest: str | None
    holds_turn: bool = False
    turn_unidentified: bool = False

    @property
    def identified(self) -> bool:
        return self.key.startswith(_USER)

    def identify(self, user_id: str) -> None:
        """The request's token authenticated as ``user_id``: count this request, and from now on
        every request with that token, as that user's (its turn too, if it holds one)."""
        with self.admission.lock:
            if self.digest is not None:
                self.admission.remember_locked(self.digest, user_id)
            self._count_as_locked(user_key(user_id))

    def _count_as_locked(self, key: str) -> None:
        """Move this request's count to the user ``key``, and its turn out of the unidentified
        callers' share (which may let a request waiting on that share in)."""
        a = self.admission
        if key != self.key:
            a.uncount_locked(self.key)
            a.in_flight[key] = a.in_flight.get(key, 0) + 1
            self.key = key
        if self.holds_turn and self.turn_unidentified:
            self.turn_unidentified = False
            a.unidentified_admitted -= 1
            a.dispatch_locked()

    async def take_turn(self) -> None:
        """Wait for a turn (raises the 503 Refusal when none comes in time): once the request's
        body has arrived (``wait_for_turn``), or again for an upload about to be recorded. A token
        that has authenticated in another request since this one arrived is counted as its user's
        first."""
        a = self.admission
        if self.holds_turn:
            return
        with a.lock:
            if not self.identified and self.digest is not None:
                owner = a.owners.get(self.digest)
                if owner is not None:
                    a.owners.move_to_end(self.digest)
                    self._count_as_locked(user_key(owner))
        unidentified = not self.identified
        await a.take_turn(unidentified=unidentified)
        self.holds_turn, self.turn_unidentified = True, unidentified

    def release_turn(self) -> None:
        """Give the turn back while the request holds no thread or connection (an upload's body)."""
        with self.admission.lock:
            self._release_locked()

    def _release_locked(self) -> None:
        if self.holds_turn:
            self.holds_turn = False
            self.admission.free_turn_locked(unidentified=self.turn_unidentified)
            self.turn_unidentified = False

    def close(self) -> None:
        """The request is over, however it ended."""
        with self.admission.lock:
            self._release_locked()
            self.admission.uncount_locked(self.key)


class Admission:
    """The counts. Safe to use from any thread and event loop (one lock, never held across an
    await): the server runs one loop, but the tests' clients may run a loop per request.

    ``unidentified``, the turns that callers not yet identified as a user may hold together,
    defaults to ``total`` (no share of their own); the app passes
    LODGR_API_MAX_UNIDENTIFIED_REQUESTS, which app.config keeps at least 1 and below ``total``."""

    def __init__(
        self, *, total: int, per_caller: int, wait_seconds: float, unidentified: int | None = None
    ) -> None:
        self.total = total
        self.per_caller = per_caller
        self.wait_seconds = wait_seconds
        self.unidentified_share = total if unidentified is None else unidentified
        self.lock = threading.Lock()
        self.in_flight: dict[str, int] = {}  # caller key -> requests in flight (waiting included)
        self.admitted = 0  # requests holding a turn
        self.unidentified_admitted = 0  # ... of which counted against the unidentified share
        # Requests waiting for a turn, by whether they would count against the unidentified share.
        self._queues: dict[bool, deque[_Waiter]] = {False: deque(), True: deque()}
        self._arrivals = itertools.count()
        self.owners: OrderedDict[str, str] = OrderedDict()  # token hash -> user id (counting only)

    @property
    def waiters(self) -> list[_Waiter]:
        """Every request waiting for a turn, longest waiting first (read under ``lock``)."""
        return sorted([*self._queues[False], *self._queues[True]], key=lambda w: w.seq)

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

    def enter(self, key: str, digest: str | None) -> Ticket:
        """Count a request of ``key`` in flight, holding no turn yet; raises the 429 Refusal."""
        with self.lock:
            count = self.in_flight.get(key, 0)
            if count >= self.per_caller:
                raise Refusal(
                    429,
                    f"too many requests at once from this user or token (at most {self.per_caller});"
                    " send it again after Retry-After seconds",
                )
            self.in_flight[key] = count + 1
        return Ticket(self, key, digest)

    async def admit(self, key: str, digest: str | None) -> Ticket:
        """A ticket holding a turn for a request of ``key``; raises the 429 or 503 Refusal."""
        ticket = self.enter(key, digest)
        try:
            await ticket.take_turn()
        except BaseException:
            ticket.close()
            raise
        return ticket

    async def take_turn(self, *, unidentified: bool = False) -> None:
        with self.lock:
            if self.has_room_locked(unidentified):
                self.grant_locked(unidentified)
                return
            if self.wait_seconds <= 0:
                raise _busy()
            waiter = _Waiter(asyncio.get_running_loop(), asyncio.Event(), unidentified, next(self._arrivals))
            self._queues[unidentified].append(waiter)
        try:
            async with asyncio.timeout(self.wait_seconds):
                await waiter.event.wait()
        except TimeoutError:
            pass
        except BaseException:  # cancelled while waiting: give back the turn if it came meanwhile
            with self.lock:
                if waiter.granted:
                    self.free_turn_locked(unidentified=unidentified)
                else:
                    self._queues[unidentified].remove(waiter)
            raise
        with self.lock:
            if waiter.granted:
                return
            self._queues[unidentified].remove(waiter)
        raise _busy()

    def has_room_locked(self, unidentified: bool) -> bool:
        """Whether a turn is free for such a request. Free turns are handed to waiting requests as
        soon as they free up (``dispatch_locked``), so when there is room nobody who could use it is
        waiting, and taking it at once keeps first come first served."""
        if self.admitted >= self.total:
            return False
        return not unidentified or self.unidentified_admitted < self.unidentified_share

    def grant_locked(self, unidentified: bool) -> None:
        self.admitted += 1
        if unidentified:
            self.unidentified_admitted += 1

    def free_turn_locked(self, *, unidentified: bool) -> None:
        """A turn ends: freed, then handed on (``dispatch_locked``)."""
        self.admitted -= 1
        if unidentified:
            self.unidentified_admitted -= 1
        self.dispatch_locked()

    def dispatch_locked(self) -> None:
        """Hand free turns to waiting requests, longest waiting first among those that may take one:
        while the unidentified callers' share is full, their requests are passed over."""
        known, unknown = self._queues[False], self._queues[True]
        while self.admitted < self.total:
            unknown_may = bool(unknown) and self.unidentified_admitted < self.unidentified_share
            if known and not (unknown_may and unknown[0].seq < known[0].seq):
                waiter = known.popleft()
            elif unknown_may:
                waiter = unknown.popleft()
            else:
                return
            self.grant_locked(waiter.unidentified)
            waiter.granted = True
            waiter.loop.call_soon_threadsafe(waiter.event.set)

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


def body_deadline_of(scope: Scope) -> BodyDeadline:
    """The admitted request's body deadline (every route but the exempt ones has one)."""
    body: BodyDeadline = scope[BODY_KEY]
    return body


def has_body(headers: Headers) -> bool:
    """Whether the request has a body to wait for: as HTTP/1.1 frames it (and uvicorn reads it), a
    ``Transfer-Encoding`` or a ``Content-Length`` other than 0."""
    if "transfer-encoding" in headers:
        return True
    length = headers.get("content-length", "0").strip()
    return not (length.isdigit() and int(length) == 0)


def declared_length(headers: Headers) -> int | None:
    """The body's length as the request declares it (``Content-Length``), None if it declares none
    (or one the server would not have accepted)."""
    length = headers.get("content-length", "").strip()
    return int(length) if length.isdigit() else None


async def wait_for_turn(request: Request) -> None:
    """The first dependency of every route (app.api). FastAPI resolves dependencies only once it has
    read the request's body, so a request with a body takes its turn then, never while the body is
    still arriving (ISS-0053), and before any other dependency takes a worker thread or a
    connection. A request without a body took its turn at the door; an exempt route has no ticket."""
    ticket: Ticket | None = request.scope.get(SCOPE_KEY)
    if ticket is not None:
        await ticket.take_turn()


class BodyDeadline:
    """The request's ``receive`` with a deadline on its body: the whole body within ``seconds`` of
    the request's start or, once ``per_chunk`` is called, each part of it within ``seconds`` of the
    previous one. Past the deadline it raises ``BodyTimeout``. With ``max_bytes``, the body's parts
    are counted as they are read: once they pass it, it raises ``BodyTooLarge`` (ISS-0054). Once the
    body is complete it passes ``receive`` through untimed (only the client's disconnect can
    follow)."""

    def __init__(self, receive: Receive, seconds: float, max_bytes: int | None = None) -> None:
        self._receive = receive
        self.seconds = seconds
        self.max_bytes = max_bytes
        self._loop = asyncio.get_running_loop()
        self._deadline = self._loop.time() + seconds
        self._per_chunk = False
        self.received = 0  # bytes of the body read so far
        self.complete = False
        self.timed_out = False
        self.too_large = False

    @property
    def refused(self) -> bool:
        """Whether the body was refused (408 or 413): its answer must close the connection."""
        return self.timed_out or self.too_large

    def per_chunk(self) -> None:
        """From now on, time each part of the body from the previous one (or from now), not the
        whole body from the request's start: for an upload, which holds no turn while its body
        streams and may take longer than ``seconds`` in all on a slow link."""
        self._per_chunk = True
        self._deadline = self._loop.time() + self.seconds

    async def receive(self) -> Message:
        if self.complete:
            return await self._receive()
        try:
            async with asyncio.timeout_at(self._deadline):
                message = await self._receive()
        except TimeoutError:
            self.timed_out = True
            raise BodyTimeout(self.seconds) from None
        if message["type"] == "http.request" and self.max_bytes is not None:
            self.received += len(message.get("body", b""))
            if self.received > self.max_bytes:
                self.too_large = True
                raise BodyTooLarge(self.max_bytes)
        if message["type"] != "http.request" or not message.get("more_body", False):
            self.complete = True
        elif self._per_chunk:
            self._deadline = self._loop.time() + self.seconds
        return message


class AdmissionMiddleware:
    """Counts each request (module docstring) before it reaches the router, and times its body and
    limits its size; its turn is taken here if it has no body, else by ``wait_for_turn`` once the
    body has arrived. The ticket is closed when the app returns, raises or is cancelled. The request's transaction has ended (its connection back in
    the pool) before its response starts (ISS-0052, app.api._session), and nothing between the
    response's last body message being handed to the server and this close waits on the event
    loop, so a client that sends its next request once it has an answer never finds the previous
    one still counted against its share."""

    def __init__(
        self,
        app: ASGIApp,
        admission: Admission,
        body_timeout: float = API_BODY_TIMEOUT_DEFAULT,
        max_body_bytes: int = API_MAX_BODY_BYTES_DEFAULT,
        own_body_limit: Sequence[BaseRoute] = (),
    ) -> None:
        """``own_body_limit``: the routes that limit their body's size themselves (the document
        upload), to which ``max_body_bytes`` does not apply."""
        self.app = app
        self.admission = admission
        self.body_timeout = body_timeout
        self.max_body_bytes = max_body_bytes
        self.own_body_limit = tuple(own_body_limit)

    def body_limit(self, scope: Scope) -> int | None:
        """The most bytes the request's body may have: ``max_body_bytes``, or None (not limited
        here) for a request to a route with a limit of its own."""
        if any(route.matches(scope)[0] is Match.FULL for route in self.own_body_limit):
            return None
        return self.max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        limit = self.body_limit(scope)
        declared = declared_length(headers)
        if limit is not None and declared is not None and declared > limit:  # refused unread
            await BodyTooLarge(limit).response()(scope, receive, send)
            return
        if scope["path"] in EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return
        key, digest = self.admission.caller(headers.get("authorization"), headers.get("x-lodgr-tenant"))
        try:
            if has_body(headers):  # its turn once the body has arrived (wait_for_turn)
                ticket = self.admission.enter(key, digest)
            else:  # nothing to wait for: its turn now, before routing, as before ISS-0053
                ticket = await self.admission.admit(key, digest)
        except Refusal as refusal:
            await refusal.response()(scope, receive, send)
            return
        body = BodyDeadline(receive, self.body_timeout, limit)
        scope[SCOPE_KEY] = ticket
        scope[BODY_KEY] = body
        started = False

        async def send_closing_after_a_refusal(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                sent = message.get("headers", [])
                if body.refused and not any(name.lower() == b"connection" for name, _ in sent):
                    message = {**message, "headers": [*sent, (b"connection", b"close")]}
            await send(message)

        try:
            await self.app(scope, body.receive, send_closing_after_a_refusal)
        except (BodyTimeout, BodyTooLarge) as refusal:  # not answered inside the app (FastAPI does)
            if started:
                raise
            await refusal.response()(scope, body.receive, send_closing_after_a_refusal)
        finally:
            ticket.close()
