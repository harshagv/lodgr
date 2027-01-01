"""The returns service: the only code that writes returns (tests/m3_support.py items 4-6).

Agents only read (``TenantReader``). The Returns Prep agent hands back a draft's content, read as a
``DraftReturn`` proposed write; the orchestrator's one apply step records it here, in the
transaction that completes the task, as it records Intake's classification (ISS-0009, ISS-0041). User actions on a return (edit, dry run, review: ISS-0027;
approval and reopen: ISS-0028; export: ISS-0029) are in app.returns.workflow, which records versions
and preparers through this module.

Lifecycle. One return per (client, form, period), in state ``draft`` -> ``in_review`` ->
``approved`` -> ``exported``. A draft request:

- needs a named preparer: the authenticated user who queued the task (``TaskRequester``, set from
  the bearer token by the API, never from a payload). Without one (the M0 header path), or when
  that user may no longer prepare, the task is refused and nothing is written;
- creates the return the first time; while it is a ``draft``, records a new version when the
  content changed and adds the requester to ``prepared_by``; in any other state it is refused and
  nothing changes;
- is refused while the current version holds a figure a user set by hand (``edited`` or
  ``preparer_entered``): a fresh computation would silently discard that work. The refusal names
  the fields (never their notes). A preparer clears a hand-set figure with PATCH (ISS-0031; human
  decision 2026-12-04): an edited figure is ``computed`` again, a preparer-entered one ``unknown``
  again, so once none is hand-set the redraft goes ahead and recomputes everything from the
  current sources. A redraft never carries a hand-set figure forward.

Versions are immutable rows (``ReturnVersion``; triggers reject UPDATE and DELETE) holding the
canonical JSON text whose SHA-256 is the version, so an approval can name exactly what it approved.
What a return lacks is not part of that: it is recorded beside the version each time one becomes the
current one (``ReturnMissing``, ISS-0066), and read with ``missing_of``. Nor is what a draft noted for whoever
signs: it is recorded with each draft and with nothing else (``ReturnNotes``, ISS-0106), and read with ``notes_of``.
Which files of the client a draft was told of is recorded in the same way (``ReturnDocumentsTold``, ISS-0143), and so is
what it was made from and what it left out (``ReturnMadeFrom``, ISS-0126). ``files_of`` reads both, and which files came
after.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from datetime import UTC
from enum import StrEnum
from itertools import batched
from typing import Any

from pydantic import ValidationError
from sqlalchemy import ColumnElement, ScalarSelect, and_, func, select
from sqlalchemy.orm import Session

from app import audit, computations, withdrawals
from app.db import is_postgres
from app.identity import PREPARING_ROLES
from app.masking import mask_text
from app.models import (
    AuditEvent,
    Client,
    Document,
    Return,
    ReturnApproval,
    ReturnApprovalInvalidation,
    ReturnDocumentsTold,
    ReturnDryRun,
    ReturnExportRecord,
    ReturnMadeFrom,
    ReturnMissing,
    ReturnNotes,
    ReturnPreparer,
    ReturnVersion,
    Task,
    TaskRequester,
    User,
)
from app.returns.content import (
    HAND_SET,
    FigureStatus,
    ReturnContent,
    canonical_json,
    period_text,
    short_version,
    version_of,
)
from app.returns.later_documents import later_documents
from app.schemas import AgentResult, DraftReturn, Outcome, ReturnSummary, ReturnView
from app.task_types import ReturnDraftRequested

DRAFT_TASK = "return.draft_requested"


class ReturnState(StrEnum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"  # immutable from here on (ISS-0027)
    APPROVED = "approved"  # ISS-0028; reopen sends it back to draft
    EXPORTED = "exported"  # ISS-0029


REDRAFTABLE = frozenset({ReturnState.DRAFT})


class DraftContractError(ValueError):
    """The agent's draft does not fit the task that asked for it."""


def _requester(session: Session, tenant_id: str, task_id: str) -> User | None:
    return session.scalar(
        select(User)
        .join(TaskRequester, TaskRequester.user_id == User.id)
        .where(
            TaskRequester.task_id == task_id,
            TaskRequester.tenant_id == tenant_id,
            User.tenant_id == tenant_id,
        )
    )


