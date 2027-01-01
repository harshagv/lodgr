"""Compliance Watchdog: per-client statutory calendar and the firm's daily digest.

Every due date comes from ``RulePack.obligation``; this module only chooses which periods to ask
the engine about, then applies ``replaces``, the window and the status. Everything is relative to
the task's ``as_of``; nothing reads the clock. Interfaces: tests/scenarios/{in,au}/test_calendar_*.py
and test_digest_*.py; due-key meanings: packs/README.md.
"""

from __future__ import annotations

import calendar
import itertools
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.agents.base import Access, Agent, AgentContext, AgentInfo
from app.rules_engine import (
    MissingProfileData,
    Obligation,
    PeriodError,
    Rule,
    RulePack,
    UnverifiedRule,
    load_pack,
)
from app.rules_engine.obligation import PERIOD_MONTHS, check_period, months_after
from app.rules_engine.schema import Due
from app.schemas import LODGED_KEY, AgentResult, Outcome
from app.task_types import CalendarBuildRequested, DigestRequested, Payload

# Window settings from the interface (not deadlines): overdue items stay listed for 30 days, and
# "due soon" means due within 3 days of as_of. The digest's urgent list needs no further horizon.
LOOKBACK = timedelta(days=30)
DUE_SOON = timedelta(days=3)
URGENT = ("overdue", "due_soon")

Period = tuple[date, date]


@dataclass
class ClientCalendar:
    """One client's calendar entries (unsorted) and the profile facts it could not evaluate."""

    entries: list[dict[str, Any]] = field(default_factory=list)
    missing: set[str] = field(default_factory=set)


def _month_index(on: date) -> int:
    return on.year * 12 + on.month - 1


def _month_offsets(due: Due) -> list[int]:
    """Months from a period's last month to its due month that this due spec can produce.
    Used only to bound which periods are worth asking the engine about."""
    if due.fixed_dates is not None:
        return [_month_index(due_on) - _month_index(end) for end, due_on in due.fixed_dates.items()]
    if due.months_after_period_end is None:
        return []
    return [due.months_after_period_end, *(e.months_after_period_end for e in due.exceptions)]


def periods(
    versions: Sequence[Rule], start: date, end: date, *, replaced: Sequence[Rule] = ()
) -> Iterator[Period]:
    """Every whole period of one rule (all its versions) whose due date, or the due date of a rule
    it replaces (``replaced``: that rule's versions), can fall in start..end. Bounding by the
    replaced rule too is what lets ``replaces`` be decided before the window.

    A period is whatever the engine accepts for the version in effect on its last day (calendar
    month, calendar quarter, or the year ending in ``year_end_month``). Rules without period due
    dates (``event`` rules) yield none: their dates depend on events the profile does not record.
    """
    if not any(_month_offsets(version.due_spec) for version in versions):
        return
    offsets = [offset for version in (*versions, *replaced) for offset in _month_offsets(version.due_spec)]
    # One month more at the back: a weekend roll can carry a due date into the next month.
    first = _month_index(start) - max(offsets) - 1
    last = _month_index(end) - min(offsets)
    for index in range(first, last + 1):
        year, month = divmod(index, 12)
        period_end = date(year, month + 1, calendar.monthrange(year, month + 1)[1])
        version = next((v for v in versions if v.in_effect(period_end)), None)
        span = PERIOD_MONTHS.get(version.frequency) if version is not None else None
        if version is None or span is None:
            continue
        period_start = date(*months_after(period_end, 1 - span), 1)
        try:
            check_period(version.id, version.frequency, version.due_spec, period_start, period_end)
        except PeriodError:
            continue  # this month does not end a period of that frequency (e.g. mid-quarter)
        yield period_start, period_end


def status(due_date: date, as_of: date, *, lodged: bool) -> str:
    if lodged:
        return "lodged"
    if due_date < as_of:
        return "overdue"
    if due_date <= as_of + DUE_SOON:
        return "due_soon"
    return "upcoming"


