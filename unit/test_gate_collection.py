"""The merge gate collects unit/ and tests/ together, so duplicate test module names fail it.

Regression for the ISS-0032 review: unit/test_client_scoping.py and
tests/canaries/test_client_scoping.py each passed alone but broke `pytest unit tests`.
"""

from __future__ import annotations

import importlib.util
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
