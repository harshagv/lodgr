"""The files that came after a return was drafted (ISS-0143), on real PostgreSQL: a file that is uploaded while a draft
runs, one whose upload was overtaken by another, and two drafts at the same moment. Where two transactions meet they overlap
for certain (test_returns_postgres's harness). Then the tables: nothing changes a row, also after an upgrade.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session
from test_gstr3b import line, sales
from test_returns_postgres import (  # noqa: F401 - ``pg`` and ``team`` are fixtures
    OVERLAP,
    PG,
    Racer,
    _overlap,
    pg,
    team,
)
from test_returns_workflow import _auth
from test_withdrawals_postgres import _store

from app.api import create_app
from app.models import Document, DocumentDates, Return, ReturnDocumentsTold, ReturnMadeFrom
from app.returns import drafting, gstr3b, service

pytestmark = pytest.mark.postgres


def _places(db: PG, return_id: str) -> tuple[list[str], list[str]]:
    """The files that a red flag of the return names, and those that it lists."""
    with db.factory() as s:
        view = service.return_view(s, s.get_one(Return, return_id))
    assert view.later_documents is not None
    flags: list[dict[str, Any]] = [flag for f in view.content["figures"] for flag in f["flags"]]
    named = [
        ref["document_id"] for flag in flags for ref in flag["lineage"] if flag["code"] == "document_not_read"
    ]
    return named, [entry["document_id"] for entry in view.later_documents]


@pytest.mark.parametrize("point", ["compute", "recorded"])
def test_a_file_that_comes_while_a_draft_runs_is_listed_and_not_flagged(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    point: str,
) -> None:
    """After the draft took its list and before it computed, or while its result is stored and not committed yet."""
    _store(pg, "there")
    pg.pauses.add(f"D:{point}")
    task_id = pg.queue_draft(team["preparer"])
    draft = Racer("D", pg.run_draft)
    pg.pauses.reached(f"D:{point}")
    upload = Racer("U", lambda: _store(pg, "late"))
    if point == "compute":
        assert upload.done().error is None  # the draft holds no lock: the file is stored before it computes
    pg.pauses.go(f"D:{point}")
    assert (upload.done().error, draft.done().error, draft.value) == (None, None, task_id)
    assert _places(pg, team["return"]) == (["there"], ["late"])
    pg.draft(team["preparer"])
    assert _places(pg, team["return"]) == (["there", "late"], [])
    pg.chain_ok()


def test_an_upload_that_was_overtaken_by_another_one_is_listed(pg: PG, team: dict[str, str]) -> None:  # noqa: F811
    """A file gets its number before its upload is committed, so one with a higher number can be there first. A draft that
    was told of that one was not told of both, so neither numbers nor times say what came after. The draft is recorded
    once the slow upload is committed: it waits for the client's row."""

    def insert(s: Session) -> None:
        columns = {"tenant_id": "firm-a", "client_id": "a-client", "filename": "s.csv", "source": "portal"}
        s.add(Document(**columns, id="slow", content_type="text/csv", size=1, sha256="1" * 64))
        s.flush()

    pg.pauses.add("U:held")
    slow = Racer("U", lambda: pg.tx(insert))
    pg.pauses.reached("U:held")
    _store(pg, "fast")
    task_id = pg.queue_draft(team["preparer"])
    draft = Racer("D", pg.run_draft)
    assert _overlap(pg, "U:held", draft), OVERLAP
    assert (slow.done().error, draft.done().error, draft.value) == (None, None, task_id)
    with pg.factory() as s:
        assert s.scalars(select(Document.id).order_by(Document.seq)).all() == ["slow", "fast"]
    assert _places(pg, team["return"]) == (["fast"], ["slow"])
    pg.chain_ok()


def test_of_two_drafts_at_once_the_return_goes_by_the_list_of_the_last_one(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
) -> None:
    """Both were computed before either was recorded. The one that began first, and was not told of the file, is recorded last."""
    pg.pauses.add("A:compute", "B:recorded")
    a_task = pg.queue_draft(team["preparer"])
    a = Racer("A", lambda: pg.run_draft("a"))
    pg.pauses.reached("A:compute")
    _store(pg, "late")
    b_task = pg.queue_draft(team["manager"])
    b = Racer("B", lambda: pg.run_draft("b"))
    pg.pauses.reached("B:recorded")
    pg.pauses.go("A:compute")
    assert _overlap(pg, "B:recorded", a), OVERLAP
    assert (a.done().error, b.done().error, a.value, b.value) == (None, None, a_task, b_task)
    with pg.factory() as s:
        rows = s.scalars(select(ReturnDocumentsTold).order_by(ReturnDocumentsTold.seq)).all()
    assert [(r.task_id, r.document_ids) for r in rows[1:]] == [(b_task, ["late"]), (a_task, [])]
    assert _places(pg, team["return"]) == ([], ["late"])
    pg.chain_ok()


def test_a_postgresql_installation_upgrades_by_starting_and_the_records_are_append_only(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """And what a return was made from (ISS-0126), which only the real computation says."""
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), gstr3b.compute)
    with pg.engine.begin() as conn:
        for table in ("return_documents_told", "document_dates", "return_made_from"):
            conn.execute(text(f"DROP TABLE {table}"))
    url, auth = f"/api/returns/{team['return']}", _auth(pg.factory, team["manager"])
    files = {"file": ("s.csv", sales(line("Taxable", "100.00", when="01-10-2026")), "text/csv")}
    with TestClient(create_app(pg.settings)) as api:
        before = api.get(url, headers=auth).json()
        assert before["later_documents"] is before["made_from"] is None
        uploaded = api.post("/api/clients/a-client/documents", headers=auth, files=files)
        assert uploaded.status_code == 201, uploaded.text
        while pg.run_draft() is not None:  # Intake's task, and the one after it
            pass
        assert api.get(url, headers=auth).json()["later_documents"] is None
        pg.draft(team["preparer"])
        after = api.get(url, headers=auth).json()
    document = uploaded.json()["document_id"]
    left_out = [(x["document_id"], x["reason"]) for x in after["made_from"]["sales_register"]["left_out"]]
    assert (after["later_documents"], left_out) == ([], [(document, "outside_period")])
    with pg.factory() as s:
        told, dates = s.scalars(select(ReturnDocumentsTold)).one(), s.scalars(select(DocumentDates)).one()
    assert (told.document_ids, dates.document_id) == ([document], document)
    assert dates.dates == [["2026-10-01", "2026-10-01"]]
    for table in (ReturnDocumentsTold, DocumentDates, ReturnMadeFrom):
        for change in (update(table).values(tenant_id="firm-c"), delete(table)):
            with (
                pytest.raises(DatabaseError, match=f"{table.__tablename__} is append-only"),
                pg.factory.begin() as s,
            ):
                s.execute(change)
