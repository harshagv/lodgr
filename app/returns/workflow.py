"""User actions on a return: edit, dry run, request review (ISS-0027), approve and reopen
(ISS-0028), export (ISS-0029) (tests/m3_support.py item 7).

prepare -> **dry run** -> **review** -> **approve** -> **execute = export**.

- Only the preparing roles (partner, manager, preparer, article) act here; the user always comes
  from the bearer token, and every action reads them again with the return locked (PostgreSQL
  ``FOR SHARE`` on their row), so the role that counts is the one held now, not when the token was
  checked. Another firm's return is "not found", never "forbidden". The role is asked before the return
  is looked for too: whoever may not act is told only that, whether there is such a return or not
  (ISS-0131).
- Every action names the ``version`` it acts on; a version that is not the current one is a
  conflict. The return row is locked (PostgreSQL ``FOR UPDATE``; SQLite serialises every
  transaction with ``BEGIN IMMEDIATE``) and every check runs in the transaction that writes.
- **Edit** (draft only): the figures named are set by hand (``Figure.set_by_hand`` applies the
  red-flag guardrail) or cleared (``clear: true``, ISS-0031: ``Figure.cleared`` returns a hand-set
  figure to what the computation gave, an edited one to ``computed`` and a preparer-entered one to
  ``unknown``, restoring what is missing), and recorded as a new immutable version made by the
  editor, who joins ``prepared_by``. An unknown field, a repeated field, a bad amount or clearing a
  figure no user set changes nothing. A clear is an edit like any other: a new version, so earlier
  dry runs no longer match it, and only in ``draft`` (where no approval is valid).
- **Dry run** (any state; it changes nothing): the export the version would produce
  (app.returns.export, the same builder the export step uses), its SHA-256, and a before/after
  report with the reversal path, recorded bound to (return, version). ``before`` is the export of
  the version last exported (null before the first export). No outbound call.
- **Withdrawn documents** (ISS-0064; tests/scenarios/test_document_withdrawal.py item 6): a return whose
  current version rests on a withdrawn document (``withdrawals.check_return``, the flag every read
  shows) is not sent for review, approved, exported or exported again, by anyone, until it is redrafted. If
  the document was only why figures are unknown, entering those by hand is enough (``withdrawals.after_edit``).
  Asked after who asks, which return, its state, version and approval, and before the dry run, unknown
  figures and red flags, which it would be no use to put right. The rows of the version's documents
  are locked first (PostgreSQL ``FOR NO KEY UPDATE``), so a withdrawal at the same moment either came
  before the step and is seen, or waits for it, but not for steps that come later (ISS-0074). Edits, dry
  runs and reopening are not refused.
- **Older computations** (ISS-0081; tests/scenarios/test_results_of_older_logic.py item 4): a return whose
  current version was made by a computation that has been corrected since, or by one that is not on record
  (``computations.return_is_older``, the flag every read shows), is refused the same steps. Asked next, so
  when both hold the answer is the one for the document. Only a redraft clears it: an edit is recorded with
  the revisions of the version it changed. Figures set by hand stand in the way of a redraft, so the refusal
  names them.
- **Request review**: draft -> in_review, only when no document the version used is withdrawn and no older
  computation made it, with a dry run of exactly the current version and no unknown figure. From then on
  the return is immutable (edits and redrafts are refused).
- **Approve** (non-negotiables 1 and 2): in_review -> approved, recording an append-only approval
  of exactly the current version with the approver's name, role and membership as they are now.
  Nobody but a partner or manager gets as far as the return. Then, in one transaction with the
  return locked, in this order: another firm's return is not found; the approver is read again
  from the database (their role now, not when the token was checked);
  only a partner or manager with a membership on record may approve; nobody who prepared any
  version (``prepared_by`` and every version's author, by user id: a second token is the same
  user) and nobody who holds or ever held a membership that any of them holds or ever held
  (``identity.membership_key``: case, spaces and punctuation ignored) may approve; the return must
  be in review, at the version named; no document that version used may be withdrawn, and no older
  computation may have made it; and the approver must acknowledge exactly the fields that carry red flags.
- **Reopen**: in_review, approved or exported -> draft; every approval still valid is invalidated
  by an appended ``ReturnApprovalInvalidation`` (the approval itself is never changed), so any
  later version, or this one sent for review again, needs a fresh approval.
- **Export** (execute = export only; non-negotiables 1 and 6): writes the JSON or CSV file a human
  uploads; Lodgr never files, submits or calls out. Nobody without a preparing role gets as far as
  the return. Then, in one transaction with the return locked, in
  this order: another firm's return is not found; the caller is read again from the database and
  must hold a preparing role now; the return must be ``approved`` or ``exported``; the version named
  must be the current one; an approval of exactly that version must still be valid
  (``service.valid_approval``), and whoever gave it must still count as none of the preparers
  (``four_eyes_refusal``); no document that version used may be withdrawn, and no older computation
  may have made it; the dry run named must be of this return, this firm and exactly that version; and the
  export built now from the stored version (``build_export``, the dry run's own builder) must hash to the
  dry run's ``export_sha256``, so the file is byte for byte what the dry run showed. Any refusal writes
  nothing. On success an append-only ``ReturnExportRecord`` keeps the bytes served, their SHA-256
  and the approval and dry run it relied on, and the return is ``exported``. Exporting again
  (another format, or the same) needs all of the same, so a document withdrawn, a computation corrected or a
  preparer's membership given to the approver since the last export stops it; what was exported stays and can
  be downloaded. After a reopen the old approval is invalidated, so a re-export needs a fresh review, dry run
  and approval of the version then current.

Audit: ``return.edited``, ``return.dry_run``, ``return.review_requested``, ``return.approved``,
``return.reopened``, ``return.exported``; the actor is the user id; the data names versions, fields,
hashes and ids, and for an export a random ``salt`` (app.audit), never a note, a flag message, a reopen
reason (free text may hold an identifier) or exported content. A refused step writes nothing here. A
refused approval or export is recorded once its transaction has rolled back (app.api ``_session``,
ISS-0042).
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, computations, identity, withdrawals
from app.db import is_postgres
from app.identity import PREPARING_ROLES, SIGNING_ROLES, Role
from app.masking import mask_text
from app.models import (
    Return,
    ReturnApproval,
    ReturnApprovalInvalidation,
    ReturnDryRun,
    ReturnExportRecord,
    ReturnReopening,
    ReturnVersion,
    User,
    utcnow,
)
from app.returns import service
from app.returns.content import FigureStatus, NotHandSet, PreparerEntry, ReturnContent, short_version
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


def _require_role(user: User, roles: frozenset[Role], what: str) -> None:
    if user.role not in roles:
        raise Forbidden(f"role {user.role} may not {what}")


def _locked_return(
    session: Session, user: User, return_id: str, what: str, roles: frozenset[Role] = PREPARING_ROLES
) -> tuple[Return, User]:
    """The user's firm's return ``return_id``, locked for this transaction, and the user as they are
    now, if their role may ``what``. Asked twice. First of the token's user, before the return is looked
    for, so whoever may not learns neither from the answer nor from a wait whether it is there
    (ISS-0131). Then, after the return lock, of the user read again by ``_user_now``, so on PostgreSQL a
    role change racing the action either waits for it or is the role checked (ISS-0048)."""
    _require_role(user, roles, what)
    ret = _lock_return(session, user.tenant_id, return_id)
    current = _user_now(session, user)
    _require_role(current, roles, what)
    return ret, current


def _require_current(ret: Return, version: str) -> None:
    if version != ret.version:
        raise Conflict("that version is not the return's current version; reload the return")


def _require_draft(ret: Return, what: str) -> None:
    if ret.state != ReturnState.DRAFT.value:
        raise Conflict(f"this return is {ret.state}; only a draft can be {what}")


# What the step a return in each state is waiting for is called, and the way on when it is refused because
# of a withdrawn document or an older computation.
_NEXT_STEP = {
    ReturnState.DRAFT: ("sent for review", "redraft it"),
    ReturnState.IN_REVIEW: ("approved", "reopen it, redraft it and send it for review again"),
    ReturnState.APPROVED: ("exported", "reopen it, redraft it and have it approved again"),
    ReturnState.EXPORTED: ("exported again", "reopen it, redraft it and have it approved again"),
}


def _require_no_withdrawn_document(session: Session, ret: Return) -> None:
    """Refuse the return's next step while its current version rests on a withdrawn document (module
    docstring). Called with the return and the user's row locked, before anything is written. Every such
    refusal is raised here; app.api records it if the step was an approval or an export (ISS-0042)."""
    withdrawals.lock_documents(session, ret)
    gone = [w.document_id for w in withdrawals.check_return(session, ret).withdrawn]
    if gone:
        step, way_on = _NEXT_STEP[ReturnState(ret.state)]
        used = "a document that has" if len(gone) == 1 else "documents that have"
        raise Conflict(
            f"this return cannot be {step}: it used {used} since been withdrawn ({', '.join(gone)}); {way_on}"
        )


def _require_no_redraft_due(session: Session, ret: Return) -> None:
    """Refuse the return's next step because of a withdrawn document, else because an older computation made
    its current version (module docstring). Called where :func:`_require_no_withdrawn_document` says. The
    return's lock is enough for the second question: whoever records what made a version holds it."""
    _require_no_withdrawn_document(session, ret)
    if not computations.return_is_older(session, ret):
        return
    step, way_on = _NEXT_STEP[ReturnState(ret.state)]
    refusal = f"this return cannot be {step}: it was made by an older computation; {way_on}"
    by_hand = service.hand_set_fields(session, ret)
    if by_hand:
        refusal += (
            ". A redraft is refused while there are figures set by hand, so clear these before it: "
            + ", ".join(by_hand)
        )
    raise Conflict(refusal)


