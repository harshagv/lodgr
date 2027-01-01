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

from app.agents import AGENTS
from app.config import ANTHROPIC_API_HOST, load_settings
from app.connectors import CONNECTORS
from app.reconcile import HANDLERS, ais_26as, bank, gstr2b_itc, ledger_vs_feed
from app.returns import bas, gstr3b
from app.returns.content import FlagCode
from app.schemas import Outcome
from scripts import build_site_data as site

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
