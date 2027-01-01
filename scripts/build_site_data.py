"""Generate the marketing site's data from the code and the acceptance test run.

    python scripts/build_site_data.py [--junit results/acceptance.xml] [--as-of 2026-12-08]

Writes JSON into site/src/data/generated/ (git-ignored; CI regenerates it on every deploy):

- status.json   Ready / Partial / Not yet per capability, computed from the junit XML of the
                acceptance run. Nothing in it is typed by hand: a capability with no tests is
                "Not yet", one with failures is "Partial" and lists the open issues that name them.
- trust.json    outbound hosts from Settings.outbound_hosts() in production, and every connector
                from app.connectors with its verified_live flag.
- agents.json   the eight agents' AgentInfo (job, access, pricing) from app.agents, and for those
                that are built what they do today (AGENT_TODAY).
- calendar.json one month of obligations from the rule packs, built by the Watchdog for the
                synthetic golden calendar clients.
- screens.json  screen mockups filled from the synthetic golden datasets, with words (CODE_WORDS)
                in place of the codes of red flags and mismatches, and an audit trail hashed with
                app.audit.compute_hash.
- example.json  the numbers of the Health Check request in "Run it": those that the simulator of
                demo mode knows.

CLAUDE.md M5 gate: the status table is generated from the test results, never written by hand.
"""

from __future__ import annotations

import argparse
import calendar
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agents import AGENTS  # noqa: E402
from app.agents.watchdog import build_calendar  # noqa: E402
from app.audit import compute_hash  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.connectors import CONNECTORS  # noqa: E402
from app.returns.content import version_of  # noqa: E402
from app.rules_engine import load_pack  # noqa: E402
from sim.server import DEFAULT_DATA, create_sim_app  # noqa: E402

OUT = ROOT / "site" / "src" / "data" / "generated"
GOLDEN = ROOT / "tests" / "golden"
COUNTRIES = ("in", "au")
BOTH = "both"


@dataclass(frozen=True)
class Capability:
    key: str
    title: str
    # Test files per country; files under BOTH count for India and Australia.
    tests: dict[str, tuple[str, ...]]
    # Countries where the capability does not exist (e.g. GSTR-2B has no Australian twin).
    not_applicable: tuple[str, ...] = ()
    # The agent whose work it is. The agent's card sums up its rows, and names those that are "Not yet".
    agent: str | None = None


