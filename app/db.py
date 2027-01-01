"""Database engine and schema setup.

SQLite (demo and unit tests) serialises every transaction with BEGIN IMMEDIATE, so the queue claim
and the audit hash chain stay correct without row locks. PostgreSQL uses FOR UPDATE SKIP LOCKED for
the queue and a transaction-scoped advisory lock for the audit chain.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DB_POOL_SIZE_DEFAULT, DB_POOL_TIMEOUT_DEFAULT

log = logging.getLogger("lodgr.db")

_SQLITE_TIMEOUT = 30.0  # seconds a connection waits for another one's lock on the file
_PG_START_LOCK_KEY = 7_316_075  # arbitrary, fixed: one process at a time sets up the tables (init_db)
# How long init_db waits for a table that others use. Far below PostgreSQL's deadlock_timeout (1 s), so that it
# has given up before a request that waits for it in turn could be ended as part of a deadlock.
_PG_TABLE_WAIT = "200ms"
_PG_LOCK_NOT_AVAILABLE = "55P03"  # SQLSTATE lock_not_available: _PG_TABLE_WAIT is over
_PG_HANGS_AFTER = "30s"  # a start that sends nothing for so long, in the middle, does not go on
_FIRST_WAIT, _LONGEST_WAIT = 1.0, 30.0  # seconds between two tries of init_db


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
        url,
        connect_args={"check_same_thread": False, "timeout": _SQLITE_TIMEOUT},
        hide_parameters=True,
        **pool,
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: Any, _record: Any) -> None:
        # Let SQLAlchemy own transaction boundaries so "begin" below really starts them.
        dbapi_conn.isolation_level = None
        cur = dbapi_conn.cursor()
        _use_wal(cur)
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def _use_wal(cur: sqlite3.Cursor) -> None:
    """Put the file in WAL mode, which it keeps. While processes that start together do this to a new file,
    SQLite answers "database is locked" at once instead of waiting, so the waiting is done here."""
    deadline = time.monotonic() + _SQLITE_TIMEOUT
    while True:
        try:
            cur.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            busy = exc.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY  # without what the extended code adds
            if not busy or time.monotonic() > deadline:
                raise
        time.sleep(0.01)


def is_postgres(session_or_engine: Session | Engine) -> bool:
    bind = session_or_engine.get_bind() if isinstance(session_or_engine, Session) else session_or_engine
    return bind.dialect.name == "postgresql"


# Tables whose rows are never changed or removed once written: the audit log, return versions (an
# approval names an exact version, so its content must stay what was approved), dry runs (review
# and export name the dry run of that exact version), approvals and what ended them (a signed
# record is never rewritten; a reopen adds an invalidation), exports (what was handed to a human
# to upload, and on what approval and dry run), the membership history the four-eyes rule reads,
# document withdrawals with the record of what each result used (app.withdrawals), the record of
# which computation made each result (app.computations), what each return lacked, what each of its drafts noted,
# which files it was told of and what it was made from (app.returns.service), which documents are behind each of its
# figures (app.withdrawals), and when what is in a document is dated (app.returns.later_documents).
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
    "return_notes",
    "return_documents_told",
    "document_dates",
    "return_made_from",
)

_APPEND_ONLY_SQLITE = [
    f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{op.lower()} BEFORE {op} ON {table}
       BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"""
    for table in _APPEND_ONLY
    for op in ("UPDATE", "DELETE")
]

# PostgreSQL: one function for all these tables, and a trigger on each (_guard). The catalog keeps the text
# between the $$ as it is written here.
_PG_GUARD = """
       BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END; """
_PG_CREATE_GUARD = f"""CREATE OR REPLACE FUNCTION lodgr_audit_append_only() RETURNS trigger
       AS $${_PG_GUARD}$$ LANGUAGE plpgsql"""
_PG_GUARD_IN_PLACE = text(
    """SELECT count(*) FROM pg_proc p JOIN pg_language l ON l.oid = p.prolang
       WHERE p.oid = to_regprocedure('lodgr_audit_append_only()') AND l.lanname = 'plpgsql'
         AND p.prosrc = :guard"""
)
# The tables whose trigger is as _guard makes it: it runs that function, is switched on, BEFORE UPDATE OR DELETE
# FOR EACH ROW (tgtype 27 = 2 + 16 + 8 + 1), without a WHEN and for every column. Columns of the catalog, not
# pg_get_triggerdef: how that words a trigger is up to the PostgreSQL version.
_PG_GUARDED_TABLES = text(
    """SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
       WHERE pg_table_is_visible(c.oid) AND t.tgname = c.relname || '_append_only'
         AND t.tgfoid = to_regprocedure('lodgr_audit_append_only()') AND t.tgenabled = 'O'
         AND t.tgtype = 27 AND t.tgqual IS NULL AND t.tgattr::text = ''"""
)