def _lodged(profile: Mapping[str, Any]) -> set[tuple[str, str]]:
    items = profile.get(LODGED_KEY) or []
    return {(str(i.get("rule_id")), str(i.get("period"))) for i in items if isinstance(i, dict)}


def _period_text(period: Period) -> str:
    return f"{period[0].isoformat()}/{period[1].isoformat()}"


def build_calendar(
    pack: RulePack, profile: Mapping[str, Any] | None, as_of: date, horizon_days: int, *, production: bool
) -> ClientCalendar:
    """Obligations due in ``as_of - 30 days .. as_of + horizon_days`` for one client.

    ``replaces`` is applied per period over every obligation found, before the window, so a
    replaced date never comes back because the replacing one falls outside the window. A rule
    whose ``applies_if`` needs an absent fact is never guessed: its facts go to ``missing`` when
    its date would fall in the window. ``profile=None`` (none recorded) means every fact is absent.
    """
    start, end = as_of - LOOKBACK, as_of + timedelta(days=horizon_days)
    facts: Mapping[str, Any] = profile if profile is not None else {}
    found: dict[tuple[str, Period], Obligation] = {}
    unknown: dict[tuple[str, Period], tuple[Obligation, tuple[str, ...]]] = {}
    by_id = {
        rule_id: list(versions) for rule_id, versions in itertools.groupby(pack.rules, key=lambda r: r.id)
    }
    for rule_id, versions in by_id.items():
        replaced_ids = sorted({v.due_spec.replaces for v in versions if v.due_spec.replaces is not None})
        replaced_versions = [r for rid in replaced_ids for r in by_id.get(rid, [])]
        for first, last in periods(versions, start, end, replaced=replaced_versions):
            try:
                obligation = pack.obligation(
                    rule_id, period_start=first, period_end=last, profile=facts, production=production
                )
            except MissingProfileData as exc:
                would_be = pack.obligation(
                    rule_id, period_start=first, period_end=last, profile=None, production=production
                )
                if would_be is not None:
                    unknown[(rule_id, (first, last))] = (would_be, exc.fields)
                continue
            if obligation is not None:
                found[(rule_id, (first, last))] = obligation

    replaced = {(ob.replaces, period) for (_, period), ob in found.items() if ob.replaces is not None}
    lodged = _lodged(facts)
    result = ClientCalendar()
    if profile is None:
        result.missing.add("profile")
    for (rule_id, period), (would_be, fields) in unknown.items():
        # Unknown matters if its own date is in the window, or if it may replace a listed entry.
        may_replace = found.get((would_be.replaces or "", period))
        in_window = [ob.due_date for ob in (would_be, may_replace) if ob is not None]
        if (rule_id, period) not in replaced and any(start <= on <= end for on in in_window):
            result.missing.update(f"profile.{name}" for name in fields)
    for (rule_id, period), ob in found.items():
        if (rule_id, period) in replaced or not start <= ob.due_date <= end:
            continue
        text = _period_text(period)
        result.entries.append(
            {
                "rule_id": ob.rule_id,
                "form": ob.form,
                "period": text,
                "due_date": ob.due_date.isoformat(),
                "status": status(ob.due_date, as_of, lodged=(ob.rule_id, text) in lodged),
                "source": ob.source,
                "pack_version": pack.version,
                "verified": ob.verified,
            }
        )
    return result


def _counts(entries: list[dict[str, Any]]) -> dict[str, int]:
    return {s: sum(e["status"] == s for e in entries) for s in ("overdue", "due_soon", "upcoming", "lodged")}


