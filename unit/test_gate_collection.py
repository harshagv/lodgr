"""The merge gate collects unit/ and tests/ together, so duplicate test module names fail it.

Regression for the ISS-0032 review: unit/test_client_scoping.py and
tests/canaries/test_client_scoping.py each passed alone but broke `pytest unit tests`.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

GATE_PATH = Path(__file__).resolve().parent.parent / "scripts" / "gate.py"


@pytest.fixture(scope="module")
def gate_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("lodgr_gate", GATE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while the class is built
    spec.loader.exec_module(module)
    return module


def _tree(root: Path, files: dict[str, str]) -> None:
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")


def test_duplicate_module_names_across_trees_fail_the_gate(gate_module: ModuleType, tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "a/test_same.py": "def test_a() -> None:\n    pass\n",
            "b/canaries/test_same.py": "def test_b() -> None:\n    pass\n",
        },
    )
    gate = gate_module.Gate()
    gate_module.collect_together(gate, paths=("a", "b"), cwd=tmp_path)
    assert len(gate.failures) == 1
    assert "together failed" in gate.failures[0]


def test_distinct_module_names_pass(gate_module: ModuleType, tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "a/test_one.py": "def test_a() -> None:\n    pass\n",
            "b/canaries/test_two.py": "def test_b() -> None:\n    pass\n",
        },
    )
    gate = gate_module.Gate()
    gate_module.collect_together(gate, paths=("a", "b"), cwd=tmp_path)
    assert gate.failures == []


def test_repository_trees_collect_together(gate_module: ModuleType) -> None:
    gate = gate_module.Gate()
    gate_module.collect_together(gate)
    assert gate.failures == []


# -- a passing test that disappears ----------------------------------------------------------------

GONE = "tests.scenarios.au.test_x::test_repeat[one-states]"
KEPT = "tests.scenarios.au.test_x::test_other"
REASON = "ISS-0060: the balances settle it"


def _judge(gate_module: ModuleType, branch: str, head: dict[str, str], declared: dict[str, str]) -> list[str]:
    gate = gate_module.Gate()
    before = {GONE: "passed", KEPT: "passed"}
    regressions = gate_module.judge_regressions(gate, "base", before, head, branch, declared)
    assert regressions == [t for t in before if head.get(t) != "passed"]  # reported either way
    failures: list[str] = gate.failures
    return failures


@pytest.mark.parametrize("branch", ["main", "tests/2026-12-23-uploads"])
def test_a_declared_removal_passes_where_team_1_work_is_judged(gate_module: ModuleType, branch: str) -> None:
    assert _judge(gate_module, branch, {KEPT: "passed"}, {GONE: REASON}) == []


@pytest.mark.parametrize("branch", ["fix/ISS-0001-x", "issues/x", "orchestrator/x"])
def test_no_other_branch_may_remove_a_passing_test(gate_module: ModuleType, branch: str) -> None:
    assert len(_judge(gate_module, branch, {KEPT: "passed"}, {GONE: REASON})) == 1


@pytest.mark.parametrize("branch", ["main", "tests/x"])
@pytest.mark.parametrize("declared", [{}, {"tests.scenarios.au.test_x::test_repeat": REASON}, {KEPT: REASON}])
def test_an_undeclared_removal_fails(gate_module: ModuleType, branch: str, declared: dict[str, str]) -> None:
    failures = _judge(gate_module, branch, {KEPT: "passed"}, declared)
    assert len(failures) == 1 and GONE in failures[0] and "missing" in failures[0]


@pytest.mark.parametrize("status", ["failed", "error", "skipped"])
def test_declaring_a_removal_does_not_excuse_a_test_that_is_still_there(
    gate_module: ModuleType, status: str
) -> None:
    assert len(_judge(gate_module, "main", {KEPT: "passed", GONE: status}, {GONE: REASON})) == 1


def test_only_commits_since_the_base_that_change_tests_declare_removals(
    gate_module: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def git(*args: str) -> str:
        who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
        return subprocess.check_output(["git", *who, *args], cwd=tmp_path, text=True).strip()  # noqa: S603, S607

    def commit(path: str, message: str) -> str:
        _tree(tmp_path, {path: message})
        git("add", "-A")
        git("commit", "-q", "-m", message)
        return git("rev-parse", "HEAD")

    git("init", "-q")
    base = commit("tests/a.py", "old\n\nRemoved-test: t::before_the_base -- reason")
    commit("app/a.py", "fix\n\nRemoved-test: t::by_a_fixer -- reason")
    commit(
        "tests/b.py",
        f"tests: two gone\n\nWhy.\n\nRemoved-test: {GONE} -- {REASON}\nRemoved-test: t::two -- b -- c\n"
        "Removed-test: t::no_reason --\nRemoved-test: t::no_separator\n  Removed-test: t::indented -- reason",
    )
    monkeypatch.setattr(gate_module, "ROOT", tmp_path)
    assert gate_module.declared_removals(base) == {GONE: REASON, "t::two": "b -- c"}
