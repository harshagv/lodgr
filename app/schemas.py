"""Pydantic schemas for agent results and the HTTP API."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.identity import MembershipBody, MembershipNumber, PersonName, Role
from app.returns.content import Note, ReturnContent
from app.task_types import DocType, Id, ReturnDraftRequested


class Outcome(StrEnum):
    OK = "ok"
    NOT_IMPLEMENTED = "not_implemented"
    REFUSED = "refused"  # e.g. unverified connector or rule in production
    UNKNOWN = "unknown"  # inputs missing or unreadable; `missing` says which


# When what is in a document is dated: the first and the last day of each month that it has something of, as ISO dates.
Dates = tuple[tuple[str, str], ...]

LONGEST_SUMMARY = 4000  # characters of a result's summary; one with more fails its task


class EmittedTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_type: str
    payload: dict[str, Any]


class AgentResult(BaseModel):
    """What every agent returns: structured data plus a summary a human can read. An invalid one fails its task, whose
    error says where it is wrong and does not quote it."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    outcome: Outcome
    summary: str = Field(min_length=1, max_length=LONGEST_SUMMARY)
    data: dict[str, Any] = Field(default_factory=dict)
    missing: list[str] = Field(default_factory=list)
    emits: list[EmittedTask] = Field(default_factory=list)
    # The documents a figure rests on though the result has no line of them to name (ISS-0062). None:
    # the agent does not say, so every document it read counts. Never part of the stored result: it is
    # recorded beside it (app.withdrawals).
    documents_used: tuple[str, ...] | None = Field(default=None, exclude=True)
    # Of a return draft: which of them are behind each figure, known or unknown (ISS-0065). None: the agent does not
    # say. Never part of the stored result either.
    documents_by_figure: dict[str, tuple[str, ...]] | None = Field(default=None, exclude=True)
    # Of a return draft: what it notes (ISS-0106). None: the agent does not say. Never part of the stored result either.
    notes: tuple[Note, ...] | None = Field(default=None, exclude=True)
    # Of a return draft: the files of the client that it was told of (ISS-0143). None: the agent does not say. Never
    # part of the stored result either.
    documents_told: tuple[str, ...] | None = Field(default=None, exclude=True)
    # Of a return draft: what it was made from, and what it left out (ISS-0126). None: the agent does not say. Never part of
    # the stored result either.
    made_from: dict[str, Any] | None = Field(default=None, exclude=True)
    # Of Intake: when what is in the document is dated (ISS-0143). None: that cannot be told. Never part of the stored
    # result either.
    document_dates: Dates | None = Field(default=None, exclude=True)


# -- Proposed writes (ISS-0041) --------------------------------------------------------------------
# Agents only read. A write an agent's work calls for is a typed proposal read from its result; the
# orchestrator checks each against the task (its firm, client and the object it names) and applies
# it in the transaction that completes the task (app.orchestrator.apply_writes). Each task type
# names the kinds its result may propose (``TaskSpec.writes`` in app/task_types.py).


class ProposedWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: str


class ClassifyDocument(ProposedWrite):
    """Set ``doc_type`` on document ``document_id`` of client ``client_id`` (Intake, ISS-0009), and record the ``dates``
    of what is in it (ISS-0143)."""

    kind: Literal["document.classify"] = "document.classify"
    client_id: Id
    document_id: Id
    doc_type: DocType
    dates: Dates | None = None  # None: that cannot be told


class DraftReturn(ProposedWrite):
    """Record ``content`` as the current version of the return ``request`` names (Returns Prep,
    ISS-0024; recorded by app.returns.service.record_draft)."""

    kind: Literal["return.draft"] = "return.draft"
    request: ReturnDraftRequested
    content: ReturnContent
    outcome: Outcome
    missing: tuple[str, ...]
    summary: str
    documents: tuple[str, ...] = ()  # what it rests on (app.withdrawals); not part of ``content``
    documents_by_figure: dict[str, tuple[str, ...]] | None = None  # the same for each figure; None: not said
    notes: tuple[Note, ...] | None = None  # recorded beside ``content``; None: not said
    documents_told: tuple[str, ...] | None = None  # the client's files it was told of; None: not said
    made_from: dict[str, Any] | None = (
        None  # recorded beside ``content`` (app.returns.made_from); None: not said
    )


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_type: Annotated[str, StringConstraints(max_length=64)]  # the answer names one that is unknown
    payload: dict[str, Any]


