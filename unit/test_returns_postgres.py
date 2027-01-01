"""The M3 concurrency guarantees on real PostgreSQL (ISS-0037 part 1): every row lock the return
workflow, the returns service and bootstrap take, the audit chain's advisory lock under concurrent
M3 writes, and ISS-0032's client-scoped task lookup (a JSON path in the WHERE clause).

Each race is made to overlap deterministically, never by timing: the first transaction runs until
it has taken its locks and written, then stays open at a pause point; the second starts, and the
test waits until PostgreSQL reports a backend waiting for a lock before letting the first commit.
Every outcome is then checked against the legal serial orders (first then second), and the audit
chain is verified.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select, text, update
from sqlalchemy.orm import Session, sessionmaker
from test_returns_workflow import KNOWN, OTHER, PAYLOAD, TwoFigureForm

from app import audit, identity, queue
from app.api import create_app
from app.config import Settings
from app.db import Base, init_db, make_engine, make_session_factory
from app.identity import MembershipBody, Role
from app.models import (
    AuditEvent,
    Client,
    Return,
    ReturnApproval,
    ReturnApprovalInvalidation,
    ReturnDryRun,
    ReturnExportRecord,
    ReturnReopening,
    ReturnVersion,
    Task,
    Tenant,
    User,
    utcnow,
)
from app.orchestrator import LEASE, Orchestrator
from app.returns import drafting, service, workflow
from app.schemas import FigureEdit

pytestmark = pytest.mark.postgres

T = TypeVar("T")
TIMEOUT = 30.0
OVERLAP = "the second transaction never waited for the first: the race did not overlap"
CESS = {"field": OTHER, "amount": "12.00", "note": "from the client's letter"}


class Pauses:
    """Points where a named thread stops until the test lets it go (``<thread>:<point>``). A thread
    with no pause added at a point runs straight through it."""

    def __init__(self) -> None:
        self._gates: dict[str, tuple[threading.Event, threading.Event]] = {}

    def add(self, *keys: str) -> None:
        for key in keys:
            self._gates[key] = (threading.Event(), threading.Event())

    def here(self, point: str) -> None:
        gate = self._gates.get(f"{threading.current_thread().name}:{point}")
        if gate is not None:
            reached, go = gate
            reached.set()
            go.wait(TIMEOUT)

    def reached(self, key: str) -> None:
        assert self._gates[key][0].wait(TIMEOUT), f"{key} was never reached"

    def go(self, key: str) -> None:
        self._gates[key][1].set()

    def release_all(self) -> None:
        for _, go in self._gates.values():
            go.set()


class Racer:
    """``fn`` in its own thread named ``name``; ``value`` or ``error`` once it has finished."""

    def __init__(self, name: str, fn: Callable[[], Any]) -> None:
        self.value: Any = None
        self.error: Exception | None = None
        self.thread = threading.Thread(target=self._run, args=(fn,), name=name, daemon=True)
        self.thread.start()

    def _run(self, fn: Callable[[], Any]) -> None:
        try:
            self.value = fn()
        except Exception as exc:  # noqa: BLE001 - the test asserts which refusal it was
            self.error = exc

    def done(self) -> Racer:
        self.thread.join(TIMEOUT)
        assert not self.thread.is_alive(), f"{self.thread.name} never finished"
        return self


class FormWithPause(TwoFigureForm):
    """test_returns_workflow's two-figure GSTR-3B computation, with a pause point ``compute``: a
    draft task stopped there has been claimed and prechecked, and holds no lock."""

    def __init__(self, pauses: Pauses) -> None:
        super().__init__()
        self.pauses = pauses

    def __call__(self, request: drafting.DraftRequest) -> drafting.FormDraft:
        self.pauses.here("compute")
        return super().__call__(request)


@dataclass
class PG:
    engine: Engine
    factory: sessionmaker[Session]
    settings: Settings
    pauses: Pauses
    form: FormWithPause

    def tx(self, fn: Callable[[Session], T]) -> T:
        """``fn`` in one transaction, which pauses at ``held`` (locks taken, writes flushed, not yet
        committed or rolled back) before it ends."""
        with self.factory.begin() as s:
            try:
                return fn(s)
            finally:
                self.pauses.here("held")

    def user(self, role: Role, number: str | None = None, tenant: str = "firm-a") -> str:
        with self.factory.begin() as s:
            return identity.create_user(
                s,
                tenant_id=tenant,
                name=f"{role} (synthetic)",
                role=role,
                membership_body=MembershipBody.ICAI if number else None,
                membership_number=number,
                client_id=None,
                actor="test",
            ).id

    def queue_draft(self, requester: str, payload: dict[str, Any] = PAYLOAD) -> str:
        with self.factory.begin() as s:
            return queue.enqueue(
                s,
                tenant_id="firm-a",
                task_type=service.DRAFT_TASK,
                payload=payload,
                actor=requester,
                requested_by=requester,
            ).id

    def run_draft(self, worker: str = "w") -> str | None:
        return Orchestrator(self.factory, self.settings, worker_id=worker).run_once()

    def draft(self, requester: str, payload: dict[str, Any] = PAYLOAD) -> str:
        """A new return drafted by ``requester``; its id."""
        task_id = self.queue_draft(requester, payload)
        assert self.run_draft() == task_id
        task = self.task(task_id)
        assert task.status == "done" and task.result is not None, task.error
        return str(task.result["data"]["return_id"])

    def task(self, task_id: str) -> Task:
        with self.factory() as s:
            return s.get_one(Task, task_id)

    def ret(self, return_id: str) -> Return:
        with self.factory() as s:
            return s.get_one(Return, return_id)

    def act(self, user_id: str, fn: Callable[[Session, User], T]) -> T:
        """``fn`` as ``user_id`` in one committed transaction (setup, not a racer)."""
        with self.factory.begin() as s:
            return fn(s, s.get_one(User, user_id))

    def in_review(self, return_id: str, preparer: str) -> str:
        """The preparer enters the unknown cess (flagged untraced), dry-runs and requests review."""
        v1 = self.ret(return_id).version
        version = self.act(preparer, lambda s, u: workflow.edit(s, u, return_id, v1, [_edit(CESS)]).version)
        run = self.act(preparer, lambda s, u: workflow.dry_run(s, u, return_id, version).row.id)
        self.act(preparer, lambda s, u: workflow.request_review(s, u, return_id, version, run))
        return version

    def approved(self, return_id: str, preparer: str, manager: str) -> tuple[str, str]:
        """In review, a fresh dry run and the manager's approval; (version, dry run id)."""
        version = self.in_review(return_id, preparer)
        run = self.act(preparer, lambda s, u: workflow.dry_run(s, u, return_id, version).row.id)
        self.act(manager, lambda s, u: workflow.approve(s, u, return_id, version, [OTHER]))
        return version, run

    def actions(self, *names: str) -> list[str]:
        """The audit chain's actions among ``names``, in chain order."""
        with self.factory() as s:
            return list(
                s.scalars(
                    select(AuditEvent.action).where(AuditEvent.action.in_(names)).order_by(AuditEvent.seq)
                )
            )

    def chain_ok(self) -> None:
        with self.factory() as s:
            report = audit.verify(s)
        assert report.ok, report


