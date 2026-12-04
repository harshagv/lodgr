"""User actions on a return: edit, dry run, request review (ISS-0027), approve and reopen
(ISS-0028) (tests/m3_support.py item 7).

prepare -> **dry run** -> **review** -> **approve** -> execute = export (ISS-0029).

- Only the preparing roles (partner, manager, preparer, article) act here; the user always comes
  from the bearer token. Another firm's return is "not found", never "forbidden".
- Every action names the ``version`` it acts on; a version that is not the current one is a
  conflict. The return row is locked (PostgreSQL ``FOR UPDATE``; SQLite serialises every
  transaction with ``BEGIN IMMEDIATE``) and every check runs in the transaction that writes.
- **Edit** (draft only): the figures named are set by hand (``Figure.set_by_hand`` applies the
  red-flag guardrail) and recorded as a new immutable version made by the editor, who joins
  ``prepared_by``. An unknown field, a repeated field or a bad amount changes nothing.
- **Dry run** (any state; it changes nothing): the export the version would produce
  (app.returns.export, the same builder the export step uses), its SHA-256, and a before/after
  report with the reversal path, recorded bound to (return, version). No outbound call.
- **Request review**: draft -> in_review, only with a dry run of exactly the current version and no
  unknown figure. From then on the return is immutable (edits and redrafts are refused).
- **Approve** (non-negotiables 1 and 2): in_review -> approved, recording an append-only approval
  of exactly the current version with the approver's name, role and membership as they are now.
  In one transaction with the return locked, in this order: another firm's return is not found;
  the approver is read again from the database (their role now, not when the token was checked);
  only a partner or manager with a membership on record may approve; nobody who prepared any
  version (``prepared_by`` and every version's author, by user id: a second token is the same
  user) and nobody who holds or ever held a membership that any of them holds or ever held
  (``identity.membership_key``: case, spaces and punctuation ignored) may approve; the return must
  be in review, at the version named, and the approver must acknowledge exactly the fields that
  carry red flags.
- **Reopen**: in_review, approved or exported -> draft; every approval still valid is invalidated
  by an appended ``ReturnApprovalInvalidation`` (the approval itself is never changed), so any
  later version, or this one sent for review again, needs a fresh approval.

Audit: ``return.edited``, ``return.dry_run``, ``return.review_requested``, ``return.approved``,
``return.reopened``; the actor is the user id; the data names versions, fields, hashes and ids, never
a note, a flag message or a reopen reason (free text may hold an identifier).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, identity
from app.db import is_postgres
from app.identity import PREPARING_ROLES, SIGNING_ROLES
from app.masking import mask_text
from app.models import (
    Return,
    ReturnApproval,
    ReturnApprovalInvalidation,
    ReturnDryRun,
    ReturnReopening,
    ReturnVersion,
    User,
    utcnow,
)
from app.returns import service
from app.returns.content import FigureStatus, PreparerEntry, ReturnContent
from app.returns.export import ReturnExport, build_export
from app.returns.service import ReturnState
from app.schemas import FigureEdit, Outcome

REVERSAL = (
    "A dry run changes nothing, so it needs no undoing. Lodgr never files or submits a return: "
    "execute only writes an export file for a human to upload. Until that file is uploaded, the "
    "return can be reopened (every approval is then invalidated), corrected and exported again, "
    "and the new export supersedes this one. Once a human has uploaded a file to a portal, Lodgr "
    "cannot recall it: correct the filing through that portal's own amendment or next-period "
    "adjustment process."
)


class WorkflowError(Exception):
    """A refused workflow action; the message is safe to show the caller (no identifiers)."""


class Forbidden(WorkflowError):
    """The user's role may not do this."""


class NotFound(WorkflowError):
    """No such return in the user's firm."""


class Conflict(WorkflowError):
    """The return's state or version does not allow this now."""


class InvalidEdit(WorkflowError):
    """The edit names a field the return does not have, or the same field twice."""


