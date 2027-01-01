"""Withdrawing a wrongly uploaded or replaced document (ISS-0062; the contract is the docstring of
tests/scenarios/test_document_withdrawal.py): the withdrawal itself, and which past results used a
document that was withdrawn.

**Withdrawal.** ``withdraw`` adds one append-only ``DocumentWithdrawal`` and one ``document.withdrawn``
audit event. The document, its bytes and every earlier event stay. From then on no agent or return
builder is given it: ``app.tenant_data.TenantReader`` leaves it out, and nothing else hands documents
to them. There is no undo; the same file uploaded again is another document.

Locks (PostgreSQL): the document's row (FOR NO KEY UPDATE, so a second withdrawal waits and then finds
the first), the user's row shared (``identity.user_now``), the audit chain last. The user's advisory lock
was taken when the request authenticated. The unique constraint on ``DocumentWithdrawal.document_id`` is
the second line.

**A return that used a withdrawn document goes no further** (ISS-0064): app.returns.workflow refuses its
review, approval and export while :func:`check_return` finds one. Such a step locks the return, the
user's row shared, the rows of all documents the version rests on (:func:`lock_documents`), then the
audit chain. So it and a withdrawal of one of them come one after the other, and in that order in the log.

A step takes the lock of a withdrawal on them, FOR NO KEY UPDATE, though it only reads them (ISS-0074). So
all who want a document queue for it, and a withdrawal waits for the steps that came before it, not for
later ones (one that asks in the very moment when the row comes free may still pass). A shared lock is
granted past a withdrawal that waits: while somebody exported four returns of one register without a pause,
one of them always had it. The price is that steps on returns that share a document come one after the
other. They did so before too, for the audit chain, which each holds to its end.

No cycle is possible. Of these locks, whoever holds a document's row waits only for

- a later document: a step takes all of its own in one go, by id. A withdrawal and Intake's classification,
  which updates the document's row, take one and no other;
- a user's row shared (a withdrawal);
- the audit chain.

Whoever holds the audit chain waits for none of them. Whoever holds a user's row exclusively (a role change)
never waits for a document or a return, and one who only waits for a user's row does not hold up those who
share it. Edits, reopenings and drafts being recorded, which lock the return first too, touch no document's
row. But a draft holds its task and the client while it waits for a return, and who has that return may wait
for a document. So what a step writes once it has its documents refers to neither: a foreign key would wait
for the draft, and close a circle.

**What a result used.** The documents a figure of it rests on, or that are the reason it has none:

- those it names: a ``document_id`` anywhere in its data (lineage, findings), or ``document:<id>`` in
  ``missing`` (:func:`named_documents`). Of a return's content only the sources of its figures count
  (:func:`sources_of`): a red flag can cite a file just because nothing of it is in the return (ISS-0114).
  For the same reason the list of files that a reconciliation did not read does not count (``UNREAD``, ISS-0121);
- those it took without a line to cite, such as a GSTR-2B with no document in it. Only the run knows
  these, so it says so (``AgentResult.documents_used``); when an agent says nothing, every document it
  read counts.

Both are recorded when the result is: per run (``TaskDocumentsUsed``), each time a version becomes a
return's current one (``ReturnDocumentsUsed``: the same version can come from other documents after a
redraft) and per export. They are kept beside the result, never in what a version hashes. Whether a
result is flagged is worked out on reading, so no order of a run and a withdrawal can miss one.

**After figures were entered by hand** a return rests on the documents that gave a figure of its last draft and
on those that are the reason for a figure that is unknown now, and on no others (ISS-0065; :func:`after_edit`).
A draft says which documents are behind each figure (``AgentResult.documents_by_figure``), and that is recorded
with each version too (``ReturnFigureDocuments``). A return drafted before this was recorded, or by a
computation that does not say, can be flagged for longer, never for less.

A result from before this was recorded has no such row. It is flagged by the documents it names, and
``SourceCheck.recorded`` is False: a document it used without naming it cannot be known, and Lodgr says
so rather than let an empty list look certain.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app import audit, computations, identity
from app.db import is_postgres
from app.identity import SIGNING_ROLES
from app.masking import mask_text
from app.models import (
    Document,
    DocumentWithdrawal,
    Return,
    ReturnDocumentsUsed,
    ReturnExportRecord,
    ReturnFigureDocuments,
    ReturnVersion,
    Task,
    TaskDocumentsUsed,
    User,
)
from app.returns.content import Figure

WITHDRAWING_ROLES = SIGNING_ROLES  # partner and manager (user decision, 2026-12-23)
_MISSING_DOCUMENT = "document:"  # ``missing`` names an unusable document as ``document:<id>``
UNREAD = "unread_documents"  # where a reconciliation lists the files it did not read (app.reconcile.unread)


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
    """The ids of the documents a result names: every ``document_id`` in ``data``, however deep, but for
    those listed as ``UNREAD``, and every ``document:<id>`` in ``missing``."""
    found = {m.removeprefix(_MISSING_DOCUMENT) for m in missing if m.startswith(_MISSING_DOCUMENT)}
    todo = [data]
    while todo:
        value = todo.pop()
        if isinstance(value, dict):
            named = value.get("document_id")
            if isinstance(named, str):
                found.add(named)
            todo += (inner for key, inner in value.items() if key != UNREAD)
        elif isinstance(value, list | tuple):
            todo += value
    return found


def sources_of(content: Mapping[str, Any]) -> set[str]:
    """The ids of the documents that the figures of a return's ``content`` cite as their sources. What only a red flag
    cites is not among them, so clearing away a file that could not be read stops no return. Where such a file is why a
    figure is unknown, ``missing`` and the draft's ``documents_by_figure`` say so, for as long as it is."""
    return named_documents([figure["lineage"] for figure in content["figures"]])


