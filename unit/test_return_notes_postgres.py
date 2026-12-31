"""What a draft notes (ISS-0106) while a return is drafted twice, or drafted and edited, at the same moment, on real
PostgreSQL. Each pair overlaps for certain (test_returns_postgres's harness: the second waits for a lock the first
holds). Every draft here gives the same version, so only the record tells them apart. Then the table itself: nothing
changes a row, also after an upgrade.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError
from test_return_missing_postgres import _editing
from test_returns_postgres import (  # noqa: F401 - ``pg`` and ``team`` are fixtures
    OVERLAP,
    PG,
    Racer,
    _overlap,
    _race,
    pg,
    team,
)
from test_returns_workflow import KNOWN, _auth

from app.api import create_app
from app.models import Return, ReturnNotes
from app.returns import drafting, service
from app.returns.content import DocumentLine, Note

pytestmark = pytest.mark.postgres

Says = Callable[[str], None]


@pytest.fixture
def says(pg: PG, monkeypatch: pytest.MonkeyPatch) -> Says:  # noqa: F811
    """Say what the drafts computed from now on note."""
    now = ["first"]

    def compute(request: drafting.DraftRequest) -> drafting.FormDraft:
        line = DocumentLine(document_id="register", locator="line:9")
        note = Note(code=now[0], message="Counted once.", fields=(KNOWN,), lineage=(line,))
        return dataclasses.replace(pg.form(request), notes=(note,))  # noted before the pause at ``compute``

    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), compute)
    return lambda code: now.__setitem__(0, code)


def _codes(db: PG, return_id: str) -> list[str] | None:
    with db.factory() as s:
        notes: list[dict[str, Any]] | None = service.return_view(s, s.get_one(Return, return_id)).notes
    return None if notes is None else [note["code"] for note in notes]


def test_of_two_drafts_at_once_the_return_has_the_notes_of_the_last_one(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    says: Says,
) -> None:
    """Both were computed before either was recorded. The one computed first is recorded last."""
    version = pg.ret(team["return"]).version
    assert _codes(pg, team["return"]) == []  # drafted before ``says``, by a form that notes nothing
    pg.pauses.add("A:compute", "B:recorded")
    says("a")
    a_task = pg.queue_draft(team["preparer"])
    a = Racer("A", lambda: pg.run_draft("a"))
    pg.pauses.reached("A:compute")
    says("b")
    b_task = pg.queue_draft(team["manager"])
    b = Racer("B", lambda: pg.run_draft("b"))
    pg.pauses.reached("B:recorded")
    pg.pauses.go("A:compute")
    assert _overlap(pg, "B:recorded", a), OVERLAP
    assert (a.done().error, b.done().error, a.value, b.value) == (None, None, a_task, b_task)
    assert _codes(pg, team["return"]) == ["a"]
    with pg.factory() as s:
        rows = s.scalars(select(ReturnNotes).order_by(ReturnNotes.seq)).all()
    assert [(r.task_id, [n["code"] for n in r.notes]) for r in rows[1:]] == [(b_task, ["b"]), (a_task, ["a"])]
    assert pg.ret(team["return"]).version == version
    pg.chain_ok()


@pytest.mark.parametrize("first_action", ["redraft", "edit"])
def test_an_edit_beside_a_redraft_has_the_notes_of_the_draft_it_changed(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    says: Says,
    first_action: str,
) -> None:
    """The version is the same before and after the redraft, so the edit is not refused in either order. Edit first:
    the redraft is refused, and its note is recorded nowhere."""
    version = pg.ret(team["return"]).version
    says("new")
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
    assert _codes(pg, team["return"]) == (["new"] if first_action == "redraft" else [])
    pg.chain_ok()


def test_a_postgresql_installation_upgrades_by_starting_and_the_record_is_append_only(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    says: Says,
) -> None:
    with pg.engine.begin() as conn:
        conn.execute(text("DROP TABLE return_notes"))
    url, auth = f"/api/returns/{team['return']}", _auth(pg.factory, team["manager"])
    with TestClient(create_app(pg.settings)) as api:
        assert api.get(url, headers=auth).json()["notes"] is None
        pg.draft(team["preparer"])
        assert [n["code"] for n in api.get(url, headers=auth).json()["notes"]] == ["first"]
    with pytest.raises(DatabaseError, match="return_notes is append-only"), pg.factory.begin() as s:
        s.execute(update(ReturnNotes).values(notes=[]))
    with pytest.raises(DatabaseError, match="return_notes is append-only"), pg.factory.begin() as s:
        s.execute(delete(ReturnNotes))
    assert _codes(pg, team["return"]) == ["first"]
