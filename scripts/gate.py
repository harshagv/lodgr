"""The deterministic merge gate: `make gate [BASE=main]`.

Steps (any failure fails the gate):
  roles      branch role may only touch its own paths; no new skip/xfail markers anywhere
  build      ruff, mypy --strict, unit/ and tests/ collected together (catches duplicate test
             module names that separate runs miss), unit tests, 100% rules-engine branch coverage
  issues     issue files are well-formed (scripts/issues_lint.py)
  rules      every pack rule loads, cites an https source, has its fixture
  deps       pip-audit on requirements.txt (needs network; --offline skips it and says so)
  accuracy   acceptance suite on HEAD (and on BASE when given): no test that passes on BASE may
             fail on HEAD, nor disappear unless Team 1 declares it in the commit that removes it:
             a line "Removed-test: <test id> -- <reason>"

Gate steps 2 and 3 of CLAUDE.md (code-review and security agents) run outside this script; see
agents/reviewers/.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
RESULTS = ROOT / "results"

# What each branch role may change. Patterns are fnmatch globs on repo-relative paths.
ROLE_ALLOWED: dict[str, list[str]] = {
    "tests": ["tests/*", "packs/*", "issues/*"],
    "issues": ["issues/*"],
}
FIXER_FORBIDDEN = ["tests/*", "packs/*", "agents/*", "scripts/gate.py", ".github/*", "pyproject.toml"]
SKIP_MARKERS = re.compile(
    r"pytest\.mark\.(skip|skipif|xfail)|pytest\.(skip|xfail|importorskip)\(|unittest\.skip|"
    r"__test__\s*=\s*False|--deselect|collect_ignore"
)

# A passing test that Team 1 removes or replaces on purpose, declared in the commit message.
REMOVED_TEST = re.compile(r"^Removed-test: (\S.*?) -- (\S.*)$", re.MULTILINE)


@dataclass
class Gate:
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def fail(self, step: str, message: str) -> None:
        self.failures.append(f"[{step}] {message}")
        print(f"  FAIL {message}", flush=True)

    def note(self, step: str, message: str) -> None:
        self.notes.append(f"[{step}] {message}")
        print(f"  note {message}", flush=True)


def run(
    cmd: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None, log: Path | None = None
) -> int:
    """Run ``cmd`` and return its exit code; what it prints goes to ``log`` when one is given."""
    print(f"$ {' '.join(cmd)}", flush=True)
    if log is None:
        return subprocess.call(cmd, cwd=cwd, env=env)  # noqa: S603 - fixed argv, no shell
    with log.open("wb") as output:
        return subprocess.call(  # noqa: S603 - fixed argv, no shell
            cmd, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT
        )


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()  # noqa: S603, S607


def branch_name() -> str:
    return os.environ.get("GITHUB_HEAD_REF") or git("rev-parse", "--abbrev-ref", "HEAD")


def role_for(branch: str) -> tuple[str, str | None]:
    """(role, issue id for fixers)."""
    if branch.startswith("fix/"):
        m = re.match(r"fix/(ISS-\d{4,})", branch)
        return "fixer", m.group(1) if m else None
    if branch.startswith("tests/"):
        return "tests", None
    if branch.startswith("issues/"):
        return "issues", None
    return "orchestrator", None


def step_roles(gate: Gate, base: str) -> None:
    print("\n== roles: who may change what", flush=True)
    branch = branch_name()
    role, issue = role_for(branch)
    changed = [p for p in git("diff", "--name-only", f"{base}...HEAD").splitlines() if p]
    print(f"  branch {branch} -> role {role}; {len(changed)} changed file(s)")
    for path in changed:
        if role == "fixer":
            if any(fnmatch(path, pat) for pat in FIXER_FORBIDDEN):
                gate.fail("roles", f"fixers may not change {path}")
            elif path.startswith("issues/") and (issue is None or Path(path).stem != issue):
                gate.fail("roles", f"fixer branch may only edit its own issue file, not {path}")
        elif role in ROLE_ALLOWED and not any(fnmatch(path, p) for p in ROLE_ALLOWED[role]):
            gate.fail("roles", f"{role} branches may not change {path}")
    if role == "fixer" and issue is None:
        gate.fail("roles", f"fixer branch {branch!r} must be named fix/ISS-NNNN-<slug>")

    diff = git(
        "diff", "-U0", f"{base}...HEAD", "--", "*.py", "*.toml", "*.cfg", "*.ini", ":(exclude)scripts/gate.py"
    )
    for line in diff.splitlines():
        if line.startswith("+") and not line.startswith("+++") and SKIP_MARKERS.search(line):
            gate.fail("roles", f"new skip/xfail/deselect marker: {line[1:].strip()[:120]}")


def collect_together(gate: Gate, paths: tuple[str, ...] = ("unit", "tests"), cwd: Path = ROOT) -> None:
    """Collect every test tree in one pytest run.

    The gate runs unit/ and acceptance separately, so two test modules with the same basename
    (e.g. unit/test_x.py and tests/canaries/test_x.py) pass each run alone yet break a combined
    `pytest unit tests` with "import file mismatch". Collecting them together catches that and
    any other cross-tree collection error.
    """
    cmd = [PY, "-m", "pytest", *paths, "--collect-only", "-q", "-p", "no:cacheprovider"]
    print(f"$ {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)  # noqa: S603
    lines = proc.stdout.splitlines()
    if proc.returncode == 0:
        print(f"  {lines[-1] if lines else 'collected'}", flush=True)
        return
    print(proc.stdout + proc.stderr, flush=True)
    gate.fail("build", f"collecting {' + '.join(paths)} together failed (duplicate test module names?)")


def step_build(gate: Gate) -> None:
    print("\n== build: lint, types, collection, unit tests, rules-engine coverage", flush=True)
    checks = [
        ("ruff", [PY, "-m", "ruff", "check", "."]),
        ("ruff-format", [PY, "-m", "ruff", "format", "--check", "."]),
        ("mypy", [PY, "-m", "mypy"]),
    ]
    for name, cmd in checks:
        if run(cmd) != 0:
            gate.fail("build", f"{name} failed")
    collect_together(gate)
    checks = [
        ("unit", [PY, "-m", "pytest", "unit", "-q", "-p", "no:cacheprovider"]),
        (
            "rules-coverage",
            [
                PY,
                "-m",
                "pytest",
                "unit/test_rules_engine.py",
                "-q",
                "-p",
                "no:cacheprovider",
                "--cov=app.rules_engine",
                "--cov-branch",
                "--cov-report=term-missing",
                "--cov-fail-under=100",
            ],
        ),
    ]
    for name, cmd in checks:
        if run(cmd) != 0:
            gate.fail("build", f"{name} failed")


def step_issues(gate: Gate) -> None:
    print("\n== issues: issue files well-formed", flush=True)
    if run([PY, "scripts/issues_lint.py"]) != 0:
        gate.fail("issues", "issue lint failed")


def step_rules(gate: Gate) -> None:
    print("\n== rules: pack check", flush=True)
    if run([PY, "-m", "app.rules_engine.lint"]) != 0:
        gate.fail("rules", "rules check failed")


def step_deps(gate: Gate, offline: bool) -> None:
    print("\n== deps: dependency audit", flush=True)
    if offline:
        gate.note("deps", "pip-audit skipped (--offline); CI runs it")
        return
    if run([PY, "-m", "pip_audit", "-r", "requirements.txt", "--progress-spinner", "off"]) != 0:
        gate.fail("deps", "pip-audit reported vulnerable or unresolvable dependencies")


def run_acceptance(
    tree: Path, out: Path, *, environ: Mapping[str, str] | None = None, log: Path | None = None
) -> dict[str, str]:
    """Run tests/ in ``tree``; return {test id: passed|failed|error|skipped}. ``environ`` replaces this
    process's environment, and ``log`` receives what pytest prints (scripts/acceptance_postgres.py)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    if not (tree / "tests").is_dir():
        return {}
    inherited = os.environ if environ is None else environ
    env = {**inherited, "LODGR_MODE": "test", "PYTHONDONTWRITEBYTECODE": "1"}
    code = run(
        [
            PY,
            "-m",
            "pytest",
            "tests",
            "-q",
            "-p",
            "no:cacheprovider",
            "--continue-on-collection-errors",
            f"--junitxml={out}",
        ],
        cwd=tree,
        env=env,
        log=log,
    )
    if code not in (0, 1, 5) and not out.exists():
        raise RuntimeError(f"acceptance run in {tree} crashed (pytest exit {code})")
    if not out.exists():
        return {}
    results: dict[str, str] = {}
    for case in ET.parse(out).getroot().iter("testcase"):  # noqa: S314 - our own junit file
        test_id = f"{case.get('classname')}::{case.get('name')}"
        status = "passed"
        for child in case:
            if child.tag in ("failure", "error", "skipped"):
                status = {"failure": "failed"}.get(child.tag, child.tag)
        results[test_id] = status
    return results


