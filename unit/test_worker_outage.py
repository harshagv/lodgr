"""The worker outlives its database (ISS-0072): one that is away for a while, connections cut while a result
is being stored, a result or a failure the database refuses. No finished task is undone or run again, and a
worker that outlived its lease stores nothing (ISS-0076).

Each failure is forced, never waited for. PostgreSQL is reached through ``Proxy``, a port of the test's own
that cuts every connection, or one at its commit; the server itself is never touched. SQLite is away while the
test holds its write lock, and a cut commit is one whose driver raises before or after it. The loop runs with
``Waits`` for its stop signal, which returns at once and notes how long the worker would have waited.

The PostgreSQL cases run only with ``-m postgres`` and LODGR_TEST_DATABASE_URL set (CI's
postgres-queue job).
"""

from __future__ import annotations

import logging
import os
import select
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
import yaml
from conftest import make_settings
from payloads import VALID_PAYLOADS
from sqlalchemy import Engine, event, text, update
from sqlalchemy import select as query
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app import __main__ as command_line
from app import audit, orchestrator, queue
from app.agents import AGENTS, Agent, AgentContext, AgentInfo
from app.agents.base import Access
from app.config import ROOT, Settings
from app.db import Base, init_db, make_engine, make_session_factory
from app.models import AuditEvent, Client, Task, Tenant, utcnow
from app.orchestrator import LEASE, Orchestrator
from app.schemas import AgentResult, EmittedTask, Outcome
from app.task_types import Payload