# Which acceptance test files evidence which capability. Only the mapping is written here; every
# status is computed from the test results. A capability with no test files is "Not yet". A new test
# file counts under "Other acceptance checks" until it is put into its rows here: one whose tests
# fail must not stay there, or the row it belongs to says "Ready".
CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        "health_check",
        "Health Check: bulk GSTIN / ABN check",
        {
            "in": ("tests/scenarios/in/test_health_check_in.py",),
            "au": ("tests/scenarios/au/test_health_check_au.py",),
        },
        agent="health_check",
    ),
    Capability(
        "calendar",
        "Compliance calendar per client",
        {
            "in": ("tests/scenarios/in/test_calendar_in.py",),
            "au": ("tests/scenarios/au/test_calendar_au.py",),
        },
        agent="watchdog",
    ),
    Capability(
        "digest",
        "Digest of urgent deadlines, on request",
        {
            "in": ("tests/scenarios/in/test_digest_in.py",),
            "au": ("tests/scenarios/au/test_digest_au.py",),
        },
        agent="watchdog",
    ),
    Capability(
        "rule_changes", "Digest sent every day, urgent alerts, tracking of rule changes", {}, agent="watchdog"
    ),
    Capability(
        "rule_packs",
        "Rule packs: due dates, computations, holidays",
        {
            BOTH: (
                "tests/rules/test_rule_fixtures.py",
                "tests/rules/test_computation_rules.py",
                "tests/rules/test_holiday_calendars.py",
            )
        },
    ),
    Capability(
        "intake",
        "Intake: document classification",
        {
            "in": (
                "tests/scenarios/in/test_intake_in.py",
                "tests/scenarios/in/test_register_columns_in.py",
                "tests/scenarios/in/test_tally_exports_in.py",
            ),
            "au": ("tests/scenarios/au/test_intake_au.py",),
            BOTH: (
                "tests/canaries/test_document_injection.py",
                "tests/canaries/test_document_pii.py",
                "tests/canaries/test_document_tenancy.py",
            ),
        },
        agent="intake",
    ),
    Capability(
        "intake_channels",
        "Documents by email or WhatsApp, text recognition (OCR), reminders",
        {},
        agent="intake",
    ),
    Capability(
        "bank_reco",
        "Bank reconciliation (IN) / ledger vs bank feed (AU)",
        {
            "in": (
                "tests/scenarios/in/test_bank_reco_in.py",
                "tests/scenarios/in/test_tally_exports_in.py",
            ),
            "au": ("tests/scenarios/au/test_ledger_vs_feed_au.py",),
            BOTH: ("tests/scenarios/test_reconciled_without_a_file.py",),
        },
        agent="reconcile",
    ),
    Capability(
        "itc_match",
        "GSTR-2B input tax credit match",
        {
            "in": (
                "tests/scenarios/in/test_itc_match_in.py",
                "tests/scenarios/in/test_document_in_several_lines_in.py",
                "tests/scenarios/in/test_late_invoice_in.py",
                "tests/scenarios/in/test_unmatched_credit_note_in.py",
                "tests/scenarios/test_reconciled_without_a_file.py",
            )
        },
        not_applicable=("au",),
        agent="reconcile",
    ),
    Capability("ais_26as", "AIS / 26AS against the books", {}, not_applicable=("au",), agent="reconcile"),
    Capability(
        "return_drafts",
        "Return drafts: parts of GSTR-3B (IN) / BAS labels G1, 1A and 1B (AU)",
        {
            "in": (
                "tests/scenarios/in/test_gstr3b_draft_in.py",
                "tests/scenarios/in/test_document_in_several_lines_in.py",
                "tests/scenarios/in/test_documents_that_do_not_fit_in.py",
                "tests/scenarios/in/test_draft_notes_in.py",
                "tests/scenarios/in/test_forms_from_april_2027_in.py",
                "tests/scenarios/in/test_late_invoice_in.py",
                "tests/scenarios/in/test_made_from_in.py",
                "tests/scenarios/in/test_register_columns_in.py",
                "tests/scenarios/in/test_register_dates_in.py",
                "tests/scenarios/in/test_register_quotes_in.py",
                "tests/scenarios/in/test_register_totals_in.py",
                "tests/scenarios/in/test_sales_registers_in.py",
                "tests/scenarios/in/test_unmatched_credit_note_in.py",
            ),
            "au": ("tests/scenarios/au/test_bas_draft_au.py",),
            BOTH: (
                "tests/scenarios/test_documents_after_the_draft.py",
                "tests/scenarios/test_documents_not_read.py",
                "tests/scenarios/test_drafted_without_figure.py",
                "tests/scenarios/test_missing_after_a_redraft.py",
                "tests/scenarios/test_return_guardrails.py",
                "tests/canaries/test_returns_injection.py",
                "tests/canaries/test_returns_pii.py",
                "tests/canaries/test_returns_tenancy.py",
            ),
        },
        agent="returns_prep",
    ),
    Capability(
        "gstr1",
        "GSTR-1 draft",
        {
            "in": (
                "tests/scenarios/in/test_gstr1_draft_in.py",
                "tests/scenarios/in/test_gstr1_flags_in.py",
                "tests/scenarios/in/test_gstr1_made_up_firms_in.py",
                "tests/scenarios/in/test_gstr1_sign_off_in.py",
                "tests/canaries/test_gstr1_rows.py",
            )
        },
        not_applicable=("au",),
        agent="returns_prep",
    ),
    Capability(
        "tds_returns",
        "TDS returns, Forms 138 / 140 (earlier 24Q / 26Q)",
        {},
        not_applicable=("au",),
        agent="returns_prep",
    ),
    Capability("ias", "IAS draft", {}, not_applicable=("in",), agent="returns_prep"),
    Capability("income_tax", "Workpapers for income tax returns", {}, agent="returns_prep"),
    Capability("payroll", "STP and super guarantee checks", {}, not_applicable=("in",), agent="returns_prep"),
    Capability(
        "approval",
        "Dry run and four-eyes approval",
        {
            BOTH: (
                "tests/canaries/test_dry_run.py",
                "tests/canaries/test_four_eyes.py",
                "tests/scenarios/test_flagged_return_refusals.py",
                "tests/scenarios/test_refused_sign_offs.py",
            )
        },
    ),
    Capability(
        "isolation",
        "Firm isolation, client scoping and sign-in tokens",
        {
            BOTH: (
                "tests/canaries/test_tenancy.py",
                "tests/canaries/test_client_scoping.py",
                "tests/canaries/test_auth_tokens.py",
            )
        },
    ),
    Capability(
        "pii",
        "PII masking canaries",
        {
            "in": ("tests/canaries/test_task_details.py",),
            BOTH: (
                "tests/canaries/test_pii_canaries.py",
                "tests/canaries/test_aadhaar_check_digit.py",
                "tests/canaries/test_number_spellings.py",
                "tests/canaries/test_server_log.py",
            ),
        },
    ),
    Capability("contract", "Agent task contract", {BOTH: ("tests/scenarios/test_contract.py",)}),
    Capability("trust", "Trust page outbound hosts", {BOTH: ("tests/canaries/test_trust_outbound.py",)}),
    Capability("notice_desk", "Notice Desk", {}, agent="notice_desk"),
    Capability("audit_assist", "Audit Assist", {}, agent="audit_assist"),
    Capability("practice_desk", "Practice Desk", {}, agent="practice_desk"),
)

