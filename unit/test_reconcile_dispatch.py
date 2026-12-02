"""Unit tests for the Reconcile dispatcher (ISS-0015): every accepted kind has a handler, and an
unbuilt kind reports not_implemented instead of failing the task."""

from __future__ import annotations

from typing import get_args

from payloads import VALID_PAYLOADS
from sqlalchemy.orm import Session, sessionmaker

from app import audit, queue
from app.config import Settings
from app.models import Task
from app.orchestrator import Orchestrator
from app.reconcile import HANDLERS
from app.task_types import ReconcileRequested


def test_every_reconcile_kind_has_a_handler() -> None:
    kinds = set(get_args(ReconcileRequested.model_fields["kind"].annotation))
    assert kinds == set(HANDLERS)


def test_ais_26as_is_not_implemented_not_an_error(factory: sessionmaker[Session], settings: Settings) -> None:
    with factory.begin() as s:
        task_id = queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type="reconcile.requested",
            payload={**VALID_PAYLOADS["reconcile.requested"], "kind": "ais_26as"},
            actor="test",
        ).id
    assert Orchestrator(factory, settings, worker_id="w1").run_once() == task_id
    with factory() as s:
        task = s.get_one(Task, task_id)
        assert (task.status, task.outcome, task.error) == ("done", "not_implemented", None)
        assert task.summary and "not implemented" in task.summary and "Nothing was prepared" in task.summary
        assert audit.verify(s).ok
