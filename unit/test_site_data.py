"""The marketing site's data is generated from the code and the test run, never typed by hand.

CLAUDE.md M5 gate: "status table generated from the test results, not written by hand", and "Done
means": the Trust page matches the actual outbound hosts, checked by a test.
"""

from __future__ import annotations

import ast
import inspect
import json
import re
from datetime import date
from pathlib import Path
from typing import get_args

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_returns_workflow import (  # noqa: F401 - ``approved``, ``flow`` and ``form`` are fixtures
    Approved,
    Flow,
    _export,
    approved,
    flow,
    form,
)

from app.agents import AGENTS
from app.agents.base import NotImplementedAgent
from app.agents.watchdog import DUE_SOON, LOOKBACK
from app.config import ANTHROPIC_API_HOST, check, load_settings
from app.connectors import CONNECTORS
from app.document_formats import FORMATS
from app.models import AuditEvent
from app.reconcile import HANDLERS, ais_26as, bank, gstr2b_itc, ledger_vs_feed
from app.returns import bas, gstr3b
from app.returns.content import FlagCode
from app.returns.drafting import COMPUTATIONS
from app.schemas import Outcome
from app.task_types import HealthCheckRequested
from scripts import build_site_data as site
from sim.server import create_sim_app

ROOT = Path(__file__).resolve().parent.parent
SITE_SRC = ROOT / "site" / "src"

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="5" failures="1" errors="1" skipped="1"
  timestamp="2026-12-08T10:00:00+00:00">
