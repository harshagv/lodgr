"""Settings, read once from the environment (and an optional .env file).

Demo mode needs no configuration at all. Production mode is refused at M0: authentication, roles
and sign-off gates do not exist yet, and pretending otherwise would break non-negotiable 1.
"""

from __future__ import annotations

import math
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_MODEL = "claude-opus-5-5"
MODEL_PROVIDERS = ("none", "recorded", "anthropic")
ANTHROPIC_API_HOST = "api.anthropic.com"

# Health Check overall time budget for one bulk check (ISS-0021). The ceiling keeps a whole check,
# plus one lookup still in flight, well inside the orchestrator's 10-minute task lease
# (app/orchestrator.LEASE), so a slow portal can never get a running check reaped as stale.
HEALTH_CHECK_BUDGET_DEFAULT = 300.0
HEALTH_CHECK_BUDGET_MAX = 540.0


class Mode(StrEnum):
    DEMO = "demo"
    TEST = "test"
    PRODUCTION = "production"


class ConfigError(ValueError):
    """Raised when settings cannot be parsed at all."""


@dataclass(frozen=True)
class Settings:
    mode: Mode
    # Secret-bearing fields are kept out of repr (and so out of str, tracebacks and debug output):
    # the secret key, and the database URL, which may carry a password.
    database_url: str = field(repr=False)
    secret_key: str = field(repr=False)
    host: str
    port: int
    sim_base_url: str
    packs_dir: Path
    model_provider: str
    model_default: str
    model_fixtures_dir: Path
    documents_dir: Path
    # Empty in demo mode means "use var/document.key" (app.documents.resolve_key). Kept out of repr.
    document_key: str = field(repr=False)
    # Seconds one Health Check may spend on lookups; identifiers not looked up by then are unknown.
    health_check_budget_seconds: float

    @property
    def is_production(self) -> bool:
        return self.mode is Mode.PRODUCTION

    def outbound_hosts(self) -> list[str]:
        """Every host this deployment may contact, given its configuration.

        The Trust page is generated from this list, so it must match what the code can reach.
        """
        from app.connectors import CONNECTORS  # local import: connectors import settings

        hosts: set[str] = set()
        if self.mode is not Mode.PRODUCTION:
            hosts.add(_netloc(self.sim_base_url))
        for info in CONNECTORS.values():
            if self.mode is Mode.PRODUCTION and info.verified_live:
                hosts.update(info.hosts)
        if self.model_provider == "anthropic":
            hosts.add(ANTHROPIC_API_HOST)
        return sorted(hosts)


def _netloc(url: str) -> str:
    return urlsplit(url).netloc