def record_task(session: Session, task: Task, documents: Collection[str]) -> None:
    """Record what the run that just completed ``task`` used. The last row counts: a worker of a version from
    before ISS-0076 whose lease has ended can complete a task that is done, and its result then stays."""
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


def record_by_figure(session: Session, ret: Return, documents: Mapping[str, Collection[str]] | None) -> None:
    """Record which documents are behind each figure of the version just made current; None when that is not known.
    The return's last row counts."""
    by_figure = None if documents is None else {field: sorted(ids) for field, ids in documents.items()}
    session.add(
        ReturnFigureDocuments(
            tenant_id=ret.tenant_id, return_id=ret.id, version=ret.version, documents=by_figure
        )
    )


def recorded_by_figure(session: Session, ret: Return) -> dict[str, list[str]] | None:
    """Which documents are behind each figure of the return's last draft, as recorded with its current version; None
    when that was not recorded."""
    row = session.scalar(
        select(ReturnFigureDocuments)
        .where(ReturnFigureDocuments.return_id == ret.id, ReturnFigureDocuments.tenant_id == ret.tenant_id)
        .order_by(ReturnFigureDocuments.seq.desc())
        .limit(1)
    )
    return row.documents if row is not None and row.version == ret.version else None


def after_edit(
    session: Session,
    ret: Return,
    figures: Iterable[Figure],
    by_figure: Mapping[str, Collection[str]] | None,
    *,
    lacked: Collection[str],
    lacks: Collection[str],
) -> set[str] | None:
    """What an edit of the return's current version still rests on, cited by it or not; None when that was never
    recorded. ``figures`` are those after the edit, ``by_figure`` is what :func:`recorded_by_figure` says.

    A document the last draft computed a figure with stays, whatever was set by hand since: an edited figure
    keeps its ``computed_amount``, and a 0.00 may cite no line. One that was only why figures were unknown goes
    when the last of them is entered, whatever else is unknown, and is back when one of them is cleared. One that
    is recorded but behind no figure stays.

    When ``by_figure`` is None, only ``missing`` can tell: what it named before the edit (``lacked``) goes,
    unless it still names it (``lacks``). It is one list for the whole return and does not name every reason, so
    such a return can be flagged too long, never too short. A redraft settles it."""
    documents = recorded_for(session, ret)
    if documents is None:
        return None
    if by_figure is None:
        return documents - named_documents(None, lacked) | named_documents(None, lacks)
    gave: set[str] = set()
    entered: set[str] = set()  # the reasons for figures that were entered by hand
    unknown: set[str] = set()  # the reasons for figures that are unknown now
    for figure in figures:
        behind = by_figure[figure.field]
        if figure.computed_amount is not None:
            gave.update(behind)
        elif figure.amount is not None:
            entered.update(behind)
        else:
            unknown.update(behind)
    return documents - (entered - gave) | unknown


# -- past results that used a withdrawn document ---------------------------------------------------


@dataclass(frozen=True)
class Withdrawn:
    document_id: str
    withdrawn_at: str  # ISO 8601 UTC