def declared_removals(base: str) -> dict[str, str]:
    """{test id: reason} from the messages of the commits since ``base`` that change tests/. Only
    those: a fixer's commit cannot change tests/, so it cannot declare a removal either."""
    messages = git("log", "--format=%B", f"{base}..HEAD", "--", "tests")
    return {m[1]: m[2].strip() for m in REMOVED_TEST.finditer(messages)}


def judge_regressions(
    gate: Gate, base: str, before: dict[str, str], head: dict[str, str], branch: str, declared: dict[str, str]
) -> list[str]:
    """Every test that passes on ``base`` and not on HEAD; each fails the gate, except one that is gone
    and declared, on a tests/ branch or on main (where CI sees the same commits after the merge)."""
    may_remove = branch == "main" or role_for(branch)[0] == "tests"
    regressions = [t for t, s in before.items() if s == "passed" and head.get(t) != "passed"]
    for test_id in regressions:
        if test_id in head:
            gate.fail("accuracy", f"regression: {test_id} passed on {base}, now {head[test_id]}")
        elif may_remove and test_id in declared:
            gate.note("accuracy", f"passing test removed: {test_id}: {declared[test_id]}")
        else:
            gate.fail("accuracy", f"regression: {test_id} passed on {base}, now missing")
            if may_remove:
                print(f"       if on purpose, its commit must say: Removed-test: {test_id} -- <reason>")
    return regressions