class WatchdogAgent(Agent):
    info = AgentInfo(
        name="watchdog",
        title="Compliance Watchdog",
        job=(
            "Builds a per-client statutory calendar from the rule packs; tracks rule changes; daily digest plus urgent alerts for anything due within 3 days or overdue."
        ),
        access=Access.NONE,
        pricing="Monthly per practice",
        consumes=("calendar.build_requested", "digest.requested"),
        emits=(),
        today=(
            "Builds a calendar of due dates for each client from the rule packs and the client's profile and, "
            "when asked, a digest of what is due within 3 days or has been overdue for up to 30 days."
        ),
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        try:
            if isinstance(payload, CalendarBuildRequested):
                return self._calendar(ctx, payload)
            if isinstance(payload, DigestRequested):
                return self._digest(ctx, payload)
        except UnverifiedRule as exc:
            return AgentResult(
                outcome=Outcome.REFUSED,
                summary=(
                    "Production refuses rule versions that no named practitioner has verified, and this "
                    "calendar needs one. Nothing was prepared."
                ),
                data={"refused": str(exc)},
            )
        raise TypeError(f"watchdog does not handle {type(payload).__name__}")

    def _calendar(self, ctx: AgentContext, payload: CalendarBuildRequested) -> AgentResult:
        client = ctx.data.client(payload.client_id)
        if client is None:
            return AgentResult(
                outcome=Outcome.UNKNOWN,
                summary="This firm has no client with that id, so no calendar was built.",
                missing=["client"],
            )
        pack = load_pack(ctx.settings.packs_dir, client.jurisdiction)
        built = build_calendar(
            pack, client.profile, payload.as_of, payload.horizon_days, production=ctx.settings.is_production
        )
        entries = sorted(built.entries, key=lambda e: (e["due_date"], e["rule_id"], e["period"]))
        counts = _counts(entries)
        end = payload.as_of + timedelta(days=payload.horizon_days)
        summary = (
            f"{len(entries)} obligations due between {payload.as_of - LOOKBACK:%d %b %Y} and {end:%d %b %Y}: "
            f"{counts['overdue']} overdue, {counts['due_soon']} due within 3 days, "
            f"{counts['upcoming']} upcoming, {counts['lodged']} already lodged."
        )
        if any(not e["verified"] for e in entries):
            summary += " Rule versions not yet verified by a practitioner are marked unverified (demo only)."
        if built.missing:
            summary += " Some client facts are missing, so obligations that depend on them are not listed."
        return AgentResult(
            outcome=Outcome.UNKNOWN if built.missing else Outcome.OK,
            summary=summary,
            data={"calendar": entries},
            missing=sorted(built.missing),
        )

    def _digest(self, ctx: AgentContext, payload: DigestRequested) -> AgentResult:
        packs: dict[str, RulePack] = {}
        urgent: list[dict[str, Any]] = []
        missing: list[str] = []
        incomplete = 0
        clients = ctx.data.clients()
        for client in clients:
            if client.jurisdiction not in packs:
                packs[client.jurisdiction] = load_pack(ctx.settings.packs_dir, client.jurisdiction)
            built = build_calendar(
                packs[client.jurisdiction],
                client.profile,
                payload.as_of,
                DUE_SOON.days,
                production=ctx.settings.is_production,
            )
            urgent += [{"client_id": client.id, **e} for e in built.entries if e["status"] in URGENT]
            missing += [f"{client.id}: {item}" for item in sorted(built.missing)]
            incomplete += bool(built.missing)
        urgent.sort(key=lambda e: (e["due_date"], e["client_id"], e["rule_id"], e["period"]))
        counts = _counts(urgent)
        summary = (
            f"{len(urgent)} urgent items across {len({e['client_id'] for e in urgent})} of {len(clients)} "
            f"clients as of {payload.as_of:%d %b %Y}: {counts['overdue']} overdue, "
            f"{counts['due_soon']} due within 3 days."
        )
        if incomplete:
            summary += f" {incomplete} clients have missing facts, so their urgent items may be incomplete."
        return AgentResult(
            outcome=Outcome.UNKNOWN if missing else Outcome.OK,
            summary=summary,
            data={"urgent": urgent},
            missing=missing,
        )
