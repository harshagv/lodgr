"""Merge-gate step 5 (pack part): every rule loads, cites an https source and has its fixture.

Usage: python -m app.rules_engine.lint [--production]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import ROOT
from app.rules_engine.loader import PackError, load_pack


def lint(root: Path, *, production: bool) -> list[str]:
    problems: list[str] = []
    for jurisdiction in ("in", "au"):
        try:
            pack = load_pack(root / "packs", jurisdiction)
        except PackError as exc:
            problems.append(str(exc))
            continue
        for rule in pack.rules:
            where = f"{rule.id} (effective {rule.effective_from})"
            if not (root / rule.fixtures).is_file():
                problems.append(f"{where}: fixture {rule.fixtures} does not exist")
            if production and not rule.verified:
                problems.append(f"{where}: not verified by a named human (verified_on is null)")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--production", action="store_true", help="also require verified_on on every rule")
    args = parser.parse_args(argv)
    problems = lint(ROOT, production=args.production)
    for problem in problems:
        print(f"rules-check: {problem}", file=sys.stderr)
    if not problems:
        print("rules-check: ok")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
