"""Agent contract. An agent has one job, declares its access, and talks only through the queue."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar

from app.config import Settings
from app.schemas import AgentResult, Outcome
from app.task_types import Payload
from app.tenant_data import TenantReader


class Access(StrEnum):
    NONE = "none"
    MAILBOX_OR_UPLOAD = "mailbox or upload link"
    READ_ONLY_ACCOUNTING = "read-only accounting-software token"
    READ_ONLY_BOOKS_AND_RULES = "read-only books + rule packs"
    UPLOADED_NOTICE = "uploaded notice"
    READ_ONLY_BOOKS = "read-only books"
    FIRM_DATA = "firm's own data"


@dataclass(frozen=True)
class AgentInfo:
    """``job`` is what an agent is for, built or not. ``today`` is what it does of that now, and None if it is not built.
    ``GET /api/agents`` gives both, the site shows them, and unit/test_site_data.py compares ``today`` with the code."""

    name: str
    title: str
    job: str
    access: Access
    pricing: str
    consumes: tuple[str, ...]
    emits: tuple[str, ...] = ()
    today: str | None = None


@dataclass(frozen=True)
class AgentContext:
    tenant_id: str
    task_id: str
    settings: Settings
    data: TenantReader  # read-only, bound to ``tenant_id``; agents read firm rows only through it


class Agent(ABC):
    info: ClassVar[AgentInfo]

    @abstractmethod
    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        """Do the agent's one job for one task. Must not touch another agent's internals."""


class NotImplementedAgent(Agent):
    """M0 behaviour: accept the task, prepare nothing, say so."""

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(
            outcome=Outcome.NOT_IMPLEMENTED,
            summary=f"{self.info.title} is not implemented yet. Nothing was prepared.",
        )
