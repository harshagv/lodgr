"""What a firm sees of its own tasks (ISS-0079, ``queue.state``), where the acceptance cases
(tests/scenarios/test_waiting_tasks.py) cannot look without waiting ten minutes: a lease that ended. Also that what
it calls waiting is what a worker would take or give back, on SQLite and on PostgreSQL. And that a task is never done
with a result that nobody could open (ISS-0127).

The PostgreSQL cases run only with ``-m postgres`` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from payloads import VALID_PAYLOADS
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from app import identity, queue
from app.agents import AGENTS, Agent, AgentContext
from app.db import Base, init_db, make_engine, make_session_factory
from app.identity import Role
from app.models import AuditEvent, Task, Tenant, utcnow
from app.orchestrator import LEASE, Orchestrator
from app.schemas import AgentResult, EmittedTask, Outcome
from app.task_types import Payload

NOW = datetime(2026, 9, 30, 12, 0)
SECOND, MINUTE, TICK = timedelta(seconds=1), timedelta(minutes=1), timedelta(microseconds=1)
NOTHING = queue.QueueState(waiting=0, oldest_waiting_since=None, running=0)


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def db(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    """firm-a and firm-b without tasks, on a fresh SQLite file or on the scratch PostgreSQL database."""
    overrides = {"DATABASE_URL": request.getfixturevalue("pg_url")} if request.param == "postgres" else {}
    engine = make_engine(make_settings(tmp_path, **overrides).database_url)
    Base.metadata.drop_all(engine)
    init_db(engine)
    made = make_session_factory(engine)
    with made.begin() as s:
        s.add_all([Tenant(id="firm-a", name="Firm A"), Tenant(id="firm-b", name="Firm B")])
    yield made
    engine.dispose()


def _task(status: str, *, due: datetime = NOW, locked: datetime | None = None, **more: Any) -> Task:
    values = {"tenant_id": "firm-a", "task_type": "digest.requested", "agent": "watchdog", "payload": {}}
    taken = {} if locked is None else {"locked_at": locked, "locked_by": "gone", "attempts": 1}
    return Task(status=status, run_after=due, created_at=due, **(values | taken | more))


def _add(db: sessionmaker[Session], *tasks: Task) -> None:
    with db.begin() as s:
        s.add_all(tasks)


def _state(db: sessionmaker[Session], now: datetime = NOW, firm: str = "firm-a") -> queue.QueueState:
    with db() as s:
        return queue.state(s, firm, lease=LEASE, now=now)


def _waits(count: int, since: datetime, running: int = 0) -> queue.QueueState:
    return queue.QueueState(waiting=count, oldest_waiting_since=since.replace(tzinfo=UTC), running=running)


def test_a_task_whose_lease_ended_waits_from_then_on(db: sessionmaker[Session]) -> None:
    """From the end of the lease, not from when the worker took it or the firm asked for it. A worker that comes gives
    it back, to be tried again half a minute later: until then it does not wait, and then it does again."""
    _add(db, _task("queued", due=NOW - MINUTE))
    claimed = queue.claim(db, "gone", now=NOW)
    assert claimed is not None
    end = NOW + LEASE
    assert _state(db, now=end) == queue.QueueState(waiting=0, oldest_waiting_since=None, running=1)
    assert _state(db, now=end + TICK) == _state(db, now=end + 60 * MINUTE) == _waits(1, end)

    back = end + 60 * MINUTE
    assert queue.requeue_stale(db, lease=LEASE, now=back) == 1
    again = back + queue.RETRY_DELAY
    assert _state(db, now=back) == _state(db, now=again - TICK) == NOTHING
    assert _state(db, now=again) == _state(db, now=again + MINUTE) == _waits(1, again)


def test_a_task_out_of_attempts_waits_until_a_worker_says_that_it_failed(db: sessionmaker[Session]) -> None:
    """Its last worker is gone, and nobody has said so yet: it is no task that failed, and nobody is at work on it."""
    _add(db, _task("running", locked=NOW - LEASE - SECOND, attempts=3, max_attempts=3))
    assert _state(db) == _waits(1, NOW - SECOND)
    assert queue.requeue_stale(db, lease=LEASE, now=NOW) == 1
    with db() as s:
        assert s.scalars(select(Task.status)).all() == ["failed"]
    assert _state(db) == NOTHING


@pytest.mark.parametrize("first", ["queued", "running"])
def test_the_time_is_that_of_whichever_waits_longest(db: sessionmaker[Session], first: str) -> None:
    queued, ended = (NOW - 9 * MINUTE, NOW - 5 * MINUTE)
    if first == "running":
        queued, ended = ended, queued
    _add(
        db,
        _task("queued", due=queued),
        _task("queued", due=NOW - MINUTE),
        _task("running", locked=ended - LEASE),
        _task("running", locked=NOW - MINUTE - LEASE),
        _task("running", locked=NOW - MINUTE),
    )
    assert _state(db) == _waits(4, NOW - 9 * MINUTE, running=1)


def test_what_waits_is_what_a_worker_would_take_or_give_back(db: sessionmaker[Session]) -> None:
    """At every moment around the ends of the waits and the leases of a mixed queue, to the microsecond. Tasks that are
    finished, or another firm's, are neither."""
    due = [NOW + i * MINUTE for i in range(4)]
    _add(
        db,
        *(_task("queued", due=d) for d in due),
        *(_task("running", locked=d - LEASE) for d in due),
        *(_task(status, locked=NOW - 2 * LEASE) for status in ("done", "failed")),
    )
    _add(db, _task("queued", due=NOW - LEASE, tenant_id="firm-b"))
    for moment in (NOW - MINUTE, *(d + step for d in due for step in (-TICK, timedelta(0), TICK))):
        to_take, to_give_back = sum(d <= moment for d in due), sum(d < moment for d in due)
        seen = _state(db, now=moment)
        assert (seen.waiting, seen.running) == (to_take + to_give_back, 4 - to_give_back), moment
        assert seen.oldest_waiting_since == (due[0].replace(tzinfo=UTC) if seen.waiting else None)
        assert _state(db, now=moment, firm="firm-b") == _waits(1, NOW - LEASE)
    # A worker does give back and take exactly these.
    last = due[-1] + TICK
    assert _state(db, now=last) == _waits(8, NOW)
    assert queue.requeue_stale(db, lease=LEASE, now=last) == 4
    claimed = [queue.claim(db, "w", now=last) for _ in range(6)]
    assert [t.run_after for t in claimed if t is not None] == [NOW - LEASE, *due]
    assert _state(db, now=last) == queue.QueueState(waiting=0, oldest_waiting_since=None, running=4)


