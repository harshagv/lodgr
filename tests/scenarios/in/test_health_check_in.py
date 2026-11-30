"""Health Check: bulk GSTIN check against the (simulated) GST taxpayer search (M1).

Golden: health-check-2026 (sim/gst_taxpayers.json, expected/in.json).

Interface (``health_check.requested`` {jurisdiction: "in", identifiers} -> AgentResult):
- The agent looks identifiers up through the ``gst_lookup`` connector (demo/test: the simulator at
  ``LODGR_SIM_URL``), outcome ``ok`` once the batch is processed.
- ``data["results"]``: one entry per input identifier, in input order, each
  ``{identifier (as given), status, late_filings}``.
- ``status``: ``invalid`` when the GSTIN fails its format or check character (no lookup needed);
  ``unknown`` when the lookup finds no record or fails (never assumed active); ``inactive`` for a
  Cancelled or Suspended registration; ``active`` for Active.
- ``late_filings``: for a found GSTIN, every filing whose ``filed_on`` is after its due date under
  the monthly-filer pack rules (GSTR-1: in.gst.gstr1.monthly.due, GSTR-3B: in.gst.gstr3b.monthly.due),
  as ``{return, period, due_date, filed_on, days_late}``; ``[]`` when none; ``null`` when the
  identifier was not found or is invalid (unknown, not "none").
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from tests.acceptance_support import Harness, golden, load_json, project

DATASET = "health-check-2026"
RESULT_KEYS = ("identifier", "status", "late_filings")


def _run(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str], ids: list[str]
) -> dict:
    sim_url = start_simulator(golden(DATASET) / "sim")
    h = harness_factory(LODGR_SIM_URL=sim_url)
    h.seed_tenant("firm-hc", "Synthetic firm (golden health-check-2026)")
    return h.run_task("firm-hc", "health_check.requested", {"jurisdiction": "in", "identifiers": ids})


def test_simulator_serves_the_golden_gst_records(start_simulator: Callable[..., str]) -> None:
    """Golden: health-check-2026. Harness check: the simulator started on the golden dataset
    answers for a seeded GSTIN, marks itself simulated, and 404s an unknown one."""
    base = start_simulator(golden(DATASET) / "sim")
    found = httpx.get(f"{base}/gst/taxpayers/29ZZZCH2101A1ZO", timeout=10)
    assert found.status_code == 200
    assert found.json()["simulated"] is True
    assert found.json()["status"] == "Active"
    assert httpx.get(f"{base}/gst/taxpayers/33ZZZCH2105E1ZN", timeout=10).status_code == 404


def test_gstin_health_check_matches_golden(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: health-check-2026 (expected/in.json). Sources for late-filing due dates:
    https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-83-central-tax-english-2020.pdf
    (GSTR-1, 11th) and
    https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter8/rule61_v1.00.html
    (GSTR-3B, 20th). Active, late filer (7 days), filed exactly on the due date (not late),
    cancelled, suspended with a late filing, not found, bad check character, malformed."""
    expected = load_json(golden(DATASET) / "expected" / "in.json")
    ids = [r["identifier"] for r in expected["results"]]
    task = _run(harness_factory, start_simulator, ids)
    assert task["outcome"] == "ok", task["summary"]
    results = (task["result"] or {}).get("data", {}).get("results")
    assert isinstance(results, list), f"result.data.results must be a list; summary: {task['summary']}"
    assert [project(r, RESULT_KEYS) for r in results] == expected["results"]


def test_gstin_not_found_is_unknown_never_active(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: health-check-2026 (33ZZZCH2105E1ZN has a valid check character and no record).
    Source: CLAUDE.md non-negotiable 5 (unknown means unknown; never guess a value)."""
    task = _run(harness_factory, start_simulator, ["33ZZZCH2105E1ZN"])
    results = (task["result"] or {}).get("data", {}).get("results")
    assert isinstance(results, list) and len(results) == 1, task["summary"]
    assert results[0].get("status") == "unknown"
    assert results[0].get("late_filings") is None
