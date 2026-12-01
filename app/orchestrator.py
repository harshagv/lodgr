"""Worker loop: claim a task, run its agent, validate the result, store it, enqueue what it emits."""

from __future__ import annotations

import logging
import os
import socket
import threading
from datetime import timedelta

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app import queue
from app.agents import AGENTS, Agent, AgentContext
from app.config import Settings
from app.documents import DocumentStore
from app.models import Task
from app.schemas import AgentResult
from app.task_types import spec_for
from app.tenant_data import TenantReader

log = logging.getLogger("lodgr.orchestrator")

LEASE = timedelta(minutes=10)


class AgentContractError(RuntimeError):
    """The agent returned something that breaks the queue contract."""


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
            result = self._run_agent(task)
            self._check_emits(task, result)
        except Exception as exc:  # noqa: BLE001 - any agent failure is recorded, never fatal
            log.warning("task %s (%s) failed: %s", task.id, task.task_type, exc)
            with self.factory.begin() as session:
                fail_task = session.get_one(Task, task.id)
                queue.fail(session, fail_task, f"{type(exc).__name__}: {exc}", actor=actor)
            return task.id

        with self.factory.begin() as session:
            done = session.get_one(Task, task.id)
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
        log.info("task %s (%s) -> %s", task.id, task.task_type, result.outcome.value)
        return task.id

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

    def run_forever(self, stop: threading.Event, *, poll_seconds: float = 1.0) -> None:
        log.info("worker %s started", self.worker_id)
        while not stop.is_set():
            queue.requeue_stale(self.factory, lease=LEASE)
            while not stop.is_set() and self.run_once() is not None:
                pass
            stop.wait(poll_seconds)
        log.info("worker %s stopped", self.worker_id)