OTHER = Capability("other", "Other acceptance checks", {})

# What an agent does today, for its card. AgentInfo.job says what it is for, and much of that is not built: the card of
# an agent that is not here says "Not built yet" before its job. unit/test_site_data.py compares them with the code.
AGENT_TODAY: dict[str, str] = {
    "health_check": "Checks up to 1,000 GSTINs or ABNs in one go: whether each registration is active and, in India, whether "
    "the GST returns on record were filed on time.",
    "intake": "Sorts the files that are uploaded for a client by their structure: bank statements, sales and purchase "
    "registers as CSV; GSTR-2B and Xero data as JSON; Tally exports as XML. A file that it does not recognise stays unknown.",
    "reconcile": "India: bank statements against the Tally books, and the purchase register against GSTR-2B. Australia: bank "
    "statements against the Xero feed and ledger. Lists each mismatch with a suggested fix, and changes nothing in the books.",
    "returns_prep": "India: drafts Tables 3.1(a), (b), (c), (e) and 4(A)(5) of GSTR-3B from the registers and GSTR-2B. Australia: "
    "drafts labels G1, 1A and 1B of the BAS from Xero. Each figure names its source lines, and each draft lists the tables "
    "or labels that are left for the preparer. Never files.",
    "watchdog": "Builds a calendar of due dates for each client from the rule packs and the client's profile and, when asked, "
    "a digest of what is due within 3 days or has been overdue for up to 30 days.",
}

# What the page says for a code: for every red flag of a return (FlagCode) and every category of mismatch that a match can
# give. A code without words stops the build, and unit/test_site_data.py fails before that: the page never shows a code.
CODE_WORDS: dict[str, str] = {
    # Red flags
    "differs_from_computation": "Set by hand: differs from the computation",
    "untraced": "Entered by hand: no source line",
    "gst_coding_mismatch": "GST code differs from account",
    "gst_coding_unchecked": "GST code could not be checked",
    "document_not_read": "A file could not be read",
    "documents_do_not_fit": "Files do not fit together",
    "total_is_not_the_sum": "Total of a line is not its sum",
    "dates_look_wrong": "Dates in the file look wrong",
    "drafted_without_figure": "Lodgr had no figure",
    # GSTR-2B against the purchase register
    "amount_mismatch": "Amount differs",
    "gstin_mismatch": "Supplier GSTIN differs",
    "missing_in_gstr2b": "Not in GSTR-2B",
    "missing_in_register": "Not in purchase register",
    # Bank statement against the books (India), which has amount_mismatch too
    "timing_difference": "Cleared by the bank later",
    "missing_in_books": "Not in the books",
    "missing_in_bank": "Not at the bank by the period end",
    "duplicate": "Entered twice in the books",
    # Bank statement against the Xero feed and ledger (Australia), which has both gst_coding codes too
    "missing_in_feed": "Not in the bank feed",
    "uncoded": "Not coded in the ledger",
    "not_on_statement": "Not on the bank statement",
    "unmatched_transaction": "In the ledger, not in the bank feed",
}


