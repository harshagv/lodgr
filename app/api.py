"""HTTP API.

M0 has no authentication: the tenant comes from the ``X-Lodgr-Tenant`` header, which is acceptable
only because the app binds to loopback and production mode refuses to start (app.config.check).
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Request, Response, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app import __version__, audit, queue
from app.agents import AGENTS
from app.config import Mode, Settings, check, load_settings
from app.connectors import CONNECTORS
from app.db import init_db, make_engine, make_session_factory
from app.documents import MAX_DOCUMENT_BYTES, DocumentIntegrityError, DocumentKeyError, DocumentStore
from app.masking import install_log_masking, mask_text
from app.models import Client, ClientProfile, Document, Task, Tenant, new_id
from app.schemas import (
    ClientProfileUpdate,
    ClientProfileView,
    DocumentUploaded,
    DocumentView,
    TaskCreate,
    TaskView,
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
    settings = settings or load_settings()
    problems = check(settings)
    if problems:
        raise StartupRefused("; ".join(problems))
    install_log_masking()
    try:
        documents = DocumentStore.open(settings)
    except DocumentKeyError as exc:
        raise StartupRefused(str(exc)) from exc

    engine = make_engine(settings.database_url)
    init_db(engine)
    factory = make_session_factory(engine)
    if settings.mode is Mode.DEMO:
        seed_demo(factory)

    app = FastAPI(
        title="Lodgr",
        version=__version__,
        description="Agents prepare. You sign.",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.factory = factory
    app.state.documents = documents
    _routes(app)
    return app


def _session(request: Request) -> Any:
    factory: sessionmaker[Session] = request.app.state.factory
    with factory.begin() as session:
        yield session


SessionDep = Annotated[Session, Depends(_session)]


def _tenant(session: SessionDep, x_lodgr_tenant: Annotated[str, Header(min_length=1, max_length=64)]) -> str:
    if session.get(Tenant, x_lodgr_tenant) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown tenant")
    return x_lodgr_tenant


TenantDep = Annotated[str, Depends(_tenant)]
ClientIdPath = Annotated[str, Path(min_length=1, max_length=64)]


def _client_or_404(session: Session, tenant_id: str, client_id: str) -> Client:
    client = session.scalar(select(Client).where(Client.id == client_id, Client.tenant_id == tenant_id))
    if client is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown client")
    return client


def _document_or_404(session: Session, tenant_id: str, client_id: str, document_id: str) -> Document:
    doc = session.scalar(
        select(Document).where(
            Document.id == document_id, Document.client_id == client_id, Document.tenant_id == tenant_id
        )
    )
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown document")
    return doc


def _document_view(doc: Document) -> DocumentView:
    return DocumentView(
        document_id=doc.id,
        client_id=doc.client_id,
        filename=doc.filename,
        content_type=doc.content_type,
        size=doc.size,
        sha256=doc.sha256,
        doc_type=doc.doc_type,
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
    try:
        upload, source = form.get("file"), form.get("source", "portal")
        if not isinstance(upload, UploadFile):
            raise _unprocessable("multipart part 'file' (the document) is required")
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
                # once, so no listing, task payload or log can show them.
                filename=mask_text(upload.filename or ""),
                content_type=upload.content_type or "application/octet-stream",
                sha256=hashlib.sha256(data).hexdigest(),
            )
        except ValidationError as exc:
            errors = exc.errors(include_url=False, include_input=False, include_context=False)
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, errors) from exc
        return _Upload(data=data, meta=meta)
    finally:
        await form.close()


def _store_upload(
    factory: sessionmaker[Session], store: DocumentStore, tenant_id: str, upload: _Upload
) -> DocumentUploaded:
    """Record, audit, queue and encrypt one upload in a single transaction (the client is re-checked
    here because the body was read outside any transaction)."""
    meta = upload.meta
    with factory.begin() as session:
        client = _client_or_404(session, tenant_id, meta.client_id)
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
            actor="api",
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
            payload=meta.model_dump(mode="json"),
            actor="api",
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


def _require_client(factory: sessionmaker[Session], tenant_id: str, client_id: str) -> None:
    with factory() as session:
        if session.get(Tenant, tenant_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown tenant")
        _client_or_404(session, tenant_id, client_id)


def _routes(app: FastAPI) -> None:
    @app.get("/healthz")
    def healthz(request: Request) -> dict[str, str]:
        settings: Settings = request.app.state.settings
        return {"status": "ok", "mode": settings.mode.value, "version": __version__}

    @app.get("/api/agents")
    def agents() -> list[dict[str, Any]]:
        return [
            {
                "name": a.info.name,
                "title": a.info.title,
                "job": a.info.job,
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
    def create_task(body: TaskCreate, session: SessionDep, tenant_id: TenantDep) -> TaskView:
        client_id = body.payload.get("client_id")
        if isinstance(client_id, str):
            client = session.get(Client, client_id)
            if client is None or client.tenant_id != tenant_id:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown client")
        try:
            task = queue.enqueue(
                session, tenant_id=tenant_id, task_type=body.task_type, payload=body.payload, actor="api"
            )
        except UnknownTaskType as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown task_type {exc.args[0]!r}"
            ) from exc
        except queue.InvalidPayload as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, {"message": str(exc), "errors": exc.errors}
            ) from exc
        session.flush()
        session.refresh(task)
        return TaskView.model_validate(task)

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: str, session: SessionDep, tenant_id: TenantDep) -> TaskView:
        task = session.scalar(select(Task).where(Task.id == task_id, Task.tenant_id == tenant_id))
        if task is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown task")
        return TaskView.model_validate(task)

    @app.put("/api/clients/{client_id}/profile")
    def put_client_profile(
        client_id: Annotated[str, Path(min_length=1, max_length=64)],
        body: ClientProfileUpdate,
        session: SessionDep,
        tenant_id: TenantDep,
    ) -> ClientProfileView:
        client = session.scalar(select(Client).where(Client.id == client_id, Client.tenant_id == tenant_id))
        if client is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown client")
        facts = body.facts()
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
            actor="api",
            action="client.profile_set",
            subject=client.id,
            data={"profile": facts},
        )
        return ClientProfileView(client_id=client.id, profile=facts)

    @app.post("/api/clients/{client_id}/documents", status_code=status.HTTP_201_CREATED)
    async def upload_document(
        client_id: ClientIdPath,
        request: Request,
        x_lodgr_tenant: Annotated[str, Header(min_length=1, max_length=64)],
    ) -> DocumentUploaded:
        """Multipart part ``file`` (the document) and optional ``source`` (portal | email | whatsapp).

        No database transaction is held while the body streams in: the firm and client are checked
        first (404 before reading anything), then again when the document is recorded.
        """
        factory: sessionmaker[Session] = request.app.state.factory
        await run_in_threadpool(_require_client, factory, x_lodgr_tenant, client_id)
        upload = await _read_upload(request, client_id)
        store: DocumentStore = request.app.state.documents
        return await run_in_threadpool(_store_upload, factory, store, x_lodgr_tenant, upload)

    @app.get("/api/clients/{client_id}/documents")
    def list_documents(
        client_id: ClientIdPath, session: SessionDep, tenant_id: TenantDep
    ) -> list[DocumentView]:
        client = _client_or_404(session, tenant_id, client_id)
        docs = session.scalars(
            select(Document)
            .where(Document.tenant_id == tenant_id, Document.client_id == client.id)
            .order_by(Document.seq)
        )
        return [_document_view(d) for d in docs]

    @app.get("/api/clients/{client_id}/documents/{document_id}")
    def get_document(
        client_id: ClientIdPath, document_id: ClientIdPath, session: SessionDep, tenant_id: TenantDep
    ) -> DocumentView:
        return _document_view(_document_or_404(session, tenant_id, client_id, document_id))

    @app.get("/api/clients/{client_id}/documents/{document_id}/content")
    def get_document_content(
        client_id: ClientIdPath,
        document_id: ClientIdPath,
        request: Request,
        session: SessionDep,
        tenant_id: TenantDep,
    ) -> Response:
        doc = _document_or_404(session, tenant_id, client_id, document_id)
        store: DocumentStore = request.app.state.documents
        try:
            data = store.get(tenant_id, doc.client_id, doc.id)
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
    def audit_verify(session: SessionDep) -> dict[str, Any]:
        report = audit.verify(session)
        return {
            "ok": report.ok,
            "events": report.events,
            "last_hash": report.last_hash,
            "first_bad_seq": report.first_bad_seq,
            "reason": report.reason,
        }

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
