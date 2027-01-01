"""Drafting a return: the seam between the Returns Prep agent and each form's computation.

A form's computation is a pure function ``compute(request) -> FormDraft`` (types in
``app.returns.computation``) registered in ``COMPUTATIONS`` under ``(jurisdiction, form)``. It reads
the client's data only through ``request.data`` (the firm-scoped, read-only ``TenantReader``) and
finds rule versions with ``request.rule(rule_id)``; it returns figures
(``app.returns.content.Figure``), the rows it does not prepare, and what is missing. It never writes
anything: the orchestrator records the draft (app.returns.service). A form with no registered
computation is not drafted at all, never half-built.

**Files that could not be read** (ISS-0114; tests/scenarios/test_documents_not_read.py) are a red flag on the first
figure of the return, whatever the form and whether that figure is known: of such a file nobody can tell what it is
about, so it may belong to any return of the client.

Registered so far: GSTR-3B (in, ISS-0025: app.returns.gstr3b) and BAS (au, ISS-0026:
app.returns.bas).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Any

from app.returns import bas, gstr3b
from app.returns.computation import Compute, DraftRequest, FormDraft
from app.returns.content import CURRENCY, Note, ReturnContent, period_text
from app.returns.red_flags import document_not_read
from app.schemas import Outcome
from app.task_types import DocType
from app.tenant_data import DocumentInfo

__all__ = ["COMPUTATIONS", "Compute", "Draft", "DraftRequest", "FormDraft", "IncompleteDraft", "draft"]

COMPUTATIONS: dict[tuple[str, str], Compute] = {
    ("in", "GSTR-3B"): gstr3b.compute,
    ("au", "BAS"): bas.compute,
}


# ``doc_type`` of an upload that Intake has not looked at yet, or knows no format for.
_NOT_RECOGNISED: tuple[DocType | None, ...] = (None, "unknown")


@dataclass(frozen=True)
class Draft:
    content: ReturnContent
    outcome: Outcome  # ok, or unknown whenever a figure is unknown or something is missing
    missing: tuple[str, ...]
    documents: tuple[str, ...] | None  # ``FormDraft.documents``; not part of the content
    documents_by_figure: dict[str, tuple[str, ...]] | None  # the same of ``FormDraft``
    remark: str  # ``FormDraft.remark``
    notes: tuple[Note, ...]  # ``FormDraft.notes``; not part of the content
    register_findings: tuple[dict[str, Any], ...]  # ``FormDraft.register_findings``; not part of the content


class IncompleteDraft(ValueError):
    """A computation returned an unknown figure without saying what is missing."""


def _not_read(
    uploads: Iterable[DocumentInfo], read: Collection[str], unread: tuple[str, ...]
) -> tuple[str, ...]:
    """The client's files that Lodgr could not read: those of ``uploads`` that Intake does not know, unless it knows another
    one with the same bytes, and ``unread``. ``uploads`` are as they were before the draft began. If Intake has come to
    one since, the computation may have read it after all (``read``), and then it is not one of them."""
    known = {doc.sha256 for doc in uploads if doc.doc_type not in _NOT_RECOGNISED or doc.id in read}
    return (*(doc.id for doc in uploads if doc.sha256 not in known), *unread)


def draft(request: DraftRequest, compute: Compute) -> Draft:
    """Run ``compute`` and wrap its figures in the return's content."""
    uploads = request.data.documents(request.client.id)
    result = compute(request)
    figures = result.figures
    if not_read := _not_read(uploads, request.data.documents_read, result.unread):
        figures = (figures[0].flagged(document_not_read(not_read)), *figures[1:])
    content = ReturnContent(
        form=request.form,
        jurisdiction=request.client.jurisdiction,
        client_id=request.client.id,
        registration_id=request.client.registration_id,
        period=period_text(request.period_start, request.period_end),
        currency=CURRENCY[request.client.jurisdiction],
        pack_version=request.pack.version,
        figures=figures,
        not_prepared=result.not_prepared,
    )
    missing = tuple(dict.fromkeys(result.missing))
    if content.unknown and not missing:
        raise IncompleteDraft(f"{request.form}: an unknown figure must say what is missing")
    outcome = Outcome.UNKNOWN if missing else Outcome.OK
    return Draft(
        content=content,
        outcome=outcome,
        missing=missing,
        documents=result.documents,
        documents_by_figure=result.documents_by_figure,
        remark=result.remark,
        notes=result.notes,
        register_findings=result.register_findings,
    )
