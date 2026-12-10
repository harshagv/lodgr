"""The acceptance suite on PostgreSQL must give what it gives on SQLite: `make acceptance-postgres`.

CLAUDE.md "Databases": production runs on PostgreSQL, the default test run on SQLite (ISS-0037).
This runs tests/ twice in the same tree, once on SQLite (LODGR_TEST_DATABASE_URL unset) and once
on the scratch PostgreSQL database LODGR_TEST_DATABASE_URL names, and fails when:
  - a test passes on SQLite but not on PostgreSQL (a PostgreSQL-only failure), or
  - the two runs do not hold the same test ids, or
  - any test is skipped.
A test that fails on both databases is a known failure: the SQLite run and scripts/gate.py hold
it to its open issue, so it is reported here, not failed. Every test drops every table in the
PostgreSQL database, so the URL must name a scratch database.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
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


def main() -> int:
    url = os.environ.get(ENV_VAR, "")
    if not url.startswith("postgresql"):
        print(f"{ENV_VAR} must name a scratch PostgreSQL database (postgresql+psycopg://...)")
        return 2
    try:
        del os.environ[ENV_VAR]  # run_acceptance passes os.environ through: SQLite first
        print("== acceptance on SQLite", flush=True)
        sqlite = run_acceptance(ROOT, RESULTS / "acceptance-sqlite.xml")
    finally:
        os.environ[ENV_VAR] = url
    print("\n== acceptance on PostgreSQL", flush=True)
    postgres = run_acceptance(ROOT, RESULTS / "acceptance-postgres.xml")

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
