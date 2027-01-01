"""Health Check agent: bulk GSTIN / ABN check through the public-lookup connectors.

Every identifier gets one result, in input order: ``invalid`` (format or check digit fails; never
looked up), ``unknown`` (no record, or the lookup failed: never assumed active), ``inactive`` or
``active``. For a GSTIN, late filings are judged against due dates from the ``in`` rule pack; ABN
Lookup has no lodgment history, so an ABN's late filings are unknown (``None``). No model is used.

The whole batch runs within ``settings.health_check_budget_seconds`` (LODGR_HEALTH_CHECK_BUDGET_SECONDS):
lookups run one at a time on a worker thread and the agent stops waiting at the deadline; every
identifier not looked up by then, including one still in flight, is ``unknown``. With ``as_of``, a
monthly filer's GSTR-1 / GSTR-3B months that are past their pack due date with no filing are listed
as ``unfiled``. A Cancelled registration whose record gives ``cancellation_date`` (the
"Effective Date of Cancellation", the first day without effect) still owes the months it was
registered for, in whole or part, so its list is capped at the month before that date (ISS-0044).
Anything else (no ``as_of``, another or no filing frequency, a Suspended registration, a Cancelled
one without a usable cancellation date) is unknown (``None``).
"""

from __future__ import annotations

import calendar
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, TypeVar

import httpx

from app.agents.base import Access, Agent, AgentContext, AgentInfo
from app.connectors import Connector, ConnectorNotVerified
from app.identifiers import abn_is_valid, gstin_is_valid, normalize_abn, normalize_gstin
from app.rules_engine import Obligation, RuleNotFound, RulePack, UnverifiedRule, load_pack
from app.schemas import AgentResult, Outcome
from app.task_types import HealthCheckRequested, Jurisdiction, Payload

ACTIVE, INACTIVE, INVALID, UNKNOWN = "active", "inactive", "invalid", "unknown"

# Registration statuses as the lookups publish them. Anything else is reported as unknown.
GST_STATUS = {"Active": ACTIVE, "Cancelled": INACTIVE, "Suspended": INACTIVE}
ABN_STATUS = {"Active": ACTIVE, "Cancelled": INACTIVE}

# Late filings are judged against the monthly-filer rules: the lookup lists one filing per month.
MONTHLY_DUE_RULES = {"GSTR-1": "in.gst.gstr1.monthly.due", "GSTR-3B": "in.gst.gstr3b.monthly.due"}

# One lookup's own timeout (seconds); within the overall budget it is cut to the time left.
LOOKUP_TIMEOUT = 10.0
# Unfiled returns are looked for this many months back from as_of (Team 1's contract, ISS-0021).
UNFILED_LOOKBACK_MONTHS = 12

T = TypeVar("T")


class LookupFailed(Exception):
    """The lookup gave no usable answer; the identifier's status is unknown."""


class OutOfTime(LookupFailed):
    """The overall time budget ran out before this lookup gave an answer."""


class LookupBudget:
    """Runs lookups one at a time (as the sequential loop did, so a portal sees no burst) on a
    worker thread, and stops waiting for them at a fixed monotonic deadline.

    ``run(fn)`` calls ``fn(timeout)`` with the lookup's own timeout cut to the time left, and waits
    at most that long. A lookup still running at the deadline is abandoned: its answer is discarded
    and its thread ends at its own (cut) timeout. Once the deadline has passed nothing more is
    submitted. Call ``close()`` when done; it never waits for an abandoned lookup.
    """

    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self.deadline = clock() + seconds
        self.missed = 0  # lookups not answered within the budget (never submitted, or abandoned)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="health-check-lookup")

    def remaining(self) -> float:
        return self.deadline - self._clock()

    def run(self, fn: Callable[[float], T]) -> T:
        left = self.remaining()
        if left <= 0:
            self.missed += 1
            raise OutOfTime("not looked up: the time budget ran out first")
        future = self._pool.submit(fn, min(LOOKUP_TIMEOUT, left))
        try:
            return future.result(timeout=left)
        except TimeoutError:
            future.cancel()
            self.missed += 1
            raise OutOfTime("lookup still running when the time budget ran out") from None

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


