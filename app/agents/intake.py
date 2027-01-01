"""Intake agent: classifies a received document from its structure (ISS-0009).

``document.received`` names the stored document by ``document_id`` (ISS-0017): it must be this
firm's document of the payload's client with the payload's SHA-256, else the task is ``unknown`` and
nothing is classified (never another row in its place). A payload without ``document_id`` (only
ever submitted by hand) keeps the M2 lookup by client and SHA-256 (tests/m2_support.py item 4).
Its bytes are read through
the firm-scoped ``TenantReader`` and classified by ``app.document_formats`` alone: never from the
filename or content type, never by a model, so text inside the document cannot steer it. A
document whose structure matches no supported format, or more than one, is ``unknown``. The
orchestrator records the resulting ``doc_type`` on the document when it stores this result, and beside it when
what is in a register or a GSTR-2B is dated (ISS-0143; app.returns.later_documents).

Summaries never quote the document's contents, filename or identifiers.
"""

from __future__ import annotations

from app.agents.base import Access, Agent, AgentContext, AgentInfo
from app.document_formats import classify
from app.returns.later_documents import dates_of
from app.schemas import AgentResult, EmittedTask, Outcome
from app.task_types import DocumentReceived, Payload
from app.tenant_data import DocumentInfo

UNKNOWN = "unknown"


def _named_document(ctx: AgentContext, payload: DocumentReceived, document_id: str) -> DocumentInfo | None:
    """Document ``document_id`` if it is this firm's document of the payload's client and its stored
    SHA-256 is the payload's; else None (no other row is ever substituted)."""
    doc = ctx.data.document(payload.client_id, document_id)
    if doc is None or doc.sha256 != payload.sha256:
        return None
    return doc


def _received_document(ctx: AgentContext, payload: DocumentReceived) -> DocumentInfo | None:
    """The stored document this task is about. With ``document_id``, exactly that document (see
    ``_named_document``). Without it (a hand-submitted payload): the first not yet classified with
    these bytes (each upload of the same bytes queues its own task, in upload order), else the
    latest one."""
    if payload.document_id is not None:
        return _named_document(ctx, payload, payload.document_id)
    found = ctx.data.documents(payload.client_id, sha256=payload.sha256)
    unclassified = [doc for doc in found if doc.doc_type is None]
    if unclassified:
        return unclassified[0]
    return found[-1] if found else None


class IntakeAgent(Agent):
    info = AgentInfo(
        name="intake",
        title="Intake",
        job=(
            "Collects documents from email, the client upload portal and WhatsApp Business; OCRs and classifies them; chases missing items."
        ),
        access=Access.MAILBOX_OR_UPLOAD,
        pricing="Per client per month",
        consumes=("document.received",),
        emits=("document.classified", "notice.received"),
        today=(
            "Sorts the files that are uploaded for a client by their structure: bank statements, sales and "
            "purchase registers as CSV; GSTR-2B and Xero data as JSON; Tally exports as XML. A file that it does "
            "not recognise stays unknown."
        ),
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        if not isinstance(payload, DocumentReceived):
            raise TypeError(f"Intake cannot handle {type(payload).__name__}")
        doc = _received_document(ctx, payload)
        content = ctx.data.document_content(payload.client_id, doc.id) if doc is not None else None
        if doc is None or content is None:
            # data.document_id stays None so the orchestrator records nothing on any document.
            named = payload.document_id
            return AgentResult(
                outcome=Outcome.UNKNOWN,
                summary=(
                    "The named document is not a stored document of this client with these bytes, or it "
                    "was withdrawn, so nothing was classified."
                    if named is not None
                    else "No stored document of this client that is still in use has these bytes, so "
                    "nothing was classified."
                ),
                data={"document_id": None, "doc_type": UNKNOWN, "format": None},
                missing=[f"document:{named}" if named is not None else "document"],
            )
        fmt = classify(content)
        if fmt is None:
            return AgentResult(
                outcome=Outcome.UNKNOWN,
                summary=(
                    "The document is unreadable or its structure matches no supported format (or more "
                    "than one), so its type is unknown. A person needs to look at it."
                ),
                data={"document_id": doc.id, "doc_type": UNKNOWN, "format": None},
                missing=[f"document:{doc.id}"],
            )
        classified = {"client_id": payload.client_id, "document_id": doc.id, "doc_type": fmt.doc_type}
        return AgentResult(
            outcome=Outcome.OK,
            summary=f"Classified the document as {fmt.doc_type} ({fmt.name}) from its structure.",
            data={"document_id": doc.id, "doc_type": fmt.doc_type, "format": fmt.name},
            emits=[EmittedTask(task_type="document.classified", payload=classified)],
            document_dates=dates_of(content, fmt.doc_type),
        )
