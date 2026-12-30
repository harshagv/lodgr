"""scripts/acceptance_postgres.py fails on any PostgreSQL-only difference from the SQLite run (ISS-0037)."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
from collections.abc import Mapping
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


# -- the two runs, at the same time ----------------------------------------------------------------

URL = "postgresql+psycopg://nobody@localhost/scratch"  # only a name here: nothing connects to it


@pytest.fixture
def results(check: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """``check`` writing to a results folder of its own, with the scratch database set."""
    folder = tmp_path / "results"
    folder.mkdir()
    monkeypatch.setattr(check, "RESULTS", folder)
    monkeypatch.setenv(check.ENV_VAR, URL)
    return folder


def a_tree(check: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    """Point ``check`` at a tree whose tests/ holds one file: ``body``."""
    tests = tmp_path / "tree" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_it.py").write_text("import os\nURL = os.environ.get('LODGR_TEST_DATABASE_URL')\n" + body)
    monkeypatch.setattr(check, "ROOT", tests.parent)


def test_both_runs_are_under_way_at_the_same_time(
    check: ModuleType, results: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    both = threading.Barrier(2)

    def fake(tree: Path, out: Path, *, environ: Mapping[str, str], log: Path | None = None) -> dict[str, str]:
        both.wait(timeout=30)  # raises unless the other run starts before this one ends
        return dict(SQLITE)

    monkeypatch.setattr(check, "run_acceptance", fake)
    assert check.main() == 0


def test_each_run_is_on_its_own_database(
    check: ModuleType, results: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a_tree(
        check,
        tmp_path,
        monkeypatch,
        f"def test_unset():\n    assert URL is None\ndef test_set():\n    assert URL == {URL!r}\n",
    )
    assert check.main() == 1  # test_unset passes on SQLite only
    summary = json.loads((results / "acceptance-postgres-summary.json").read_text())
    assert summary["problems"] == ["tests.test_it::test_unset: passes on SQLite, failed on PostgreSQL"]
    assert summary["sqlite"] == summary["postgres"] == {"passed": 1, "failed": 1, "error": 0, "skipped": 0}
    assert os.environ[check.ENV_VAR] == URL


def test_what_the_sqlite_run_prints_is_kept_and_shown(
    check: ModuleType,
    results: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    a_tree(check, tmp_path, monkeypatch, "def test_a():\n    assert URL, 'only-on-sqlite'\n")
    assert check.main() == 0  # better on PostgreSQL is not a problem
    assert "only-on-sqlite" in (results / "acceptance-sqlite.log").read_text()
    shown = capfd.readouterr().out
    assert "only-on-sqlite" in shown[shown.index("== acceptance on SQLite") :]


@pytest.mark.parametrize("crashed", ["acceptance-sqlite.xml", "acceptance-postgres.xml"])
def test_a_run_that_crashes_is_never_a_pass(
    check: ModuleType, results: Path, monkeypatch: pytest.MonkeyPatch, crashed: str
) -> None:
    def fake(tree: Path, out: Path, *, environ: Mapping[str, str], log: Path | None = None) -> dict[str, str]:
        if out.name == crashed:
            raise RuntimeError("pytest crashed")
        return dict(SQLITE)

    monkeypatch.setattr(check, "run_acceptance", fake)
    with pytest.raises(RuntimeError, match="pytest crashed"):
        check.main()
    assert not (results / "acceptance-postgres-summary.json").exists()
