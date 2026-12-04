"""The return workflow (ISS-0027): edits under the red-flag guardrail, the export builder, dry runs
bound to (return, version), the request-review gate, stale versions, roles and tenancy, audit, and
the redraft refusal over hand-set figures."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session, sessionmaker

from app import identity, queue
from app.config import Settings
from app.identity import MembershipBody, Role
from app.models import AuditEvent, Return, ReturnDryRun, ReturnVersion, Task, User
from app.orchestrator import Orchestrator
from app.returns import drafting
from app.returns.content import (
    ConnectorLine,
    DocumentLine,
    Figure,
    FigureStatus,
    Flag,
    FlagCode,
    PreparerEntry,
    ReturnContent,
    RuleRef,
    canonical_json,
    version_of,
)
from app.returns.export import CSV_HEADER, build_export
from app.returns.workflow import REVERSAL, dry_run_report

RULE = "in.gst.gstr3b.table_3_1_e"
KNOWN, OTHER = "3.1(e).taxable_value", "3.1(e).cess"
PAYLOAD: dict[str, Any] = {
    "client_id": "a-client",
    "jurisdiction": "in",
    "form": "GSTR-3B",
    "period_start": "2026-09-01",
    "period_end": "2026-09-30",
}
RULE_REF = RuleRef(id=RULE, effective_from=date(2026, 4, 1))
LINE = DocumentLine(document_id="doc-1", locator="line:9")
ENTRY = PreparerEntry(user_id="u1", note="from the client's letter")


# -- the guardrail on a hand-set figure -----------------------------------------------------------


def _computed(amount: str = "7250.00", flags: tuple[Flag, ...] = ()) -> Figure:
    return Figure.computed(
        KNOWN, "Non-GST outward supplies", Decimal(amount), (RULE_REF,), (LINE,), flags=flags
    )


def test_a_changed_computed_figure_is_edited_flagged_and_keeps_its_computation() -> None:
    fig = _computed().set_by_hand("7000.00", ENTRY)
    assert (fig.status, fig.amount, fig.computed_amount, fig.exact_amount) == (
        FigureStatus.EDITED,
        "7000.00",
        "7250.00",
        "7250.00",
    )
    assert fig.lineage == (LINE, ENTRY) and fig.rules == (RULE_REF,)
    assert [(f.code, f.lineage) for f in fig.flags] == [(FlagCode.DIFFERS_FROM_COMPUTATION, (ENTRY,))]
    again = fig.set_by_hand("6900.00", PreparerEntry(user_id="u2", note="second look"))
    assert again.lineage == (LINE, PreparerEntry(user_id="u2", note="second look"))
    assert [f.code for f in again.flags] == [FlagCode.DIFFERS_FROM_COMPUTATION]


def test_setting_the_computed_amount_back_makes_it_computed_again() -> None:
    edited = _computed().set_by_hand("7000.00", ENTRY)
    assert edited.set_by_hand("7250.00", ENTRY) == _computed()
    assert _computed("0.00").set_by_hand("-0.00", ENTRY) == _computed("0.00")


def test_a_figure_with_no_computation_becomes_preparer_entered_and_untraced() -> None:
    unknown = Figure.unknown(OTHER, "Cess", (RULE_REF,))
    fig = unknown.set_by_hand("12.00", ENTRY)
    assert (fig.status, fig.amount, fig.computed_amount, fig.exact_amount) == (
        FigureStatus.PREPARER_ENTERED,
        "12.00",
        None,
        None,
    )
    assert fig.lineage == (ENTRY,) and fig.rules == (RULE_REF,)
    assert [f.code for f in fig.flags] == [FlagCode.UNTRACED]
    assert fig.set_by_hand("13.00", ENTRY).status is FigureStatus.PREPARER_ENTERED


def test_flags_the_computation_raised_are_kept() -> None:
    coding = Flag(
        code=FlagCode.GST_CODING_MISMATCH,
        message="TaxType overrides the account",
        lineage=(ConnectorLine(connector="xero", locator="/BankTransactions/1"),),
    )
    edited = _computed(flags=(coding,)).set_by_hand("1.00", ENTRY)
    assert [f.code for f in edited.flags] == [FlagCode.GST_CODING_MISMATCH, FlagCode.DIFFERS_FROM_COMPUTATION]
    assert edited.set_by_hand("7250.00", ENTRY).flags == (coding,)


# -- the export builder ---------------------------------------------------------------------------


def _version(figures: tuple[Figure, ...], return_id: str = "r1") -> ReturnVersion:
    content = ReturnContent(
        form="GSTR-3B",
        jurisdiction="in",
        client_id="a-client",
        registration_id="29ZZZFN4321K1ZH",
        period="2026-09-01/2026-09-30",
        currency="INR",
        pack_version="0" * 64,
        figures=figures,
        not_prepared=("6.1",),
    ).as_json()
    return ReturnVersion(
        return_id=return_id,
        tenant_id="firm-a",
        version=version_of(content),
        content=canonical_json(content),
        outcome="ok",
        missing=[],
        created_by="u1",
    )


def test_the_export_is_deterministic_canonical_and_never_a_submission() -> None:
    row = _version((_computed().set_by_hand("7000.00", ENTRY), Figure.unknown(OTHER, "Cess", (RULE_REF,))))
    first, second = build_export("r1", row), build_export("r1", row)
    assert first.json_bytes() == second.json_bytes() and first.csv_bytes() == second.csv_bytes()
    doc = json.loads(first.json_bytes())
    assert first.json_bytes() == json.dumps(
        doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    assert first.sha256 == hashlib.sha256(first.json_bytes()).hexdigest()
    assert (doc["lodgr_export"], doc["return_id"], doc["version"]) == ("return/1", "r1", row.version)
    assert doc["submitted_to_portal"] is False and doc["notice"].strip()
    assert doc["figures"] == [
        {
            "field": KNOWN,
            "label": "Non-GST outward supplies",
            "amount": "7000.00",
            "status": "edited",
            "flags": ["differs_from_computation"],
        },
        {"field": OTHER, "label": "Cess", "amount": None, "status": "unknown", "flags": []},
    ]
    assert doc["not_prepared"] == ["6.1"]
    rows = list(csv.reader(io.StringIO(first.csv_bytes().decode("utf-8"))))
    assert rows == [
        list(CSV_HEADER),
        [KNOWN, "Non-GST outward supplies", "7000.00", "edited", "differs_from_computation"],
        [OTHER, "Cess", "", "unknown", ""],
    ]
    with pytest.raises(ValueError, match="another return"):
        build_export("r2", row)


def test_the_report_compares_with_the_last_export() -> None:
    v1 = build_export("r1", _version((_computed(),)))
    first = dry_run_report(v1, None)
    assert first["before"] == {"exported_version": None, "figures": None}
    assert first["after"] == {"version": v1.document["version"], "figures": {KNOWN: "7250.00"}}
    assert first["changes"] == [{"field": KNOWN, "before": None, "after": "7250.00"}]
    assert first["reversal"] == REVERSAL and "cannot recall" in REVERSAL
    v2 = build_export("r1", _version((_computed().set_by_hand("7000.00", ENTRY),)))
    later = dry_run_report(v2, v1)
    assert later["before"] == {"exported_version": v1.document["version"], "figures": {KNOWN: "7250.00"}}
    assert later["changes"] == [{"field": KNOWN, "before": "7250.00", "after": "7000.00"}]
    assert dry_run_report(v1, v1)["changes"] == []


# -- the workflow through the API -----------------------------------------------------------------


class TwoFigureForm:
    """3.1(e) taxable value (computed) and cess (unknown unless ``cess`` is set)."""

    def __init__(self) -> None:
        self.cess: str | None = None

    def __call__(self, request: drafting.DraftRequest) -> drafting.FormDraft:
        ref = request.rule(RULE).ref
        assert ref is not None
        taxable = Figure.computed(KNOWN, "Non-GST outward supplies", Decimal("7250.00"), (ref,), (LINE,))
        if self.cess is None:
            return drafting.FormDraft(
                (taxable, Figure.unknown(OTHER, "Cess", (ref,))), ("6.1",), ("document.sales_register",)
            )
        cess = Figure.computed(OTHER, "Cess", Decimal(self.cess), (ref,), (LINE,))
        return drafting.FormDraft((taxable, cess), ("6.1",))


@pytest.fixture
def form(monkeypatch: pytest.MonkeyPatch) -> Iterator[TwoFigureForm]:
    fake = TwoFigureForm()
    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), fake)
    yield fake


def _user(
    factory: sessionmaker[Session], role: Role, tenant: str = "firm-a", number: str | None = None
) -> str:
    with factory.begin() as s:
        return identity.create_user(
            s,
            tenant_id=tenant,
            name=f"{role} (synthetic)",
            role=role,
            membership_body=MembershipBody.ICAI if number else None,
            membership_number=number,
            client_id=None,
            actor="test",
        ).id


def _auth(factory: sessionmaker[Session], user_id: str) -> dict[str, str]:
    with factory.begin() as s:
        issued = identity.issue_token(s, s.get_one(User, user_id), label=None, actor="test")
    return {"Authorization": f"Bearer {issued.token}"}


def _draft(factory: sessionmaker[Session], settings: Settings, requester: str) -> dict[str, Any]:
    with factory.begin() as s:
        task_id = queue.enqueue(
            s,
            tenant_id="firm-a",
            task_type="return.draft_requested",
            payload=PAYLOAD,
            actor=requester,
            requested_by=requester,
        ).id
    assert Orchestrator(factory, settings, worker_id="w").run_once() == task_id
    with factory() as s:
        row = s.get_one(Task, task_id)
        return {"outcome": row.outcome, "summary": row.summary, "result": row.result}


class Flow:
    def __init__(self, api: TestClient, factory: sessionmaker[Session], settings: Settings) -> None:
        self.api, self.factory, self.settings = api, factory, settings
        self.preparer = _user(factory, Role.PREPARER)
        self.auth = _auth(factory, self.preparer)
        result = _draft(factory, settings, self.preparer)["result"]
        self.return_id: str = result["data"]["return_id"]

    def get(self, auth: dict[str, str] | None = None) -> dict[str, Any]:
        r = self.api.get(f"/api/returns/{self.return_id}", headers=auth or self.auth)
        assert r.status_code == 200, r.text
        body: dict[str, Any] = r.json()
        return body

    def edit(self, version: str, figures: list[dict[str, Any]], auth: dict[str, str] | None = None) -> Any:
        body = {"version": version, "figures": figures}
        return self.api.patch(f"/api/returns/{self.return_id}", headers=auth or self.auth, json=body)

    def post(self, action: str, body: dict[str, Any], auth: dict[str, str] | None = None) -> Any:
        return self.api.post(f"/api/returns/{self.return_id}/{action}", headers=auth or self.auth, json=body)

    def dry_run(self, version: str) -> dict[str, Any]:
        r = self.post("dry-run", {"version": version})
        assert r.status_code == 201, r.text
        body: dict[str, Any] = r.json()
        return body


@pytest.fixture
def flow(api: TestClient, factory: sessionmaker[Session], settings: Settings, form: TwoFigureForm) -> Flow:
    return Flow(api, factory, settings)


def _audit(factory: sessionmaker[Session], action: str) -> list[AuditEvent]:
    with factory() as s:
        return list(s.scalars(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.seq)))


def test_an_edit_is_a_new_version_by_the_editor(flow: Flow, factory: sessionmaker[Session]) -> None:
    v1 = flow.get()["version"]
    manager = _user(factory, Role.MANAGER, number="990002")
    entered = [
        {"field": OTHER, "amount": "12.00", "note": "client's letter"},
        {"field": KNOWN, "amount": "7000.00", "note": "credit note"},
    ]
    r = flow.edit(v1, entered, _auth(factory, manager))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] != v1 and body["version"] == version_of(body["content"])
    assert body["prepared_by"] == [flow.preparer, manager] and body["state"] == "draft"
    assert (body["outcome"], body["missing"]) == ("ok", [])  # no figure is unknown any more
    figs = {f["field"]: f for f in body["content"]["figures"]}
    assert (figs[KNOWN]["status"], figs[OTHER]["status"]) == ("edited", "preparer_entered")
    with factory() as s:
        row = s.scalars(select(ReturnVersion).where(ReturnVersion.version == body["version"])).one()
        assert (row.created_by, row.task_id) == (manager, None)
        assert len(list(s.scalars(select(ReturnVersion)))) == 2  # v1 is kept
    (event,) = _audit(factory, "return.edited")
    assert (event.actor, event.subject) == (manager, flow.return_id)
    assert event.data == {
        "from_version": v1,
        "version": body["version"],
        "fields": sorted([KNOWN, OTHER]),
        "new_version": True,
    }
    assert "letter" not in json.dumps(event.data)  # notes never reach the audit log


def test_a_partial_entry_leaves_the_return_unknown(flow: Flow) -> None:
    v1 = flow.get()["version"]
    body = flow.edit(v1, [{"field": KNOWN, "amount": "7000.00", "note": "x"}]).json()
    assert (body["outcome"], body["missing"]) == ("unknown", ["document.sales_register"])


@pytest.mark.parametrize(
    "figures",
    [
        [{"field": "6.1.integrated_tax", "amount": "1.00", "note": "x"}],
        [{"field": KNOWN, "amount": "1.00", "note": "x"}, {"field": KNOWN, "amount": "2.00", "note": "x"}],
        [{"field": KNOWN, "amount": "7250.5", "note": "x"}],
        [{"field": KNOWN, "amount": "7250.001", "note": "x"}],
        [{"field": KNOWN, "amount": 7250.0, "note": "x"}],
        [{"field": KNOWN, "amount": "1e3", "note": "x"}],
        [{"field": KNOWN, "amount": "1.00", "note": "   "}],
        [{"field": KNOWN, "amount": "1.00"}],
        [{"field": KNOWN, "amount": "1.00", "note": "x", "status": "computed"}],
        [],
    ],
)
def test_invalid_edits_are_422_and_change_nothing(
    flow: Flow, factory: sessionmaker[Session], figures: list[dict[str, Any]]
) -> None:
    before = flow.get()
    assert flow.edit(before["version"], figures).status_code == 422
    after = flow.get()
    assert (after["version"], after["prepared_by"]) == (before["version"], before["prepared_by"])
    assert _audit(factory, "return.edited") == []


def test_every_step_refuses_a_stale_version(flow: Flow) -> None:
    v1 = flow.get()["version"]
    v2 = flow.edit(v1, [{"field": OTHER, "amount": "12.00", "note": "x"}]).json()["version"]
    run2 = flow.dry_run(v2)
    fig = [{"field": KNOWN, "amount": "1.00", "note": "x"}]
    assert flow.edit(v1, fig).status_code == 409
    assert flow.post("dry-run", {"version": v1}).status_code == 409
    assert flow.post("request-review", {"version": v1, "dry_run_id": run2["dry_run_id"]}).status_code == 409
    assert flow.get()["version"] == v2


def test_a_dry_run_changes_nothing_and_is_bound_to_its_version(
    flow: Flow, factory: sessionmaker[Session]
) -> None:
    before = flow.get()
    run = flow.dry_run(before["version"])
    after = flow.get()
    assert (after["state"], after["version"], after["approvals"], after["exports"]) == (
        "draft",
        before["version"],
        [],
        [],
    )
    assert after["dry_runs"] == [
        {"dry_run_id": run["dry_run_id"], "version": before["version"], "export_sha256": run["export_sha256"]}
    ]
    with factory() as s:
        version = s.scalars(select(ReturnVersion).where(ReturnVersion.version == before["version"])).one()
        rebuilt = build_export(flow.return_id, version)
    assert run["export"] == rebuilt.document and run["export_sha256"] == rebuilt.sha256
    assert run["report"]["reversal"] == REVERSAL
    (event,) = _audit(factory, "return.dry_run")
    assert event.data == {
        "version": before["version"],
        "dry_run_id": run["dry_run_id"],
        "export_sha256": run["export_sha256"],
    }
    with pytest.raises(DatabaseError, match="append-only"), factory.begin() as s:
        s.execute(update(ReturnDryRun).values(version="0" * 64))


def test_review_needs_a_dry_run_of_exactly_this_version_and_no_unknown_figure(
    flow: Flow, factory: sessionmaker[Session], settings: Settings, form: TwoFigureForm
) -> None:
    v1 = flow.get()["version"]
    run1 = flow.dry_run(v1)
    assert flow.post("request-review", {"version": v1}).status_code == 422
    assert flow.post("request-review", {"version": v1, "dry_run_id": "nope"}).status_code == 409
    unknown = flow.post("request-review", {"version": v1, "dry_run_id": run1["dry_run_id"]})
    assert unknown.status_code == 409 and OTHER in unknown.json()["detail"]
    v2 = flow.edit(v1, [{"field": OTHER, "amount": "12.00", "note": "x"}]).json()["version"]
    assert flow.post("request-review", {"version": v2, "dry_run_id": run1["dry_run_id"]}).status_code == 409
    # Another return's dry run of a version with the same content does not count either.
    with factory.begin() as s:
        other = Return(
            tenant_id="firm-a",
            client_id="a-client",
            jurisdiction="in",
            form="GSTR-3B",
            period_start=date(2026, 8, 1),
            period_end=date(2026, 8, 31),
            state="draft",
            version=v2,
        )
        s.add(other)
        s.flush()
        s.add(
            ReturnDryRun(
                return_id=other.id,
                tenant_id="firm-a",
                version=v2,
                export_sha256="0" * 64,
                report={},
                created_by=flow.preparer,
            )
        )
        s.flush()
        foreign = s.scalars(select(ReturnDryRun).where(ReturnDryRun.return_id == other.id)).one().id
    assert flow.post("request-review", {"version": v2, "dry_run_id": foreign}).status_code == 409
    assert flow.get()["state"] == "draft"

    run2 = flow.dry_run(v2)
    r = flow.post("request-review", {"version": v2, "dry_run_id": run2["dry_run_id"]})
    assert r.status_code == 200 and r.json()["state"] == "in_review"
    (event,) = _audit(factory, "return.review_requested")
    assert (event.actor, event.data) == (flow.preparer, {"version": v2, "dry_run_id": run2["dry_run_id"]})

    # In review the return is immutable: edits, a second request and redrafts are refused.
    assert flow.edit(v2, [{"field": KNOWN, "amount": "1.00", "note": "late"}]).status_code == 409
    assert flow.post("request-review", {"version": v2, "dry_run_id": run2["dry_run_id"]}).status_code == 409
    manager = _user(factory, Role.MANAGER, number="990002")
    redraft = _draft(factory, settings, manager)
    assert redraft["outcome"] == "refused" and "in_review" in redraft["summary"]
    after = flow.get()
    assert (after["state"], after["version"], after["prepared_by"]) == ("in_review", v2, [flow.preparer])
    assert flow.dry_run(v2)["version"] == v2  # a dry run still changes nothing


def test_a_redraft_never_discards_hand_set_figures(
    flow: Flow, factory: sessionmaker[Session], settings: Settings, form: TwoFigureForm
) -> None:
    v1 = flow.get()["version"]
    v2 = flow.edit(v1, [{"field": KNOWN, "amount": "7000.00", "note": "credit note"}]).json()["version"]
    form.cess = "0.00"
    refused = _draft(factory, settings, flow.preparer)
    assert refused["outcome"] == "refused" and KNOWN in refused["summary"]
    assert "credit note" not in refused["summary"]
    assert flow.get()["version"] == v2
    v3 = flow.edit(v2, [{"field": KNOWN, "amount": "7250.00", "note": "back to the computation"}]).json()
    assert v3["version"] == v1  # the same content is the same version
    assert _draft(factory, settings, flow.preparer)["outcome"] == "ok"
    assert {f["field"]: f["status"] for f in flow.get()["content"]["figures"]} == {
        KNOWN: "computed",
        OTHER: "computed",
    }


@pytest.mark.parametrize("role", [Role.VIEWER, Role.CLIENT])
def test_readers_get_403_on_every_step(flow: Flow, factory: sessionmaker[Session], role: Role) -> None:
    v1 = flow.get()["version"]
    run = flow.dry_run(v1)
    reader = _auth(factory, _user(factory, role))
    fig = [{"field": KNOWN, "amount": "1.00", "note": "x"}]
    assert flow.edit(v1, fig, reader).status_code == 403
    assert flow.post("dry-run", {"version": v1}, reader).status_code == 403
    assert (
        flow.post("request-review", {"version": v1, "dry_run_id": run["dry_run_id"]}, reader).status_code
        == 403
    )
    assert len(flow.get()["dry_runs"]) == 1


def test_another_firm_gets_404_on_every_step(flow: Flow, factory: sessionmaker[Session]) -> None:
    v1 = flow.get()["version"]
    run = flow.dry_run(v1)
    other = {
        **_auth(factory, _user(factory, Role.PARTNER, tenant="firm-b", number="990009")),
        "X-Lodgr-Tenant": "firm-a",
    }
    fig = [{"field": KNOWN, "amount": "1.00", "note": "x"}]
    assert flow.edit(v1, fig, other).status_code == 404
    assert flow.post("dry-run", {"version": v1}, other).status_code == 404
    assert (
        flow.post("request-review", {"version": v1, "dry_run_id": run["dry_run_id"]}, other).status_code
        == 404
    )
    after = flow.get()
    assert (after["version"], after["state"], len(after["dry_runs"])) == (v1, "draft", 1)


def test_workflow_routes_need_a_token(flow: Flow) -> None:
    v1 = flow.get()["version"]
    header_only = {"X-Lodgr-Tenant": "firm-a"}
    assert flow.edit(v1, [{"field": KNOWN, "amount": "1.00", "note": "x"}], header_only).status_code == 401
    assert flow.post("dry-run", {"version": v1}, header_only).status_code == 401
    assert flow.post("request-review", {"version": v1, "dry_run_id": "x"}, header_only).status_code == 401
