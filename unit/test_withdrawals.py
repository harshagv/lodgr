"""Withdrawing a document (ISS-0062): what is behind the contract of
tests/scenarios/test_document_withdrawal.py. The reader's filter, what a run is recorded to have used and
how that follows a return through edits, redrafts and exports, results from before it was recorded, also
where they stop a return (ISS-0064), and the cost of the list. The PostgreSQL races are in
test_withdrawals_postgres.py."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, event, select, text, update
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session, sessionmaker
from test_returns import RULE
from test_returns_workflow import KNOWN, OTHER, PAYLOAD, _auth, _user

from app import audit, queue, withdrawals
from app.agents import AGENTS, Agent, AgentContext
from app.agents.intake import IntakeAgent
from app.api import create_app
from app.config import Settings
from app.db import _APPEND_ONLY, init_db
from app.documents import DocumentStore
from app.identity import Role
from app.models import (
    AuditEvent,
    DocumentWithdrawal,
    Return,
    ReturnDocumentsUsed,
    ReturnVersion,
    Task,
    TaskDocumentsUsed,
    User,
)
from app.orchestrator import Orchestrator
from app.reconcile.gstr2b_itc import REGISTER_FIX
from app.reconcile.statement_findings import STATEMENT_FIX
from app.returns import drafting
from app.returns.content import DocumentLine, Figure
from app.schemas import AgentResult, Outcome
from app.task_types import DocumentReceived, Payload
from app.tenant_data import TenantReader

NEW_TABLES = ("document_withdrawals", "task_documents_used", "return_documents_used")
BANK = b"Date,Description,Debit,Credit,Balance\n01/07/2026,FEE,22.00,,10.00\n"


class SourceForm:
    """A GSTR-3B computation that says what it used: ``cited`` is behind 3.1(e)'s taxable value,
    ``unreadable`` is why its cess is unknown (0.00 when None), ``uncited`` it took with no line to cite."""

    def __init__(self) -> None:
        self.cited = "doc-cited"
        self.unreadable: str | None = None
        self.uncited: tuple[str, ...] | None = ()

    def __call__(self, request: drafting.DraftRequest) -> drafting.FormDraft:
        for doc in request.data.documents(request.client.id):
            request.data.document_content(request.client.id, doc.id)
        ref = request.rule(RULE).ref
        assert ref is not None
        line = DocumentLine(document_id=self.cited, locator="line:9")
        known = Figure.computed(KNOWN, "Non-GST outward supplies", Decimal("7250.00"), (ref,), (line,))
        if self.unreadable is None:
            figures = (known, Figure.computed(OTHER, "Cess", Decimal("0.00"), (ref,), ()))
            return drafting.FormDraft(figures, ("6.1",), documents=self.uncited)
        figures = (known, Figure.unknown(OTHER, "Cess", (ref,)))
        return drafting.FormDraft(figures, ("6.1",), (f"document:{self.unreadable}",), self.uncited)


@dataclass
class Firm:
    """firm-a over HTTP: a manager and a preparer, uploads, drafts of one return and what it shows."""

    api: TestClient
    factory: sessionmaker[Session]
    settings: Settings
    form: SourceForm
    manager_id: str = ""
    manager: dict[str, str] = field(default_factory=dict)
    preparer_id: str = ""
    preparer: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.manager_id = _user(self.factory, Role.MANAGER, number="990002")
        self.manager = _auth(self.factory, self.manager_id)
        self.preparer_id = _user(self.factory, Role.PREPARER)
        self.preparer = _auth(self.factory, self.preparer_id)

    def upload(self, content: bytes = BANK) -> str:
        r = self.api.post(
            "/api/clients/a-client/documents",
            headers=self.preparer,
            files={"file": ("s.csv", content, "text/csv")},
        )
        assert r.status_code == 201, r.text
        return str(r.json()["document_id"])

    def withdraw(self, document_id: str, reason: Any = "wrong client", auth: Any = None) -> Any:
        url = f"/api/clients/a-client/documents/{document_id}/withdraw"
        return self.api.post(url, headers=auth or self.manager, json={"reason": reason})

    def work(self) -> None:
        while Orchestrator(self.factory, self.settings, worker_id="w").run_once() is not None:
            pass

    def draft(self) -> dict[str, Any]:
        """Draft (or redraft) the return; the task as the API shows it."""
        body = {"task_type": "return.draft_requested", "payload": PAYLOAD}
        r = self.api.post("/api/tasks", headers=self.preparer, json=body)
        assert r.status_code == 202, r.text
        self.work()
        return self.task(r.json()["id"])

    def task(self, task_id: str) -> dict[str, Any]:
        return self._get(f"/api/tasks/{task_id}")

    def ret(self) -> dict[str, Any]:
        """The one return; the list says the same of it."""
        (listed,) = self._get("/api/returns")
        shown = self._get(f"/api/returns/{listed['return_id']}")
        assert _flag(shown) == _flag(listed)
        return shown

    def edit(self, **figures: str | None) -> dict[str, Any]:
        """Set 3.1(e)'s ``known`` or ``other`` figure by hand; None clears it."""
        now = self.ret()
        fields = {"known": KNOWN, "other": OTHER}
        body = [
            {"field": fields[k], "clear": True}
            if v is None
            else {"field": fields[k], "amount": v, "note": "client's letter"}
            for k, v in figures.items()
        ]
        r = self.api.patch(
            f"/api/returns/{now['return_id']}",
            headers=self.preparer,
            json={"version": now["version"], "figures": body},
        )
        assert r.status_code == 200, r.text
        return self.ret()

    def step(self, action: str, auth: dict[str, str], expect: int, **body: Any) -> dict[str, Any]:
        now = self.ret()
        r = self.api.post(
            f"/api/returns/{now['return_id']}/{action}",
            headers=auth,
            json=body if action == "reopen" else {"version": now["version"], **body},
        )
        assert r.status_code == expect, r.text
        answer: dict[str, Any] = r.json()
        return answer

    def next_step(self, run: str, refused: int | None = None) -> dict[str, Any]:
        """What the return is waiting for in its state, with the dry run ``run``: review, approval or
        an export; the answer."""
        now = self.ret()
        if now["state"] == "draft":
            return self.step("request-review", self.preparer, refused or 200, dry_run_id=run)
        if now["state"] == "in_review":
            flags = [f["field"] for f in now["content"]["figures"] if f["flags"]]
            return self.step("approve", self.manager, refused or 201, acknowledged_flags=flags)
        return self.step("exports", self.preparer, refused or 201, format="json", dry_run_id=run)

    def take_to(self, state: str) -> str:
        """Take the draft on to ``state``; the dry run of its version."""
        run = str(self.step("dry-run", self.preparer, 201)["dry_run_id"])
        while self.ret()["state"] != state:
            self.next_step(run)
        return run

    def export(self) -> dict[str, Any]:
        """Review, approve and export the current version; the export's answer."""
        return self.next_step(self.take_to("approved"))

    def _get(self, path: str) -> Any:
        r = self.api.get(path, headers=self.preparer)
        assert r.status_code == 200, r.text
        return r.json()