def _edit(figure: dict[str, Any]) -> FigureEdit:
    return FigureEdit.model_validate(figure)


def _waits_for_a_lock(engine: Engine, racer: Racer, count: int = 1) -> bool:
    """True once another backend waits for a lock (the racer has run into the held transaction), or
    ``count`` of them do; False if the racer finished without ever waiting."""
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        with engine.begin() as conn:  # a new transaction each time: pg_stat_activity is a snapshot
            waiting = conn.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
                    " AND pid <> pg_backend_pid() AND wait_event_type = 'Lock'"
                )
            ).scalar_one()
        if waiting >= count:
            return True
        if not racer.thread.is_alive():
            return False
        time.sleep(0.01)
    return False


def _overlap(pg: PG, held: str, waiter: Racer) -> bool:
    """Wait until ``waiter`` waits for a lock (or finishes), then let the thread paused at ``held``
    commit. Whether ``waiter`` waited: proof that the two transactions overlapped."""
    pg.pauses.reached(held)
    waited = _waits_for_a_lock(pg.engine, waiter)
    pg.pauses.go(held)
    return waited


def _race(pg: PG, first: Racer, held: str, second: Callable[[], Any]) -> Racer:
    """Once ``first`` is paused at ``held`` with its locks taken, run ``second`` (thread B) into
    them, then let ``first`` commit. Returns B, finished."""
    pg.pauses.reached(held)  # before B starts: B must find the locks already taken
    racer = Racer("B", second)
    waited = _overlap(pg, held, racer)
    first.done()
    racer.done()
    assert waited, OVERLAP
    return racer


