"""HTTP API.

M0 has no authentication: the tenant comes from the ``X-Lodgr-Tenant`` header, which is acceptable
only because the app binds to loopback and production mode refuses to start (app.config.check).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import __version__, audit, queue
from app.agents import AGENTS
from app.config import Mode, Settings, check, load_settings
from app.connectors import CONNECTORS
from app.db import init_db, make_engine, make_session_factory
from app.masking import install_log_masking
from app.models import Client, ClientProfile, Task, Tenant
from app.schemas import ClientProfileUpdate, ClientProfileView, TaskCreate, TaskView
from app.seed import seed_demo
from app.task_types import TASK_TYPES, UnknownTaskType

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