@dataclass(frozen=True)
class Scheme:
    kind: str
    connector: str
    is_valid: Callable[[str], bool]
    path: Callable[[str], str]
    status_field: str
    statuses: dict[str, str]


SCHEMES = {
    Jurisdiction.IN: Scheme(
        "GSTIN",
        "gst_lookup",
        gstin_is_valid,
        lambda raw: f"/taxpayers/{normalize_gstin(raw)}",
        "status",
        GST_STATUS,
    ),
    Jurisdiction.AU: Scheme(
        "ABN", "abn_lookup", abn_is_valid, lambda raw: f"/{normalize_abn(raw)}", "abn_status", ABN_STATUS
    ),
}


def lookup(connector: Connector, path: str, timeout: float = LOOKUP_TIMEOUT) -> dict[str, Any] | None:
    """The record at ``path``; None when the lookup says there is none (404)."""
    try:
        return connector.get_json(path, timeout=timeout)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        raise LookupFailed(f"lookup failed (HTTP {exc.response.status_code})") from exc
    except (httpx.HTTPError, ValueError, ConnectorNotVerified) as exc:
        raise LookupFailed(f"lookup failed ({type(exc).__name__})") from exc


def map_status(record: dict[str, Any], scheme: Scheme) -> str:
    """The published registration status as active / inactive; anything unrecognised is unknown."""
    return scheme.statuses.get(str(record.get(scheme.status_field)), UNKNOWN)


def month_bounds(period: str) -> tuple[date, date]:
    """``YYYY-MM`` -> first and last day of that month (ValueError otherwise)."""
    if len(period) != 7 or period[4] != "-":
        raise ValueError(f"not a YYYY-MM period: {period!r}")
    year, month = int(period[:4]), int(period[5:])
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def month_index(on: date) -> int:
    """Months since year 0, so month arithmetic is integer arithmetic."""
    return on.year * 12 + on.month - 1


def period_of(index: int) -> str:
    """``month_index`` -> ``YYYY-MM``."""
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def late_filings(
    filings: Any, pack: RulePack, *, production: bool, used: list[Obligation]
) -> list[dict[str, Any]] | None:
    """Filings made after their pack due date ([] when none). None (unknown) when the history is
    missing or any filing cannot be judged, since a partial list would read as "none late"."""
    if not isinstance(filings, list):
        return None
    late: list[dict[str, Any]] = []
    for filing in filings:
        try:
            rule_id = MONTHLY_DUE_RULES[filing["return"]]
            start, end = month_bounds(filing["period"])
            filed_on = date.fromisoformat(filing["filed_on"])
            obligation = pack.obligation(rule_id, period_start=start, period_end=end, production=production)
        except (KeyError, TypeError, ValueError, RuleNotFound, UnverifiedRule):
            return None
        if obligation is None:
            return None
        used.append(obligation)
        days_late = (filed_on - obligation.due_date).days
        if days_late > 0:
            late.append(
                {
                    "return": filing["return"],
                    "period": filing["period"],
                    "due_date": obligation.due_date.isoformat(),
                    "filed_on": filed_on.isoformat(),
                    "days_late": days_late,
                }
            )
    return late


def cancellation_date(record: dict[str, Any]) -> date | None:
    """The record's ``cancellation_date`` (first day without effect); None when absent or not an
    ISO date."""
    try:
        return date.fromisoformat(record["cancellation_date"])
    except (KeyError, TypeError, ValueError):
        return None


