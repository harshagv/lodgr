"""Withdrawing a wrongly uploaded or replaced document (ISS-0062; the contract is the docstring of
tests/scenarios/test_document_withdrawal.py): the withdrawal itself, and which past results used a
document that was withdrawn.

**Withdrawal.** ``withdraw`` adds one append-only ``DocumentWithdrawal`` and one ``document.withdrawn``
audit event. The document, its bytes and every earlier event stay. From then on no agent or return
builder is given it: ``app.tenant_data.TenantReader`` leaves it out, and nothing else hands documents
to them. There is no undo; the same file uploaded again is another document.

Locks (PostgreSQL), in the order an approval takes them: the document's row (FOR NO KEY UPDATE, so a
second withdrawal waits and then finds the first), the user's row (``identity.user_now``), the audit
chain last. The user's advisory lock was taken when the request authenticated. Nothing that holds a
user's row exclusively, or the audit chain, waits for a document's row, so no cycle is possible. The
unique constraint on ``DocumentWithdrawal.document_id`` is the second line.

**What a result used.** The documents a figure of it rests on, or that are the reason it has none:

- those it names: a ``document_id`` anywhere in its data (lineage, findings), or ``document:<id>`` in
  ``missing`` (:func:`named_documents`);
- those it took without a line to cite, such as a GSTR-2B with no document in it. Only the run knows
  these, so it says so (``AgentResult.documents_used``); when an agent says nothing, every document it
  read counts.

Both are recorded when the result is: per run (``TaskDocumentsUsed``), each time a version becomes a
return's current one (``ReturnDocumentsUsed``: the same version can come from other documents after a
redraft) and per export. They are kept beside the result, never in what a version hashes. Whether a
result is flagged is worked out on reading, so no order of a run and a withdrawal can miss one.

A result from before this was recorded has no such row. It is flagged by the documents it names, and
``SourceCheck.recorded`` is False: a document it used without naming it cannot be known, and Lodgr says
so rather than let an empty list look certain.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app import audit, identity
from app.db import is_postgres
from app.identity import SIGNING_ROLES
from app.masking import mask_text
from app.models import (
    Document,
    DocumentWithdrawal,
    Return,
    ReturnDocumentsUsed,
    ReturnExportRecord,
    ReturnVersion,
    Task,
    TaskDocumentsUsed,
    User,
)

WITHDRAWING_ROLES = SIGNING_ROLES  # partner and manager (user decision, 2026-12-23)
_MISSING_DOCUMENT = "document:"  # ``missing`` names an unusable document as ``document:<id>``


# -- the withdrawal -------------------------------------------------------------------------------


class WithdrawalRefused(Exception):
    """Nothing was withdrawn; the message is safe to show the caller."""


class Forbidden(WithdrawalRefused):
    """The user's role may not withdraw documents."""


class UnknownDocument(WithdrawalRefused):
    """The user's firm has no such document of that client (another firm's or client's looks the same)."""


class AlreadyWithdrawn(WithdrawalRefused):
    """The first withdrawal, with its reason, stands."""


def require_role(user: User) -> None:
    if user.role not in WITHDRAWING_ROLES:
        raise Forbidden(f"role {user.role} may not withdraw documents")


