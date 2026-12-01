"""Create .env from .env.example with fresh secrets. Refuses to overwrite an existing .env."""

from __future__ import annotations

import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Values are secrets.token_urlsafe(n): LODGR_DOCUMENT_KEY is 32 random bytes (app/documents.py).
GENERATED = {"LODGR_SECRET_KEY": 48, "LODGR_DOCUMENT_KEY": 32, "POSTGRES_PASSWORD": 24}


def main() -> int:
    target = ROOT / ".env"
    if target.exists():
        print(".env already exists; not overwriting it. Delete it first to regenerate.", file=sys.stderr)
        return 1
    lines = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and key in GENERATED and not value:
            line = f"{key}={secrets.token_urlsafe(GENERATED[key])}"
        lines.append(line)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    target.chmod(0o600)
    print("wrote .env (mode 600) with generated LODGR_SECRET_KEY, LODGR_DOCUMENT_KEY and POSTGRES_PASSWORD")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