def read_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines. Blank lines and # comments are ignored; quotes are stripped."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not key.strip():
            raise ConfigError(f"{path}:{lineno}: expected KEY=VALUE")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build settings from ``env`` (default: .env file overlaid by the process environment)."""
    if env is None:
        merged = read_env_file(ROOT / ".env")
        merged.update(os.environ)
        env = merged

    raw_mode = env.get("LODGR_MODE", "demo").strip().lower()
    try:
        mode = Mode(raw_mode)
    except ValueError as exc:
        raise ConfigError(f"LODGR_MODE must be one of demo, test, production (got {raw_mode!r})") from exc

    default_db = f"sqlite:///{ROOT / 'var' / 'lodgr-demo.db'}"
    database_url = env.get("DATABASE_URL", "").strip() or default_db

    secret_key = env.get("LODGR_SECRET_KEY", "").strip()
    if not secret_key and mode is not Mode.PRODUCTION:
        # Demo and test runs get a throwaway key; production must set one (checked below).
        secret_key = secrets.token_urlsafe(48)

    document_key = env.get("LODGR_DOCUMENT_KEY", "").strip()
    if not document_key and mode is Mode.TEST:
        # Test runs get a throwaway document key; demo keeps one under var/; production must set it.
        document_key = secrets.token_urlsafe(32)

    try:
        port = int(env.get("LODGR_PORT", "8000"))
    except ValueError as exc:
        raise ConfigError("LODGR_PORT must be an integer") from exc

    raw_budget = env.get("LODGR_HEALTH_CHECK_BUDGET_SECONDS", "").strip()
    try:
        health_check_budget = float(raw_budget) if raw_budget else HEALTH_CHECK_BUDGET_DEFAULT
    except ValueError as exc:
        raise ConfigError("LODGR_HEALTH_CHECK_BUDGET_SECONDS must be a number of seconds") from exc

    return Settings(
        mode=mode,
        database_url=database_url,
        secret_key=secret_key,
        host=env.get("LODGR_HOST", "127.0.0.1").strip(),
        port=port,
        sim_base_url=env.get("LODGR_SIM_URL", "http://127.0.0.1:8100").strip().rstrip("/"),
        packs_dir=Path(env.get("LODGR_PACKS_DIR", str(ROOT / "packs"))),
        model_provider=env.get("LODGR_MODEL_PROVIDER", "none").strip().lower(),
        model_default=env.get("LODGR_MODEL", DEFAULT_MODEL).strip(),
        model_fixtures_dir=Path(env.get("LODGR_MODEL_FIXTURES", str(ROOT / "tests" / "fixtures" / "model"))),
        documents_dir=Path(env.get("LODGR_DOCUMENTS_DIR", "").strip() or ROOT / "var" / "documents"),
        document_key=document_key,
        health_check_budget_seconds=health_check_budget,
    )


def check(settings: Settings) -> list[str]:
    """Return every problem with ``settings``; an empty list means the app may start."""
    from app.documents import DocumentKeyError, parse_key  # local import: documents imports settings

    problems: list[str] = []
    if settings.model_provider not in MODEL_PROVIDERS:
        problems.append(
            f"LODGR_MODEL_PROVIDER must be one of {', '.join(MODEL_PROVIDERS)}"
            f" (got {settings.model_provider!r})"
        )
    if settings.model_provider == "anthropic":
        problems.append(
            "LODGR_MODEL_PROVIDER=anthropic is not available yet: the live Claude adapter has not"
            " been built (it needs the security reviewer's sign-off on the anthropic dependency)"
        )
    if not 1 <= settings.port <= 65535:
        problems.append("LODGR_PORT must be between 1 and 65535")
    budget = settings.health_check_budget_seconds
    if not (math.isfinite(budget) and 0 < budget <= HEALTH_CHECK_BUDGET_MAX):
        problems.append(
            f"LODGR_HEALTH_CHECK_BUDGET_SECONDS must be more than 0 and at most {HEALTH_CHECK_BUDGET_MAX:g}"
            f" (got {budget:g})"
        )
    if not settings.packs_dir.is_dir():
        problems.append(f"LODGR_PACKS_DIR does not exist: {settings.packs_dir}")
    if settings.document_key:
        try:
            parse_key(settings.document_key)
        except DocumentKeyError as exc:
            problems.append(str(exc))

    if settings.is_production:
        if not settings.database_url.startswith("postgresql"):
            problems.append("production needs PostgreSQL: set DATABASE_URL=postgresql+psycopg://...")
        if len(settings.secret_key) < 32:
            problems.append("production needs LODGR_SECRET_KEY of at least 32 characters (make env)")
        if not settings.document_key:
            problems.append(
                "production needs LODGR_DOCUMENT_KEY to encrypt documents at rest (make env); it is"
                " never derived from LODGR_SECRET_KEY"
            )
        if settings.host not in ("127.0.0.1", "::1", "localhost"):
            problems.append("LODGR_HOST must be a loopback address; put the HTTPS reverse proxy in front")
        if settings.model_provider == "recorded":
            problems.append("the recorded model provider is for tests only")
        problems.append(
            "production mode is not available at M0: authentication, roles and sign-off gates are"
            " not built yet. Use LODGR_MODE=demo."
        )
    return problems
