"""Worker loop: claim a task, run its agent, validate the result, apply the writes it proposes, store
it, enqueue what it emits."""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import audit, queue
from app.agents import AGENTS, Agent, AgentContext
from app.config import Settings
from app.documents import DocumentStore
from app.models import Document, DocumentDates, Task
from app.returns import service as returns
from app.schemas import AgentResult, ClassifyDocument, DraftReturn, Outcome, ProposedWrite
from app.task_types import DocumentClassified, spec_for
from app.tenant_data import TenantReader

log = logging.getLogger("lodgr.orchestrator")

LEASE = timedelta(minutes=10)
LOOK_EVERY = 5.0  # seconds between two looks for ended leases while there is one task after the other
FIRST_WAIT, LONGEST_WAIT = 1.0, 30.0  # seconds between tries while the database fails, doubled each time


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
# and its doc_type; it must be this firm's document of the task payload's client (ISS-0017). When what is in it is
# dated (``document_dates``, ISS-0143) is recorded beside it.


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
    return ClassifyDocument(**classified.model_dump(), dates=result.document_dates)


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
    session.add(
        DocumentDates(tenant_id=task.tenant_id, document_id=classified.document_id, dates=classified.dates)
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
# (as the requesting preparer) and its result replaces the agent's. Only what the agent found in the registers
# (``data.register_findings``, ISS-0105) is kept from that: the return does not show it.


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
    del actor  # the preparer is the actor of a recorded draft
    recorded = returns.record_draft(session, task, _as(task, write, DraftReturn))
    if recorded.outcome is not Outcome.REFUSED and "register_findings" in result.data:
        recorded.data["register_findings"] = result.data["register_findings"]
    return recorded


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


def _in_short(exc: Exception) -> str:
    """The kind of an error and what it says. Of the database's words only the first line: the statement and
    the row that may follow are for the log (its traceback), not for a task's ``error``."""
    if not isinstance(exc, SQLAlchemyError):
        return f"{type(exc).__name__}: {exc}"
    said = str(getattr(exc, "orig", None) or exc)
    return f"{type(exc).__name__}: {said.partition('\n')[0]}"


class _Retry:
    """A step of the worker's loop that the database can fail: how long until the next try, and what the log
    says meanwhile. The traceback comes once for each kind of error, then one line for each try."""

    def __init__(self, step: str) -> None:
        self.step = step
        self.wait = 0.0  # seconds; 0 when the last try worked
        self._last = self._since = 0.0
        self._tries = 0
        self._kinds: set[tuple[type, type]] = set()

    @property
    def due(self) -> bool:
        return time.monotonic() >= self._last + self.wait

    def failed(self, exc: SQLAlchemyError) -> None:
        self._last = time.monotonic()
        if not self.wait:
            self._since = self._last
        self._tries += 1
        self.wait = min(2 * self.wait or FIRST_WAIT, LONGEST_WAIT)
        kind = (type(exc), type(getattr(exc, "orig", None)))
        log.error(
            "worker could not %s (failed tries: %d in %.0f s), next try in %.0f s: %s",
            self.step,
            self._tries,
            self._last - self._since,
            self.wait,
            _in_short(exc),
            exc_info=None if kind in self._kinds else exc,
        )
        self._kinds.add(kind)

    def worked(self) -> None:
        if self.wait:
            seconds = time.monotonic() - self._since
            log.warning("worker could %s again after %.0f s (%d tries)", self.step, seconds, self._tries)
            self.wait, self._tries = 0.0, 0
            self._kinds.clear()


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
        process = f":{os.getpid()}"
        # Task.locked_by has room for 64 characters. Of a longer host name the end goes, not the process id.
        self.worker_id = worker_id or socket.gethostname()[: 64 - len(process)] + process
        self.only_agents = only_agents
        self.documents = DocumentStore.open(settings)
        self.busy = False  # a task is in this worker's hands

    def run_once(self) -> str | None:
        """Process at most one task. Returns its id, or None when the queue is empty. Raises only when no
        task could be claimed: whatever goes wrong with one afterwards is that task's failure."""
        task = queue.claim(self.factory, self.worker_id, agents=self.only_agents)
        if task is None:
            return None
        self.busy = True
        try:
            self._process(task)
        finally:
            self.busy = False
        return task.id

    def _process(self, task: Task) -> None:
        actor = f"agent:{task.agent}"
        try:
            result = self._precheck(task) or self._run_agent(task)
            queue.sendable(result, "python")  # before whatever else fails by it, and does not say where it is
            self._check_emits(task, result)
            writes = proposed_writes(task, result)
        except Exception as exc:  # noqa: BLE001 - any agent failure is recorded, never fatal
            self._fail(task, exc, actor=actor)
            return

        try:
            with self.factory.begin() as session:
                held = queue.held(session, task)  # before every other lock, and before anything is written
                if held is not None:
                    result = apply_writes(session, task, result, writes, actor=actor)
                    queue.complete(session, held, result, actor=actor)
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
            return
        except Exception as exc:  # the database refused the result or went away, or a bug
            log.error("storing the result of task %s (%s) failed", task.id, task.task_type, exc_info=exc)
            self._fail(task, exc, actor=actor)
            return
        if held is None:  # not this attempt's task any more, so neither its failure nor its success
            self._log_lost(task)
            return
        log.info("task %s (%s) -> %s", task.id, task.task_type, result.outcome.value)

    def _precheck(self, task: Task) -> AgentResult | None:
        """A refusal decided before the agent runs: a return draft with no named preparer, or for a
        return that may no longer be redrafted (app.returns.service)."""
        if task.task_type != returns.DRAFT_TASK:
            return None
        with self.factory() as session:
            return returns.precheck(session, task)

    def _fail(self, task: Task, exc: Exception, *, actor: str) -> None:
        """Record that this attempt at ``task`` failed, but only while it is still the attempt that runs: a
        commit whose answer was lost may have finished the task, and after its lease it may be another
        worker's. If that cannot be recorded, the task stays ``running`` until its lease ends."""
        log.warning("task %s (%s) failed: %s", task.id, task.task_type, exc)
        try:
            with self.factory.begin() as session:
                held = queue.held(session, task)
                if held is not None:
                    queue.fail(session, held, _in_short(exc), actor=actor)
        except Exception as unrecorded:  # this task's trouble only; the others go on
            log.error(
                "the failure of task %s (%s) may not have been recorded; if so, its lease ends this attempt"
                " %.0f minutes after it began",
                task.id,
                task.task_type,
                LEASE.total_seconds() / 60,
                exc_info=unrecorded,
            )
            return
        if held is None:
            self._log_lost(task)

    @staticmethod
    def _log_lost(task: Task) -> None:
        log.warning(
            "nothing was recorded for task %s: attempt %d is not running any more (it was completed, or its"
            " lease ended)",
            task.id,
            task.attempts,
        )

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
        # Not in the dump, as they are never stored with the result: taken over from what the agent returned. An
        # answer that is no AgentResult does not say them, whatever it has under their names.
        beside = {
            name: getattr(raw, name) if isinstance(raw, AgentResult) else None
            for name, field in AgentResult.model_fields.items()
            if field.exclude
        }
        return result.model_copy(update=beside | {"documents_used": self._documents_used(ctx, raw, result)})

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
        """Work until ``stop`` is set. While the database fails, wait and try again, for as long as it takes.

        Any other error ends the loop, and with it the process: it is a bug, so a fresh start is safer than
        going on, and it shows (``make dev`` stops; Docker starts the worker again and says so)."""
        log.info("worker %s started", self.worker_id)
        claiming, reaping = _Retry("take a task"), _Retry("give back tasks whose lease ended")
        idle, looked = True, 0.0
        while not stop.is_set():
            # A step of its own: a task that cannot be given back must not keep others from running. It has its
            # turn between two tasks too, so that a lost one does not wait until there is no other (ISS-0139).
            look = idle or time.monotonic() >= looked + LOOK_EVERY
            if look and not claiming.wait and reaping.due:
                looked = time.monotonic()
                try:
                    queue.requeue_stale(self.factory, lease=LEASE)
                    reaping.worked()
                except SQLAlchemyError as exc:
                    reaping.failed(exc)
            try:
                idle = self.run_once() is None
                claiming.worked()
            except SQLAlchemyError as exc:
                claiming.failed(exc)
            if idle or claiming.wait:
                stop.wait(claiming.wait or poll_seconds)
        log.info("worker %s stopped", self.worker_id)
