"""scripts/acceptance_postgres.py fails on any PostgreSQL-only difference from the SQLite run (ISS-0037)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "acceptance_postgres.py"


@pytest.fixture(scope="module")
def check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("lodgr_acceptance_postgres", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SQLITE = {"t::a": "passed", "t::b": "failed", "t::c": "passed"}


def test_the_same_results_pass(check: ModuleType) -> None:
    assert check.compare(SQLITE, dict(SQLITE)) == []


def test_a_failure_on_both_databases_is_known_not_a_problem(check: ModuleType) -> None:
    assert check.compare({"t::b": "failed"}, {"t::b": "error"}) == []


@pytest.mark.parametrize("status", ["failed", "error"])
def test_a_postgresql_only_failure_fails(check: ModuleType, status: str) -> None:
    assert check.compare(SQLITE, {**SQLITE, "t::c": status}) == [
        f"t::c: passes on SQLite, {status} on PostgreSQL"
    ]


def test_a_test_that_runs_on_one_database_only_fails(check: ModuleType) -> None:
    postgres = {"t::a": "passed", "t::b": "failed", "t::d": "passed"}
    assert check.compare(SQLITE, postgres) == ["t::c: ran on SQLite only", "t::d: ran on PostgreSQL only"]


def test_a_skip_on_either_database_fails(check: ModuleType) -> None:
    assert check.compare({"t::a": "skipped"}, {"t::a": "skipped"}) == [
        "t::a: skipped on SQLite; skips are not allowed",
        "t::a: skipped on PostgreSQL; skips are not allowed",
    ]


def test_an_empty_run_fails(check: ModuleType) -> None:
    assert check.compare({}, {}) == [
        "the SQLite run produced no results",
        "the PostgreSQL run produced no results",
    ]


def test_postgresql_doing_better_than_sqlite_is_not_a_problem(check: ModuleType) -> None:
    assert check.compare({"t::b": "failed"}, {"t::b": "passed"}) == []
