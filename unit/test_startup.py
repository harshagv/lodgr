"""Every process of Lodgr begins with ``init_db``: together with others, beside others at work, on a database that
has everything, nothing or something in between (ISS-0075). None of them ends another or itself, nothing is
touched that is as it should be, and no table is left without its guard, or without an index that came after it
(ISS-0133).

What overlaps is made to: a start stops in the middle until the test lets it go on, or the test holds what a
request would hold. ``init_db``'s waits between two tries do not last, and what others do meanwhile happens in
them. A process is an engine of its own here.

The PostgreSQL cases run only with ``-m postgres`` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Engine, event, insert, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DatabaseError, OperationalError
from test_returns_postgres import (  # noqa: F401 - ``pg`` and ``team`` are fixtures
    CESS,
    PG,
    TIMEOUT,
    Racer,
    _edit,
    _waits_for_a_lock,
    pg,
    team,
)

from app import audit, identity
from app import db as database
from app.db import _APPEND_ONLY, _LATER_INDEXES, Base, init_db, make_engine, make_session_factory
from app.identity import MembershipBody, Role
from app.models import AuditEvent, MembershipHolder, Return, Tenant, User
from app.returns import service, workflow
from app.seed import seed_demo

DATABASES = ["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)]
POSTGRES = [pytest.param("postgres", marks=pytest.mark.postgres)]
LACKING = {
    "nothing": 0,
    "an index": 0,
    "the newest table": 1,
    "the two newest": 2,
    "everything": len(_APPEND_ONLY),
}


@dataclass
class Database:
    url: str
    postgres: bool
    engines: list[Engine] = field(default_factory=list)

    def process(self, **pool: Any) -> Engine:
        self.engines.append(make_engine(self.url, **pool))
        return self.engines[-1]

    def run(self, *statements: str) -> None:
        with self.engines[0].begin() as conn:
            for statement in statements:
                conn.execute(text(statement))

    def rows(self, query: str) -> list[tuple[Any, ...]]:
        with self.engines[0].begin() as conn:
            return [tuple(row) for row in conn.execute(text(query))]

    def lose(self, lacking: str) -> None:
        """What an installation from before those tables has."""
        if lacking == "everything":
            Base.metadata.drop_all(self.engines[0])
            if self.postgres:
                self.run("DROP FUNCTION lodgr_audit_append_only()")
        elif lacking == "an index":
            self.run(*(f"DROP INDEX {name}" for _table, name in _LATER_INDEXES))
        else:
            newest = _APPEND_ONLY[len(_APPEND_ONLY) - LACKING[lacking] :]
            self.run(*(f"DROP TABLE {table}" for table in newest))

    def schema(self) -> list[tuple[Any, ...]]:
        """Every table and index, and every guard as the database describes it."""
        if not self.postgres:
            return self.rows("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
        return [
            *self.rows("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1"),
            *self.rows(
                "SELECT tgname, tgenabled, pg_get_triggerdef(oid) FROM pg_trigger WHERE NOT tgisinternal"
                " ORDER BY 1, 3"
            ),
            *self.rows("SELECT prosrc FROM pg_proc WHERE proname = 'lodgr_audit_append_only'"),
        ]

    def written(self) -> list[tuple[Any, ...]]:
        """Changes when anything is made again, though the same (``xmin``: the transaction that wrote the row)."""
        if not self.postgres:
            return self.rows("PRAGMA schema_version")
        return self.rows(
            "SELECT oid, xmin::text FROM pg_trigger UNION ALL SELECT oid, xmin::text FROM pg_proc"
            " WHERE proname = 'lodgr_audit_append_only' UNION ALL SELECT indexrelid, xmin::text FROM pg_index"
            " ORDER BY 1"
        )


@pytest.fixture
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Database]:
    """One that has everything."""
    postgres = request.param == "postgres"
    url = request.getfixturevalue("pg_url") if postgres else f"sqlite:///{tmp_path / 'lodgr.db'}"
    db = Database(url, postgres)
    own = db.process()
    Base.metadata.drop_all(own)
    init_db(own)
    yield db
    Base.metadata.drop_all(own)
    for engine in db.engines:
        engine.dispose()


class Start:
    """A process that starts (or does ``what``), and stops in the middle until ``go``: after the first statement
    with ``stops_at`` in it, or before its "commit"."""

    def __init__(
        self, db: Database, stops_at: str | None = None, what: Callable[[Engine], Any] = init_db, **pool: Any
    ) -> None:
        self.go = threading.Event()
        self.stopped = threading.Event()
        self.asked = threading.Event()  # it has sent a statement; the first on SQLite is BEGIN IMMEDIATE
        self.then: Callable[[Any], None] = lambda conn: None  # what it does before it stops
        self._db, self._stops_at, self._engine = db, stops_at, db.process(**pool)
        event.listen(self._engine, "after_cursor_execute", self._after)
        event.listen(self._engine, "commit", lambda conn: self._stop(conn, "commit"))
        event.listen(self._engine, "before_cursor_execute", lambda *_: self.asked.set())
        self._what = what
        self.racer: Racer

    def run(self) -> Start:
        self.racer = Racer("start", lambda: self._what(self._engine))
        return self

    def until_it_stops(self) -> Start:
        """Or has ended, having had nothing to do there."""
        while not self.stopped.wait(0.01) and self.racer.thread.is_alive():
            pass
        return self

    def until_it_waits(self) -> None:
        """For the one that has stopped. Or it has ended."""
        if self._db.postgres:
            _waits_for_a_lock(self._db.engines[0], self.racer)
        else:
            assert self.asked.wait(TIMEOUT)

    def error(self) -> Exception | None:
        return self.racer.done().error

    def _after(self, conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        self._stop(conn, statement)

    def _stop(self, conn: Any, where: str) -> None:
        if self._stops_at and self._stops_at in where and not self.stopped.is_set():
            self.stopped.set()
            self.then(conn)
            self.go.wait(TIMEOUT)


class Meanwhile:
    """Stands in for the clock of app.db: no wait lasts. Each is noted, and ``then`` is called in it with their
    number."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, then: Callable[[int], object]) -> None:
        self.waits: list[float] = []
        self._then = then
        clock = SimpleNamespace(monotonic=lambda: sum(self.waits), sleep=self._sleep)
        monkeypatch.setattr(database, "time", clock)

    def _sleep(self, seconds: float) -> None:
        assert len(self.waits) < 10_000
        self.waits.append(seconds)
        self._then(len(self.waits))


