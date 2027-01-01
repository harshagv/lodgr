"""HTTP API.

Requests authenticate with ``Authorization: Bearer <token>`` (app.identity); the firm comes from the
token. M3 endpoints (``/api/me``, ``/api/users*``, ``/api/tokens*``, ``/api/returns*``) and
``/api/queue`` accept only a token. The pre-M3
endpoints (``/api/tasks*``, ``/api/clients/*``) keep the M0 ``X-Lodgr-Tenant`` header only when the
request has no ``Authorization`` header and the mode is demo or test (tests/m3_support.py item 4);
with an ``Authorization`` header the token alone decides, and a bad one is 401, never a fallback.
``/api/audit/verify`` follows the pre-M3 rule but is 401 when neither header is sent (ISS-0034).

Per-client tenancy (ISS-0032): a client user reaches only their own client. Every client, document
and task lookup goes through ``_client_or_404``, ``_document_or_404`` or ``_task_or_404``, which put
``identity.client_scope`` inside the query, so another client of the firm takes the same 404 path
as an id that does not exist.

Authorisation holds until commit (ISS-0049): on PostgreSQL the token check share-locks the token and
user rows for the whole request (app.identity), so a role change or a revocation racing a request
is ordered before or after it, never in between. ``PATCH /api/users/{id}`` and
``DELETE /api/tokens/{id}`` answer 409 when they deadlock with another such change made at the same
time (two partners demoting each other); nothing is written, and sent again the request gets the
answer the state then gives. The firm's last partner stays one: 409 too, until somebody else is made a
partner (ISS-0036).

Commit before answer (ISS-0052): a request's transaction ends before its answer is sent, so a client
that has a 2xx for a write can read it at once from any request, and a commit that fails is answered
500, nothing stored. Uploads commit in a transaction of their own before they answer.

Refused approvals and exports (ISS-0042; tests/m3_support.py item 9): each 403, 404 or 409 to one is an
event in the audit log of the firm of who asked. ``_session`` writes it once the refused transaction has
rolled back, in one of its own, before the answer is sent. No other refused request is recorded.

Capacity (ISS-0051, app/admission.py): a request is admitted before it takes a worker thread or a
database connection. One user (or token, or caller) may have at most
``LODGR_API_MAX_REQUESTS_PER_USER`` requests in flight; one more is refused at once with 429 and
``Retry-After``, nothing done. Beyond ``LODGR_API_MAX_REQUESTS`` in all, a request waits for a turn
holding nothing, then gets 503 and ``Retry-After``. A connection not had within
``LODGR_DB_POOL_TIMEOUT_SECONDS`` is 503 and ``Retry-After`` too, never 500. ISS-0053: a request takes
its turn only once its body has arrived; a body not arrived within ``LODGR_API_BODY_TIMEOUT_SECONDS``
(an upload: a part not arrived within that of the previous one) is 408 with ``Retry-After`` and
``Connection: close``, nothing done; callers not yet identified as a user (an unknown token, the
tenant header, none) hold at most ``LODGR_API_MAX_UNIDENTIFIED_REQUESTS`` turns together. ISS-0054: a
request body over ``LODGR_API_MAX_BODY_BYTES`` (a declared ``Content-Length``, unread, or a chunked
body once it passes it) is 413 with ``Connection: close``, nothing done; the document upload keeps
its own cap (``_MAX_UPLOAD_BODY``, its own 413).

What no text or number can be (ISS-0067, ISS-0070, app/storable.py): a body with a NUL character, half of a
character, NaN or Infinity in it, or nested very deep, is 422 on every route, once it is known who asks. An id
with a NUL is one that nothing has (404).

What an invalid body costs (ISS-0117, app/storable.py): the errors that one can make, and those that the answer
names, are limited on every route, whatever is sent. The answer says when there are, or may be, more.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

import anyio.to_thread
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.responses import JSONResponse

from app import __version__, admission, audit, identity, queue, storable, withdrawals
from app.agents import AGENTS
from app.config import Mode, Settings, check, load_settings
from app.connectors import CONNECTORS
from app.db import init_db, is_postgres, make_engine, make_session_factory
from app.documents import MAX_DOCUMENT_BYTES, DocumentIntegrityError, DocumentKeyError, DocumentStore
from app.identity import PREPARING_ROLES, STAFF_ROLES, USER_RECORD_ROLES, Role
from app.masking import install_log_masking, mask_text
from app.models import (
    ApiToken,
    Client,
    ClientProfile,
    Document,
    DocumentWithdrawal,
    Return,
    Task,
    Tenant,
    User,
    new_id,
)
from app.orchestrator import LEASE
from app.returns import service as returns
from app.returns import workflow
from app.rules_engine import load_pack, mistyped_facts
from app.schemas import (
    ApprovalCreate,
    ApprovalView,
    ClientProfileUpdate,
    ClientProfileView,
    DocumentUploaded,
    DocumentView,
    DryRunCreate,
    DryRunView,
    ExportCreate,
    ExportView,
    ReopenRequest,
    ReturnEdit,
    ReturnSummary,
    ReturnView,
    ReviewRequest,
    TaskCreate,
    TaskView,
    TokenCreate,
    TokenIssued,
    TokenView,
    UserCreate,
    UserSummary,
    UserUpdate,
    UserView,
    WithdrawalRequest,
    WithdrawalView,
)
from app.seed import seed_demo
from app.task_types import TASK_TYPES, DocumentReceived, UnknownTaskType

log = logging.getLogger("lodgr.api")

DISCLAIMER = (
    "Lodgr prepares work for a qualified professional to review and sign. It is not tax or legal advice."
)


class StartupRefused(RuntimeError):
    pass


def create_app(settings: Settings | None = None) -> FastAPI:
    install_log_masking()
    settings = settings or load_settings()
    problems = check(settings)
    if problems:
        raise StartupRefused("; ".join(problems))
    try:
        documents = DocumentStore.open(settings)
    except DocumentKeyError as exc:
        raise StartupRefused(str(exc)) from exc

    engine = make_engine(
        settings.database_url, pool_size=settings.db_pool_size, pool_timeout=settings.db_pool_timeout_seconds
    )
    init_db(engine)
    factory = make_session_factory(engine)
    if settings.mode is Mode.DEMO:
        seed_demo(factory)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # The worker threads every sync dependency, endpoint and response validation runs in, on
        # the server's event loop (ISS-0051: more than the requests admitted, app/admission.py).
        anyio.to_thread.current_default_thread_limiter().total_tokens = settings.api_threads
        yield

    app = FastAPI(
        # First, for every route: the request's turn, once FastAPI has read its body (ISS-0053).
        dependencies=[Depends(admission.wait_for_turn)],
        title="Lodgr",
        version=__version__,
        description="Agents prepare. You sign.",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.factory = factory
    app.state.documents = documents
    app.state.admission = admission.Admission(
        total=settings.api_max_requests,
        per_caller=settings.api_max_requests_per_user,
        wait_seconds=settings.api_admission_wait_seconds,
        unidentified=settings.api_max_unidentified_requests,
    )
    app.add_exception_handler(PoolTimeout, _database_busy)
    app.add_exception_handler(RequestValidationError, storable.refused)
    app.router.route_class = storable.Route  # every route below: no text or number that cannot be
    _routes(app)
    app.add_middleware(
        admission.AdmissionMiddleware,
        admission=app.state.admission,
        body_timeout=settings.api_body_timeout_seconds,
        max_body_bytes=settings.api_max_body_bytes,
        # The document upload caps its body itself (_MAX_UPLOAD_BODY, its own 413), not at
        # LODGR_API_MAX_BODY_BYTES (ISS-0054).
        own_body_limit=[_route(app, "upload_document")],
    )
    return app


def _route(app: FastAPI, name: str) -> APIRoute:
    for route in app.routes:
        if isinstance(route, APIRoute) and route.name == name:
            return route
    raise LookupError(f"no route named {name!r}")


async def _database_busy(request: Request, _exc: Exception) -> JSONResponse:
    """No pooled connection within the pool timeout: 503, nothing done (the transaction never
    began), rather than an unhandled 500."""
    log.warning("no database connection within the pool timeout: %s %s", request.method, request.url.path)
    return admission.Refusal(
        503, "the database is busy; send the request again after Retry-After seconds"
    ).response()


def _session(request: Request) -> Any:
    """The request's one transaction: committed when the endpoint has returned and its answer is
    serialised, rolled back if anything raised, and in either case ended (its connection back in the
    pool, its locks released) before the answer is sent (ISS-0052). A commit that fails is answered
    as the error it is (500; 503 for the pool timeout), never as the success the endpoint built.

    A refused approval or export is recorded only then, so the request never holds two connections, and
    nobody waits for its locks while it waits for the audit chain."""
    factory: sessionmaker[Session] = request.app.state.factory
    try:
        with factory.begin() as session:
            yield session
    except _SignOffRefused as refused:
        _record_refusal(factory, refused)
        raise


# scope="function": FastAPI exits the dependency after the endpoint and the response's validation and
# serialisation, before the response is sent. Its default for a yield dependency ("request") exits
# it only after the response has been sent, so the client could have a 201 / 202 for a write not yet
# committed, or never committed (ISS-0052).
SessionDep = Annotated[Session, Depends(_session, scope="function")]


# -- authentication -------------------------------------------------------------------------------


def _unauthorized() -> HTTPException:
    """The one 401 for a missing, malformed, unknown or revoked token (indistinguishable)."""
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "a valid bearer token is required",
        headers={"WWW-Authenticate": "Bearer"},
    )


AuthorizationHeader = Annotated[str | None, Header()]
TenantHeader = Annotated[str | None, Header()]  # validated only when it is used (_resolve_caller)


@dataclass(frozen=True)
class Caller:
    """Who is calling: the firm, and the user when a token authenticated the request (None only on
    the M0 header path, which exists in demo and test modes only)."""

    tenant_id: str
    user: User | None

    @property
    def actor(self) -> str:
        """The audit actor: the user id, or ``api`` on the header path (as at M0)."""
        return self.user.id if self.user is not None else "api"

    @classmethod
    def of(cls, user: User) -> Caller:
        return cls(tenant_id=user.tenant_id, user=user)


def _token_user(session: Session, authorization: str) -> User:
    """The user of an ``Authorization: Bearer`` header; 401, all alike, when it is malformed,
    unknown or revoked."""
    scheme, _, token = authorization.partition(" ")
    user = identity.authenticate(session, token.strip()) if scheme.lower() == "bearer" else None
    if user is None:
        raise _unauthorized()
    return user


def _resolve_caller(
    session: Session, settings: Settings, authorization: str | None, x_lodgr_tenant: str | None
) -> Caller:
    """The compatibility rule for pre-M3 endpoints (module docstring)."""
    if authorization is not None:
        user = _token_user(session, authorization)
        return Caller(tenant_id=user.tenant_id, user=user)
    if settings.mode is Mode.PRODUCTION:
        raise _unauthorized()
    if x_lodgr_tenant is None or not 1 <= len(x_lodgr_tenant) <= 64:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "send Authorization: Bearer <token>, or X-Lodgr-Tenant (1-64 characters)",
        )
    if session.get(Tenant, x_lodgr_tenant) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown tenant")
    return Caller(tenant_id=x_lodgr_tenant, user=None)


def _counted_as(request: Request, user: User | None) -> None:
    """The request's token authenticated as ``user``: count its requests as that user's
    (app/admission.py; counting only, never authorisation)."""
    if user is not None:
        admission.ticket_of(request.scope).identify(user.id)


def _caller(
    request: Request,
    session: SessionDep,
    authorization: AuthorizationHeader = None,
    x_lodgr_tenant: TenantHeader = None,
) -> Caller:
    caller = _resolve_caller(session, request.app.state.settings, authorization, x_lodgr_tenant)
    _counted_as(request, caller.user)
    return caller


def _user(request: Request, session: SessionDep, authorization: AuthorizationHeader = None) -> User:
    """M3 endpoints: a bearer token only, whatever the mode or other headers."""
    if authorization is None:
        raise _unauthorized()
    user = _token_user(session, authorization)
    _counted_as(request, user)
    return user


def _resolve_audit_caller(
    session: Session, settings: Settings, authorization: str | None, x_lodgr_tenant: str | None
) -> Caller:
    """``GET /api/audit/verify`` (ISS-0034): the pre-M3 rule (a token; the header path in demo and
    test modes only), except that a request with neither header is 401 like the M3 endpoints."""
    if authorization is None and x_lodgr_tenant is None:
        raise _unauthorized()
    return _resolve_caller(session, settings, authorization, x_lodgr_tenant)


def _audit_caller(
    request: Request,
    session: SessionDep,
    authorization: AuthorizationHeader = None,
    x_lodgr_tenant: TenantHeader = None,
) -> Caller:
    caller = _resolve_audit_caller(session, request.app.state.settings, authorization, x_lodgr_tenant)
    _counted_as(request, caller.user)
    return caller


CallerDep = Annotated[Caller, Depends(_caller)]
UserDep = Annotated[User, Depends(_user)]
AuditCallerDep = Annotated[Caller, Depends(_audit_caller)]

# Who may verify the firm's audit trail (ISS-0034, proposal pending a human decision): the roles
# that review and sign, since verification is the peer-review / quality-control check.
AUDIT_VERIFY_ROLES = frozenset({Role.PARTNER, Role.MANAGER})


def _require_role(user: User | None, roles: frozenset[Role], what: str) -> None:
    """403 unless ``user`` has one of ``roles``; the header path (no user) is not checked."""
    if user is not None and user.role not in roles:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"role {user.role} may not {what}")


def _require_partner(user: User, what: str) -> None:
    _require_role(user, frozenset({Role.PARTNER}), what)


def _firm_user_or_404(session: Session, tenant_id: str, user_id: str) -> User:
    user = session.scalar(select(User).where(User.id == user_id, User.tenant_id == tenant_id))
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown user")
    return user


def _user_view(user: User) -> UserView:
    return UserView(
        user_id=user.id,
        tenant_id=user.tenant_id,
        name=user.name,
        role=user.role,
        membership_body=user.membership_body,
        membership_number=user.membership_number,
        client_id=user.client_id,
    )


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC)  # stored as naive UTC (app.models.utcnow)


def _token_view(row: ApiToken) -> TokenView:
    return TokenView(
        token_id=row.id,
        user_id=row.user_id,
        label=row.label,
        created_at=_utc(row.created_at),
        revoked_at=_utc(row.revoked_at) if row.revoked_at is not None else None,
    )


_UserRefused = (
    identity.MembershipRequired,
    identity.MembershipTaken,
    identity.ClientIdInvalid,
    identity.UnknownClient,
    identity.LastPartner,
    identity.ConcurrentChange,
)


def _user_error(
    exc: identity.MembershipRequired
    | identity.MembershipTaken
    | identity.ClientIdInvalid
    | identity.UnknownClient
    | identity.LastPartner
    | identity.ConcurrentChange,
) -> HTTPException:
    """The answer to a refused user create or change (nothing has been written)."""
    if isinstance(exc, identity.MembershipTaken | identity.LastPartner | identity.ConcurrentChange):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    if isinstance(exc, identity.UnknownClient):
        return HTTPException(status.HTTP_404_NOT_FOUND, "unknown client")
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


_WORKFLOW_STATUS: dict[type[workflow.WorkflowError], int] = {
    workflow.Forbidden: status.HTTP_403_FORBIDDEN,
    workflow.NotFound: status.HTTP_404_NOT_FOUND,
    workflow.Conflict: status.HTTP_409_CONFLICT,
    workflow.InvalidEdit: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


def _workflow_error(exc: workflow.WorkflowError) -> HTTPException:
    """The HTTP answer to a refused workflow action (the transaction is rolled back)."""
    return HTTPException(_WORKFLOW_STATUS[type(exc)], str(exc))


_LODGR_ID = re.compile(r"[0-9a-f]{32}")  # app.models.new_id


class _SignOffRefused(HTTPException):
    """The answer to a refused approval or export, with the event the audit log gets of it (``_session``).

    The event says who asked, in their own firm, for which return and version, and the reason they are given;
    nothing else they sent. It is the same for another firm's return as for one that does not exist, and an id
    that Lodgr never gives out, which can be any text, is ``unknown``."""

    def __init__(
        self, exc: workflow.WorkflowError, action: str, user: User, return_id: str, version: str
    ) -> None:
        super().__init__(_WORKFLOW_STATUS[type(exc)], str(exc))
        self.event: dict[str, Any] = {  # read now: the rollback leaves nothing of ``user`` to read
            "tenant_id": user.tenant_id,
            "actor": user.id,
            "action": action,
            "subject": return_id if _LODGR_ID.fullmatch(return_id) else "unknown",
            "data": {"version": version, "reason": str(exc)},
        }


def _record_refusal(factory: sessionmaker[Session], refused: _SignOffRefused) -> None:
    """Append the refusal to the audit log in a transaction of its own. If that fails, the refusal is answered
    all the same and the server's log says so: without who asked, and with only the first line of the
    database's error, as the row may follow in the next."""
    try:
        with factory.begin() as session:
            audit.append(session, **refused.event)
    except Exception as exc:  # noqa: BLE001 - whatever it is, the answer stays the refusal
        cause = getattr(exc, "orig", None) or exc
        log.error(
            "the audit log lacks an event, %s of return %s, as it could not be written: %s: %s",
            refused.event["action"],
            refused.event["subject"],
            type(cause).__name__,
            str(cause).partition("\n")[0],
        )