def _find(session: Session, tenant_id: str, request: ReturnDraftRequested) -> Return | None:
    """The return the request names, locked (PostgreSQL) like every workflow action locks it, so a
    redraft cannot read ``draft`` and then write after a review or approval of that return."""
    query = select(Return).where(
        Return.tenant_id == tenant_id,
        Return.client_id == request.client_id,
        Return.form == request.form,
        Return.period_start == request.period_start,
        Return.period_end == request.period_end,
    )
    if is_postgres(session):
        query = query.with_for_update()
    return session.scalar(query)


def _preparer_or_refusal(
    session: Session, tenant_id: str, task_id: str, request: ReturnDraftRequested
) -> User | str:
    """The named preparer of a draft request, or why it is refused."""
    user = _requester(session, tenant_id, task_id)
    if user is None:
        return (
            "A return draft needs a named preparer: queue return.draft_requested with a bearer token. "
            "Nothing was drafted."
        )
    if user.role not in PREPARING_ROLES:
        return f"The requesting user's role ({user.role}) may not prepare returns. Nothing was drafted."
    existing = _find(session, tenant_id, request)
    if existing is not None and existing.state not in REDRAFTABLE:
        return (
            f"This return is {existing.state}, so it cannot be redrafted; it must be reopened first. "
            "Nothing changed."
        )
    hand_set = hand_set_fields(session, existing) if existing is not None else []
    if hand_set:
        return (
            f"This draft has figures a user set by hand ({', '.join(hand_set)}); a redraft would "
            "discard them, so it is refused. Nothing changed."
        )
    return user


def _refused(reason: str) -> AgentResult:
    return AgentResult(outcome=Outcome.REFUSED, summary=reason)


def precheck(session: Session, task: Task) -> AgentResult | None:
    """The refusal for a draft request that cannot be recorded, before any work is done; None if it
    may go ahead. ``record_draft`` checks again when it writes."""
    request = ReturnDraftRequested.model_validate(task.payload)
    found = _preparer_or_refusal(session, task.tenant_id, task.id, request)
    return _refused(found) if isinstance(found, str) else None


def pending_draft(task: Task, result: AgentResult) -> DraftReturn | None:
    """The draft the agent's result proposes (its ``data.content``), checked against the task; None
    when the agent drafted nothing (an unsupported form, a refusal, no such client). Raises
    DraftContractError."""
    raw = result.data.get("content")
    if raw is None:
        return None
    request = ReturnDraftRequested.model_validate(task.payload)
    try:
        content = ReturnContent.model_validate(raw)
    except ValidationError as exc:
        raise DraftContractError(f"the draft's content is invalid: {exc}") from exc
    draft = DraftReturn(
        request=request,
        content=content,
        outcome=result.outcome,
        missing=tuple(result.missing),
        summary=result.summary,
        documents=tuple(
            sorted(
                {
                    *(result.documents_used or ()),
                    # Not of all its data: a register_findings can cite a copy that no figure rests on (ISS-0105).
                    *withdrawals.sources_of(raw),
                    *withdrawals.named_documents(None, result.missing),
                }
            )
        ),
        documents_by_figure=result.documents_by_figure,
        notes=result.notes,
        documents_told=result.documents_told,
        made_from=result.made_from,
    )
    check_draft(task, draft)
    return draft


def check_draft(task: Task, draft: DraftReturn) -> None:
    """Raise DraftContractError unless ``draft`` is for exactly the client, form and period ``task``
    names, with an outcome that fits its figures (ok, or unknown with missing). What it says of the documents
    behind them has to cover every figure: a document could have given one that is left out."""
    request = ReturnDraftRequested.model_validate(task.payload)
    content = draft.content
    asked = (request.client_id, request.jurisdiction.value, request.form)
    if (
        draft.request != request
        or (content.client_id, content.jurisdiction, content.form) != asked
        or content.period != period_text(request.period_start, request.period_end)
    ):
        raise DraftContractError("the draft is not for the client, form and period the task names")
    unknown = content.unknown or bool(draft.missing)
    if draft.outcome not in (Outcome.OK, Outcome.UNKNOWN) or unknown != (draft.outcome is Outcome.UNKNOWN):
        raise DraftContractError(f"a draft's outcome is ok, or unknown with missing; got {draft.outcome}")
    by_figure = draft.documents_by_figure
    if by_figure is not None and set(by_figure) != {f.field for f in content.figures}:
        raise DraftContractError(
            "a draft says for all of its figures which documents are behind them, or for none"
        )


