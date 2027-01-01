"""Reconcile agent: dispatches each reconciliation kind to its module in app/reconcile/, and adds to what that gives the
client's files that were not read (app.reconcile.unread)."""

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
        today=(
            "India: bank statements against the Tally books, and the purchase register against GSTR-2B. "
            "Australia: bank statements against the Xero feed and ledger. Lists each mismatch with a suggested "
            "fix, and changes nothing in the books."
        ),
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        if isinstance(payload, ReconcileRequested):
            # Imported here: the kind modules import app.agents.
            from app.reconcile import HANDLERS
            from app.reconcile.unread import with_unread

            uploads = ctx.data.hold_documents(payload.client_id)  # before the run reads the first of them
            return with_unread(ctx, payload, uploads, HANDLERS[payload.kind](ctx, payload))
        if isinstance(payload, DocumentClassified):
            # tests/m2_support.py item 5: accepted; reconciliation runs on reconcile.requested, which
            # reads the client's classified documents itself.
            return AgentResult(
                outcome=Outcome.OK,
                summary=f"Noted a {payload.doc_type} document; it is used when a reconciliation is requested.",
            )
        raise TypeError(f"Reconcile cannot handle {type(payload).__name__}")
