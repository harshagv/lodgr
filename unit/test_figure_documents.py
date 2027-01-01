"""Which documents are behind each figure of a return (ISS-0065): what is behind "Figure by figure" in item 6 of
tests/scenarios/test_document_withdrawal.py and tests/scenarios/test_withdrawn_reasons.py. What is recorded and when,
which record counts, that nothing changes one, a draft that must not or does not say, and returns with no record. What
a GSTR-3B says is in test_gstr3b.py; PostgreSQL is in test_figure_documents_postgres.py."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError
from test_returns import RULE
from test_returns_workflow import KNOWN, OTHER, PAYLOAD
from test_withdrawals import BANK, Firm, _engine, _flag, firm  # noqa: F401 - ``firm`` is a fixture

from app import queue, withdrawals
from app.agents import AGENTS, Agent, AgentContext
from app.api import create_app
from app.db import _APPEND_ONLY
from app.models import Return, ReturnFigureDocuments, Task
from app.orchestrator import Orchestrator
from app.returns import drafting
from app.returns.content import Figure
from app.schemas import AgentResult
from app.task_types import Payload

Behind = dict[str, tuple[str, ...]]
RULING = "ruling.example"  # why a figure is unknown, in words that name no upload


class Form:
    """A GSTR-3B of two figures, 0.00 with no line to cite, or unknown (``unknown``) for want of a ruling. So only
    ``behind`` tells which uploads they rest on; ``says`` is false for a computation that does not say it."""

    def __init__(self) -> None:
        self.behind: Behind = {KNOWN: (), OTHER: ()}
        self.unknown: tuple[str, ...] = ()
        self.missing: tuple[str, ...] = (RULING,)
        self.beside: tuple[str, ...] = ()  # used, and behind neither figure
        self.says = True

    def __call__(self, request: drafting.DraftRequest) -> drafting.FormDraft:
        ref = request.rule(RULE).ref
        assert ref is not None
        figures = tuple(
            Figure.unknown(name, name, (ref,))
            if name in self.unknown
            else Figure.computed(name, name, Decimal("0.00"), (ref,), ())
            for name in (KNOWN, OTHER)
        )
        return drafting.FormDraft(
            figures,
            ("6.1",),
            self.missing if self.unknown else (),
            tuple(sorted({*self.beside, *(i for ids in self.behind.values() for i in ids)})),
            self.behind if self.says else None,
        )


@pytest.fixture
def form(firm: Firm, monkeypatch: pytest.MonkeyPatch) -> Iterator[Form]:  # noqa: F811
    form = Form()
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), form)
    yield form


def _draft(firm: Firm, form: Form, known: str = "", other: str = "", unknown: str = "") -> str:  # noqa: F811
    """The return drafted (again) from the uploads ``known`` behind one figure and ``other`` behind the other; its
    version. ``unknown``: which of the two is."""
    form.behind = {KNOWN: tuple(known.split()), OTHER: tuple(other.split())}
    form.unknown = tuple({"known": KNOWN, "other": OTHER}[name] for name in unknown.split())
    task = firm.draft()
    assert task["status"] == "done" and task["outcome"] == ("unknown" if unknown else "ok"), task
    return str(task["result"]["data"]["version"])


def _uploads(firm: Firm, count: int) -> list[str]:  # noqa: F811
    """Different files that Lodgr can read: one that it cannot is a red flag of its own in every version (ISS-0114)."""
    return [firm.upload(BANK.replace(b"FEE", f"FEE {n}".encode())) for n in range(count)]


def _withdraw(firm: Firm, *documents: str) -> None:  # noqa: F811
    for document_id in documents:
        assert firm.withdraw(document_id).status_code == 200


def _flagged(shown: dict[str, Any]) -> list[str]:
    documents, recorded = _flag(shown)
    assert recorded
    return documents


def _records(firm: Firm) -> list[tuple[str, dict[str, list[str]] | None]]:  # noqa: F811
    with firm.factory() as s:
        rows = s.scalars(select(ReturnFigureDocuments).order_by(ReturnFigureDocuments.seq)).all()
        owners = {(r.tenant_id, r.return_id) for r in rows}
        assert not rows or owners == {("firm-a", s.scalars(select(Return)).one().id)}
    return [(r.version, r.documents) for r in rows]


# -- what is recorded, and which record counts ----------------------------------------------------


def test_each_time_a_version_becomes_the_current_one_is_a_row_of_its_own(firm: Firm, form: Form) -> None:  # noqa: F811
    """An edit repeats what the draft said, entered or not. The rows hold ids and field names, and nothing else."""
    first = _draft(firm, form, known="a", other="c b", unknown="other")
    said = {KNOWN: ["a"], OTHER: ["b", "c"]}
    entered = firm.edit(other="1.00")["version"]
    edited = firm.edit(known="2.00")["version"]
    assert firm.edit(known=None, other=None)["version"] == first
    again = _draft(firm, form, known="a", other="d", unknown="other")
    assert again == first
    assert _records(firm) == [
        (first, said),
        (entered, said),
        (edited, said),
        (first, said),
        (first, {KNOWN: ["a"], OTHER: ["d"]}),
    ]
    assert set(ReturnFigureDocuments.__table__.columns.keys()) == {
        "seq",
        "tenant_id",
        "return_id",
        "version",
        "documents",
    }


def test_a_version_that_comes_again_counts_with_what_its_last_draft_said(firm: Firm, form: Form) -> None:  # noqa: F811
    """The first draft had ``one`` as a reason, the last has ``two``, and ``one`` gave the other figure."""
    one, two = _uploads(firm, 2)
    version = _draft(firm, form, other=one, unknown="other")
    assert _draft(firm, form, known=one, other=two, unknown="other") == version
    _withdraw(firm, one, two)
    assert _flagged(firm.ret()) == [one, two]
    assert _flagged(firm.edit(known="1.00", other="1.00")) == [one]
    assert _flagged(firm.edit(other=None)) == [one, two]


def test_a_document_counts_for_the_figures_it_gave_and_the_unknown_ones_it_is_a_reason_for(
    firm: Firm,  # noqa: F811
    form: Form,
) -> None:
    """``both`` gave one figure and is a reason for the other. ``beside`` was used, and no figure says so."""
    gave, reason, both, beside = _uploads(firm, 4)
    form.beside = (beside,)
    drafted = _draft(firm, form, known=f"{gave} {both}", other=f"{reason} {both}", unknown="other")
    entered = firm.edit(other="1.00")
    exported = firm.export()
    _withdraw(firm, gave, reason, both, beside)
    without_reason = [gave, both, beside]
    assert _flagged(firm.ret()) == _flagged(firm.ret()["exports"][0]) == without_reason
    assert (_flagged(exported), entered["missing"]) == ([], [])
    firm.step("reopen", firm.preparer, 200, reason="new files")
    assert _flagged(firm.edit(known="1.00")) == without_reason
    assert _flagged(firm.edit(other=None)) == [gave, reason, both, beside]
    assert _flagged(firm.edit(other="0.00")) == without_reason
    assert firm.edit(known=None, other=None)["version"] == drafted
    assert _flagged(firm.ret()) == [gave, reason, both, beside]
    assert _flagged(firm.ret()["exports"][0]) == without_reason


def test_a_reason_goes_with_its_own_figure_though_missing_still_names_it(firm: Firm, form: Form) -> None:  # noqa: F811
    """``missing`` stays the whole list of the draft while any figure is unknown, and flags nothing by itself."""
    one, two = _uploads(firm, 2)
    form.missing = (f"document:{one}", f"document:{two}")
    _draft(firm, form, known=one, other=two, unknown="known other")
    _withdraw(firm, one, two)
    entered = firm.edit(known="1.00")
    assert (_flagged(entered), entered["missing"]) == ([two], list(form.missing))
    assert _flagged(firm.edit(known=None, other="1.00")) == [one]


@pytest.mark.parametrize("theirs", ["tenant_id", "return_id", "version"])
def test_a_record_of_another_firm_return_or_version_says_nothing_of_this_one(
    firm: Firm,  # noqa: F811
    form: Form,
    theirs: str,
) -> None:
    """The document is a reason, so entering the figure lifts the flag, though a newer row of another firm or return
    says it gave one. After a newer row of another version nothing is on record for the current one, and the flag
    stays, though that row says it is a reason. No request can make rows like these."""
    (doc,) = _uploads(firm, 1)
    version = _draft(firm, form, other=doc, unknown="other")
    with firm.factory.begin() as s:
        own = s.scalars(select(Return)).one()
        copied = {c.key: getattr(own, c.key) for c in Return.__table__.columns}
        s.add(Return(**copied | {"id": "another", "form": "GSTR-1"}))
        s.flush()
        row = {"tenant_id": own.tenant_id, "return_id": own.id, "version": version}
        other = {"tenant_id": "firm-b", "return_id": "another", "version": "f" * 64}
        said: dict[str, list[str]] = (
            {KNOWN: [], OTHER: [doc]} if theirs == "version" else {KNOWN: [doc], OTHER: []}
        )
        s.add(ReturnFigureDocuments(**row | {theirs: other[theirs]}, documents=said))
    _withdraw(firm, doc)
    url = f"/api/returns/{own.id}"
    figure = {"field": OTHER, "amount": "1.00", "note": "client's letter"}
    edited = firm.api.patch(url, headers=firm.preparer, json={"version": version, "figures": [figure]}).json()
    assert _flagged(edited) == ([doc] if theirs == "version" else [])


def test_the_record_is_append_only(firm: Firm, form: Form) -> None:  # noqa: F811
    _draft(firm, form, known="a")
    records = _records(firm)
    assert "return_figure_documents" in _APPEND_ONLY and records
    with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
        s.execute(update(ReturnFigureDocuments).values(documents={}))
    with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
        s.execute(delete(ReturnFigureDocuments))
    assert _records(firm) == records


# -- what a draft says ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields", [(KNOWN,), (KNOWN, OTHER, "6.1"), ()], ids=["one-less", "one-more", "none"]
)
def test_a_draft_that_says_it_for_other_figures_than_it_has_is_not_recorded(
    firm: Firm,  # noqa: F811
    form: Form,
    fields: tuple[str, ...],
) -> None:
    """A figure left out could be one that a document gave, and no flag would say so."""
    (doc,) = _uploads(firm, 1)
    form.behind = dict.fromkeys(fields, (doc,))
    task = firm.draft()
    assert task["result"] is None and "for all of its figures" in task["error"]
    assert _records(firm) == []


def test_it_is_never_part_of_the_stored_result_and_an_untyped_one_is_not_believed(
    firm: Firm,  # noqa: F811
    form: Form,
) -> None:
    class Untyped(Agent):
        info = AGENTS["returns_prep"].info

        def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
            typed = AGENTS["returns_prep"].handle(ctx, payload)
            assert typed.documents_by_figure is not None
            answer: Any = typed.model_dump() | {"documents_by_figure": typed.documents_by_figure}
            return answer  # type: ignore[no-any-return]

    form.behind = {KNOWN: ("a",), OTHER: ("b",)}
    task = firm.draft()
    assert set(task["result"]) == {"outcome", "summary", "data", "missing", "emits"}
    with firm.factory.begin() as s:
        again = {"tenant_id": "firm-a", "task_type": "return.draft_requested", "payload": PAYLOAD}
        task_id = queue.enqueue(s, **again, actor="test", requested_by=firm.preparer_id).id  # type: ignore[arg-type]
    agents = {**AGENTS, "returns_prep": Untyped()}
    assert Orchestrator(firm.factory, firm.settings, agents=agents, worker_id="w").run_once() == task_id
    with firm.factory() as s:
        assert s.get_one(Task, task_id).status == "done"
    assert [said for _, said in _records(firm)] == [{KNOWN: ["a"], OTHER: ["b"]}, None]


# -- no record: flagged as before, never for less -------------------------------------------------


def _as_before(firm: Firm, form: Form, gave: str, named: str, unnamed: str) -> None:  # noqa: F811
    """The rule of a return with no record. ``missing`` names one of the two reasons for the unknown figure and that
    one goes, once no figure is unknown. The other stays, like the one that gave the known figure."""
    form.missing = (f"document:{named}",)
    everything, rest = [gave, named, unnamed], [gave, unnamed]
    _withdraw(firm, *everything)
    assert _flagged(firm.ret()) == everything
    assert _flagged(firm.edit(known="1.00")) == everything
    assert _flagged(firm.edit(other="1.00")) == rest
    assert _flagged(firm.edit(known=None)) == rest
    assert _flagged(firm.edit(other=None)) == everything


def test_a_computation_that_does_not_say_is_flagged_as_before(firm: Firm, form: Form) -> None:  # noqa: F811
    gave, named, unnamed = _uploads(firm, 3)
    form.says, form.missing = False, (f"document:{named}",)
    _draft(firm, form, known=gave, other=f"{named} {unnamed}", unknown="other")
    _as_before(firm, form, gave, named, unnamed)
    assert [said for _, said in _records(firm)] == [None] * 5


def test_a_start_on_an_existing_database_adds_the_table_and_a_return_keeps_its_flag_until_it_is_drafted_again(
    firm: Firm,  # noqa: F811
    form: Form,
) -> None:
    gave, named, unnamed = _uploads(firm, 3)
    form.missing = (f"document:{named}",)
    version = _draft(firm, form, known=gave, other=f"{named} {unnamed}", unknown="other")
    with _engine(firm.factory).begin() as conn:
        conn.execute(text("DROP TABLE return_figure_documents"))
    with TestClient(create_app(firm.settings)) as firm.api:
        _as_before(firm, form, gave, named, unnamed)
        assert [said for _, said in _records(firm)] == [None] * 4
        before = _records(firm)
    with TestClient(create_app(firm.settings)) as firm.api:  # a second start changes nothing
        assert _records(firm) == before
        assert _draft(firm, form, other=f"{named} {unnamed}", unknown="other") == version
        assert _flagged(firm.ret()) == [named, unnamed]
        assert _flagged(firm.edit(other="1.00")) == []


@pytest.mark.parametrize("same_version", [True, False], ids=["the-same-version", "another-version"])
def test_a_draft_by_a_worker_that_records_nothing_loses_no_document(
    firm: Firm,  # noqa: F811
    form: Form,
    monkeypatch: pytest.MonkeyPatch,
    same_version: bool,
) -> None:
    """While an upgrade is under way, a worker of the old code can still store a draft, and the last record is then of
    the draft before. Whatever that says, a document of the last draft is flagged until the return is drafted again."""
    old, gave, reason = _uploads(firm, 3)
    first = _draft(firm, form, known=old, other=old, unknown="other")
    with monkeypatch.context() as m:
        m.setattr(withdrawals, "record_by_figure", lambda *_: None)
        version = _draft(firm, form, known=gave, other=reason, unknown="other" if same_version else "known")
    assert (version == first) is same_version and len(_records(firm)) == 1
    _withdraw(firm, gave, reason)
    assert _flagged(firm.ret()) == [gave, reason]
    assert _flagged(firm.edit(known="1.00", other="1.00")) == [gave, reason]
    assert _flagged(firm.edit(known=None, other=None)) == [gave, reason]
    assert _draft(firm, form, known="", other=reason, unknown="other") == first
    assert _flagged(firm.edit(other="1.00")) == []
