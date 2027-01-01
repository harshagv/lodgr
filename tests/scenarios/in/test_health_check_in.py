"""Health Check: bulk GSTIN check against the (simulated) GST taxpayer search (M1).

Golden: health-check-2026 (sim/gst_taxpayers.json, expected/in.json).

Interface (``health_check.requested`` {jurisdiction: "in", identifiers} -> AgentResult):
- The agent looks identifiers up through the ``gst_lookup`` connector (demo/test: the simulator at
  ``LODGR_SIM_URL``), outcome ``ok`` once the batch is processed.
- ``data["results"]``: one entry per input identifier, in input order, each
  ``{identifier (as given), status, late_filings}``.
- ``status``: ``invalid`` when the GSTIN fails its format or check character (no lookup needed);
  ``unknown`` when the lookup finds no record or fails (never assumed active); ``inactive`` for a
  Cancelled or Suspended registration; ``active`` for Active. ``registration_status`` is the register's own word, or null
  if that is none that it has (ISS-0128; rule 3 of tests/scenarios/test_what_a_connector_sends.py).
- ``late_filings``: for a found GSTIN, every filing whose ``filed_on`` is after its due date under
  the monthly-filer pack rules (GSTR-1: in.gst.gstr1.monthly.due, GSTR-3B: in.gst.gstr3b.monthly.due),
  as ``{return, period, due_date, filed_on, days_late}``; ``[]`` when none; ``null`` when the
  identifier was not found or is invalid (unknown, not "none").
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException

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


# -- ISS-0021: an overall time budget, and GST returns never filed ----------------------------------
#
# Interface (Team 1 contract for ISS-0021):
# - Setting ``LODGR_HEALTH_CHECK_BUDGET_SECONDS`` (a positive number of seconds; the default is the
#   deployment's choice, at most 900 for 1,000 identifiers): a bulk check finishes within the budget
#   plus one lookup's own timeout at most. Every identifier not looked up by then, including one
#   whose lookup was still in flight, is ``unknown`` with ``late_filings: null`` (never active), and
#   the task still finishes ``done``.
# - ``health_check.requested`` takes an optional ``as_of`` (ISO date). With ``as_of``, each found
#   GSTIN's result has ``unfiled``: when the record says ``filing_frequency: "monthly"``, every
#   GSTR-1 and GSTR-3B month from the later of the registration month and twelve months before
#   ``as_of`` whose due date (monthly rules in.gst.gstr1.monthly.due / in.gst.gstr3b.monthly.due)
#   is before ``as_of`` and that has no filing in the record, as ``{return, period, due_date,
#   days_overdue}`` ordered by period, then GSTR-1 before GSTR-3B (``[]`` when none); with any
#   other or no frequency, or without ``as_of``, ``unfiled`` is ``null`` (unknown: a QRMP filer's
#   months are not monthly returns).
# - Inactive registrations (ISS-0044, Team 1 contract 2026-12-08). A **Cancelled** monthly filer
#   whose record gives ``cancellation_date`` (the taxpayer search's "Effective Date of
#   Cancellation", the first day the registration no longer has effect) still owes the returns of
#   every month it was registered for, in whole or part (CGST Act s.29(3); Circular
#   69/43/2018-GST paras 5 and 8; rule 61 "for each month, or part thereof"): ``unfiled`` is the
#   list above restricted to months whose first day is before ``cancellation_date``; months wholly
#   after it are never listed. The final return GSTR-10 (s.45) is not judged (no pack rule, and its
#   due date runs from the cancellation order's date, which the lookup does not give). A Cancelled
#   record without ``cancellation_date``, and every **Suspended** record (the taxpayer search shows
#   no suspension date, and rule 21A(3) lifts the section 39 returns only for the period of
#   suspension), give ``unfiled: null`` (unknown) with a non-empty ``unfiled_detail``.


class _HangingGstLookup:
    """A GST lookup on a loopback port that answers from the golden records but never answers for
    one GSTIN until the test ends (like a portal that stops responding)."""

    def __init__(self, hang: str) -> None:
        records = load_json(golden(DATASET) / "sim" / "gst_taxpayers.json")
        self.release = threading.Event()
        app = FastAPI()

        @app.get("/gst/taxpayers/{gstin}")
        def taxpayer(gstin: str) -> dict[str, object]:
            if gstin == hang:
                self.release.wait(30)
            if gstin not in records:
                raise HTTPException(404, {"simulated": True, "error": "GSTIN not found"})
            return {"simulated": True, "gstin": gstin, **records[gstin]}

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._sock.getsockname()[1]}"
        self._server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [self._sock]}, daemon=True
        )

    def __enter__(self) -> _HangingGstLookup:
        self._thread.start()
        deadline = time.monotonic() + 15
        while not self._server.started:
            assert time.monotonic() < deadline, "the test lookup server did not start"
            time.sleep(0.02)
        return self

    def __exit__(self, *exc: object) -> None:
        self.release.set()
        self._server.should_exit = True
        self._thread.join(timeout=15)
        self._sock.close()


def test_bulk_check_finishes_within_its_time_budget(harness_factory: Callable[..., Harness]) -> None:
    """Golden: health-check-2026 (sim/gst_taxpayers.json records; expected/in.json statuses).
    Source: CLAUDE.md "Agents" (Health Check bulk-checks up to 1,000 GSTINs) and non-negotiable 5
    (unknown means unknown). With ``LODGR_HEALTH_CHECK_BUDGET_SECONDS=1`` and a lookup that never
    answers for 33ZZZCH2105E1ZN (third of five), the task is done in under 6 seconds (well inside
    the 10-second per-lookup timeout, so a check without an overall budget fails): the two
    identifiers before it are exactly as golden, it is ``unknown`` with ``late_filings`` null, and
    each one after it is either its golden result or ``unknown``/null, never anything else."""
    want = {r["identifier"]: r for r in load_json(golden(DATASET) / "expected" / "in.json")["results"]}
    ids = ["29ZZZCH2101A1ZO", "07ZZZFH2102B1ZL", "33ZZZCH2105E1ZN", "29ZZZPH2103C1ZR", "27ZZZCH2104D1ZJ"]
    with _HangingGstLookup(hang="33ZZZCH2105E1ZN") as lookup:
        h = harness_factory(LODGR_SIM_URL=lookup.url, LODGR_HEALTH_CHECK_BUDGET_SECONDS="1")
        h.seed_tenant("firm-hc", "Synthetic firm (golden health-check-2026)")
        r = h.submit("firm-hc", "health_check.requested", {"jurisdiction": "in", "identifiers": ids})
        assert r.status_code == 202, r.text[:300]
        started = time.monotonic()
        h.drain()
        elapsed = time.monotonic() - started
        task = h.task("firm-hc", str(r.json()["id"]))
    assert elapsed < 6, f"the bulk check took {elapsed:.1f}s with a 1-second budget"
    assert task["status"] == "done", task["error"]
    results = (task["result"] or {}).get("data", {}).get("results")
    assert isinstance(results, list) and [x.get("identifier") for x in results] == ids, task["summary"]
    got = [project(x, RESULT_KEYS) for x in results]
    assert got[:2] == [want[i] for i in ids[:2]]
    assert (got[2]["status"], got[2]["late_filings"]) == ("unknown", None)
    for entry in got[3:]:
        assert entry == want[entry["identifier"]] or (entry["status"], entry["late_filings"]) == (
            "unknown",
            None,
        )


def test_unfiled_gst_return_is_flagged(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: health-check-2026 (24ZZZCH2106F1ZJ: monthly filer registered 1 Jul 2026 with
    GSTR-1 for Jul-Sep and GSTR-3B for Jul-Aug filed on time, GSTR-3B for September never filed;
    README "ISS-0021"). Sources: CGST Rules rule 61 (GSTR-3B by the 20th of the following month),
    https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter8/rule61_v1.00.html,
    and Notification 83/2020-CT (GSTR-1 by the 11th),
    https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-83-central-tax-english-2020.pdf.
    As of 25 Oct 2026 the September GSTR-3B (due 20 Oct) is unfiled, 5 days overdue; October's
    returns are not yet due. 29ZZZCH2101A1ZO's record states no filing frequency, so its
    ``unfiled`` is null (unknown), not []."""
    h = harness_factory(LODGR_SIM_URL=start_simulator(golden(DATASET) / "sim"))
    h.seed_tenant("firm-hc", "Synthetic firm (golden health-check-2026)")
    payload = {
        "jurisdiction": "in",
        "identifiers": ["24ZZZCH2106F1ZJ", "29ZZZCH2101A1ZO"],
        "as_of": "2026-10-25",
    }
    task = h.run_task("firm-hc", "health_check.requested", payload)
    results = (task["result"] or {}).get("data", {}).get("results")
    assert isinstance(results, list) and len(results) == 2, task["summary"]
    missing_returns, no_frequency = results
    assert (missing_returns.get("status"), missing_returns.get("late_filings")) == ("active", [])
    assert missing_returns.get("unfiled") == [
        {"return": "GSTR-3B", "period": "2026-09", "due_date": "2026-10-20", "days_overdue": 5}
    ]
    assert no_frequency.get("status") == "active" and "unfiled" in no_frequency
    assert no_frequency["unfiled"] is None


