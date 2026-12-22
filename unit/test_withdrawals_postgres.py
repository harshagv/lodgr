"""Withdrawing a document against everything that can run beside it, on real PostgreSQL (ISS-0062): a
second withdrawal, a role change, an approval, an export, a draft or a classification being recorded.
Each pair overlaps for certain (test_returns_postgres's harness: the second waits for a lock the first
holds), both orders are tried, and neither may deadlock, lose a flag or break the audit chain. Revocation
and demotion against the real route are cases of test_identity_postgres.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_returns_postgres import (  # noqa: F401 - ``pg`` and ``team`` are fixtures
    OVERLAP,
    PG,
    Racer,
    _approve,
    _overlap,
    _race,
    pg,
    team,
)
from test_returns_workflow import OTHER, _auth
from test_withdrawals import BANK, NEW_TABLES, before_iss_0062

from app import identity, withdrawals
from app.api import create_app
from app.identity import Role
from app.models import (
    Document,
    DocumentWithdrawal,
    Return,
    ReturnExportRecord,
    Task,
    User,
)
from app.orchestrator import Orchestrator
from app.returns import workflow
from app.schemas import FigureEdit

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


@pytest.mark.parametrize("first_action", ["withdraw", "other"])
@pytest.mark.parametrize("action", ["approve", "export", "edit"])
def test_a_withdrawal_and_a_step_on_a_return_that_used_the_document_both_commit(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    action: str,
    first_action: str,
) -> None:
    """By the same manager, so that they also share a user row. Whatever the order the return is flagged,
    and the export with it. (Refusing the approval or the export is the issue's second step.)"""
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