def record_draft(session: Session, task: Task, draft: DraftReturn) -> AgentResult:
    """Record ``draft`` for ``task`` in the caller's transaction and return the task's result:
    ``data`` is ``{return_id, version, state, created, new_version}``; refused when the checks fail
    now. The orchestrator calls this only through its apply step, after ``check_draft``."""
    tenant_id, task_id, request = task.tenant_id, task.id, draft.request
    # Lock the client row (PostgreSQL) so two drafts of one client are recorded one after the other.
    client_query = select(Client.id).where(Client.id == request.client_id, Client.tenant_id == tenant_id)
    if is_postgres(session):
        client_query = client_query.with_for_update()
    if session.scalar(client_query) is None:
        return _refused("This firm has no such client. Nothing was drafted.")
    found = _preparer_or_refusal(session, tenant_id, task_id, request)
    if isinstance(found, str):
        return _refused(found)
    preparer = found
    ret = _find(session, tenant_id, request)
    created = ret is None
    if ret is None:
        ret = Return(
            tenant_id=tenant_id,
            client_id=request.client_id,
            jurisdiction=request.jurisdiction.value,
            form=request.form,
            period_start=request.period_start,
            period_end=request.period_end,
            state=ReturnState.DRAFT.value,
            version=version_of(draft.content.as_json()),
        )
        session.add(ret)
        session.flush()
    version, new_version = store_version(
        session,
        ret,
        draft.content,
        outcome=draft.outcome,
        missing=draft.missing,
        created_by=preparer.id,
        task_id=task_id,
        documents=draft.documents,
        documents_by_figure=draft.documents_by_figure,
        revisions=computations.revisions_now(ret.form),
    )
    if draft.notes is not None:
        notes = [note.model_dump(mode="json", exclude_none=True) for note in draft.notes]
        session.add(ReturnNotes(tenant_id=tenant_id, return_id=ret.id, task_id=task_id, notes=notes))
    if draft.documents_told is not None:
        told = list(draft.documents_told)
        session.add(
            ReturnDocumentsTold(tenant_id=tenant_id, return_id=ret.id, task_id=task_id, document_ids=told)
        )
    if draft.made_from is not None:
        session.add(
            ReturnMadeFrom(tenant_id=tenant_id, return_id=ret.id, task_id=task_id, made_from=draft.made_from)
        )
    audit.append(
        session,
        tenant_id=tenant_id,
        actor=preparer.id,
        action="return.drafted",
        subject=ret.id,
        data={
            "client_id": ret.client_id,
            "form": ret.form,
            "period": draft.content.period,
            "version": version,
            "outcome": draft.outcome.value,
            "missing": list(draft.missing),
            "created": created,
            "new_version": new_version,
            "task_id": task_id,
        },
    )
    recorded = "a new return" if created else ("a new version" if new_version else "an unchanged version")
    return AgentResult(
        outcome=draft.outcome,
        summary=f"{draft.summary} Recorded as {recorded} ({short_version(version)}).",
        data={
            "return_id": ret.id,
            "version": version,
            "state": ret.state,
            "created": created,
            "new_version": new_version,
        },
        missing=list(draft.missing),
        documents_used=draft.documents,
    )