def test_one_statement_reads_the_queue(db: sessionmaker[Session]) -> None:
    """Of two, the second could count a task again that a worker took after the first (PostgreSQL)."""
    statements: list[str] = []
    engine: Engine = db.kw["bind"]

    def note(_conn: Any, _cur: Any, statement: str, *_rest: Any) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", note)
    _state(db)
    event.remove(engine, "before_cursor_execute", note)
    assert len([s for s in statements if "FROM tasks" in s]) == 1


# -- GET /api/queue ---------------------------------------------------------------------------------


def _token(factory: sessionmaker[Session], role: Role) -> dict[str, str]:
    with factory.begin() as s:
        user = identity.create_user(
            s,
            tenant_id="firm-a",
            name=f"{role} (synthetic)",
            role=role,
            membership_body=None,
            membership_number=None,
            client_id=None,
            actor="test",
        )
        return {"Authorization": f"Bearer {identity.issue_token(s, user, label=None, actor='test').token}"}


def test_the_api_goes_by_the_workers_lease(api: TestClient, factory: sessionmaker[Session]) -> None:
    """One task was taken eleven minutes ago and one nine: with a lease of ten minutes the first waits, for one minute."""
    now = utcnow()
    _add(factory, *(_task("running", locked=now - n * MINUTE) for n in (11, 9)))
    answer = api.get("/api/queue", headers=_token(factory, Role.VIEWER))
    assert answer.status_code == 200
    since = (now - 11 * MINUTE + LEASE).replace(tzinfo=UTC)
    body = answer.json()
    assert datetime.fromisoformat(body.pop("oldest_waiting_since")) == since
    assert body == {"waiting": 1, "running": 1}
    assert set(asdict(NOTHING)) == {*body, "oldest_waiting_since"}


def test_the_tenant_header_alone_is_not_enough(api: TestClient) -> None:
    """Demo and test modes accept it where they always did, and nowhere else."""
    assert api.get("/api/queue", headers={"X-Lodgr-Tenant": "firm-a"}).status_code == 401


# -- A result that nobody could open (ISS-0127) -----------------------------------------------------

HALF = "SECRET\ud83d"  # with the first half of an emoji


class _Answers(Agent):
    info: ClassVar = AGENTS["watchdog"].info

    def __init__(self, **result: Any) -> None:
        self.result = {"outcome": Outcome.OK, "summary": "a digest"} | result

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(**self.result)