@pytest.fixture
def pg(pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[PG]:
    engine = make_engine(pg_url)
    Base.metadata.drop_all(engine)
    init_db(engine)
    factory = make_session_factory(engine)
    with factory.begin() as s:
        s.add_all([Tenant(id="firm-a", name="Firm A"), Tenant(id="firm-c", name="Firm C")])
        s.flush()
        s.add(Client(id="a-client", tenant_id="firm-a", name="A Client", jurisdiction="in"))
    pauses = Pauses()
    form = FormWithPause(pauses)
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), form)
    record_draft = service.record_draft

    def record_then_pause(session: Session, task: Task, draft: Any) -> Any:
        result = record_draft(session, task, draft)
        pauses.here("recorded")  # in the apply transaction: client and return locks held
        return result

    monkeypatch.setattr(service, "record_draft", record_then_pause)
    settings = make_settings(tmp_path, DATABASE_URL=pg_url)
    yield PG(engine, factory, settings, pauses, form)
    pauses.release_all()
    engine.dispose()


@pytest.fixture
def team(pg: PG) -> dict[str, str]:
    """A preparer, two managers and a partner of firm-a, and a draft return the preparer drafted."""
    preparer = pg.user(Role.PREPARER)
    people = {
        "preparer": preparer,
        "manager": pg.user(Role.MANAGER, "990002"),
        "manager2": pg.user(Role.MANAGER, "990003"),
        "partner": pg.user(Role.PARTNER, "990001"),
    }
    return {**people, "return": pg.draft(preparer)}


def _approve(pg: PG, approver: str, return_id: str, version: str) -> Callable[[], str]:
    return lambda: pg.tx(
        lambda s: workflow.approve(s, s.get_one(User, approver), return_id, version, [OTHER]).id
    )


def _reopen(pg: PG, user_id: str, return_id: str) -> Callable[[], str]:
    return lambda: pg.tx(lambda s: workflow.reopen(s, s.get_one(User, user_id), return_id, "recheck").state)


# -- the return row lock (workflow._lock_return, FOR UPDATE) --------------------------------------


def test_two_concurrent_approvals_of_one_return_exactly_one_commits(pg: PG, team: dict[str, str]) -> None:
    return_id = team["return"]
    version = pg.in_review(return_id, team["preparer"])
    pg.pauses.add("A:held")
    first = Racer("A", _approve(pg, team["manager"], return_id, version))
    second = _race(pg, first, "A:held", _approve(pg, team["manager2"], return_id, version))

    assert first.error is None
    assert isinstance(second.error, workflow.Conflict) and "approved" in str(second.error)
    with pg.factory() as s:
        approvals = s.scalars(select(ReturnApproval)).all()
    assert [(a.approved_by, a.version) for a in approvals] == [(team["manager"], version)]
    assert pg.ret(return_id).state == "approved"
    assert pg.actions("return.approved") == ["return.approved"]
    pg.chain_ok()


@pytest.mark.parametrize("first_action", ["approve", "reopen"])
def test_concurrent_approve_and_edit_never_both_commit(
    pg: PG, team: dict[str, str], first_action: str
) -> None:
    """An approval racing a reopen and the edit that follows it: either the approval commits first
    and the reopen invalidates it, or the reopen commits first and the approval is refused. An
    approval of a version the preparer then edits never stays valid."""
    return_id, preparer = team["return"], team["preparer"]
    version = pg.in_review(return_id, preparer)
    approve = _approve(pg, team["manager"], return_id, version)
    reopen = _reopen(pg, preparer, return_id)

    def reopen_then_edit() -> str:
        assert reopen() == "draft"
        cess = {**CESS, "amount": "13.00"}
        return pg.tx(
            lambda s: workflow.edit(s, s.get_one(User, preparer), return_id, version, [_edit(cess)]).version
        )

    pg.pauses.add("A:held")
    if first_action == "approve":
        approving = Racer("A", approve)
        editing = _race(pg, approving, "A:held", reopen_then_edit)
    else:
        editing = Racer("A", reopen_then_edit)
        approving = _race(pg, editing, "A:held", approve)

    assert editing.error is None
    edited = editing.value
    assert edited != version
    ret = pg.ret(return_id)
    assert (ret.state, ret.version) == ("draft", edited)
    with pg.factory() as s:
        rows = service.approval_rows(s, s.get_one(Return, return_id))
        reopening = s.scalars(select(ReturnReopening)).one()
    if first_action == "approve":  # approve, then reopen (invalidating it), then edit
        assert approving.error is None
        assert [(a.version, gone) for a, gone in rows] == [(version, True)]
        assert reopening.from_state == "approved"
        assert pg.actions("return.approved", "return.reopened") == ["return.approved", "return.reopened"]
    else:  # reopen, then the approval is refused: the return is a draft
        assert isinstance(approving.error, workflow.Conflict) and "draft" in str(approving.error)
        assert rows == []
        assert reopening.from_state == "in_review"
        assert pg.actions("return.approved", "return.reopened") == ["return.reopened"]
    pg.chain_ok()