def unfiled_returns(
    record: dict[str, Any],
    as_of: date,
    pack: RulePack,
    *,
    production: bool,
    used: list[Obligation],
    cancelled_from: date | None = None,
) -> list[dict[str, Any]] | None:
    """For a monthly filer: every GSTR-1 / GSTR-3B month, from the later of the registration month
    and ``UNFILED_LOOKBACK_MONTHS`` before ``as_of``, whose pack due date is before ``as_of`` and
    that has no filing in the record ([] when none). With ``cancelled_from`` (the first day the
    registration has no effect) only months whose first day is before it are listed: a part month
    is owed, a month wholly after it never is. None (unknown) when the frequency is not stated as
    monthly, the record or a due date cannot be judged, or the cancellation precedes registration."""
    filings = record.get("filings")
    if record.get("filing_frequency") != "monthly" or not isinstance(filings, list):
        return None
    try:
        registered = date.fromisoformat(record["registration_date"])
        filed = {(f["return"], f["period"]) for f in filings}
    except (KeyError, TypeError, ValueError):
        return None
    last = month_index(as_of)
    if cancelled_from is not None:
        if cancelled_from < registered:
            return None  # contradictory record: unknown, not an empty list
        # The month containing the last day with effect is the last month owed.
        last = min(last, month_index(cancelled_from - timedelta(days=1)))
    unfiled: list[dict[str, Any]] = []
    first = max(month_index(registered), month_index(as_of) - UNFILED_LOOKBACK_MONTHS)
    for index in range(first, last + 1):
        period = period_of(index)
        start, end = month_bounds(period)
        for form, rule_id in MONTHLY_DUE_RULES.items():
            try:
                obligation = pack.obligation(
                    rule_id, period_start=start, period_end=end, production=production
                )
            except (RuleNotFound, UnverifiedRule):
                return None
            if obligation is None:
                return None
            if obligation.due_date >= as_of:
                continue
            used.append(obligation)
            if (form, period) not in filed:
                unfiled.append(
                    {
                        "return": form,
                        "period": period,
                        "due_date": obligation.due_date.isoformat(),
                        "days_overdue": (as_of - obligation.due_date).days,
                    }
                )
    return unfiled


def check_one(
    raw: str,
    scheme: Scheme,
    fetch: Callable[[str], dict[str, Any] | None],
    pack: RulePack | None,
    *,
    production: bool,
    as_of: date | None = None,
) -> tuple[dict[str, Any], list[Obligation]]:
    """One identifier's result, plus the pack obligations its filings were judged against.
    ``fetch(path)`` looks the record up (None: no record; LookupFailed: no usable answer)."""
    used: list[Obligation] = []
    entry: dict[str, Any] = {"identifier": raw, "status": INVALID, "late_filings": None, "unfiled": None}
    if not scheme.is_valid(raw):
        return {**entry, "detail": "fails format or check digit; not looked up"}, used
    try:
        record = fetch(scheme.path(raw))
    except LookupFailed as exc:
        return {**entry, "status": UNKNOWN, "detail": str(exc)}, used
    if record is None:
        return {**entry, "status": UNKNOWN, "detail": "no record found"}, used
    entry.update(
        status=map_status(record, scheme),
        registration_status=record.get(scheme.status_field),
        simulated=record.get("simulated") is True,
    )
    if pack is not None:
        entry["late_filings"] = late_filings(record.get("filings"), pack, production=production, used=used)
        if entry["late_filings"] is None:
            entry["detail"] = "filing history could not be judged against the pack rules"
        if as_of is not None:
            cancelled = record.get(scheme.status_field) == "Cancelled"
            cancelled_from = cancellation_date(record) if cancelled else None
            if entry["status"] == ACTIVE or cancelled_from is not None:
                # A cancelled registrant still owes the returns of the months, whole or part, it
                # was registered for (CGST s.29(3), rule 61); months after cancellation are not due.
                entry["unfiled"] = unfiled_returns(
                    record, as_of, pack, production=production, used=used, cancelled_from=cancelled_from
                )
                if entry["unfiled"] is None:
                    entry["unfiled_detail"] = (
                        "filing frequency not shown as monthly, or the filing history (or the"
                        " cancellation date) could not be judged against the pack rules: unfiled"
                        " returns unknown"
                    )
            elif cancelled:
                entry["unfiled_detail"] = (
                    "registration not active: cancelled, but the lookup gives no usable effective"
                    " date of cancellation, so unfiled returns unknown"
                )
            else:
                # Returns are not due during a suspension, and the lookup gives no suspension date:
                # unknown rather than a list that may be wrong.
                entry["unfiled_detail"] = "registration not active: unfiled returns unknown"
        entry["rule_ids"] = sorted({o.rule_id for o in used})
    return entry, used


