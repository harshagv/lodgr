"""The typed task queue's contract: every task type, the agent that consumes it, its payload schema.

Agents communicate only by emitting tasks of these types. Adding a task type means adding it here,
to the consuming agent's ``consumes`` and to the emitting agent's ``emits``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class Jurisdiction(StrEnum):
    IN = "in"
    AU = "au"


Id = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Period(Payload):
    period_start: date
    period_end: date

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.period_end < self.period_start:
            raise ValueError("period_end is before period_start")
        return self


class HealthCheckRequested(Payload):
    """``as_of`` (optional) is the date unfiled GST returns are judged at; without it they are
    unknown. It is passed in, never read from the clock, so a report can be reproduced."""

    jurisdiction: Jurisdiction
    identifiers: list[Identifier] = Field(min_length=1, max_length=1000)
    as_of: date | None = None


class DocumentReceived(Payload):
    """A document to classify. ``document_id`` names the stored document (ISS-0017); uploads always
    set it. It is optional so payloads queued before it existed, or submitted by hand without it,
    still validate; Intake then falls back to the lookup by ``client_id`` and ``sha256``."""

    client_id: Id
    document_id: Id | None = None
    source: Literal["email", "portal", "whatsapp"]
    filename: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    content_type: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


DocType = Literal[
    "invoice",
    "bank_statement",
    "form16",
    "ais",
    "26as",
    "ato_income_statement",
    "receipt",
    "notice",
    "ledger_export",
    "gstr2b",
    "purchase_register",
    "sales_register",
    "unknown",
]
# ``doc_type`` of a file that Intake has not looked at yet, or knows no format for: nobody can tell what is in it.
NOT_RECOGNISED: tuple[DocType | None, ...] = (None, "unknown")


class DocumentClassified(Payload):
    client_id: Id
    document_id: Id
    doc_type: DocType


class ReconcileRequested(_Period):
    client_id: Id
    kind: Literal["bank", "gstr2b_itc", "ais_26as", "ledger_vs_feed"]


class ReturnDraftRequested(_Period):
    client_id: Id
    jurisdiction: Jurisdiction
    form: Annotated[str, StringConstraints(min_length=1, max_length=32)]


class CalendarBuildRequested(Payload):
    client_id: Id
    as_of: date
    horizon_days: int = Field(default=90, ge=1, le=400)


class DigestRequested(Payload):
    as_of: date


class NoticeReceived(Payload):
    client_id: Id
    document_id: Id


class EngagementPrepareRequested(_Period):
    client_id: Id
    engagement: Literal["tax_audit_3cd", "statutory_audit_caro", "smsf_audit", "ledger_scrutiny"]


class PracticeReportRequested(_Period):
    report: Literal["timesheets", "wip", "engagement_letters", "kyc_aml", "fee_invoices", "profitability"]


@dataclass(frozen=True)
class TaskSpec:
    """``writes`` names the kinds of proposed write (app.schemas.ProposedWrite) a result of this
    task type may carry; the orchestrator refuses any other kind and writes nothing (ISS-0041)."""

    task_type: str
    agent: str
    payload: type[Payload]
    writes: tuple[str, ...] = ()


TASK_TYPES: dict[str, TaskSpec] = {
    spec.task_type: spec
    for spec in (
        TaskSpec("health_check.requested", "health_check", HealthCheckRequested),
        TaskSpec("document.received", "intake", DocumentReceived, writes=("document.classify",)),
        TaskSpec("document.classified", "reconcile", DocumentClassified),
        TaskSpec("reconcile.requested", "reconcile", ReconcileRequested),
        TaskSpec("return.draft_requested", "returns_prep", ReturnDraftRequested, writes=("return.draft",)),
        TaskSpec("calendar.build_requested", "watchdog", CalendarBuildRequested),
        TaskSpec("digest.requested", "watchdog", DigestRequested),
        TaskSpec("notice.received", "notice_desk", NoticeReceived),
        TaskSpec("engagement.prepare_requested", "audit_assist", EngagementPrepareRequested),
        TaskSpec("practice.report_requested", "practice_desk", PracticeReportRequested),
    )
}


class UnknownTaskType(KeyError):
    pass


def spec_for(task_type: str) -> TaskSpec:
    try:
        return TASK_TYPES[task_type]
    except KeyError:
        raise UnknownTaskType(task_type) from None