def _flag(shown: dict[str, Any]) -> tuple[list[str], bool]:
    return [d["document_id"] for d in shown["withdrawn_documents"]], shown["sources_recorded"]


@pytest.fixture
def firm(
    api: TestClient, factory: sessionmaker[Session], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Firm]:
    form = SourceForm()
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), form)
    yield Firm(api, factory, settings, form)


def _engine(factory: sessionmaker[Session]) -> Engine:
    engine = factory.kw["bind"]
    assert isinstance(engine, Engine)
    return engine


def before_iss_0062(engine: Engine) -> None:
    """The database as an installation from before ISS-0062 left it: without the three tables (their
    triggers go with them)."""
    with engine.begin() as conn:
        for table in NEW_TABLES:
            conn.execute(text(f"DROP TABLE {table}"))


# -- the withdrawal -------------------------------------------------------------------------------


def test_a_reason_postgresql_cannot_store_is_422_not_500(firm: Firm) -> None:
    doc = firm.upload()
    assert firm.withdraw(doc, "wrong\x00client").status_code == 422
    with firm.factory() as s:
        assert s.scalars(select(DocumentWithdrawal)).all() == []


def test_the_role_that_counts_is_the_one_in_the_database_now(firm: Firm) -> None:
    """The user as the request loaded them is a manager; the row says preparer by the time it writes."""
    doc = firm.upload()
    with firm.factory.begin() as s:
        user = s.get_one(User, firm.manager_id)
        s.execute(
            update(User)
            .where(User.id == user.id)
            .values(role=Role.PREPARER.value)
            .execution_options(synchronize_session=False)
        )
        assert user.role == Role.MANAGER
        with pytest.raises(withdrawals.Forbidden, match="role preparer may not withdraw"):
            withdrawals.withdraw(s, user, "a-client", doc, "x")
        assert s.scalars(select(DocumentWithdrawal)).all() == []