@dataclass(frozen=True)
class DryRun:
    row: ReturnDryRun
    export: ReturnExport


def _lock_return(session: Session, tenant_id: str, return_id: str) -> Return:
    """The firm's return ``return_id``, locked for this transaction (NotFound for another firm's)."""
    query = select(Return).where(Return.id == return_id, Return.tenant_id == tenant_id)
    if is_postgres(session):
        query = query.with_for_update()
    ret = session.scalar(query)
    if ret is None:
        raise NotFound("unknown return")
    return ret


def _locked_return(session: Session, user: User, return_id: str, what: str) -> Return:
    """The user's firm's return ``return_id``, locked for this transaction, if their role may
    ``what``."""
    if user.role not in PREPARING_ROLES:
        raise Forbidden(f"role {user.role} may not {what}")
    return _lock_return(session, user.tenant_id, return_id)


def _require_current(ret: Return, version: str) -> None:
    if version != ret.version:
        raise Conflict("that version is not the return's current version; reload the return")


def _require_draft(ret: Return, what: str) -> None:
    if ret.state != ReturnState.DRAFT.value:
        raise Conflict(f"this return is {ret.state}; only a draft can be {what}")


def edit(session: Session, user: User, return_id: str, version: str, edits: list[FigureEdit]) -> Return:
    """Set ``edits`` by hand on the draft at ``version``; the return at its new version."""
    ret = _locked_return(session, user, return_id, "edit returns")
    _require_draft(ret, "edited")
    _require_current(ret, version)
    current, content = service.current_content(session, ret)
    figures = {f.field: f for f in content.figures}
    named = [e.field for e in edits]
    if len(set(named)) != len(named):
        raise InvalidEdit("each field may be edited once per request")
    unknown = [name for name in named if name not in figures]
    if unknown:
        raise InvalidEdit(f"this return has no figure {', '.join(unknown)}")
    for e in edits:
        figures[e.field] = figures[e.field].set_by_hand(
            e.amount, PreparerEntry(user_id=user.id, note=mask_text(e.note))
        )
    edited = ReturnContent.model_validate(
        {**content.model_dump(), "figures": [figures[f.field] for f in content.figures]}
    )
    # Unknown while any figure is: what is missing stays listed until no figure needs it.
    still_unknown = edited.unknown
    new, created = service.store_version(
        session,
        ret,
        edited,
        outcome=Outcome.UNKNOWN if still_unknown else Outcome.OK,
        missing=tuple(current.missing) if still_unknown else (),
        created_by=user.id,
        task_id=None,
    )
    audit.append(
        session,
        tenant_id=ret.tenant_id,
        actor=user.id,
        action="return.edited",
        subject=ret.id,
        data={"from_version": version, "version": new, "fields": sorted(named), "new_version": created},
    )
    return ret


def dry_run_report(after: ReturnExport, before: ReturnExport | None) -> dict[str, Any]:
    """The before/after report: ``before`` is the export last made (None before the first), and
    ``changes`` lists every field whose amount differs (every field, from null, the first time)."""
    after_figures = {f["field"]: f["amount"] for f in after.document["figures"]}
    before_figures = None if before is None else {f["field"]: f["amount"] for f in before.document["figures"]}
    old = before_figures or {}
    fields = [*after_figures, *(f for f in old if f not in after_figures)]
    return {
        "before": {
            "exported_version": None if before is None else before.document["version"],
            "figures": before_figures,
        },
        "after": {"version": after.document["version"], "figures": after_figures},
        "changes": [
            {"field": f, "before": old.get(f), "after": after_figures.get(f)}
            for f in fields
            if before_figures is None or old.get(f) != after_figures.get(f)
        ],
        "reversal": REVERSAL,
    }