def store_version(
    session: Session,
    ret: Return,
    content: ReturnContent,
    *,
    outcome: Outcome,
    missing: tuple[str, ...],
    created_by: str,
    task_id: str | None,
    documents: Collection[str] | None,
    documents_by_figure: Mapping[str, Collection[str]] | None,
    revisions: Mapping[str, int],
) -> tuple[str, bool]:
    """Make ``content`` the return's current version, adding an immutable ``ReturnVersion`` row
    unless one with that hash exists, and add ``created_by`` to ``prepared_by``. Returns the version
    and whether its row is new. ``task_id`` is null for a user's edit (app.returns.workflow). ``missing`` is
    recorded each time (``missing_of``); a row that exists keeps what it said the first time. It is masked here, once
    for a draft and for an edit, as app.queue.complete masks that of the task: a source's own text can be in it (ISS-0094).
    ``documents`` are those it rests on beside the ones its figures cite, recorded for app.withdrawals; None
    when that is not known, and then nothing is recorded. What ``missing`` names is not added to them: an edit
    carries on the whole list of its draft, also for figures entered since. ``documents_by_figure`` says which are
    behind each figure; None when that is not known. ``revisions`` are those of the computations that made it
    (app.computations), today's for a draft. For an edit both are those of the version it changed."""
    missing = tuple(mask_text(entry) for entry in missing)
    data = content.as_json()
    text, version = canonical_json(data), version_of(data)
    new_version = version_row(session, ret.tenant_id, ret.id, version) is None
    if new_version:
        session.add(
            ReturnVersion(
                return_id=ret.id,
                tenant_id=ret.tenant_id,
                version=version,
                content=text,
                outcome=outcome.value,
                missing=list(missing),
                created_by=created_by,
                task_id=task_id,
            )
        )
    ret.version = version
    add_preparer(session, ret, created_by)
    if documents is not None:
        withdrawals.record_version(session, ret, {*documents, *withdrawals.sources_of(data)})
    withdrawals.record_by_figure(session, ret, documents_by_figure)
    computations.record_version(session, ret, revisions)
    session.add(
        ReturnMissing(
            tenant_id=ret.tenant_id, return_id=ret.id, version=version, task_id=task_id, missing=list(missing)
        )
    )
    session.flush()
    return version, new_version


def current_content(session: Session, ret: Return) -> tuple[ReturnVersion, ReturnContent]:
    """The row and the validated content of the return's current version."""
    row = version_row(session, ret.tenant_id, ret.id, ret.version)
    if row is None:  # written in the same transaction as the return; never absent
        raise LookupError(f"return {ret.id} has no row for its current version")
    return row, ReturnContent.model_validate(json.loads(row.content))


def missing_of(session: Session, current: ReturnVersion) -> tuple[str, ...]:
    """What the return lacks at its current version ``current``: what was recorded the last time that version
    became the current one, or what its row says when that was before ISS-0066. It asks by version, so the
    answer is true of the version that was read, also when a redraft is stored a moment later."""
    recorded = session.scalar(
        select(ReturnMissing.missing)
        .where(
            ReturnMissing.return_id == current.return_id,
            ReturnMissing.tenant_id == current.tenant_id,
            ReturnMissing.version == current.version,
        )
        .order_by(ReturnMissing.seq.desc())
        .limit(1)
    )
    return tuple(current.missing if recorded is None else recorded)


def _last_draft(current: ReturnVersion) -> ScalarSelect[str | None]:
    """The task of the return's last draft, also after edits of it. That is the last one before the version ``current``
    last became the current one, so what is recorded with it is true of the version that was read, as the answer of
    ``missing_of`` is."""
    of_this = (ReturnMissing.return_id == current.return_id, ReturnMissing.tenant_id == current.tenant_id)
    made_current = select(func.max(ReturnMissing.seq)).where(
        *of_this, ReturnMissing.version == current.version
    )
    return (
        select(ReturnMissing.task_id)
        .where(
            *of_this,
            ReturnMissing.task_id.is_not(None),
            ReturnMissing.seq <= made_current.scalar_subquery(),
        )
        .order_by(ReturnMissing.seq.desc())
        .limit(1)
        .scalar_subquery()
    )


def _of_last_draft(
    recorded: type[ReturnNotes] | type[ReturnDocumentsTold] | type[ReturnMadeFrom], current: ReturnVersion
) -> ColumnElement[bool]:
    """Which row of ``recorded`` is that of the return's last draft. There is none when that draft was made before Lodgr kept
    it, or by a worker that does not."""
    return and_(
        recorded.return_id == current.return_id,
        recorded.tenant_id == current.tenant_id,
        recorded.task_id == _last_draft(current),
    )


def notes_of(session: Session, current: ReturnVersion) -> list[dict[str, Any]] | None:
    """What the last draft of the return noted; None when it has no record of that: whether there was something to note is not
    known then."""
    return session.scalar(select(ReturnNotes.notes).where(_of_last_draft(ReturnNotes, current)))