def test_what_is_recorded_about_withdrawals_is_append_only(firm: Firm) -> None:
    doc = firm.upload()
    firm.form.cited = doc
    firm.draft()
    assert firm.withdraw(doc).status_code == 200
    assert set(NEW_TABLES) <= set(_APPEND_ONLY)
    for table in (DocumentWithdrawal, TaskDocumentsUsed, ReturnDocumentsUsed):
        with firm.factory() as s:
            assert s.scalars(select(table)).first() is not None
        with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
            s.execute(update(table).values(tenant_id="firm-b"))
        with pytest.raises(DatabaseError, match="append-only"), firm.factory.begin() as s:
            s.execute(delete(table))


# -- what agents are given ------------------------------------------------------------------------


def _reader(firm: Firm) -> TenantReader:
    return TenantReader(firm.factory, "firm-a", DocumentStore.open(firm.settings))


def test_a_reader_never_gives_out_a_withdrawn_document_by_any_query(firm: Firm) -> None:
    gone, kept = firm.upload(), firm.upload()  # the same bytes twice: two documents
    firm.withdraw(gone)
    reader = _reader(firm)
    sha256 = reader.documents("a-client")[0].sha256
    assert [d.id for d in reader.documents("a-client")] == [kept]
    assert [d.id for d in reader.documents("a-client", sha256=sha256)] == [kept]
    assert reader.document("a-client", gone) is None
    assert reader.document_content("a-client", gone) is None
    assert reader.document_content("a-client", kept) == BANK
    assert reader.documents_read == {kept}


def test_a_run_under_way_finishes_with_the_documents_it_was_told_of(firm: Firm) -> None:
    doc = firm.upload()
    reader = _reader(firm)
    assert [d.id for d in reader.documents("a-client")] == [doc]
    assert firm.withdraw(doc).status_code == 200
    assert reader.document_content("a-client", doc) == BANK and reader.documents_read == {doc}
    assert reader.document_content("b-client", doc) is None  # still that client's only
    assert _reader(firm).document_content("a-client", doc) is None  # the next run


def test_intake_says_the_same_of_a_withdrawn_document_as_of_one_never_uploaded(firm: Firm) -> None:
    doc = firm.upload()
    with firm.factory() as s:
        payload = s.scalars(select(Task)).one().payload
    firm.withdraw(doc)

    def intake(**change: Any) -> dict[str, Any]:
        ctx = AgentContext("firm-a", "t", firm.settings, _reader(firm))
        return IntakeAgent().handle(ctx, DocumentReceived.model_validate(payload | change)).model_dump()

    named, unknown = intake(), intake(document_id="never-uploaded")
    assert named.pop("missing") == [f"document:{doc}"]
    assert unknown.pop("missing") == ["document:never-uploaded"]
    assert named == unknown and named["outcome"] == "unknown" and named["emits"] == []
    by_bytes, other_bytes = intake(document_id=None), intake(document_id=None, sha256="0" * 64)
    assert by_bytes == other_bytes and by_bytes["outcome"] == "unknown"


# -- what a run used ------------------------------------------------------------------------------


def test_named_documents_finds_ids_at_any_depth_and_only_ids() -> None:
    data = {
        "document_id": "a",
        "matched": [{"lineage": [{"document_id": "b", "locator": "line:1"}]}, ({"document_id": "c"},)],
        "note": "document:not-this",
        "by": {"document_id": None},
        "ids": {"document_id": ["not-text"]},
    }
    missing = ["document:d", "document.bank_statement", "profile.document:e"]
    assert withdrawals.named_documents(data, missing) == {"a", "b", "c", "d"}
    assert withdrawals.named_documents(None) == set()


class _Reads(Agent):
    """Reads every document of the client and answers ``answer``."""

    info: ClassVar = AGENTS["reconcile"].info
    answer: Any = None

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        for doc in ctx.data.documents("a-client"):
            ctx.data.document_content("a-client", doc.id)
        result: AgentResult = self.answer
        return result