DATABASES = ["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)]
POSTGRES = [pytest.param("postgres", marks=pytest.mark.postgres)]
TIMEOUT = 60.0  # a deadline for what should happen at once, not a wait
POLL = 0.5  # seconds between two looks at an empty queue; unlike every wait after an error


# -- the databases ---------------------------------------------------------------------------------


class Proxy:
    """A loopback port in front of the PostgreSQL server at ``url``."""

    def __init__(self, url: str) -> None:
        direct = make_url(url)
        self._server = (direct.host or "localhost", direct.port or 5432)
        self._listener = socket.create_server(("127.0.0.1", 0))
        self._listener.settimeout(0.02)  # how soon it notices that it is closed
        port = self._listener.getsockname()[1]
        through = direct.set(host="127.0.0.1", port=port).update_query_dict({"sslmode": "disable"})
        self.url = through.render_as_string(hide_password=False)
        self._lock = threading.Lock()
        self._down = self._closed = False
        self._cut: str | None = None
        self._connections: set[socket.socket] = set()
        self._acceptor = threading.Thread(target=self._accept, daemon=True)
        self._acceptor.start()

    def up(self) -> None:
        self._down = False

    def down(self) -> None:
        """Cut every connection, and new ones as soon as they are made."""
        with self._lock:
            self._down = True
            for connection in self._connections:
                with suppress(OSError):  # the other end has just closed it
                    connection.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        self.down()
        self._closed = True
        self._acceptor.join()
        self._listener.close()

    def cut_next_commit(self, when: str) -> None:
        """Cut the connection that sends the next COMMIT: "before" it reaches the server, "after" the server
        has answered it, or "during", as soon as it is sent."""
        self._cut = when

    def _accept(self) -> None:
        while not self._closed:
            try:
                client, _ = self._listener.accept()
            except TimeoutError:
                continue
            client.setblocking(True)
            with self._lock:
                if self._down:
                    client.close()
                    continue
                self._connections.add(client)
            threading.Thread(target=self._pass_on, args=(client,), daemon=True).start()

    def _pass_on(self, client: socket.socket) -> None:
        with client, socket.create_connection(self._server) as server:
            try:
                while True:
                    for source in select.select([client, server], [], [])[0]:
                        data = source.recv(65536)
                        if not data:
                            return
                        if source is server:
                            client.sendall(data)
                        elif self._cut is None or b"COMMIT" not in data:
                            server.sendall(data)
                        else:
                            when, self._cut = self._cut, None
                            if when != "before":
                                server.sendall(data)
                            answer = b"" if when == "after" else b"COMMIT\0"
                            while b"COMMIT\0" not in answer:
                                answer += server.recv(65536)
                            return
            except OSError:
                return
            finally:
                with self._lock:
                    self._connections.discard(client)


@dataclass
class Db:
    """firm-a with a-client. ``factory`` is the test's own way in, which always works; the worker's
    (``engine``, ``url``) can be cut."""

    name: str
    settings: Settings  # the worker's
    factory: sessionmaker[Session]
    engine: Engine
    proxy: Proxy | None = None
    _holder: sqlite3.Connection | None = None

    def away(self) -> None:
        if self.proxy:
            self.proxy.down()
        else:
            self._holder = sqlite3.connect(make_url(self.settings.database_url).database or "")
            self._holder.execute("BEGIN IMMEDIATE")

    def back(self) -> None:
        if self.proxy:
            self.proxy.up()
        elif self._holder:
            self._holder.close()
            self._holder = None

    def cut_next_commit(self, when: str) -> None:
        if self.proxy:
            self.proxy.cut_next_commit(when)
            return
        dialect: Any = self.engine.dialect
        commit = dialect.do_commit

        def cut(connection: Any) -> None:
            dialect.do_commit = commit
            if when == "after":
                commit(connection)
            raise sqlite3.OperationalError("disk I/O error")

        dialect.do_commit = cut

    def refuse(self, task_id: str, when: str) -> None:
        """Refuse every change of the task that makes ``when`` true (an SQL condition on NEW)."""
        condition = f"NEW.id = '{task_id}' AND {when}"
        if self.name == "sqlite":
            statement = (
                f"CREATE TRIGGER lodgr_test_refuse BEFORE UPDATE ON tasks WHEN {condition}"
                " BEGIN SELECT RAISE(ABORT, 'refused by the test'); END"
            )
        else:
            self.function("lodgr_test_refuse", "RAISE EXCEPTION 'refused by the test';")
            statement = (
                f"CREATE TRIGGER lodgr_test_refuse BEFORE UPDATE ON tasks FOR EACH ROW WHEN ({condition})"
                " EXECUTE FUNCTION lodgr_test_refuse()"
            )
        with self.factory.begin() as s:
            s.execute(text(statement))

    def function(self, name: str, body: str) -> None:
        with self.factory.begin() as s:
            s.execute(
                text(
                    f"CREATE OR REPLACE FUNCTION {name}() RETURNS trigger AS"
                    f" $$ BEGIN {body} RETURN NEW; END; $$ LANGUAGE plpgsql"
                )
            )

    # -- what the tests ask and do beside the worker

    def add_task(self) -> str:
        with self.factory.begin() as s:
            return queue.enqueue(
                s,
                tenant_id="firm-a",
                task_type="document.received",
                payload=VALID_PAYLOADS["document.received"],
                actor="test",
            ).id

    def task(self, task_id: str) -> Task:
        with self.factory() as s:
            return s.get_one(Task, task_id)

    def follow_ups(self, task_id: str) -> int:
        with self.factory() as s:
            return len(s.scalars(query(Task.id).where(Task.parent_id == task_id)).all())

    def history(self, task_id: str) -> list[str]:
        """What the audit log says of the task, its chain intact."""
        with self.factory() as s:
            assert audit.verify(s).ok
            of_task = query(AuditEvent.action).where(AuditEvent.subject == task_id).order_by(AuditEvent.seq)
            return [action.removeprefix("task.") for action in s.scalars(of_task)]

    def seen(self, task_id: str) -> tuple[object, ...]:
        """All there is of the task: its row, its follow-ups and its history."""
        t = self.task(task_id)
        row = (t.status, t.outcome, t.summary, t.locked_by, t.attempts, t.error, t.run_after, t.updated_at)
        return *row, self.follow_ups(task_id), *self.history(task_id)

    def until_waiting(self, backends: int, running: threading.Thread) -> None:
        """Until so many backends wait for a lock, one of them that of ``running``."""
        waiting = text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
            " AND pid <> pg_backend_pid()"
        )
        deadline = time.monotonic() + TIMEOUT
        while True:
            with self.factory() as s:
                if s.scalar(waiting) == backends:
                    return
            assert running.is_alive() and time.monotonic() < deadline, "the worker did not wait"
            time.sleep(0.01)

    def time_passes(self) -> None:
        """Every retry is due, and the lease of every running task has ended."""
        with self.factory.begin() as s:
            s.execute(update(Task).values(run_after=Task.created_at))
            s.execute(update(Task).where(Task.status == "running").values(locked_at=utcnow() - LEASE - LEASE))


