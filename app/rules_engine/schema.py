"""Schema for the files in a jurisdiction pack (see packs/README.md): rule versions (with, for a
computation rule, an optional ``computes`` block) and holiday calendars."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, ClassVar, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

RuleId = Annotated[str, StringConstraints(pattern=r"^(in|au)\.[a-z0-9_]+(\.[a-z0-9_]+)+$")]
HttpsUrl = Annotated[str, StringConstraints(pattern=r"^https://[^\s]+$")]
Month = Annotated[int, Field(ge=1, le=12)]
DayOfMonth = Annotated[int, Field(ge=1, le=31)]
MonthsAfter = Annotated[int, Field(ge=0)]
Excerpt = Annotated[str, StringConstraints(max_length=400)]
VerifiedBy = Annotated[str, StringConstraints(min_length=3, max_length=200)]
Region = Annotated[str, StringConstraints(min_length=1, max_length=40)]


class DueException(BaseModel):
    """``exceptions`` entry: other months/day for periods ending in ``period_end_month``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    period_end_month: Month
    months_after_period_end: MonthsAfter
    day: DayOfMonth


class Due(BaseModel):
    """The ``due`` block of a rule. Key meanings: packs/README.md, "Due keys"."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    months_after_period_end: MonthsAfter | None = None
    day: DayOfMonth | None = None
    exceptions: tuple[DueException, ...] = ()
    period_months: frozenset[Month] | None = None
    year_end_month: Month | None = None
    weekend_roll: Literal["next_business_day"] | None = None
    fixed_dates: dict[date, date] | None = None
    replaces: RuleId | None = None
    event: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")] | None = None
    days_after_event: Annotated[int, Field(ge=0)] | None = None
    business_days_after_event: Annotated[int, Field(ge=1)] | None = None

    @model_validator(mode="after")
    def _one_way_to_compute(self) -> Self:
        if (self.day is not None) + (self.fixed_dates is not None) + (self.event is not None) > 1:
            raise ValueError("due uses more than one of months_after_period_end/day, fixed_dates, event")
        if (self.months_after_period_end is None) != (self.day is None):
            raise ValueError("months_after_period_end and day must be set together")
        if self.exceptions and self.day is None:
            raise ValueError("exceptions need months_after_period_end and day")
        offsets = (self.days_after_event is not None) + (self.business_days_after_event is not None)
        if offsets != (self.event is not None):
            raise ValueError("event needs exactly one of days_after_event or business_days_after_event")
        return self


# ``computes``: which source lines a computation rule's figure sums, or the rounding step it applies
# (packs/README.md "Computation rules"). One model per ``kind``, every value from a closed set, so a typo in a pack fails
# ``make rules-check`` instead of computing a wrong figure. The sets restate what the readers accept
# (app/returns/sales_register.py; the Xero types cited in packs/au/gst/bas_labels), and unit tests
# check they agree. Plain strings only: app/returns converts each kind to the dataclass it runs.

SalesDocumentType = Literal["Invoice", "Credit Note", "Debit Note"]
SalesSupplyType = Literal["Taxable", "Zero Rated", "Nil Rated", "Exempted", "Non-GST"]
XeroType = Literal["RECEIVE", "SPEND"]
XeroTaxType = Literal["OUTPUT", "INPUT", "EXEMPTOUTPUT", "INPUTTAXED", "BASEXCLUDED", "EXEMPTEXPENSES"]
XeroLineAmountTypes = Literal["Inclusive", "Exclusive", "NoTax"]


def _no_repeats[T](items: tuple[T, ...]) -> tuple[T, ...]:
    if len(set(items)) != len(items):
        raise ValueError("lists the same value more than once")
    return items


type Listed[T] = Annotated[tuple[T, ...], AfterValidator(_no_repeats)]
type NonEmpty[T] = Annotated[tuple[T, ...], Field(min_length=1), AfterValidator(_no_repeats)]


class SalesRegisterRows(BaseModel):
    """GSTR-3B: the sales-register lines dated in the period whose Supply Type is one of
    ``supply_types``, summed per column. ``document_types`` maps each Document Type the row takes to
    its effect; a selected line of any other Document Type makes the row unknown. Only ``add``
    exists so far: subtracting credit notes is ISS-0038's, so a credit note is refused, never added."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    JURISDICTION: ClassVar[str] = "in"

    kind: Literal["sales_register_rows"]
    document_types: Annotated[dict[SalesDocumentType, Literal["add"]], Field(min_length=1)]
    supply_types: NonEmpty[SalesSupplyType]

    @model_validator(mode="after")
    def _no_credit_note_added(self) -> Self:
        if "Credit Note" in self.document_types:
            raise ValueError("a credit note reduces a row, so it is never added (subtracting is ISS-0038's)")
        return self


class EligibleItc(BaseModel):
    """GSTR-3B: the eligible ITC of the period's GSTR-2B ITC match (app.reconcile.gstr2b_itc),
    invoices less credit notes, per tax head."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    JURISDICTION: ClassVar[str] = "in"

    kind: Literal["eligible_itc"]


class XeroLine(BaseModel):
    """A class of Xero bank-transaction lines: the transaction's ``Type`` and the line's ``TaxType``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: XeroType
    tax_type: XeroTaxType