def withdraw(
    session: Session, user: User, client_id: str, document_id: str, reason: str
) -> tuple[Document, DocumentWithdrawal]:
    """Withdraw the document in the caller's transaction, as ``user``, for ``reason`` (masked before it
    is stored). The role that counts is the one held now, read again behind the document's lock."""
    require_role(user)
    query = select(Document).where(
        Document.id == document_id, Document.client_id == client_id, Document.tenant_id == user.tenant_id
    )
    if is_postgres(session):
        query = query.with_for_update(key_share=True)
    doc = session.scalar(query)
    if doc is None:
        raise UnknownDocument("unknown document")
    current = identity.user_now(session, user)
    if current is None:
        raise Forbidden("unknown user")
    require_role(current)
    if withdrawal_of(session, doc) is not None:
        raise AlreadyWithdrawn("this document is already withdrawn; the first withdrawal stands")
    row = DocumentWithdrawal(
        document_id=doc.id, tenant_id=doc.tenant_id, withdrawn_by=current.id, reason=mask_text(reason)
    )
    session.add(row)
    session.flush()  # before the audit chain is locked
    audit.append(
        session,
        tenant_id=doc.tenant_id,
        actor=current.id,
        action="document.withdrawn",
        subject=doc.id,
        data={"client_id": doc.client_id, "reason": row.reason},
    )
    return doc, row


def withdrawal_of(session: Session, doc: Document) -> DocumentWithdrawal | None:
    return session.scalar(
        select(DocumentWithdrawal).where(
            DocumentWithdrawal.document_id == doc.id, DocumentWithdrawal.tenant_id == doc.tenant_id
        )
    )


def utc_text(value: datetime) -> str:
    """A stored (naive UTC) time as ISO 8601 UTC, the same text wherever a withdrawal is shown."""
    return value.replace(tzinfo=UTC).isoformat()


# -- what a result used ---------------------------------------------------------------------------


def named_documents(data: Any, missing: Iterable[str] = ()) -> set[str]:
    """The ids of the documents a result names: every ``document_id`` in ``data``, however deep, and
    every ``document:<id>`` in ``missing``."""
    found = {m.removeprefix(_MISSING_DOCUMENT) for m in missing if m.startswith(_MISSING_DOCUMENT)}
    todo = [data]
    while todo:
        value = todo.pop()
        if isinstance(value, dict):
            named = value.get("document_id")
            if isinstance(named, str):
                found.add(named)
            todo += value.values()
        elif isinstance(value, list | tuple):
            todo += value
    return found


def record_task(session: Session, task: Task, documents: Collection[str]) -> None:
    """Record what the run that just completed ``task`` used. The last row counts: a task whose worker
    was thought dead can complete twice."""
    session.add(TaskDocumentsUsed(tenant_id=task.tenant_id, task_id=task.id, document_ids=sorted(documents)))


def record_version(session: Session, ret: Return, documents: Collection[str]) -> None:
    """Record what the version just made current rests on. The last row counts."""
    session.add(
        ReturnDocumentsUsed(
            tenant_id=ret.tenant_id, return_id=ret.id, version=ret.version, document_ids=sorted(documents)
        )
    )


def record_export(session: Session, ret: Return, export: ReturnExportRecord) -> None:
    """Keep with ``export`` what its version rested on when it was exported; nothing when that was never
    recorded."""
    documents = recorded_for(session, ret)
    if documents is not None:
        session.add(
            ReturnDocumentsUsed(
                tenant_id=ret.tenant_id,
                return_id=ret.id,
                version=export.version,
                export_id=export.id,
                document_ids=sorted(documents),
            )
        )


def recorded_for(session: Session, ret: Return) -> set[str] | None:
    """What the return's current version is recorded to rest on; None when it was not recorded."""
    row = session.scalar(
        select(ReturnDocumentsUsed)
        .where(
            ReturnDocumentsUsed.return_id == ret.id,
            ReturnDocumentsUsed.tenant_id == ret.tenant_id,
            ReturnDocumentsUsed.export_id.is_(None),
        )
        .order_by(ReturnDocumentsUsed.seq.desc())
        .limit(1)
    )
    return set(row.document_ids) if row is not None and row.version == ret.version else None