@pytest.mark.parametrize(
    ("answer", "used"),
    [
        (AgentResult(outcome=Outcome.OK, summary="s"), "read"),
        (AgentResult(outcome=Outcome.OK, summary="s", documents_used=("x",)), "x"),
        (AgentResult(outcome=Outcome.OK, summary="s", documents_used=()), None),
        (AgentResult(outcome=Outcome.UNKNOWN, summary="s", missing=["document:m"], documents_used=()), "m"),
        (AgentResult(outcome=Outcome.REFUSED, summary="s"), None),
        ({"outcome": "ok", "summary": "s", "documents_used": []}, "read"),
    ],
    ids=["does-not-say", "says", "says-none", "names-one", "refused", "untyped-is-not-believed"],
)
def test_a_run_is_recorded_to_have_used_what_it_says_else_everything_it_read(
    firm: Firm, answer: Any, used: str | None
) -> None:
    doc = firm.upload()
    firm.work()
    agent = _Reads()
    agent.answer = answer
    payload = {
        "client_id": "a-client",
        "kind": "bank",
        "period_start": "2026-07-01",
        "period_end": "2026-07-31",
    }
    with firm.factory.begin() as s:
        task_id = queue.enqueue(
            s, tenant_id="firm-a", task_type="reconcile.requested", payload=payload, actor="test"
        ).id
    agents = {**AGENTS, "reconcile": agent}
    assert Orchestrator(firm.factory, firm.settings, agents=agents, worker_id="w").run_once() == task_id
    with firm.factory() as s:
        (row,) = s.scalars(select(TaskDocumentsUsed).where(TaskDocumentsUsed.task_id == task_id))
        task = s.get_one(Task, task_id)
    assert row.document_ids == ([] if used is None else [doc] if used == "read" else [used])
    assert task.result is not None and "documents_used" not in task.result  # beside the result, not in it


# -- how it follows a return ----------------------------------------------------------------------


def test_the_flag_follows_the_current_version_through_edits_redrafts_and_exports(firm: Firm) -> None:
    """Exported before the withdrawals: a flagged return is not exported (ISS-0064)."""
    cited, uncited, unreadable = firm.upload(), firm.upload(), firm.upload()
    firm.form.cited, firm.form.uncited, firm.form.unreadable = cited, (uncited,), unreadable
    first = firm.draft()
    firm.edit(other="12.00")
    exported = firm.export()
    assert _flag(exported) == ([], True)
    for doc in (unreadable, uncited, cited):
        assert firm.withdraw(doc).status_code == 200
    everything = ([cited, uncited, unreadable], True)  # in upload order
    assert _flag(firm.task(first["id"])) == everything

    # The unknown figure was entered by hand: nothing rests on the unreadable file any more.
    (flagged,) = firm.ret()["exports"]
    assert _flag(flagged) == _flag(firm.ret()) == ([cited, uncited], True)
    assert flagged == exported | {"withdrawn_documents": flagged["withdrawn_documents"]}

    # Reopened and the entry cleared: the figure is unknown again, for the reason it was before.
    firm.step("reopen", firm.preparer, 200, reason="new files")
    assert _flag(firm.edit(other=None)) == everything
    assert _flag(firm.edit(other="12.00")) == ([cited, uncited], True)
    assert _flag(firm.edit(other=None)) == everything

    # Redrafted from other files: the return is clean, and the export still says what it rested on.
    firm.form.cited, firm.form.uncited, firm.form.unreadable = firm.upload(), (), None
    again = firm.draft()
    assert again["outcome"] == "ok" and _flag(again) == _flag(firm.ret()) == ([], True)
    (export,) = firm.ret()["exports"]
    assert export == flagged
    assert _flag(firm.task(first["id"])) == everything


def test_a_redraft_that_gives_the_same_version_again_counts_with_its_own_documents(firm: Firm) -> None:
    """The version hashes the figures, not what was read without a line to cite."""
    first, second = firm.upload(), firm.upload()
    firm.form.uncited = (first,)
    firm.draft()
    version = firm.ret()["version"]
    firm.withdraw(first)
    assert _flag(firm.ret()) == ([first], True)
    firm.form.uncited = (second,)
    firm.draft()
    assert firm.ret()["version"] == version and _flag(firm.ret()) == ([], True)
    firm.withdraw(second)
    assert _flag(firm.ret()) == ([second], True)


def test_a_computation_that_does_not_say_what_it_used_is_taken_to_use_all_it_read(firm: Firm) -> None:
    doc = firm.upload()
    firm.form.uncited = None
    firm.draft()
    firm.withdraw(doc)
    assert _flag(firm.ret()) == ([doc], True)