class WithdrawnDocument(BaseModel):
    document_id: str
    withdrawn_at: str  # ISO 8601 UTC


class ResultSources(BaseModel):
    """What every task, return and export record says of what it rests on (app.withdrawals).

    ``withdrawn_documents``: those it used that were withdrawn since, in upload order.
    ``sources_recorded`` is false for a result from before Lodgr recorded what a result uses: only the
    documents it names were checked, so one it used without naming it may be missing from the list.
    ``older_computation``: its figures were computed before the last correction of that computation, or
    before Lodgr recorded which one made them (app.computations)."""

    withdrawn_documents: list[WithdrawnDocument]
    sources_recorded: bool
    older_computation: bool


class TaskView(ResultSources):
    id: str
    tenant_id: str
    task_type: str
    agent: str
    status: str
    outcome: str | None
    summary: str | None
    result: dict[str, Any] | None
    error: str | None
    attempts: int
    parent_id: str | None
    created_at: datetime
    updated_at: datetime


# -- Client profile -------------------------------------------------------------------------------
# Rule ``applies_if`` compares profile facts by plain equality, so a fact must keep the JSON type it
# was sent with: the string "true" is not the boolean true and would silently drop a deadline.
# Strict types reject coercion; nested objects are refused except in ``lodged``. The PUT route also
# refuses a fact whose type differs from what the client's pack compares it with (ISS-0022).

LODGED_KEY = "lodged"

ProfileKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]
FactStr = Annotated[str, StringConstraints(strict=True, max_length=200)]
Fact = FactStr | StrictInt | StrictBool | None


class LodgedItem(BaseModel):
    """An obligation already lodged: the rule id and its ``"<first day>/<last day>"`` period."""

    model_config = ConfigDict(extra="forbid", strict=True)

    rule_id: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    # [0-9], as \d takes the digits of every script, and the error of such a date would repeat it.
    period: Annotated[
        str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}/[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    ]

    @field_validator("period")
    @classmethod
    def _period_dates(cls, period: str) -> str:
        first, last = (date.fromisoformat(part) for part in period.split("/"))
        if first > last:
            raise ValueError("period must be '<first day>/<last day>' with first <= last")
        return period


# ``fail_fast``: a list stops at its first wrong item. Each has up to nine errors, some for every kind of value that a
# fact can be, so 100 lists of 1,000 made 600,000 (ISS-0117, app/storable.py).
ProfileValue = (
    Fact
    | Annotated[list[Fact], Field(max_length=1000, fail_fast=True)]
    | Annotated[list[LodgedItem], Field(max_length=1000, fail_fast=True)]
)


class ClientProfileUpdate(BaseModel):
    """Body of ``PUT /api/clients/{client_id}/profile``; replaces the whole profile."""

    model_config = ConfigDict(extra="forbid")

    profile: Annotated[dict[ProfileKey, ProfileValue], Field(max_length=100)]

    @field_validator("profile")
    @classmethod
    def _objects_only_in_lodged(cls, profile: dict[str, Any]) -> dict[str, Any]:
        for key, value in profile.items():
            items = value if isinstance(value, list) else None
            if key == LODGED_KEY:
                if items is None or not all(isinstance(item, LodgedItem) for item in items):
                    raise ValueError(f"profile.{LODGED_KEY} must be a list of {{rule_id, period}} objects")
            elif items is not None and any(isinstance(item, LodgedItem) for item in items):
                raise ValueError(f"profile.{key}: facts are JSON scalars or lists of them, not objects")
        return profile

    def facts(self) -> dict[str, Any]:
        """The profile as plain JSON, with every value's type exactly as sent."""
        dumped: dict[str, Any] = self.model_dump(mode="json")["profile"]
        return dumped


