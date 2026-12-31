"""Results of an older computation (ISS-0081): what is behind the contract of
tests/scenarios/test_results_of_older_logic.py. Which tasks have a computation, what is recorded for each run,
version and export, that the last record counts, and the words of the refusal. The PostgreSQL races are in
test_computations_postgres.py."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session
from test_returns_workflow import KNOWN, OTHER, PAYLOAD
from test_withdrawals import Firm, _engine, firm  # noqa: F401 - ``firm`` is a fixture

from app import computations, queue, withdrawals
from app.agents import AGENTS, Agent, AgentContext
from app.api import create_app
from app.computations import REVISIONS
from app.db import _APPEND_ONLY
from app.models import Return, ReturnComputations, ReturnVersion, Task, TaskComputations
from app.orchestrator import Orchestrator
from app.reconcile import HANDLERS
from app.returns import drafting
from app.schemas import AgentResult, Outcome
from app.task_types import Payload

BOTH = {"GSTR-3B": 1, "gstr2b_itc": 3}
MATCH = {k: v for k, v in PAYLOAD.items() if k not in ("form", "jurisdiction")} | {"kind": "gstr2b_itc"}


def _raise(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setitem(REVISIONS, name, REVISIONS[name] + 1)


def _recorded(firm: Firm) -> list[tuple[str, bool, dict[str, int]]]:  # noqa: F811
    """What is on record for the return's versions and exports, in order: version, of an export, revisions."""
    with firm.factory() as s:
        rows = s.scalars(select(ReturnComputations).order_by(ReturnComputations.seq)).all()
    return [(r.version, r.export_id is not None, r.revisions) for r in rows]


def _enqueue(session: Session, task_type: str, payload: dict[str, Any]) -> str:
    return queue.enqueue(session, tenant_id="firm-a", task_type=task_type, payload=payload, actor="test").id


# -- which computation ----------------------------------------------------------------------------


def test_every_computation_has_a_number_from_1_up() -> None:
    """0 would make a result with nothing on record a new one."""
    assert all(type(number) is int and number >= 1 for number in REVISIONS.values())
    built = {kind for kind in HANDLERS if kind != "ais_26as"} | {form for _, form in drafting.COMPUTATIONS}
    assert set(REVISIONS) == built
    for name in built:
        assert name in computations.revisions_now(name)
    assert computations.revisions_now("GSTR-3B") == BOTH


@pytest.mark.parametrize(
    ("recorded", "older"),
    [
        (None, True),
        ({}, True),
        ({"GSTR-3B": 2}, True),  # the match in it is not on record
        ({"GSTR-3B": 1, "gstr2b_itc": 3}, True),
        ({"GSTR-3B": 2, "gstr2b_itc": 2}, True),
        ({"GSTR-3B": 2, "gstr2b_itc": 3}, False),
        ({"GSTR-3B": 3, "gstr2b_itc": 3}, False),  # by newer code than this
    ],
)
def test_older_is_any_revision_behind_todays(
    monkeypatch: pytest.MonkeyPatch, recorded: dict[str, int] | None, older: bool
) -> None:
    monkeypatch.setitem(REVISIONS, "GSTR-3B", 2)
    monkeypatch.setitem(REVISIONS, "gstr2b_itc", 3)
    assert computations.is_older(recorded, "GSTR-3B") is older


_DRAFTED = {"data": {"return_id": "r", "version": "v"}}


