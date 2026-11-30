"""Check every file in issues/open and issues/resolved against the issue format in CLAUDE.md."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = (
    "id",
    "title",
    "kind",
    "failing_tests",
    "expected",
    "actual",
    "suspected_root_cause",
    "related",
    "severity",
    "claimed_by",
)
OPTIONAL = (
    "attempts",
    "needs_human",
    "resolved_on",
    "resolved_by_commit",
    "resolution",
    "notes",
    "milestone",
    "test_dispute_of",
)
ID = re.compile(r"^ISS-\d{4,}$")


def lint_issue(path: Path, data: Any) -> list[str]:
    where = path.relative_to(ROOT).as_posix()
    if not isinstance(data, dict):
        return [f"{where}: not a YAML mapping"]
    problems = [f"{where}: missing field {k!r}" for k in REQUIRED if k not in data]
    problems += [f"{where}: unknown field {k!r}" for k in data if k not in REQUIRED + OPTIONAL]
    issue_id = data.get("id")
    if not isinstance(issue_id, str) or not ID.match(issue_id):
        problems.append(f"{where}: id must look like ISS-0001")
    elif path.stem != issue_id:
        problems.append(f"{where}: file name must be {issue_id}.yaml")
    if data.get("kind") not in ("bug", "feature", "test-dispute"):
        problems.append(f"{where}: kind must be bug, feature or test-dispute")
    if data.get("severity") not in ("high", "medium", "low"):
        problems.append(f"{where}: severity must be high, medium or low")
    tests = data.get("failing_tests")
    if not isinstance(tests, list) or not tests or not all(isinstance(t, str) for t in tests):
        problems.append(f"{where}: failing_tests must be a non-empty list of test ids")
    related = data.get("related")
    if not isinstance(related, list) or not all(isinstance(r, str) and ID.match(r) for r in related):
        problems.append(f"{where}: related must be a list of issue ids (may be empty)")
    if path.parent.name == "resolved" and not data.get("resolved_on"):
        problems.append(f"{where}: resolved issues need resolved_on")
    attempts = data.get("attempts", [])
    if not isinstance(attempts, list):
        problems.append(f"{where}: attempts must be a list")
    return problems


def main() -> int:
    problems: list[str] = []
    seen: dict[str, Path] = {}
    for folder in ("open", "resolved"):
        for path in sorted((ROOT / "issues" / folder).glob("*")):
            if path.name.startswith("."):
                continue
            if path.suffix != ".yaml":
                problems.append(f"{path.relative_to(ROOT)}: issue files must end in .yaml")
                continue
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
            except yaml.YAMLError as exc:
                problems.append(f"{path.relative_to(ROOT)}: invalid YAML: {exc}")
                continue
            problems += lint_issue(path, data)
            if isinstance(data, dict) and isinstance(data.get("id"), str):
                if data["id"] in seen:
                    problems.append(
                        f"{path.relative_to(ROOT)}: duplicate id, also in "
                        f"{seen[data['id']].relative_to(ROOT)}"
                    )
                seen[data["id"]] = path
    for problem in problems:
        print(f"issues-lint: {problem}", file=sys.stderr)
    print(f"issues-lint: {len(seen)} issue(s), {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