def dry_run(session: Session, user: User, return_id: str, version: str) -> DryRun:
    """Preview the export of ``version`` and record the dry run; nothing else changes."""
    ret = _locked_return(session, user, return_id, "run dry runs")
    _require_current(ret, version)
    current, _ = service.current_content(session, ret)
    export = build_export(ret.id, current)
    # ISS-0029: ``before`` becomes the export of the version last exported, once exports exist.
    report = dry_run_report(export, before=None)
    row = ReturnDryRun(
        tenant_id=ret.tenant_id,
        return_id=ret.id,
        version=current.version,
        export_sha256=export.sha256,
        report=report,
        created_by=user.id,
    )
    session.add(row)
    session.flush()
    audit.append(
        session,
        tenant_id=ret.tenant_id,
        actor=user.id,
        action="return.dry_run",
        subject=ret.id,
        data={"version": row.version, "dry_run_id": row.id, "export_sha256": row.export_sha256},
    )
    return DryRun(row=row, export=export)


def find_dry_run(session: Session, ret: Return, dry_run_id: str) -> ReturnDryRun | None:
    """The dry run ``dry_run_id`` of this return (None for another return's or firm's). The caller
    still compares its ``version`` with the version it acts on."""
    return session.scalar(
        select(ReturnDryRun).where(
            ReturnDryRun.id == dry_run_id,
            ReturnDryRun.return_id == ret.id,
            ReturnDryRun.tenant_id == ret.tenant_id,
        )
    )


def request_review(session: Session, user: User, return_id: str, version: str, dry_run_id: str) -> Return:
    """Send the draft at ``version`` for review; it is immutable from then on."""
    ret = _locked_return(session, user, return_id, "request review")
    _require_draft(ret, "sent for review")
    _require_current(ret, version)
    run = find_dry_run(session, ret, dry_run_id)
    if run is None or run.version != ret.version:
        raise Conflict("review needs a dry run of exactly this version; run one first")
    _, content = service.current_content(session, ret)
    unknown = [f.field for f in content.figures if f.status is FigureStatus.UNKNOWN]
    if unknown:
        raise Conflict(f"these figures are unknown and must be entered first: {', '.join(unknown)}")
    ret.state = ReturnState.IN_REVIEW.value
    session.flush()
    audit.append(
        session,
        tenant_id=ret.tenant_id,
        actor=user.id,
        action="return.review_requested",
        subject=ret.id,
        data={"version": ret.version, "dry_run_id": run.id},
    )
    return ret


# -- approve and reopen (ISS-0028) ----------------------------------------------------------------


def _approver_now(session: Session, user: User) -> User:
    """``user`` read again inside this transaction (PostgreSQL: share-locked, so a role or
    membership change cannot commit before the approval does): the role that counts is the one
    held now, not when the token was checked."""
    query = (
        select(User)
        .where(User.id == user.id, User.tenant_id == user.tenant_id)
        .execution_options(populate_existing=True)
    )
    if is_postgres(session):
        query = query.with_for_update(read=True)
    current = session.scalar(query)
    if current is None:
        raise Forbidden("unknown approver")
    return current


def preparers(session: Session, ret: Return) -> list[str]:
    """Everyone who prepared any version of ``ret``: ``prepared_by`` and, as a second source, the
    author of every stored version (they always agree; either alone is enough to refuse)."""
    authors = session.scalars(
        select(ReturnVersion.created_by).where(
            ReturnVersion.return_id == ret.id, ReturnVersion.tenant_id == ret.tenant_id
        )
    )
    return sorted({*service.prepared_by(session, ret), *authors})


def four_eyes_refusal(session: Session, ret: Return, approver: User) -> str | None:
    """Why ``approver`` (read in this transaction) is barred from approving ``ret`` as one of its
    preparers, or None.

    Decided on user ids and memberships, never on tokens: a second token is the same user id, a
    promotion does not remove anyone from ``prepared_by``, and a membership is compared across
    everything each person holds or ever held, so moving a number to a new account does not help."""
    prepared = preparers(session, ret)
    if approver.id in prepared:
        return "you prepared this return, so you cannot approve it (four-eyes rule)"
    held = identity.memberships_held(session, ret.tenant_id, [approver.id])
    if held & identity.memberships_held(session, ret.tenant_id, prepared):
        return "a preparer of this return holds or held your membership number (four-eyes rule)"
    return None


