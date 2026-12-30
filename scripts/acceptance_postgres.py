"""The acceptance suite on PostgreSQL must give what it gives on SQLite: `make acceptance-postgres`.

CLAUDE.md "Databases": production runs on PostgreSQL, the default test run on SQLite (ISS-0037).
This runs tests/ twice in the same tree, on SQLite (LODGR_TEST_DATABASE_URL unset) and on the
scratch PostgreSQL database LODGR_TEST_DATABASE_URL names, and fails when:
  - a test passes on SQLite but not on PostgreSQL (a PostgreSQL-only failure), or
  - the two runs do not hold the same test ids, or
  - any test is skipped.
A test that fails on both databases is a known failure: the SQLite run and scripts/gate.py hold
it to its open issue, so it is reported here, not failed. Every test drops every table in the
PostgreSQL database, so the URL must name a scratch database.

The two runs share no database, temporary folder or port, so they run at the same time: the check takes
as long as the slower one. The PostgreSQL run prints as it goes; what the SQLite run prints is in
results/acceptance-sqlite.log and follows when both are done.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gate import RESULTS, ROOT, run_acceptance  # the gate lives beside this script

ENV_VAR = "LODGR_TEST_DATABASE_URL"


def compare(sqlite: Mapping[str, str], postgres: Mapping[str, str]) -> list[str]:
    """Every way the PostgreSQL run differs from the SQLite run that fails this check."""
    problems: list[str] = []
    if not sqlite:
        problems.append("the SQLite run produced no results")
    if not postgres:
        problems.append("the PostgreSQL run produced no results")
    for test_id in sorted(set(sqlite) - set(postgres)):
        problems.append(f"{test_id}: ran on SQLite only")
    for test_id in sorted(set(postgres) - set(sqlite)):
        problems.append(f"{test_id}: ran on PostgreSQL only")
    for test_id in sorted(set(sqlite) & set(postgres)):
        if sqlite[test_id] == "passed" and postgres[test_id] != "passed":
            problems.append(f"{test_id}: passes on SQLite, {postgres[test_id]} on PostgreSQL")
    for name, results in (("SQLite", sqlite), ("PostgreSQL", postgres)):
        for test_id in sorted(t for t, s in results.items() if s == "skipped"):
            problems.append(f"{test_id}: skipped on {name}; skips are not allowed")
    return problems


def _counts(results: Mapping[str, str]) -> dict[str, int]:
    return {s: sum(1 for v in results.values() if v == s) for s in ("passed", "failed", "error", "skipped")}


def run_both(url: str) -> tuple[dict[str, str], dict[str, str]]:
    """The results of tests/ on SQLite and on the PostgreSQL database ``url`` names, run at the same time.
    Each run gets an environment of its own, so neither can end up on the other's database."""
    on_sqlite = {name: value for name, value in os.environ.items() if name != ENV_VAR}
    log = RESULTS / "acceptance-sqlite.log"
    log.unlink(missing_ok=True)
    print("== acceptance on PostgreSQL, and on SQLite at the same time", flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:  # leaving it waits for both, also when one crashed
        sqlite = pool.submit(
            run_acceptance, ROOT, RESULTS / "acceptance-sqlite.xml", environ=on_sqlite, log=log
        )
        postgres = pool.submit(
            run_acceptance, ROOT, RESULTS / "acceptance-postgres.xml", environ={**on_sqlite, ENV_VAR: url}
        )
    print("\n== acceptance on SQLite", flush=True)
    if log.exists():
        print(log.read_text(encoding="utf-8", errors="replace"), flush=True)
    return sqlite.result(), postgres.result()


def main() -> int:
    url = os.environ.get(ENV_VAR, "")
    if not url.startswith("postgresql"):
        print(f"{ENV_VAR} must name a scratch PostgreSQL database (postgresql+psycopg://...)")
        return 2
    sqlite, postgres = run_both(url)
    problems = compare(sqlite, postgres)
    known = sorted(t for t in postgres if postgres[t] != "passed" and sqlite.get(t) not in (None, "passed"))
    summary = {
        "sqlite": _counts(sqlite),
        "postgres": _counts(postgres),
        "known_failures_on_both": known,
        "problems": problems,
    }
    (RESULTS / "acceptance-postgres-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"\n  sqlite: {summary['sqlite']}  postgres: {summary['postgres']}  known on both: {len(known)}")
    for problem in problems:
        print(f"  FAIL {problem}")
    print("== acceptance-postgres: " + ("FAIL" if problems else "PASS"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