class XeroLabel(BaseModel):
    """BAS: the Xero lines summed into a label (``counts``) and those the rule names and leaves out
    (``leaves_out``); a line in neither is unmapped. ``value``: ``tax_amount`` (the line's TaxAmount)
    or ``sale`` (its value as a sale, GST included or not by the client's choice). ``gst_added``, for
    ``sale`` only: each LineAmountTypes the rule handles and whether TaxAmount is added to LineAmount
    to make the GST-inclusive value; any other is unmapped."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    JURISDICTION: ClassVar[str] = "au"

    kind: Literal["xero_label"]
    counts: NonEmpty[XeroLine]
    leaves_out: Listed[XeroLine] = ()
    value: Literal["tax_amount", "sale"]
    gst_added: dict[XeroLineAmountTypes, StrictBool] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if set(self.counts) & set(self.leaves_out):
            raise ValueError("a line is in both counts and leaves_out")
        if (self.value == "sale") != bool(self.gst_added):
            raise ValueError("gst_added is required for value sale and refused for value tax_amount")
        return self


def _power_of_ten(quantum: Decimal) -> Decimal:
    if quantum.normalize().as_tuple().digits != (1,):
        raise ValueError("quantum must be a power of ten (0.01, 0.1, 1, 10, ...)")
    return quantum


class Round(BaseModel):
    """BAS: each label's exact sum rounded ``direction`` to a multiple of ``quantum``, a power of ten
    no smaller than a cent (app/returns/bas.py ``round_down`` rounds to the quantum's decimal place).
    Only ``down`` exists: towards zero, applied to a sum that is not negative; a negative sum has no
    rounding rule and stays unknown."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    JURISDICTION: ClassVar[str] = "au"

    kind: Literal["round"]
    quantum: Annotated[Decimal, Field(ge=Decimal("0.01"), allow_inf_nan=False), AfterValidator(_power_of_ten)]
    direction: Literal["down"]


Computes = Annotated[SalesRegisterRows | EligibleItc | XeroLabel | Round, Field(discriminator="kind")]


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: RuleId
    jurisdiction: Literal["in", "au"]
    title: str | None = None
    form: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    frequency: Literal["daily", "weekly", "monthly", "quarterly", "half_yearly", "annual", "event", "once"]
    due: dict[str, Any] = Field(default_factory=dict)
    threshold: dict[str, Any] | None = None
    applies_if: dict[str, Any] = Field(default_factory=dict)
    effective_from: date
    effective_to: date | None = None
    source: HttpsUrl
    source_excerpt: Excerpt | None = None
    checked_on: date | None = None
    verified_on: date | None = None
    verified_by: VerifiedBy | None = None
    fixtures: Annotated[str, StringConstraints(pattern=r"^tests/[^\s]+\.ya?ml$")]
    notes: str | None = None
    computes: Computes | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if not self.id.startswith(f"{self.jurisdiction}."):
            raise ValueError(f"rule id {self.id!r} does not start with '{self.jurisdiction}.'")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to is before effective_from")
        if (self.verified_on is None) != (self.verified_by is None):
            raise ValueError("verified_on and verified_by must be set together, by a named human")
        due = self.due_spec
        if self.due and (
            (self.frequency == "event") != (due.event is not None)
            or (self.frequency == "annual") != (due.year_end_month is not None)
        ):
            raise ValueError("due.event is for event rules only and due.year_end_month for annual rules only")
        if self.computes is not None:
            if self.due:
                raise ValueError("computes is for computation rules only, and this rule has a due block")
            if self.jurisdiction != self.computes.JURISDICTION:
                raise ValueError(
                    f"computes kind {self.computes.kind!r} is for the {self.computes.JURISDICTION!r} pack"
                )
        return self

    @property
    def due_spec(self) -> Due:
        """``due`` checked against the documented keys (``due`` itself stays the file's mapping)."""
        return Due.model_validate(self.due)

    def in_effect(self, on: date) -> bool:
        return self.effective_from <= on and (self.effective_to is None or on <= self.effective_to)

    @property
    def verified(self) -> bool:
        return self.verified_on is not None


class Holiday(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    regions: Annotated[tuple[Region, ...], Field(min_length=1)]


class HolidayCalendar(BaseModel):
    """A file under ``packs/<jurisdiction>/calendars/``: the weekdays in ``covers_from``..``covers_to``
    (inclusive) that are not business days for ``business_days_after_event``. The list must be
    complete for that range; a day outside every calendar's range is unknown, never assumed open."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    jurisdiction: Literal["in", "au"]
    title: str | None = None
    covers_from: date
    covers_to: date
    holidays: dict[date, Holiday]
    source: HttpsUrl
    source_excerpt: Excerpt | None = None
    checked_on: date | None = None
    verified_on: date | None = None
    verified_by: VerifiedBy | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.covers_to < self.covers_from:
            raise ValueError("covers_to is before covers_from")
        outside = sorted(d.isoformat() for d in self.holidays if not self.covers(d))
        if outside:
            raise ValueError(f"holidays outside covers_from..covers_to: {outside}")
        if (self.verified_on is None) != (self.verified_by is None):
            raise ValueError("verified_on and verified_by must be set together, by a named human")
        return self

    def covers(self, on: date) -> bool:
        return self.covers_from <= on <= self.covers_to

    @property
    def verified(self) -> bool:
        return self.verified_on is not None
