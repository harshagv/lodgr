"""Due-date arithmetic for one rule version (packs/README.md, "Semantics pinned by Team 1's
fixtures"). Pure functions of their arguments: no clock, no network, no rule values in code."""

from __future__ import annotations

import calendar
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from app.rules_engine.schema import Due, Rule

# Calendar months in one period, by frequency. Other frequencies have no pinned period yet.
PERIOD_MONTHS = {"monthly": 1, "quarterly": 3, "annual": 12}


@dataclass(frozen=True)
class Obligation:
    rule_id: str
    form: str
    due_date: date
    effective_from: date
    replaces: str | None
    source: str
    verified: bool


class MissingProfileData(LookupError):
    """The client profile lacks facts the rule's ``applies_if`` needs; ``fields`` names them."""

    def __init__(self, rule_id: str, fields: list[str]) -> None:
        super().__init__(f"{rule_id}: profile lacks {', '.join(fields)}")
        self.fields = tuple(fields)


class PeriodError(ValueError):
    """The period or event given does not fit the rule (wrong kind or not a whole period)."""


def applies(rule: Rule, profile: Mapping[str, Any], types: Mapping[str, frozenset[type]]) -> bool:
    """``applies_if`` against a client profile. ``types`` is ``fact_types`` over the whole pack
    (every rule, every version). A key whose value is absent, null or of a type the pack never
    compares that key with is unknown (packs/README.md "applies_if", ISS-0043): any mismatch on a
    known key means the rule does not apply; otherwise unknowns are raised. Matching is exact on
    type, so the number 1 never equals the boolean true."""
    unknown: list[str] = []
    for key, wanted in rule.applies_if.items():
        value = profile.get(key)
        if not known_fact(value, types[key]):
            unknown.append(key)
        elif not any(same_value(value, item) for item in (wanted if isinstance(wanted, list) else [wanted])):
            return False
    if unknown:
        raise MissingProfileData(rule.id, unknown)
    return True


def known_fact(value: Any, types: frozenset[type]) -> bool:
    """A profile value is known when it is not null and of a type ``applies_if`` compares its key
    with (``types``, from ``fact_types``). Types are exact: a boolean is not a number here."""
    return value is not None and type(value) in types


def same_value(value: Any, wanted: Any) -> bool:
    """Equality that is exact on type, unlike Python's (where ``1 == True``)."""
    return type(value) is type(wanted) and bool(value == wanted)


def fact_types(rules: Iterable[Rule]) -> dict[str, frozenset[type]]:
    """For each profile key some rule's ``applies_if`` compares, the types of the values it is
    compared with (for a list, its items: the profile value must equal one of them)."""
    types: dict[str, set[type]] = {}
    for rule in rules:
        for key, wanted in rule.applies_if.items():
            types.setdefault(key, set()).update(map(type, wanted if isinstance(wanted, list) else [wanted]))
    return {key: frozenset(found) for key, found in types.items()}


def mistyped_facts(rules: Iterable[Rule], profile: Mapping[str, Any]) -> dict[str, frozenset[type]]:
    """Profile facts whose type no ``applies_if`` in ``rules`` compares the key with, mapped to the
    types that would be compared. Such a value can never equal the rule's (the string "true" is not
    the boolean true), so ``applies`` treats it as unknown. Null (unknown) values and keys no rule
    compares are never mistyped. Types are exact: a boolean is not a number here."""
    types = fact_types(rules)
    return {
        key: types[key]
        for key, value in profile.items()
        if value is not None and key in types and not known_fact(value, types[key])
    }


def months_after(on: date, months: int) -> tuple[int, int]:
    """(year, month) ``months`` calendar months after the month of ``on``."""
    years, month0 = divmod(on.month - 1 + months, 12)
    return on.year + years, month0 + 1


def period_due_date(rule: Rule, start: date, end: date) -> date | None:
    """Due date of ``rule`` for the period ``start``..``end``; None if it yields no obligation."""
    due = rule.due_spec
    check_period(rule.id, rule.frequency, due, start, end)
    if due.period_months is not None and end.month not in due.period_months:
        return None
    if due.fixed_dates is not None:
        return due.fixed_dates.get(end)
    months, day = due.months_after_period_end, due.day
    if months is None or day is None:
        raise PeriodError(f"{rule.id} has no period due date")
    for exception in due.exceptions:
        if exception.period_end_month == end.month:
            months, day = exception.months_after_period_end, exception.day
    year, month = months_after(end, months)
    if day > calendar.monthrange(year, month)[1]:
        raise PeriodError(f"{rule.id}: day {day} does not exist in {year}-{month:02d} (pack error)")
    return date(year, month, day)


def check_period(rule_id: str, frequency: str, due: Due, start: date, end: date) -> None:
    """The period must be a whole calendar month, calendar quarter, or year ending with
    ``year_end_month``, as the rule's frequency says."""
    span = PERIOD_MONTHS.get(frequency)
    if span is None:
        raise PeriodError(f"{rule_id}: {frequency} periods are not defined")
    year, month = months_after(start, span - 1)
    last_day = date(year, month, calendar.monthrange(year, month)[1])
    aligned = {"monthly": True, "quarterly": end.month % 3 == 0, "annual": end.month == due.year_end_month}
    if start.day != 1 or end != last_day or not aligned[frequency]:
        raise PeriodError(f"{rule_id}: {start}..{end} is not a {frequency} period")


def roll_weekend(on: date) -> date:
    """Saturday or Sunday moves to the following Monday."""
    return on + timedelta(days=7 - on.weekday()) if on.weekday() >= 5 else on