def files_of(
    session: Session, ret: Return, current: ReturnVersion
) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None]:
    """The files of the client that came after the last draft of the return and may belong to it
    (app.returns.later_documents), and those that this draft was made from or left out (app.returns.made_from), with the
    time of each upload. Either is None when the draft has no record for it: it is not known then. Both records are read at
    once: another draft can be recorded between two queries, and a file would be in both places or in neither."""
    told: list[str] | None
    made_from: dict[str, Any] | None
    told, made_from = session.execute(
        select(
            select(ReturnDocumentsTold.document_ids)
            .where(_of_last_draft(ReturnDocumentsTold, current))
            .scalar_subquery(),
            select(ReturnMadeFrom.made_from).where(_of_last_draft(ReturnMadeFrom, current)).scalar_subquery(),
        )
    ).one()
    return (
        None if told is None else later_documents(session, ret, told),
        None if made_from is None else _with_times(session, ret.tenant_id, made_from),
    )


def _with_times(session: Session, tenant_id: str, made_from: dict[str, Any]) -> dict[str, Any]:
    """``made_from`` as a draft recorded it, with the time of each upload after its id."""
    uploads = [
        entry["document_id"] for kind in made_from.values() for entry in kind["files"] + kind["left_out"]
    ]
    times: dict[str, str] = {}
    for some in batched(uploads, 500):  # a query takes only so many ids
        rows = session.execute(
            select(Document.id, Document.created_at).where(
                Document.tenant_id == tenant_id, Document.id.in_(some)
            )
        )
        times |= {document_id: withdrawals.utc_text(created_at) for document_id, created_at in rows}

    def timed(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {"document_id": e["document_id"], "uploaded_at": times.get(e["document_id"]), **e}
            for e in entries
        ]

    return {
        name: {**kind, "files": timed(kind["files"]), "left_out": timed(kind["left_out"])}
        for name, kind in made_from.items()
    }


def drafted_missing(session: Session, ret: Return, unknown: Collection[str]) -> tuple[str, ...]:
    """What the computation said is missing for the figures ``unknown`` (ISS-0031): the ``missing`` of the
    last draft. A redraft is refused while any figure is hand-set and never carries one forward, so a
    preparer-entered figure cleared back to ``unknown`` was unknown in the draft it was entered over, and
    lacks what that draft listed.

    A draft from before ISS-0066 has no record. Then it is the ``missing`` of the latest drafted version
    (made by a draft task, not a user's edit) in which every one of these figures is unknown; empty if
    there is none. Versions are deduplicated by hash (a redraft that comes back to earlier content reuses
    that row), so the newest drafted row is not always that draft: a row in which one of these figures was
    computed is skipped."""
    last_draft = session.scalar(
        select(ReturnMissing.missing)
        .where(
            ReturnMissing.return_id == ret.id,
            ReturnMissing.tenant_id == ret.tenant_id,
            ReturnMissing.task_id.is_not(None),
        )
        .order_by(ReturnMissing.seq.desc())
        .limit(1)
    )
    if last_draft:  # an empty list explains no unknown figure: a worker from before ISS-0066 drafted since
        return tuple(last_draft)
    rows = session.scalars(
        select(ReturnVersion)
        .where(
            ReturnVersion.return_id == ret.id,
            ReturnVersion.tenant_id == ret.tenant_id,
            ReturnVersion.task_id.is_not(None),
        )
        .order_by(ReturnVersion.seq.desc())
    )
    wanted = set(unknown)
    for row in rows:
        drafted = ReturnContent.model_validate(json.loads(row.content))
        if wanted <= {f.field for f in drafted.figures if f.status is FigureStatus.UNKNOWN}:
            return tuple(row.missing)
    return ()


def hand_set_fields(session: Session, ret: Return) -> list[str]:
    """The fields of the current version that a user set by hand (edited or preparer-entered)."""
    _, content = current_content(session, ret)
    return [f.field for f in content.figures if f.status in HAND_SET]


def add_preparer(session: Session, ret: Return, user_id: str) -> None:
    """Add ``user_id`` to the return's ``prepared_by`` (once). Also for ISS-0027's edits."""
    known = session.scalar(
        select(ReturnPreparer.seq).where(
            ReturnPreparer.return_id == ret.id,
            ReturnPreparer.tenant_id == ret.tenant_id,
            ReturnPreparer.user_id == user_id,
        )
    )
    if known is None:
        session.add(ReturnPreparer(return_id=ret.id, tenant_id=ret.tenant_id, user_id=user_id))