@pytest.fixture
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Db]:
    name = getattr(request, "param", "sqlite")
    settings = make_settings(tmp_path)
    proxy = None
    own_url = settings.database_url
    if name == "postgres":
        own_url = request.getfixturevalue("pg_url")
        proxy = Proxy(own_url)
        settings = make_settings(tmp_path, DATABASE_URL=proxy.url)
    own = make_engine(own_url)
    Base.metadata.drop_all(own)
    init_db(own)
    engine = make_engine(settings.database_url)
    if name == "sqlite":  # the worker does not wait 30 s for a lock

        @event.listens_for(engine, "connect")
        def _at_once(connection: Any, _record: Any) -> None:
            connection.execute("PRAGMA busy_timeout=0")

    db = Db(name, settings, make_session_factory(own), engine, proxy)
    with db.factory.begin() as s:
        s.add(Tenant(id="firm-a", name="Firm A"))
        s.flush()
        s.add(Client(id="a-client", tenant_id="firm-a", name="A Client", jurisdiction="in"))
    yield db
    engine.dispose()
    if proxy:
        proxy.close()
        with own.begin() as conn:
            conn.execute(text("DROP FUNCTION IF EXISTS lodgr_test_refuse(), lodgr_test_hold() CASCADE"))
    else:
        db.back()
    Base.metadata.drop_all(own)
    own.dispose()


# -- the worker ------------------------------------------------------------------------------------


@dataclass
class Intake(Agent):
    """Does what the test wants done while a task runs, then finds the document's type."""

    info: ClassVar[AgentInfo] = AgentInfo(
        "intake", "Intake", "test", Access.NONE, "n/a", ("document.received",), ("document.classified",)
    )
    meanwhile: Callable[[str], None] = lambda task_id: None
    ran: list[str] = field(default_factory=list)

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        self.ran.append(ctx.task_id)
        self.meanwhile(ctx.task_id)
        follow_up = EmittedTask(
            task_type="document.classified", payload=VALID_PAYLOADS["document.classified"]
        )
        return AgentResult(outcome=Outcome.OK, summary="classified", emits=[follow_up])


def worker(db: Db, agent: Intake) -> Orchestrator:
    """Runs Intake's tasks only, so that the follow-ups stay queued and can be counted."""
    return Orchestrator(
        make_session_factory(db.engine),
        db.settings,
        agents={**AGENTS, "intake": agent},
        worker_id="w1",
        only_agents=frozenset({"intake"}),
    )