# -- together --------------------------------------------------------------------------------------


@pytest.mark.parametrize("stops_at", ["CREATE", "commit"])
@pytest.mark.parametrize("lacking", list(LACKING))
@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_processes_that_start_together_all_start(db: Database, lacking: str, stops_at: str) -> None:
    """The second begins while the first has made something and not committed it, or could have."""
    whole = db.schema()
    db.lose(lacking)
    first = Start(db, stops_at).run().until_it_stops()
    second = Start(db).run()
    second.until_it_waits()
    first.go.set()
    assert (first.error(), second.error()) == (None, None)
    assert db.schema() == whole


@pytest.mark.parametrize("lacking", ["nothing", "everything"])
@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_a_start_needs_one_connection(db: Database, lacking: str) -> None:
    """LODGR_DB_POOL_SIZE may be 1."""
    whole = db.schema()
    db.lose(lacking)
    init_db(db.process(pool_size=1, pool_timeout=0.01))
    assert db.schema() == whole


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_two_processes_seed_the_demo_firm_once(db: Database) -> None:
    def seed(engine: Engine) -> int:
        return seed_demo(make_session_factory(engine))

    first = Start(db, "commit", seed).run().until_it_stops()
    second = Start(db, what=seed).run()
    second.until_it_waits()
    first.go.set()
    assert (first.error(), second.error()) == (None, None)
    (clients,) = db.rows("SELECT count(*) FROM clients")
    assert (first.racer.value, second.racer.value) == (clients[0], 0)


@pytest.mark.parametrize("stops_at", ["CREATE TABLE", "CREATE TRIGGER", "commit"])
@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_a_process_that_ends_in_the_middle_leaves_nothing_half_done(db: Database, stops_at: str) -> None:
    whole = db.schema()
    db.lose("the two newest")
    before = db.schema()

    def end(_conn: Any) -> None:
        raise ZeroDivisionError("the end")

    first = Start(db, stops_at)
    first.then = end
    assert isinstance(first.run().error(), ZeroDivisionError)
    assert db.schema() == before
    init_db(db.process())
    assert db.schema() == whole


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_a_process_that_hangs_in_the_middle_does_not_keep_the_others(db: Database) -> None:
    """The server ends its transaction. The time it is given is cut short here, if there is one."""
    whole = db.schema()
    db.lose("the two newest")
    limit = "idle_in_transaction_session_timeout"
    first = Start(db, "CREATE TABLE")
    first.then = lambda conn: conn.exec_driver_sql(
        f"SELECT set_config('{limit}', '100ms', true) WHERE current_setting('{limit}') <> '0'"
    )
    first.run().until_it_stops()
    assert Start(db).run().error() is None
    assert db.schema() == whole
    first.go.set()
    assert "idle-in-transaction timeout" in str(first.error())
    assert db.schema() == whole