@dataclass(frozen=True)
class TestResult:
    nodeid: str
    file: str
    passed: bool


def read_junit(path: Path) -> tuple[list[TestResult], dict[str, Any]]:
    root = ET.parse(path).getroot()  # noqa: S314 - our own pytest output, not untrusted input
    results: list[TestResult] = []
    for case in root.iter("testcase"):
        if case.find("skipped") is not None:
            continue
        classname, name = case.get("classname", ""), case.get("name", "")
        parts = classname.split(".")
        # pytest classnames are module path segments, then any test class names (capitalised).
        module = [p for p in parts if not p[:1].isupper()]
        classes = [p for p in parts if p[:1].isupper()]
        file = "/".join(module) + ".py"
        nodeid = "::".join([file, *classes, name])
        failed = case.find("failure") is not None or case.find("error") is not None
        results.append(TestResult(nodeid, file, not failed))
    suite = next(root.iter("testsuite"), root)
    passed = sum(r.passed for r in results)
    run = {"timestamp": suite.get("timestamp"), "total": len(results), "passed": passed}
    run["failed"] = len(results) - passed
    return results, run


def open_issues_by_test() -> dict[str, list[str]]:
    import yaml

    found: dict[str, list[str]] = defaultdict(list)
    for path in sorted((ROOT / "issues" / "open").glob("ISS-*.yaml")):
        issue = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for nodeid in issue.get("failing_tests") or []:
            found[str(nodeid)].append(str(issue.get("id", path.stem)))
    return found


def _cell(results: list[TestResult], issues: dict[str, list[str]]) -> dict[str, Any]:
    total, passed = len(results), sum(r.passed for r in results)
    if total == 0 or passed == 0:
        status = "not_yet"
    elif passed == total:
        status = "ready"
    else:
        status = "partial"
    gaps = sorted({iss for r in results if not r.passed for iss in issues.get(r.nodeid, [])})
    return {"status": status, "passed": passed, "total": total, "open_issues": gaps}


def build_status(results: list[TestResult], run: dict[str, Any], commit: str) -> dict[str, Any]:
    issues = open_issues_by_test()
    by_file: dict[str, list[TestResult]] = defaultdict(list)
    for r in results:
        by_file[r.file].append(r)
    mapped = {f for cap in CAPABILITIES for files in cap.tests.values() for f in files}
    other = sorted(f for f in by_file if f not in mapped)
    caps = (
        [*CAPABILITIES, Capability(OTHER.key, OTHER.title, {BOTH: tuple(other)})] if other else CAPABILITIES
    )
    rows = []
    for cap in caps:
        row: dict[str, Any] = {"key": cap.key, "title": cap.title, "agent": cap.agent, "cells": {}}
        for country in COUNTRIES:
            if country in cap.not_applicable:
                row["cells"][country] = {"status": "n_a"}
                continue
            files = [*cap.tests.get(country, ()), *cap.tests.get(BOTH, ())]
            row["cells"][country] = _cell([r for f in files for r in by_file.get(f, [])], issues)
        rows.append(row)
    served = {path.split("/")[1] for route in create_sim_app().routes if (path := getattr(route, "path", ""))}
    connectors = [
        {
            "name": c.name,
            "title": c.title,
            "kind": c.kind,
            "verified_live": c.verified_live,
            "status": "ready" if c.verified_live else "unverified",
            "simulated": c.sim_path.strip("/") in served,  # one that demo mode cannot reach does nothing yet
        }
        for c in CONNECTORS.values()
    ]
    return {"run": {**run, "commit": commit}, "rows": rows, "connectors": connectors}