def edit(session: Session, user: User, return_id: str, version: str, edits: list[FigureEdit]) -> Return:
    """Set ``edits`` by hand on the draft at ``version``; the return at its new version."""
    ret, _ = _locked_return(session, user, return_id, "edit returns")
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
        if e.clear:
            try:
                figures[e.field] = figures[e.field].cleared()
            except NotHandSet as exc:
                raise InvalidEdit(str(exc)) from exc
        elif e.amount is not None and e.note is not None:  # always, by FigureEdit's validator
            figures[e.field] = figures[e.field].set_by_hand(
                e.amount, PreparerEntry(user_id=user.id, note=mask_text(e.note))
            )
        else:
            raise InvalidEdit("setting a figure needs an amount and a note")
    edited = ReturnContent.model_validate(
        {**content.model_dump(), "figures": [figures[f.field] for f in content.figures]}
    )
    # Unknown while any figure is: what is missing stays listed until no figure needs it. Once every
    # unknown figure was entered by hand that list is empty, so a clear that makes a figure unknown
    # again restores what the computation said is missing (unknown means unknown, never unexplained).
    still_unknown = edited.unknown
    lacked = service.missing_of(session, current)
    missing: tuple[str, ...] = ()
    if still_unknown:
        missing = lacked or service.drafted_missing(
            session, ret, [f.field for f in edited.figures if f.status is FigureStatus.UNKNOWN]
        )
        if not missing:  # a computation never leaves a figure unknown without saying what it lacks
            raise LookupError(f"return {ret.id}: an unknown figure but no record of what is missing")
    by_figure = withdrawals.recorded_by_figure(session, ret)
    new, created = service.store_version(
        session,
        ret,
        edited,
        outcome=Outcome.UNKNOWN if still_unknown else Outcome.OK,
        missing=missing,
        created_by=user.id,
        task_id=None,
        documents=withdrawals.after_edit(
            session, ret, edited.figures, by_figure, lacked=lacked, lacks=missing
        ),
        documents_by_figure=by_figure,
        revisions=computations.revisions_of(session, ret),
    )
    data: dict[str, Any] = {
        "from_version": version,
        "version": new,
        "fields": sorted(named),
        "new_version": created,
    }
    cleared = sorted(e.field for e in edits if e.clear)
    if cleared:
        data["cleared"] = cleared  # which of ``fields`` went back to the computation (ISS-0031)
    audit.append(
        session,
        tenant_id=ret.tenant_id,
        actor=user.id,
        action="return.edited",
        subject=ret.id,
        data=data,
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
    ret, _ = _locked_return(session, user, return_id, "run dry runs")
    _require_current(ret, version)
    current, _ = service.current_content(session, ret)
    export = build_export(ret.id, current)
    report = dry_run_report(export, before=last_exported(session, ret))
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


def last_exported(session: Session, ret: Return) -> ReturnExport | None:
    """The export of the version last exported (the dry run report's ``before``), rebuilt from that
    stored, immutable version; None before the first export."""
    last = service.last_export(session, ret)
    if last is None:
        return None
    row = service.version_row(session, ret.tenant_id, ret.id, last.version)
    if row is None:  # versions are append-only and an export names a stored one; never absent
        raise LookupError(f"return {ret.id} has no row for its exported version")
    return build_export(ret.id, row)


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
    ret, _ = _locked_return(session, user, return_id, "request review")
    _require_draft(ret, "sent for review")
    _require_current(ret, version)
    _require_no_redraft_due(session, ret)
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


def _user_now(session: Session, user: User) -> User:
    """``identity.user_now``: the role that counts is the one held now."""
    current = identity.user_now(session, user)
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


def four_eyes_refusal(session: Session, ret: Return, approver_id: str) -> str | None:
    """Why the user ``approver_id`` is barred from approving ``ret`` as one of its preparers, or None.

    Decided on user ids and memberships, never on tokens: a second token is the same user id, a
    promotion does not remove anyone from ``prepared_by``, and a membership is compared across
    everything each person holds or ever held, so moving a number to a new account does not help.

    An export asks it again of whoever approved (ISS-0151): a membership may have come to belong to both
    since, or an earlier version took two spellings of it for two memberships."""
    prepared = preparers(session, ret)
    if approver_id in prepared:
        return "you prepared this return, so you cannot approve it (four-eyes rule)"
    held = identity.memberships_held(session, ret.tenant_id, [approver_id])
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
    what = "approve returns; a partner or manager signs"
    ret, approver = _locked_return(session, user, return_id, what, SIGNING_ROLES)
    body, number = approver.membership_body, approver.membership_number
    if body is None or number is None or identity.membership_key(body, number) is None:
        raise Forbidden("an approver needs a membership body and number on record")
    refusal = four_eyes_refusal(session, ret, approver.id)
    if refusal is not None:
        raise Forbidden(refusal)
    if ret.state != ReturnState.IN_REVIEW.value:
        raise Conflict(f"this return is {ret.state}; only a return in review can be approved")
    _require_current(ret, version)
    _require_no_redraft_due(session, ret)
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
    ret, _ = _locked_return(session, user, return_id, "reopen returns")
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


# -- execute = export only (ISS-0029) -------------------------------------------------------------

ExportFormat = Literal["json", "csv"]
_FILENAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def export_filename(ret: Return, version: str, fmt: ExportFormat) -> str:
    """A download name made only of the form, period and version (no client name or identifier)."""
    stem = f"{ret.form}_{ret.period_start.isoformat()}_{ret.period_end.isoformat()}_{short_version(version)}"
    return f"{_FILENAME_UNSAFE.sub('-', stem)}.{fmt}"


def export(
    session: Session,
    user: User,
    return_id: str,
    version: str,
    dry_run_id: str,
    fmt: ExportFormat,
) -> ReturnExportRecord:
    """Export ``version`` of the approved return as ``fmt`` (checks in the module docstring's
    order). Never a submission: this writes a file for a human to upload and calls nothing."""
    ret, exporter = _locked_return(session, user, return_id, "export returns")
    if ret.state not in (ReturnState.APPROVED.value, ReturnState.EXPORTED.value):
        raise Conflict(f"this return is {ret.state}; only an approved return can be exported")
    _require_current(ret, version)
    approval = service.valid_approval(session, ret, version)
    if approval is None:
        raise Conflict("export needs a valid approval of exactly this version; it has none")
    # Read without a lock on the approver. A change of their role can wait for a client, and a draft that holds the
    # client waits for this return: if the export waited for the change, the three would wait in a circle.
    if four_eyes_refusal(session, ret, approval.approved_by) is not None:
        raise Conflict(
            f"this return cannot be {_NEXT_STEP[ReturnState(ret.state)][0]}: whoever approved it shares a membership"
            " number, held now or earlier, with one of its preparers, and so counts as the same person (four-eyes"
            " rule); reopen it, send it for review again and have another partner or manager approve it"
        )
    _require_no_redraft_due(session, ret)
    run = find_dry_run(session, ret, dry_run_id)
    if run is None or run.version != version:
        raise Conflict("export needs a dry run of exactly this version of this return")
    current, _ = service.current_content(session, ret)
    built = build_export(ret.id, current)
    if built.document["version"] != version or built.sha256 != run.export_sha256:
        # The stored version is immutable, so this means the export builder changed since the dry
        # run (an upgrade): the human must see the new bytes in a fresh dry run first.
        raise Conflict("the export no longer matches the dry run of this version; run a new dry run")
    data = built.json_bytes() if fmt == "json" else built.csv_bytes()
    row = ReturnExportRecord(
        return_id=ret.id,
        tenant_id=ret.tenant_id,
        version=version,
        dry_run_id=run.id,
        approval_id=approval.id,
        format=fmt,
        sha256=hashlib.sha256(data).hexdigest(),
        filename=export_filename(ret, version, fmt),
        content=data,
        exported_by=exporter.id,
    )
    session.add(row)
    session.flush()
    withdrawals.record_export(session, ret, row)
    computations.record_export(session, ret, row)
    ret.state = ReturnState.EXPORTED.value
    session.flush()
    audit.append(
        session,
        tenant_id=ret.tenant_id,
        actor=exporter.id,
        action="return.exported",
        subject=ret.id,
        data={
            "export_id": row.id,
            "version": row.version,
            "approval_id": row.approval_id,
            "dry_run_id": row.dry_run_id,
            "format": row.format,
            "sha256": row.sha256,
            "export_sha256": run.export_sha256,
            "salt": secrets.token_hex(16),  # shown nowhere, as this event's hash is shown (app.audit)
        },
    )
    return row