_WITHDRAWAL_STATUS: dict[type[withdrawals.WithdrawalRefused], int] = {
    withdrawals.Forbidden: status.HTTP_403_FORBIDDEN,
    withdrawals.UnknownDocument: status.HTTP_404_NOT_FOUND,
    withdrawals.AlreadyWithdrawn: status.HTTP_409_CONFLICT,
}


def _withdrawal_error(exc: withdrawals.WithdrawalRefused) -> HTTPException:
    """The HTTP answer to a refused withdrawal (the transaction is rolled back)."""
    return HTTPException(_WITHDRAWAL_STATUS[type(exc)], str(exc))


ClientIdPath = Annotated[str, Path(min_length=1, max_length=64)]
IdPath = Annotated[str, Path(min_length=1, max_length=64)]


def _client_or_404(session: Session, caller: Caller, client_id: str) -> Client:
    """The caller's firm's client ``client_id`` if the caller may reach it; one 404 otherwise."""
    client = session.scalar(
        select(Client).where(
            Client.id == client_id,
            Client.tenant_id == caller.tenant_id,
            identity.client_scope(caller.user, Client.id),
        )
    )
    if client is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown client")
    return client


_JSON_TYPE_NAMES = {bool: "boolean", str: "string", int: "integer", float: "number"}