def build_trust() -> dict[str, Any]:
    def hosts(provider: str) -> list[str]:
        env = {"LODGR_MODE": "production", "LODGR_MODEL_PROVIDER": provider}
        return load_settings(env).outbound_hosts()

    return {
        "production_hosts": hosts("none"),
        "production_hosts_with_model": hosts("anthropic"),
        "connectors": [
            {
                "name": c.name,
                "title": c.title,
                "kind": c.kind,
                "verified_live": c.verified_live,
                "hosts": list(c.hosts),
            }
            for c in CONNECTORS.values()
        ],
    }


def build_agents() -> list[dict[str, Any]]:
    return [
        {
            "name": a.info.name,
            "title": a.info.title,
            "job": a.info.job,
            "today": AGENT_TODAY.get(a.info.name),
            "access": str(a.info.access),
            "pricing": a.info.pricing,
        }
        for a in AGENTS.values()
    ]


def build_month(as_of: date) -> dict[str, Any]:
    first = as_of.replace(day=1)
    last = as_of.replace(day=calendar.monthrange(as_of.year, as_of.month)[1])
    months: dict[str, Any] = {}
    for country, dataset in (("in", "in-calendar-2026"), ("au", "au-calendar-2026")):
        pack = load_pack(ROOT / "packs", country)
        clients = json.loads((GOLDEN / dataset / "clients.json").read_text(encoding="utf-8"))["clients"]
        entries = []
        for client in clients:
            cal = build_calendar(pack, client.get("profile"), as_of, (last - as_of).days, production=False)
            for e in cal.entries:
                due = date.fromisoformat(str(e["due_date"]))
                if first <= due <= last:
                    entries.append(
                        {
                            "client": client["name"],
                            "form": e["form"],
                            "period": e["period"],
                            "due_date": due.isoformat(),
                            "status": e["status"],
                            "verified": bool(e["verified"]),
                        }
                    )
        entries.sort(key=lambda x: (x["due_date"], x["client"], x["form"]))
        months[country] = {
            "pack_version": pack.version,
            "clients": len(clients),
            "entries": entries,
        }
    return {
        "as_of": as_of.isoformat(),
        "year": as_of.year,
        "month": as_of.month,
        "first_weekday": first.weekday(),  # Monday = 0
        "days": last.day,
        "countries": months,
    }


def _golden(dataset: str, name: str) -> Any:
    return json.loads((GOLDEN / dataset / "expected" / name).read_text(encoding="utf-8"))


def _client(dataset: str) -> dict[str, Any]:
    clients: list[dict[str, Any]] = json.loads(
        (GOLDEN / dataset / "clients.json").read_text(encoding="utf-8")
    )["clients"]
    return clients[0]


def _audit_trail(client: dict[str, Any], draft: dict[str, Any]) -> list[dict[str, Any]]:
    """An example for one return: the steps and fields that Lodgr records (not all fields), hashed as app.audit chains
    real events. Who prepares it runs the first three steps, who approves it the last two."""
    version = {"version": version_of(draft)[:12]}
    drafted = {"form": draft["form"], "period": draft["period"], "outcome": draft["outcome"], **version}
    approved: dict[str, Any] = {
        **version,
        "role": "partner",
        "membership_body": {"in": "ICAI", "au": "TPB"}[draft["jurisdiction"]],
    }
    if flagged := [f["field"] for f in draft["figures"] if f["flags"]]:
        approved["acknowledged_flags"] = flagged
    steps = [
        ("2026-10-14T09:02:11Z", "user:preparer", "return.drafted", drafted),
        ("2026-10-14T11:32:40Z", "user:preparer", "return.dry_run", version),
        ("2026-10-14T11:40:05Z", "user:preparer", "return.review_requested", version),
        ("2026-10-15T08:15:47Z", "user:partner", "return.approved", approved),
        ("2026-10-15T08:16:02Z", "user:partner", "return.exported", {**version, "format": "json"}),
    ]
    prev, trail = "", []
    for at, actor, action, data in steps:
        subject = f"client:{client['id']}"
        h = compute_hash(
            prev, tenant_id="demo-firm", at=at, actor=actor, action=action, subject=subject, data=data
        )
        trail.append({"at": at, "actor": actor, "action": action, "data": data, "prev": prev, "hash": h})
        prev = h
    return trail


