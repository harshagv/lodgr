"""Reconcile agent. M0: accepts its task types and returns not_implemented."""

from app.agents.base import Access, AgentInfo, NotImplementedAgent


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