class ClientProfileView(BaseModel):
    client_id: str
    profile: dict[str, Any]


# -- Documents (tests/m2_support.py items 1-2; withdrawing: ISS-0062) -------------------------------

# Why someone withdraws a document or reopens a return.
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class WithdrawalView(BaseModel):
    """When a document was withdrawn, by whom and why; a client user sees only when."""

    withdrawn_at: str  # ISO 8601 UTC
    withdrawn_by: str | None
    reason: str | None


class DocumentView(BaseModel):
    """A stored document's metadata; ``doc_type`` is null until Intake has classified it, and
    ``withdrawn`` unless a partner or manager withdrew it."""

    document_id: str
    client_id: str
    filename: str
    content_type: str
    size: int
    sha256: str
    doc_type: str | None
    withdrawn: WithdrawalView | None


class WithdrawalRequest(BaseModel):
    """Body of ``POST /api/clients/{client_id}/documents/{document_id}/withdraw``."""

    model_config = ConfigDict(extra="forbid", strict=True)

    reason: Reason


class DocumentUploaded(BaseModel):
    """Response of ``POST /api/clients/{client_id}/documents``."""

    document_id: str
    client_id: str
    filename: str
    content_type: str
    size: int
    sha256: str
    task_id: str


# -- Users and API tokens (tests/m3_support.py items 1-2) ------------------------------------------

Label = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
ClientId = Annotated[str, StringConstraints(min_length=1, max_length=64)]


class UserCreate(BaseModel):
    """Body of ``POST /api/users`` (rules: app.identity.check_membership and check_client)."""

    model_config = ConfigDict(extra="forbid")

    name: PersonName
    role: Role
    membership_body: MembershipBody | None = None
    membership_number: MembershipNumber | None = None
    client_id: ClientId | None = None


class UserUpdate(BaseModel):
    """Body of ``PATCH /api/users/{user_id}``; membership details not given are kept, and so is a
    client user's ``client_id`` while they stay a client user (app.identity.change_role)."""

    model_config = ConfigDict(extra="forbid")

    role: Role
    membership_body: MembershipBody | None = None
    membership_number: MembershipNumber | None = None
    client_id: ClientId | None = None


class UserView(BaseModel):
    user_id: str
    tenant_id: str
    name: str
    role: str
    membership_body: str | None
    membership_number: str | None
    client_id: str | None


class UserSummary(BaseModel):
    """A user as ``GET /api/users`` lists them for staff who are not partner or manager. The other fields
    of ``UserView`` are left out, not null: null there means that the user has none."""

    user_id: str
    name: str
    role: str


class TokenCreate(BaseModel):
    """Body of ``POST /api/users/{user_id}/tokens``."""

    model_config = ConfigDict(extra="forbid")

    label: Label | None = None


class TokenIssued(BaseModel):
    """The only response that ever carries a token's secret (kept out of the repr)."""

    token_id: str
    user_id: str
    token: str = Field(repr=False)
    created_at: datetime


class TokenView(BaseModel):
    """A token as listed: never its secret or its hash."""

    token_id: str
    user_id: str
    label: str | None
    created_at: datetime
    revoked_at: datetime | None


# -- Returns (tests/m3_support.py item 6) ---------------------------------------------------------


class ReturnSummary(ResultSources):
    """A return as listed by ``GET /api/returns``."""

    return_id: str
    client_id: str
    form: str
    period: str  # "<start>/<end>"
    state: str
    version: str


class ReturnView(ReturnSummary):
    """``GET /api/returns/{return_id}``. ``content`` is exactly what ``version`` hashes. ``notes`` is what the last
    draft noted (app.returns.content.Note), ``later_documents`` are the files of the client that came after it
    (app.returns.later_documents), and ``made_from`` is what it was made from and what it left out
    (app.returns.made_from); null when it was made before Lodgr kept that."""

    jurisdiction: str
    outcome: str
    missing: list[str]
    notes: list[dict[str, Any]] | None
    later_documents: list[dict[str, Any]] | None
    made_from: dict[str, Any] | None
    content: dict[str, Any]
    prepared_by: list[str]
    dry_runs: list[dict[str, Any]]
    approvals: list[dict[str, Any]]
    exports: list[dict[str, Any]]