def _after(db: sessionmaker[Session], tmp_path: Path, **result: Any) -> tuple[Task, list[str]]:
    """A task, at its last attempt, whose agent returned ``result``; and what the audit log has of it."""
    task = _task("queued", due=utcnow(), payload=VALID_PAYLOADS["digest.requested"], max_attempts=1)
    _add(db, task)
    Orchestrator(db, make_settings(tmp_path), agents={**AGENTS, "watchdog": _Answers(**result)}).run_once()
    with db() as s:
        events = select(AuditEvent.action).where(AuditEvent.subject == task.id).order_by(AuditEvent.seq)
        return s.get_one(Task, task.id), list(s.scalars(events))


def _deep(levels: int) -> Any:
    value: Any = "x"
    for _ in range(levels):
        value = {"a": value}
    return value


NOT_SENDABLE: dict[str, tuple[dict[str, Any], str]] = {
    "missing": ({"missing": ["client", HALF]}, "missing.1: the text holds half of a character"),
    "data": ({"data": {"results": [{"status": HALF}]}}, "data.results.0.status: the text holds half of a"),
    "a text only in JSON": ({"data": {"a": Path(HALF)}}, "data.a: the text holds half of a character"),
    "emits": (
        {"emits": [EmittedTask(task_type="document.classified", payload={"doc_type": HALF})]},
        "emits.0.payload.doc_type: the text holds half of a character",
    ),
    # So deep that it could be stored, and not be opened.
    "nested": ({"data": _deep(254)}, "data: lists and objects are nested more than 100 deep"),
}


@pytest.mark.parametrize(
    ("result", "said"),
    [
        *((result, f"UnsendableResult: {where}") for result, where in NOT_SENDABLE.values()),
        ({"data": {"a": {HALF: 1}}}, "UnsendableResult: data.a: the name of a key holds half of a character"),
        # The name of a key can be anything. The error has nothing of it that PostgreSQL cannot store.
        (
            {"data": {"a\0b": ({"n" * 9000: HALF},)}},
            f"UnsendableResult: data.a\ufffdb.0.{'n' * 100}…: the text holds half of a character",
        ),
        ({"summary": HALF}, "ValidationError: 1 validation error for AgentResult\nsummary\n"),
    ],
    ids=[*NOT_SENDABLE, "the name of a key", "odd names around it", "summary"],
)
def test_a_result_that_no_answer_can_carry_fails_with_its_place(
    db: sessionmaker[Session], tmp_path: Path, result: dict[str, Any], said: str
) -> None:
    task, events = _after(db, tmp_path, **result)
    assert (task.status, task.outcome, task.summary, task.result) == ("failed", None, None, None)
    assert task.error is not None and task.error.startswith(said) and "SECRET" not in task.error
    assert events == ["task.claimed", "task.failed"]


@pytest.mark.parametrize("result", [result for result, _ in NOT_SENDABLE.values()], ids=NOT_SENDABLE)
def test_whoever_completes_a_task_stores_no_such_result(
    db: sessionmaker[Session], result: dict[str, Any]
) -> None:
    task = _task("running", locked=NOW)
    _add(db, task)
    answer = AgentResult(outcome=Outcome.OK, summary="a digest", **result)
    with db() as s:
        with pytest.raises(queue.UnsendableResult):
            queue.complete(s, s.get_one(Task, task.id), answer, actor="test")
        s.commit()  # even then
        assert (s.get_one(Task, task.id).status, s.scalars(select(AuditEvent)).all()) == ("running", [])


def test_an_odd_result_that_can_be_opened_is_stored_as_ever(
    db: sessionmaker[Session], tmp_path: Path
) -> None:
    """A request may have none of these (app/storable.py), but a task with them is fine."""
    data = {"nul": "a\0b", "not a number": float("nan"), "n" * 101: {5: _deep(95)}, "many": [0] * 100_001}
    listed = {"one after the other": (n for n in "ab")}
    task, events = _after(db, tmp_path, data=data | listed, missing=["a \U0001f600 that is whole"])
    assert (task.status, task.outcome, events) == ("done", "ok", ["task.claimed", "task.completed"])
    assert task.result is not None and json.dumps(task.result, ensure_ascii=False).encode()
    as_json = {"not a number": None, "n" * 101: {"5": _deep(95)}, "one after the other": ["a", "b"]}
    assert task.result["data"] == data | as_json
