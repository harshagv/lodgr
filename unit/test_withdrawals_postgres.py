"""Withdrawing a document against everything that can run beside it, on real PostgreSQL (ISS-0062): a
second withdrawal, a role change, a draft or a classification being recorded, and the steps it stops: a
review, an approval, an export and another export (ISS-0064), which do not get past a withdrawal that waits
(ISS-0074). Each pair overlaps for certain
(test_returns_postgres's harness: the second waits for a lock the first holds), both orders are tried, and
neither may deadlock, lose a flag or break the audit chain. Revocation and demotion against the real route
are cases of test_identity_postgres.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_returns_postgres import (  # noqa: F401 - ``pg`` and ``team`` are fixtures
    CESS,
    OVERLAP,
    PG,
    Racer,
    _approve,
    _edit,
    _footprint,
    _overlap,
    _race,
    _waits_for_a_lock,
    pg,
    team,
)
from test_returns_workflow import OTHER, PAYLOAD, _auth
from test_withdrawals import BANK, NEW_TABLES, before_iss_0062

from app import identity, queue, withdrawals
from app.api import create_app
from app.db import init_db
from app.identity import Role
from app.models import (
    Document,
    DocumentWithdrawal,
    Return,
    ReturnApproval,
    ReturnExportRecord,
    Task,
    User,
)
from app.orchestrator import Orchestrator, apply_writes
from app.returns import workflow
from app.schemas import AgentResult, ClassifyDocument, FigureEdit, Outcome

pytestmark = pytest.mark.postgres

DOC = "doc-1"  # what test_returns_workflow's TwoFigureForm cites


def _store(db: PG, document_id: str = DOC) -> str:
    with db.factory.begin() as s:
        s.add(
            Document(
                id=document_id,
                tenant_id="firm-a",
                client_id="a-client",
                filename="s.csv",
                content_type="text/csv",
                size=1,
                sha256="0" * 64,
                source="portal",
            )
        )
    return document_id


def _withdraw(db: PG, user_id: str, document_id: str = DOC, reason: str = "x") -> Callable[[], int]:
    return lambda: db.tx(
        lambda s: withdrawals.withdraw(s, s.get_one(User, user_id), "a-client", document_id, reason)[1].seq
    )


def _flagged(db: PG, return_id: str) -> withdrawals.SourceCheck:
    with db.factory() as s:
        return withdrawals.check_return(s, s.get_one(Return, return_id))


def _ids(check: withdrawals.SourceCheck) -> list[str]:
    return [w.document_id for w in check.withdrawn]


def test_two_withdrawals_at_once_the_first_stands(pg: PG, team: dict[str, str]) -> None:  # noqa: F811
    _store(pg)
    pg.pauses.add("A:held")
    first = Racer("A", _withdraw(pg, team["manager"], reason="first"))
    second = _race(pg, first, "A:held", _withdraw(pg, team["partner"], reason="second"))
    assert first.error is None
    assert isinstance(second.error, withdrawals.AlreadyWithdrawn)
    with pg.factory() as s:
        (row,) = s.scalars(select(DocumentWithdrawal))
    assert (row.withdrawn_by, row.reason) == (team["manager"], "first")
    assert pg.actions("document.withdrawn") == ["document.withdrawn"]
    pg.chain_ok()


@pytest.mark.parametrize("first_action", ["withdraw", "demote"])
def test_a_role_change_racing_a_withdrawal_never_withdraws_with_a_lost_role(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    first_action: str,
) -> None:
    _store(pg)
    manager = team["manager"]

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
    if first_action == "withdraw":
        withdrawing = Racer("A", _withdraw(pg, manager))
        demoting = _race(pg, withdrawing, "A:held", demote)
    else:
        demoting = Racer("A", demote)
        withdrawing = _race(pg, demoting, "A:held", _withdraw(pg, manager))
    assert demoting.error is None
    order = pg.actions("document.withdrawn", "user.role_changed")
    if first_action == "withdraw":
        assert withdrawing.error is None and order == ["document.withdrawn", "user.role_changed"]
    else:
        assert isinstance(withdrawing.error, withdrawals.Forbidden) and "preparer" in str(withdrawing.error)
        assert order == ["user.role_changed"]
        with pg.factory() as s:
            assert s.scalars(select(DocumentWithdrawal)).all() == []
    pg.chain_ok()


@pytest.mark.parametrize(
    ("action", "first_action"),
    [("approve", "other"), ("export", "other"), ("edit", "withdraw"), ("edit", "other")],
)
def test_a_withdrawal_and_a_step_on_a_return_that_used_the_document_both_commit(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    action: str,
    first_action: str,
) -> None:
    """By the same manager, so that they also share a user row. Whatever the order the return is flagged,
    and the export with it. An approval or export that comes after the withdrawal is refused (ISS-0064):
    the next test."""
    _store(pg)
    return_id, preparer, manager = team["return"], team["preparer"], team["manager"]
    other: Callable[[], Any]
    if action == "approve":
        other = _approve(pg, manager, return_id, pg.in_review(return_id, preparer))
    elif action == "export":
        version, run = pg.approved(return_id, preparer, manager)

        def other() -> str:
            return pg.tx(
                lambda s: workflow.export(s, s.get_one(User, manager), return_id, version, run, "json").id
            )
    else:
        version = pg.ret(return_id).version
        cess = FigureEdit(field=OTHER, amount="12.00", note="letter")

        def other() -> str:
            return pg.tx(
                lambda s: workflow.edit(s, s.get_one(User, manager), return_id, version, [cess]).version
            )

    pg.pauses.add("A:held")
    actions = [_withdraw(pg, manager), other]
    if first_action == "other":
        actions.reverse()
    first = Racer("A", actions[0])
    second = _race(pg, first, "A:held", actions[1])
    assert (first.error, second.error) == (None, None)
    check = _flagged(pg, return_id)
    assert (_ids(check), check.recorded) == ([DOC], True)
    with pg.factory() as s:
        ret, exports = s.get_one(Return, return_id), s.scalars(select(ReturnExportRecord)).all()
        assert [_ids(c) for c in withdrawals.check_exports(s, ret, exports).values()] == [[DOC]] * len(
            exports
        )
    assert len(exports) == (action == "export")
    pg.chain_ok()


# -- the steps a withdrawal stops (workflow._require_no_withdrawn_document, FOR NO KEY UPDATE) -----

_STEPS = {
    "review": "return.review_requested",
    "approve": "return.approved",
    "export": "return.exported",
    "export-again": "return.exported",
}


def _step(db: PG, people: dict[str, str], step: str) -> Callable[[Session], Any]:
    """Take the return to where ``step`` is its next, and return that step, by the manager."""
    return_id, preparer, manager = people["return"], people["preparer"], people["manager"]
    if step == "review":
        v1 = db.ret(return_id).version
        version = db.act(preparer, lambda s, u: workflow.edit(s, u, return_id, v1, [_edit(CESS)]).version)
        run = db.act(preparer, lambda s, u: workflow.dry_run(s, u, return_id, version).row.id)
        return lambda s: workflow.request_review(s, s.get_one(User, manager), return_id, version, run)
    if step == "approve":
        version = db.in_review(return_id, preparer)
        return lambda s: workflow.approve(s, s.get_one(User, manager), return_id, version, [OTHER])
    version, run = db.approved(return_id, preparer, manager)
    if step == "export-again":
        db.act(preparer, lambda s, u: workflow.export(s, u, return_id, version, run, "json"))
    return lambda s: workflow.export(s, s.get_one(User, manager), return_id, version, run, "csv")


def _pause_after_asking(db: PG, monkeypatch: pytest.MonkeyPatch) -> None:
    """A pause point ``asked``: the step was told that nothing it used is withdrawn, and has written
    nothing yet, so it holds no lock on the audit chain that a withdrawal could wait for instead."""
    check_return = withdrawals.check_return

    def ask_then_pause(session: Session, ret: Return) -> withdrawals.SourceCheck:
        answer = check_return(session, ret)
        db.pauses.here("asked")
        return answer

    monkeypatch.setattr(withdrawals, "check_return", ask_then_pause)


def _signed(db: PG) -> tuple[int, int]:
    """How many approvals and exports there are."""
    with db.factory() as s:
        return len(s.scalars(select(ReturnApproval)).all()), len(s.scalars(select(ReturnExportRecord)).all())


@pytest.mark.parametrize("recorded", [True, False], ids=["recorded", "from-before"])
@pytest.mark.parametrize("first_action", ["withdraw", "step"])
@pytest.mark.parametrize("step", list(_STEPS))
def test_a_withdrawal_and_a_step_it_stops_come_one_after_the_other(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    first_action: str,
    recorded: bool,
) -> None:
    """By the same manager. Withdrawal first: the step waits for it, is refused and writes nothing. Step
    first: the withdrawal waits, and its event comes second in the log. ``from-before``: nothing says what
    the version used (``sources_recorded`` false), so the documents it names are locked."""
    _store(pg)
    act = _step(pg, team, step)
    if not recorded:
        before_iss_0062(pg.engine)
        init_db(pg.engine)
    return_id, withdrawing = team["return"], _withdraw(pg, team["manager"])
    before, signed = _footprint(pg, return_id), _signed(pg)
    withdrawn = ("document.withdrawn", team["manager"])
    if first_action == "withdraw":
        pg.pauses.add("A:held")
        withdrawal = Racer("A", withdrawing)
        stepped = _race(pg, withdrawal, "A:held", lambda: pg.tx(act))
        assert isinstance(stepped.error, workflow.Conflict) and f"withdrawn ({DOC})" in str(stepped.error)
        assert _footprint(pg, return_id) == before | {"events": [*before["events"], withdrawn]}
        assert _signed(pg) == signed
    else:
        _pause_after_asking(pg, monkeypatch)
        pg.pauses.add("A:asked")
        stepped = Racer("A", lambda: pg.tx(act))
        withdrawal = _race(pg, stepped, "A:asked", withdrawing)
        assert stepped.error is None
        events = _footprint(pg, return_id)["events"]
        assert events == [*before["events"], (_STEPS[step], team["manager"]), withdrawn]
    assert withdrawal.error is None
    check = _flagged(pg, return_id)
    assert (_ids(check), check.recorded) == ([DOC], recorded)
    pg.chain_ok()


@pytest.mark.parametrize("step", list(_STEPS))
def test_a_waiting_withdrawal_is_not_overtaken_by_a_later_step(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    """Two returns used the document (ISS-0074). A step on the first has it, the withdrawal waits, and only then comes
    a step on the second. It waits behind the withdrawal and is refused. Were it let in, others could come before it
    ends, and the withdrawal would wait for as long as they do."""
    august = {**PAYLOAD, "period_start": "2026-08-01", "period_end": "2026-08-31"}
    other_return = pg.draft(team["preparer"], august)
    _store(pg)
    act, later = (_step(pg, {**team, "return": ret}, step) for ret in (team["return"], other_return))
    steps, signed = pg.actions(_STEPS[step]), _signed(pg)
    state = pg.ret(other_return).state

    _pause_after_asking(pg, monkeypatch)
    pg.pauses.add("A:asked")
    stepped = Racer("A", lambda: pg.tx(act))
    pg.pauses.reached("A:asked")
    withdrawal = Racer("W", _withdraw(pg, team["partner"]))
    assert _waits_for_a_lock(pg.engine, withdrawal), OVERLAP
    overtaking = Racer("B", lambda: pg.tx(later))
    assert _waits_for_a_lock(pg.engine, overtaking, count=2), "the later step got past the withdrawal"
    pg.pauses.go("A:asked")

    assert stepped.done().error is None and withdrawal.done().error is None
    refused = overtaking.done().error
    assert isinstance(refused, workflow.Conflict) and f"withdrawn ({DOC})" in str(refused)
    assert pg.actions(_STEPS[step], "document.withdrawn") == [*steps, _STEPS[step], "document.withdrawn"]
    assert sum(_signed(pg)) == sum(signed) + (step != "review")
    assert pg.ret(other_return).state == state
    pg.chain_ok()


@pytest.mark.parametrize("action", [*_STEPS, "withdraw"])
def test_who_has_a_document_wants_nothing_that_a_draft_has(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    action: str,
) -> None:
    """A draft that waits for a return has its task and the client, and a step that has this return may wait for a
    document. If whoever has the document then wanted one of the two, if only for a foreign key, the three would wait
    in a circle. Here all is written and nothing is committed."""
    _store(pg)
    act: Callable[[], Any]
    if action == "withdraw":
        act = _withdraw(pg, team["manager"])
    else:
        step = _step(pg, team, action)

        def act() -> Any:
            return pg.tx(step)

    pg.pauses.add("A:held")
    acting = Racer("A", act)
    pg.pauses.reached("A:held")
    with pg.engine.connect() as draft:
        for table in ("clients", "tasks"):
            assert draft.execute(text(f"SELECT id FROM {table} FOR UPDATE NOWAIT")).all()  # noqa: S608
        with pytest.raises(OperationalError, match="could not obtain lock"):  # and it does have the document
            draft.execute(text("SELECT id FROM documents FOR UPDATE NOWAIT"))
    pg.pauses.go("A:held")
    assert acting.done().error is None


def test_a_step_sees_a_withdrawal_committed_since_its_own_session_last_looked(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
) -> None:
    """In one transaction: neither its snapshot (READ COMMITTED takes one per statement) nor what the
    session has cached hides it."""
    _store(pg)
    approve = _step(pg, team, "approve")
    with pytest.raises(workflow.Conflict, match=DOC), pg.factory.begin() as s:
        assert [d.id for d in s.scalars(select(Document))] == [DOC]
        assert s.scalars(select(DocumentWithdrawal)).all() == []
        assert withdrawals.check_return(s, s.get_one(Return, team["return"])).withdrawn == ()
        _withdraw(pg, team["partner"])()
        approve(s)


def test_a_step_locks_the_documents_of_its_version_by_id(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stored the other way round. While the step waits for the first, the second is still free; then it has both."""
    second = _store(pg, "doc-2")
    _store(pg)
    act = _step(pg, team, "approve")
    with pg.factory.begin() as s:
        withdrawals.record_version(s, s.get_one(Return, team["return"]), [DOC, second])

    def row(document_id: str) -> Any:
        return select(Document.id).where(Document.id == document_id)

    with pg.factory.begin() as holder:
        holder.execute(row(DOC).with_for_update()).one()
        stepped = Racer("A", lambda: pg.tx(act))
        assert _waits_for_a_lock(pg.engine, stepped), OVERLAP
        with pg.factory.begin() as s:
            s.execute(row(second).with_for_update(nowait=True)).one()
        _pause_after_asking(pg, monkeypatch)
        pg.pauses.add("A:asked")
    pg.pauses.reached("A:asked")
    with pg.factory.begin() as s:
        free = select(Document.id).with_for_update(skip_locked=True)
        assert s.scalars(free).all() == []
    pg.pauses.go("A:asked")
    assert stepped.done().error is None