def flagged_fields(session: Session, ret: Return) -> list[str]:
    """The fields of the current version that carry a red flag, sorted."""
    _, content = service.current_content(session, ret)
    return sorted(f.field for f in content.figures if f.flags)


def approve(
    session: Session,
    user: User,
    return_id: str,
    version: str,
    acknowledged_flags: list[str],
    *,
    now: datetime | None = None,
) -> ReturnApproval:
    """Approve ``version`` of the return in review (checks in the module docstring's order)."""
    ret = _lock_return(session, user.tenant_id, return_id)
    approver = _approver_now(session, user)
    if approver.role not in SIGNING_ROLES:
        raise Forbidden(f"role {approver.role} may not approve returns; a partner or manager signs")
    body, number = approver.membership_body, approver.membership_number
    if body is None or number is None or identity.membership_key(body, number) is None:
        raise Forbidden("an approver needs a membership body and number on record")
    refusal = four_eyes_refusal(session, ret, approver)
    if refusal is not None:
        raise Forbidden(refusal)
    if ret.state != ReturnState.IN_REVIEW.value:
        raise Conflict(f"this return is {ret.state}; only a return in review can be approved")
    _require_current(ret, version)
    flagged = flagged_fields(session, ret)
    if sorted(acknowledged_flags) != flagged:
        raise Conflict(
            "acknowledged_flags must name exactly the fields that carry red flags: "
            + (", ".join(flagged) or "none")
        )
    row = ReturnApproval(
        return_id=ret.id,
        tenant_id=ret.tenant_id,
        version=ret.version,
        approved_by=approver.id,
        approver_name=approver.name,
        approver_role=approver.role,
        membership_body=body,
        membership_number=number,
        acknowledged_flags=flagged,
        approved_at=now if now is not None else utcnow(),
    )
    session.add(row)
    ret.state = ReturnState.APPROVED.value
    session.flush()
    audit.append(
        session,
        tenant_id=ret.tenant_id,
        actor=approver.id,
        action="return.approved",
        subject=ret.id,
        data={
            "approval_id": row.id,
            "version": row.version,
            "acknowledged_flags": flagged,
            "role": row.approver_role,
            "membership_body": row.membership_body,
            "membership_number": row.membership_number,
        },
    )
    return row


def reopen(session: Session, user: User, return_id: str, reason: str) -> Return:
    """Send the return back to draft, invalidating every approval of it that is still valid."""
    ret = _locked_return(session, user, return_id, "reopen returns")
    if ret.state == ReturnState.DRAFT.value:
        raise Conflict("this return is already a draft")
    reopening = ReturnReopening(
        return_id=ret.id,
        tenant_id=ret.tenant_id,
        from_state=ret.state,
        version=ret.version,
        reason=mask_text(reason),
        reopened_by=user.id,
    )
    session.add(reopening)
    session.flush()
    invalidated = []
    for approval, gone in service.approval_rows(session, ret):
        if not gone:
            session.add(
                ReturnApprovalInvalidation(
                    approval_id=approval.id,
                    return_id=ret.id,
                    tenant_id=ret.tenant_id,
                    reopening_id=reopening.id,
                )
            )
            invalidated.append(approval.id)
    ret.state = ReturnState.DRAFT.value
    session.flush()
    audit.append(
        session,
        tenant_id=ret.tenant_id,
        actor=user.id,
        action="return.reopened",
        subject=ret.id,
        data={
            "reopening_id": reopening.id,
            "from_state": reopening.from_state,
            "version": ret.version,
            "invalidated_approvals": invalidated,
        },
    )
    return ret