# -- beside others at work -------------------------------------------------------------------------


@pytest.mark.postgres
def test_a_start_beside_running_work_breaks_neither(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
) -> None:
    """An edit has written its version and its event and is not through. The start does not wait for it."""
    version = pg.ret(team["return"]).version
    pg.pauses.add("A:held")
    edit = Racer(
        "A",
        lambda: pg.tx(
            lambda s: (
                workflow.edit(
                    s, s.get_one(User, team["preparer"]), team["return"], version, [_edit(CESS)]
                ).version
            )
        ),
    )
    pg.pauses.reached("A:held")
    start = Racer("B", lambda: init_db(pg.engine))
    assert start.done().error is None
    assert edit.thread.is_alive()
    pg.pauses.go("A:held")
    assert edit.done().error is None
    assert pg.ret(team["return"]).version == edit.value
    pg.chain_ok()


BEFORE_ISS_0075 = [
    """CREATE OR REPLACE FUNCTION lodgr_audit_append_only() RETURNS trigger AS $$
       BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END; $$ LANGUAGE plpgsql""",
    *(
        statement
        for table in _APPEND_ONLY
        for statement in (
            f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}",
            f"""CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}
       FOR EACH ROW EXECUTE FUNCTION lodgr_audit_append_only()""",
        )
    ),
]