def after_edit(session: Session, ret: Return, missing: Collection[str]) -> set[str] | None:
    """What an edit of the return's current version still rests on, named by it or not; None when that was
    never recorded. A document that was the reason a figure was unknown (named in the current version's
    ``missing``) goes: once the figure is entered by hand nothing rests on it, and while the figure is
    unknown the new version names it itself. One cited by the figure that was changed stays: a figure
    beside it may rest on it with no line to cite (a GSTR-2B whose CGST comes to 0.00), and nothing
    recorded says otherwise. So an edit can be flagged once too often, never too seldom; a redraft settles
    it."""
    documents = recorded_for(session, ret)
    return None if documents is None else documents - named_documents(None, missing)


# -- past results that used a withdrawn document ---------------------------------------------------


@dataclass(frozen=True)
class Withdrawn:
    document_id: str
    withdrawn_at: str  # ISO 8601 UTC


@dataclass(frozen=True)
class SourceCheck:
    """The withdrawn documents a result used, in upload order, and whether everything it used is on
    record (False: only the documents it names could be checked)."""

    withdrawn: tuple[Withdrawn, ...] = ()
    recorded: bool = True

    def view(self) -> dict[str, Any]:
        """The two keys every task, return and export record shows."""
        return {
            "withdrawn_documents": [
                {"document_id": w.document_id, "withdrawn_at": w.withdrawn_at} for w in self.withdrawn
            ],
            "sources_recorded": self.recorded,
        }


def withdrawn_documents(session: Session, tenant_id: str, client_id: str | None = None) -> list[Withdrawn]:
    """The firm's (or one client's) withdrawn documents, in upload order."""
    query = (
        select(Document.id, DocumentWithdrawal.withdrawn_at)
        .join(DocumentWithdrawal, DocumentWithdrawal.document_id == Document.id)
        .where(Document.tenant_id == tenant_id)
        .order_by(Document.seq)
    )
    if client_id is not None:
        query = query.where(Document.client_id == client_id)
    return [Withdrawn(document_id, utc_text(at)) for document_id, at in session.execute(query)]


def _check(gone: Iterable[Withdrawn], used: Collection[str], *, recorded: bool) -> SourceCheck:
    return SourceCheck(tuple(w for w in gone if w.document_id in used), recorded)


def _version_names(content: str, missing: Iterable[str]) -> set[str]:
    return named_documents(json.loads(content), missing)


def check_task(session: Session, task: Task) -> SourceCheck:
    """The withdrawn documents ``task``'s result used."""
    if task.result is None:
        return SourceCheck()
    client_id = task.payload.get("client_id")
    gone = withdrawn_documents(session, task.tenant_id, client_id if isinstance(client_id, str) else None)
    used = session.scalar(
        select(TaskDocumentsUsed.document_ids)
        .where(TaskDocumentsUsed.task_id == task.id, TaskDocumentsUsed.tenant_id == task.tenant_id)
        .order_by(TaskDocumentsUsed.seq.desc())
        .limit(1)
    )
    if used is not None:
        return _check(gone, used, recorded=True)
    if not gone:
        return SourceCheck(recorded=False)
    data = task.result.get("data") or {}
    named = named_documents(data, task.result.get("missing") or ())
    if data.get("return_id") is not None:  # a draft's figures are in the version it recorded
        for content, missing in session.execute(
            select(ReturnVersion.content, ReturnVersion.missing).where(
                ReturnVersion.return_id == data["return_id"],
                ReturnVersion.version == data.get("version"),
                ReturnVersion.tenant_id == task.tenant_id,
            )
        ):
            named |= _version_names(content, missing)
    return _check(gone, named, recorded=False)


def check_return(session: Session, ret: Return) -> SourceCheck:
    """The withdrawn documents the current version of ``ret`` rests on.

    This is the question a refusal of review, approval or export has to ask (ISS-0062, second user
    decision, items 1 and 2; not built yet): in ``app.returns.workflow``, behind the return's lock and
    next to ``_require_current``. It takes no lock itself, so a withdrawal can commit between the
    question and the caller's commit; a refusal that must rule that out share-locks the rows of the
    documents first (return, user, then documents: a withdrawal never waits for a return)."""
    gone = withdrawn_documents(session, ret.tenant_id, ret.client_id)
    documents = recorded_for(session, ret)
    if documents is not None:
        return _check(gone, documents, recorded=True)
    return _check(gone, _named_by_versions(session, ret, gone, [ret.version])[ret.version], recorded=False)


