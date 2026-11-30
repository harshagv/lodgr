"""Pydantic schemas for agent results and the HTTP API."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Outcome(StrEnum):
    OK = "ok"
    NOT_IMPLEMENTED = "not_implemented"
    REFUSED = "refused"  # e.g. unverified connector or rule in production
    UNKNOWN = "unknown"  # inputs missing or unreadable; `missing` says which


class EmittedTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_type: str
    payload: dict[str, Any]


class AgentResult(BaseModel):
    """What every agent returns: structured data plus a summary a human can read."""

    model_config = ConfigDict(extra="forbid")

    outcome: Outcome
    summary: str = Field(min_length=1, max_length=4000)
    data: dict[str, Any] = Field(default_factory=dict)
    missing: list[str] = Field(default_factory=list)
    emits: list[EmittedTask] = Field(default_factory=list)


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_type: str
    payload: dict[str, Any]


class TaskView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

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
