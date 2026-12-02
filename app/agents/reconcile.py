"""Reconcile agent: dispatches each reconciliation kind to its module in app/reconcile/."""

from app.agents.base import Access, Agent, AgentContext, AgentInfo
from app.schemas import AgentResult, Outcome
from app.task_types import DocumentClassified, Payload, ReconcileRequested


class ReconcileAgent(Agent):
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
        if isinstance(payload, DocumentClassified):
            # tests/m2_support.py item 5: accepted; reconciliation runs on reconcile.requested, which
            # reads the client's classified documents itself.
            return AgentResult(
                outcome=Outcome.OK,
                summary=f"Noted a {payload.doc_type} document; it is used when a reconciliation is requested.",
            )
        raise TypeError(f"Reconcile cannot handle {type(payload).__name__}")