def _check_fact_types(settings: Settings, client: Client, facts: dict[str, Any]) -> None:
    """422 naming every fact whose JSON type differs from what the client's jurisdiction pack
    compares it with in ``applies_if``: such a fact could never match, so it would silently drop
    the client's deadlines. Values are refused, never coerced."""
    mistyped = mistyped_facts(load_pack(settings.packs_dir, client.jurisdiction).rules, facts)
    problems = [
        f"profile.{key}: expected {' or '.join(sorted(_JSON_TYPE_NAMES.get(t, t.__name__) for t in types))}, "
        f"the type the {client.jurisdiction} pack's applies_if compares it with"
        for key, types in sorted(mistyped.items())
    ]
    if problems:
        raise _unprocessable("; ".join(problems))


def _document_or_404(session: Session, caller: Caller, client_id: str, document_id: str) -> Document:
    """The document ``document_id`` of the caller's firm's client ``client_id`` if the caller may
    reach that client; one 404 otherwise."""
    doc = session.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.client_id == client_id,
            Document.tenant_id == caller.tenant_id,
            identity.client_scope(caller.user, Document.client_id),
        )
    )
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown document")
    return doc


def _task_client_id(session: Session) -> ColumnElement[Any]:
    """The client id a task's payload names, as text; NULL when it names none (no key, JSON null)
    or names one with anything but a JSON string (ISS-0037). Both databases render a JSON scalar as
    text here (PostgreSQL ``->>``: 5 -> '5', true -> 'true'; SQLite ``CAST(JSON_EXTRACT ...)``:
    5 -> '5', true -> '1'), so without the type check a number or boolean would reach a client user
    whose client id is that text. ``queue.enqueue`` stores only strings, so no stored task changes."""
    named = Task.payload["client_id"]
    if is_postgres(session):
        is_string = func.json_typeof(named) == "string"
    else:
        is_string = func.json_type(Task.payload, '$."client_id"') == "text"
    return case((is_string, named.as_string()))