def test_the_flag_changes_nothing_that_was_recorded(firm: Firm) -> None:
    doc = firm.upload()
    firm.form.cited = doc
    task_id = firm.draft()["id"]
    export = firm.export()
    url = f"/api/returns/{firm.ret()['return_id']}/exports/{export['export_id']}/content"

    def recorded() -> tuple[Any, ...]:
        ret, task = firm.ret(), firm.task(task_id)
        exported = firm.api.get(url, headers=firm.preparer).content
        for shown in (ret, task, *ret["exports"]):
            del shown["withdrawn_documents"]
        return ret, task, exported

    before = recorded()
    assert firm.withdraw(doc).status_code == 200
    assert recorded() == before
    assert _flag(firm.ret()) == _flag(firm.ret()["exports"][0]) == ([doc], True)


# -- results from before this was recorded --------------------------------------------------------


def test_an_installation_with_documents_tasks_and_returns_upgrades_by_starting(firm: Firm) -> None:
    """The three tables are created at startup. What was recorded before is flagged by what it names and
    says that this is all that could be checked; a redraft is recorded in full. Exported before the
    withdrawals: a flagged return is not exported (ISS-0064)."""
    cited, uncited, unreadable = firm.upload(), firm.upload(), firm.upload()
    firm.form.cited, firm.form.uncited, firm.form.unreadable = cited, (uncited,), unreadable
    task_id = firm.draft()["id"]
    before_iss_0062(_engine(firm.factory))

    with TestClient(create_app(firm.settings)) as api:
        firm.api = api
        assert _flag(firm.task(task_id)) == _flag(firm.ret()) == ([], False)
        assert _flag(firm.edit(other="12.00")) == _flag(firm.export()) == ([], False)
        for doc in (cited, uncited, unreadable):
            assert firm.withdraw(doc).status_code == 200
        # An edit of a version nothing was recorded for does not pretend to know more.
        assert _flag(firm.ret()) == _flag(firm.ret()["exports"][0]) == ([cited], False)
        firm.step("reopen", firm.preparer, 200, reason="redraft")
        named = ([cited, unreadable], False)  # not a word of ``uncited``, and it says so
        assert _flag(firm.edit(other=None)) == _flag(firm.task(task_id)) == named
        assert _flag(firm.edit(other="12.00")) == ([cited], False)
        firm.edit(other=None)
        firm.form.cited, firm.form.uncited, firm.form.unreadable = "other", (), None
        firm.draft()
        assert _flag(firm.ret()) == ([], True)
        assert _flag(firm.ret()["exports"][0]) == ([cited], False)
    with firm.factory() as s:
        assert audit.verify(s).ok


def test_a_version_made_current_by_a_worker_that_records_nothing_is_not_called_recorded(firm: Firm) -> None:
    """During an upgrade an old worker can still complete a draft: the row on record is of the version
    before, and says nothing of the new one."""
    doc = firm.upload()
    firm.form.uncited = (doc,)
    firm.draft()
    with firm.factory.begin() as s:
        ret = s.scalars(select(Return)).one()
        old = s.scalars(select(ReturnVersion)).one()
        s.add(
            ReturnVersion(
                tenant_id=old.tenant_id,
                return_id=ret.id,
                version="f" * 64,
                content=old.content,
                outcome=old.outcome,
                missing=old.missing,
                created_by=old.created_by,
                task_id=old.task_id,
            )
        )
        ret.version = "f" * 64
    firm.withdraw(doc)
    assert _flag(firm.ret()) == ([], False)


@pytest.mark.parametrize("only_uncited", [False, True], ids=["names-one", "names-none"])
@pytest.mark.parametrize(
    ("state", "step", "way_on"),
    [
        ("draft", "sent for review", "redraft it"),
        ("in_review", "approved", "reopen it, redraft it and send it for review again"),
        ("approved", "exported", "reopen it, redraft it and have it approved again"),
        ("exported", "exported again", "reopen it, redraft it and have it approved again"),
    ],
)
def test_a_return_from_before_is_stopped_by_the_withdrawn_documents_it_names_and_no_others(
    firm: Firm, state: str, step: str, way_on: str, only_uncited: bool
) -> None:
    """``sources_recorded`` false (ISS-0064): no API can make such a return, so no acceptance test has one."""
    cited, uncited = firm.upload(), firm.upload()
    firm.form.cited, firm.form.uncited = cited, (uncited,)
    firm.draft()
    run = firm.take_to(state)
    before_iss_0062(_engine(firm.factory))
    init_db(_engine(firm.factory))
    firm.withdraw(uncited)
    if only_uncited:
        assert _flag(firm.ret()) == ([], False)
        firm.next_step(run)
        return
    firm.withdraw(cited)
    before = firm.ret()
    assert _flag(before) == ([cited], False)
    assert firm.next_step(run, refused=409)["detail"] == (
        f"this return cannot be {step}: it used a document that has since been withdrawn ({cited}); {way_on}"
    )
    assert firm.ret() == before


