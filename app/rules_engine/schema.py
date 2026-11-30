"""Schema for the files in a jurisdiction pack (see packs/README.md): rule versions and holiday
calendars."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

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