def _task_or_404(session: Session, caller: Caller, task_id: str) -> Task:
    """The caller's firm's task ``task_id`` if the caller may reach the client its payload names (a
    client user: their own client only, so never a task that names no client); one 404 otherwise."""
    task = session.scalar(
        select(Task).where(
            Task.id == task_id,
            Task.tenant_id == caller.tenant_id,
            identity.client_scope(caller.user, _task_client_id(session)),
        )
    )
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown task")
    return task


def _task_view(session: Session, task: Task) -> TaskView:
    return TaskView(
        id=task.id,
        tenant_id=task.tenant_id,
        task_type=task.task_type,
        agent=task.agent,
        status=task.status,
        outcome=task.outcome,
        summary=task.summary,
        result=task.result,
        error=task.error,
        attempts=task.attempts,
        parent_id=task.parent_id,
        created_at=task.created_at,
        updated_at=task.updated_at,
        **withdrawals.check_task(session, task).view(),
    )


def _withdrawal_view(row: DocumentWithdrawal | None, caller: Caller) -> WithdrawalView | None:
    """A client user learns that and when, not why or by whom: the reason is the firm's own note."""
    if row is None:
        return None
    to_client = caller.user is not None and caller.user.role == Role.CLIENT
    return WithdrawalView(
        withdrawn_at=withdrawals.utc_text(row.withdrawn_at),
        withdrawn_by=None if to_client else row.withdrawn_by,
        reason=None if to_client else row.reason,
    )


def _document_view(doc: Document, withdrawal: DocumentWithdrawal | None, caller: Caller) -> DocumentView:
    return DocumentView(
        document_id=doc.id,
        client_id=doc.client_id,
        filename=doc.filename,
        content_type=doc.content_type,
        size=doc.size,
        sha256=doc.sha256,
        doc_type=doc.doc_type,
        withdrawn=_withdrawal_view(withdrawal, caller),
    )


# -- document upload ------------------------------------------------------------------------------
# The multipart body is parsed in memory, capped while it streams: Starlette would otherwise spool
# file parts over 1 MB to a plaintext temporary file on disk, and caps only non-file parts.
_MAX_UPLOAD_BODY = MAX_DOCUMENT_BYTES + 64 * 1024  # room for the multipart headers and `source`
_TOO_LARGE = f"documents are limited to {MAX_DOCUMENT_BYTES // (1024 * 1024)} MB"


class _InMemoryMultiPartParser(MultiPartParser):
    spool_max_size = _MAX_UPLOAD_BODY


@dataclass(frozen=True)
class _Upload:
    data: bytes
    meta: DocumentReceived  # the document.received payload, validated before anything is stored


async def _capped(stream: AsyncIterator[bytes]) -> AsyncGenerator[bytes]:
    total = 0
    async for chunk in stream:
        total += len(chunk)
        if total > _MAX_UPLOAD_BODY:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, _TOO_LARGE)
        yield chunk


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


