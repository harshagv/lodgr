"""Worker loop: claim a task, run its agent, validate the result, apply the writes it proposes, store
it, enqueue what it emits."""

from __future__ import annotations

import logging
import os
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass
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
from app.schemas import AgentResult, ClassifyDocument, DraftReturn, Outcome, ProposedWrite
from app.task_types import DocumentClassified, spec_for
from app.tenant_data import TenantReader

log = logging.getLogger("lodgr.orchestrator")

LEASE = timedelta(minutes=10)


class AgentContractError(RuntimeError):
    """The agent returned something that breaks the queue contract."""


# -- Proposed writes (ISS-0041) ---------------------------------------------------------------------
# Agents only read. Every write an agent's work calls for goes through one path: the kinds its task
# type declares (TaskSpec.writes) are read from its result as typed proposals (app.schemas), then
# ``apply_writes`` checks each against the task and applies them all in the transaction that
# completes the task. A kind not registered here, or not declared for the task type, is refused.


@dataclass(frozen=True)
class WriteKind:
    """How one kind of proposed write is read from a result, checked against its task and applied.

    ``read`` returns the typed proposal or None (nothing proposed) and raises AgentContractError
    when the result's proposal is malformed. ``check`` raises AgentContractError unless the
    proposal fits the task: its firm (always ``task.tenant_id``, never from the proposal), its
    client and the object it names. ``apply`` writes and audits, and returns the task's result.
    """

    read: Callable[[Task, AgentResult], ProposedWrite | None]
    check: Callable[[Session, Task, ProposedWrite], None]
    apply: Callable[[Session, Task, ProposedWrite, AgentResult, str], AgentResult]


def _as[W: ProposedWrite](task: Task, write: ProposedWrite, kind: type[W]) -> W:
    if not isinstance(write, kind):
        raise AgentContractError(f"agent {task.agent} proposed a malformed {write.kind!r} write")
    return write


# document.classify: Intake's ``document.received`` result names the document (``data.document_id``)
# and its doc_type; it must be this firm's document of the task payload's client (ISS-0017).


def _document_filter(tenant_id: str, write: ClassifyDocument) -> tuple[Any, ...]:
    return (
        Document.tenant_id == tenant_id,
        Document.client_id == write.client_id,
        Document.id == write.document_id,
    )


def _read_classification(task: Task, result: AgentResult) -> ClassifyDocument | None:
    if result.data.get("document_id") is None:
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
    return ClassifyDocument(**classified.model_dump())


def _check_classification(session: Session, task: Task, write: ProposedWrite) -> None:
    classified = _as(task, write, ClassifyDocument)
    found = None
    if classified.client_id == task.payload.get("client_id"):
        found = session.scalar(select(Document.id).where(*_document_filter(task.tenant_id, classified)))
    if found is None:
        raise AgentContractError(f"agent {task.agent} classified a document its task does not own")


def _apply_classification(
    session: Session, task: Task, write: ProposedWrite, result: AgentResult, actor: str
) -> AgentResult:
    classified = _as(task, write, ClassifyDocument)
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
    return result


# return.draft: Returns Prep's ``return.draft_requested`` result carries the draft's content
# (``data.content``) for the client, form and period the task names; app.returns.service records it
# (as the requesting preparer) and its result replaces the agent's.


def _read_draft(task: Task, result: AgentResult) -> DraftReturn | None:
    try:
        return returns.pending_draft(task, result)
    except returns.DraftContractError as exc:
        raise AgentContractError(f"agent {task.agent} returned an invalid draft: {exc}") from exc


def _check_draft(session: Session, task: Task, write: ProposedWrite) -> None:
    del session  # the firm, client and preparer checks run in record_draft, which refuses
    try:
        returns.check_draft(task, _as(task, write, DraftReturn))
    except returns.DraftContractError as exc:
        raise AgentContractError(f"agent {task.agent} returned an invalid draft: {exc}") from exc


def _apply_draft(
    session: Session, task: Task, write: ProposedWrite, result: AgentResult, actor: str
) -> AgentResult:
    del result, actor  # the recorded draft is the task's result; its actor is the preparer
    return returns.record_draft(session, task, _as(task, write, DraftReturn))


WRITE_KINDS: dict[str, WriteKind] = {
    "document.classify": WriteKind(_read_classification, _check_classification, _apply_classification),
    "return.draft": WriteKind(_read_draft, _check_draft, _apply_draft),
}