def build_screens() -> dict[str, Any]:
    itc = _golden("in-reco-2026q2", "gstr2b_itc.json")
    lvf = _golden("au-reco-2026q1", "ledger_vs_feed.json")
    gstr3b = _golden("in-gstr3b-2026-09", "gstr3b_draft.json")
    bas = _golden("au-bas-2026q1", "bas_draft.json")
    in_client, au_client = _client("in-gstr3b-2026-09"), _client("au-bas-2026q1")
    keep_3b = {"3.1(a).taxable_value", "3.1(a).integrated_tax", "3.1(a).central_tax", "3.1(a).state_ut_tax"}
    keep_3b |= {"4(A)(5).integrated_tax", "4(A)(5).central_tax", "4(A)(5).state_ut_tax"}

    def figures(draft: dict[str, Any], keep: set[str] | None) -> list[dict[str, Any]]:
        return [
            {
                "field": f["field"],
                "amount": f["amount"],
                "rules": [r["id"] for r in f["rules"]],
                "lineage": f["lineage"],
                "flags": [CODE_WORDS[fl["code"]] for fl in f["flags"]],
            }
            for f in draft["figures"]
            if keep is None or f["field"] in keep
        ]

    def mismatches(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Each mismatch with ``why`` in words in place of its category."""
        return [
            {"why": CODE_WORDS[m["category"]], **{k: v for k, v in m.items() if k != "category"}}
            for m in found
        ]

    return {
        "in": {
            "reco": {
                "client": _client("in-reco-2026q2")["name"],
                "title": "GSTR-2B vs purchase register",
                "period": f"{itc['period_start']} to {itc['period_end']}",
                "matched": len(itc["matched"]),
                "mismatches": mismatches(itc["mismatches"]),
                "dataset": "in-reco-2026q2",
            },
            "workpaper": {
                "client": in_client["name"],
                "registration_id": in_client["registration_id"],
                "form": gstr3b["form"],
                "period": gstr3b["period"],
                "figures": figures(gstr3b, keep_3b),
                "not_prepared": gstr3b["not_prepared_includes"],
                "dataset": "in-gstr3b-2026-09",
            },
            "audit": _audit_trail(in_client, gstr3b),
        },
        "au": {
            "reco": {
                "client": _client("au-reco-2026q1")["name"],
                "title": "Bank statement vs Xero feed and ledger",
                "period": f"{lvf['period_start']} to {lvf['period_end']}",
                "matched": lvf["matched_count"],
                "mismatches": mismatches(lvf["mismatches"]),
                "dataset": "au-reco-2026q1",
            },
            "workpaper": {
                "client": au_client["name"],
                "registration_id": au_client["registration_id"],
                "form": bas["form"],
                "period": bas["period"],
                "figures": figures(bas, None),
                "not_prepared": bas["not_prepared"],  # not_prepared_includes is a sample there
                "dataset": "au-bas-2026q1",
            },
            "audit": _audit_trail(au_client, bas),
        },
    }


def build_example() -> dict[str, list[str]]:
    """All numbers that the simulator of demo mode knows: any other one is "unknown" to a Health Check there."""
    files = {"in": "gst_taxpayers.json", "au": "abn_records.json"}
    return {c: list(json.loads((DEFAULT_DATA / f).read_text(encoding="utf-8"))) for c, f in files.items()}


def git_commit() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()  # noqa: S607
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def build_all(junit: Path, as_of: date, out: Path) -> dict[str, Any]:
    results, run = read_junit(junit)
    data = {
        "status": build_status(results, run, git_commit()),
        "trust": build_trust(),
        "agents": build_agents(),
        "calendar": build_month(as_of),
        "screens": build_screens(),
        "example": build_example(),
        "meta": {"generated_at": datetime.now(UTC).isoformat(timespec="seconds")},
    }
    out.mkdir(parents=True, exist_ok=True)
    for name, value in data.items():
        (out / f"{name}.json").write_text(
            json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--junit", type=Path, default=ROOT / "results" / "acceptance.xml")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    if not args.junit.is_file():
        print(f"no junit file at {args.junit}: run `make test-acceptance` first", file=sys.stderr)
        return 2
    data = build_all(args.junit, args.as_of, args.out)
    run = data["status"]["run"]
    print(f"site data: {run['passed']}/{run['total']} acceptance tests passed; wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