class Waits(threading.Event):
    """The stop signal: no wait lasts, each is noted, and ``then`` is called in it with their number."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, then: Callable[[int], object]) -> None:
        super().__init__()
        self.seconds: list[float] = []
        self._then = then
        clock = SimpleNamespace(monotonic=lambda: sum(self.seconds))
        monkeypatch.setattr(orchestrator, "time", clock, raising=False)

    def wait(self, timeout: float | None = None) -> bool:
        assert timeout is not None and len(self.seconds) < 1000
        self.seconds.append(timeout)
        self._then(len(self.seconds))
        return self.is_set()


def _tracebacks(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.exc_info]


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_the_worker_goes_on_after_the_database_was_away(
    db: Db, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """It waits longer each time up to half a minute, and as at first once the database has been there. The
    waiting task runs then, none of its attempts spent. The log has a line for each try, not a traceback."""
    task_id = db.add_task()

    def then(waits: int) -> None:
        if waits in (7, 10):
            db.back()
        elif waits == 8:
            assert db.task(task_id).status == "done"
            db.away()
        elif waits == 11:
            stop.set()

    db.away()
    stop = Waits(monkeypatch, then)
    worker(db, Intake()).run_forever(stop, poll_seconds=POLL)
    assert stop.seconds == [1, 2, 4, 8, 16, 30, 30, POLL, 1, 2, POLL]
    assert db.history(task_id) == ["enqueued", "claimed", "completed"]
    tries = [r.getMessage() for r in caplog.records if "next try in" in r.getMessage()]
    assert len(tries) >= 9 and all("OperationalError: " in line for line in tries)
    assert 1 <= len(_tracebacks(caplog)) <= 4  # at most two an outage


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_a_result_that_cannot_be_stored_fails_its_task_and_not_the_worker(
    db: Db, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """It is tried as often as any task that fails, and the next one runs meanwhile. What the task says of it
    is the database's own words, without the statement. The log has the error's place."""
    refused, other = db.add_task(), db.add_task()
    db.refuse(refused, "NEW.status = 'done'")
    agent = Intake()

    def then(waits: int) -> None:
        db.time_passes()
        if waits == 5:
            stop.set()

    stop = Waits(monkeypatch, then)
    worker(db, agent).run_forever(stop, poll_seconds=POLL)
    task = db.task(refused)
    assert (task.status, task.attempts, task.outcome) == ("failed", 3, None)
    assert task.error is not None and task.error.endswith("refused by the test") and "tasks" not in task.error
    assert db.history(refused) == ["enqueued", *["claimed", "retry_scheduled"] * 2, "claimed", "failed"]
    assert db.follow_ups(refused) == 0
    assert (db.task(other).status, db.follow_ups(other)) == ("done", 1)
    assert agent.ran == [refused, other, refused, refused]
    assert stop.seconds == [POLL] * 5  # the database was there
    assert _tracebacks(caplog) == [f"storing the result of task {refused} (document.received) failed"] * 3


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_a_connection_cut_before_the_commit_costs_an_attempt(db: Db) -> None:
    """Nothing was stored, so the task runs again."""
    task_id = db.add_task()
    agent = Intake(lambda _: db.cut_next_commit("before"))
    work = worker(db, agent)
    assert work.run_once() == task_id
    assert (db.task(task_id).status, db.follow_ups(task_id)) == ("queued", 0)
    db.time_passes()
    agent.meanwhile = lambda _: None
    assert work.run_once() == task_id
    assert (db.task(task_id).status, db.follow_ups(task_id)) == ("done", 1)
    assert db.history(task_id) == ["enqueued", "claimed", "retry_scheduled", "claimed", "completed"]


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_a_connection_cut_after_the_commit_undoes_nothing(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker gets the same error, but the task is done and its follow-up queued. It stays so."""
    task_id = db.add_task()
    agent = Intake(lambda _: db.cut_next_commit("after"))

    def then(waits: int) -> None:
        db.time_passes()
        if waits == 3:
            stop.set()

    stop = Waits(monkeypatch, then)
    worker(db, agent).run_forever(stop, poll_seconds=POLL)
    task = db.task(task_id)
    assert (task.status, task.outcome, task.attempts, task.error) == ("done", "ok", 1, None)
    assert db.history(task_id) == ["enqueued", "claimed", "completed"]
    assert (agent.ran, db.follow_ups(task_id)) == ([task_id], 1)


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_a_commit_still_under_way_is_waited_for(db: Db) -> None:
    """The connection is gone while the server still commits: the task looks as if it were running. Whether it
    failed is asked under the row's lock, so only once that commit is through."""
    db.function("lodgr_test_hold", "PERFORM pg_advisory_xact_lock(72);")
    with db.factory.begin() as s:
        s.execute(
            text(
                "CREATE CONSTRAINT TRIGGER lodgr_test_hold AFTER UPDATE ON tasks DEFERRABLE INITIALLY DEFERRED"
                " FOR EACH ROW WHEN (NEW.status = 'done') EXECUTE FUNCTION lodgr_test_hold()"
            )
        )
    task_id = db.add_task()
    work = worker(db, Intake(lambda _: db.cut_next_commit("during")))
    with db.factory() as holder:
        holder.execute(text("SELECT pg_advisory_xact_lock(72)"))
        running = threading.Thread(target=work.run_once)
        running.start()
        db.until_waiting(2, running)  # the commit for the test, the worker for the commit
        assert db.task(task_id).status == "running"
    running.join(TIMEOUT)
    assert not running.is_alive()
    assert (db.task(task_id).status, db.follow_ups(task_id)) == ("done", 1)
    assert db.history(task_id) == ["enqueued", "claimed", "completed"]


