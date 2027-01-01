"""Load and query a jurisdiction pack. Pure, deterministic, no network, no clock."""

from __future__ import annotations

import hashlib
import itertools
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from functools import cached_property
from pathlib import Path
from typing import Any

import yaml

from app.rules_engine.obligation import (
    Obligation,
    PeriodError,
    applies,
    fact_types,
    period_due_date,
    roll_weekend,
)
from app.rules_engine.schema import HolidayCalendar, Rule

# Files under packs/<jurisdiction>/<CALENDARS_DIR>/ are holiday calendars, every other file a rule.
CALENDARS_DIR = "calendars"


class PackError(ValueError):
    """The pack on disk is malformed; nothing from it may be used. Of a file or a folder with a fault, whatever it is, the
    message begins with the name (ISS-0155, ISS-0173)."""


class RuleNotFound(LookupError):
    pass


class UnverifiedRule(PermissionError):
    """Production refuses rules (and holiday calendars) no named human has verified."""


class HolidayCalendarGap(LookupError):
    """Business days were counted over a day that no holiday calendar in the pack covers."""


@dataclass(frozen=True)
class RulePack:
    jurisdiction: str
    version: str  # sha256 over every pack file's path and bytes
    rules: tuple[Rule, ...]
    calendars: tuple[HolidayCalendar, ...] = ()

    @cached_property
    def fact_types(self) -> dict[str, frozenset[type]]:
        """The types each profile key is compared with by some ``applies_if`` in the pack (any
        rule, any version): a stored value of another type is unknown, never a mismatch."""
        return fact_types(self.rules)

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

    def obligation(
        self,
        rule_id: str,
        *,
        period_start: date | None = None,
        period_end: date | None = None,
        event_date: date | None = None,
        profile: Mapping[str, Any] | None = None,
        production: bool = False,
    ) -> Obligation | None:
        """The obligation ``rule_id`` creates for a period (``period_start``..``period_end``) or,
        for an ``event`` rule, an ``event_date``. The governing version is the one in effect on the
        period's last day or the event date (RuleNotFound if none). ``profile=None`` skips
        ``applies_if``; with a profile, a mismatch returns None and absent, null or mistyped facts
        (a type no applies_if in the pack compares the key with) raise MissingProfileData. None
        also when the rule yields nothing for the period."""
        on = event_date if event_date is not None else period_end
        if on is None or (event_date is not None and (period_start, period_end) != (None, None)):
            raise PeriodError("pass either period_start and period_end, or event_date")
        rule = self.active(rule_id, on, production=production)
        if profile is not None and not applies(rule, profile, self.fact_types):
            return None
        due = rule.due_spec
        verified = rule.verified
        if rule.frequency == "event":
            if event_date is None:
                raise PeriodError(f"{rule_id} is an event rule: pass event_date")
            if due.days_after_event is not None:
                due_date = event_date + timedelta(days=due.days_after_event)
            elif due.business_days_after_event is not None:
                due_date, calendars_verified = self._business_days_after(
                    event_date, due.business_days_after_event, production=production
                )
                verified = verified and calendars_verified
            else:
                raise PeriodError(f"{rule_id} has no event due date")
        else:
            if period_start is None or period_end is None:
                raise PeriodError(f"{rule_id} is a {rule.frequency} rule: pass period_start and period_end")
            found = period_due_date(rule, period_start, period_end)
            if found is None:
                return None
            due_date = found
        if due.weekend_roll is not None:
            due_date = roll_weekend(due_date)
        return Obligation(
            rule_id=rule.id,
            form=rule.form,
            due_date=due_date,
            effective_from=rule.effective_from,
            replaces=due.replaces,
            source=rule.source,
            verified=verified,
        )

    def _business_days_after(self, start: date, count: int, *, production: bool) -> tuple[date, bool]:
        """The ``count``-th business day after ``start``: not a Saturday or Sunday and not a holiday
        in the pack's calendars. Returns the day and whether every calendar used is verified."""
        day, verified = start, True
        while count:
            day += timedelta(days=1)
            if day.weekday() >= 5:
                continue
            cal = next((c for c in self.calendars if c.covers(day)), None)
            if cal is None:
                raise HolidayCalendarGap(
                    f"no holiday calendar in the {self.jurisdiction} pack covers {day.isoformat()}"
                )
            if production and not cal.verified:
                raise UnverifiedRule(f"holiday calendar from {cal.covers_from} is not verified")
            verified = verified and cal.verified
            if day not in cal.holidays:
                count -= 1
        return day, verified