<testcase classname="tests.scenarios.in.test_health_check_in" name="test_a"/>
<testcase classname="tests.scenarios.in.test_health_check_in" name="test_b[x]"><failure message="no"/></testcase>
<testcase classname="tests.scenarios.au.test_health_check_au" name="test_c"/>
<testcase classname="tests.scenarios.au.test_calendar_au" name="test_d"><error message="boom"/></testcase>
<testcase classname="tests.scenarios.au.test_calendar_au" name="test_e"><skipped/></testcase>
<testcase classname="tests.new_area.test_new" name="test_f"/>
</testsuite></testsuites>
"""


@pytest.fixture
def generated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    junit = tmp_path / "acceptance.xml"
    junit.write_text(JUNIT, encoding="utf-8")
    monkeypatch.setattr(
        site,
        "open_issues_by_test",
        lambda: {"tests/scenarios/in/test_health_check_in.py::test_b[x]": ["ISS-9999"]},
    )
    out = tmp_path / "generated"
    site.build_all(junit, date(2026, 12, 8), out)
    return out


def _load(out: Path, name: str) -> dict[str, object]:
    data: dict[str, object] = json.loads((out / f"{name}.json").read_text(encoding="utf-8"))
    return data


def _row(status: dict[str, object], key: str) -> dict[str, dict[str, object]]:
    rows = status["rows"]
    assert isinstance(rows, list)
    (row,) = [r for r in rows if r["key"] == key]
    cells: dict[str, dict[str, object]] = row["cells"]
    return cells


def test_status_is_computed_from_the_junit_results(generated: Path) -> None:
    status = _load(generated, "status")
    assert status["run"] == {
        "timestamp": "2026-12-08T10:00:00+00:00",
        "total": 5,
        "passed": 3,
        "failed": 2,
        "commit": site.git_commit(),
    }
    hc = _row(status, "health_check")
    assert hc["in"] == {"status": "partial", "passed": 1, "total": 2, "open_issues": ["ISS-9999"]}
    assert hc["au"] == {"status": "ready", "passed": 1, "total": 1, "open_issues": []}
    # Every test failing (the skipped one does not count) is "Not yet", never "Ready".
    assert _row(status, "calendar")["au"]["status"] == "not_yet"
    # No tests at all is "Not yet"; a capability that does not exist in a country is "n_a".
    assert _row(status, "notice_desk")["in"]["status"] == "not_yet"
    assert _row(status, "itc_match")["au"] == {"status": "n_a"}
    # A test file nobody mapped still counts, under "Other acceptance checks".
    assert _row(status, "other")["in"] == {"status": "ready", "passed": 1, "total": 1, "open_issues": []}


def test_every_mapped_test_file_exists() -> None:
    for cap in site.CAPABILITIES:
        for files in cap.tests.values():
            for f in files:
                assert (ROOT / f).is_file(), f"{cap.key}: {f}"


def test_unverified_connectors_are_labelled(generated: Path) -> None:
    status = _load(generated, "status")
    connectors = status["connectors"]
    assert isinstance(connectors, list)
    assert {c["name"] for c in connectors} == set(CONNECTORS)
    for c in connectors:
        assert c["verified_live"] == CONNECTORS[c["name"]].verified_live
        assert c["status"] == ("ready" if c["verified_live"] else "unverified")


def test_trust_hosts_match_the_code(generated: Path) -> None:
    trust = _load(generated, "trust")
    prod = {"LODGR_MODE": "production"}
    assert (
        trust["production_hosts"] == load_settings({**prod, "LODGR_MODEL_PROVIDER": "none"}).outbound_hosts()
    )
    with_model = load_settings({**prod, "LODGR_MODEL_PROVIDER": "anthropic"}).outbound_hosts()
    assert trust["production_hosts_with_model"] == with_model
    assert ANTHROPIC_API_HOST in with_model
    connectors = trust["connectors"]
    assert isinstance(connectors, list)
    assert {c["name"]: (c["hosts"], c["verified_live"]) for c in connectors} == {
        n: (list(c.hosts), c.verified_live) for n, c in CONNECTORS.items()
    }


def test_site_source_does_not_hard_code_outbound_hosts() -> None:
    """The Trust and Status sections must take hosts from the generated data, so a connector or
    model host can never appear on the page without coming from the code."""
    hosts = {h for c in CONNECTORS.values() for h in c.hosts} | {ANTHROPIC_API_HOST}
    offenders = []
    for path in SITE_SRC.rglob("*"):
        if (
            path.is_file()
            and "generated" not in path.parts
            and path.suffix in {".astro", ".ts", ".js", ".mjs"}
        ):
            text = path.read_text(encoding="utf-8")
            offenders += [f"{path.relative_to(ROOT)}: {h}" for h in hosts if h in text]
    assert offenders == []


def test_agents_come_from_the_registry(generated: Path) -> None:
    agents = json.loads((generated / "agents.json").read_text(encoding="utf-8"))
    assert [a["name"] for a in agents] == [a.info.name for a in AGENTS.values()]
    assert len(agents) == 8
    for a in agents:
        info = AGENTS[a["name"]].info
        assert (a["title"], a["access"], a["pricing"]) == (info.title, str(info.access), info.pricing)


def test_a_card_says_what_its_agent_does_today(generated: Path) -> None:
    """The words of AgentInfo.job are what an agent is for. Of one that is built the card has words of its own, and its
    rows under Status give its badge and what is not there yet."""
    agents = json.loads((generated / "agents.json").read_text(encoding="utf-8"))
    built = {name for name, agent in AGENTS.items() if not isinstance(agent, NotImplementedAgent)}
    assert {a["name"] for a in agents if a["today"]} == built
    assert {a["name"]: a["today"] for a in agents} == {
        name: agent.info.today for name, agent in AGENTS.items()
    }
    assert {cap.agent for cap in site.CAPABILITIES} - {None} == set(AGENTS)


def test_which_connectors_are_shown_as_not_built(generated: Path) -> None:
    """Those that not even the simulator of demo mode serves. The FAQ names the three for accounting software."""
    connectors = _load(generated, "status")["connectors"]
    assert isinstance(connectors, list)
    not_built = {c["name"] for c in connectors if not c["simulated"]}
    assert not_built == {"zoho_books", "myob", "quickbooks", "email", "whatsapp"}


def test_the_health_check_example_has_numbers_that_demo_mode_knows(generated: Path) -> None:
    """Whoever runs the request of the page sees registrations that are active and cancelled, not only "unknown"."""
    example = _load(generated, "example")
    api = TestClient(create_sim_app())
    for country, path, status in (("in", "/gst/taxpayers/", "status"), ("au", "/abn/", "abn_status")):
        numbers = example[country]
        assert isinstance(numbers, list)
        assert {api.get(path + n).json()[status] for n in numbers} == {"Active", "Cancelled"}


def test_what_the_cards_name_is_what_the_code_has() -> None:
    """Rows, labels, limits and formats are typed there, some of them also in "How it works", Firms, Run it and Status."""
    today = {name: agent.info.today or "" for name, agent in AGENTS.items()}
    assert [row.row for row in gstr3b.ROWS] == ["3.1(a)", "3.1(b)", "3.1(c)", "3.1(e)", "4(A)(5)"]
    assert "Tables 3.1(a), (b), (c), (e) and 4(A)(5) of GSTR-3B" in today["returns_prep"]
    assert [label.field for label in bas.LABELS] == ["G1", "1A", "1B"]
    assert "labels G1, 1A and 1B of the BAS" in today["returns_prep"]
    assert [drafted for _, drafted in COMPUTATIONS if drafted not in today["returns_prep"]] == []
    window = f"due within {DUE_SOON.days} days or has been overdue for up to {LOOKBACK.days} days"
    assert window in today["watchdog"]
    most = HealthCheckRequested.model_json_schema()["properties"]["identifiers"]["maxItems"]
    assert f"up to {most:,} GSTINs or ABNs" in today["health_check"]
    assert {f.name for f in FORMATS} == {
        "bank_csv",
        "sales_register_csv",
        "purchase_register_csv",
        "gstr2b_json",
        "xero_bank_transactions_json",
        "tally_xml",
    }, "the card of Intake"


def test_what_the_page_says_is_not_there_is_not_there(api: TestClient) -> None:
    """Sentences that no data stands behind. When one of these fails, the sentences change with it."""
    for env, where in (
        ({"LODGR_MODE": "production"}, "Run it, Calendar, FAQ: Lodgr refuses to start in production mode"),
        ({"LODGR_MODEL_PROVIDER": "anthropic"}, "Trust, FAQ: no agent calls a language model"),
    ):
        assert any("not available" in problem for problem in check(load_settings(env))), where
    assert not any(c.verified_live for c in CONNECTORS.values()), "FAQ: no connector has been verified"
    assert isinstance(api.app, FastAPI)
    audit = [route.path for route in api.app.routes if isinstance(route, APIRoute) and "audit" in route.path]
    assert audit == ["/api/audit/verify"], "Screens: nothing in Lodgr lists the entries of the audit log"


def test_calendar_month_is_built_by_the_watchdog(generated: Path) -> None:
    cal = _load(generated, "calendar")
    assert (cal["year"], cal["month"], cal["days"], cal["first_weekday"]) == (2026, 12, 31, 1)
    countries = cal["countries"]
    assert isinstance(countries, dict)
    for c in ("in", "au"):
        for e in countries[c]["entries"]:
            assert e["due_date"].startswith("2026-12-")
            assert e["status"] in {"overdue", "due_soon", "upcoming", "lodged"}


def test_screens_audit_trail_is_a_valid_chain(generated: Path) -> None:
    screens = _load(generated, "screens")
    for c in ("in", "au"):
        trail = screens[c]["audit"]  # type: ignore[index]
        prev = ""
        for e in trail:
            assert e["prev"] == prev
            assert re.fullmatch(r"[0-9a-f]{64}", e["hash"])
            prev = e["hash"]


def test_the_audit_trail_has_the_steps_and_fields_that_lodgr_records(
    generated: Path,
    factory: sessionmaker[Session],
    flow: Flow,  # noqa: F811
    approved: Approved,  # noqa: F811
) -> None:
    assert _export(flow, approved.manager, approved.version, approved.run).status_code == 201
    with factory() as s:
        events = s.scalars(
            select(AuditEvent).where(AuditEvent.subject == flow.return_id).order_by(AuditEvent.seq)
        )
        recorded = {e.action: e for e in events}  # of two dry runs the last
    del recorded["return.edited"]  # nobody has changed a figure of the return on the page
    screens = _load(generated, "screens")
    for c in ("in", "au"):
        trail = screens[c]["audit"]  # type: ignore[index]
        assert [e["action"] for e in trail] == sorted(recorded, key=lambda a: recorded[a].seq)
        for e in trail:
            event = recorded[e["action"]]
            assert e["data"].keys() <= event.data.keys(), e["action"]
            assert (e["actor"] == "user:preparer") == (event.actor == flow.preparer), e["action"]


def test_the_workpaper_names_every_label_not_prepared(generated: Path) -> None:
    screens = _load(generated, "screens")
    for c, not_prepared in (("in", gstr3b.NOT_PREPARED), ("au", bas.NOT_PREPARED)):
        assert screens[c]["workpaper"]["not_prepared"] == list(not_prepared)  # type: ignore[index]


def _categories_of_mismatch() -> set[str]:
    """Every category that a match can give a mismatch, read from the code of each match."""
    assert set(HANDLERS) == {"bank", "gstr2b_itc", "ledger_vs_feed", "ais_26as"}, (
        "a new match: add its categories"
    )
    not_built = ais_26as.reconcile(None, None)  # type: ignore[arg-type]
    assert not_built.outcome is Outcome.NOT_IMPLEMENTED, "AIS / 26AS is built now: add its categories"
    # Ledger vs feed has no list of them: they are what its flag() is called with.
    tree = ast.parse(inspect.getsource(ledger_vs_feed.reconcile_lines))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "flag"]
    ledger = {n.value for call in calls for n in ast.walk(call.args[0]) if isinstance(n, ast.Constant)}
    assert ledger > set(ledger_vs_feed.SUGGESTED_FIX)
    return {*get_args(gstr2b_itc.Category), *bank.CATEGORIES, *ledger} - {"matched"}


def test_every_flag_and_mismatch_has_a_wording() -> None:
    """Not only those in today's golden data: a code that is added without words fails here."""
    assert set(site.CODE_WORDS) == {*FlagCode, *_categories_of_mismatch()}
    for code, words in site.CODE_WORDS.items():
        assert " " in words and "_" not in words, f"{code}: {words!r} are no words"


def _texts(value: object) -> set[str]:
    """Every text in generated data, however deep."""
    if isinstance(value, dict | list):
        return set().union(*map(_texts, value.values() if isinstance(value, dict) else value))
    return {value} if isinstance(value, str) else set()


def test_no_code_of_a_flag_or_mismatch_reaches_the_page(
    generated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown = _texts(_load(generated, "screens"))
    assert shown.isdisjoint(site.CODE_WORDS)
    assert {"GST code differs from account", "Supplier GSTIN differs"} <= shown  # the golden data has some

    # One without words stops the build; it is not shown as it is.
    monkeypatch.delitem(site.CODE_WORDS, "gst_coding_mismatch")
    with pytest.raises(KeyError, match="gst_coding_mismatch"):
        site.build_screens()
