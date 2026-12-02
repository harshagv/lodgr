from __future__ import annotations

from datetime import timedelta
from typing import ClassVar

import pytest
from payloads import VALID_PAYLOADS
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import audit, queue
from app.agents import AGENTS, Agent, AgentContext, AgentInfo
from app.agents.base import Access
from app.config import Settings
from app.models import AuditEvent, Task, utcnow
from app.orchestrator import Orchestrator
from app.schemas import AgentResult, EmittedTask, Outcome
from app.task_types import TASK_TYPES, Payload


def _enqueue(factory: sessionmaker[Session], task_type: str, payload: dict[str, object] | None = None) -> str:
    with factory.begin() as s:
        task = queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type=task_type,
            payload=payload or VALID_PAYLOADS[task_type],
            actor="test",
        )
        return task.id


def _task(factory: sessionmaker[Session], task_id: str) -> Task:
    with factory() as s:
        return s.get_one(Task, task_id)


def test_registry_is_consistent() -> None:
    for name, spec in TASK_TYPES.items():
        assert name in AGENTS[spec.agent].info.consumes
    for agent in AGENTS.values():
        for consumed in agent.info.consumes:
            assert TASK_TYPES[consumed].agent == agent.info.name
        for emitted in agent.info.emits:
            assert emitted in TASK_TYPES


# Task types whose agent has been built since M0, with the issue that built it. Their own behaviour
# is tested elsewhere (health_check: unit/test_health_check.py; watchdog: unit/test_watchdog.py; intake:
# unit/test_intake.py; reconcile kind bank: unit/test_reconcile_bank.py); the rest must still say so.
IMPLEMENTED = {
    "health_check.requested": "ISS-0005",
    "calendar.build_requested": "ISS-0004",
    "digest.requested": "ISS-0004",
    "document.received": "ISS-0009",
    "document.classified": "ISS-0010",
    "reconcile.requested": "ISS-0010",  # the shared sample payload is kind "bank"
    "return.draft_requested": "ISS-0024",  # unit/test_returns.py; with no requester it is refused
}


@pytest.mark.parametrize("task_type", sorted(set(TASK_TYPES) - set(IMPLEMENTED)))
def test_every_agent_returns_not_implemented(
    factory: sessionmaker[Session], settings: Settings, task_type: str
) -> None:
    task_id = _enqueue(factory, task_type)
    assert Orchestrator(factory, settings, worker_id="w1").run_once() == task_id
    task = _task(factory, task_id)
    assert (task.status, task.outcome) == ("done", "not_implemented")
    assert task.summary and "not implemented" in task.summary
    with factory() as s:
        assert audit.verify(s).ok


def test_empty_queue(factory: sessionmaker[Session], settings: Settings) -> None:
    assert Orchestrator(factory, settings).run_once() is None


def test_claim_is_exclusive_and_ordered(factory: sessionmaker[Session]) -> None:
    first = _enqueue(factory, "digest.requested")
    second = _enqueue(factory, "digest.requested")
    a = queue.claim(factory, "w1")
    b = queue.claim(factory, "w2")
    assert a is not None and b is not None
    assert (a.id, b.id) == (first, second)
    assert queue.claim(factory, "w3") is None


def test_claim_filters_by_agent(factory: sessionmaker[Session]) -> None:
    _enqueue(factory, "digest.requested")
    assert queue.claim(factory, "w1", agents=frozenset({"intake"})) is None
    assert queue.claim(factory, "w1", agents=frozenset({"watchdog"})) is not None


