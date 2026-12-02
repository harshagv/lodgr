"""Reconcile agent: dispatches each reconciliation kind to its module in app/reconcile/."""

from app.agents.base import Access, AgentContext, AgentInfo, NotImplementedAgent
from app.schemas import AgentResult
from app.task_types import Payload, ReconcileRequested


class ReconcileAgent(NotImplementedAgent):
    info = AgentInfo(
        name="reconcile",
        title="Reconcile",
        job=(
            "Bank reconciliation, purchase register vs GSTR-2B, AIS/26AS vs books, ledgers vs bank feeds; produces a mismatch list with suggested fixes."
        ),
        access=Access.READ_ONLY_ACCOUNTING,
        pricing="Per entity per month",
        consumes=("document.classified", "reconcile.requested"),
        emits=(),
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        if isinstance(payload, ReconcileRequested):
            from app.reconcile import HANDLERS  # imported here: the kind modules import app.agents

            return HANDLERS[payload.kind](ctx, payload)
        return super().handle(ctx, payload)