@pytest.mark.parametrize(
    ("task_type", "payload", "outcome", "result", "older"),
    [
        ("reconcile.requested", MATCH, "ok", {"data": {}}, True),
        ("reconcile.requested", MATCH, "unknown", {"data": {}}, True),
        ("reconcile.requested", MATCH, "refused", {"data": {}}, False),
        ("reconcile.requested", MATCH | {"kind": "ais_26as"}, "not_implemented", {"data": {}}, False),
        ("reconcile.requested", MATCH, None, None, False),
        ("return.draft_requested", PAYLOAD, "ok", _DRAFTED, True),
        ("return.draft_requested", PAYLOAD, "unknown", _DRAFTED, True),
        ("return.draft_requested", PAYLOAD, "refused", {"data": {}}, False),
        ("return.draft_requested", PAYLOAD, "unknown", {"data": {}}, False),  # no such client: no draft
        ("document.received", {"client_id": "a-client"}, "ok", {"data": {"document_id": "d"}}, False),
        ("document.classified", {"client_id": "a-client"}, "ok", {"data": {}}, False),
        ("calendar.build_requested", {"client_id": "a-client"}, "ok", {"data": {"items": []}}, False),
        ("digest.requested", {}, "ok", {"data": {}}, False),
        ("health_check.requested", {"jurisdiction": "in"}, "ok", {"data": {}}, False),
    ],
)
def test_a_task_from_before_the_record_is_older_only_if_a_computation_answered_it(
    firm: Firm,  # noqa: F811
    task_type: str,
    payload: dict[str, Any],
    outcome: str | None,
    result: dict[str, Any] | None,
    older: bool,
) -> None:
    task = Task(
        id="t",
        tenant_id="firm-a",
        task_type=task_type,
        agent="a",
        payload=payload,
        outcome=outcome,
        result=result,
    )
    with firm.factory.begin() as s:
        s.add(task)
        s.flush()
        assert computations.task_is_older(s, task) is withdrawals.check_task(s, task).older is older


class _Answers(Agent):
    info: ClassVar = AGENTS["reconcile"].info

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(outcome=Outcome.OK, summary="s", documents_used=())


def test_a_result_of_a_computation_without_a_number_is_not_stored(firm: Firm) -> None:  # noqa: F811
    """Built, but forgotten in REVISIONS: the first run says so, and no figure is kept that could not be told
    from an old one."""
    with firm.factory.begin() as s:
        task_id = _enqueue(s, "reconcile.requested", MATCH | {"kind": "ais_26as"})
    Orchestrator(firm.factory, firm.settings, agents={**AGENTS, "reconcile": _Answers()}).run_once()
    task = firm.task(task_id)
    assert (task["status"], task["result"], task["error"]) == ("queued", None, "KeyError: 'ais_26as'")


# -- what is recorded, and when -------------------------------------------------------------------


