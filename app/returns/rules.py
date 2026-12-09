"""Which version of a computation rule governs a return figure (packs/README.md "Computation rules").

The version in effect on the period's last day governs, through ``RulePack.active``. A period no
version covers makes the figure unknown with ``missing: ["rule.<id>"]``, never guessed from another
version. In production an unverified version is refused: ``UnverifiedRule`` propagates, and the
draft is refused rather than computed from a rule no practitioner has signed off.

This module only finds versions. Which source lines a rule maps to is the version's ``computes:``
block (pack data), which each form's computation reads and converts, never here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.returns.content import RuleRef
from app.rules_engine import Rule, RuleNotFound, RulePack


def missing_rule(rule_id: str) -> str:
    """The ``missing`` entry for a rule with no version in effect."""
    return f"rule.{rule_id}"


@dataclass(frozen=True)
class RuleLookup:
    """The version of ``rule_id`` in effect for a period, or ``rule=None`` when there is none."""

    rule_id: str
    rule: Rule | None

    @property
    def ref(self) -> RuleRef | None:
        """What a figure cites: ``{id, effective_from}`` of the version used."""
        if self.rule is None:
            return None
        return RuleRef(id=self.rule.id, effective_from=self.rule.effective_from)

    @property
    def missing(self) -> str | None:
        return missing_rule(self.rule_id) if self.rule is None else None


def lookup_rule(pack: RulePack, rule_id: str, period_end: date, *, production: bool) -> RuleLookup:
    """The version of ``rule_id`` in effect on ``period_end`` (the period's last day).

    Raises ``UnverifiedRule`` in production when that version is not verified.
    """
    try:
        return RuleLookup(rule_id, pack.active(rule_id, period_end, production=production))
    except RuleNotFound:
        return RuleLookup(rule_id, None)