def version_row(session: Session, tenant_id: str, return_id: str, version: str) -> ReturnVersion | None:
    return session.scalar(
        select(ReturnVersion).where(
            ReturnVersion.return_id == return_id,
            ReturnVersion.tenant_id == tenant_id,
            ReturnVersion.version == version,
        )
    )


def prepared_by(session: Session, ret: Return) -> list[str]:
    """The user ids that prepared any version of ``ret``, in the order they joined (the four-eyes
    rule, ISS-0028, compares approvers against these)."""
    return list(
        session.scalars(
            select(ReturnPreparer.user_id)
            .where(ReturnPreparer.return_id == ret.id, ReturnPreparer.tenant_id == ret.tenant_id)
            .order_by(ReturnPreparer.seq)
        )
    )


# -- reads (the API; always scoped to the caller's firm) ------------------------------------------


def find_return(session: Session, tenant_id: str, return_id: str) -> Return | None:
    """This firm's return ``return_id``, or None (another firm's id is not revealed)."""
    return session.scalar(select(Return).where(Return.id == return_id, Return.tenant_id == tenant_id))


def list_returns(session: Session, tenant_id: str, client_id: str | None = None) -> list[ReturnSummary]:
    return [
        ReturnSummary(
            return_id=r.id,
            client_id=r.client_id,
            form=r.form,
            period=period_text(r.period_start, r.period_end),
            state=r.state,
            version=r.version,
            **sources.view(),
        )
        for r, sources in withdrawals.check_returns(session, tenant_id, client_id)
    ]


def dry_runs(session: Session, ret: Return) -> list[dict[str, Any]]:
    """The return's dry runs, oldest first, each bound to the version it previewed."""
    rows = session.scalars(
        select(ReturnDryRun)
        .where(ReturnDryRun.return_id == ret.id, ReturnDryRun.tenant_id == ret.tenant_id)
        .order_by(ReturnDryRun.seq)
    )
    return [{"dry_run_id": r.id, "version": r.version, "export_sha256": r.export_sha256} for r in rows]


def approval_rows(session: Session, ret: Return) -> list[tuple[ReturnApproval, bool]]:
    """The return's approvals, oldest first, each with whether a reopen invalidated it."""
    rows = session.execute(
        select(ReturnApproval, ReturnApprovalInvalidation.seq)
        .outerjoin(
            ReturnApprovalInvalidation,
            (ReturnApprovalInvalidation.approval_id == ReturnApproval.id)
            & (ReturnApprovalInvalidation.tenant_id == ReturnApproval.tenant_id),
        )
        .where(ReturnApproval.return_id == ret.id, ReturnApproval.tenant_id == ret.tenant_id)
        .order_by(ReturnApproval.seq)
    )
    return [(approval, invalidated is not None) for approval, invalidated in rows]


def approval_record(approval: ReturnApproval, *, invalidated: bool) -> dict[str, Any]:
    """The approval record (tests/m3_support.py item 7), from what was stored when it was signed."""
    return {
        "approval_id": approval.id,
        "return_id": approval.return_id,
        "version": approval.version,
        "approved_by": {
            "user_id": approval.approved_by,
            "name": approval.approver_name,
            "role": approval.approver_role,
            "membership_body": approval.membership_body,
            "membership_number": approval.membership_number,
        },
        "approved_at": approval.approved_at.replace(tzinfo=UTC).isoformat(),
        "acknowledged_flags": list(approval.acknowledged_flags),
        "status": "invalidated" if invalidated else "valid",
    }


def approvals(session: Session, ret: Return) -> list[dict[str, Any]]:
    return [approval_record(a, invalidated=gone) for a, gone in approval_rows(session, ret)]


def valid_approval(session: Session, ret: Return, version: str) -> ReturnApproval | None:
    """The approval that lets ``version`` of ``ret`` be exported (ISS-0029), or None.

    Only while the return is ``approved`` or ``exported``, ``version`` is its current version, and
    an approval of exactly that version was never invalidated. The caller holds the return's lock
    (app.returns.workflow) so nothing can change between this check and its write."""
    if ret.state not in (ReturnState.APPROVED, ReturnState.EXPORTED) or version != ret.version:
        return None
    found = [a for a, gone in approval_rows(session, ret) if not gone and a.version == version]
    return found[-1] if found else None