def _named_by_versions(
    session: Session, ret: Return, gone: Collection[Withdrawn], versions: Collection[str]
) -> dict[str, set[str]]:
    """The documents each of these ``versions`` of ``ret`` names; read only if any was withdrawn."""
    named: dict[str, set[str]] = {version: set() for version in versions}
    if gone and named:
        for version, content, missing in session.execute(
            select(ReturnVersion.version, ReturnVersion.content, ReturnVersion.missing).where(
                ReturnVersion.return_id == ret.id,
                ReturnVersion.tenant_id == ret.tenant_id,
                ReturnVersion.version.in_(named),
            )
        ):
            named[version] = _version_names(content, missing)
    return named


def check_returns(
    session: Session, tenant_id: str, client_id: str | None = None
) -> list[tuple[Return, SourceCheck]]:
    """The firm's returns (or one client's), oldest first, each with the withdrawn documents its current
    version rests on. Two queries, however many returns there are; a version's content is fetched only
    if nothing was recorded for it and its client has a withdrawn document."""
    # First: a withdrawal committed after this is not seen at all, rather than half.
    gone = withdrawn_documents(session, tenant_id, client_id)
    used = ReturnDocumentsUsed
    latest = (
        select(func.max(used.seq))
        .where(used.tenant_id == tenant_id, used.export_id.is_(None))
        .group_by(used.return_id)
    )
    withdrawn_from = (
        select(Document.client_id)
        .join(DocumentWithdrawal, DocumentWithdrawal.document_id == Document.id)
        .where(Document.tenant_id == tenant_id)
    )
    unrecorded = and_(used.seq.is_(None), Return.client_id.in_(withdrawn_from))
    query = (
        select(Return, used.document_ids, ReturnVersion.missing, case((unrecorded, ReturnVersion.content)))
        .join(
            ReturnVersion,
            and_(ReturnVersion.return_id == Return.id, ReturnVersion.version == Return.version),
        )
        .outerjoin(
            used, and_(used.return_id == Return.id, used.version == Return.version, used.seq.in_(latest))
        )
        .where(Return.tenant_id == tenant_id)
        .order_by(Return.created_at, Return.id)
    )
    if client_id is not None:
        query = query.where(Return.client_id == client_id)
    found = []
    for ret, documents, missing, content in session.execute(query):
        if documents is None:
            named = _version_names(content, missing) if content is not None else ()
            found.append((ret, _check(gone, named, recorded=False)))
        else:
            found.append((ret, _check(gone, documents, recorded=True)))
    return found


def check_exports(
    session: Session, ret: Return, exports: Collection[ReturnExportRecord]
) -> dict[str, SourceCheck]:
    """For each of ``ret``'s ``exports``: the withdrawn documents the version exported rested on."""
    if not exports:
        return {}
    gone = withdrawn_documents(session, ret.tenant_id, ret.client_id)
    recorded: dict[str | None, list[str]] = {
        export_id: documents
        for export_id, documents in session.execute(
            select(ReturnDocumentsUsed.export_id, ReturnDocumentsUsed.document_ids).where(
                ReturnDocumentsUsed.return_id == ret.id,
                ReturnDocumentsUsed.tenant_id == ret.tenant_id,
                ReturnDocumentsUsed.export_id.is_not(None),
            )
        )
    }
    named = _named_by_versions(session, ret, gone, {e.version for e in exports if e.id not in recorded})
    return {
        e.id: _check(gone, recorded[e.id], recorded=True)
        if e.id in recorded
        else _check(gone, named[e.version], recorded=False)
        for e in exports
    }