# -- cost -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("recorded", [True, False])
def test_a_list_of_100_returns_takes_the_same_two_queries_as_a_list_of_one(
    firm: Firm, recorded: bool
) -> None:
    doc = firm.upload()
    firm.form.cited = doc
    firm.draft()
    firm.withdraw(doc)
    if not recorded:
        before_iss_0062(_engine(firm.factory))
        init_db(_engine(firm.factory))
        firm.withdraw(doc)

    def queries() -> tuple[int, int]:
        """The returns listed, all flagged, and the queries it took."""
        seen: list[str] = []
        engine = _engine(firm.factory)

        def count(_conn: Any, _cur: Any, statement: str, *_: Any) -> None:
            if statement.lstrip().upper().startswith("SELECT"):
                seen.append(statement)

        event.listen(engine, "before_cursor_execute", count)
        try:
            with firm.factory() as s:
                listed = withdrawals.check_returns(s, "firm-a")
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert all([w.document_id for w in c.withdrawn] == [doc] for _, c in listed)
        assert all(c.recorded is recorded for _, c in listed)
        return len(listed), len(seen)

    assert queries() == (1, 2)
    with firm.factory.begin() as s:
        ret, version = s.scalars(select(Return)).one(), s.scalars(select(ReturnVersion)).one()
        for n in range(99):
            copy_id = f"copy-{n:02d}"
            s.add(
                Return(
                    id=copy_id,
                    tenant_id=ret.tenant_id,
                    client_id=ret.client_id,
                    form=ret.form,
                    jurisdiction=ret.jurisdiction,
                    period_start=date(1900 + n, 1, 1),
                    period_end=date(1900 + n, 1, 31),
                    state=ret.state,
                    version=ret.version,
                )
            )
            s.flush()
            s.add(
                ReturnVersion(
                    tenant_id=ret.tenant_id,
                    return_id=copy_id,
                    version=version.version,
                    content=version.content,
                    outcome=version.outcome,
                    missing=version.missing,
                    created_by=version.created_by,
                    task_id=version.task_id,
                )
            )
            if recorded:
                s.add(
                    ReturnDocumentsUsed(
                        tenant_id=ret.tenant_id, return_id=copy_id, version=ret.version, document_ids=[doc]
                    )
                )
    assert queries() == (100, 2)


# -- who sees what, and where the reason is -------------------------------------------------------


def test_the_reason_is_stored_masked_and_a_client_user_never_sees_it_or_who(
    firm: Firm, tmp_path: Path
) -> None:
    doc = firm.upload()
    pan = "ZZZPZ" + "1234Z"  # synthetic
    shown = firm.withdraw(doc, f"  belongs to {pan}  ").json()["withdrawn"]
    assert pan not in shown["reason"] and shown["reason"].startswith("belongs to ")
    assert shown["withdrawn_by"] == firm.manager_id
    with firm.factory() as s:
        row = s.scalars(select(DocumentWithdrawal)).one()
        (logged,) = s.scalars(select(AuditEvent).where(AuditEvent.action == "document.withdrawn"))
        assert row.reason == logged.data["reason"] == shown["reason"]
        assert (logged.actor, logged.subject) == (firm.manager_id, doc)
        assert audit.verify(s).ok
    assert pan.encode() not in (tmp_path / "lodgr.db").read_bytes()

    client = _auth(firm.factory, _user(firm.factory, Role.CLIENT))
    for path in ("", f"/{doc}"):
        body = firm.api.get(f"/api/clients/a-client/documents{path}", headers=client).json()
        seen = body[0] if isinstance(body, list) else body
        assert seen["withdrawn"] == {
            "withdrawn_at": shown["withdrawn_at"],
            "withdrawn_by": None,
            "reason": None,
        }


def test_every_finding_an_uploaded_file_can_leave_stuck_names_withdrawal_as_a_way_out() -> None:
    stuck = [REGISTER_FIX["document_differs"], REGISTER_FIX["not_on_later_register"]]
    stuck += [STATEMENT_FIX["balances_do_not_run_on"], STATEMENT_FIX["repeat_not_settled"]]
    for fix in stuck:
        assert "partner or manager can withdraw" in fix
    assert "goes on past these lines" in STATEMENT_FIX["repeat_not_settled"]
