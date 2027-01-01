"""ORM tables. Every tenant-owned row carries tenant_id; every query on them must filter by it."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utcnow() -> datetime:
    """Naive UTC. Both SQLite and PostgreSQL ``timestamp`` columns hold it without conversion."""
    return datetime.now(UTC).replace(tzinfo=None)


def new_id() -> str:
    return uuid.uuid4().hex


class Tenant(Base):
    """A firm. One deployment normally serves one firm; the model allows several for tenancy tests."""

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    demo: Mapped[bool] = mapped_column(default=False)


class Client(Base):
    __tablename__ = "clients"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    jurisdiction: Mapped[str] = mapped_column(String(2))
    # GSTIN or ABN: public registration numbers, not secret.
    registration_id: Mapped[str | None] = mapped_column(String(32))


class ClientProfile(Base):
    """A client's compliance facts (the keys rule ``applies_if`` conditions read), one row per client.

    A separate table rather than a column on ``clients`` because ``init_db`` only creates missing
    tables; existing databases pick this up without a migration.
    """

    __tablename__ = "client_profiles"

    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    facts: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class Document(Base):
    """An uploaded client document's metadata. The bytes live encrypted in app.documents.DocumentStore,
    in a file named by ``id``; nothing here holds them."""

    __tablename__ = "documents"
    __table_args__ = (Index("ix_documents_client", "tenant_id", "client_id", "sha256"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)  # upload order
    id: Mapped[str] = mapped_column(String(32), unique=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"))
    filename: Mapped[str] = mapped_column(String(255))  # metadata only; never part of a path
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))  # portal | email | whatsapp
    doc_type: Mapped[str | None] = mapped_column(String(32))  # set by Intake; null until classified
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class DocumentWithdrawal(Base):
    """A document no longer used, who withdrew it, when and why (append-only, at most one per document;
    app.withdrawals). ``reason`` is the user's text, masked. The document and its bytes stay.

    A separate table rather than a column on ``documents`` because ``init_db`` only creates missing
    tables."""

    __tablename__ = "document_withdrawals"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), unique=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    reason: Mapped[str] = mapped_column(Text)
    withdrawn_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    withdrawn_at: Mapped[datetime] = mapped_column(default=utcnow)


class DocumentDates(Base):
    """When what is in an upload is dated (append-only; app.returns.later_documents): one row each time Intake looked
    at it, and the last counts. ``dates`` has the first and the last day of each month that the file has something
    of, or would have if day and month are exchanged in it, where that looks so. It is null when that cannot be told,
    and for a type of file that no return asks it of. No row for an upload that Intake looked at before ISS-0143.

    A separate table rather than a column on ``documents`` because ``init_db`` only creates missing
    tables."""

    __tablename__ = "document_dates"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(64))  # no foreign key, as in TaskDocumentsUsed
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    # [["2026-09-02", "2026-09-30"], ...]
    dates: Mapped[list[list[str]] | None] = mapped_column(JSON(none_as_null=True))


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (Index("ix_tasks_claim", "status", "run_after", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    task_type: Mapped[str] = mapped_column(String(64))
    agent: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued|running|done|failed
    outcome: Mapped[str | None] = mapped_column(String(32))  # AgentResult.outcome once done
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    summary: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"))
    locked_by: Mapped[str | None] = mapped_column(String(64))
    locked_at: Mapped[datetime | None]
    run_after: Mapped[datetime] = mapped_column(default=utcnow)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class TaskRequester(Base):
    """The authenticated user who queued a task through the API (none on the M0 header path).

    Set only from the bearer token (app.api), never from a payload. A separate table rather than a
    column on ``tasks`` because ``init_db`` only creates missing tables.
    """

    __tablename__ = "task_requesters"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)


class TaskDocumentsUsed(Base):
    """The documents a completed run used, cited or not (append-only; app.withdrawals). One row per
    completion; the last counts. None for a task completed before ISS-0062."""

    __tablename__ = "task_documents_used"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # No foreign key to tenants: the row can be written with the audit chain locked, and checking the
    # key would then wait for a transaction that holds the firm's row and waits for the chain.
    tenant_id: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    document_ids: Mapped[list[str]] = mapped_column(JSON)


class TaskComputations(Base):
    """The revision of each computation behind the figures of a completed run (append-only;
    app.computations). One row per completion that gave figures; the last counts. None for a task
    completed before ISS-0081."""

    __tablename__ = "task_computations"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(64))  # no foreign key, as in TaskDocumentsUsed
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    revisions: Mapped[dict[str, int]] = mapped_column(JSON)  # {"gstr2b_itc": 1}


class User(Base):
    """A person in one firm with one role (app.identity.Role). A membership (body, number) pair is
    held by at most one user of a firm, so one professional cannot have two identities there: the
    number as entered is kept here, and uniqueness however it is formatted is ``MembershipHolder``."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("tenant_id", "membership_body", "membership_number", name="uq_users_membership"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(16))
    membership_body: Mapped[str | None] = mapped_column(String(8))  # ICAI | CPA | TPB
    membership_number: Mapped[str | None] = mapped_column(String(32))
    client_id: Mapped[str | None] = mapped_column(ForeignKey("clients.id"))  # for client users
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class MembershipHolder(Base):
    """The user of a firm who currently holds a membership, keyed by its normalised form
    (``app.identity.membership_key``: ICAI 990001, 99-0001, 990 001 and the same digits of another script
    are one key; CPA 990001 is another). The unique constraint is what makes a membership belong to one
    user of a firm, also between concurrent transactions; ``app.identity.check_membership`` only answers
    early. One row per user with a usable membership, kept in step with ``User`` by app.identity (not
    append-only: ``UserMembership`` is the history).

    A separate table rather than a column on ``users`` because ``init_db`` only creates missing
    tables; ``init_db`` fills it in for users created before it existed (ISS-0035) and puts right the keys
    of an earlier version (ISS-0130)."""

    __tablename__ = "membership_holders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "membership_body", "membership_key", name="uq_membership_holders"),
    )

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    membership_body: Mapped[str] = mapped_column(String(8))
    # A key can be longer than its number (Ⅶ is VII in it), but membership_key gives none longer than this.
    membership_key: Mapped[str] = mapped_column(String(96))


