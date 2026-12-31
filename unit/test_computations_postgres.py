"""An older return (ISS-0081) while it is redrafted, edited, sent for review or read at the same moment, and two
workers that complete one task, on real PostgreSQL. Each pair overlaps for certain (test_returns_postgres's
harness: the second waits for a lock the first holds, or overtakes it) and both orders are tried: an older
version never goes on, one just redrafted is never held back, and nobody deadlocks.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_returns_postgres import (  # noqa: F401 - ``pg`` and ``team`` are fixtures
    CESS,
    OVERLAP,
    PG,
    Racer,
    _edit,
    _overlap,
    _race,
    pg,
    team,
)
from test_returns_workflow import PAYLOAD, _auth

from app import audit, computations, queue
from app.api import create_app
from app.computations import REVISIONS
from app.models import Return, ReturnComputations, Task, TaskComputations, User
from app.returns import workflow
from app.schemas import AgentResult, Outcome

pytestmark = pytest.mark.postgres

TABLES = ("task_computations", "return_computations")


def _raise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(REVISIONS, "GSTR-3B", REVISIONS["GSTR-3B"] + 1)


def _older(db: PG, return_id: str) -> bool:
    with db.factory() as s:
        return computations.return_is_older(s, s.get_one(Return, return_id))


def _redrafting(db: PG, people: dict[str, str]) -> Racer:
    """A redraft in a thread of its own, claimed and paused at ``D:compute``, where it holds no lock. It pauses
    again at ``D:recorded``, with the draft recorded and the return locked."""
    db.queue_draft(people["preparer"])
    db.pauses.add("D:compute", "D:recorded")
    drafting = Racer("D", db.run_draft)
    db.pauses.reached("D:compute")
    return drafting


def _review(db: PG, people: dict[str, str], version: str) -> Callable[[], str]:
    run = db.act(people["preparer"], lambda s, u: workflow.dry_run(s, u, people["return"], version).row.id)
    return lambda: db.tx(
        lambda s: (
            workflow.request_review(
                s, s.get_one(User, people["manager"]), people["return"], version, run
            ).state
        )
    )


@pytest.mark.parametrize("first_action", ["redraft", "review"])
def test_a_review_beside_the_redraft_that_gives_the_same_version(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    first_action: str,
) -> None:
    """The version does not tell the two apart, only the record does. Redraft first: the review waits for it and
    goes ahead. Review first: it is refused, and the redraft that waited goes ahead."""
    return_id = team["return"]
    pg.form.cess = "0.00"
    pg.draft(team["preparer"])
    version = pg.ret(return_id).version
    review = _review(pg, team, version)
    _raise(monkeypatch)
    assert _older(pg, return_id)
    drafting = _redrafting(pg, team)
    if first_action == "redraft":
        pg.pauses.go("D:compute")
        pg.pauses.reached("D:recorded")
        reviewing = Racer("R", review)
        assert _overlap(pg, "D:recorded", reviewing), OVERLAP
        assert (reviewing.done().error, reviewing.value) == (None, "in_review")
    else:
        pg.pauses.add("R:held")
        reviewing = Racer("R", review)
        pg.pauses.reached("R:held")
        pg.pauses.go("D:recorded")
        pg.pauses.go("D:compute")
        assert _overlap(pg, "R:held", drafting), OVERLAP
        assert isinstance(reviewing.done().error, workflow.Conflict)
        assert "older computation" in str(reviewing.error)
    assert drafting.done().error is None
    assert (pg.ret(return_id).version, _older(pg, return_id)) == (version, False)
    if first_action == "review":
        assert review() == "in_review"
    pg.chain_ok()


@pytest.mark.parametrize("first_action", ["redraft", "edit"])
def test_an_edit_beside_a_redraft_is_as_old_as_the_version_it_changed(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    first_action: str,
) -> None:
    """The same version before and after the redraft, so the edit is not refused in either order. Redraft first:
    it changed the new one. Edit first: it changed the older one, and the redraft is refused."""
    return_id = team["return"]
    version = pg.ret(return_id).version
    _raise(monkeypatch)
    drafting = _redrafting(pg, team)

    def edit() -> str:
        return pg.tx(
            lambda s: (
                workflow.edit(s, s.get_one(User, team["manager"]), return_id, version, [_edit(CESS)]).version
            )
        )

    if first_action == "redraft":
        pg.pauses.go("D:compute")
        pg.pauses.reached("D:recorded")
        editing = Racer("E", edit)
        assert _overlap(pg, "D:recorded", editing), OVERLAP
    else:
        pg.pauses.add("E:held")
        editing = Racer("E", edit)
        pg.pauses.reached("E:held")
        pg.pauses.go("D:recorded")
        pg.pauses.go("D:compute")
        assert _overlap(pg, "E:held", drafting), OVERLAP
    assert (drafting.done().error, editing.done().error) == (None, None)
    outcome = pg.task(drafting.value).outcome
    assert outcome == ("unknown" if first_action == "redraft" else "refused")
    assert pg.ret(return_id).version == editing.value
    assert _older(pg, return_id) is (first_action == "edit")
    pg.chain_ok()


@pytest.mark.parametrize("read", ["older", "new"])
def test_what_is_said_of_a_version_that_was_read_stays_true_after_a_redraft(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    read: str,
) -> None:
    """A reader has the return, and the flag is asked for a moment later. A redraft to other figures in between
    says nothing of the figures the reader has."""
    if read == "older":
        _raise(monkeypatch)
    with pg.factory() as s:
        ret = s.get_one(Return, team["return"])
        pg.form.cess = "5.00"
        pg.draft(team["preparer"])
        assert computations.return_is_older(s, ret) is (read == "older")
        s.refresh(ret)
        assert computations.return_is_older(s, ret) is False


def _two_workers(
    db: PG, monkeypatch: pytest.MonkeyPatch, revisions: dict[str, int]
) -> tuple[Callable[[], None], Callable[[], tuple[str | None, list[dict[str, int]], bool]]]:
    """A bank reconciliation, and what completes it for the thread that calls it, worker A or B, with that worker's
    revision (a version from before ISS-0076 stores a run that outlived its lease too); and what is there
    afterwards: the summary, the records in order and the flag, with revision 2 as today's."""
    payload = {k: v for k, v in PAYLOAD.items() if k not in ("form", "jurisdiction")} | {"kind": "bank"}
    with db.factory.begin() as s:
        task_id = queue.enqueue(
            s, tenant_id="firm-a", task_type="reconcile.requested", payload=payload, actor="test"
        ).id
    now = computations.revisions_now

    def complete() -> None:
        answer = AgentResult(outcome=Outcome.OK, summary=f"by {revisions[threading.current_thread().name]}")
        db.tx(lambda s: queue.complete(s, s.get_one(Task, task_id), answer, actor="agent:reconcile"))

    def of_this_worker(computation: str) -> dict[str, int]:
        name = threading.current_thread().name
        return {computation: revisions[name]} if name in revisions else now(computation)

    def afterwards() -> tuple[str | None, list[dict[str, int]], bool]:
        with db.factory() as s:
            task = s.get_one(Task, task_id)
            kept = s.scalars(select(TaskComputations.revisions).order_by(TaskComputations.seq)).all()
            return task.summary, list(kept), computations.task_is_older(s, task)

    monkeypatch.setattr(computations, "revisions_now", of_this_worker)
    monkeypatch.setitem(REVISIONS, "bank", 2)
    return complete, afterwards