# Indexes that came after their table: a database from before has the table without them.
_LATER_INDEXES = (("audit_events", "ix_audit_events_subject"),)


def init_db(engine: Engine) -> None:
    """Create the tables, append-only guards and indexes that are missing, put right a guard that is switched
    off or of another definition (PostgreSQL), fill in what a table added since a database was created needs
    from existing rows, and put right the membership keys an earlier version stored.

    Any number of processes may call it at once, and while others work (ISS-0075): one after the other, each
    does what is still to be done. Where that is nothing, it changes nothing and, on PostgreSQL, waits for no
    request and keeps none waiting; on SQLite it takes its turn to write, like every transaction. A process
    that ends in the middle leaves no new table without its guard."""
    for step in _in_turn(engine, _create_what_is_missing):
        _in_turn(engine, step)


def take_turn(session: Session) -> None:
    """Until this transaction ends, no other process sets up the tables (``init_db``) or the demo firm; one that
    wants to waits. A process that hangs meanwhile loses its transaction, and so its turn. (On SQLite every
    transaction has the database to itself.)"""
    if is_postgres(session):
        session.execute(text(f"SET LOCAL idle_in_transaction_session_timeout = '{_PG_HANGS_AFTER}'"))
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _PG_START_LOCK_KEY})


def _in_turn[T](engine: Engine, step: Callable[[Session], T]) -> T:
    """``step`` in a transaction of its own, once it is this process's turn.

    On PostgreSQL a new table locks the tables it refers to against writers, and a new trigger or index its
    own. If one is not free within ``_PG_TABLE_WAIT``, everything is let go, so that the others can go on, and
    tried again later, for as long as it takes."""
    wait = _FIRST_WAIT
    while True:
        try:
            with Session(engine) as session, session.begin():
                take_turn(session)
                if is_postgres(session):
                    session.execute(text(f"SET LOCAL lock_timeout = '{_PG_TABLE_WAIT}'"))
                return step(session)
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) != _PG_LOCK_NOT_AVAILABLE:
                raise
        log.warning("cannot set up the tables while others use them; next try in %g s", wait)
        time.sleep(wait)
        wait = min(2 * wait, _LONGEST_WAIT)


def _create_what_is_missing(session: Session) -> list[Callable[[Session], None]]:
    """Everything ``init_db`` does but this: where a table was there without its guard or an index, the step that
    makes it is returned, for a transaction of its own. Holding one table while it waits for the next, a start
    would keep the very request waiting that has the next."""
    from app import models  # noqa: F401  (registers the tables on Base.metadata)
    from app.identity import backfill_membership_holders  # identity imports this module

    conn = session.connection()
    there = inspect(conn).get_table_names()
    Base.metadata.create_all(conn)
    unguarded: list[str] = []
    if is_postgres(session):
        if not session.scalar(_PG_GUARD_IN_PLACE, {"guard": _PG_GUARD}):
            session.execute(text(_PG_CREATE_GUARD))
        guarded = set(session.scalars(_PG_GUARDED_TABLES))
        unguarded = [table for table in _APPEND_ONLY if table not in guarded]
        for table in unguarded:
            if table not in there:
                _guard(session, table)
    else:
        for stmt in _APPEND_ONLY_SQLITE:
            session.execute(text(stmt))
    backfill_membership_holders(session)  # users from before ISS-0035, keys from before ISS-0130
    steps: list[Callable[[Session], None]] = [partial(_guard, table=t) for t in unguarded if t in there]
    indexes = inspect(conn)
    steps += [partial(_index, table=t, name=n) for t, n in _LATER_INDEXES if not indexes.has_index(t, n)]
    return steps


def _guard(session: Session, table: str) -> None:
    session.execute(text(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}"))
    session.execute(
        text(
            f"""CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}
       FOR EACH ROW EXECUTE FUNCTION lodgr_audit_append_only()"""
        )
    )


def _index(session: Session, table: str, name: str) -> None:
    """Make the index, unless another process has made it since. Meanwhile PostgreSQL lets everybody read the
    table, and whoever writes to it waits: some 3 seconds for a log of a million events (ISS-0133)."""
    for index in Base.metadata.tables[table].indexes:
        if index.name == name:
            index.create(session.connection(), checkfirst=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)