def lose(db: Db, task_id: str, now_held_by: str) -> tuple[object, ...]:
    """The lease of the running attempt ends. What there is of the task afterwards."""
    later = utcnow() + 2 * LEASE
    assert queue.requeue_stale(db.factory, lease=LEASE, now=later) == 1
    if now_held_by.startswith("w"):
        again = queue.claim(db.factory, now_held_by[:2], now=later + LEASE)
        assert again is not None and again.id == task_id
    if now_held_by.endswith("done"):
        with db.factory.begin() as s:
            result = AgentResult(outcome=Outcome.OK, summary="done by another worker")
            queue.complete(s, s.get_one(Task, task_id), result, actor="agent:intake")
    return db.seen(task_id)


@pytest.mark.parametrize("db", DATABASES, indirect=True)
@pytest.mark.parametrize("now_held_by", ["nobody", "w2", "w1", "w2, done"])
def test_a_worker_records_no_failure_of_an_attempt_it_lost(db: Db, now_held_by: str) -> None:
    """The lease ended while the agent ran, and the task went back to the queue, to another worker (or to one
    of the same name: a container keeps its host name and process id), or is done by now."""
    seen: list[tuple[object, ...]] = []

    def meanwhile(task_id: str) -> None:
        seen.append(lose(db, task_id, now_held_by))
        raise RuntimeError("too late")

    task_id = db.add_task()
    assert worker(db, Intake(meanwhile)).run_once() == task_id
    assert [db.seen(task_id)] == seen


