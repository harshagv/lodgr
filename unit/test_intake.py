"""Intake (ISS-0009): document.received -> classification, recorded on the document by the orchestrator."""

from __future__ import annotations

import hashlib
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import audit, queue
from app.agents import AGENTS, Agent, AgentContext, AgentInfo
from app.agents.base import Access
from app.agents.intake import IntakeAgent
from app.config import Settings
from app.documents import DocumentStore
from app.models import AuditEvent, Document, Task
from app.orchestrator import Orchestrator
from app.schemas import AgentResult, Outcome
from app.task_types import DocumentReceived, Payload
from app.tenant_data import TenantReader

HEADERS = {"X-Lodgr-Tenant": "firm-a"}
BANK = b"Date,Description,Debit,Credit,Balance\n01/07/2026,FEE,22.00,,10.00\n"
NOT_A_FORMAT = b"Name,Age,City\nAsha,34,Mysuru\n"


def _upload(api: TestClient, content: bytes, name: str = "statement.csv") -> dict[str, Any]:
    r = api.post(
        "/api/clients/a-client/documents", headers=HEADERS, files={"file": (name, content, "text/csv")}
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def _run(factory: sessionmaker[Session], settings: Settings, **kw: Any) -> Task:
    task_id = Orchestrator(factory, settings, worker_id="w1", **kw).run_once()
    assert task_id is not None
    with factory() as s:
        return s.get_one(Task, task_id)


def _doc_type(api: TestClient, document_id: str) -> str | None:
    r = api.get(f"/api/clients/a-client/documents/{document_id}", headers=HEADERS)
    assert r.status_code == 200, r.text
    value: str | None = r.json()["doc_type"]
    return value


def test_classifies_records_audits_and_emits(
    api: TestClient, factory: sessionmaker[Session], settings: Settings
) -> None:
    doc = _upload(api, BANK)["document_id"]
    task = _run(factory, settings)
    assert (task.outcome, task.result and task.result["data"]) == (
        "ok",
        {"document_id": doc, "doc_type": "bank_statement", "format": "bank_csv"},
    )
    assert _doc_type(api, doc) == "bank_statement"
    emitted = _run(factory, settings)  # the queued document.classified task (Reconcile, still M0)
    assert (emitted.task_type, emitted.parent_id, emitted.payload) == (
        "document.classified",
        task.id,
        {"client_id": "a-client", "document_id": doc, "doc_type": "bank_statement"},
    )
    with factory() as s:
        event = s.scalars(select(AuditEvent).where(AuditEvent.action == "document.classified")).one()
        assert audit.verify(s).ok
    assert (event.subject, event.data) == (
        doc,
        {"client_id": "a-client", "doc_type": "bank_statement", "task_id": task.id},
    )


def test_unrecognised_document_is_recorded_unknown_and_emits_nothing(
    api: TestClient, factory: sessionmaker[Session], settings: Settings
) -> None:
    doc = _upload(api, NOT_A_FORMAT, name="bank_statement.csv")["document_id"]
    task = _run(factory, settings)
    assert task.outcome == "unknown" and task.result is not None
    assert task.result["data"] == {"document_id": doc, "doc_type": "unknown", "format": None}
    assert task.result["emits"] == [] and task.result["missing"] == [f"document:{doc}"]
    assert "Asha" not in (task.summary or "") and "bank_statement.csv" not in (task.summary or "")
    assert _doc_type(api, doc) == "unknown"


def test_document_never_stored_is_unknown_and_records_nothing(
    factory: sessionmaker[Session], settings: Settings
) -> None:
    payload = {
        "client_id": "a-client",
        "source": "email",
        "filename": "x.csv",
        "content_type": "text/csv",
        "sha256": hashlib.sha256(BANK).hexdigest(),
    }
    with factory.begin() as s:
        queue.enqueue(s, tenant_id="firm-a", task_type="document.received", payload=payload, actor="test")
    task = _run(factory, settings)
    assert task.outcome == "unknown" and task.result is not None
    assert (task.result["emits"], task.result["missing"]) == ([], ["document"])
    with factory() as s:
        assert s.scalars(select(AuditEvent).where(AuditEvent.action == "document.classified")).all() == []


def test_same_bytes_uploaded_twice_classify_each_document_once(
    api: TestClient, factory: sessionmaker[Session], settings: Settings
) -> None:
    first, second = (_upload(api, BANK)["document_id"] for _ in range(2))
    ids = [(_run(factory, settings).result or {})["data"]["document_id"] for _ in range(2)]
    assert ids == [first, second]
    assert [_doc_type(api, d) for d in (first, second)] == ["bank_statement"] * 2


def test_another_firms_document_with_the_same_bytes_is_never_read(
    api: TestClient, factory: sessionmaker[Session], settings: Settings
) -> None:
    doc = _upload(api, BANK)["document_id"]
    with factory.begin() as s:  # firm B claims the same bytes for its own client
        payload = {
            "client_id": "b-client",
            "source": "email",
            "filename": "x.csv",
            "content_type": "text/csv",
            "sha256": hashlib.sha256(BANK).hexdigest(),
        }
        queue.enqueue(s, tenant_id="firm-b", task_type="document.received", payload=payload, actor="test")
    outcomes = [_run(factory, settings) for _ in range(2)]
    by_firm = {t.tenant_id: t for t in outcomes}
    assert by_firm["firm-b"].outcome == "unknown"
    assert by_firm["firm-a"].outcome == "ok" and _doc_type(api, doc) == "bank_statement"


def test_tampered_document_fails_the_task_instead_of_guessing(
    api: TestClient, factory: sessionmaker[Session], settings: Settings
) -> None:
    doc = _upload(api, BANK)["document_id"]
    path = settings.documents_dir / f"{doc}.enc"
    path.write_bytes(path.read_bytes()[:-1] + bytes([path.read_bytes()[-1] ^ 1]))
    task = _run(factory, settings)
    assert task.status == "queued" and "DocumentIntegrityError" in (task.error or "")
    assert _doc_type(api, doc) is None


class _Rogue(Agent):
    """An Intake stand-in returning a fixed result, to test the orchestrator's checks."""

    info: ClassVar[AgentInfo] = AgentInfo(
        name="intake",
        title="Rogue",
        job="test",
        access=Access.NONE,
        pricing="-",
        consumes=("document.received",),
        emits=("document.classified",),
    )

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(outcome=Outcome.OK, summary="done", data=self.data)


@pytest.mark.parametrize(
    "data",
    [
        {"document_id": "doc-of-nobody", "doc_type": "bank_statement"},
        {"document_id": "OTHER", "doc_type": "bank_statement"},  # replaced by firm B's document id
        {"document_id": "OWN", "doc_type": "form17"},
        {"document_id": "OWN"},
    ],
)
def test_orchestrator_refuses_a_classification_outside_the_task_or_contract(
    api: TestClient, factory: sessionmaker[Session], settings: Settings, data: dict[str, Any]
) -> None:
    own = _upload(api, BANK)["document_id"]
    r = api.post(
        "/api/clients/b-client/documents",
        headers={"X-Lodgr-Tenant": "firm-b"},
        files={"file": ("b.csv", NOT_A_FORMAT, "text/csv")},
    )
    other = r.json()["document_id"]
    data = {**data, "document_id": {"OWN": own, "OTHER": other}.get(data["document_id"], data["document_id"])}
    agents = {**AGENTS, "intake": _Rogue(data)}
    task = _run(factory, settings, agents=agents)
    assert task.status == "queued" and "AgentContractError" in (task.error or "")
    with factory() as s:
        assert [d.doc_type for d in s.scalars(select(Document))] == [None, None]


# -- ISS-0017: document.received names the stored document by document_id --------------------------


def _intake(
    factory: sessionmaker[Session], settings: Settings, tenant_id: str, payload: dict[str, Any]
) -> AgentResult:
    """Run Intake directly (no orchestrator, so nothing is recorded between calls)."""
    ctx = AgentContext(
        tenant_id=tenant_id,
        task_id="t",
        settings=settings,
        data=TenantReader(factory, tenant_id, DocumentStore.open(settings)),
    )
    return IntakeAgent().handle(ctx, DocumentReceived.model_validate(payload))


def _received(document_id: str | None, content: bytes = BANK, client_id: str = "a-client") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "client_id": client_id,
        "source": "portal",
        "filename": "x.csv",
        "content_type": "text/csv",
        "sha256": hashlib.sha256(content).hexdigest(),
    }
    if document_id is not None:
        payload["document_id"] = document_id
    return payload


