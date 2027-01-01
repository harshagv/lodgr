"""ISS-0041: every write an agent's result proposes goes through one validated apply step.

Agents only read. A task type declares the kinds of write its result may propose
(``TaskSpec.writes``); the orchestrator reads them as typed proposals, checks each against the task
(firm, client, the object it names) and applies them in the transaction that completes the task.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import identity, orchestrator, queue
from app.agents import AGENTS, Agent, AgentContext
from app.config import Settings
from app.identity import Role
from app.models import AuditEvent, Document, Return, Task
from app.orchestrator import WRITE_KINDS, AgentContractError, Orchestrator, apply_writes
from app.returns.content import DocumentLine, Figure, ReturnContent, RuleRef
from app.schemas import AgentResult, ClassifyDocument, DraftReturn, Outcome, ProposedWrite
from app.task_types import TASK_TYPES, Payload, ReturnDraftRequested

BANK = b"Date,Description,Debit,Credit,Balance\n01/07/2026,FEE,22.00,,10.00\n"
DRAFT = {
    "client_id": "a-client",
    "jurisdiction": "in",
    "form": "GSTR-3B",
    "period_start": "2026-09-01",
    "period_end": "2026-09-30",
}


def _content() -> ReturnContent:
    rule = RuleRef(id="in.gst.gstr3b.table_3_1_e", effective_from=date(2026, 4, 1))
    line = DocumentLine(document_id="doc-1", locator="line:9")
    fig = Figure.computed(
        "3.1(e).taxable_value", "Non-GST outward supplies", Decimal("7250.00"), (rule,), (line,)
    )
    return ReturnContent(
        form="GSTR-3B",
        jurisdiction="in",
        client_id="a-client",
        registration_id=None,
        period="2026-09-01/2026-09-30",
        currency="INR",
        pack_version="0" * 64,
        figures=(fig,),
        not_prepared=("6.1",),
    )


class _Drafter(Agent):
    info: ClassVar = AGENTS["returns_prep"].info

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(outcome=Outcome.OK, summary="drafted", data={"content": _content().as_json()})


def _upload(api: TestClient, client: str = "a-client", tenant: str = "firm-a") -> str:
    r = api.post(
        f"/api/clients/{client}/documents",
        headers={"X-Lodgr-Tenant": tenant},
        files={"file": ("s.csv", BANK, "text/csv")},
    )
    assert r.status_code == 201, r.text
    document_id: str = r.json()["document_id"]
    return document_id


def _preparer(factory: sessionmaker[Session]) -> str:
    with factory.begin() as s:
        user = identity.create_user(
            s,
            tenant_id="firm-a",
            name="P (synthetic)",
            role=Role.PREPARER,
            membership_body=None,
            membership_number=None,
            client_id=None,
            actor="test",
        )
        return user.id


def _events(factory: sessionmaker[Session], action: str) -> list[AuditEvent]:
    with factory() as s:
        return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.seq)))


def _task(factory: sessionmaker[Session], task_id: str) -> Task:
    with factory() as s:
        task = s.get_one(Task, task_id)
        s.expunge(task)
        return task


def test_agent_writes_go_through_one_validated_apply_step(
    api: TestClient, factory: sessionmaker[Session], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every declared kind is a registered, typed kind; only Intake and Returns Prep write today.
    declared = {t: spec.writes for t, spec in TASK_TYPES.items() if spec.writes}
    assert declared == {
        "document.received": ("document.classify",),
        "return.draft_requested": ("return.draft",),
    }
    assert {k for kinds in declared.values() for k in kinds} == set(WRITE_KINDS)

    applied: list[tuple[str, list[ProposedWrite]]] = []

    def spy(session: Session, task: Task, result: AgentResult, writes: list[ProposedWrite], **kw: Any) -> Any:
        applied.append((task.task_type, list(writes)))
        return apply_writes(session, task, result, writes, **kw)

    monkeypatch.setattr(orchestrator, "apply_writes", spy)

    doc = _upload(api)
    preparer = _preparer(factory)
    with factory.begin() as s:
        draft_id = queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type="return.draft_requested",
            payload=DRAFT,
            actor=preparer,
            requested_by=preparer,
        ).id
    agents = {**AGENTS, "returns_prep": _Drafter()}
    worker = Orchestrator(factory, settings, agents=agents, worker_id="w")
    while worker.run_once() is not None:
        pass

    by_type = dict(applied)
    assert by_type["document.received"] == [
        ClassifyDocument(client_id="a-client", document_id=doc, doc_type="bank_statement")
    ]
    (draft,) = by_type["return.draft_requested"]
    assert isinstance(draft, DraftReturn) and draft.request == ReturnDraftRequested.model_validate(DRAFT)
    assert all(writes == [] for task_type, writes in applied if task_type not in declared)

    # Applied and audited exactly as before: doc_type on the document, the draft as a return version.
    with factory() as s:
        assert s.scalars(select(Document.doc_type).where(Document.id == doc)).one() == "bank_statement"
        (ret,) = s.scalars(select(Return))
    (classified,) = _events(factory, "document.classified")
    assert (classified.actor, classified.subject, classified.data["doc_type"]) == (
        "agent:intake",
        doc,
        "bank_statement",
    )
    (drafted,) = _events(factory, "return.drafted")
    assert (drafted.actor, drafted.subject, drafted.data["task_id"]) == (preparer, ret.id, draft_id)
    done = _task(factory, draft_id)
    assert done.result is not None and done.result["data"]["return_id"] == ret.id  # the recorded result


@pytest.mark.parametrize(
    "write",
    [
        ProposedWrite(kind="task.delete"),  # no such kind
        ClassifyDocument(client_id="a-client", document_id="OWN", doc_type="invoice"),  # not declared
    ],
)
def test_an_unknown_or_undeclared_proposal_is_refused_and_writes_nothing(
    api: TestClient, factory: sessionmaker[Session], write: ProposedWrite
) -> None:
    doc = _upload(api)
    if isinstance(write, ClassifyDocument):
        write = write.model_copy(update={"document_id": doc})
    with factory.begin() as s:
        task_id = queue.enqueue(
            s, tenant_id="firm-a", task_type="return.draft_requested", payload=DRAFT, actor="t"
        ).id
    task = _task(factory, task_id)
    before = len(_events(factory, "document.classified"))
    with pytest.raises(AgentContractError, match="may not"), factory.begin() as s:
        apply_writes(s, task, AgentResult(outcome=Outcome.OK, summary="x"), [write], actor="agent:x")
    with factory() as s:
        assert s.scalars(select(Document.doc_type).where(Document.id == doc)).one() is None
    assert len(_events(factory, "document.classified")) == before


@pytest.mark.parametrize("target", ["other-firm", "other-client", "unknown"])
def test_a_classification_must_name_this_firms_document_of_the_tasks_client(
    api: TestClient, factory: sessionmaker[Session], target: str
) -> None:
    own = _upload(api)
    other = _upload(api, client="b-client", tenant="firm-b")
    task_id = _task_for_upload(factory, own)
    task = _task(factory, task_id)
    write = {
        "other-firm": ClassifyDocument(client_id="a-client", document_id=other, doc_type="invoice"),
        "other-client": ClassifyDocument(client_id="b-client", document_id=other, doc_type="invoice"),
        "unknown": ClassifyDocument(client_id="a-client", document_id="doc-of-nobody", doc_type="invoice"),
    }[target]
    valid = ClassifyDocument(client_id="a-client", document_id=own, doc_type="bank_statement")
    with pytest.raises(AgentContractError, match="does not own"), factory.begin() as s:
        apply_writes(
            s, task, AgentResult(outcome=Outcome.OK, summary="x"), [valid, write], actor="agent:intake"
        )
    with factory() as s:  # the valid proposal before it was not applied either
        assert [d.doc_type for d in s.scalars(select(Document))] == [None, None]
    assert _events(factory, "document.classified") == []


def _task_for_upload(factory: sessionmaker[Session], document_id: str) -> str:
    with factory() as s:
        task_id = s.scalars(
            select(Task.id).where(Task.task_type == "document.received", Task.tenant_id == "firm-a")
        ).one()
        assert s.get_one(Task, task_id).payload["document_id"] == document_id
        return task_id


class _ForeignClassifier(Agent):
    """An Intake stand-in proposing a classification of a document its task does not own."""

    info: ClassVar = AGENTS["intake"].info
    document_id = ""

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(
            outcome=Outcome.OK, summary="done", data={"document_id": self.document_id, "doc_type": "invoice"}
        )


def test_a_refused_proposal_fails_the_task_and_rolls_back_its_transaction(
    api: TestClient, factory: sessionmaker[Session], settings: Settings
) -> None:
    own = _upload(api)
    agent = _ForeignClassifier()
    agent.document_id = _upload(api, client="b-client", tenant="firm-b")
    task_id = _task_for_upload(factory, own)
    Orchestrator(factory, settings, agents={**AGENTS, "intake": agent}, worker_id="w").run_once()
    task = _task(factory, task_id)
    assert task.status == "queued" and task.error is not None
    assert task.error.startswith("AgentContractError:") and "does not own" in task.error
    assert _events(factory, "document.classified") == [] and _events(factory, "task.completed") == []
    assert [e.subject for e in _events(factory, "task.retry_scheduled")] == [task_id]
    with factory() as s:
        assert [d.doc_type for d in s.scalars(select(Document))] == [None, None]


def test_a_draft_that_nobody_could_open_fails_before_it_is_written_down(
    factory: sessionmaker[Session], settings: Settings
) -> None:
    """Writing it down would fail as well, and not say where the half of a character is (ISS-0127)."""

    class HalfACharacter(_Drafter):
        def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
            return super().handle(ctx, payload).model_copy(update={"missing": ["mapping.xero:SPEND/\ud83d"]})

    preparer = _preparer(factory)
    asked: dict[str, Any] = {"tenant_id": "firm-a", "task_type": "return.draft_requested", "payload": DRAFT}
    with factory.begin() as s:
        task_id = queue.enqueue(s, **asked, actor=preparer, requested_by=preparer).id
    agents = {**AGENTS, "returns_prep": HalfACharacter()}
    Orchestrator(factory, settings, agents=agents, worker_id="w").run_once()
    error = _task(factory, task_id).error
    assert error is not None and error.startswith(
        "UnsendableResult: missing.0: the text holds half of a char"
    )
    with factory() as s:
        assert s.scalars(select(Return)).all() == []