@pytest.mark.parametrize("db", DATABASES, indirect=True)
@pytest.mark.parametrize("now_held_by", ["nobody", "w2", "w1", "w2, done", "nobody, failed"])
def test_a_result_of_an_attempt_that_lost_its_task_is_not_stored(
    db: Db, now_held_by: str, caplog: pytest.LogCaptureFixture
) -> None:
    """The same with a result in hand (ISS-0076), and after the last lease, when the task is failed: neither the
    result nor its follow-up is stored. That is no failure and no success, and the log has one line that says so."""
    caplog.set_level(logging.INFO, "lodgr.orchestrator")
    seen: list[tuple[object, ...]] = []
    task_id = db.add_task()
    attempt = 3 if now_held_by.endswith("failed") else 1
    with db.factory.begin() as s:
        s.execute(update(Task).values(attempts=attempt - 1))
    assert worker(db, Intake(lambda _: seen.append(lose(db, task_id, now_held_by)))).run_once() == task_id
    assert [db.seen(task_id)] == seen
    assert [r.getMessage() for r in caplog.records if r.name == "lodgr.orchestrator"] == [
        f"nothing was recorded for task {task_id}: attempt {attempt} is not running any more (it was completed, or"
        " its lease ended)"
    ]


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_a_result_waits_for_who_gives_its_task_back(db: Db) -> None:
    """The lease has ended, and the task is just going back to the queue when its result is to be stored. Whose it
    is is asked under the row's lock, so only once that is through: it was still running before."""
    task_id = db.add_task()
    in_hand, go = threading.Event(), threading.Event()

    def meanwhile(_: str) -> None:
        in_hand.set()
        assert go.wait(TIMEOUT)

    running = threading.Thread(target=worker(db, Intake(meanwhile)).run_once)
    running.start()
    assert in_hand.wait(TIMEOUT)
    with db.factory.begin() as reaper:
        task = reaper.scalars(query(Task).where(Task.id == task_id).with_for_update()).one()
        queue.fail(reaper, task, "lease expired (worker w1)", actor="system:reaper")
        go.set()
        db.until_waiting(1, running)
    running.join(TIMEOUT)
    assert not running.is_alive()
    assert (db.task(task_id).status, db.follow_ups(task_id)) == ("queued", 0)
    assert db.history(task_id) == ["enqueued", "claimed", "retry_scheduled"]


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_a_task_whose_result_is_being_stored_is_not_given_back(
    db: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lease ends in that moment: the task is completed, once."""
    complete, given_back = queue.complete, []

    def slowly(*args: Any, **kwargs: Any) -> None:
        given_back.append(queue.requeue_stale(db.factory, lease=LEASE, now=utcnow() + 2 * LEASE))
        complete(*args, **kwargs)

    monkeypatch.setattr(queue, "complete", slowly)
    task_id = db.add_task()
    assert worker(db, Intake()).run_once() == task_id
    assert (given_back, db.task(task_id).status, db.follow_ups(task_id)) == ([0], "done", 1)
    assert db.history(task_id) == ["enqueued", "claimed", "completed"]


UNSTORABLE = [
    pytest.param("sqlite", "half an emoji: \ud83d", id="sqlite-surrogate"),
    pytest.param("postgres", "half an emoji: \ud83d", id="postgres-surrogate", marks=pytest.mark.postgres),
    pytest.param("postgres", "a NUL: \0", id="postgres-nul", marks=pytest.mark.postgres),
]


@pytest.mark.parametrize(("db", "words"), UNSTORABLE, indirect=["db"])
def test_a_failure_that_cannot_be_recorded_is_left_to_the_lease(
    db: Db, words: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An error whose text the database cannot store (ISS-0070 is one way to it). The worker goes on with the
    next task. The lease ends the attempt, and after the last one the task: it runs three times, not for
    ever."""
    bad, other = db.add_task(), db.add_task()

    def meanwhile(task_id: str) -> None:
        if task_id == bad:
            raise RuntimeError(words)

    def then(waits: int) -> None:
        if waits == 1:
            assert (db.task(bad).status, db.task(other).status) == ("running", "done")
        db.time_passes()
        if waits == 8:
            stop.set()

    agent = Intake(meanwhile)
    stop = Waits(monkeypatch, then)
    worker(db, agent).run_forever(stop, poll_seconds=POLL)
    task = db.task(bad)
    assert (task.status, task.attempts, task.error) == ("failed", 3, "lease expired (worker w1)")
    assert agent.ran == [bad, other, bad, bad]
    assert stop.seconds == [POLL] * 8
    assert len(_tracebacks(caplog)) == 3


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_an_outage_costs_the_task_in_hand_one_attempt(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    """The database goes away while a task runs and stays away: neither its result nor its failure can be
    stored. It runs again once its lease has ended. The tasks that wait lose nothing."""
    in_hand, waiting = db.add_task(), db.add_task()
    agent = Intake(lambda _: db.away())

    def then(waits: int) -> None:
        if waits == 20:
            agent.meanwhile = lambda _: None
            db.back()
        elif waits == 21:
            assert (db.task(in_hand).status, db.task(waiting).status) == ("running", "done")
        elif waits == 24:
            stop.set()
        if waits > 20:
            db.time_passes()

    stop = Waits(monkeypatch, then)
    worker(db, agent).run_forever(stop, poll_seconds=POLL)
    assert stop.seconds[:20] == [1, 2, 4, 8, 16] + [30] * 15
    assert [(db.task(t).status, db.task(t).attempts) for t in (in_hand, waiting)] == [
        ("done", 2),
        ("done", 1),
    ]
    assert db.follow_ups(in_hand) == 1


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_a_task_that_cannot_be_given_back_keeps_no_other_waiting(
    db: Db, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The database refuses even "lease expired" for one task of a dead worker. The others of that worker go
    back to the queue, new ones run at once, and the one is tried less and less often, not each second."""
    stuck, stale = db.add_task(), db.add_task()
    for _ in range(2):
        assert queue.claim(db.factory, "dead") is not None
    db.time_passes()
    db.refuse(stuck, "NEW.error IS NOT NULL")
    added: list[str] = []

    def then(waits: int) -> None:
        if waits == 1:
            with db.factory.begin() as s:
                s.execute(update(Task).where(Task.id == stale).values(run_after=Task.created_at))
        elif waits == 100:
            added.append(db.add_task())
        elif waits == 101:
            assert db.task(added[0]).status == "done"
        elif waits == 240:
            stop.set()

    agent = Intake()
    stop = Waits(monkeypatch, then)
    worker(db, agent).run_forever(stop, poll_seconds=POLL)
    assert stop.seconds == [POLL] * 240
    assert agent.ran == [stale, *added]
    assert db.history(stuck) == ["enqueued", "claimed"]
    tries = [r.getMessage() for r in caplog.records if "next try in" in r.getMessage()]
    assert len(tries) == 8  # in two minutes: after 0, 1, 3, 7, 15, 31, 61 and 91 seconds
    assert len(_tracebacks(caplog)) == 1


@pytest.mark.parametrize("length", [63, 200])  # the longest that a Kubernetes pod can have, and any
@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_a_worker_with_a_long_host_name_takes_tasks(
    db: Db, length: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ISS-0098: PostgreSQL has room for 64 characters where the task keeps who took it. The process id stays, which
    tells the workers of one host apart."""
    monkeypatch.setattr(orchestrator.socket, "gethostname", lambda: "h" * length)
    work = Orchestrator(make_session_factory(db.engine), db.settings, agents={**AGENTS, "intake": Intake()})
    assert len(work.worker_id) == 64 and work.worker_id.endswith(f"h:{os.getpid()}")
    task_id = db.add_task()
    assert work.run_once() == task_id
    assert db.task(task_id).status == "done"


@pytest.mark.parametrize("db", DATABASES, indirect=True)
def test_a_lost_task_is_given_back_while_other_tasks_wait(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    """ISS-0139: the lease of a task whose worker is gone ends while a hundred others wait. It is the next one as soon
    as it is due again, for it is the oldest. The worker looks for such leases every 5 s, not after each task, and
    only between two: the lease of a task in its own hands is not for it to end."""
    lost = db.add_task()
    assert queue.claim(db.factory, "gone") is not None
    others = [db.add_task() for _ in range(100)]
    seconds, looks = [0.0], []
    give_back = queue.requeue_stale

    def looked(*args: Any, **kwargs: Any) -> int:
        assert not work.busy
        looks.append(seconds[0])
        return give_back(*args, **kwargs)

    def meanwhile(_task_id: str) -> None:
        seconds[0] += 0.25
        if len(agent.ran) == 30:  # after 7.5 s
            assert db.task(lost).status == "running"
            with db.factory.begin() as s:
                s.execute(update(Task).where(Task.id == lost).values(locked_at=utcnow() - 2 * LEASE))
        elif len(agent.ran) == 60:  # its 30 s are over
            assert db.history(lost) == ["enqueued", "claimed", "retry_scheduled"]
            with db.factory.begin() as s:
                s.execute(update(Task).where(Task.id == lost).values(run_after=Task.created_at))

    monkeypatch.setattr(queue, "requeue_stale", looked)
    agent = Intake(meanwhile)
    work = worker(db, agent)
    stop = Waits(monkeypatch, lambda _: stop.set())
    monkeypatch.setattr(orchestrator, "time", SimpleNamespace(monotonic=lambda: seconds[0]))
    work.run_forever(stop, poll_seconds=POLL)
    assert agent.ran == [*others[:60], lost, *others[60:]]
    assert looks == [0, 5, 10, 15, 20, 25]


def test_a_worker_whose_database_is_away_looks_for_no_lost_task(
    db: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One step tries, and the log has one line for each try, however long it is since the last look."""
    looks = []

    def away(*_args: object, **_kwargs: object) -> None:
        raise OperationalError("SELECT 1", {}, sqlite3.OperationalError("away"))

    monkeypatch.setattr(queue, "claim", away)
    monkeypatch.setattr(queue, "requeue_stale", lambda *_args, **_kwargs: looks.append("look"))
    stop = Waits(monkeypatch, lambda waits: stop.set() if waits == 8 else None)
    worker(db, Intake()).run_forever(stop, poll_seconds=POLL)
    assert stop.seconds == [1, 2, 4, 8, 16, 30, 30, 30]
    assert looks == ["look"]  # before the first try


def test_an_error_that_is_not_the_databases_ends_the_loop(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise ZeroDivisionError("a bug")

    monkeypatch.setattr(queue, "claim", broken)
    stop = Waits(monkeypatch, lambda waits: stop.set())
    with pytest.raises(ZeroDivisionError):
        worker(db, Intake()).run_forever(stop, poll_seconds=POLL)


# -- stopping --------------------------------------------------------------------------------------


@contextmanager
def handlers_kept() -> Iterator[None]:
    """Put back the signal handlers that the worker replaces."""
    were = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for number, handler in were.items():
            signal.signal(number, handler)


class Loop:
    """Stands in for the orchestrator: gets ``signals``, then does not end before ``release`` is set."""

    def __init__(self, *signals: int, busy: bool) -> None:
        self.busy = busy
        self.release = threading.Event()
        self.ended = False
        self._signals = signals

    def run_forever(self, stop: threading.Event) -> None:
        for number in self._signals:
            os.kill(os.getpid(), number)
        assert stop.wait(TIMEOUT)
        assert self.release.wait(TIMEOUT)
        self.ended = True


@pytest.mark.parametrize("signals", [(signal.SIGTERM,), (signal.SIGINT,), (signal.SIGINT, signal.SIGTERM)])
def test_a_signal_ends_a_worker_that_waits_inside_the_database(
    signals: tuple[int, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A call to a database that does not answer can last minutes. With no task in hand nobody waits for it.
    ``make dev`` on Ctrl-C sends both signals."""
    monkeypatch.setattr(command_line, "STOP_GRACE_SECONDS", 0.05)
    loop = Loop(*signals, busy=False)
    with handlers_kept():
        command_line._work_until_stopped(loop)  # type: ignore[arg-type]
    assert not loop.ended
    loop.release.set()


def test_a_signal_lets_the_task_in_hand_finish(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(command_line, "STOP_GRACE_SECONDS", 0.05)
    loop = Loop(signal.SIGTERM, busy=True)
    threading.Timer(0.5, loop.release.set).start()  # long after the time given to one with no task
    with handlers_kept():
        command_line._work_until_stopped(loop)  # type: ignore[arg-type]
    assert loop.ended


def test_an_error_that_ends_the_loop_ends_the_process() -> None:
    """With exit status 1 and the error in its log, as before the loop had a thread of its own."""

    class Broken(Loop):
        def run_forever(self, stop: threading.Event) -> None:
            raise ZeroDivisionError("a bug")

    with pytest.raises(ZeroDivisionError), handlers_kept():
        command_line._work_until_stopped(Broken(busy=False))  # type: ignore[arg-type]


class Process:
    """``python -m app worker`` as users run it."""

    def __init__(self, db: Db, directory: Path) -> None:
        self._log = directory / "worker.log"
        configured = {
            "LODGR_MODE": "test",
            "DATABASE_URL": db.settings.database_url,
            "LODGR_DOCUMENTS_DIR": str(db.settings.documents_dir),
        }
        inherited = {k: v for k, v in os.environ.items() if not k.startswith(("LODGR_", "DATABASE_URL"))}
        with self._log.open("wb") as output:
            self.process = subprocess.Popen(
                [sys.executable, "-m", "app", "worker"],
                cwd=ROOT,
                env=inherited | configured,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )

    def __enter__(self) -> Process:
        return self

    def __exit__(self, *_: object) -> None:
        self.process.kill()
        self.process.wait()

    def log(self) -> str:
        return self._log.read_text(encoding="utf-8")

    def until(self, condition: Callable[[], bool]) -> None:
        deadline = time.monotonic() + TIMEOUT
        while not condition():
            assert self.process.poll() is None and time.monotonic() < deadline, self.log()
            time.sleep(0.02)

    def until_it_says(self, words: str, times: int = 1) -> None:
        self.until(lambda: self.log().count(words) >= times)


@pytest.mark.parametrize("db", POSTGRES, indirect=True)
def test_the_worker_process_outlives_an_outage_and_stops_during_one(db: Db, tmp_path: Path) -> None:
    with Process(db, tmp_path) as worker_:
        worker_.until_it_says("started")
        db.away()
        worker_.until_it_says("could not take a task")
        db.back()
        task_id = db.add_task()
        worker_.until(lambda: db.task(task_id).status == "done")
        db.away()
        worker_.until_it_says("could not take a task", times=worker_.log().count("could not take a task") + 2)
        worker_.process.terminate()
        assert worker_.process.wait(TIMEOUT) == 0, worker_.log()


def test_the_worker_process_stops_while_it_waits_for_a_locked_file(db: Db, tmp_path: Path) -> None:
    """SQLite waits 30 s for another process's lock, in one call that no signal ends."""
    with Process(db, tmp_path) as worker_:
        worker_.until_it_says("started")
        db.away()
        time.sleep(2.0)  # it looks at the queue each second; were it late, it would only stop sooner
        worker_.process.terminate()
        assert worker_.process.wait(20) == 0, worker_.log()


# -- docker compose --------------------------------------------------------------------------------


def test_make_up_starts_the_worker_again() -> None:
    """Every service, not only the worker: after a reboot Docker starts those with a policy and no other. And
    ``unless-stopped``: ``on-failure`` leaves them down after a reboot, ``always`` undoes a ``docker compose
    stop`` at the next one."""
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    assert {name: service.get("restart") for name, service in services.items()} == dict.fromkeys(
        ["db", "sim", "api", "worker"], "unless-stopped"
    )
