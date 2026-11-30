"""Health Check agent: bulk GSTIN / ABN check through the public-lookup connectors.

Every identifier gets one result, in input order: ``invalid`` (format or check digit fails; never
looked up), ``unknown`` (no record, or the lookup failed: never assumed active), ``inactive`` or
``active``. For a GSTIN, late filings are judged against due dates from the ``in`` rule pack; ABN
Lookup has no lodgment history, so an ABN's late filings are unknown (``None``). No model is used.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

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


class LookupFailed(Exception):
    """The lookup gave no usable answer; the identifier's status is unknown."""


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


def lookup(connector: Connector, path: str) -> dict[str, Any] | None:
    """The record at ``path``; None when the lookup says there is none (404)."""
    try:
        return connector.get_json(path)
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


def check_one(
    raw: str, scheme: Scheme, connector: Connector, pack: RulePack | None, *, production: bool
) -> tuple[dict[str, Any], list[Obligation]]:
    """One identifier's result, plus the pack obligations its late filings were judged against."""
    used: list[Obligation] = []
    entry: dict[str, Any] = {"identifier": raw, "status": INVALID, "late_filings": None}
    if not scheme.is_valid(raw):
        return {**entry, "detail": "fails format or check digit; not looked up"}, used
    try:
        record = lookup(connector, scheme.path(raw))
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
        entry["rule_ids"] = sorted({o.rule_id for o in used})
        if entry["late_filings"] is None:
            entry["detail"] = "filing history could not be judged against the pack rules"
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

        results: list[dict[str, Any]] = []
        used: list[Obligation] = []
        for raw in payload.identifiers:
            entry, obligations = check_one(raw, scheme, connector, pack, production=settings.is_production)
            results.append(entry)
            used.extend(obligations)

        data: dict[str, Any] = {"jurisdiction": payload.jurisdiction.value, "results": results}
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
            + ("." if settings.is_production else ". Demo/test mode: lookups are simulated.")
        )
        if any(not r["verified"] for r in data.get("rules", [])):
            summary += " Due dates come from rules not yet verified by a practising CA (demo only)."
        missing = (
            [f"{unknown} {scheme.kind}(s) not found or lookup failed: status unknown"] if unknown else []
        )
        return AgentResult(outcome=Outcome.OK, summary=summary, data=data, missing=missing)