# -- the return workflow (tests/m3_support.py item 7; app.returns.workflow) ------------------------

Version = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
# A money string with exactly two decimals (no floats, no rounding); bounded so no huge number parses.
EditedAmount = Annotated[str, StringConstraints(pattern=r"^-?\d+\.\d{2}$", max_length=24)]


class FigureEdit(BaseModel):
    """One figure a user sets by hand (``amount`` and ``note``: the note is required, it becomes
    the figure's lineage), or clears (``clear: true`` and no amount; ISS-0031). A clear's note is
    optional and kept nowhere: a cleared figure has no user lineage and the audit never holds a
    note."""

    model_config = ConfigDict(extra="forbid", strict=True)

    field: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    amount: EditedAmount | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)] | None = None
    clear: Literal[True] | None = None

    @model_validator(mode="after")
    def _set_or_clear(self) -> FigureEdit:
        if self.clear:
            if self.amount is not None:
                raise ValueError("a figure is either set (amount and note) or cleared, not both")
        elif self.amount is None or self.note is None:
            raise ValueError("setting a figure needs an amount and a note")
        return self


class ReturnEdit(BaseModel):
    """``PATCH /api/returns/{return_id}``: edits to the draft at ``version``."""

    model_config = ConfigDict(extra="forbid", strict=True)

    version: Version
    figures: Annotated[list[FigureEdit], Field(min_length=1, max_length=100)]


class DryRunCreate(BaseModel):
    """``POST /api/returns/{return_id}/dry-run``."""

    model_config = ConfigDict(extra="forbid", strict=True)

    version: Version


class ReviewRequest(BaseModel):
    """``POST /api/returns/{return_id}/request-review``: the version and its dry run."""

    model_config = ConfigDict(extra="forbid", strict=True)

    version: Version
    dry_run_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]


class ApprovalCreate(BaseModel):
    """``POST /api/returns/{return_id}/approve``: the version approved and every flagged field."""

    model_config = ConfigDict(extra="forbid", strict=True)

    version: Version
    acknowledged_flags: Annotated[
        list[Annotated[str, StringConstraints(min_length=1, max_length=64)]], Field(max_length=200)
    ]


class ReopenRequest(BaseModel):
    """``POST /api/returns/{return_id}/reopen``: why the return goes back to draft."""

    model_config = ConfigDict(extra="forbid", strict=True)

    reason: Reason


class ExportCreate(BaseModel):
    """``POST /api/returns/{return_id}/exports``: execute = export only. The version, the dry run of
    exactly that version (required: no export without the dry run the human saw) and the format."""

    model_config = ConfigDict(extra="forbid", strict=True)

    version: Version
    dry_run_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    format: Literal["json", "csv"]


class ExportView(ResultSources):
    """An export record (tests/m3_support.py item 7). Never a submission to any portal."""

    export_id: str
    return_id: str
    version: str
    approval_id: str
    dry_run_id: str
    format: str
    sha256: str
    filename: str
    exported_by: str
    exported_at: str  # ISO 8601 UTC
    audit_hash: str | None  # of its event in the audit log (app.audit); null if that is gone or unreadable


class ApprovedBy(BaseModel):
    user_id: str
    name: str
    role: str
    membership_body: str
    membership_number: str


class ApprovalView(BaseModel):
    """An approval record (tests/m3_support.py item 7)."""

    approval_id: str
    return_id: str
    version: str
    approved_by: ApprovedBy
    approved_at: str  # ISO 8601 UTC
    acknowledged_flags: list[str]
    status: str  # valid | invalidated


class DryRunView(BaseModel):
    """A dry run: the exact export the version would produce, and the before/after report."""

    dry_run_id: str
    return_id: str
    version: str
    export: dict[str, Any]
    export_sha256: str
    report: dict[str, Any]
