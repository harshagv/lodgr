"""Database engine and schema setup.

SQLite (demo and unit tests) serialises every transaction with BEGIN IMMEDIATE, so the queue claim
and the audit hash chain stay correct without row locks. PostgreSQL uses FOR UPDATE SKIP LOCKED for
the queue and a transaction-scoped advisory lock for the audit chain.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DB_POOL_SIZE_DEFAULT, DB_POOL_TIMEOUT_DEFAULT


class Base(DeclarativeBase):
    pass


def make_engine(
    url: str, *, pool_size: int = DB_POOL_SIZE_DEFAULT, pool_timeout: float = DB_POOL_TIMEOUT_DEFAULT
) -> Engine:
    """An engine whose pool holds at most ``pool_size`` connections (no overflow) and whose checkout
    waits ``pool_timeout`` seconds before raising ``sqlalchemy.exc.TimeoutError`` (the API answers
    503). The API admits no more requests than that at once (ISS-0051, app/admission.py). A statement's
    values stay out of its errors and so out of every log (``hide_parameters``, ISS-0068)."""
    parsed = make_url(url)
    pool: dict[str, Any] = {"pool_size": pool_size, "max_overflow": 0, "pool_timeout": pool_timeout}
    if parsed.get_backend_name() != "sqlite":
        return create_engine(url, pool_pre_ping=True, hide_parameters=True, **pool)

    if parsed.database and parsed.database != ":memory:":
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    else:
        pool = {}  # an in-memory database has one connection per thread (SingletonThreadPool), no pool
    engine = create_engine(
        url, connect_args={"check_same_thread": False, "timeout": 30}, hide_parameters=True, **pool
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: Any, _record: Any) -> None:
        # Let SQLAlchemy own transaction boundaries so "begin" below really starts them.
        dbapi_conn.isolation_level = None
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def is_postgres(session_or_engine: Session | Engine) -> bool:
    bind = session_or_engine.get_bind() if isinstance(session_or_engine, Session) else session_or_engine
    return bind.dialect.name == "postgresql"


# Tables whose rows are never changed or removed once written: the audit log, return versions (an
# approval names an exact version, so its content must stay what was approved), dry runs (review
# and export name the dry run of that exact version), approvals and what ended them (a signed
# record is never rewritten; a reopen adds an invalidation), exports (what was handed to a human
# to upload, and on what approval and dry run), the membership history the four-eyes rule reads,
# document withdrawals with the record of what each result used (app.withdrawals), the record of
# which computation made each result (app.computations), what each return lacked (app.returns.service), and
# which documents are behind each of its figures (app.withdrawals).
_APPEND_ONLY = (
    "audit_events",
    "return_versions",
    "return_dry_runs",
    "return_approvals",
    "return_reopenings",
    "return_approval_invalidations",
    "return_exports",
    "user_memberships",
    "document_withdrawals",
    "task_documents_used",
    "return_documents_used",
    "task_computations",
    "return_computations",
    "return_missing",
    "return_figure_documents",
)

_APPEND_ONLY_SQLITE = [
    f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{op.lower()} BEFORE {op} ON {table}
       BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"""
    for table in _APPEND_ONLY
    for op in ("UPDATE", "DELETE")
]

_APPEND_ONLY_POSTGRES = [
    """CREATE OR REPLACE FUNCTION lodgr_audit_append_only() RETURNS trigger AS $$
       BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END; $$ LANGUAGE plpgsql""",
    *(
        stmt
        for table in _APPEND_ONLY
        for stmt in (
            f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}",
            f"""CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}
       FOR EACH ROW EXECUTE FUNCTION lodgr_audit_append_only()""",
        )
    ),
]


def init_db(engine: Engine) -> None:
    """Create tables and the append-only guard on the audit log, and fill in what a table added
    since a database was created needs from existing rows. Safe to call repeatedly."""
    from app import models  # noqa: F401  (registers the tables on Base.metadata)
    from app.identity import backfill_membership_holders  # identity imports this module

    Base.metadata.create_all(engine)
    statements = _APPEND_ONLY_POSTGRES if engine.dialect.name == "postgresql" else _APPEND_ONLY_SQLITE
    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
    with Session(engine) as session, session.begin():
        backfill_membership_holders(session)  # ISS-0035: users created before membership_holders


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)
