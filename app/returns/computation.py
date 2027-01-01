"""What a form's computation receives and returns (the types behind ``drafting.COMPUTATIONS``).

A form's computation is a pure function ``compute(request) -> FormDraft``. It reads the client's
data only through ``request.data`` (the firm-scoped, read-only ``TenantReader``) and finds rule
versions with ``request.rule(rule_id)``; it returns figures (``app.returns.content.Figure``), the
rows it does not prepare, and what is missing. It never writes anything.

These types live apart from ``app.returns.drafting`` so that each form's module can import them
while ``drafting`` imports the form modules to register them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.config import Settings
from app.returns.content import Figure, Note
from app.returns.rules import RuleLookup, lookup_rule
from app.rules_engine import RulePack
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
    lack (``document.<doc_type>``, ``rule.<id>``, ``profile.<fact>``, ...). ``documents`` are the uploads
    the figures rest on, cited in a lineage or not; None (not said) counts every document that was read.
    ``documents_by_figure`` says for every field which uploads its amount was computed with, or are why it is
    unknown. None is not said: then a withdrawn one can flag the return for longer (app.withdrawals.after_edit).
    ``remark`` is what the task's summary says beside the number of figures, with a space before it. ``notes``
    are for whoever signs, whether the figures are known or not; what a figure lacks belongs into ``missing``.
    ``register_findings`` is what the draft's task says of the registers its own tables are made from, as a match does of
    purchase registers: ``{finding, lineage, suggested_fix, ...}`` each. No figure rests on a line only cited there.
    ``unread`` has every upload that it had to read and could not; ``missing`` may name only the first of them. They get a
    red flag with the files that Intake does not know (app.returns.drafting). ``made_from`` is what the return says of the
    uploads it was made from and those left out (app.returns.made_from), ``{}`` for a form that takes no figure from an
    upload; None is not said."""

    figures: tuple[Figure, ...]
    not_prepared: tuple[str, ...]
    missing: tuple[str, ...] = ()
    documents: tuple[str, ...] | None = None
    documents_by_figure: dict[str, tuple[str, ...]] | None = None
    remark: str = ""
    notes: tuple[Note, ...] = ()
    register_findings: tuple[dict[str, Any], ...] = ()
    unread: tuple[str, ...] = ()
    made_from: dict[str, Any] | None = None


Compute = Callable[[DraftRequest], FormDraft]