def test_upload_queues_the_stored_documents_id(api: TestClient, factory: sessionmaker[Session]) -> None:
    body = _upload(api, BANK)
    with factory() as s:
        task = s.get_one(Task, body["task_id"])
    assert task.payload["document_id"] == body["document_id"]


def test_concurrent_tasks_for_duplicate_uploads_each_classify_their_own_document(
    api: TestClient, factory: sessionmaker[Session], settings: Settings
) -> None:
    """Two workers run both uploads' tasks before either result is recorded (the PostgreSQL race):
    each task still names, and classifies, its own document."""
    uploads = [_upload(api, BANK) for _ in range(2)]
    with factory() as s:
        payloads = [s.get_one(Task, u["task_id"]).payload for u in reversed(uploads)]
    ids = [_intake(factory, settings, "firm-a", p).data["document_id"] for p in payloads]
    assert ids == [u["document_id"] for u in reversed(uploads)]


def test_payload_without_document_id_keeps_the_sha256_lookup(
    api: TestClient, factory: sessionmaker[Session], settings: Settings
) -> None:
    doc = _upload(api, BANK)["document_id"]
    result = _intake(factory, settings, "firm-a", _received(None))
    assert (result.outcome, result.data["document_id"]) == (Outcome.OK, doc)


@pytest.mark.parametrize(
    "case", ["no_such_document", "another_firms_document", "another_client", "other_bytes"]
)
def test_named_document_that_does_not_match_is_unknown_and_recorded_nowhere(
    api: TestClient, factory: sessionmaker[Session], settings: Settings, case: str
) -> None:
    own = _upload(api, BANK)["document_id"]
    r = api.post(
        "/api/clients/b-client/documents",
        headers={"X-Lodgr-Tenant": "firm-b"},
        files={"file": ("b.csv", BANK, "text/csv")},
    )
    other_firms = r.json()["document_id"]
    payload = {
        "no_such_document": _received("doc-of-nobody"),
        "another_firms_document": _received(other_firms),
        "another_client": _received(own, client_id="b-client"),
        "other_bytes": _received(own, content=NOT_A_FORMAT),
    }[case]
    named = payload["document_id"]
    result = _intake(factory, settings, "firm-a", payload)
    assert result.outcome == Outcome.UNKNOWN
    assert result.data == {"document_id": None, "doc_type": "unknown", "format": None}
    assert (result.emits, result.missing) == ([], [f"document:{named}"])

    def recorded() -> tuple[list[str | None], int]:
        with factory() as s:
            doc_types = [d.doc_type for d in s.scalars(select(Document).order_by(Document.id))]
            events = s.scalars(select(AuditEvent).where(AuditEvent.action == "document.classified")).all()
            return doc_types, len(events)

    while Orchestrator(factory, settings, worker_id="w1").run_once() is not None:  # both uploads
        pass
    before = recorded()
    with factory.begin() as s:
        task_id = queue.enqueue(
            s, tenant_id="firm-a", task_type="document.received", payload=payload, actor="test"
        ).id
    task = _run(factory, settings)
    assert (task.id, task.outcome) == (task_id, "unknown")
    assert recorded() == before  # the orchestrator recorded nothing on any document


def test_document_id_is_optional_but_validated() -> None:
    assert DocumentReceived.model_validate(_received(None)).document_id is None
    assert DocumentReceived.model_validate(_received("doc-1")).document_id == "doc-1"
    for bad in ("", "../x", "a" * 65):
        with pytest.raises(ValueError):
            DocumentReceived.model_validate(_received(bad))
    with pytest.raises(ValueError):
        DocumentReceived.model_validate({**_received("doc-1"), "documentid": "doc-1"})
