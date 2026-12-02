"""Ledger vs bank feed (Australia, Xero) (ISS-0012). Not built yet: reports not_implemented."""

from __future__ import annotations

from app.agents.base import AgentContext
from app.schemas import AgentResult, Outcome
from app.task_types import ReconcileRequested


def reconcile(ctx: AgentContext, payload: ReconcileRequested) -> AgentResult:
    return AgentResult(
        outcome=Outcome.NOT_IMPLEMENTED,
        summary="Reconcile is not implemented yet for this kind. Nothing was prepared.",
    )