@pytest.mark.parametrize("first_action", ["export", "reopen"])
def test_an_export_racing_a_reopen_is_one_of_the_serial_orders(
    pg: PG, team: dict[str, str], first_action: str
) -> None:
    return_id, preparer = team["return"], team["preparer"]
    version, run = pg.approved(return_id, preparer, team["manager"])

    def export() -> str:
        return pg.tx(
            lambda s: workflow.export(s, s.get_one(User, preparer), return_id, version, run, "json").id
        )

    reopen = _reopen(pg, preparer, return_id)
    pg.pauses.add("A:held")
    if first_action == "export":
        exporting = Racer("A", export)
        reopening = _race(pg, exporting, "A:held", reopen)
    else:
        reopening = Racer("A", reopen)
        exporting = _race(pg, reopening, "A:held", export)

    assert reopening.error is None
    with pg.factory() as s:
        ret = s.get_one(Return, return_id)
        rows = service.approval_rows(s, ret)
        exports = s.scalars(select(ReturnExportRecord)).all()
        reopened = s.scalars(select(ReturnReopening)).one()
        assert service.valid_approval(s, ret, version) is None
    assert ret.state == "draft" and [gone for _, gone in rows] == [True]
    if first_action == "export":  # export, then the reopen (from exported) invalidates the approval
        assert exporting.error is None
        assert [(e.id, e.version, e.approval_id) for e in exports] == [
            (exporting.value, version, rows[0][0].id)
        ]
        assert reopened.from_state == "exported"
        assert pg.actions("return.exported", "return.reopened") == ["return.exported", "return.reopened"]
    else:  # reopen, then the export is refused: nothing is exported
        assert isinstance(exporting.error, workflow.Conflict) and "draft" in str(exporting.error)
        assert exports == []
        assert reopened.from_state == "approved"
        assert pg.actions("return.exported", "return.reopened") == ["return.reopened"]
    pg.chain_ok()


