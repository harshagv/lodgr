"""Worker loop: claim a task, run its agent, validate the result, store it, enqueue what it emits."""

from __future__ import annotations

import logging
import os
import socket
import threading
from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app import audit, queue
from app.agents import AGENTS, Agent, AgentContext
from app.config import Settings
from app.documents import DocumentStore
from app.models import Document, Task
from app.returns import service as returns
from app.schemas import AgentResult
from app.task_types import DocumentClassified, spec_for
from app.tenant_data import TenantReader

log = logging.getLogger("lodgr.orchestrator")

LEASE = timedelta(minutes=10)


class AgentContractError(RuntimeError):
    """The agent returned something that breaks the queue contract."""


def _document_filter(tenant_id: str, classified: DocumentClassified) -> tuple[Any, ...]:
    return (
        Document.tenant_id == tenant_id,
        Document.client_id == classified.client_id,
        Document.id == classified.document_id,
    )


def _record_doc_type(session: Session, task: Task, classified: DocumentClassified, *, actor: str) -> None:
    session.execute(
        update(Document)
        .where(*_document_filter(task.tenant_id, classified))
        .values(doc_type=classified.doc_type)
    )
    audit.append(
        session,
        tenant_id=task.tenant_id,
        actor=actor,
        action="document.classified",
        subject=classified.document_id,
        data={"client_id": classified.client_id, "doc_type": classified.doc_type, "task_id": task.id},
    )


class Orchestrator:
    def __init__(
        self,
        factory: sessionmaker[Session],
        settings: Settings,
        *,
        agents: dict[str, Agent] | None = None,
        worker_id: str | None = None,
        only_agents: frozenset[str] | None = None,
    ) -> None:
        self.factory = factory
        self.settings = settings
        self.agents = agents if agents is not None else AGENTS
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self.only_agents = only_agents
        self.documents = DocumentStore.open(settings)

    def run_once(self) -> str | None:
        """Process at most one task. Returns its id, or None when the queue is empty."""
        task = queue.claim(self.factory, self.worker_id, agents=self.only_agents)
        if task is None:
            return None
        actor = f"agent:{task.agent}"
        try:
            result = self._precheck(task) or self._run_agent(task)
            self._check_emits(task, result)
            classified = self._classification(task, result)
            draft = self._return_draft(task, result)
        except Exception as exc:  # noqa: BLE001 - any agent failure is recorded, never fatal
            log.warning("task %s (%s) failed: %s", task.id, task.task_type, exc)
            with self.factory.begin() as session:
                fail_task = session.get_one(Task, task.id)
                queue.fail(session, fail_task, f"{type(exc).__name__}: {exc}", actor=actor)
            return task.id

        with self.factory.begin() as session:
            done = session.get_one(Task, task.id)
            if draft is not None:
                result = returns.record_draft(session, draft)
            queue.complete(session, done, result, actor=actor)
            if classified is not None:
                _record_doc_type(session, task, classified, actor=actor)
            for emitted in result.emits:
                queue.enqueue(
                    session,
                    tenant_id=task.tenant_id,
                    task_type=emitted.task_type,
                    payload=emitted.payload,
                    actor=actor,
                    parent_id=task.id,
                )
        log.info("task %s (%s) -> %s", task.id, task.task_type, result.outcome.value)
        return task.id

    def _precheck(self, task: Task) -> AgentResult | None:
        """A refusal decided before the agent runs: a return draft with no named preparer, or for a
        return that may no longer be redrafted (app.returns.service)."""
        if task.task_type != returns.DRAFT_TASK:
            return None
        with self.factory() as session:
            return returns.precheck(session, task)

    def _return_draft(self, task: Task, result: AgentResult) -> returns.PendingDraft | None:
        """The return draft in Returns Prep's result, validated against its task; the orchestrator
        records it (agents only read), in the same transaction that stores the result."""
        if task.task_type != returns.DRAFT_TASK:
            return None
        try:
            return returns.pending_draft(task, result)
        except returns.DraftContractError as exc:
            raise AgentContractError(f"agent {task.agent} returned an invalid draft: {exc}") from exc

    def _run_agent(self, task: Task) -> AgentResult:
        spec = spec_for(task.task_type)
        agent = self.agents.get(spec.agent)
        if agent is None:
            raise AgentContractError(f"no agent registered for {spec.agent!r}")
        payload = spec.payload.model_validate(task.payload)
        ctx = AgentContext(
            tenant_id=task.tenant_id,
            task_id=task.id,
            settings=self.settings,
            data=TenantReader(self.factory, task.tenant_id, self.documents),
        )
        raw = agent.handle(ctx, payload)
        try:
            # Re-validate even typed results: an agent may have built one with model_construct.
            return AgentResult.model_validate(raw.model_dump() if isinstance(raw, AgentResult) else raw)
        except ValidationError as exc:
            raise AgentContractError(f"agent {spec.agent} returned an invalid result: {exc}") from exc

    def _check_emits(self, task: Task, result: AgentResult) -> None:
        declared = self.agents[task.agent].info.emits
        for emitted in result.emits:
            if emitted.task_type not in declared:
                raise AgentContractError(
                    f"agent {task.agent} emitted {emitted.task_type!r}, which it does not declare"
                )
            try:
                spec_for(emitted.task_type).payload.model_validate(emitted.payload)
            except ValidationError as exc:
                raise AgentContractError(
                    f"agent {task.agent} emitted an invalid {emitted.task_type} payload: {exc}"
                ) from exc

    def _classification(self, task: Task, result: AgentResult) -> DocumentClassified | None:
        """The doc_type Intake's ``document.received`` result gives the document it names (its
        ``data.document_id``), checked against the task's firm and client; None if it names none.

        Agents only read (``TenantReader``), so the orchestrator records the classification, in
        the same transaction that stores the result.
        """
        if task.task_type != "document.received" or result.data.get("document_id") is None:
            return None
        try:
            classified = DocumentClassified.model_validate(
                {
                    "client_id": task.payload["client_id"],
                    "document_id": result.data["document_id"],
                    "doc_type": result.data.get("doc_type"),
                }
            )
        except ValidationError as exc:
            raise AgentContractError(f"agent {task.agent} returned an invalid classification: {exc}") from exc
        with self.factory() as session:
            found = session.scalar(select(Document.id).where(*_document_filter(task.tenant_id, classified)))
        if found is None:
            raise AgentContractError(f"agent {task.agent} classified a document its task does not own")
        return classified

    def run_forever(self, stop: threading.Event, *, poll_seconds: float = 1.0) -> None:
        log.info("worker %s started", self.worker_id)
        while not stop.is_set():
            queue.requeue_stale(self.factory, lease=LEASE)
            while not stop.is_set() and self.run_once() is not None:
                pass
            stop.wait(poll_seconds)
        log.info("worker %s stopped", self.worker_id)