@pytest.mark.parametrize("last", ["older", "newer"])
def test_two_workers_complete_one_task_at_once_and_the_record_is_that_of_the_result_that_stays(
    pg: PG,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    last: str,
) -> None:
    """The second waits for the first."""
    revisions = {"A": 1, "B": 2} if last == "newer" else {"A": 2, "B": 1}
    complete, afterwards = _two_workers(pg, monkeypatch, revisions)
    pg.pauses.add("A:held")
    first = Racer("A", complete)
    second = _race(pg, first, "A:held", complete)
    assert (first.error, second.error) == (None, None)
    records = [{"bank": revisions["A"]}, {"bank": revisions["B"]}]
    assert afterwards() == (f"by {revisions['B']}", records, last == "older")


@pytest.mark.parametrize("last", ["older", "newer"])
def test_a_worker_overtaken_before_it_has_the_audit_chain_also_leaves_the_last_record(
    pg: PG,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    last: str,
) -> None:
    """A stands just before the chain's lock with all it is going to store, and B completes the task meanwhile.
    A's result is the one that stays, so its record has to come after B's: written before the lock, an
    older result would have a new one's record."""
    revisions = {"A": 1, "B": 2} if last == "older" else {"A": 2, "B": 1}
    complete, afterwards = _two_workers(pg, monkeypatch, revisions)
    append = audit.append

    def pause_first(*args: Any, **kwargs: Any) -> Any:
        pg.pauses.here("chain")
        return append(*args, **kwargs)

    monkeypatch.setattr(audit, "append", pause_first)
    pg.pauses.add("A:chain")
    first = Racer("A", complete)
    pg.pauses.reached("A:chain")
    assert Racer("B", complete).done().error is None
    pg.pauses.go("A:chain")
    assert first.done().error is None
    records = [{"bank": revisions["B"]}, {"bank": revisions["A"]}]
    assert afterwards() == (f"by {revisions['A']}", records, last == "older")
    pg.chain_ok()


def test_a_postgresql_installation_upgrades_by_starting(pg: PG, team: dict[str, str]) -> None:  # noqa: F811
    with pg.engine.begin() as conn:
        for table in TABLES:
            conn.execute(text(f"DROP TABLE {table}"))
    auth = _auth(pg.factory, team["manager"])
    with TestClient(create_app(pg.settings)) as api:
        (listed,) = api.get("/api/returns", headers=auth).json()
        assert listed["older_computation"] is True
        pg.draft(team["preparer"])
        (listed,) = api.get("/api/returns", headers=auth).json()
        assert listed["older_computation"] is False
    with pg.engine.connect() as conn:
        guarded = conn.execute(
            text("SELECT tgrelid::regclass::text FROM pg_trigger WHERE NOT tgisinternal")
        ).scalars()
        assert set(TABLES) <= set(guarded)
    with pg.factory() as s:
        assert [r.revisions for r in s.scalars(select(ReturnComputations))] == [
            {"GSTR-3B": 1, "gstr2b_itc": 3}
        ]