class ApiToken(Base):
    """An API token: only the SHA-256 of the secret is stored, never the secret (app.identity)."""

    __tablename__ = "api_tokens"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)  # hex SHA-256; the lookup key
    label: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    revoked_at: Mapped[datetime | None]


class Return(Base):
    """One return per (client, form, period) (tests/m3_support.py items 5-6). ``version`` is the
    current version; every version's content is a ``ReturnVersion`` row (app.returns.service)."""

    __tablename__ = "returns"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "client_id", "form", "period_start", "period_end", name="uq_returns_period"
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"))
    jurisdiction: Mapped[str] = mapped_column(String(2))
    form: Mapped[str] = mapped_column(String(32))
    period_start: Mapped[date]
    period_end: Mapped[date]
    state: Mapped[str] = mapped_column(String(16))  # app.returns.service.ReturnState
    version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class ReturnVersion(Base):
    """One immutable version of a return (database triggers reject UPDATE and DELETE). ``content``
    is the canonical JSON text whose SHA-256 is ``version``, kept as text so it hashes the same on
    every read; approvals name a version, so every version stays readable."""

    __tablename__ = "return_versions"
    __table_args__ = (UniqueConstraint("return_id", "version", name="uq_return_versions"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    version: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(16))  # ok | unknown
    missing: Mapped[list[str]] = mapped_column(JSON)  # the first time; what it lacks now: ReturnMissing
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"))  # null for a user's edit
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ReturnPreparer(Base):
    """A user who prepared some version of a return (drafted, redrafted or edited it), in the order
    they joined. Taken only from the authenticated requester, never from a payload: the four-eyes
    rule compares approvers against these user ids."""

    __tablename__ = "return_preparers"
    __table_args__ = (UniqueConstraint("return_id", "user_id", name="uq_return_preparers"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    added_at: Mapped[datetime] = mapped_column(default=utcnow)


class ReturnDryRun(Base):
    """A dry run of one exact version of a return (append-only, like versions): the SHA-256 of the
    export that version would produce (the bytes are rebuilt from the version by
    app.returns.export) and the before/after report the human saw. Review and export name a dry
    run, and it counts only for the (return, version) it is bound to."""

    __tablename__ = "return_dry_runs"
    __table_args__ = (Index("ix_return_dry_runs_version", "return_id", "version"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(32), unique=True, default=new_id)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"))
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    version: Mapped[str] = mapped_column(String(64))
    export_sha256: Mapped[str] = mapped_column(String(64))
    report: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AuditEvent(Base):
    """Hash-chained, append-only (database triggers reject UPDATE and DELETE)."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_subject", "tenant_id", "subject"),)  # the events of a return

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    at: Mapped[str] = mapped_column(String(40))  # ISO-8601 UTC, stored as text so the hash is stable
    actor: Mapped[str] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(64))
    subject: Mapped[str] = mapped_column(String(100))
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)


class UserMembership(Base):
    """Every membership (body, number) a user has held, in the order recorded (append-only).

    Written by app.identity whenever a user is created or changed with a membership. The four-eyes
    rule (app.returns.workflow) compares every membership an approver has held with every one a
    preparer has held, so moving a membership number from one account to another cannot make a
    second identity for the same professional."""

    __tablename__ = "user_memberships"
    __table_args__ = (
        UniqueConstraint("user_id", "membership_body", "membership_number", name="uq_user_memberships"),
    )

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    membership_body: Mapped[str] = mapped_column(String(8))
    membership_number: Mapped[str] = mapped_column(String(32))
    recorded_at: Mapped[datetime] = mapped_column(default=utcnow)


class ReturnApproval(Base):
    """A sign-off of one exact version of a return (tests/m3_support.py item 7), append-only.

    The approver's name, role and membership are copied here when they approve, so a later rename,
    demotion or membership change never alters what was signed. Whether it still counts is not
    stored on the row: a ``ReturnApprovalInvalidation`` records that (reopen), so no row is ever
    changed."""

    __tablename__ = "return_approvals"
    __table_args__ = (Index("ix_return_approvals_version", "return_id", "version"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(32), unique=True, default=new_id)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"))
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    version: Mapped[str] = mapped_column(String(64))
    approved_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    approver_name: Mapped[str] = mapped_column(String(200))
    approver_role: Mapped[str] = mapped_column(String(16))
    membership_body: Mapped[str] = mapped_column(String(8))
    membership_number: Mapped[str] = mapped_column(String(32))
    acknowledged_flags: Mapped[list[str]] = mapped_column(JSON)  # sorted field names
    approved_at: Mapped[datetime] = mapped_column(default=utcnow)


class ReturnReopening(Base):
    """A return sent back to draft (append-only). ``reason`` is the user's text, masked."""

    __tablename__ = "return_reopenings"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(32), unique=True, default=new_id)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    from_state: Mapped[str] = mapped_column(String(16))
    version: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    reopened_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    reopened_at: Mapped[datetime] = mapped_column(default=utcnow)


class ReturnApprovalInvalidation(Base):
    """An approval that no longer counts, and the reopening that ended it (append-only; at most
    one per approval)."""

    __tablename__ = "return_approval_invalidations"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    approval_id: Mapped[str] = mapped_column(ForeignKey("return_approvals.id"), unique=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    reopening_id: Mapped[str] = mapped_column(ForeignKey("return_reopenings.id"))
    invalidated_at: Mapped[datetime] = mapped_column(default=utcnow)


class ReturnExportRecord(Base):
    """One export of one exact version of a return (execute = export only; tests/m3_support.py
    items 7-8), append-only. Written only after the gate in app.returns.workflow passed: a valid
    approval of exactly this version (``approval_id``) and a dry run of exactly this version
    (``dry_run_id``) whose export SHA-256 matched the bytes built now. ``content`` holds the exact
    bytes served for download (JSON or CSV from app.returns.export) and ``sha256`` their hash, so
    the file a human uploads never depends on a later rebuild. Nothing is ever submitted to a
    portal."""

    __tablename__ = "return_exports"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(32), unique=True, default=new_id)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    version: Mapped[str] = mapped_column(String(64))
    dry_run_id: Mapped[str] = mapped_column(ForeignKey("return_dry_runs.id"))
    approval_id: Mapped[str] = mapped_column(ForeignKey("return_approvals.id"))
    format: Mapped[str] = mapped_column(String(8))  # json | csv
    sha256: Mapped[str] = mapped_column(String(64))  # of ``content``
    filename: Mapped[str] = mapped_column(String(200))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    exported_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    exported_at: Mapped[datetime] = mapped_column(default=utcnow)


class ReturnDocumentsUsed(Base):
    """The documents a version of a return rests on, cited or not (append-only; app.withdrawals): one
    row each time a version becomes the current one (the last counts: a redraft can give the same
    version from other documents), and one per export (``export_id``) with what its version rested on
    then. None for what was recorded before ISS-0062."""

    __tablename__ = "return_documents_used"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    version: Mapped[str] = mapped_column(String(64))
    export_id: Mapped[str | None] = mapped_column(ForeignKey("return_exports.id"), unique=True)
    document_ids: Mapped[list[str]] = mapped_column(JSON)


class ReturnFigureDocuments(Base):
    """Which documents are behind each figure of a return's last draft: those its amount was computed with, or that
    are why it is unknown (append-only; app.withdrawals). One row each time a version becomes the current one; an
    edit's repeats what the version it changed had. Only the last row of a return counts, and only if it is of the
    current version: a redraft can give the same version from other documents. ``documents`` is null when the
    computation does not say, and for edits of a draft from before ISS-0065, which itself has no row."""

    __tablename__ = "return_figure_documents"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    version: Mapped[str] = mapped_column(String(64))
    # {"4(A)(5).cess": [document id, ...], ...}, every field of the return
    documents: Mapped[dict[str, list[str]] | None] = mapped_column(JSON(none_as_null=True))


class ReturnComputations(Base):
    """The revision of each computation that made a version of a return (append-only; app.computations): one
    row each time a version becomes the current one (the last of a version counts: a redraft can give the
    same version again), and one per export (``export_id``) with what its version had then. An edit's row
    repeats the one of the version it changed, and is empty when that had none. None for what was recorded
    before ISS-0081."""

    __tablename__ = "return_computations"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    version: Mapped[str] = mapped_column(String(64))
    export_id: Mapped[str | None] = mapped_column(ForeignKey("return_exports.id"), unique=True)
    revisions: Mapped[dict[str, int]] = mapped_column(JSON)  # {"GSTR-3B": 1, "gstr2b_itc": 1}


class ReturnNotes(Base):
    """What a draft of a return noted (its ``notes``; append-only; app.returns.service): one row for each draft, an
    empty list when there was nothing to note. None for a draft from before ISS-0106."""

    __tablename__ = "return_notes"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"))  # the draft's
    notes: Mapped[list[dict[str, Any]]] = mapped_column(JSON)  # app.returns.content.Note


class ReturnDocumentsTold(Base):
    """The files of the client that a draft of a return was told of (append-only; app.returns.service): one row for
    each draft. What is not in it came after the draft (app.returns.later_documents). No row for a draft from before
    ISS-0143."""

    __tablename__ = "return_documents_told"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"))  # the draft's
    document_ids: Mapped[list[str]] = mapped_column(JSON)


class ReturnMadeFrom(Base):
    """What a draft of a return was made from, and what it left out (append-only; app.returns.made_from): one row for each
    draft, without the times of the uploads. No row for a draft from before ISS-0126."""

    __tablename__ = "return_made_from"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"))  # the draft's
    made_from: Mapped[dict[str, Any]] = mapped_column(JSON)


class ReturnMissing(Base):
    """What a return lacked (its ``missing``) each time a version became its current one, by a draft or an edit
    (append-only; app.returns.service). The last row of a version counts: unknown figures look the same whatever
    is missing, so a redraft can give the same version again and lack something else. None for a version that
    last became current before ISS-0066."""

    __tablename__ = "return_missing"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    return_id: Mapped[str] = mapped_column(ForeignKey("returns.id"), index=True)
    version: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"))  # the draft's; null for a user's edit
    missing: Mapped[list[str]] = mapped_column(JSON)
