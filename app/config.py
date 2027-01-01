"""Settings, read once from the environment (and an optional .env file).

Demo mode needs no configuration at all. Production mode is refused (``check``). Sign-in, roles and sign-off
gates are built, but the rules in packs/ are not verified and no connector works outside the simulator, so it
would refuse every return, calendar and lookup. And only the demo's seed makes a firm and its clients.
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

# Request capacity (ISS-0051). A request holds at most one database connection and one worker thread
# at a time, so admitting at most API_MAX_REQUESTS requests, no more than the pool's connections and
# fewer than the worker threads, means an admitted request never waits for a connection and the
# requests holding a connection or a lock can always get a thread to finish (app/admission.py).
DB_POOL_SIZE_DEFAULT = 20
DB_POOL_TIMEOUT_DEFAULT = 10.0
API_THREADS_DEFAULT = 40  # anyio's own default
API_MAX_REQUESTS_DEFAULT = 20
API_MAX_REQUESTS_PER_USER_DEFAULT = 8
API_ADMISSION_WAIT_DEFAULT = 5.0
# Requests that hold no turn yet must not be able to keep others from one (ISS-0053): a request's
# body must arrive within LODGR_API_BODY_TIMEOUT_SECONDS (an upload's: each part within that of the
# previous one), else 408; and callers not yet identified as a user (an unknown token, the tenant
# header, no credentials) hold at most LODGR_API_MAX_UNIDENTIFIED_REQUESTS turns together, by
# default half of LODGR_API_MAX_REQUESTS, always fewer, so a known user's request finds a turn.
API_BODY_TIMEOUT_DEFAULT = 10.0
# The most bytes a request body may have (ISS-0054), on every route but the document upload, which
# has its own cap (app.api): about 25x the largest legitimate JSON body (a Health Check of 1,000
# identifiers, about 40 KB), and nginx's default client_max_body_size. Over it: 413, nothing done.
API_MAX_BODY_BYTES_DEFAULT = 1024 * 1024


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
    # Request capacity (ISS-0051, module constants above): the database connections one process may
    # hold, how long a request waits for one (then 503), the API's worker threads, how many requests
    # it serves at once, how many of them one user (or token, or caller) may have, and how long a
    # request beyond the global number waits, holding nothing, for its turn (then 503). ISS-0053: how
    # many of the requests served at once may be of callers not yet identified as a user, and how
    # long a request's body may take to arrive (then 408). ISS-0054: how large a request's body may
    # be (then 413), except a document upload's.
    db_pool_size: int
    db_pool_timeout_seconds: float
    api_threads: int
    api_max_requests: int
    api_max_requests_per_user: int
    api_admission_wait_seconds: float
    api_max_unidentified_requests: int
    api_body_timeout_seconds: float
    api_max_body_bytes: int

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


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError as exc:
        raise ConfigError(f"{name} must be a whole number") from exc


def _seconds(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number of seconds") from exc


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

    health_check_budget = _seconds(env, "LODGR_HEALTH_CHECK_BUDGET_SECONDS", HEALTH_CHECK_BUDGET_DEFAULT)
    api_max_requests = _int(env, "LODGR_API_MAX_REQUESTS", API_MAX_REQUESTS_DEFAULT)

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
        db_pool_size=_int(env, "LODGR_DB_POOL_SIZE", DB_POOL_SIZE_DEFAULT),
        db_pool_timeout_seconds=_seconds(env, "LODGR_DB_POOL_TIMEOUT_SECONDS", DB_POOL_TIMEOUT_DEFAULT),
        api_threads=_int(env, "LODGR_API_THREADS", API_THREADS_DEFAULT),
        api_max_requests=api_max_requests,
        api_max_requests_per_user=_int(
            env, "LODGR_API_MAX_REQUESTS_PER_USER", API_MAX_REQUESTS_PER_USER_DEFAULT
        ),
        api_admission_wait_seconds=_seconds(
            env, "LODGR_API_ADMISSION_WAIT_SECONDS", API_ADMISSION_WAIT_DEFAULT
        ),
        api_max_unidentified_requests=_int(env, "LODGR_API_MAX_UNIDENTIFIED_REQUESTS", api_max_requests // 2),
        api_body_timeout_seconds=_seconds(env, "LODGR_API_BODY_TIMEOUT_SECONDS", API_BODY_TIMEOUT_DEFAULT),
        api_max_body_bytes=_int(env, "LODGR_API_MAX_BODY_BYTES", API_MAX_BODY_BYTES_DEFAULT),
    )


def capacity_problems(settings: Settings) -> list[str]:
    """What is wrong with the request-capacity settings (ISS-0051): each must be positive, and the
    caps must fit inside the pool and the worker threads, or the API could again hold every thread
    waiting for a connection, or every connection waiting for a thread; and (ISS-0053) callers not
    yet identified as a user must leave at least one turn to known users; (ISS-0054) a request body
    may have at least one byte."""
    s = settings
    problems = [
        f"{name} must be at least {least} (got {value})"
        for name, value, least in (
            ("LODGR_DB_POOL_SIZE", s.db_pool_size, 1),
            ("LODGR_API_THREADS", s.api_threads, 2),
            ("LODGR_API_MAX_REQUESTS", s.api_max_requests, 1),
            ("LODGR_API_MAX_REQUESTS_PER_USER", s.api_max_requests_per_user, 1),
            ("LODGR_API_MAX_BODY_BYTES", s.api_max_body_bytes, 1),
        )
        if value < least
    ]
    if not (math.isfinite(s.db_pool_timeout_seconds) and s.db_pool_timeout_seconds > 0):
        problems.append(
            f"LODGR_DB_POOL_TIMEOUT_SECONDS must be more than 0 (got {s.db_pool_timeout_seconds:g})"
        )
    if not (math.isfinite(s.api_admission_wait_seconds) and s.api_admission_wait_seconds >= 0):
        problems.append(
            f"LODGR_API_ADMISSION_WAIT_SECONDS must be 0 or more (got {s.api_admission_wait_seconds:g})"
        )
    if not (math.isfinite(s.api_body_timeout_seconds) and s.api_body_timeout_seconds > 0):
        problems.append(
            f"LODGR_API_BODY_TIMEOUT_SECONDS must be more than 0 (got {s.api_body_timeout_seconds:g})"
        )
    if not 1 <= s.api_max_unidentified_requests < s.api_max_requests:
        problems.append(
            f"LODGR_API_MAX_UNIDENTIFIED_REQUESTS ({s.api_max_unidentified_requests}) must be at least 1"
            f" and less than LODGR_API_MAX_REQUESTS ({s.api_max_requests}): callers not yet identified"
            " as a user must not take every turn (so LODGR_API_MAX_REQUESTS must be at least 2)"
        )
    if s.api_max_requests_per_user > s.api_max_requests:
        problems.append(
            f"LODGR_API_MAX_REQUESTS_PER_USER ({s.api_max_requests_per_user}) must not exceed"
            f" LODGR_API_MAX_REQUESTS ({s.api_max_requests})"
        )
    if s.api_max_requests > s.db_pool_size:
        problems.append(
            f"LODGR_API_MAX_REQUESTS ({s.api_max_requests}) must not exceed LODGR_DB_POOL_SIZE"
            f" ({s.db_pool_size}): every request admitted must be able to hold a connection at once"
        )
    if s.api_max_requests >= s.api_threads:
        problems.append(
            f"LODGR_API_MAX_REQUESTS ({s.api_max_requests}) must be less than LODGR_API_THREADS"
            f" ({s.api_threads}): a request holding a connection or a lock must always find a free thread"
        )
    return problems


def pack_problems(packs_dir: Path) -> list[str]:
    """What is wrong with the rule files (ISS-0162): of each country the first fault, with the name of the file or folder.
    Lodgr reads them each time it needs a rule, so without this a fault is first met by whoever saves a client's profile.

    A deployment for one country need not have the folder of the other."""
    from app.rules_engine import PackError, load_pack  # local imports: only a start needs them
    from app.task_types import Jurisdiction

    countries = [country.value for country in Jurisdiction]
    problems, missing = [], []
    for country in countries:
        folder = packs_dir / country
        try:
            folder.lstat()  # a link that leads to nothing is not the same as no folder: load_pack() refuses it
            load_pack(packs_dir, country)
        except PackError as exc:
            problems.append(f"LODGR_PACKS_DIR {packs_dir} cannot be used: {exc}")
        except (FileNotFoundError, NotADirectoryError):
            missing.append(country)
        except OSError as exc:
            # Most likely a folder on the way is closed to Lodgr. It is the last one that can still be seen (ISS-0173).
            seen = next(path for path in folder.parents if os.path.lexists(path))
            return [f"LODGR_PACKS_DIR {packs_dir} cannot be used: {seen}: {type(exc).__name__}: {exc}"]
    if missing == countries:
        if not packs_dir.is_dir():
            return [f"LODGR_PACKS_DIR does not exist: {packs_dir}"]
        return [f"LODGR_PACKS_DIR has no folder of a country ({', '.join(countries)}): {packs_dir}"]
    return problems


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
    problems.extend(capacity_problems(settings))
    problems.extend(pack_problems(settings.packs_dir))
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
            "production mode is not available yet: the rules in packs/ still have to be verified by a"
            " practising CA or CPA, no connector works outside the simulator, and there is no way to add"
            " a firm or a client. Use LODGR_MODE=demo."
        )
    return problems