def test_what_made_a_return_follows_it_through_edits_redrafts_and_exports(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = firm.draft()
    drafted = firm.ret()["version"]
    edited = firm.edit(other="12.00")["version"]
    assert firm.export()["older_computation"] is False
    then = [(drafted, False, BOTH), (edited, False, BOTH), (edited, True, BOTH)]
    assert _recorded(firm) == then

    _raise(monkeypatch, "gstr2b_itc")
    firm.step("reopen", firm.preparer, 200, reason="corrected")
    assert firm.edit(known="1.00", other=None)["older_computation"] is True
    assert firm.edit(known=None)["version"] == drafted
    then += [(_recorded(firm)[3][0], False, BOTH), (drafted, False, BOTH)]
    assert _recorded(firm) == then

    again = firm.draft()  # the very same version, by today's computation
    today = {"GSTR-3B": 1, "gstr2b_itc": 4}
    assert again["result"]["data"]["new_version"] is False
    assert (firm.ret()["version"], firm.ret()["older_computation"]) == (drafted, False)
    assert firm.edit(other="12.00")["version"] == edited  # exported before, by the older one
    then += [(drafted, False, today), (edited, False, today)]
    assert _recorded(firm) == then
    ret = firm.ret()
    assert (ret["older_computation"], [e["older_computation"] for e in ret["exports"]]) == (False, [True])
    assert [firm.task(t["id"])["older_computation"] for t in (first, again)] == [True, False]
    with firm.factory() as s:
        rows = s.scalars(select(TaskComputations).order_by(TaskComputations.seq)).all()
        assert [(r.task_id, r.revisions) for r in rows] == [(first["id"], BOTH), (again["id"], today)]


def test_an_edit_of_a_version_with_nothing_on_record_stays_older_also_as_a_version_known_from_before(
    firm: Firm,  # noqa: F811
) -> None:
    """While an upgrade is under way, a worker of the old code can still make a version current and record
    nothing. An edit of it can give a version that today's code made before."""
    firm.draft()
    edited = firm.edit(other="12.00")["version"]
    firm.edit(other=None)
    with firm.factory.begin() as s:
        ret = s.scalars(select(Return)).one()
        known = s.scalars(select(ReturnVersion).where(ReturnVersion.version == ret.version)).one()
        copied = {c.key: getattr(known, c.key) for c in ReturnVersion.__table__.columns if c.key != "seq"}
        s.add(ReturnVersion(**copied | {"version": "f" * 64}))
        ret.version = "f" * 64
    assert firm.ret()["older_computation"] is True
    now = firm.edit(other="12.00")
    assert (now["version"], now["older_computation"]) == (edited, True)
    assert _recorded(firm)[-1] == (edited, False, {})


def test_an_attempt_that_fails_leaves_no_record_and_the_one_that_succeeds_leaves_one(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first attempt computes and records, and then its result cannot be stored."""
    record_task, tries = computations.record_task, []

    def fail_once(session: Session, task: Task) -> None:
        record_task(session, task)
        session.flush()
        tries.append(task.id)
        if len(tries) == 1:
            raise RuntimeError("synthetic")

    monkeypatch.setattr(computations, "record_task", fail_once)
    task = firm.draft()
    assert (task["status"], task["result"], task["older_computation"]) == ("queued", None, False)
    assert _recorded(firm) == []
    with firm.factory.begin() as s:
        assert s.scalars(select(TaskComputations)).all() == []
        s.execute(update(Task).values(run_after=text("created_at")))
    firm.work()
    assert firm.task(task["id"])["status"] == "done" and tries == [task["id"]] * 2
    assert _recorded(firm) == [(firm.ret()["version"], False, BOTH)]
    with firm.factory() as s:
        assert [r.revisions for r in s.scalars(select(TaskComputations))] == [BOTH]


@pytest.mark.parametrize("last", ["older", "newer"])
def test_of_two_workers_that_complete_one_task_the_last_decides(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    last: str,
) -> None:
    """A worker of the older code outlives its lease, and one of today's was given the task. One from before
    ISS-0076 stores its result all the same, and the result that stays is the one stored last."""
    with firm.factory.begin() as s:
        task_id = _enqueue(s, "reconcile.requested", MATCH)
    for revision in (3, 4) if last == "newer" else (4, 3):
        with monkeypatch.context() as worker, firm.factory.begin() as s:
            worker.setitem(REVISIONS, "gstr2b_itc", revision)
            answer = AgentResult(outcome=Outcome.OK, summary=f"by {revision}")
            queue.complete(s, s.get_one(Task, task_id), answer, actor="agent:reconcile")
    _raise(monkeypatch, "gstr2b_itc")
    task = firm.task(task_id)
    assert (task["summary"], task["older_computation"]) == (
        ("by 4", False) if last == "newer" else ("by 3", True)
    )


def test_each_return_of_a_list_has_its_own_age(firm: Firm, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """One from before the record, one by the older computation, one edited since, one redrafted since."""
    months = {"none": "07", "older": "08", "edited": "09", "redrafted": "10"}

    def draft(name: str) -> None:
        month = months[name]
        period = {"period_start": f"2026-{month}-01", "period_end": f"2026-{month}-30"}
        body = {"task_type": "return.draft_requested", "payload": PAYLOAD | period}
        assert firm.api.post("/api/tasks", headers=firm.preparer, json=body).status_code == 202
        firm.work()

    draft("none")
    with firm.factory.begin() as s:
        s.execute(text("DROP TABLE return_computations"))
    with TestClient(create_app(firm.settings)) as firm.api:
        for name in ("older", "edited", "redrafted"):
            draft(name)
        _raise(monkeypatch, "GSTR-3B")
        listed = firm.api.get("/api/returns", headers=firm.preparer).json()
        edited = next(r for r in listed if r["period"].startswith("2026-09"))
        figures = [{"field": KNOWN, "amount": "1.00", "note": "letter"}]
        body = {"version": edited["version"], "figures": figures}
        url = f"/api/returns/{edited['return_id']}"
        assert firm.api.patch(url, headers=firm.preparer, json=body).status_code == 200
        draft("redrafted")
        listed = firm.api.get("/api/returns", headers=firm.preparer).json()
        ages = {r["period"][5:7]: r["older_computation"] for r in listed}
        assert ages == {"07": True, "08": True, "09": True, "10": False}
        for r in listed:
            shown = firm.api.get(f"/api/returns/{r['return_id']}", headers=firm.preparer).json()
            assert shown["older_computation"] is r["older_computation"]


def test_the_record_is_append_only(firm: Firm) -> None:  # noqa: F811
    firm.draft()
    assert {"task_computations", "return_computations"} <= set(_APPEND_ONLY)
    for table in (TaskComputations, ReturnComputations):
        with firm.factory() as s:
            assert s.scalars(select(table)).first() is not None
        with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
            s.execute(update(table).values(revisions={"GSTR-3B": 99}))
        with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
            s.execute(delete(table))


# -- the refusal ----------------------------------------------------------------------------------


@pytest.mark.parametrize("by_hand", [False, True], ids=["computed", "by-hand"])
@pytest.mark.parametrize(
    ("state", "step", "way_on"),
    [
        ("draft", "sent for review", "redraft it"),
        ("in_review", "approved", "reopen it, redraft it and send it for review again"),
        ("approved", "exported", "reopen it, redraft it and have it approved again"),
        ("exported", "exported again", "reopen it, redraft it and have it approved again"),
    ],
)
def test_the_refusal_says_why_and_what_to_do(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    step: str,
    way_on: str,
    by_hand: bool,
) -> None:
    firm.draft()
    if by_hand:
        firm.edit(known="1.00", other="2.00")
    run = firm.take_to(state)
    _raise(monkeypatch, "GSTR-3B")
    before = firm.ret()
    said = f"this return cannot be {step}: it was made by an older computation; {way_on}"
    if by_hand:
        said += f". A redraft is refused while there are figures set by hand, so clear these before it: {KNOWN}, {OTHER}"
    assert firm.next_step(run, refused=409)["detail"] == said
    assert firm.ret() == before


def test_a_withdrawn_document_is_named_first_and_one_redraft_settles_both(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    firm.form.cited = doc = firm.upload()
    firm.draft()
    run = firm.take_to("draft")
    _raise(monkeypatch, "GSTR-3B")
    firm.withdraw(doc)
    detail = firm.next_step(run, refused=409)["detail"]
    assert doc in detail and "older computation" not in detail
    firm.form.cited = firm.upload()
    firm.draft()
    firm.next_step(firm.take_to("draft"))
    assert firm.ret()["state"] == "in_review"


def test_a_start_on_an_existing_database_adds_the_tables_and_flags_what_is_there(
    firm: Firm,  # noqa: F811
) -> None:
    """No table from before is touched, so the new ones are all a start has to add."""
    task_id = firm.draft()["id"]
    firm.export()
    with _engine(firm.factory).begin() as conn:
        for table in ("task_computations", "return_computations"):
            conn.execute(text(f"DROP TABLE {table}"))
    with TestClient(create_app(firm.settings)) as firm.api:
        ret = firm.ret()
        assert [r["older_computation"] for r in (firm.task(task_id), ret, *ret["exports"])] == [True] * 3
        firm.step("reopen", firm.preparer, 200, reason="upgraded")
        assert firm.edit(other="1.00")["older_computation"] is True
        assert _recorded(firm)[-1][2] == {}
        firm.edit(other=None)
        firm.draft()
        ret = firm.ret()
        assert [r["older_computation"] for r in (firm.task(task_id), ret, *ret["exports"])] == [
            True,
            False,
            True,
        ]
