"""Drafting a return: the seam between the Returns Prep agent and each form's computation.

A form's computation is a pure function ``compute(request) -> FormDraft`` registered in
``COMPUTATIONS`` under ``(jurisdiction, form)``. It reads the client's data only through
``request.data`` (the firm-scoped, read-only ``TenantReader``) and finds rule versions with
``request.rule(rule_id)``; it returns figures (``app.returns.content.Figure``), the rows it does not
prepare, and what is missing. It never writes anything: the orchestrator records the draft
(app.returns.service). A form with no registered computation is not drafted at all, never
half-built.

Registered so far: none. GSTR-3B (in) is ISS-0025 and BAS (au) is ISS-0026.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from app.config import Settings
from app.returns.content import CURRENCY, Figure, ReturnContent, period_text
from app.returns.rules import RuleLookup, lookup_rule
from app.rules_engine import RulePack
from app.schemas import Outcome
from app.tenant_data import ClientFacts, TenantReader


@dataclass(frozen=True)
class DraftRequest:
    """Everything a computation may use: the firm's data (read-only), the client, the period and
    the jurisdiction's rule pack."""

    data: TenantReader
    settings: Settings
    client: ClientFacts
    form: str
    period_start: date
    period_end: date
    pack: RulePack

    def rule(self, rule_id: str) -> RuleLookup:
        """The version of ``rule_id`` that governs this period (its last day); in production an
        unverified version raises ``UnverifiedRule``."""
        return lookup_rule(self.pack, rule_id, self.period_end, production=self.settings.is_production)


@dataclass(frozen=True)
class FormDraft:
    """A computation's output. ``missing`` names every source or rule version the unknown figures
    lack (``document.<doc_type>``, ``rule.<id>``, ``profile.<fact>``, ...)."""

    figures: tuple[Figure, ...]
    not_prepared: tuple[str, ...]
    missing: tuple[str, ...] = ()


Compute = Callable[[DraftRequest], FormDraft]

COMPUTATIONS: dict[tuple[str, str], Compute] = {}


@dataclass(frozen=True)
class Draft:
    content: ReturnContent
    outcome: Outcome  # ok, or unknown whenever a figure is unknown or something is missing
    missing: tuple[str, ...]


class IncompleteDraft(ValueError):
    """A computation returned an unknown figure without saying what is missing."""


def draft(request: DraftRequest, compute: Compute) -> Draft:
    """Run ``compute`` and wrap its figures in the return's content."""
    result = compute(request)
    content = ReturnContent(
        form=request.form,
        jurisdiction=request.client.jurisdiction,
        client_id=request.client.id,
        registration_id=request.client.registration_id,
        period=period_text(request.period_start, request.period_end),
        currency=CURRENCY[request.client.jurisdiction],
        pack_version=request.pack.version,
        figures=result.figures,
        not_prepared=result.not_prepared,
    )
    missing = tuple(dict.fromkeys(result.missing))
    if content.unknown and not missing:
        raise IncompleteDraft(f"{request.form}: an unknown figure must say what is missing")
    outcome = Outcome.UNKNOWN if missing else Outcome.OK
    return Draft(content=content, outcome=outcome, missing=missing)
