"""User actions on a return: edit, dry run, request review (tests/m3_support.py item 7; ISS-0027).

prepare -> **dry run** -> **review** -> approve (ISS-0028) -> execute = export (ISS-0029).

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

Audit: ``return.edited``, ``return.dry_run``, ``return.review_requested``; the actor is the user id;
the data names versions, fields and hashes, never a note (free text may hold an identifier).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.db import is_postgres
from app.identity import PREPARING_ROLES
from app.masking import mask_text
from app.models import Return, ReturnDryRun, User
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


def _locked_return(session: Session, user: User, return_id: str, what: str) -> Return:
    """The user's firm's return ``return_id``, locked for this transaction, if their role may
    ``what``."""
    if user.role not in PREPARING_ROLES:
        raise Forbidden(f"role {user.role} may not {what}")
    query = select(Return).where(Return.id == return_id, Return.tenant_id == user.tenant_id)
    if is_postgres(session):
        query = query.with_for_update()
    ret = session.scalar(query)
    if ret is None:
        raise NotFound("unknown return")
    return ret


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