@pytest.mark.parametrize("last_start", ["this code", "code before ISS-0075"])
@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_a_start_with_nothing_to_do_changes_and_locks_nothing(db: Database, last_start: str) -> None:
    """Also after an older version was started on the database, which makes every guard again."""
    if db.postgres and last_start != "this code":
        whole = db.schema()
        db.run(*BEFORE_ISS_0075)
        assert db.schema() == whole
    before = db.written()
    held: list[str] = []
    start = Start(db, "commit")
    if db.postgres:
        locks = (
            "SELECT DISTINCT mode FROM pg_locks WHERE pid = pg_backend_pid()"
            " AND locktype NOT IN ('virtualxid', 'advisory')"
        )
        start.then = lambda conn: held.extend(conn.exec_driver_sql(locks).scalars())
    start.go.set()
    assert start.run().error() is None
    assert db.written() == before
    assert held == (["AccessShareLock"] if db.postgres else [])  # that of a SELECT; no writer waits for it


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_an_upgrade_beside_work_lets_the_work_go_first(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A new table locks those it refers to. A request of an older process that has written to one of them and
    goes on to another finds it free: the start keeps nothing while it waits. It has given up before PostgreSQL
    looks for a deadlock, and it comes back until it is through."""
    whole = db.schema()
    db.lose("the two newest")
    before = db.schema()
    others = ["returns", "users", "tenants", "audit_events"]

    def then(waits: int) -> None:
        assert db.schema() == before
        for table in others:
            request.execute(text(f"LOCK TABLE {table} IN ROW EXCLUSIVE MODE NOWAIT"))
        if waits == 7:
            request.commit()

    meanwhile = Meanwhile(monkeypatch, then)
    with db.process().connect() as request:
        request.execute(text("LOCK TABLE tasks IN ROW EXCLUSIVE MODE"))
        start = Start(db).run()
        assert start.error() is None
    assert meanwhile.waits == [1, 2, 4, 8, 16, 30, 30]
    assert len([r for r in caplog.records if "next try in" in r.getMessage()]) == 7
    assert db.schema() == whole
    shorter = f"SELECT interval '{database._PG_TABLE_WAIT}' < current_setting('deadlock_timeout')::interval"
    assert db.rows(shorter) == [(True,)]


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_guards_are_put_right_one_table_at_a_time(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """All are switched off, and a request has written to the last of the tables. The start waits for it with
    every other guard in place and no other table locked."""
    whole = db.schema()
    db.run(*(f"ALTER TABLE {table} DISABLE TRIGGER {table}_append_only" for table in _APPEND_ONLY))
    *others, last = _APPEND_ONLY

    def then(_waits: int) -> None:
        off = "SELECT tgname FROM pg_trigger WHERE tgenabled = 'D'"
        assert db.rows(off) == [(f"{last}_append_only",)]
        for table in others:
            request.execute(text(f"LOCK TABLE {table} IN ROW EXCLUSIVE MODE NOWAIT"))
        request.commit()

    meanwhile = Meanwhile(monkeypatch, then)
    with db.process().connect() as request:
        request.execute(text(f"LOCK TABLE {last} IN ROW EXCLUSIVE MODE"))
        start = Start(db).run()
        assert start.error() is None
    assert meanwhile.waits == [1]
    assert db.schema() == whole


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_a_start_that_makes_an_index_keeps_no_other_table(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request has written to the log, and the start waits for it, with the new tables in place. What the request
    wants next is free, and while the index is made others can read the log."""
    whole = db.schema()
    db.lose("an index")
    db.lose("the two newest")

    def then(_waits: int) -> None:
        missing = {row[0] for row in whole} - {row[0] for row in db.schema()}
        assert missing == {name for _table, name in _LATER_INDEXES}
        for table in _APPEND_ONLY:
            request.execute(text(f"LOCK TABLE {table} IN ROW EXCLUSIVE MODE NOWAIT"))
        request.commit()

    meanwhile = Meanwhile(monkeypatch, then)
    with db.process().connect() as request:
        request.execute(text("LOCK TABLE audit_events IN ROW EXCLUSIVE MODE"))
        start = Start(db, "CREATE INDEX ix_audit_events_subject").run()
        assert start.stopped.wait(TIMEOUT)
        assert request.execute(text("SELECT count(*) FROM audit_events")).scalar() == 0
    start.go.set()
    assert start.error() is None
    assert meanwhile.waits == [1]
    assert db.schema() == whole


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_an_index_is_made_once_though_two_processes_found_it_missing(db: Database) -> None:
    whole = db.schema()
    db.lose("an index")
    processes = [db.process(), db.process()]
    found = [database._in_turn(engine, database._create_what_is_missing) for engine in processes]
    for engine, steps in zip(processes, found, strict=True):
        assert len(steps) == len(_LATER_INDEXES)
        for step in steps:
            database._in_turn(engine, step)
        assert db.schema() == whole


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_the_events_of_a_return_are_found_by_the_index(db: Database) -> None:
    """ISS-0133: however long the firm's log is, an exported return takes no longer to open. The index is one that a
    start has added."""
    db.lose("an index")
    init_db(db.process())
    said = {"at": "t", "actor": "u", "action": "return.exported", "prev_hash": "x"}
    rows = [
        said | {"tenant_id": firm, "subject": f"r{i}", "data": {"export_id": f"e{i}"}, "hash": f"{firm} {i}"}
        for firm in ("firm-a", "firm-b")
        for i in range(3000)
    ]
    asked: list[tuple[str, Any]] = []
    with make_session_factory(db.engines[0]).begin() as s:
        s.execute(insert(AuditEvent), rows)
        s.execute(text("ANALYZE audit_events"))
        conn = s.connection()
        event.listen(
            conn, "before_cursor_execute", lambda _c, _cur, sql, given, *_: asked.append((sql, given))
        )
        assert service._audit_hashes(s, Return(id="r7", tenant_id="firm-a")) == {"e7": "firm-a 7"}
        ((sql, given),) = asked
        explain, found_by = "EXPLAIN QUERY PLAN", "ix_audit_events_subject (tenant_id=? AND subject=?)"
        if db.postgres:
            explain, found_by = "EXPLAIN", "using ix_audit_events_subject "
        plan = " ".join(str(row) for row in conn.exec_driver_sql(f"{explain} {sql}", given))
    assert found_by in plan, plan


@pytest.mark.parametrize("stops_at", ["FROM membership_holders", "LOCK TABLE membership_holders"])
@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_a_start_that_puts_a_membership_key_right_and_a_request_take_turns(
    db: Database, stops_at: str
) -> None:
    """ISS-0130: a start finds the key of an earlier version for ICAI 990001, and a partner gives its user another
    number. If the start has only looked, the request goes first and the start looks again; once it is about to
    write, the request waits. Neither ends in an error of the database, and the partner has the last word. A new
    user does not get 990001 meanwhile: it is taken, whatever its key."""
    factory = make_session_factory(db.process())
    with factory.begin() as s:
        s.add(Tenant(id="firm-a", name="Firm A"))
        s.flush()
        old = User(id="old", tenant_id="firm-a", name="x", role="manager")
        old.membership_body, old.membership_number = "ICAI", "\u096f\u096f\u0966\u0966\u0966\u0967"
        s.add(old)
        s.flush()
        s.add(
            MembershipHolder(
                user_id="old",
                tenant_id="firm-a",
                membership_body="ICAI",
                membership_key=old.membership_number,
            )
        )

    manager: dict[str, Any] = {"role": Role.MANAGER, "membership_body": MembershipBody.ICAI, "actor": "test"}

    def another_number() -> None:
        with factory.begin() as s:
            identity.change_role(s, s.get_one(User, "old"), membership_number="990002", **manager)

    start = Start(db, stops_at).run().until_it_stops()
    with factory() as s, pytest.raises(identity.MembershipTaken, match="user old "):
        identity.create_user(
            s, tenant_id="firm-a", name="x", client_id=None, membership_number="990001", **manager
        )
    request = Racer("request", another_number)
    waited = _waits_for_a_lock(db.engines[0], request)
    assert waited == stops_at.startswith("LOCK")
    start.go.set()
    assert start.error() is None
    request.done()
    assert request.error is None
    assert db.rows("SELECT user_id, membership_key FROM membership_holders") == [("old", "990002")]


# -- a guard that is not as it should be -----------------------------------------------------------

GUARD = "audit_events_append_only"
CALLS = "EXECUTE FUNCTION lodgr_audit_append_only()"
DAMAGE = {  # what is there instead
    "gone": [],
    "switched-off": ["as it was", f"ALTER TABLE audit_events DISABLE TRIGGER {GUARD}"],
    "for-replication-only": ["as it was", f"ALTER TABLE audit_events ENABLE REPLICA TRIGGER {GUARD}"],
    "no-deletes": [f"CREATE TRIGGER {GUARD} BEFORE UPDATE ON audit_events FOR EACH ROW {CALLS}"],
    "no-updates": [f"CREATE TRIGGER {GUARD} BEFORE DELETE ON audit_events FOR EACH ROW {CALLS}"],
    "afterwards": [f"CREATE TRIGGER {GUARD} AFTER UPDATE OR DELETE ON audit_events FOR EACH ROW {CALLS}"],
    "one-column": [
        f"CREATE TRIGGER {GUARD} BEFORE UPDATE OF hash OR DELETE ON audit_events FOR EACH ROW {CALLS}"
    ],
    "some-rows": [
        f"CREATE TRIGGER {GUARD} BEFORE UPDATE OR DELETE ON audit_events FOR EACH ROW"
        f" WHEN (OLD.actor = 'nobody') {CALLS}"
    ],
    "another-function": [
        "CREATE FUNCTION lodgr_test_lets_pass() RETURNS trigger AS $$ BEGIN RETURN OLD; END; $$ LANGUAGE plpgsql",
        f"CREATE TRIGGER {GUARD} BEFORE UPDATE OR DELETE ON audit_events FOR EACH ROW"
        " EXECUTE FUNCTION lodgr_test_lets_pass()",
    ],
    "the-function": [
        "as it was",
        "CREATE OR REPLACE FUNCTION lodgr_audit_append_only() RETURNS trigger"
        " AS $$ BEGIN RETURN OLD; END; $$ LANGUAGE plpgsql",
    ],
    "no-function": ["DROP FUNCTION lodgr_audit_append_only() CASCADE"],
}


def _changing_an_event_is_refused(db: Database) -> None:
    for change in ("UPDATE audit_events SET actor = 'x'", "DELETE FROM audit_events"):
        with pytest.raises(DatabaseError, match="audit_events is append-only"):
            db.run(change)


def _one_event(db: Database) -> None:
    with make_session_factory(db.engines[0]).begin() as s:
        audit.append(s, tenant_id="firm-a", actor="test", action="test", subject="test")


@pytest.mark.parametrize("damage", list(DAMAGE))
@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_a_start_puts_a_guard_right(db: Database, damage: str) -> None:
    whole = db.schema()
    _one_event(db)
    (as_it_was,) = [row[2] for row in whole if row[0] == GUARD]
    instead = [as_it_was if statement == "as it was" else statement for statement in DAMAGE[damage]]
    db.run(f"DROP TRIGGER {GUARD} ON audit_events", *instead)
    try:
        assert db.schema() != whole
        init_db(db.process())
        assert db.schema() == whole
        _changing_an_event_is_refused(db)
    finally:
        db.run("DROP FUNCTION IF EXISTS lodgr_test_lets_pass() CASCADE")


def test_a_start_puts_back_a_guard_of_sqlite(tmp_path: Path) -> None:
    db = Database(f"sqlite:///{tmp_path / 'lodgr.db'}", postgres=False)
    init_db(db.process())
    whole = db.schema()
    _one_event(db)
    db.run("DROP TRIGGER audit_events_no_update", "DROP TRIGGER audit_events_no_delete")
    init_db(db.process())
    assert db.schema() == whole
    _changing_an_event_is_refused(db)


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_two_installations_in_one_database_are_kept_apart(db: Database) -> None:
    """In schemas of their own: the guard of one is not taken for that of the other."""
    options = {"options": "-csearch_path=lodgr_test_other"}
    url = make_url(db.url).update_query_dict(options).render_as_string(hide_password=False)
    other = Database(url, postgres=True)
    guards = (
        "SELECT tgrelid::regclass::text, tgenabled FROM pg_trigger"
        " WHERE tgname = 'audit_events_append_only' ORDER BY tgrelid::regclass::text"
    )
    db.run("CREATE SCHEMA lodgr_test_other")
    try:
        init_db(other.process())
        assert db.rows(guards) == [("audit_events", "O"), ("lodgr_test_other.audit_events", "O")]
        db.run(f"ALTER TABLE audit_events DISABLE TRIGGER {GUARD}")
        init_db(other.process())
        assert db.rows(guards) == [("audit_events", "D"), ("lodgr_test_other.audit_events", "O")]
        init_db(db.process())
        assert db.rows(guards) == [("audit_events", "O"), ("lodgr_test_other.audit_events", "O")]
    finally:
        for engine in other.engines:
            engine.dispose()
        db.run("DROP SCHEMA lodgr_test_other CASCADE")


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_a_table_put_aside_does_not_lend_its_guard_to_the_new_one(db: Database) -> None:
    """It takes its trigger with it, name, function and all."""
    whole = db.schema()
    db.run("CREATE SCHEMA lodgr_test_aside", f"ALTER TABLE {_APPEND_ONLY[-1]} SET SCHEMA lodgr_test_aside")
    try:
        init_db(db.process())
    finally:
        db.run("DROP SCHEMA lodgr_test_aside CASCADE")
    assert db.schema() == whole


# -- a new SQLite file -----------------------------------------------------------------------------


def _others_use_a_new_file(path: Path) -> sqlite3.Connection:
    """As a process does that has just begun to use it. SQLite then refuses the change to WAL at once."""
    holder = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    return holder


def test_a_start_waits_for_a_new_file_that_another_one_uses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder = _others_use_a_new_file(tmp_path / "lodgr.db")
    meanwhile = Meanwhile(monkeypatch, lambda waits: holder.commit() if waits == 3 else None)
    db = Database(f"sqlite:///{tmp_path / 'lodgr.db'}", postgres=False)
    init_db(db.process())
    assert len(meanwhile.waits) == 3
    assert db.rows("PRAGMA journal_mode") == [("wal",)]
    holder.close()


def test_a_start_does_not_wait_for_a_file_for_ever(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """But as long as any other connection does."""
    holder = _others_use_a_new_file(tmp_path / "lodgr.db")
    meanwhile = Meanwhile(monkeypatch, lambda waits: None)
    db = Database(f"sqlite:///{tmp_path / 'lodgr.db'}", postgres=False)
    with pytest.raises(OperationalError, match="database is locked"):
        init_db(db.process())
    assert sum(meanwhile.waits) == pytest.approx(30, abs=0.1)
    holder.close()


def test_an_error_that_waiting_does_not_mend_is_raised_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "lodgr.db").write_bytes(b"not a database " * 100)
    meanwhile = Meanwhile(monkeypatch, lambda waits: None)
    with pytest.raises(DatabaseError, match="not a database"):
        init_db(Database(f"sqlite:///{tmp_path / 'lodgr.db'}", postgres=False).process())
    assert meanwhile.waits == []


def test_in_memory_databases_start_as_before() -> None:
    engine = make_engine("sqlite://")
    init_db(engine)
    init_db(engine)
    with engine.begin() as conn:
        tables = conn.execute(text("SELECT count(*) FROM sqlite_master WHERE type = 'table'")).scalar_one()
    assert tables == len(Base.metadata.tables)
