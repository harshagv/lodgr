"""Health Check: bulk ABN check against the (simulated) ABN Lookup (M1).

Golden: health-check-2026 (sim/abn_records.json, expected/au.json).

Interface: as in tests/scenarios/in/test_health_check_in.py, with ``jurisdiction: "au"`` and the
``abn_lookup`` connector. ABN validity is the 11-digit ABN checksum (spaces ignored); the identifier
is echoed as given. ``inactive`` for abn_status Cancelled. ABN Lookup has no lodgment history, so
``late_filings`` is ``null`` (unknown) for every ABN.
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
    h.seed_tenant("firm-hc", "Synthetic practice (golden health-check-2026)")
    return h.run_task("firm-hc", "health_check.requested", {"jurisdiction": "au", "identifiers": ids})


def test_simulator_serves_the_golden_abn_records(start_simulator: Callable[..., str]) -> None:
    """Golden: health-check-2026. Harness check for the ABN half of the dataset."""
    base = start_simulator(golden(DATASET) / "sim")
    found = httpx.get(f"{base}/abn/19900000021", timeout=10)
    assert found.status_code == 200
    assert found.json()["abn_status"] == "Active"
    assert httpx.get(f"{base}/abn/51900000024", timeout=10).status_code == 404


def test_abn_health_check_matches_golden(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: health-check-2026 (expected/au.json). Active, active written with spaces,
    cancelled, valid-but-not-found (unknown), bad checksum and malformed (invalid)."""
    expected = load_json(golden(DATASET) / "expected" / "au.json")
    ids = [r["identifier"] for r in expected["results"]]
    task = _run(harness_factory, start_simulator, ids)
    assert task["outcome"] == "ok", task["summary"]
    results = (task["result"] or {}).get("data", {}).get("results")
    assert isinstance(results, list), f"result.data.results must be a list; summary: {task['summary']}"
    assert [project(r, RESULT_KEYS) for r in results] == expected["results"]


def test_abn_not_found_is_unknown_never_active(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: health-check-2026 (51900000024: valid checksum, no record). Source: CLAUDE.md
    non-negotiable 5 (unknown means unknown)."""
    task = _run(harness_factory, start_simulator, ["51900000024"])
    results = (task["result"] or {}).get("data", {}).get("results")
    assert isinstance(results, list) and len(results) == 1, task["summary"]
    assert results[0].get("status") == "unknown"
    assert results[0].get("late_filings") is None