def step_accuracy(gate: Gate, base: str | None) -> dict[str, object]:
    print("\n== accuracy: acceptance suite, regressions against base", flush=True)
    head = run_acceptance(ROOT, RESULTS / "acceptance.xml")
    summary: dict[str, object] = {
        "head": {s: sum(1 for v in head.values() if v == s) for s in ("passed", "failed", "error", "skipped")}
    }
    skipped = [t for t, s in head.items() if s == "skipped"]
    if skipped:
        gate.fail("accuracy", f"{len(skipped)} acceptance test(s) skipped; skips are not allowed")
    if base is None:
        gate.note("accuracy", "no BASE given: regression comparison not run")
        return summary
    tmp = Path(tempfile.mkdtemp(prefix="lodgr-base-"))
    worktree = tmp / "base"
    try:
        git("worktree", "add", "--detach", str(worktree), base)
        before = run_acceptance(worktree, tmp / "acceptance-base.xml")
    finally:
        subprocess.call(["git", "worktree", "remove", "--force", str(worktree)], cwd=ROOT)  # noqa: S603, S607
        shutil.rmtree(tmp, ignore_errors=True)
    regressions = judge_regressions(gate, base, before, head, branch_name(), declared_removals(base))
    newly = [t for t, s in head.items() if s == "passed" and before.get(t) != "passed"]
    summary["base"] = {
        s: sum(1 for v in before.values() if v == s) for s in ("passed", "failed", "error", "skipped")
    }
    summary["newly_passing"] = newly
    summary["regressions"] = regressions
    print(f"  base: {summary['base']}  head: {summary['head']}  newly passing: {len(newly)}")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base", help="git ref to compare against (e.g. origin/main)")
    parser.add_argument("--offline", action="store_true", help="skip the networked pip-audit step")
    args = parser.parse_args(argv)

    gate = Gate()
    if args.base:
        step_roles(gate, args.base)
    else:
        gate.note("roles", "no BASE given: role and skip-marker checks not run")
    step_build(gate)
    step_issues(gate)
    step_rules(gate)
    step_deps(gate, args.offline)
    accuracy = step_accuracy(gate, args.base)

    RESULTS.mkdir(exist_ok=True)
    report = {
        "base": args.base,
        "passed": not gate.failures,
        "failures": gate.failures,
        "notes": gate.notes,
        "accuracy": accuracy,
    }
    (RESULTS / "gate.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("\n== gate:", "PASS" if not gate.failures else f"FAIL ({len(gate.failures)})")
    for line in gate.failures + gate.notes:
        print(f"  {line}")
    print("Reviewer agents (code review, security, accuracy) run separately: agents/reviewers/.")
    return 0 if not gate.failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