def _kind(task: Task, kind: str) -> WriteKind:
    if kind not in spec_for(task.task_type).writes or kind not in WRITE_KINDS:
        raise AgentContractError(
            f"agent {task.agent} proposed a {kind!r} write, which {task.task_type} may not"
        )
    return WRITE_KINDS[kind]


def proposed_writes(task: Task, result: AgentResult) -> list[ProposedWrite]:
    """The typed writes ``result`` proposes: each kind ``task``'s type declares, read from it."""
    found = (_kind(task, kind).read(task, result) for kind in spec_for(task.task_type).writes)
    return [write for write in found if write is not None]


def apply_writes(
    session: Session, task: Task, result: AgentResult, writes: list[ProposedWrite], *, actor: str
) -> AgentResult:
    """The one step that performs agent-proposed writes, in the caller's transaction (the one that
    completes ``task``): every proposal is checked against the task before any is applied, then each
    is applied and audited. Returns the task's result (a recorded draft replaces the agent's).
    Raises AgentContractError for an unknown, undeclared or invalid proposal; the caller then rolls
    back, so nothing is written, and records the failure on the task."""
    kinds = [_kind(task, write.kind) for write in writes]
    for kind, write in zip(kinds, writes, strict=True):
        kind.check(session, task, write)
    for kind, write in zip(kinds, writes, strict=True):
        result = kind.apply(session, task, write, result, actor)
    return result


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
            writes = proposed_writes(task, result)
        except Exception as exc:  # noqa: BLE001 - any agent failure is recorded, never fatal
            self._fail(task, exc, actor=actor)
            return task.id

        try:
            with self.factory.begin() as session:
                done = session.get_one(Task, task.id)
                result = apply_writes(session, task, result, writes, actor=actor)
                queue.complete(session, done, result, actor=actor)
                for emitted in result.emits:
                    queue.enqueue(
                        session,
                        tenant_id=task.tenant_id,
                        task_type=emitted.task_type,
                        payload=emitted.payload,
                        actor=actor,
                        parent_id=task.id,
                    )
        except AgentContractError as exc:  # a proposed write was refused: rolled back, nothing written
            self._fail(task, exc, actor=actor)
            return task.id
        log.info("task %s (%s) -> %s", task.id, task.task_type, result.outcome.value)
        return task.id

    def _precheck(self, task: Task) -> AgentResult | None:
        """A refusal decided before the agent runs: a return draft with no named preparer, or for a
        return that may no longer be redrafted (app.returns.service)."""
        if task.task_type != returns.DRAFT_TASK:
            return None
        with self.factory() as session:
            return returns.precheck(session, task)

    def _fail(self, task: Task, exc: Exception, *, actor: str) -> None:
        log.warning("task %s (%s) failed: %s", task.id, task.task_type, exc)
        with self.factory.begin() as session:
            fail_task = session.get_one(Task, task.id)
            queue.fail(session, fail_task, f"{type(exc).__name__}: {exc}", actor=actor)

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
            result = AgentResult.model_validate(raw.model_dump() if isinstance(raw, AgentResult) else raw)
        except ValidationError as exc:
            raise AgentContractError(f"agent {spec.agent} returned an invalid result: {exc}") from exc
        return result.model_copy(update={"documents_used": self._documents_used(ctx, raw, result)})

    @staticmethod
    def _documents_used(ctx: AgentContext, raw: object, result: AgentResult) -> tuple[str, ...]:
        """The documents the result rests on beside those it names (app.withdrawals): what the agent says,
        else every document it read, so an agent that does not say flags too much, never too little.
        A refusal rests on none."""
        if result.outcome in (Outcome.REFUSED, Outcome.NOT_IMPLEMENTED):
            return ()
        stated = raw.documents_used if isinstance(raw, AgentResult) else None
        return tuple(sorted(ctx.data.documents_read)) if stated is None else stated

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

    def run_forever(self, stop: threading.Event, *, poll_seconds: float = 1.0) -> None:
        log.info("worker %s started", self.worker_id)
        while not stop.is_set():
            queue.requeue_stale(self.factory, lease=LEASE)
            while not stop.is_set() and self.run_once() is not None:
                pass
            stop.wait(poll_seconds)
        log.info("worker %s stopped", self.worker_id)