async def _read_upload(request: Request, client_id: str) -> _Upload:
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise _unprocessable("send the document as multipart/form-data with a part named 'file'")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _MAX_UPLOAD_BODY:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, _TOO_LARGE)
    parser = _InMemoryMultiPartParser(
        request.headers, _capped(request.stream()), max_files=1, max_fields=1, max_part_size=1024
    )
    try:
        form = await parser.parse()
    except MultiPartException as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, exc.message) from exc
    except UnicodeError as exc:
        raise _unprocessable("the name of the file cannot be read in the charset the request names") from exc
    try:
        upload, source = form.get("file"), form.get("source", "portal")
        if not isinstance(upload, UploadFile):
            raise _unprocessable("multipart part 'file' (the document) is required")
        if found := storable.unfit({"filename": upload.filename, "content_type": upload.content_type}):
            raise found.refusal()
        data = await upload.read()
        if len(data) > MAX_DOCUMENT_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, _TOO_LARGE)
        if not data:
            raise _unprocessable("the document is empty")
        try:
            meta = DocumentReceived(
                client_id=client_id,
                source=source,  # validated: portal | email | whatsapp
                # The filename is metadata only (never a path). Identifiers in it are masked here,
                # once, so no listing, task payload or log can show them. Mail programs name the file in its
                # content type too, behind a ";": only the type that stands before that is kept (ISS-0129).
                filename=mask_text(upload.filename or ""),
                content_type=mask_text((upload.content_type or "").partition(";")[0].strip())
                or "application/octet-stream",
                sha256=hashlib.sha256(data).hexdigest(),
            )
        except ValidationError as exc:
            errors = exc.errors(include_url=False, include_input=False, include_context=False)
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, errors) from exc
        return _Upload(data=data, meta=meta)
    finally:
        await form.close()


def _store_upload(
    factory: sessionmaker[Session],
    store: DocumentStore,
    auth: _UploadAuth,
    first: Caller,
    upload: _Upload,
) -> DocumentUploaded:
    """Record, audit, queue and encrypt one upload in a single transaction. The body was read
    outside any transaction, so the upload is authorised again here, from scratch and before
    anything is written (ISS-0049): a token revoked, a role changed or a client user moved while
    it streamed gets the answer a fresh request would get (401 / 403 / 404) and nothing is stored."""
    meta = upload.meta
    with factory.begin() as session:
        caller, client = _authorise_upload(session, auth, meta.client_id)
        if (caller.tenant_id, caller.actor) != (first.tenant_id, first.actor):
            raise _unauthorized()  # a token never changes hands; refuse rather than act as another
        tenant_id = caller.tenant_id
        doc = Document(
            id=new_id(),
            tenant_id=tenant_id,
            client_id=client.id,
            filename=meta.filename,
            content_type=meta.content_type,
            size=len(upload.data),
            sha256=meta.sha256,
            source=meta.source,
        )
        session.add(doc)
        session.flush()
        audit.append(
            session,
            tenant_id=tenant_id,
            actor=caller.actor,
            action="document.uploaded",
            subject=doc.id,
            # Metadata only: never the bytes, and not the filename (it may name a person).
            data={
                "client_id": client.id,
                "source": meta.source,
                "content_type": meta.content_type,
                "size": doc.size,
                "sha256": meta.sha256,
            },
        )
        task = queue.enqueue(
            session,
            tenant_id=tenant_id,
            task_type="document.received",
            # The stored document's own id (ISS-0017), so Intake classifies exactly this upload
            # even when the same bytes were uploaded before and another worker runs that task.
            payload={**meta.model_dump(mode="json"), "document_id": doc.id},
            actor=caller.actor,
            requested_by=caller.user.id if caller.user is not None else None,
        )
        # Last, so a failure above stores nothing; the file is bound to this firm/client/id.
        store.put(tenant_id, client.id, doc.id, upload.data)
        return DocumentUploaded(
            document_id=doc.id,
            client_id=client.id,
            filename=doc.filename,
            content_type=doc.content_type,
            size=doc.size,
            sha256=doc.sha256,
            task_id=task.id,
        )


_UPLOAD_ROLES = PREPARING_ROLES | {Role.CLIENT}
_PROFILE_ROLES = PREPARING_ROLES
_RETURN_READERS = STAFF_ROLES  # client users get 403 on every /api/returns route


def _return_reader(user: UserDep) -> User:
    _require_role(user, _RETURN_READERS, "see returns")
    return user


ReturnReaderDep = Annotated[User, Depends(_return_reader)]


def _withdrawer(user: UserDep) -> User:
    """A named partner or manager, before anything of the request is looked at; ``withdrawals.withdraw``
    reads the role again when it writes."""
    try:
        withdrawals.require_role(user)
    except withdrawals.Forbidden as exc:
        raise _withdrawal_error(exc) from exc
    return user


WithdrawerDep = Annotated[User, Depends(_withdrawer)]


@dataclass(frozen=True)
class _UploadAuth:
    """What an upload is authorised with: the same inputs every time it is checked."""

    settings: Settings
    authorization: str | None
    x_lodgr_tenant: str | None


def _authorise_upload(session: Session, auth: _UploadAuth, client_id: str) -> tuple[Caller, Client]:
    """The token (or header), the upload role, then the client (scoped: a client user's other client
    is 404), in that order, read in ``session``."""
    caller = _resolve_caller(session, auth.settings, auth.authorization, auth.x_lodgr_tenant)
    _require_role(caller.user, _UPLOAD_ROLES, "upload documents")
    return caller, _client_or_404(session, caller, client_id)


def _upload_caller(factory: sessionmaker[Session], auth: _UploadAuth, client_id: str) -> Caller:
    """Authorise an upload in a short session of its own, before any of the body is read."""
    with factory() as session:
        return _authorise_upload(session, auth, client_id)[0]