class _Boom(Agent):
    info: ClassVar[AgentInfo] = AgentInfo(
        "watchdog", "Boom", "fails", Access.NONE, "n/a", ("digest.requested",)
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        raise RuntimeError("PAN ZZZPK1234Z leaked into an error")


def test_failure_retries_then_fails_and_masks(factory: sessionmaker[Session], settings: Settings) -> None:
    task_id = _enqueue(factory, "digest.requested")
    orch = Orchestrator(factory, settings, agents={**AGENTS, "watchdog": _Boom()})
    orch.run_once()
    task = _task(factory, task_id)
    assert task.status == "queued" and task.attempts == 1
    for _ in range(2):  # make it runnable again without waiting for the retry delay
        with factory.begin() as s:
            s.get_one(Task, task_id).run_after = utcnow() - timedelta(seconds=1)
        orch.run_once()
    task = _task(factory, task_id)
    assert (task.status, task.attempts) == ("failed", 3)
    with factory() as s:
        events = s.scalars(select(AuditEvent).where(AuditEvent.subject == task_id)).all()
    assert events[-1].action == "task.failed"
    assert "ZZZPK1234Z" not in str([e.data for e in events])


def test_failure_stores_a_masked_error(factory: sessionmaker[Session], settings: Settings) -> None:
    task_id = _enqueue(factory, "digest.requested")
    Orchestrator(factory, settings, agents={**AGENTS, "watchdog": _Boom()}).run_once()
    task = _task(factory, task_id)
    assert task.error == "RuntimeError: PAN ••••••234Z leaked into an error"


def test_fail_masks_before_truncating(factory: sessionmaker[Session]) -> None:
    task_id = _enqueue(factory, "digest.requested")
    assert queue.claim(factory, "w1") is not None
    # The cut at 4000 falls after the 8th digit; truncating first would store "••••3456".
    error = "x" * 3983 + " A/c No. 001234567890"
    with factory.begin() as s:
        queue.fail(s, s.get_one(Task, task_id), error, actor="test")
    task = _task(factory, task_id)
    assert task.error is not None and len(task.error) == 4000
    assert task.error.endswith(" A/c No. ••••••••")


class _LeakySummary(Agent):
    info: ClassVar[AgentInfo] = AgentInfo(
        "watchdog", "Leaky", "leaks", Access.NONE, "n/a", ("digest.requested",)
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(outcome=Outcome.OK, summary="digest for PAN ZZZPK1234Z, A/c No. 001234567890")


def test_completed_summary_is_stored_masked(factory: sessionmaker[Session], settings: Settings) -> None:
    task_id = _enqueue(factory, "digest.requested")
    Orchestrator(factory, settings, agents={**AGENTS, "watchdog": _LeakySummary()}).run_once()
    task = _task(factory, task_id)
    assert task.status == "done"
    assert task.summary == "digest for PAN ••••••234Z, A/c No. ••••••••7890"


class _LeakyResult(Agent):
    info: ClassVar[AgentInfo] = AgentInfo(
        "watchdog", "Leaky", "leaks", Access.NONE, "n/a", ("digest.requested",)
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(
            outcome=Outcome.UNKNOWN,
            summary="digest for PAN ZZZPK1234Z, A/c No. 001234567890",
            data={"pan": "ZZZPK1234Z"},
            missing=["Form 16 for PAN ZZZPK1234Z", "bank statement"],
        )


def test_completed_result_is_stored_masked_except_data(
    factory: sessionmaker[Session], settings: Settings
) -> None:
    task_id = _enqueue(factory, "digest.requested")
    Orchestrator(factory, settings, agents={**AGENTS, "watchdog": _LeakyResult()}).run_once()
    task = _task(factory, task_id)
    assert task.status == "done" and task.result is not None
    assert task.result["summary"] == task.summary == "digest for PAN ••••••234Z, A/c No. ••••••••7890"
    assert task.result["missing"] == ["Form 16 for PAN ••••••234Z", "bank statement"]
    # Structured data is stored as returned until a human decides whether it may carry identifiers.
    assert task.result["data"] == {"pan": "ZZZPK1234Z"}


class _Emitter(Agent):
    info: ClassVar[AgentInfo] = AgentInfo(
        "intake", "Emitter", "emits", Access.NONE, "n/a", ("document.received",), ("document.classified",)
    )
    emit: ClassVar[list[EmittedTask]] = []

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(outcome=Outcome.OK, summary="classified", emits=self.emit)


def test_emitted_tasks_are_enqueued_with_parent(factory: sessionmaker[Session], settings: Settings) -> None:
    _Emitter.emit = [
        EmittedTask(task_type="document.classified", payload=VALID_PAYLOADS["document.classified"])
    ]
    parent = _enqueue(factory, "document.received")
    Orchestrator(factory, settings, agents={**AGENTS, "intake": _Emitter()}).run_once()
    with factory() as s:
        child = s.scalars(select(Task).where(Task.parent_id == parent)).one()
    assert (child.task_type, child.agent, child.status) == ("document.classified", "reconcile", "queued")


def test_emitted_payloads_are_not_masked(factory: sessionmaker[Session], settings: Settings) -> None:
    payload = {**VALID_PAYLOADS["document.classified"], "client_id": "ZZZPK1234Z"}
    _Emitter.emit = [EmittedTask(task_type="document.classified", payload=payload)]
    parent = _enqueue(factory, "document.received")
    Orchestrator(factory, settings, agents={**AGENTS, "intake": _Emitter()}).run_once()
    task = _task(factory, parent)
    assert task.result is not None
    assert task.result["emits"] == [{"task_type": "document.classified", "payload": payload}]


@pytest.mark.parametrize(
    "emitted",
    [
        EmittedTask(task_type="return.draft_requested", payload=VALID_PAYLOADS["return.draft_requested"]),
        EmittedTask(task_type="document.classified", payload={"client_id": "a-client"}),
    ],
)
def test_undeclared_or_invalid_emits_fail_the_task(
    factory: sessionmaker[Session], settings: Settings, emitted: EmittedTask
) -> None:
    _Emitter.emit = [emitted]
    parent = _enqueue(factory, "document.received")
    Orchestrator(factory, settings, agents={**AGENTS, "intake": _Emitter()}).run_once()
    task = _task(factory, parent)
    assert task.status == "queued" and task.error and "AgentContractError" in task.error
    with factory() as s:
        assert s.scalars(select(Task).where(Task.parent_id == parent)).first() is None


class _BadResult(Agent):
    info: ClassVar[AgentInfo] = AgentInfo("watchdog", "Bad", "bad", Access.NONE, "n/a", ("digest.requested",))

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult.model_construct(outcome="guessed", summary="")


def test_invalid_agent_result_is_rejected(factory: sessionmaker[Session], settings: Settings) -> None:
    task_id = _enqueue(factory, "digest.requested")
    Orchestrator(factory, settings, agents={**AGENTS, "watchdog": _BadResult()}).run_once()
    task = _task(factory, task_id)
    assert task.outcome is None and task.error and "invalid result" in task.error


def test_stale_running_task_is_requeued(factory: sessionmaker[Session]) -> None:
    task_id = _enqueue(factory, "digest.requested")
    claimed = queue.claim(factory, "dead-worker")
    assert claimed is not None
    later = utcnow() + timedelta(hours=1)
    assert queue.requeue_stale(factory, lease=timedelta(minutes=10), now=later) == 1
    task = _task(factory, task_id)
    assert task.status == "queued" and "lease expired" in (task.error or "")


def test_enqueue_rejects_unknown_tenant(factory: sessionmaker[Session]) -> None:
    with pytest.raises(queue.UnknownTenant), factory.begin() as s:
        queue.enqueue(
            s,
            tenant_id="ghost",
            task_type="digest.requested",
            payload=VALID_PAYLOADS["digest.requested"],
            actor="test",
        )