def test_unfiled_returns_of_an_inactive_registration(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: health-check-2026 (README "ISS-0044": 29ZZZCH2107G1Z6, 27ZZZCH2108H1Z7,
    33ZZZCH2109J1Z8; checked_by null). Contract: ISS-0021 block above, "Inactive registrations".
    Sources:
    - CGST Act s.29(3) as restated in Circular No. 69/43/2018-GST (26 Oct 2018) paras 5 and 8
      (cancellation does not affect liability for acts before the date of cancellation) and para 7
      (s.45 final return GSTR-10 within three months of the effective date of cancellation or the
      order date): https://gstcouncil.gov.in/sites/default/files/2024-06/circular-no-69_new.pdf
    - CGST Rules rule 21A(3) as inserted by Notification No. 03/2019-Central Tax (29 Jan 2019): a
      suspended person "shall not be required to furnish any return under section 39" during the
      suspension: https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-03-central-tax-english-2019.pdf
    - Circular No. 145/01/2021-GST para 4(b) (a person suspended for non-filing "may file all the
      due returns"): https://gstcouncil.gov.in/sites/default/files/2024-06/circular_refund_145_12_2020.pdf
    - GST portal taxpayer search fields ("Effective Date of Cancellation"; no suspension date):
      https://tutorial.gst.gov.in/userguide/taxpayersdashboard/Search_Taxpayer.htm
    - Due dates: rule 61 (GSTR-3B by the 20th, "for each month, or part thereof"),
      https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter8/rule61_v1.00.html,
      and Notification 83/2020-CT (GSTR-1 by the 11th),
      https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-83-central-tax-english-2020.pdf.

    As of 25 Oct 2026: the registration cancelled with effect from 16 Aug 2026 still owes July's
    GSTR-1 and GSTR-3B and August's GSTR-3B (August was a part month), but nothing for September,
    which an active filer of the same record would owe. The suspended filer and the cancelled one
    without a date are unknown (null), never [] and never a list.

    Fails on main 3213b3e: app/agents/health_check.py check_one() gives ``unfiled: null`` for every
    registration that is not active, including the cancelled one with a date.
    """
    h = harness_factory(LODGR_SIM_URL=start_simulator(golden(DATASET) / "sim"))
    h.seed_tenant("firm-hc", "Synthetic firm (golden health-check-2026)")
    ids = ["29ZZZCH2107G1Z6", "27ZZZCH2108H1Z7", "33ZZZCH2109J1Z8"]
    task = h.run_task(
        "firm-hc", "health_check.requested", {"jurisdiction": "in", "identifiers": ids, "as_of": "2026-10-25"}
    )
    results = (task["result"] or {}).get("data", {}).get("results")
    assert isinstance(results, list) and [r.get("identifier") for r in results] == ids, task["summary"]
    cancelled, suspended, undated = results
    assert [(r.get("status"), r.get("late_filings")) for r in results] == [("inactive", [])] * 3

    assert cancelled.get("unfiled") == [
        {"return": "GSTR-1", "period": "2026-07", "due_date": "2026-08-11", "days_overdue": 75},
        {"return": "GSTR-3B", "period": "2026-07", "due_date": "2026-08-20", "days_overdue": 66},
        {"return": "GSTR-3B", "period": "2026-08", "due_date": "2026-09-20", "days_overdue": 35},
    ], f"cancelled w.e.f. 2026-08-16: {cancelled!r}"

    for unknown in (suspended, undated):
        assert "unfiled" in unknown and unknown["unfiled"] is None, unknown
        detail = unknown.get("unfiled_detail")
        assert isinstance(detail, str) and detail.strip(), f"unknown needs an unfiled_detail: {unknown!r}"
