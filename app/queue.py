"""Task queue on the application database.

PostgreSQL: ``SELECT … FOR UPDATE SKIP LOCKED`` lets many workers claim different tasks at once.
SQLite: every transaction is BEGIN IMMEDIATE (see app.db), so a claim is already exclusive.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import ValidationError
from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import audit, computations, withdrawals
from app.db import is_postgres
from app.masking import mask_text
from app.models import Task, TaskRequester, Tenant, utcnow
from app.schemas import AgentResult
from app.storable import unsendable
from app.task_types import spec_for

RETRY_DELAY = timedelta(seconds=30)


class InvalidPayload(ValueError):
    def __init__(self, task_type: str, error: ValidationError) -> None:
        super().__init__(f"invalid payload for {task_type}")
        self.task_type = task_type
        self.errors = error.errors(include_url=False, include_input=False, include_context=False)


class UnknownTenant(LookupError):
    pass


class UnsendableResult(ValueError):
    """No answer can carry the result, so nobody could open it. Says where in it and why, and does not quote it."""


def _due(now: datetime) -> ColumnElement[bool]:
    """A worker may take the task now."""
    return and_(Task.status == "queued", Task.run_after <= now)


def _lease_ended(now: datetime, lease: timedelta) -> ColumnElement[bool]:
    """A worker took the task and did not finish it within the lease, so that worker counts as gone."""
    return and_(Task.status == "running", Task.locked_at < now - lease)


def enqueue(
    session: Session,
    *,
    tenant_id: str,
    task_type: str,
    payload: dict[str, Any],
    actor: str,
    parent_id: str | None = None,
    requested_by: str | None = None,
) -> Task:
    """Validate and add a task in the caller's transaction. Raises UnknownTaskType/InvalidPayload.

    ``requested_by`` is the authenticated user who asked for the task (app.api sets it from the
    bearer token only, never from the payload); it is recorded as a ``TaskRequester`` row.
    """
    spec = spec_for(task_type)
    try:
        validated = spec.payload.model_validate(payload)
    except ValidationError as exc:
        raise InvalidPayload(task_type, exc) from exc
    if session.get(Tenant, tenant_id) is None:
        raise UnknownTenant(tenant_id)
    task = Task(
        tenant_id=tenant_id,
        task_type=task_type,
        agent=spec.agent,
        payload=validated.model_dump(mode="json"),
        parent_id=parent_id,
    )
    session.add(task)
    session.flush()
    if requested_by is not None:
        session.add(TaskRequester(task_id=task.id, tenant_id=tenant_id, user_id=requested_by))
    audit.append(
        session,
        tenant_id=tenant_id,
        actor=actor,
        action="task.enqueued",
        subject=task.id,
        data={"task_type": task_type, "agent": spec.agent, "parent_id": parent_id},
    )
    return task


def claim(
    factory: sessionmaker[Session],
    worker_id: str,
    *,
    agents: frozenset[str] | None = None,
    now: datetime | None = None,
) -> Task | None:
    """Atomically move the oldest runnable task to ``running`` and return it (detached)."""
    now = now or utcnow()
    with factory.begin() as session:
        stmt = select(Task).where(_due(now)).order_by(Task.created_at, Task.id).limit(1)
        if agents is not None:
            stmt = stmt.where(Task.agent.in_(sorted(agents)))
        if is_postgres(session):
            stmt = stmt.with_for_update(skip_locked=True)
        task = session.scalars(stmt).first()
        if task is None:
            return None
        task.status = "running"
        task.locked_by = worker_id
        task.locked_at = now
        task.attempts += 1
        audit.append(
            session,
            tenant_id=task.tenant_id,
            actor=f"worker:{worker_id}",
            action="task.claimed",
            subject=task.id,
            data={"agent": task.agent, "attempt": task.attempts},
        )
        session.flush()
        session.expunge(task)
        return task


def complete(session: Session, task: Task, result: AgentResult, *, actor: str) -> None:
    """Store a finished task with its free-text fields (summary, missing) masked, in the summary
    column and in the stored result alike, so the tasks table never holds a raw identifier.

    ``data`` and ``emits`` are stored as returned: whether structured data may carry identifiers
    is a pending human decision. The documents the result used are recorded beside it (app.withdrawals), and
    so are the computations that made it (app.computations).

    Raises UnsendableResult, before anything is stored, for a result that nobody could open.
    """
    summary = mask_text(result.summary)
    stored = result.model_copy(update={"summary": summary, "missing": [mask_text(m) for m in result.missing]})
    as_json = sendable(stored, "json")
    task.status = "done"
    task.outcome = result.outcome.value
    task.summary = summary
    task.result = as_json
    task.error = None
    task.locked_by = None
    task.locked_at = None
    named = withdrawals.named_documents(result.data, result.missing)
    withdrawals.record_task(session, task, {*(result.documents_used or ()), *named})
    computations.record_task(session, task)
    audit.append(
        session,
        tenant_id=task.tenant_id,
        actor=actor,
        action="task.completed",
        subject=task.id,
        data={"outcome": result.outcome.value, "summary": result.summary, "missing": result.missing},
    )


def sendable(result: AgentResult, form: Literal["python", "json"]) -> dict[str, Any]:
    """The result in this form, which is JSON for what is stored. Raises UnsendableResult if nobody could open it. A
    worker asks for the other one first: pydantic makes no JSON of the name of a key with half of a character in it, and
    does not say where that is."""
    dumped = result.model_dump(mode=form)
    if found := unsendable(dumped):
        raise UnsendableResult(str(found))
    return dumped


def held(session: Session, claimed: Task) -> Task | None:
    """The task as it is now, if ``claimed`` (what :func:`claim` returned) is still the attempt that runs;
    None when it has finished, or its lease ended and it went back to the queue or to another worker.

    Only that attempt may store its result or its failure (ISS-0072, ISS-0076), so whoever stores one asks this
    in the same transaction, and asks it first: who holds a task's row goes on to wait for other locks (a
    return's, a document's, the audit chain), and nobody who holds one of those waits for a task's row. Each
    claim has a number of its own in ``attempts``, which tells two workers of one name apart.

    The row stays locked until the caller's transaction ends, so nobody gives the task back meanwhile. After a
    cut connection the commit it interrupted may still be under way; then this waits for it and sees what it
    did. PostgreSQL asks the conditions again of a row it waited for (READ COMMITTED).
    """
    stmt = select(Task).where(
        Task.id == claimed.id,
        Task.status == "running",
        Task.locked_by == claimed.locked_by,
        Task.attempts == claimed.attempts,
    )
    if is_postgres(session):
        stmt = stmt.with_for_update()
    return session.scalar(stmt)


def fail(session: Session, task: Task, error: str, *, actor: str, now: datetime | None = None) -> None:
    """Record a failed attempt: retry later, or fail for good after max_attempts.

    The error is masked before it is stored, so the tasks table never holds a raw identifier.
    Masking runs before truncation so a cut cannot split an identifier out of the pattern.
    """
    now = now or utcnow()
    task.error = mask_text(error)[:4000]
    task.locked_by = None
    task.locked_at = None
    final = task.attempts >= task.max_attempts
    task.status = "failed" if final else "queued"
    if not final:
        task.run_after = now + RETRY_DELAY * task.attempts
    audit.append(
        session,
        tenant_id=task.tenant_id,
        actor=actor,
        action="task.failed" if final else "task.retry_scheduled",
        subject=task.id,
        data={"attempt": task.attempts, "error": task.error},
    )


def requeue_stale(factory: sessionmaker[Session], *, lease: timedelta, now: datetime | None = None) -> int:
    """Return tasks whose worker died mid-run to the queue (or fail them if out of attempts).

    Each in a transaction of its own, so one the database refuses does not keep the others where they
    are; its error is raised once they are done."""
    now = now or utcnow()
    expired = _lease_ended(now, lease)
    count = 0
    refused: SQLAlchemyError | None = None
    with factory.begin() as session:
        task_ids = session.scalars(select(Task.id).where(expired)).all()
    for task_id in task_ids:
        try:
            with factory.begin() as session:
                stmt = select(Task).where(Task.id == task_id, expired)
                if is_postgres(session):
                    stmt = stmt.with_for_update(skip_locked=True)
                task = session.scalar(stmt)
                if task is None:  # another worker was first
                    continue
                error = f"lease expired (worker {task.locked_by})"
                fail(session, task, error, actor="system:reaper", now=now)
            count += 1
        except SQLAlchemyError as exc:
            refused = exc
    if refused is not None:
        raise refused
    return count


@dataclass(frozen=True)
class QueueState:
    """What a firm may know of its own tasks (ISS-0079; tests/scenarios/test_waiting_tasks.py has the rule). It says
    nothing about workers: one that is busy with a long task keeps the others waiting just as none does."""

    waiting: int  # a worker could take them now, or give them back since their lease ended
    oldest_waiting_since: datetime | None  # UTC; when the first of them could have been taken
    running: int


def state(session: Session, tenant_id: str, *, lease: timedelta, now: datetime | None = None) -> QueueState:
    """The firm's tasks that wait and that run, by the same rules as :func:`claim` and :func:`requeue_stale`.
    One statement, so a task that is taken meanwhile is counted once."""
    now = now or utcnow()
    due, lease_ended = _due(now), _lease_ended(now, lease)
    waiting, due_since, given_up, last_locked, running = session.execute(
        select(
            func.count().filter(due),
            func.min(Task.run_after).filter(due),
            func.count().filter(lease_ended),
            func.min(Task.locked_at).filter(lease_ended),
            func.count().filter(Task.status == "running"),
        ).where(Task.tenant_id == tenant_id, Task.status.in_(("queued", "running")))
    ).one()
    since = [due_since] if due_since is not None else []
    if last_locked is not None:
        since.append(last_locked + lease)
    return QueueState(
        waiting=waiting + given_up,
        oldest_waiting_since=min(since).replace(tzinfo=UTC) if since else None,
        running=running - given_up,
    )
