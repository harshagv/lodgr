"""What a draft of a return notes for whoever signs it (ISS-0106): what is behind ``notes`` in tests/m3_support.py item 6
and tests/scenarios/in/test_draft_notes_in.py. That each draft records it and nothing else does, whose record counts,
that nothing changes one, an agent that does not say, and returns from before. What a GSTR-3B notes is in
test_gstr3b.py; the PostgreSQL races are in test_return_notes_postgres.py."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError
from test_return_missing import Gaps
from test_returns_workflow import KNOWN, OTHER, PAYLOAD
from test_withdrawals import Firm, _engine, firm  # noqa: F401 - ``firm`` is a fixture

from app import queue
from app.agents import AGENTS, Agent, AgentContext
from app.api import create_app
from app.db import _APPEND_ONLY
from app.models import Return, ReturnMissing, ReturnNotes, Task
from app.orchestrator import Orchestrator
from app.returns import drafting, service
from app.returns.content import DocumentLine, Note
from app.schemas import AgentResult
from app.task_types import Payload

LINE = DocumentLine(document_id="register", locator="line:9")


def note(code: str) -> Note:
    return Note(code=code, message=f"About {code}.", fields=(KNOWN, OTHER), lineage=(LINE,))


def shown(*codes: str) -> list[dict[str, Any]]:
    """The notes with those codes, as the API shows them."""
    line = {"document_id": "register", "locator": "line:9"}
    return [
        {"code": code, "message": f"About {code}.", "fields": [KNOWN, OTHER], "lineage": [line]}
        for code in codes
    ]


class Noting(Gaps):
    """A GSTR-3B of two figures that notes ``codes``; the figures, and so the version, do not depend on them."""

    def __init__(self) -> None:
        super().__init__()
        self.codes: tuple[str, ...] = ()

    def __call__(self, request: drafting.DraftRequest) -> drafting.FormDraft:
        return dataclasses.replace(super().__call__(request), notes=tuple(note(code) for code in self.codes))


@pytest.fixture
def form(firm: Firm, monkeypatch: pytest.MonkeyPatch) -> Iterator[Noting]:  # noqa: F811
    noting = Noting()
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), noting)
    yield noting


def _draft(firm: Firm, form: Noting, *codes: str) -> dict[str, Any]:  # noqa: F811
    """The return drafted (again) with those notes."""
    form.codes = codes
    task, ret = firm.draft(), firm.ret()
    assert task["status"] == "done", task
    assert ret["version"] == task["result"]["data"]["version"]
    return ret


def _records(firm: Firm) -> list[tuple[str, list[str]]]:  # noqa: F811
    """What is on record, in order: the task that drafted, and the codes it noted."""
    with firm.factory() as s:
        rows = s.scalars(select(ReturnNotes).order_by(ReturnNotes.seq)).all()
    return [(r.task_id, [n["code"] for n in r.notes]) for r in rows]


# -- what is recorded, and which record counts ----------------------------------------------------


def test_each_draft_records_its_notes_and_nothing_else_does(firm: Firm, form: Noting) -> None:  # noqa: F811
    """All three drafts give the same version. An edit is no draft, and the return shows the notes of the last one."""
    first = _draft(firm, form, "one", "two")
    assert first["notes"] == shown("one", "two")
    assert firm.edit(known="1.00")["notes"] == shown("one", "two")
    assert firm.edit(known=None) == first
    second = _draft(firm, form)
    assert (second["version"], second["notes"]) == (first["version"], [])
    assert firm.edit(known="1.00")["notes"] == []  # the version of the edit above, whose draft had two notes
    assert firm.edit(known=None)["notes"] == []
    third = _draft(firm, form, "two")
    assert (third["version"], third["notes"]) == (first["version"], shown("two"))
    with firm.factory() as s:
        drafts = list(s.scalars(select(ReturnMissing.task_id).where(ReturnMissing.task_id.is_not(None))))
        owners = set(s.execute(select(ReturnNotes.tenant_id, ReturnNotes.return_id)).tuples())
        assert owners == {("firm-a", s.scalars(select(Return)).one().id)}
    assert [task_id for task_id, _ in _records(firm)] == drafts
    assert [codes for _, codes in _records(firm)] == [["one", "two"], [], ["two"]]


def test_an_upload_a_withdrawal_and_a_refused_redraft_change_no_note(firm: Firm, form: Noting) -> None:  # noqa: F811
    noted = _draft(firm, form, "one")["notes"]
    document = firm.upload(b"another file")
    assert firm.ret()["notes"] == noted
    assert firm.withdraw(document).status_code == 200
    assert firm.edit(known="1.00")["notes"] == noted
    form.codes = ("two",)
    assert firm.draft()["outcome"] == "refused"  # over an entry by hand
    assert firm.ret()["notes"] == noted and len(_records(firm)) == 1


def test_a_failed_attempt_records_no_note(
    firm: Firm,  # noqa: F811
    form: Noting,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The version, what it lacks and what was noted are one transaction."""
    before, records = _draft(firm, form, "one"), _records(firm)
    append = service.audit.append

    def fail(*args: Any, **kwargs: Any) -> Any:
        if kwargs["action"] == "return.drafted":
            raise RuntimeError("the disk is full")
        return append(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(service.audit, "append", fail)
        form.codes = ("two",)
        assert firm.draft()["status"] != "done"
    assert (firm.ret(), _records(firm)) == (before, records)


def test_what_is_said_of_a_version_that_was_read_stays_true_after_a_redraft(firm: Firm, form: Noting) -> None:  # noqa: F811
    """A reader has the version, and its notes are asked for a moment later. A redraft in between that gives another
    version says nothing of the one the reader has."""
    _draft(firm, form, "one")
    with firm.factory() as s:
        current, _ = service.current_content(s, s.scalars(select(Return)).one())
        s.rollback()  # another transaction, as each statement has its own view on PostgreSQL
        form.lacking = {OTHER: "document:other"}
        _draft(firm, form, "two")
        assert service.notes_of(s, current) == shown("one")
    assert firm.ret()["notes"] == shown("two")


def test_the_record_is_append_only(firm: Firm, form: Noting) -> None:  # noqa: F811
    _draft(firm, form, "one")
    records = _records(firm)
    assert "return_notes" in _APPEND_ONLY and records
    with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
        s.execute(update(ReturnNotes).values(notes=[]))
    with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
        s.execute(delete(ReturnNotes))
    assert _records(firm) == records


@pytest.mark.parametrize("theirs", ["tenant_id", "return_id"])
def test_a_record_of_another_firm_or_return_says_nothing_of_this_one(
    firm: Firm,  # noqa: F811
    form: Noting,
    theirs: str,
) -> None:
    """No request can make a row like these."""
    before = _draft(firm, form, "one")
    with firm.factory.begin() as s:
        own, record = s.scalars(select(Return)).one(), s.scalars(select(ReturnNotes)).one()
        copied = {c.key: getattr(own, c.key) for c in Return.__table__.columns}
        s.add(Return(**copied | {"id": "another", "form": "GSTR-1"}))
        s.flush()
        row = {"tenant_id": own.tenant_id, "return_id": own.id, "task_id": record.task_id}
        other = {"tenant_id": {"tenant_id": "firm-b"}, "return_id": {"return_id": "another"}}[theirs]
        s.add(ReturnNotes(**row | other, notes=shown("theirs")))
        s.add(ReturnMissing(**row | other, version=own.version, missing=[]))
    url = f"/api/returns/{before['return_id']}"
    assert firm.api.get(url, headers=firm.preparer).json() == before


# -- what a draft says ----------------------------------------------------------------------------


def test_a_note_is_no_part_of_the_task_or_the_content_and_an_untyped_answer_says_nothing(
    firm: Firm,  # noqa: F811
    form: Noting,
) -> None:
    """The orchestrator validates an agent's answer again. One that is no AgentResult has not said whether there is
    something to note, so the return says null and not that there is nothing."""

    class Untyped(Agent):
        info = AGENTS["returns_prep"].info

        def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
            typed = AGENTS["returns_prep"].handle(ctx, payload)
            assert typed.notes == (note("one"),)
            answer: Any = typed.model_dump() | {"notes": shown("one")}
            return answer  # type: ignore[no-any-return]

    form.codes = ("one",)
    task, ret = firm.draft(), firm.ret()
    assert set(task["result"]) == {"outcome", "summary", "data", "missing", "emits"}
    assert "About one." not in str(task) and "About one." not in str(ret["content"])
    with firm.factory.begin() as s:
        again = {"tenant_id": "firm-a", "task_type": "return.draft_requested", "payload": PAYLOAD}
        task_id = queue.enqueue(s, **again, actor="test", requested_by=firm.preparer_id).id  # type: ignore[arg-type]
    agents = {**AGENTS, "returns_prep": Untyped()}
    assert Orchestrator(firm.factory, firm.settings, agents=agents, worker_id="w").run_once() == task_id
    with firm.factory() as s:
        assert s.get_one(Task, task_id).status == "done"
    assert firm.ret() == ret | {"notes": None, "later_documents": None, "made_from": None}
    assert len(_records(firm)) == 1


def test_a_note_says_something() -> None:
    for empty in ({"code": ""}, {"message": ""}, {"message": "x" * 1001}):
        with pytest.raises(ValidationError):
            Note.model_validate(note("one").model_dump() | empty)


# -- returns from before --------------------------------------------------------------------------


def test_a_start_on_an_existing_database_adds_the_table_and_a_return_says_null(
    firm: Firm,  # noqa: F811
    form: Noting,
) -> None:
    """Whether there was something to note is not known, through edits too, until the return is drafted again."""
    version = _draft(firm, form, "one")["version"]
    with _engine(firm.factory).begin() as conn:
        conn.execute(text("DROP TABLE return_notes"))
    with TestClient(create_app(firm.settings)) as firm.api:
        assert firm.ret()["notes"] is None
        assert firm.edit(known="1.00")["notes"] is None
        assert firm.edit(known=None)["notes"] is None
        again = _draft(firm, form)
        assert (again["version"], again["notes"]) == (version, [])
        assert firm.edit(known="1.00")["notes"] == []


def test_after_a_draft_by_a_worker_that_keeps_no_notes_nobody_knows(firm: Firm, form: Noting) -> None:  # noqa: F811
    """While an upgrade is under way, a worker of the code before can still store a draft. The notes of the draft before
    it are not those of the last one."""
    _draft(firm, form, "one")
    with firm.factory.begin() as s:
        ret, record = s.scalars(select(Return)).one(), s.scalars(select(ReturnMissing)).one()
        task = {c.key: getattr(s.get_one(Task, record.task_id), c.key) for c in Task.__table__.columns}
        s.add(Task(**task | {"id": "of-the-old-worker"}))
        s.flush()
        row = {"tenant_id": ret.tenant_id, "return_id": ret.id, "version": ret.version, "missing": []}
        s.add(ReturnMissing(**row, task_id="of-the-old-worker"))
    assert firm.ret()["notes"] is None
