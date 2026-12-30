"""What a return lacks (ISS-0066) while it is drafted twice, or drafted and edited, at the same moment, on real
PostgreSQL. Each pair overlaps for certain (test_returns_postgres's harness: the second waits for a lock the
first holds). Every draft here gives the same version, so only the record tells them apart. Then the table
itself: nothing changes a row, also after an upgrade.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError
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
from test_returns_workflow import KNOWN, _auth

from app.api import create_app
from app.models import Return, ReturnMissing, User
from app.returns import drafting, service, workflow

pytestmark = pytest.mark.postgres

Lacks = Callable[[str], None]


@pytest.fixture
def lacks(pg: PG, monkeypatch: pytest.MonkeyPatch) -> Lacks:  # noqa: F811
    """Say what the drafts computed from now on lack."""
    now = ["document.sales_register"]

    def compute(request: drafting.DraftRequest) -> drafting.FormDraft:
        missing = tuple(now)  # before the pause at ``compute``
        found = pg.form(request)
        return dataclasses.replace(found, missing=missing) if found.missing else found

    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), compute)
    return lambda missing: now.__setitem__(0, missing)


def _missing(db: PG, return_id: str) -> list[str]:
    with db.factory() as s:
        return service.return_view(s, s.get_one(Return, return_id)).missing


def _editing(db: PG, team: dict[str, str], figure: dict[str, object], version: str) -> Callable[[], str]:  # noqa: F811
    return lambda: db.tx(
        lambda s: (
            workflow.edit(
                s, s.get_one(User, team["manager"]), team["return"], version, [_edit(figure)]
            ).version
        )
    )


def test_of_two_drafts_at_once_the_return_lacks_what_the_last_one_says(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    lacks: Lacks,
) -> None:
    """Both were computed before either was recorded. The one computed first is recorded last."""
    version = pg.ret(team["return"]).version
    pg.pauses.add("A:compute", "B:recorded")
    lacks("document:a")
    a_task = pg.queue_draft(team["preparer"])
    a = Racer("A", lambda: pg.run_draft("a"))
    pg.pauses.reached("A:compute")
    lacks("document:b")
    b_task = pg.queue_draft(team["manager"])
    b = Racer("B", lambda: pg.run_draft("b"))
    pg.pauses.reached("B:recorded")
    pg.pauses.go("A:compute")
    assert _overlap(pg, "B:recorded", a), OVERLAP
    assert (a.done().error, b.done().error, a.value, b.value) == (None, None, a_task, b_task)
    for task_id, missing in ((a_task, "document:a"), (b_task, "document:b")):
        result = pg.task(task_id).result
        assert result is not None and result["missing"] == [missing]
        assert result["data"]["version"] == version
    assert _missing(pg, team["return"]) == ["document:a"]
    pg.chain_ok()


@pytest.mark.parametrize("first_action", ["redraft", "edit"])
def test_an_edit_beside_a_redraft_lacks_what_the_draft_it_changed_lacked(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    lacks: Lacks,
    first_action: str,
) -> None:
    """The version is the same before and after the redraft, so the edit is not refused in either order. Edit first:
    the redraft is refused, and what it lacked is recorded nowhere."""
    version = pg.ret(team["return"]).version
    lacks("document:new")
    task_id = pg.queue_draft(team["preparer"])
    edit = _editing(pg, team, {"field": KNOWN, "amount": "7000.00", "note": "credit note"}, version)
    if first_action == "redraft":
        pg.pauses.add("D:recorded")
        drafting_ = Racer("D", pg.run_draft)
        editing = _race(pg, drafting_, "D:recorded", edit)
    else:
        pg.pauses.add("D:compute", "E:held")
        drafting_ = Racer("D", pg.run_draft)
        pg.pauses.reached("D:compute")
        editing = Racer("E", edit)
        pg.pauses.reached("E:held")
        pg.pauses.go("D:compute")
        assert _overlap(pg, "E:held", drafting_), OVERLAP
    assert (drafting_.done().error, editing.done().error) == (None, None)
    assert pg.ret(team["return"]).version == editing.value
    assert pg.task(task_id).outcome == ("unknown" if first_action == "redraft" else "refused")
    lacking = "document:new" if first_action == "redraft" else "document.sales_register"
    assert _missing(pg, team["return"]) == [lacking]
    # And so it is after every unknown figure was entered and one cleared.
    for figure in (CESS, {"field": CESS["field"], "clear": True}):
        _editing(pg, team, figure, pg.ret(team["return"]).version)()
    assert _missing(pg, team["return"]) == [lacking]
    pg.chain_ok()


def test_what_is_said_of_a_version_that_was_read_stays_true_after_a_redraft(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
) -> None:
    """A reader has the version, and what it lacks is asked for a moment later. A redraft in between that lacks nothing
    says nothing of the unknown figure the reader has."""
    with pg.factory() as s:
        current, _ = service.current_content(s, s.get_one(Return, team["return"]))
        pg.form.cess = "0.00"
        pg.draft(team["preparer"])
        assert service.missing_of(s, current) == ("document.sales_register",)
    assert _missing(pg, team["return"]) == []


def test_a_postgresql_installation_upgrades_by_starting_and_the_record_is_append_only(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    lacks: Lacks,
) -> None:
    lacks("document:second")
    pg.draft(team["preparer"])  # the same version: its row keeps what the first draft lacked
    with pg.engine.begin() as conn:
        conn.execute(text("DROP TABLE return_missing"))
    url, auth = f"/api/returns/{team['return']}", _auth(pg.factory, team["manager"])
    with TestClient(create_app(pg.settings)) as api:
        assert api.get(url, headers=auth).json()["missing"] == ["document.sales_register"]
        pg.draft(team["preparer"])
        assert api.get(url, headers=auth).json()["missing"] == ["document:second"]
    with pytest.raises(DatabaseError, match="return_missing is append-only"), pg.factory.begin() as s:
        s.execute(update(ReturnMissing).values(missing=[]))
    with pytest.raises(DatabaseError, match="return_missing is append-only"), pg.factory.begin() as s:
        s.execute(delete(ReturnMissing))
    with pg.factory() as s:
        assert s.scalars(select(ReturnMissing.missing)).all() == [["document:second"]]
