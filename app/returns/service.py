"""The returns service: the only code that writes returns (tests/m3_support.py items 4-6).

Agents only read (``TenantReader``). The Returns Prep agent hands back a draft's content; the
orchestrator records it here, in the transaction that completes the task, as Intake's
classification is recorded (ISS-0009). User actions on a return (edit, dry run, review, approval,
export: ISS-0027..ISS-0029) go through this module from the API in the same way.

Lifecycle. One return per (client, form, period), in state ``draft`` -> ``in_review`` ->
``approved`` -> ``exported``. A draft request:

- needs a named preparer: the authenticated user who queued the task (``TaskRequester``, set from
  the bearer token by the API, never from a payload). Without one (the M0 header path), or when
  that user may no longer prepare, the task is refused and nothing is written;
- creates the return the first time; while it is a ``draft``, records a new version when the
  content changed and adds the requester to ``prepared_by``; in any other state it is refused and
  nothing changes.

Versions are immutable rows (``ReturnVersion``; triggers reject UPDATE and DELETE) holding the
canonical JSON text whose SHA-256 is the version, so an approval can name exactly what it approved.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.db import is_postgres
from app.identity import PREPARING_ROLES
from app.models import Client, Return, ReturnPreparer, ReturnVersion, Task, TaskRequester, User
from app.returns.content import ReturnContent, canonical_json, period_text, version_of
from app.schemas import AgentResult, Outcome, ReturnSummary, ReturnView
from app.task_types import ReturnDraftRequested

DRAFT_TASK = "return.draft_requested"


class ReturnState(StrEnum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"  # immutable from here on (ISS-0027)
    APPROVED = "approved"  # ISS-0028
    EXPORTED = "exported"  # ISS-0029


REDRAFTABLE = frozenset({ReturnState.DRAFT})


class DraftContractError(ValueError):
    """The agent's draft does not fit the task that asked for it."""


@dataclass(frozen=True)
class PendingDraft:
    """A validated draft, ready to be recorded for ``task``."""

    task_id: str
    tenant_id: str
    request: ReturnDraftRequested
    content: ReturnContent
    outcome: Outcome
    missing: tuple[str, ...]
    summary: str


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
    return session.scalar(
        select(Return).where(
            Return.tenant_id == tenant_id,
            Return.client_id == request.client_id,
            Return.form == request.form,
            Return.period_start == request.period_start,
            Return.period_end == request.period_end,
        )
    )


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
    return user


def _refused(reason: str) -> AgentResult:
    return AgentResult(outcome=Outcome.REFUSED, summary=reason)


def precheck(session: Session, task: Task) -> AgentResult | None:
    """The refusal for a draft request that cannot be recorded, before any work is done; None if it
    may go ahead. ``record_draft`` checks again when it writes."""
    request = ReturnDraftRequested.model_validate(task.payload)
    found = _preparer_or_refusal(session, task.tenant_id, task.id, request)
    return _refused(found) if isinstance(found, str) else None


def pending_draft(task: Task, result: AgentResult) -> PendingDraft | None:
    """The draft in the agent's result, validated against the task; None when the agent drafted
    nothing (an unsupported form, a refusal, no such client). Raises DraftContractError."""
    raw = result.data.get("content")
    if raw is None:
        return None
    request = ReturnDraftRequested.model_validate(task.payload)
    try:
        content = ReturnContent.model_validate(raw)
    except ValidationError as exc:
        raise DraftContractError(f"the draft's content is invalid: {exc}") from exc
    asked = (request.client_id, request.jurisdiction.value, request.form)
    if (content.client_id, content.jurisdiction, content.form) != asked or content.period != period_text(
        request.period_start, request.period_end
    ):
        raise DraftContractError("the draft is not for the client, form and period the task names")
    unknown = content.unknown or bool(result.missing)
    if result.outcome not in (Outcome.OK, Outcome.UNKNOWN) or unknown != (result.outcome is Outcome.UNKNOWN):
        raise DraftContractError(f"a draft's outcome is ok, or unknown with missing; got {result.outcome}")
    return PendingDraft(
        task_id=task.id,
        tenant_id=task.tenant_id,
        request=request,
        content=content,
        outcome=result.outcome,
        missing=tuple(result.missing),
        summary=result.summary,
    )


def record_draft(session: Session, draft: PendingDraft) -> AgentResult:
    """Record ``draft`` in the caller's transaction and return the task's result: ``data`` is
    ``{return_id, version, state, created, new_version}``; refused when the checks fail now."""
    tenant_id, request = draft.tenant_id, draft.request
    # Lock the client row (PostgreSQL) so two drafts of one client are recorded one after the other.
    client_query = select(Client.id).where(Client.id == request.client_id, Client.tenant_id == tenant_id)
    if is_postgres(session):
        client_query = client_query.with_for_update()
    if session.scalar(client_query) is None:
        return _refused("This firm has no such client. Nothing was drafted.")
    found = _preparer_or_refusal(session, tenant_id, draft.task_id, request)
    if isinstance(found, str):
        return _refused(found)
    preparer = found
    content = draft.content.as_json()
    text, version = canonical_json(content), version_of(content)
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
            version=version,
        )
        session.add(ret)
        session.flush()
    new_version = _version_row(session, tenant_id, ret.id, version) is None
    if new_version:
        session.add(
            ReturnVersion(
                return_id=ret.id,
                tenant_id=tenant_id,
                version=version,
                content=text,
                outcome=draft.outcome.value,
                missing=list(draft.missing),
                created_by=preparer.id,
                task_id=draft.task_id,
            )
        )
    ret.version = version
    add_preparer(session, ret, preparer.id)
    session.flush()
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
            "task_id": draft.task_id,
        },
    )
    recorded = "a new return" if created else ("a new version" if new_version else "an unchanged version")
    return AgentResult(
        outcome=draft.outcome,
        summary=f"{draft.summary} Recorded as {recorded} ({version[:12]}).",
        data={
            "return_id": ret.id,
            "version": version,
            "state": ret.state,
            "created": created,
            "new_version": new_version,
        },
        missing=list(draft.missing),
    )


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


def _version_row(session: Session, tenant_id: str, return_id: str, version: str) -> ReturnVersion | None:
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
    query = select(Return).where(Return.tenant_id == tenant_id)
    if client_id is not None:
        query = query.where(Return.client_id == client_id)
    return [
        ReturnSummary(
            return_id=r.id,
            client_id=r.client_id,
            form=r.form,
            period=period_text(r.period_start, r.period_end),
            state=r.state,
            version=r.version,
        )
        for r in session.scalars(query.order_by(Return.created_at, Return.id))
    ]


def return_view(session: Session, ret: Return) -> ReturnView:
    current = _version_row(session, ret.tenant_id, ret.id, ret.version)
    if current is None:  # written in the same transaction as the return; never absent
        raise LookupError(f"return {ret.id} has no row for its current version")
    content: dict[str, Any] = json.loads(current.content)
    return ReturnView(
        return_id=ret.id,
        client_id=ret.client_id,
        form=ret.form,
        jurisdiction=ret.jurisdiction,
        period=period_text(ret.period_start, ret.period_end),
        state=ret.state,
        version=ret.version,
        outcome=current.outcome,
        missing=list(current.missing),
        content=content,
        prepared_by=prepared_by(session, ret),
        # Filled by the workflow: dry runs (ISS-0027), approvals (ISS-0028), exports (ISS-0029).
        dry_runs=[],
        approvals=[],
        exports=[],
    )