@dataclass(frozen=True)
class SourceCheck:
    """The withdrawn documents a result used, in upload order, whether everything it used is on record
    (False: only the documents it names could be checked), and whether an older computation made it
    (app.computations)."""

    withdrawn: tuple[Withdrawn, ...] = ()
    recorded: bool = True
    older: bool = False

    def view(self) -> dict[str, Any]:
        """The three keys every task, return and export record shows."""
        return {
            "withdrawn_documents": [
                {"document_id": w.document_id, "withdrawn_at": w.withdrawn_at} for w in self.withdrawn
            ],
            "sources_recorded": self.recorded,
            "older_computation": self.older,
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


def _check(gone: Iterable[Withdrawn], used: Collection[str], *, recorded: bool, older: bool) -> SourceCheck:
    return SourceCheck(tuple(w for w in gone if w.document_id in used), recorded, older)


def _version_names(content: str, missing: Iterable[str]) -> set[str]:
    return sources_of(json.loads(content)) | named_documents(None, missing)


def check_task(session: Session, task: Task) -> SourceCheck:
    """The withdrawn documents ``task``'s result used, and whether an older computation made it."""
    if task.result is None:
        return SourceCheck()
    older = computations.task_is_older(session, task)
    client_id = task.payload.get("client_id")
    gone = withdrawn_documents(session, task.tenant_id, client_id if isinstance(client_id, str) else None)
    used = session.scalar(
        select(TaskDocumentsUsed.document_ids)
        .where(TaskDocumentsUsed.task_id == task.id, TaskDocumentsUsed.tenant_id == task.tenant_id)
        .order_by(TaskDocumentsUsed.seq.desc())
        .limit(1)
    )
    if used is not None:
        return _check(gone, used, recorded=True, older=older)
    if not gone:
        return SourceCheck(recorded=False, older=older)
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
    return _check(gone, named, recorded=False, older=older)


def _rests_on(session: Session, ret: Return) -> tuple[set[str], bool]:
    """The documents the current version of ``ret`` rests on, and whether that is on record (False: only
    those it names are known)."""
    documents = recorded_for(session, ret)
    if documents is not None:
        return documents, True
    content, missing = session.execute(
        select(ReturnVersion.content, ReturnVersion.missing).where(
            ReturnVersion.return_id == ret.id,
            ReturnVersion.tenant_id == ret.tenant_id,
            ReturnVersion.version == ret.version,
        )
    ).one()
    return _version_names(content, missing), False


def check_return(session: Session, ret: Return) -> SourceCheck:
    """The withdrawn documents the current version of ``ret`` rests on, and whether an older computation made
    it: the flags it shows. app.returns.workflow asks the same before it sends a return for review, approves or
    exports it, so flag and refusal never disagree. It takes no lock: a caller that acts on the withdrawn
    documents calls :func:`lock_documents` first."""
    gone = withdrawn_documents(session, ret.tenant_id, ret.client_id)
    documents, recorded = _rests_on(session, ret)
    return _check(gone, documents, recorded=recorded, older=computations.return_is_older(session, ret))


def lock_documents(session: Session, ret: Return) -> None:
    """PostgreSQL: keep every document the current version of ``ret`` rests on from being withdrawn until
    the caller's transaction ends, waiting for a withdrawal under way or one that waits itself. The caller
    holds the return's lock and its user's row, and has not touched the audit chain (module docstring, Locks).

    FOR NO KEY UPDATE, as a withdrawal takes it, so that whoever comes later waits behind it: FOR SHARE is
    granted past a withdrawal that waits (ISS-0074), and FOR KEY SHARE would let one pass that has the row.
    In id order, so that all who lock several do it in one order, and of two steps with the same documents
    only one waits for the other. :func:`check_return` asked after this sees a withdrawal this waited for:
    connections run at READ COMMITTED, where each statement sees what was committed before it began (at
    REPEATABLE READ it would not), and it reads columns, never an object the session has cached.
    SQLite needs no lock: BEGIN IMMEDIATE lets no other transaction write."""
    if not is_postgres(session):
        return
    documents, _ = _rests_on(session, ret)
    session.execute(
        select(Document.id)
        .where(
            Document.id.in_(documents),
            Document.tenant_id == ret.tenant_id,
            Document.client_id == ret.client_id,
        )
        .order_by(Document.id)
        .with_for_update(key_share=True)
    ).all()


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
    version rests on and whether an older computation made it. Two queries, however many returns there are;
    a version's content is fetched only if nothing was recorded for it and its client has a withdrawn
    document."""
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
        select(
            Return,
            used.document_ids,
            ReturnVersion.missing,
            case((unrecorded, ReturnVersion.content)),
            computations.recorded_for(Return).scalar_subquery(),
        )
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
    for ret, documents, missing, content, revisions in session.execute(query):
        older = computations.is_older(revisions, ret.form)
        if documents is None:
            named = _version_names(content, missing) if content is not None else ()
            found.append((ret, _check(gone, named, recorded=False, older=older)))
        else:
            found.append((ret, _check(gone, documents, recorded=True, older=older)))
    return found


def check_exports(
    session: Session, ret: Return, exports: Collection[ReturnExportRecord]
) -> dict[str, SourceCheck]:
    """For each of ``ret``'s ``exports``: the withdrawn documents the version exported rested on, and whether an
    older computation made it (it did when nothing about it is on record)."""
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
    older = computations.older_exports(session, ret)
    return {
        e.id: _check(gone, recorded[e.id], recorded=True, older=older.get(e.id, True))
        if e.id in recorded
        else _check(gone, named[e.version], recorded=False, older=older.get(e.id, True))
        for e in exports
    }