def export_rows(session: Session, ret: Return) -> list[ReturnExportRecord]:
    """The return's exports, oldest first (ISS-0029)."""
    return list(
        session.scalars(
            select(ReturnExportRecord)
            .where(ReturnExportRecord.return_id == ret.id, ReturnExportRecord.tenant_id == ret.tenant_id)
            .order_by(ReturnExportRecord.seq)
        )
    )


def last_export(session: Session, ret: Return) -> ReturnExportRecord | None:
    """The return's most recent export, or None before the first."""
    return session.scalar(
        select(ReturnExportRecord)
        .where(ReturnExportRecord.return_id == ret.id, ReturnExportRecord.tenant_id == ret.tenant_id)
        .order_by(ReturnExportRecord.seq.desc())
        .limit(1)
    )


def find_export(session: Session, ret: Return, export_id: str) -> ReturnExportRecord | None:
    """This return's export ``export_id`` (None for another return's or firm's)."""
    return session.scalar(
        select(ReturnExportRecord).where(
            ReturnExportRecord.id == export_id,
            ReturnExportRecord.return_id == ret.id,
            ReturnExportRecord.tenant_id == ret.tenant_id,
        )
    )


def export_records(
    session: Session, ret: Return, rows: Collection[ReturnExportRecord]
) -> list[dict[str, Any]]:
    """The records of ``ret``'s exports ``rows``, each with the withdrawn documents its version used,
    whether an older computation made it, and the hash of its event in the audit log."""
    checks = withdrawals.check_exports(session, ret, rows)
    hashes = _audit_hashes(session, ret) if rows else {}
    return [export_record(row, checks[row.id], hashes.get(row.id)) for row in rows]


def _audit_hashes(session: Session, ret: Return) -> dict[str, str]:
    """Of each export of ``ret``, by its id: the hash of its event in the audit log, which a firm can keep as an
    anchor (ISS-0096). It is read there, so an export from before the record had it has it too. An event that
    somebody changed until it cannot be read is like one that is gone: it has none, and the return opens (ISS-0132)."""
    exported = audit.entries(session).where(
        AuditEvent.tenant_id == ret.tenant_id,
        AuditEvent.subject == ret.id,
        AuditEvent.action == "return.exported",
    )
    hashes: dict[str, str] = {}
    for _seq, *stored in session.execute(exported):
        entry = audit.read_entry(stored)
        said = entry["data"] if entry else None
        export_id = said.get("export_id") if isinstance(said, dict) else None
        if entry and isinstance(export_id, str):
            hashes[export_id] = entry["hash"]
    return hashes


def export_record(
    row: ReturnExportRecord, sources: withdrawals.SourceCheck, audit_hash: str | None
) -> dict[str, Any]:
    """The export record (tests/m3_support.py item 7): ids, version, format and hashes; no content."""
    return {
        "export_id": row.id,
        "return_id": row.return_id,
        "version": row.version,
        "approval_id": row.approval_id,
        "dry_run_id": row.dry_run_id,
        "format": row.format,
        "sha256": row.sha256,
        "filename": row.filename,
        "exported_by": row.exported_by,
        "exported_at": row.exported_at.replace(tzinfo=UTC).isoformat(),
        "audit_hash": audit_hash,
        **sources.view(),
    }


def return_view(session: Session, ret: Return) -> ReturnView:
    current = version_row(session, ret.tenant_id, ret.id, ret.version)
    if current is None:  # written in the same transaction as the return; never absent
        raise LookupError(f"return {ret.id} has no row for its current version")
    content: dict[str, Any] = json.loads(current.content)
    came_later, made_from = files_of(session, ret, current)
    return ReturnView(
        return_id=ret.id,
        client_id=ret.client_id,
        form=ret.form,
        jurisdiction=ret.jurisdiction,
        period=period_text(ret.period_start, ret.period_end),
        state=ret.state,
        version=ret.version,
        outcome=current.outcome,
        missing=list(missing_of(session, current)),
        notes=notes_of(session, current),
        later_documents=came_later,
        made_from=made_from,
        content=content,
        prepared_by=prepared_by(session, ret),
        dry_runs=dry_runs(session, ret),
        approvals=approvals(session, ret),
        exports=export_records(session, ret, export_rows(session, ret)),
        **withdrawals.check_return(session, ret).view(),
    )