def test_a_role_change_waiting_between_a_step_and_a_withdrawal_closes_no_circle(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A step locks its user's row and then the document, a withdrawal the document and then its user's row:
    here the same user's, whom a partner is demoting. The withdrawal has the document; the step has the
    user and waits for the document; the demotion waits for the step. The withdrawal then needs the user's
    row: it shares it with the step, past the waiting demotion, so all three finish."""
    _store(pg)
    manager, act = team["manager"], _step(pg, team, "approve")
    user_now = identity.user_now

    def pause_then_read(session: Session, user: User) -> User | None:
        pg.pauses.here("document-locked")
        return user_now(session, user)

    monkeypatch.setattr(identity, "user_now", pause_then_read)
    pg.pauses.add("W:document-locked")
    withdrawal = Racer("W", _withdraw(pg, manager))
    pg.pauses.reached("W:document-locked")
    stepped = Racer("S", lambda: pg.tx(act))
    assert _waits_for_a_lock(pg.engine, stepped), OVERLAP
    demotion = Racer(
        "D",
        lambda: pg.tx(
            lambda s: identity.change_role(
                s,
                s.get_one(User, manager),
                role=Role.PREPARER,
                membership_body=None,
                membership_number=None,
                actor=team["partner"],
            )
        ),
    )
    assert _waits_for_a_lock(pg.engine, demotion, 2), OVERLAP
    pg.pauses.go("W:document-locked")
    assert withdrawal.done().error is None and demotion.done().error is None
    assert isinstance(stepped.done().error, workflow.Conflict) and DOC in str(stepped.error)
    assert pg.actions("document.withdrawn", "return.approved", "user.role_changed") == [
        "document.withdrawn",
        "user.role_changed",
    ]
    pg.chain_ok()


@pytest.mark.parametrize("first_action", ["classify", "step"])
def test_a_classification_and_a_step_on_a_return_that_used_the_document_both_commit(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    first_action: str,
) -> None:
    """Intake's classification is the one write to a document's own row. Neither refuses the other."""
    _store(pg)
    act = _step(pg, team, "approve")
    payload = {"client_id": "a-client", "document_id": DOC, "source": "portal", "filename": "s.csv"}
    with pg.factory.begin() as s:
        task_id = queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type="document.received",
            payload={**payload, "content_type": "text/csv", "sha256": "0" * 64},
            actor="test",
        ).id
    write = ClassifyDocument(client_id="a-client", document_id=DOC, doc_type="sales_register")
    result = AgentResult(outcome=Outcome.OK, summary="s")

    def classify() -> AgentResult:
        return pg.tx(
            lambda s: apply_writes(s, s.get_one(Task, task_id), result, [write], actor="agent:intake")
        )

    if first_action == "classify":
        pg.pauses.add("A:held")
        first = Racer("A", classify)
        second = _race(pg, first, "A:held", lambda: pg.tx(act))
    else:
        _pause_after_asking(pg, monkeypatch)
        pg.pauses.add("A:asked")
        first = Racer("A", lambda: pg.tx(act))
        second = _race(pg, first, "A:asked", classify)
    assert (first.error, second.error) == (None, None)
    order = ["document.classified", "return.approved"]
    assert pg.actions(*order) == (order if first_action == "classify" else order[::-1])
    with pg.factory() as s:
        assert s.scalars(select(Document)).one().doc_type == "sales_register"
    pg.chain_ok()


@pytest.mark.parametrize("first_action", ["withdraw", "draft"])
def test_a_draft_recorded_while_its_document_is_withdrawn_is_flagged(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    first_action: str,
) -> None:
    """The run computed with the document before either transaction began."""
    _store(pg)
    task_id = pg.queue_draft(team["preparer"])
    pg.pauses.add("D:compute", "D:recorded", "W:held")
    drafting = Racer("D", pg.run_draft)
    pg.pauses.reached("D:compute")
    if first_action == "withdraw":
        withdrawing = Racer("W", _withdraw(pg, team["manager"]))
        pg.pauses.reached("W:held")
        pg.pauses.go("D:recorded")
        pg.pauses.go("D:compute")
        assert _overlap(pg, "W:held", drafting), OVERLAP
    else:
        pg.pauses.go("W:held")
        pg.pauses.go("D:compute")
        pg.pauses.reached("D:recorded")
        withdrawing = Racer("W", _withdraw(pg, team["manager"]))
        assert _overlap(pg, "D:recorded", withdrawing), OVERLAP
    assert drafting.done().error is None and drafting.value == task_id
    assert withdrawing.done().error is None
    assert _ids(_flagged(pg, team["return"])) == [DOC]
    with pg.factory() as s:
        assert _ids(withdrawals.check_task(s, s.get_one(Task, task_id))) == [DOC]
    pg.chain_ok()


def test_a_classification_waits_for_a_withdrawal_of_the_same_document(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Intake read the file, then the withdrawal took the document's row: both commit, no deadlock."""
    app = create_app(pg.settings)
    with TestClient(app) as api:
        auth = _auth(pg.factory, team["preparer"])
        r = api.post(
            "/api/clients/a-client/documents", headers=auth, files={"file": ("s.csv", BANK, "text/csv")}
        )
    doc, task_id = r.json()["document_id"], r.json()["task_id"]
    run_agent = Orchestrator._run_agent

    def run_then_pause(self: Orchestrator, *args: Any) -> Any:
        result = run_agent(self, *args)
        pg.pauses.here("read")
        return result

    monkeypatch.setattr(Orchestrator, "_run_agent", run_then_pause)
    pg.pauses.add("I:read", "W:held")
    reading = Racer("I", lambda: Orchestrator(pg.factory, pg.settings, worker_id="i").run_once())
    pg.pauses.reached("I:read")
    withdrawing = Racer("W", _withdraw(pg, team["manager"], doc))
    pg.pauses.reached("W:held")
    pg.pauses.go("I:read")
    assert _overlap(pg, "W:held", reading), OVERLAP
    assert withdrawing.done().error is None and reading.done().error is None and reading.value == task_id
    with pg.factory() as s:
        assert _ids(withdrawals.check_task(s, s.get_one(Task, task_id))) == [doc]
    pg.chain_ok()


def test_a_postgresql_installation_with_a_return_upgrades_by_starting(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
) -> None:
    _store(pg)
    before_iss_0062(pg.engine)
    auth = _auth(pg.factory, team["manager"])
    with TestClient(create_app(pg.settings)) as api:
        r = api.post(
            f"/api/clients/a-client/documents/{DOC}/withdraw", headers=auth, json={"reason": "wrong client"}
        )
        assert r.status_code == 200, r.text
        (listed,) = api.get("/api/returns", headers=auth).json()
        assert [d["document_id"] for d in listed["withdrawn_documents"]] == [DOC]
        assert listed["sources_recorded"] is False
        pg.draft(team["preparer"])
        (listed,) = api.get("/api/returns", headers=auth).json()
        assert listed["sources_recorded"] is True
    with pg.engine.connect() as conn:
        triggers = set(
            conn.execute(
                text("SELECT tgrelid::regclass::text FROM pg_trigger WHERE NOT tgisinternal")
            ).scalars()
        )
    assert set(NEW_TABLES) <= triggers
    pg.chain_ok()
