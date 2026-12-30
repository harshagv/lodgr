"""The returns core (ISS-0024): content and version hashing, figure guardrails, rule-version lookup,
the draft lifecycle (preparer from the requester only, header-only refusal, one return per
client/form/period, immutable versions) and the token-only, firm-scoped read routes."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session, sessionmaker

from app import identity, queue
from app.agents import AGENTS, Agent, AgentContext
from app.config import ROOT, Settings
from app.identity import MembershipBody, Role
from app.models import AuditEvent, Return, ReturnPreparer, ReturnVersion, Task, User, utcnow
from app.orchestrator import LEASE, Orchestrator
from app.returns import drafting
from app.returns.content import (
    DocumentLine,
    Figure,
    FigureStatus,
    Flag,
    FlagCode,
    InexactMoney,
    PreparerEntry,
    ReturnContent,
    RuleRef,
    canonical_json,
    money,
    version_of,
)
from app.returns.rules import lookup_rule, missing_rule
from app.returns.service import ReturnState
from app.rules_engine import UnverifiedRule, load_pack
from app.schemas import AgentResult, Outcome
from app.task_types import Payload, ReturnDraftRequested
from app.tenant_data import TenantReader

RULE = "in.gst.gstr3b.table_3_1_e"
FIELD = "3.1(e).taxable_value"
PAYLOAD: dict[str, Any] = {
    "client_id": "a-client",
    "jurisdiction": "in",
    "form": "GSTR-3B",
    "period_start": "2026-09-01",
    "period_end": "2026-09-30",
}
RULE_REF = RuleRef(id=RULE, effective_from=date(2026, 4, 1))
LINE = DocumentLine(document_id="doc-1", locator="line:9")


# -- content, money and the version hash ----------------------------------------------------------


def test_money_is_exact_and_never_rounds() -> None:
    assert money(Decimal("7250")) == "7250.00"
    assert money(Decimal("-12.5")) == "-12.50"
    assert money(Decimal("-0.00")) == "0.00"
    with pytest.raises(InexactMoney):
        money(Decimal("1.005"))
    with pytest.raises(InexactMoney):
        money(Decimal("NaN"))


def test_version_is_the_sha256_of_the_canonical_json() -> None:
    content = {"b": "₹ 1.00", "a": [{"y": None, "x": "2"}]}
    reordered = {"a": [{"x": "2", "y": None}], "b": "₹ 1.00"}
    spec = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    assert canonical_json(content) == canonical_json(reordered) == spec.decode()
    assert version_of(content) == version_of(reordered) == hashlib.sha256(spec).hexdigest()
    assert version_of({**content, "b": "₹ 1.01"}) != version_of(content)


def _content(figures: tuple[Figure, ...], not_prepared: tuple[str, ...] = ("6.1",)) -> ReturnContent:
    return ReturnContent(
        form="GSTR-3B",
        jurisdiction="in",
        client_id="a-client",
        registration_id=None,
        period="2026-09-01/2026-09-30",
        currency="INR",
        pack_version="0" * 64,
        figures=figures,
        not_prepared=not_prepared,
    )


def test_content_is_plain_json_and_hashes_the_same_after_a_round_trip() -> None:
    fig = Figure.computed(FIELD, "Non-GST outward supplies", Decimal("7250.00"), (RULE_REF,), (LINE,))
    data = _content((fig,)).as_json()
    assert data["figures"][0]["rules"] == [{"id": RULE, "effective_from": "2026-04-01"}]
    assert data["figures"][0]["amount"] == data["figures"][0]["computed_amount"] == "7250.00"
    assert version_of(json.loads(canonical_json(data))) == version_of(data)
    assert ReturnContent.model_validate(data).as_json() == data


def test_a_row_not_prepared_has_no_figure_and_fields_are_unique() -> None:
    fig = Figure.unknown(FIELD, "Non-GST outward supplies", (RULE_REF,))
    with pytest.raises(ValidationError, match="not prepared"):
        _content((fig,), not_prepared=("3.1(e)",))
    with pytest.raises(ValidationError, match="twice"):
        _content((fig, fig))


def _figure(**over: Any) -> Figure:
    base: dict[str, Any] = {
        "field": FIELD,
        "label": "Non-GST outward supplies",
        "amount": "10.00",
        "computed_amount": "10.00",
        "exact_amount": "10.00",
        "status": "computed",
        "rules": [RULE_REF],
        "lineage": [LINE],
        "flags": [],
    }
    return Figure.model_validate(base | over)


def test_no_figure_carries_a_silent_number() -> None:
    differs = Flag(code=FlagCode.DIFFERS_FROM_COMPUTATION, message="edited by the preparer")
    untraced = Flag(code=FlagCode.UNTRACED, message="no source")
    entry = PreparerEntry(user_id="u1", note="from the client's letter")
    assert _figure().status is FigureStatus.COMPUTED
    assert _figure(amount="11.00", status="edited", flags=[differs]).computed_amount == "10.00"
    assert _figure(
        computed_amount=None, exact_amount=None, status="preparer_entered", flags=[untraced], lineage=[entry]
    )
    bad = [
        {"amount": "11.00"},  # computed, but not the computed amount
        {"amount": "11.00", "status": "edited"},  # edited without the flag
        {"computed_amount": None, "exact_amount": None, "status": "preparer_entered"},  # unflagged
        {"status": "unknown"},  # unknown with an amount
        {"amount": None},  # no amount, yet computed
        {"amount": "10.0"},  # not a money string
        {"amount": 10.0},  # a float
    ]
    for over in bad:
        with pytest.raises(ValidationError):
            _figure(**over)
    unknown = Figure.unknown(FIELD, "Non-GST outward supplies", (RULE_REF,))
    assert (unknown.amount, unknown.computed_amount, unknown.exact_amount) == (None, None, None)


# -- rule-version lookup --------------------------------------------------------------------------


def test_the_rule_in_effect_on_the_periods_last_day_governs() -> None:
    pack = load_pack(ROOT / "packs", "in")
    found = lookup_rule(pack, RULE, date(2026, 9, 30), production=False)
    assert (found.ref, found.missing) == (RULE_REF, None)
    before = lookup_rule(pack, RULE, date(2026, 3, 31), production=False)
    assert (before.ref, before.missing) == (None, f"rule.{RULE}") == (None, missing_rule(RULE))
    assert lookup_rule(pack, "in.gst.no_such_rule", date(2026, 9, 30), production=False).missing == (
        "rule.in.gst.no_such_rule"
    )
    with pytest.raises(UnverifiedRule):  # every computation rule is unverified so far
        lookup_rule(pack, RULE, date(2026, 9, 30), production=True)


# -- the draft lifecycle --------------------------------------------------------------------------


class FakeForm:
    """A registered computation with one figure from the 3.1(e) rule, its amount set by the test."""

    def __init__(self) -> None:
        self.amount: str | None = "7250.00"
        self.calls = 0

    def __call__(self, request: drafting.DraftRequest) -> drafting.FormDraft:
        self.calls += 1
        rule = request.rule(RULE)
        if rule.ref is None or self.amount is None:
            missing = rule.missing or "document.sales_register"
            unknown = Figure.unknown(FIELD, "Non-GST outward supplies", (rule.ref,) if rule.ref else ())
            return drafting.FormDraft((unknown,), ("6.1",), (missing,))
        fig = Figure.computed(FIELD, "Non-GST outward supplies", Decimal(self.amount), (rule.ref,), (LINE,))
        return drafting.FormDraft((fig,), ("6.1",))


@pytest.fixture
def form(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeForm]:
    fake = FakeForm()
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), fake)
    yield fake


def _user(
    factory: sessionmaker[Session], role: Role, tenant: str = "firm-a", number: str | None = None
) -> str:
    body = MembershipBody.ICAI if number else None
    with factory.begin() as s:
        user = identity.create_user(
            s,
            tenant_id=tenant,
            name=f"{role} (synthetic)",
            role=role,
            membership_body=body,
            membership_number=number,
            client_id="a-client" if role is Role.CLIENT else None,  # ISS-0032: client users have one
            actor="test",
        )
        return user.id


def _draft(factory: sessionmaker[Session], settings: Settings, requester: str | None, **payload: Any) -> Task:
    with factory.begin() as s:
        task_id = queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type="return.draft_requested",
            payload=PAYLOAD | payload,
            actor=requester or "api",
            requested_by=requester,
        ).id
    assert Orchestrator(factory, settings, worker_id="w").run_once() == task_id
    with factory() as s:
        return s.get_one(Task, task_id)


def _rows(factory: sessionmaker[Session], model: Any) -> list[Any]:
    with factory() as s:
        return list(s.scalars(select(model)))


def _preparers(factory: sessionmaker[Session]) -> list[str]:
    with factory() as s:
        return list(s.scalars(select(ReturnPreparer.user_id).order_by(ReturnPreparer.seq)))


def test_a_draft_without_a_named_preparer_is_refused_and_writes_nothing(
    factory: sessionmaker[Session], settings: Settings, form: FakeForm
) -> None:
    task = _draft(factory, settings, None)
    assert (task.status, task.outcome) == ("done", "refused")
    assert task.summary and "named preparer" in task.summary
    assert form.calls == 0  # refused before the computation runs
    assert _rows(factory, Return) == [] and _rows(factory, ReturnVersion) == []


def test_the_requester_is_the_preparer(
    factory: sessionmaker[Session], settings: Settings, form: FakeForm
) -> None:
    preparer = _user(factory, Role.PREPARER)
    task = _draft(factory, settings, preparer)
    assert (task.status, task.outcome) == ("done", "ok"), task.error
    assert task.result is not None
    data = task.result["data"]
    (ret,) = _rows(factory, Return)
    (stored,) = _rows(factory, ReturnVersion)
    assert (data["return_id"], data["version"], data["state"]) == (ret.id, ret.version, "draft")
    assert "content" not in data  # the content lives in the return, not the task
    assert stored.version == ret.version == hashlib.sha256(stored.content.encode()).hexdigest()
    content = json.loads(stored.content)
    assert content["figures"][0]["amount"] == "7250.00"
    assert (content["client_id"], content["period"], content["currency"]) == (
        "a-client",
        "2026-09-01/2026-09-30",
        "INR",
    )
    assert content["pack_version"] == load_pack(ROOT / "packs", "in").version
    assert (stored.created_by, stored.task_id) == (preparer, task.id)
    assert _preparers(factory) == [preparer]
    with factory() as s:
        event = s.scalars(select(AuditEvent).where(AuditEvent.action == "return.drafted")).one()
    assert (event.actor, event.subject, event.data["version"]) == (preparer, ret.id, ret.version)


def test_a_redraft_while_draft_is_the_same_return_and_adds_the_requester(
    factory: sessionmaker[Session], settings: Settings, form: FakeForm
) -> None:
    preparer, manager = _user(factory, Role.PREPARER), _user(factory, Role.MANAGER, number="990002")
    first = _draft(factory, settings, preparer).result
    same = _draft(factory, settings, manager).result
    assert first and same
    assert (same["data"]["return_id"], same["data"]["version"]) == (
        first["data"]["return_id"],
        first["data"]["version"],
    )
    assert same["data"]["new_version"] is False and len(_rows(factory, ReturnVersion)) == 1
    form.amount = "7300.00"
    changed = _draft(factory, settings, preparer).result
    assert changed and changed["data"]["return_id"] == first["data"]["return_id"]
    assert changed["data"]["version"] != first["data"]["version"]
    assert {v.version for v in _rows(factory, ReturnVersion)} == {
        first["data"]["version"],
        changed["data"]["version"],
    }  # the earlier version is kept: an approval may name it
    (ret,) = _rows(factory, Return)
    assert ret.version == changed["data"]["version"]
    assert _preparers(factory) == [preparer, manager]


@pytest.mark.parametrize("state", [ReturnState.IN_REVIEW, ReturnState.APPROVED, ReturnState.EXPORTED])
def test_a_redraft_after_draft_is_refused_and_changes_nothing(
    factory: sessionmaker[Session], settings: Settings, form: FakeForm, state: ReturnState
) -> None:
    preparer, manager = _user(factory, Role.PREPARER), _user(factory, Role.MANAGER, number="990002")
    _draft(factory, settings, preparer)
    with factory.begin() as s:
        s.execute(update(Return).values(state=state.value))
    before = _rows(factory, Return)[0].version
    form.amount = "1.00"
    task = _draft(factory, settings, manager)
    assert task.outcome == "refused" and task.summary and state.value in task.summary
    (ret,) = _rows(factory, Return)
    assert (ret.state, ret.version) == (state.value, before)
    assert _preparers(factory) == [preparer] and len(_rows(factory, ReturnVersion)) == 1


def test_a_requester_who_may_not_prepare_is_refused(
    factory: sessionmaker[Session], settings: Settings, form: FakeForm
) -> None:
    viewer = _user(factory, Role.VIEWER)
    assert _draft(factory, settings, viewer).outcome == "refused"
    assert _rows(factory, Return) == []


def test_an_unknown_figure_makes_the_draft_unknown(
    factory: sessionmaker[Session], settings: Settings, form: FakeForm
) -> None:
    preparer = _user(factory, Role.PREPARER)
    task = _draft(factory, settings, preparer, period_start="2026-03-01", period_end="2026-03-31")
    assert task.outcome == "unknown" and task.result is not None
    assert task.result["missing"] == [f"rule.{RULE}"]
    (stored,) = _rows(factory, ReturnVersion)
    assert (stored.outcome, stored.missing) == ("unknown", [f"rule.{RULE}"])
    assert json.loads(stored.content)["figures"][0]["rules"] == []


def test_an_unverified_rule_is_refused_in_production(
    tmp_path: Path, factory: sessionmaker[Session], form: FakeForm
) -> None:
    prod = make_settings(tmp_path, LODGR_MODE="production", LODGR_SECRET_KEY="k" * 64, LODGR_DOCUMENT_KEY="")
    agent = AGENTS["returns_prep"]
    ctx = AgentContext(tenant_id="firm-a", task_id="t", settings=prod, data=TenantReader(factory, "firm-a"))
    result = agent.handle(ctx, ReturnDraftRequested.model_validate(PAYLOAD))
    assert result.outcome is Outcome.REFUSED and "content" not in result.data
    assert "verified" in result.summary and form.calls == 1


def test_unsupported_forms_and_jurisdictions_draft_nothing(
    factory: sessionmaker[Session], settings: Settings
) -> None:
    preparer = _user(factory, Role.PREPARER)
    assert _draft(factory, settings, preparer, form="GSTR-1").outcome == "not_implemented"
    assert _draft(factory, settings, preparer, jurisdiction="au", form="BAS").outcome == "refused"
    assert _draft(factory, settings, preparer, client_id="b-client").outcome == "unknown"  # firm B's
    assert _rows(factory, Return) == []


def test_the_preparer_never_comes_from_the_payload(factory: sessionmaker[Session]) -> None:
    with factory.begin() as s, pytest.raises(queue.InvalidPayload):
        queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type="return.draft_requested",
            payload=PAYLOAD | {"prepared_by": ["someone"]},
            actor="api",
        )


class ForeignDraftAgent(Agent):
    """Returns a draft for a client its task does not name."""

    info: ClassVar = AGENTS["returns_prep"].info

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        fig = Figure.computed(FIELD, "Non-GST outward supplies", Decimal("1.00"), (RULE_REF,), (LINE,))
        content = _content((fig,)).as_json() | {"client_id": "b-client"}
        return AgentResult(outcome=Outcome.OK, summary="drafted", data={"content": content})


def test_a_draft_for_another_client_is_rejected(factory: sessionmaker[Session], settings: Settings) -> None:
    preparer = _user(factory, Role.PREPARER)
    with factory.begin() as s:
        task_id = queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type="return.draft_requested",
            payload=PAYLOAD,
            actor=preparer,
            requested_by=preparer,
        ).id
    agents = {**AGENTS, "returns_prep": ForeignDraftAgent()}
    Orchestrator(factory, settings, agents=agents, worker_id="w").run_once()
    with factory() as s:
        task = s.get_one(Task, task_id)
    assert task.status == "queued" and task.error and "invalid draft" in task.error
    assert _rows(factory, Return) == []


@dataclass
class LateAgent(Agent):
    """Returns Prep, and what happens between its work and the storing of its result."""

    meanwhile: Callable[[], None]
    info: ClassVar = AGENTS["returns_prep"].info

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        result = AGENTS["returns_prep"].handle(ctx, payload)
        self.meanwhile()
        return result


@pytest.mark.parametrize("since", ["redrafted", "in_review"])
def test_a_late_draft_does_not_replace_a_newer_one(
    factory: sessionmaker[Session], settings: Settings, form: FakeForm, since: str
) -> None:
    """Its lease ended with the draft in hand, another worker recorded it, and the return went on (ISS-0076). The
    figures stay those of the redraft, and the task of a return sent for review does not turn into a refusal."""
    preparer = _user(factory, Role.PREPARER)
    with factory.begin() as s:
        task_id = queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type="return.draft_requested",
            payload=PAYLOAD,
            actor=preparer,
            requested_by=preparer,
        ).id
    kept: list[object] = []

    def everything() -> object:
        tasks = {t.id: (t.status, t.outcome, t.summary, t.result) for t in _rows(factory, Task)}
        returns = [(r.state, r.version) for r in _rows(factory, Return)]
        versions = {
            json.loads(v.content)["figures"][0]["amount"]: v.version for v in _rows(factory, ReturnVersion)
        }
        return tasks, returns, versions, len(_rows(factory, AuditEvent))

    def meanwhile() -> None:
        assert queue.requeue_stale(factory, lease=LEASE, now=utcnow() + 2 * LEASE) == 1
        with factory.begin() as s:
            s.execute(update(Task).values(run_after=Task.created_at))
        assert Orchestrator(factory, settings, worker_id="w2").run_once() == task_id
        if since == "redrafted":
            form.amount = "7300.00"
            assert _draft(factory, settings, preparer).outcome == "ok"
        else:
            with factory.begin() as s:
                s.execute(update(Return).values(state=since))
        kept.append(everything())

    agents = {**AGENTS, "returns_prep": LateAgent(meanwhile)}
    assert Orchestrator(factory, settings, agents=agents, worker_id="w1").run_once() == task_id
    assert [everything()] == kept
    (ret,) = _rows(factory, Return)
    current = next(v for v in _rows(factory, ReturnVersion) if v.version == ret.version)
    amount = "7300.00" if since == "redrafted" else "7250.00"
    assert json.loads(current.content)["figures"][0]["amount"] == amount


def test_versions_are_immutable(factory: sessionmaker[Session], settings: Settings, form: FakeForm) -> None:
    _draft(factory, settings, _user(factory, Role.PREPARER))
    with pytest.raises(DatabaseError, match="append-only"), factory.begin() as s:
        s.execute(update(ReturnVersion).values(content="{}"))
    with pytest.raises(DatabaseError, match="append-only"), factory.begin() as s:
        s.execute(ReturnVersion.__table__.delete())


# -- routes: token only, firm-scoped --------------------------------------------------------------


def _token(factory: sessionmaker[Session], user_id: str) -> dict[str, str]:
    with factory.begin() as s:
        issued = identity.issue_token(s, s.get_one(User, user_id), label=None, actor="test")
    return {"Authorization": f"Bearer {issued.token}"}


def test_return_routes_need_a_token_and_hide_other_firms(
    api: TestClient, factory: sessionmaker[Session], settings: Settings, form: FakeForm
) -> None:
    for path in ("/api/returns", "/api/returns/x"):
        assert api.get(path).status_code == 401
        assert api.get(path, headers={"X-Lodgr-Tenant": "firm-a"}).status_code == 401
    preparer = _user(factory, Role.PREPARER)
    auth = _token(factory, preparer)
    queued = api.post(
        "/api/tasks", headers=auth, json={"task_type": "return.draft_requested", "payload": PAYLOAD}
    )
    assert queued.status_code == 202
    Orchestrator(factory, settings, worker_id="w").run_once()
    (listed,) = api.get("/api/returns", headers=auth).json()
    assert set(listed) == {
        "return_id",
        "client_id",
        "form",
        "period",
        "state",
        "version",
        "withdrawn_documents",  # ISS-0062
        "sources_recorded",
        "older_computation",  # ISS-0081
    }
    assert api.get("/api/returns?client_id=a-client", headers=auth).json() == [listed]
    body = api.get(f"/api/returns/{listed['return_id']}", headers=auth).json()
    assert body["prepared_by"] == [preparer]  # from the token
    assert body["version"] == version_of(body["content"]) == listed["version"]
    assert (body["dry_runs"], body["approvals"], body["exports"]) == ([], [], [])
    assert (body["jurisdiction"], body["period"], body["outcome"], body["missing"]) == (
        "in",
        "2026-09-01/2026-09-30",
        "ok",
        [],
    )

    other = _token(factory, _user(factory, Role.PARTNER, tenant="firm-b", number="990009"))
    assert api.get(f"/api/returns/{listed['return_id']}", headers=other).status_code == 404
    spoof = {**other, "X-Lodgr-Tenant": "firm-a"}
    assert api.get("/api/returns", headers=spoof).json() == []
    assert api.get("/api/returns?client_id=a-client", headers=other).status_code == 404

    client_user = _token(factory, _user(factory, Role.CLIENT))
    assert api.get("/api/returns", headers=client_user).status_code == 403
    assert api.get(f"/api/returns/{listed['return_id']}", headers=client_user).status_code == 403
    viewer = _token(factory, _user(factory, Role.VIEWER))
    assert api.get(f"/api/returns/{listed['return_id']}", headers=viewer).status_code == 200
