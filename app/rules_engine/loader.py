"""Load and query a jurisdiction pack. Pure, deterministic, no network, no clock."""

from __future__ import annotations

import hashlib
import itertools
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml
from pydantic import ValidationError

from app.rules_engine.schema import Rule


class PackError(ValueError):
    """The pack on disk is malformed; nothing from it may be used."""


class RuleNotFound(LookupError):
    pass


class UnverifiedRule(PermissionError):
    """Production refuses rules no named human has verified."""


@dataclass(frozen=True)
class RulePack:
    jurisdiction: str
    version: str  # sha256 over every rule file's path and bytes
    rules: tuple[Rule, ...]

    def active(self, rule_id: str, on: date, *, production: bool) -> Rule:
        """The version of ``rule_id`` in effect on ``on``."""
        for rule in self.rules:
            if rule.id == rule_id and rule.in_effect(on):
                if production and not rule.verified:
                    raise UnverifiedRule(f"{rule_id} (effective {rule.effective_from}) is not verified")
                return rule
        raise RuleNotFound(f"no version of {rule_id} is in effect on {on.isoformat()}")

    def in_effect(self, on: date, *, production: bool) -> list[Rule]:
        """Every rule in effect on ``on``. In production, unverified rules are left out."""
        return [r for r in self.rules if r.in_effect(on) and (r.verified or not production)]


def load_pack(packs_dir: Path, jurisdiction: str) -> RulePack:
    pack_dir = packs_dir / jurisdiction
    if not pack_dir.is_dir():
        raise PackError(f"pack directory not found: {pack_dir}")
    digest = hashlib.sha256()
    rules: list[Rule] = []
    for path in sorted(pack_dir.rglob("*.y*ml")):
        rel = path.relative_to(packs_dir).as_posix()
        raw = path.read_bytes()
        digest.update(rel.encode() + b"\0" + raw + b"\0")
        try:
            data = yaml.safe_load(raw)
            rule = Rule.model_validate(data)
        except (yaml.YAMLError, ValidationError) as exc:
            raise PackError(f"{rel}: {exc}") from exc
        if rule.jurisdiction != jurisdiction:
            raise PackError(f"{rel}: jurisdiction {rule.jurisdiction!r} in the {jurisdiction!r} pack")
        rules.append(rule)
    _check_overlaps(rules)
    rules.sort(key=lambda r: (r.id, r.effective_from))
    return RulePack(jurisdiction=jurisdiction, version=digest.hexdigest(), rules=tuple(rules))


def _check_overlaps(rules: list[Rule]) -> None:
    by_id: dict[str, list[Rule]] = {}
    for rule in rules:
        by_id.setdefault(rule.id, []).append(rule)
    for rule_id, versions in by_id.items():
        versions.sort(key=lambda r: r.effective_from)
        for earlier, later in itertools.pairwise(versions):
            if earlier.effective_to is None or earlier.effective_to >= later.effective_from:
                raise PackError(
                    f"{rule_id}: versions effective {earlier.effective_from} and "
                    f"{later.effective_from} overlap"
                )
