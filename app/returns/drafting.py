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

**Files that came later** (ISS-0143; app.returns.later_documents). A draft takes one list of the client's files before it
reads the first of them, works from that list alone, and says which files were on it (``Draft.documents_told``). The return
lists the others.

Registered so far: GSTR-3B (in, ISS-0025: app.returns.gstr3b) and BAS (au, ISS-0026:
app.returns.bas).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from app.returns import bas, gstr3b
from app.returns.computation import Compute, DraftRequest, FormDraft
from app.returns.content import CURRENCY, Note, ReturnContent, period_text
from app.returns.later_documents import NOT_RECOGNISED
from app.returns.red_flags import document_not_read
from app.schemas import Outcome
from app.tenant_data import DocumentInfo

__all__ = ["COMPUTATIONS", "Compute", "Draft", "DraftRequest", "FormDraft", "IncompleteDraft", "draft"]

COMPUTATIONS: dict[tuple[str, str], Compute] = {
    ("in", "GSTR-3B"): gstr3b.compute,
    ("au", "BAS"): bas.compute,
}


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
    documents_told: tuple[str, ...]  # the files of the client it was told of; not part of the content
    made_from: dict[str, Any] | None  # ``FormDraft.made_from``; not part of the content


class IncompleteDraft(ValueError):
    """A computation returned an unknown figure without saying what is missing."""


def _not_read(uploads: Sequence[DocumentInfo], unread: tuple[str, ...]) -> tuple[str, ...]:
    """The client's files that Lodgr could not read: those of ``uploads``, the list that the draft works from, that
    Intake does not know, unless it knows another one with the same bytes, and ``unread``."""
    known = {doc.sha256 for doc in uploads if doc.doc_type not in NOT_RECOGNISED}
    return (*(doc.id for doc in uploads if doc.sha256 not in known), *unread)


def _told_of(uploads: Sequence[DocumentInfo], flagged: Collection[str]) -> tuple[str, ...]:
    """The files of ``uploads`` that the draft read, flagged, or knows to be of no use to it. That is every one but a copy,
    which Intake has not looked at yet, of a file that it has: the draft did not read it and no red flag names it, so the
    return lists it, as if it had come later."""
    return tuple(doc.id for doc in uploads if doc.doc_type is not None or doc.id in flagged)


def draft(request: DraftRequest, compute: Compute) -> Draft:
    """Run ``compute`` and wrap its figures in the return's content."""
    uploads = request.data.hold_documents(request.client.id)  # before the first of them is read
    result = compute(request)
    figures = result.figures
    not_read = _not_read(uploads, result.unread)
    if not_read:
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
        documents_told=_told_of(uploads, set(not_read)),
        made_from=result.made_from,
    )