def rule_lineage(used: list[Obligation]) -> list[dict[str, Any]]:
    """Each rule version used, once: id, the version's effective_from, source and verification."""
    seen = {(o.rule_id, o.effective_from): o for o in used}
    return [
        {
            "rule_id": o.rule_id,
            "effective_from": o.effective_from.isoformat(),
            "source": o.source,
            "verified": o.verified,
        }
        for _, o in sorted(seen.items())
    ]


class HealthCheckAgent(Agent):
    info = AgentInfo(
        name="health_check",
        title="Health Check",
        job=(
            "Bulk-checks up to 1,000 GSTINs or ABNs using public lookups; flags inactive registrations and late filings; one-page report per client."
        ),
        access=Access.NONE,
        pricing="Free; lead generation",
        consumes=("health_check.requested",),
        emits=(),
        today=(
            "Checks up to 1,000 GSTINs or ABNs in one go: whether each registration is active and, in India, "
            "whether the GST returns on record were filed on time."
        ),
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        if not isinstance(payload, HealthCheckRequested):
            raise TypeError(f"Health Check cannot handle {type(payload).__name__}")
        settings = ctx.settings
        scheme = SCHEMES[payload.jurisdiction]
        connector = Connector(scheme.connector, settings)
        try:
            connector.base_url()
        except ConnectorNotVerified as exc:
            return AgentResult(outcome=Outcome.REFUSED, summary=f"Health Check refused: {exc}.")
        pack = load_pack(settings.packs_dir, "in") if payload.jurisdiction is Jurisdiction.IN else None
        as_of = payload.as_of if pack is not None else None

        budget_seconds = settings.health_check_budget_seconds
        budget = LookupBudget(budget_seconds)

        def fetch(path: str) -> dict[str, Any] | None:
            return budget.run(lambda timeout: lookup(connector, path, timeout))

        results: list[dict[str, Any]] = []
        used: list[Obligation] = []
        try:
            for raw in payload.identifiers:
                entry, obligations = check_one(
                    raw, scheme, fetch, pack, production=settings.is_production, as_of=as_of
                )
                results.append(entry)
                used.extend(obligations)
        finally:
            budget.close()

        data: dict[str, Any] = {
            "jurisdiction": payload.jurisdiction.value,
            "results": results,
            "time_budget": {"seconds": budget_seconds, "not_looked_up_in_time": budget.missed},
        }
        if payload.as_of is not None:
            data["as_of"] = payload.as_of.isoformat()
        if pack is not None:
            data["rule_pack"] = {"jurisdiction": pack.jurisdiction, "version": pack.version}
            data["rules"] = rule_lineage(used)
        counts = {s: sum(r["status"] == s for r in results) for s in (ACTIVE, INACTIVE, INVALID, UNKNOWN)}
        unknown = counts[UNKNOWN]
        late = sum(bool(r["late_filings"]) for r in results)
        summary = (
            f"Checked {len(results)} {scheme.kind}(s) via {connector.info.title}: "
            + ", ".join(f"{n} {s}" for s, n in counts.items())
            + (
                f"; {late} with late filings"
                if pack is not None
                else "; late filings unknown (no lodgment data)"
            )
            + (
                f"; {sum(bool(r['unfiled']) for r in results)} with returns unfiled as of {as_of.isoformat()}"
                if as_of is not None
                else ""
            )
            + ("." if settings.is_production else ". Demo/test mode: lookups are simulated.")
        )
        if budget.missed:
            summary += (
                f" {budget.missed} {scheme.kind}(s) not looked up within the {budget_seconds:g}-second"
                " time budget: status unknown."
            )
        if any(not r["verified"] for r in data.get("rules", [])):
            summary += " Due dates come from rules not yet verified by a practising CA (demo only)."
        missing = (
            [f"{unknown} {scheme.kind}(s) not found, lookup failed or out of time: status unknown"]
            if unknown
            else []
        )
        return AgentResult(outcome=Outcome.OK, summary=summary, data=data, missing=missing)