def test_an_export_does_not_wait_for_a_change_of_whoever_approved(
    pg: PG, team: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """It only reads what they hold (ISS-0151). If it waited, three could wait in a circle: the change for a client, a
    draft that holds the client for the return, and the export, which holds the return, for the change."""
    return_id, preparer, manager = team["return"], team["preparer"], team["manager"]
    version, run = pg.approved(return_id, preparer, manager)
    record = identity._record_membership

    def record_then_pause(
        session: Session, user: User
    ) -> None:  # the user is locked, the audit chain not yet
        record(session, user)
        pg.pauses.here("changed")

    def change() -> str:
        return pg.act(
            manager,
            lambda s, u: (
                identity.change_role(
                    s, u, role=Role.VIEWER, membership_body=None, membership_number=None, actor="test"
                ).id
            ),
        )

    monkeypatch.setattr(identity, "_record_membership", record_then_pause)
    pg.pauses.add("A:changed")
    changing = Racer("A", change)
    pg.pauses.reached("A:changed")
    exporting = Racer(
        "B",
        lambda: pg.act(preparer, lambda s, u: workflow.export(s, u, return_id, version, run, "json").id),
    )
    waited = _overlap(pg, "A:changed", exporting)
    assert (changing.done().error, exporting.done().error, waited) == (None, None, False)
    assert pg.actions("return.exported", "user.role_changed") == ["return.exported", "user.role_changed"]
    pg.chain_ok()


# -- the approver's user row (workflow._user_now, FOR SHARE) --------------------------------------


@pytest.mark.parametrize("first_action", ["approve", "demote"])
def test_a_role_change_racing_an_approval_never_approves_with_a_lost_role(
    pg: PG, team: dict[str, str], first_action: str
) -> None:
    """A partner demotes the manager while the manager approves: the approval commits only while
    the manager still is one (it then precedes the demotion in the chain), or it is refused."""
    return_id, manager = team["return"], team["manager"]
    version = pg.in_review(return_id, team["preparer"])
    approve = _approve(pg, manager, return_id, version)

    def demote() -> str:
        return pg.tx(
            lambda s: (
                identity.change_role(
                    s,
                    s.get_one(User, manager),
                    role=Role.PREPARER,
                    membership_body=None,
                    membership_number=None,
                    actor=team["partner"],
                ).role
            )
        )

    pg.pauses.add("A:held")
    if first_action == "approve":
        approving = Racer("A", approve)
        demoting = _race(pg, approving, "A:held", demote)
    else:
        demoting = Racer("A", demote)
        approving = _race(pg, demoting, "A:held", approve)

    assert demoting.error is None and demoting.value == "preparer"
    with pg.factory() as s:
        approvals = s.scalars(select(ReturnApproval)).all()
        assert s.get_one(User, manager).role == "preparer"
    order = pg.actions("return.approved", "user.role_changed")
    if first_action == "approve":
        assert approving.error is None
        assert [(a.approved_by, a.approver_role) for a in approvals] == [(manager, "manager")]
        assert order == ["return.approved", "user.role_changed"]
    else:
        assert isinstance(approving.error, workflow.Forbidden) and "preparer" in str(approving.error)
        assert approvals == [] and pg.ret(return_id).state == "in_review"
        assert order == ["user.role_changed"]
    pg.chain_ok()


# The four preparing actions (ISS-0048): each re-reads its user under the same FOR SHARE as approve.
_EVENT = {
    "edit": "return.edited",
    "dry_run": "return.dry_run",
    "request_review": "return.review_requested",
    "reopen": "return.reopened",
}


def _footprint(pg: PG, return_id: str) -> dict[str, Any]:
    """Everything the four preparing actions write: the return's state and version, its versions,
    dry runs, reopenings, approval invalidations and preparers, and the audit chain (action, actor)."""
    with pg.factory() as s:
        ret = s.get_one(Return, return_id)

        def count(model: Any) -> int:
            return len(s.scalars(select(model).where(model.return_id == return_id)).all())

        return {
            "state": ret.state,
            "version": ret.version,
            "versions": count(ReturnVersion),
            "dry_runs": count(ReturnDryRun),
            "reopenings": count(ReturnReopening),
            "invalidations": count(ReturnApprovalInvalidation),
            "prepared_by": service.prepared_by(s, ret),
            "events": [(e.action, e.actor) for e in s.scalars(select(AuditEvent).order_by(AuditEvent.seq))],
        }


@pytest.mark.parametrize("to", ["viewer", "client"])
@pytest.mark.parametrize("first_action", ["action", "demote"])
@pytest.mark.parametrize("action", list(_EVENT))
def test_a_role_change_racing_a_preparing_action_never_acts_with_a_lost_role(
    pg: PG, team: dict[str, str], action: str, first_action: str, to: str
) -> None:
    """A partner demotes a preparer (to viewer, or to client of another client than the return's)
    while the preparer edits, dry-runs, requests review of or reopens the return: either the action
    commits first and the demotion after it (in that order in the chain), or the demotion commits
    first and the action is Forbidden naming the role held now, and writes nothing."""
    return_id, preparer = team["return"], team["preparer"]
    actor = pg.user(Role.PREPARER)  # not yet among the return's preparers
    with pg.factory.begin() as s:
        s.add(Client(id="b-client", tenant_id="firm-a", name="B Client", jurisdiction="in"))
    version = pg.ret(return_id).version
    run = ""
    if action == "request_review":  # a draft with no unknown figure and a dry run of it
        version = pg.act(
            preparer, lambda s, u: workflow.edit(s, u, return_id, version, [_edit(CESS)]).version
        )
        run = pg.act(preparer, lambda s, u: workflow.dry_run(s, u, return_id, version).row.id)
    elif action == "reopen":  # approved, so a reopen would invalidate the manager's approval
        version, _ = pg.approved(return_id, preparer, team["manager"])

    def act(s: Session, user: User) -> Any:
        if action == "edit":
            return workflow.edit(s, user, return_id, version, [_edit(CESS)])
        if action == "dry_run":
            return workflow.dry_run(s, user, return_id, version)
        if action == "request_review":
            return workflow.request_review(s, user, return_id, version, run)
        return workflow.reopen(s, user, return_id, "recheck")

    def acting() -> Any:
        return pg.tx(lambda s: act(s, s.get_one(User, actor)))

    def demote() -> str:
        return pg.tx(
            lambda s: (
                identity.change_role(
                    s,
                    s.get_one(User, actor),
                    role=Role(to),
                    membership_body=None,
                    membership_number=None,
                    actor=team["partner"],
                    client_id="b-client" if to == "client" else None,
                ).role
            )
        )

    before = _footprint(pg, return_id)
    pg.pauses.add("A:held")
    if first_action == "action":
        working = Racer("A", acting)
        demoting = _race(pg, working, "A:held", demote)
    else:
        demoting = Racer("A", demote)
        working = _race(pg, demoting, "A:held", acting)

    assert demoting.error is None and demoting.value == to
    after = _footprint(pg, return_id)
    if first_action == "action":  # the action, then the demotion, in that order in the chain
        assert working.error is None
        assert after["events"] == [
            *before["events"],
            (_EVENT[action], actor),
            ("user.role_changed", team["partner"]),
        ]
        changed = {key for key in before if before[key] != after[key]}
        assert (
            changed
            == {
                "edit": {"version", "versions", "prepared_by", "events"},
                "dry_run": {"dry_runs", "events"},
                "request_review": {"state", "events"},
                "reopen": {"state", "reopenings", "invalidations", "events"},
            }[action]
        )
        if action == "edit":
            assert after["prepared_by"] == [*before["prepared_by"], actor]
    else:  # the demotion, then the action is refused with the role held now and writes nothing
        assert isinstance(working.error, workflow.Forbidden), working.error
        assert f"role {to} may not" in str(working.error)
        assert after == {**before, "events": [*before["events"], ("user.role_changed", team["partner"])]}
    pg.chain_ok()


# -- drafting and redrafting (service.py: FOR UPDATE on the return and the client) ----------------


@pytest.mark.parametrize("first_action", ["edit", "redraft"])
def test_a_redraft_racing_an_edit_never_both_commit(pg: PG, team: dict[str, str], first_action: str) -> None:
    """A redraft (the cess is now computed, so the content changes) and a hand edit of the draft:
    edit first and the redraft is refused (it would discard a hand-set figure); redraft first and
    the edit of the old version is a conflict."""
    return_id, preparer = team["return"], team["preparer"]
    v1 = pg.ret(return_id).version
    pg.form.cess = "0.00"
    task_id = pg.queue_draft(preparer)

    def edit() -> str:
        figure = {"field": KNOWN, "amount": "7000.00", "note": "credit note"}
        return pg.tx(
            lambda s: workflow.edit(s, s.get_one(User, preparer), return_id, v1, [_edit(figure)]).version
        )

    if first_action == "edit":
        # The redraft is claimed and prechecked (no hand-set figure yet) and is computing when the
        # edit takes the return; it then records under service._find's lock.
        pg.pauses.add("R:compute", "A:held")
        redrafting = Racer("R", pg.run_draft)
        pg.pauses.reached("R:compute")
        editing = Racer("A", edit)
        pg.pauses.reached("A:held")
        pg.pauses.go("R:compute")
        assert _overlap(pg, "A:held", redrafting), OVERLAP
        editing.done()
        redrafting.done()
    else:
        pg.pauses.add("R:recorded")
        redrafting = Racer("R", pg.run_draft)
        editing = _race(pg, redrafting, "R:recorded", edit)

    assert redrafting.error is None and redrafting.value == task_id
    task = pg.task(task_id)
    ret = pg.ret(return_id)
    if first_action == "edit":
        assert editing.error is None
        assert task.outcome == "refused" and KNOWN in (task.summary or "")
        assert ret.version == editing.value != v1
        assert pg.actions("return.drafted", "return.edited")[-1] == "return.edited"
    else:
        assert isinstance(editing.error, workflow.Conflict) and "current version" in str(editing.error)
        assert task.outcome == "ok" and task.result is not None
        assert task.result["data"]["new_version"] is True
        assert ret.version == task.result["data"]["version"] != v1
        assert "return.edited" not in pg.actions("return.edited")
    assert ret.state == "draft"
    pg.chain_ok()


def test_two_concurrent_first_drafts_of_one_return_make_one_return(pg: PG) -> None:
    """Two draft tasks for a return that does not exist yet, both past their precheck: the second
    waits on the client lock (service.record_draft), then finds the first's return and records an
    unchanged version, instead of inserting a second return."""
    preparer = pg.user(Role.PREPARER)
    first_task, second_task = pg.queue_draft(preparer), pg.queue_draft(preparer)
    pg.pauses.add("W1:compute", "W2:compute", "W1:recorded")
    w1 = Racer("W1", lambda: pg.run_draft("w1"))
    pg.pauses.reached("W1:compute")
    w2 = Racer("W2", lambda: pg.run_draft("w2"))
    pg.pauses.reached("W2:compute")
    pg.pauses.go("W1:compute")
    pg.pauses.reached("W1:recorded")
    pg.pauses.go("W2:compute")
    assert _overlap(pg, "W1:recorded", w2), OVERLAP
    w1.done()
    w2.done()

    assert (w1.error, w2.error) == (None, None)
    assert (w1.value, w2.value) == (first_task, second_task)
    with pg.factory() as s:
        returns = s.scalars(select(Return)).all()
    assert len(returns) == 1
    results = [pg.task(t) for t in (first_task, second_task)]
    assert [t.status for t in results] == ["done", "done"]
    data = [t.result["data"] for t in results if t.result is not None]
    assert [(d["return_id"], d["created"]) for d in data] == [(returns[0].id, True), (returns[0].id, False)]
    assert data[1]["new_version"] is False
    pg.chain_ok()


def _lease_ends(pg: PG) -> int:
    """How many tasks go back to the queue once every lease has ended."""
    given_back = queue.requeue_stale(pg.factory, lease=LEASE, now=utcnow() + 2 * LEASE)
    if given_back:
        with pg.factory.begin() as s:
            s.execute(update(Task).values(run_after=Task.created_at))
    return given_back


@pytest.mark.parametrize("newer", ["being recorded", "recorded"])
def test_a_draft_whose_lease_ended_is_not_recorded(pg: PG, team: dict[str, str], newer: str) -> None:
    """ISS-0076: worker A has computed a draft when its lease ends, and worker B, given the task, computes another.
    A then records nothing, and does not wait for B to find out: B's claim is already there to see."""
    task_id = pg.queue_draft(team["preparer"])
    pg.pauses.add("A:compute", "B:recorded")
    late = Racer("A", lambda: pg.run_draft("a"))
    pg.pauses.reached("A:compute")
    assert _lease_ends(pg) == 1
    pg.form.cess = "5.00"
    holder = Racer("B", lambda: pg.run_draft("b"))
    pg.pauses.reached("B:recorded")
    pg.form.cess = None  # as A finds it
    first, second = (late, holder) if newer == "being recorded" else (holder, late)
    for racer in (first, second):
        pg.pauses.go("A:compute" if racer is late else "B:recorded")
        assert racer.done().error is None
    task = pg.task(task_id)
    assert (task.status, task.outcome, task.attempts) == ("done", "ok", 2) and task.result is not None
    with pg.factory() as s:
        _, content = service.current_content(s, s.get_one(Return, team["return"]))
    assert content.figures[1].amount == "5.00"
    assert task.result["data"]["version"] == pg.ret(team["return"]).version
    assert pg.actions("return.drafted", "task.completed") == ["return.drafted", "task.completed"] * 2
    pg.chain_ok()


def test_a_draft_about_to_be_recorded_is_not_given_back(
    pg: PG, team: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The task's lock is taken before those of the client and the return: taken after them, a worker given the task
    in between would wait for these while the first waits for the task."""
    record, given_back = service.record_draft, []

    def lease_ends_first(*args: Any) -> Any:
        given_back.append(_lease_ends(pg))
        return record(*args)

    monkeypatch.setattr(service, "record_draft", lease_ends_first)
    task_id = pg.queue_draft(team["preparer"])
    assert pg.run_draft() == task_id
    assert (given_back, pg.task(task_id).status, pg.task(task_id).attempts) == ([0], "done", 1)
    assert pg.actions("task.completed", "task.retry_scheduled") == ["task.completed"] * 2


# -- bootstrap (identity.bootstrap_partner, FOR UPDATE on the firm) -------------------------------


def test_concurrent_bootstraps_of_one_firm_make_one_partner(pg: PG) -> None:
    def bootstrap(number: str) -> Callable[[], str]:
        return lambda: pg.tx(
            lambda s: (
                identity.bootstrap_partner(
                    s,
                    tenant_id="firm-c",
                    name="Partner (synthetic)",
                    membership_body=MembershipBody.ICAI,
                    membership_number=number,
                )[0].id
            )
        )

    pg.pauses.add("A:held")
    first = Racer("A", bootstrap("770001"))
    second = _race(pg, first, "A:held", bootstrap("770002"))

    assert first.error is None
    assert isinstance(second.error, identity.BootstrapRefused) and "already has a partner" in str(
        second.error
    )
    with pg.factory() as s:
        partners = s.scalars(select(User.id).where(User.tenant_id == "firm-c", User.role == "partner")).all()
    assert partners == [first.value]
    assert pg.actions("user.bootstrapped") == ["user.bootstrapped"]
    pg.chain_ok()


# -- the audit chain (audit.append's advisory lock) under concurrent M3 writes ---------------------


def test_the_audit_chain_stays_verifiable_under_concurrent_writes_to_two_returns(
    pg: PG, team: dict[str, str]
) -> None:
    """Edits of two different returns share no row lock; only the chain's advisory lock orders
    their audit events, so the second append links to the first's hash."""
    preparer = team["preparer"]
    september = team["return"]
    august = pg.draft(preparer, {**PAYLOAD, "period_start": "2026-08-01", "period_end": "2026-08-31"})

    def edit(return_id: str) -> Callable[[], str]:
        version = pg.ret(return_id).version
        return lambda: pg.tx(
            lambda s: workflow.edit(s, s.get_one(User, preparer), return_id, version, [_edit(CESS)]).version
        )

    pg.pauses.add("A:held")
    first = Racer("A", edit(september))
    pg.pauses.reached("A:held")
    second = Racer("B", edit(august))
    waited = _overlap(pg, "A:held", second)
    first.done()
    second.done()

    assert (first.error, second.error) == (None, None)
    assert pg.actions("return.edited") == ["return.edited", "return.edited"]
    pg.chain_ok()  # without the advisory lock both events would link to the same predecessor
    assert waited, OVERLAP


# -- ISS-0032's client-scoped task lookup (a JSON path in the WHERE clause) ------------------------


_PAYLOADS: dict[str, dict[str, Any]] = {
    "own": {"client_id": "a-client"},
    "other": {"client_id": "b-client"},
    "missing": {"for_month": "2026-09"},
    "null": {"client_id": None},
    "number": {"client_id": 5},
    "true": {"client_id": True},
    "list": {"client_id": ["a-client"]},
    "object": {"client_id": {"id": "a-client"}},
}
# Which tasks each user reaches: a client user only a task whose payload names their client as a
# JSON string. Clients "5", "1" and "true" exist so that a number or boolean rendered as text (5 ->
# "5"; true -> "true" on PostgreSQL, "1" on SQLite) would show up as a leak.
_REACHES: dict[str, set[str]] = {
    "a-client": {"own"},
    "b-client": {"other"},
    "5": set(),
    "1": set(),
    "true": set(),
    "staff": set(_PAYLOADS),
}


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_the_client_scoped_task_lookup_means_the_same_on_both_databases(
    pg_url: str, tmp_path: Path, backend: str
) -> None:
    url = pg_url if backend == "postgresql" else f"sqlite:///{tmp_path / 'lodgr.db'}"
    engine = make_engine(url)
    Base.metadata.drop_all(engine)
    app = create_app(make_settings(tmp_path, DATABASE_URL=url))  # init_db creates the tables
    factory = make_session_factory(engine)
    tokens: dict[str, str] = {}
    task_ids: dict[str, str] = {}
    tenant = f"t-{uuid.uuid4().hex[:8]}"
    with factory.begin() as s:
        s.add(Tenant(id=tenant, name="Scoping"))
        s.flush()
        s.add_all(
            Client(id=c, tenant_id=tenant, name=f"Client {c}", jurisdiction="in")
            for c in _REACHES
            if c != "staff"
        )
        s.flush()
        for who in _REACHES:
            staff = who == "staff"
            user = identity.create_user(
                s,
                tenant_id=tenant,
                name=f"{who} (synthetic)",
                role=Role.PREPARER if staff else Role.CLIENT,
                membership_body=None,
                membership_number=None,
                client_id=None if staff else who,
                actor="test",
            )
            tokens[who] = identity.issue_token(s, user, label=None, actor="test").token
        for name, payload in _PAYLOADS.items():
            # Rows as given: queue.enqueue only ever stores a client_id that is a string.
            task = Task(tenant_id=tenant, task_type="digest.requested", agent="digest", payload=payload)
            s.add(task)
            s.flush()
            task_ids[name] = task.id

    statements: list[str] = []

    def capture(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        if "FROM tasks" in statement:
            statements.append(statement)

    event.listen(engine.__class__, "before_cursor_execute", capture)
    try:
        with TestClient(app) as client:
            reached = {
                who: {
                    name
                    for name, task_id in task_ids.items()
                    if client.get(
                        f"/api/tasks/{task_id}", headers={"Authorization": f"Bearer {token}"}
                    ).status_code
                    == 200
                }
                for who, token in tokens.items()
            }
    finally:
        event.remove(engine.__class__, "before_cursor_execute", capture)
    assert reached == _REACHES
    scoped = [st for st in statements if "json" in st.lower()]
    assert scoped, "the client user's lookup never ran a scoped query"
    if backend == "postgresql":
        assert all("->>" in st and "json_typeof" in st for st in scoped), scoped[0]
    else:
        assert all("JSON_EXTRACT" in st and "json_type" in st for st in scoped), scoped[0]
    engine.dispose()