def _routes(app: FastAPI) -> None:
    @app.get("/healthz")
    def healthz(request: Request) -> dict[str, str]:
        settings: Settings = request.app.state.settings
        return {"status": "ok", "mode": settings.mode.value, "version": __version__}

    @app.get("/api/agents")
    def agents() -> list[dict[str, Any]]:
        """What each agent is for (``job``), and what it does of that today (``today``, null for one that is not built)."""
        return [
            {
                "name": a.info.name,
                "title": a.info.title,
                "job": a.info.job,
                "today": a.info.today,
                "access": a.info.access.value,
                "pricing": a.info.pricing,
                "consumes": list(a.info.consumes),
                "emits": list(a.info.emits),
            }
            for a in AGENTS.values()
        ]

    @app.get("/api/task-types")
    def task_types() -> dict[str, dict[str, Any]]:
        return {
            name: {"agent": spec.agent, "payload_schema": spec.payload.model_json_schema()}
            for name, spec in TASK_TYPES.items()
        }

    @app.post("/api/tasks", status_code=status.HTTP_202_ACCEPTED)
    def create_task(body: TaskCreate, session: SessionDep, caller: CallerDep) -> TaskView:
        _require_role(caller.user, PREPARING_ROLES, "queue tasks")
        tenant_id = caller.tenant_id
        client_id = body.payload.get("client_id")
        if isinstance(client_id, str):
            _client_or_404(session, caller, client_id)
        try:
            task = queue.enqueue(
                session,
                tenant_id=tenant_id,
                task_type=body.task_type,
                payload=body.payload,
                actor=caller.actor,
                # The requester comes from the token only, never from the payload (ISS-0024 reads
                # it as the preparer: TaskRequester).
                requested_by=caller.user.id if caller.user is not None else None,
            )
        except UnknownTaskType as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown task_type {exc.args[0]!r}"
            ) from exc
        except queue.InvalidPayload as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                {"message": str(exc), "errors": storable.named(exc.errors)},
            ) from exc
        session.flush()
        session.refresh(task)
        return _task_view(session, task)

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: str, session: SessionDep, caller: CallerDep) -> TaskView:
        return _task_view(session, _task_or_404(session, caller, task_id))

    @app.get("/api/queue")
    def get_queue(session: SessionDep, user: UserDep) -> queue.QueueState:
        """How many of the firm's tasks wait for a worker, since when the first of them does, and how many a worker
        is at work on. A worker does one task at a time, so a wait alone does not mean that none is running."""
        _require_role(user, STAFF_ROLES, "see the queue")
        return queue.state(session, user.tenant_id, lease=LEASE)

    # -- users and API tokens (M3: bearer token only) ---------------------------------------

    @app.get("/api/me")
    def me(user: UserDep) -> UserView:
        return _user_view(user)

    @app.get("/api/users")
    def list_users(session: SessionDep, user: UserDep) -> list[UserView] | list[UserSummary]:
        """All the firm's users. A partner or manager gets every user's whole record; any other staff role
        gets ``user_id``, ``name`` and ``role`` of every user and no other field, for themselves too. The
        caller's role at the time of the request decides. A client user gets 403."""
        # A client user may not: the list names the firm's other clients through their users.
        _require_role(user, STAFF_ROLES, "list the firm's users")
        firm_users = select(User).where(User.tenant_id == user.tenant_id).order_by(User.created_at, User.id)
        if user.role in USER_RECORD_ROLES:
            return [_user_view(u) for u in session.scalars(firm_users)]
        # Only these three columns are read, so no other value of a user can reach the answer.
        rows = session.execute(firm_users.with_only_columns(User.id, User.name, User.role))
        return [UserSummary(user_id=row.id, name=row.name, role=row.role) for row in rows]

    @app.post("/api/users", status_code=status.HTTP_201_CREATED)
    def create_user(body: UserCreate, session: SessionDep, user: UserDep) -> UserView:
        _require_partner(user, "manage users")
        try:
            created = identity.create_user(
                session,
                tenant_id=user.tenant_id,
                name=body.name,
                role=body.role,
                membership_body=body.membership_body,
                membership_number=body.membership_number,
                client_id=body.client_id,
                actor=user.id,
            )
        except _UserRefused as exc:
            raise _user_error(exc) from exc
        return _user_view(created)

    @app.patch("/api/users/{user_id}")
    def update_user(user_id: IdPath, body: UserUpdate, session: SessionDep, user: UserDep) -> UserView:
        _require_partner(user, "manage users")
        target = _firm_user_or_404(session, user.tenant_id, user_id)
        try:
            identity.change_role(
                session,
                target,
                role=body.role,
                membership_body=body.membership_body,
                membership_number=body.membership_number,
                client_id=body.client_id,
                actor=user.id,
            )
        except _UserRefused as exc:
            raise _user_error(exc) from exc
        return _user_view(target)

    def _own_or_partner(session: Session, user: User, user_id: str, what: str) -> User:
        """The firm's user ``user_id`` (404 otherwise), if ``user`` is them or a partner (403)."""
        target = _firm_user_or_404(session, user.tenant_id, user_id)
        if target.id != user.id:
            _require_partner(user, what)
        return target

    @app.post("/api/users/{user_id}/tokens", status_code=status.HTTP_201_CREATED)
    def issue_token(
        user_id: IdPath, body: TokenCreate, request: Request, session: SessionDep, user: UserDep
    ) -> TokenIssued:
        target = _own_or_partner(session, user, user_id, "issue tokens for another user")
        label = mask_text(body.label) if body.label else None
        issued = identity.issue_token(session, target, label=label, actor=user.id)
        # Counted as its user's from its first request: more tokens never mean more requests at once.
        request.app.state.admission.learn(issued.token, issued.user_id)
        return TokenIssued(
            token_id=issued.token_id,
            user_id=issued.user_id,
            token=issued.token,
            created_at=_utc(issued.created_at),
        )

    @app.get("/api/users/{user_id}/tokens")
    def list_tokens(user_id: IdPath, session: SessionDep, user: UserDep) -> list[TokenView]:
        target = _own_or_partner(session, user, user_id, "list another user's tokens")
        rows = session.scalars(
            select(ApiToken)
            .where(ApiToken.tenant_id == user.tenant_id, ApiToken.user_id == target.id)
            .order_by(ApiToken.created_at, ApiToken.id)
        )
        return [_token_view(r) for r in rows]

    @app.delete("/api/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
    def revoke_token(token_id: IdPath, request: Request, session: SessionDep, user: UserDep) -> Response:
        row = session.scalar(
            select(ApiToken).where(ApiToken.id == token_id, ApiToken.tenant_id == user.tenant_id)
        )
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown token")
        if row.user_id != user.id:
            _require_partner(user, "revoke another user's tokens")
        try:
            identity.revoke_token(session, row, actor=user.id)
        except identity.ConcurrentChange as exc:
            raise _user_error(exc) from exc
        # Its requests (401 now) no longer count against its user's share.
        request.app.state.admission.forget(row.token_hash)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # -- returns (M3: bearer token only; another firm's return is 404) -------------------------

    @app.get("/api/returns")
    def list_returns(
        session: SessionDep,
        user: ReturnReaderDep,
        client_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ) -> list[ReturnSummary]:
        if client_id is not None:
            _client_or_404(session, Caller.of(user), client_id)
        return returns.list_returns(session, user.tenant_id, client_id)

    @app.get("/api/returns/{return_id}")
    def get_return(return_id: IdPath, session: SessionDep, user: ReturnReaderDep) -> ReturnView:
        ret = returns.find_return(session, user.tenant_id, return_id)
        if ret is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown return")
        return returns.return_view(session, ret)

    @app.patch("/api/returns/{return_id}")
    def edit_return(return_id: IdPath, body: ReturnEdit, session: SessionDep, user: UserDep) -> ReturnView:
        try:
            ret = workflow.edit(session, user, return_id, body.version, body.figures)
        except workflow.WorkflowError as exc:
            raise _workflow_error(exc) from exc
        return returns.return_view(session, ret)

    @app.post("/api/returns/{return_id}/dry-run", status_code=status.HTTP_201_CREATED)
    def dry_run_return(
        return_id: IdPath, body: DryRunCreate, session: SessionDep, user: UserDep
    ) -> DryRunView:
        try:
            run = workflow.dry_run(session, user, return_id, body.version)
        except workflow.WorkflowError as exc:
            raise _workflow_error(exc) from exc
        return DryRunView(
            dry_run_id=run.row.id,
            return_id=run.row.return_id,
            version=run.row.version,
            export=run.export.document,
            export_sha256=run.row.export_sha256,
            report=run.row.report,
        )

    @app.post("/api/returns/{return_id}/request-review")
    def request_review(
        return_id: IdPath, body: ReviewRequest, session: SessionDep, user: UserDep
    ) -> ReturnView:
        try:
            ret = workflow.request_review(session, user, return_id, body.version, body.dry_run_id)
        except workflow.WorkflowError as exc:
            raise _workflow_error(exc) from exc
        return returns.return_view(session, ret)

    @app.post("/api/returns/{return_id}/approve", status_code=status.HTTP_201_CREATED)
    def approve_return(
        return_id: IdPath, body: ApprovalCreate, session: SessionDep, user: UserDep
    ) -> ApprovalView:
        try:
            approval = workflow.approve(session, user, return_id, body.version, body.acknowledged_flags)
        except workflow.WorkflowError as exc:
            raise _SignOffRefused(exc, "return.approval_refused", user, return_id, body.version) from exc
        return ApprovalView.model_validate(returns.approval_record(approval, invalidated=False))

    @app.post("/api/returns/{return_id}/reopen")
    def reopen_return(
        return_id: IdPath, body: ReopenRequest, session: SessionDep, user: UserDep
    ) -> ReturnView:
        try:
            ret = workflow.reopen(session, user, return_id, body.reason)
        except workflow.WorkflowError as exc:
            raise _workflow_error(exc) from exc
        return returns.return_view(session, ret)

    # Execute = export only: a file for a human to upload. No route files, lodges or submits a
    # return, and nothing here makes an outbound call.
    @app.post("/api/returns/{return_id}/exports", status_code=status.HTTP_201_CREATED)
    def export_return(
        return_id: IdPath, body: ExportCreate, session: SessionDep, user: UserDep
    ) -> ExportView:
        try:
            row = workflow.export(session, user, return_id, body.version, body.dry_run_id, body.format)
        except workflow.WorkflowError as exc:
            raise _SignOffRefused(exc, "return.export_refused", user, return_id, body.version) from exc
        ret = session.get_one(Return, row.return_id)
        return ExportView.model_validate(returns.export_records(session, ret, [row])[0])

    @app.get("/api/returns/{return_id}/exports/{export_id}/content")
    def get_export_content(
        return_id: IdPath, export_id: IdPath, session: SessionDep, user: ReturnReaderDep
    ) -> Response:
        ret = returns.find_return(session, user.tenant_id, return_id)
        row = returns.find_export(session, ret, export_id) if ret is not None else None
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown export")
        if hashlib.sha256(row.content).hexdigest() != row.sha256:
            log.error("export %s of return %s failed its integrity check", row.id, row.return_id)
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR, "the stored export failed its integrity check"
            )
        return Response(
            content=row.content,
            media_type="application/json" if row.format == "json" else "text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="{row.filename}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.put("/api/clients/{client_id}/profile")
    def put_client_profile(
        client_id: Annotated[str, Path(min_length=1, max_length=64)],
        body: ClientProfileUpdate,
        request: Request,
        session: SessionDep,
        caller: CallerDep,
    ) -> ClientProfileView:
        _require_role(caller.user, _PROFILE_ROLES, "change client profiles")
        tenant_id = caller.tenant_id
        client = _client_or_404(session, caller, client_id)
        facts = body.facts()
        _check_fact_types(request.app.state.settings, client, facts)
        if is_postgres(session):
            # One profile of a client after the other (ISS-0100): whoever comes second waits here, then finds the profile
            # of the first and replaces it. Nobody waits in a circle: who holds a client goes on to the profile, or to a
            # return, and to the audit chain, and nobody who holds one of those waits for a client.
            session.execute(
                select(Client.id)
                .where(Client.id == client.id, Client.tenant_id == tenant_id)
                .with_for_update(key_share=True)
            )
        row = session.scalar(
            select(ClientProfile).where(
                ClientProfile.client_id == client.id, ClientProfile.tenant_id == tenant_id
            )
        )
        if row is None:
            session.add(ClientProfile(client_id=client.id, tenant_id=tenant_id, facts=facts))
        else:
            row.facts = facts
        audit.append(
            session,
            tenant_id=tenant_id,
            actor=caller.actor,
            action="client.profile_set",
            subject=client.id,
            data={"profile": facts},
        )
        return ClientProfileView(client_id=client.id, profile=facts)

    @app.post("/api/clients/{client_id}/documents", status_code=status.HTTP_201_CREATED)
    async def upload_document(
        client_id: ClientIdPath,
        request: Request,
        authorization: AuthorizationHeader = None,
        x_lodgr_tenant: TenantHeader = None,
    ) -> DocumentUploaded:
        """Multipart part ``file`` (the document) and optional ``source`` (portal | email | whatsapp).

        No database transaction is held while the body streams in: the token, role and client are
        checked first (401 / 403 / 404 before reading anything), then all again when the document
        is recorded (ISS-0049). Nor is a turn of the API's capacity (ISS-0051): it is given back
        while the body streams and waited for again (503 if none comes in time) before recording;
        the request still counts against its user's share throughout. The body is timed per part
        (ISS-0053): a large document on a slow link is not cut while it keeps arriving; a stall of
        ``LODGR_API_BODY_TIMEOUT_SECONDS`` is 408.
        """
        factory: sessionmaker[Session] = request.app.state.factory
        ticket = admission.ticket_of(request.scope)
        auth = _UploadAuth(request.app.state.settings, authorization, x_lodgr_tenant)
        caller = await run_in_threadpool(_upload_caller, factory, auth, client_id)
        _counted_as(request, caller.user)
        ticket.release_turn()
        admission.body_deadline_of(request.scope).per_chunk()
        upload = await _read_upload(request, client_id)
        await ticket.take_turn()
        store: DocumentStore = request.app.state.documents
        return await run_in_threadpool(_store_upload, factory, store, auth, caller, upload)

    @app.get("/api/clients/{client_id}/documents")
    def list_documents(client_id: ClientIdPath, session: SessionDep, caller: CallerDep) -> list[DocumentView]:
        tenant_id = caller.tenant_id
        client = _client_or_404(session, caller, client_id)
        docs = session.execute(
            select(Document, DocumentWithdrawal)
            .outerjoin(DocumentWithdrawal, DocumentWithdrawal.document_id == Document.id)
            .where(Document.tenant_id == tenant_id, Document.client_id == client.id)
            .order_by(Document.seq)
        )
        return [_document_view(doc, withdrawal, caller) for doc, withdrawal in docs]

    @app.get("/api/clients/{client_id}/documents/{document_id}")
    def get_document(
        client_id: ClientIdPath, document_id: ClientIdPath, session: SessionDep, caller: CallerDep
    ) -> DocumentView:
        doc = _document_or_404(session, caller, client_id, document_id)
        return _document_view(doc, withdrawals.withdrawal_of(session, doc), caller)

    @app.post("/api/clients/{client_id}/documents/{document_id}/withdraw")
    def withdraw_document(
        client_id: ClientIdPath,
        document_id: ClientIdPath,
        body: WithdrawalRequest,
        session: SessionDep,
        user: WithdrawerDep,
    ) -> DocumentView:
        """Stop using a wrongly uploaded or replaced document (ISS-0062). Nothing is deleted: it stays in
        the list and its content can still be read. A bearer token only: the log names a person."""
        try:
            doc, withdrawal = withdrawals.withdraw(session, user, client_id, document_id, body.reason)
        except withdrawals.WithdrawalRefused as exc:
            raise _withdrawal_error(exc) from exc
        return _document_view(doc, withdrawal, Caller.of(user))

    @app.get("/api/clients/{client_id}/documents/{document_id}/content")
    def get_document_content(
        client_id: ClientIdPath,
        document_id: ClientIdPath,
        request: Request,
        session: SessionDep,
        caller: CallerDep,
    ) -> Response:
        doc = _document_or_404(session, caller, client_id, document_id)
        store: DocumentStore = request.app.state.documents
        try:
            data = store.get(caller.tenant_id, doc.client_id, doc.id)
        except DocumentIntegrityError as exc:
            log.error("document %s could not be read from the store: %s", doc.id, exc)
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR, "the stored document failed its integrity check"
            ) from exc
        # Always a download, never rendered: the uploaded content type is the client's claim.
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/audit/verify")
    def audit_verify(
        session: SessionDep,
        caller: AuditCallerDep,
        anchor: Annotated[str | None, Query(pattern=r"^[0-9a-fA-F]{64}$")] = None,
    ) -> dict[str, Any]:
        """Whether the audit chain verifies, and how many of its events are the caller's firm's.

        The chain is one chain across firms, so ``ok`` covers all of it; nothing else in the answer
        depends on another firm's events (no chain head, global count or failure position).

        ``anchor`` is the ``audit_hash`` of an export that the firm copied out of Lodgr. ``anchor_found`` then
        says whether the log still has that event, and ``ok`` is true only if it has: no event up to it was
        changed or taken out since the hash was copied. Events after it can be gone, changed or made up all
        the same, and without an anchor any can, if somebody with access to the database computed the hashes
        from there on anew. Any other hash, another firm's or that of an event that is no export, is answered
        like one that nobody has.
        """
        _require_role(caller.user, AUDIT_VERIFY_ROLES, "verify the audit trail")
        report = audit.verify_for_firm(session, caller.tenant_id, anchor.lower() if anchor else None)
        answer: dict[str, Any] = {"ok": report.ok, "events": report.events}
        return answer if report.anchor_found is None else answer | {"anchor_found": report.anchor_found}

    @app.get("/api/trust")
    def trust(request: Request) -> dict[str, Any]:
        settings: Settings = request.app.state.settings
        return {
            "mode": settings.mode.value,
            "outbound_hosts": settings.outbound_hosts(),
            "connectors": [
                {
                    "name": c.name,
                    "title": c.title,
                    "kind": c.kind,
                    "verified_live": c.verified_live,
                    "production_hosts": list(c.hosts),
                }
                for c in CONNECTORS.values()
            ],
            "model_provider": settings.model_provider,
            "disclaimer": DISCLAIMER,
        }