def load_pack(packs_dir: Path, jurisdiction: str) -> RulePack:
    pack_dir = packs_dir / jurisdiction
    try:
        if not pack_dir.is_dir():
            raise PackError(f"pack directory not found: {pack_dir}")
        files = _files(packs_dir, pack_dir)
    except OSError as exc:
        name = Path(exc.filename).relative_to(packs_dir).as_posix()
        raise PackError(f"{name}: {type(exc).__name__}: {exc}") from exc
    digest = hashlib.sha256()
    rules: list[tuple[str, Rule]] = []  # each with the name of its file
    calendars: list[tuple[str, HolidayCalendar]] = []
    for path in files:
        rel = path.relative_to(packs_dir).as_posix()
        model = HolidayCalendar if path.relative_to(pack_dir).parts[0] == CALENDARS_DIR else Rule
        try:
            raw = path.read_bytes()
            item = model.model_validate(_read_yaml(raw))
        except Exception as exc:  # a value that cannot be can end in any error, in YAML or behind it
            raise PackError(f"{rel}: {type(exc).__name__}: {exc}") from exc
        digest.update(rel.encode() + b"\0" + raw + b"\0")
        if item.jurisdiction != jurisdiction:
            raise PackError(f"{rel}: jurisdiction {item.jurisdiction!r} in the {jurisdiction!r} pack")
        if isinstance(item, HolidayCalendar):
            calendars.append((rel, item))
        else:
            rules.append((rel, item))
    _check_overlaps(rules)
    _check_calendar_overlaps(calendars)
    return RulePack(
        jurisdiction=jurisdiction,
        version=digest.hexdigest(),
        rules=tuple(sorted((rule for _, rule in rules), key=lambda r: (r.id, r.effective_from))),
        calendars=tuple(calendar for _, calendar in calendars),
    )


def _files(packs_dir: Path, pack_dir: Path) -> list[Path]:
    """The files of a pack, in the order that its version depends on.

    OSError if a folder cannot be read or a link leads to nothing: there may be rules behind it, and nobody would notice
    that they are missing (ISS-0173). A link to a folder is refused, too: followed, it could lead in a circle, or to rules
    that are here already. Only the folder of the pack itself may be one."""
    files: list[Path] = []
    folders = [pack_dir]
    for folder in folders:  # it grows by the folders in each
        with os.scandir(folder) as found:
            entries = sorted(found, key=lambda entry: entry.name)  # so that it is the same fault each time
        for entry in entries:
            path = folder / entry.name
            if entry.is_symlink():
                if stat.S_ISDIR(entry.stat().st_mode):
                    name = path.relative_to(packs_dir).as_posix()
                    raise PackError(
                        f"{name}: a link to a folder is not followed; put the folder itself in its place"
                    )
            elif entry.is_dir():
                folders.append(path)
            if path.match("*.y*ml"):
                files.append(path)
    return sorted(files)


def _read_yaml(raw: bytes) -> Any:
    """The data of a file, as ``yaml.safe_load`` has it. Where PyYAML comes with libyaml, that parses the file, in about a
    tenth of the time (ISS-0097)."""
    return yaml.load(raw, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))  # noqa: S506 - both are safe


def _check_overlaps(rules: list[tuple[str, Rule]]) -> None:
    by_id: dict[str, list[tuple[str, Rule]]] = {}
    for file, rule in rules:
        by_id.setdefault(rule.id, []).append((file, rule))
    for rule_id, versions in by_id.items():
        versions.sort(key=lambda v: v[1].effective_from)
        for (file, earlier), (other, later) in itertools.pairwise(versions):
            if earlier.effective_to is None or earlier.effective_to >= later.effective_from:
                raise PackError(
                    f"{file} and {other}: {rule_id}: versions effective {earlier.effective_from} and "
                    f"{later.effective_from} overlap"
                )


def _check_calendar_overlaps(calendars: list[tuple[str, HolidayCalendar]]) -> None:
    """Each day has at most one calendar, so a day's holidays never depend on file order."""
    calendars.sort(key=lambda c: c[1].covers_from)
    for (file, earlier), (other, later) in itertools.pairwise(calendars):
        if earlier.covers_to >= later.covers_from:
            raise PackError(
                f"{file} and {other}: holiday calendars from {earlier.covers_from} and {later.covers_from} overlap"
            )
