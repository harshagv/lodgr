"""Schema for one rule file in a jurisdiction pack (see packs/README.md)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

RuleId = Annotated[str, StringConstraints(pattern=r"^(in|au)\.[a-z0-9_]+(\.[a-z0-9_]+)+$")]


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
    source: Annotated[str, StringConstraints(pattern=r"^https://[^\s]+$")]
    source_excerpt: Annotated[str, StringConstraints(max_length=400)] | None = None
    checked_on: date | None = None
    verified_on: date | None = None
    verified_by: Annotated[str, StringConstraints(min_length=3, max_length=200)] | None = None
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
        return self

    def in_effect(self, on: date) -> bool:
        return self.effective_from <= on and (self.effective_to is None or on <= self.effective_to)

    @property
    def verified(self) -> bool:
        return self.verified_on is not None
