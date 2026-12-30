"""Which documents are behind each figure of a return (ISS-0065) on real PostgreSQL: an edit beside a redraft at the
same moment (test_returns_postgres's harness: the second waits for the lock the first holds), and the table itself.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError
from test_returns_postgres import (  # noqa: F401 - ``pg`` and ``team`` are fixtures
    CESS,
    PG,
    Racer,
    _edit,
    _race,
    pg,
    team,
)
from test_returns_workflow import KNOWN, OTHER

from app.db import init_db
from app.models import Return, ReturnDocumentsUsed, ReturnFigureDocuments, User
from app.returns import drafting, workflow

pytestmark = pytest.mark.postgres


@pytest.fixture
def behind(pg: PG, monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[str, ...]]:  # noqa: F811
    """What the drafts from now on say of their two figures, the second of which is unknown."""
    said: dict[str, tuple[str, ...]] = {KNOWN: ("first",), OTHER: ("first",)}

    def compute(request: drafting.DraftRequest) -> drafting.FormDraft:
        used = tuple(sorted({i for ids in said.values() for i in ids}))
        return dataclasses.replace(pg.form(request), documents=used, documents_by_figure=dict(said))

    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), compute)
    return said


def _records(db: PG) -> list[dict[str, list[str]] | None]:
    with db.factory() as s:
        return list(
            s.scalars(select(ReturnFigureDocuments.documents).order_by(ReturnFigureDocuments.seq)).all()
        )


def test_an_edit_that_waited_for_a_redraft_goes_by_what_that_draft_said(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    behind: dict[str, tuple[str, ...]],
) -> None:
    """The version is the same before and after the redraft, so the edit is not refused. It enters the figure that
    ``reason`` left unknown."""
    pg.draft(team["preparer"])
    version = pg.ret(team["return"]).version
    behind |= {KNOWN: ("gave",), OTHER: ("gave", "reason")}
    pg.queue_draft(team["preparer"])
    pg.pauses.add("D:recorded")

    def edit() -> str:
        return pg.tx(
            lambda s: (
                workflow.edit(
                    s, s.get_one(User, team["manager"]), team["return"], version, [_edit(CESS)]
                ).version
            )
        )

    editing = _race(pg, Racer("D", pg.run_draft), "D:recorded", edit)
    assert editing.error is None and pg.ret(team["return"]).version == editing.value != version
    said = {KNOWN: ["gave"], OTHER: ["gave", "reason"]}
    assert _records(pg)[-2:] == [said, said]
    with pg.factory() as s:
        used = s.scalars(select(ReturnDocumentsUsed).order_by(ReturnDocumentsUsed.seq.desc())).first()
        assert used is not None and used.version == editing.value
        assert used.document_ids == ["doc-1", "gave"]  # pg.form's known figure cites doc-1
    pg.chain_ok()


def test_a_postgresql_installation_upgrades_by_starting_and_the_record_is_append_only(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
    behind: dict[str, tuple[str, ...]],
) -> None:
    with pg.engine.begin() as conn:
        conn.execute(text("DROP TABLE return_figure_documents"))
    init_db(pg.engine)
    init_db(pg.engine)
    pg.draft(team["preparer"])
    records = _records(pg)
    assert records == [{KNOWN: ["first"], OTHER: ["first"]}]
    with (
        pytest.raises(DatabaseError, match="return_figure_documents is append-only"),
        pg.factory.begin() as s,
    ):
        s.execute(update(ReturnFigureDocuments).values(documents=None))
    with (
        pytest.raises(DatabaseError, match="return_figure_documents is append-only"),
        pg.factory.begin() as s,
    ):
        s.execute(delete(ReturnFigureDocuments))
    assert _records(pg) == records
    with pg.factory.begin() as s:  # not said is SQL NULL, not a JSON null
        ret = s.get_one(Return, team["return"])
        row = {"tenant_id": ret.tenant_id, "return_id": ret.id, "version": ret.version}
        s.add(ReturnFigureDocuments(**row, documents=None))
        s.flush()
        unsaid = select(ReturnFigureDocuments.seq).where(ReturnFigureDocuments.documents.is_(None))
        assert len(s.scalars(unsaid).all()) == 1
