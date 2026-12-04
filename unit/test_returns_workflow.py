"""The return workflow (ISS-0027): edits under the red-flag guardrail, the export builder, dry runs
bound to (return, version), the request-review gate, stale versions, roles and tenancy, audit, and
the redraft refusal over hand-set figures. Approval and reopen (ISS-0028): every four-eyes refusal
path, flag acknowledgement, the approval snapshot, invalidation on reopen and append-only records."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session, sessionmaker

from app import identity, queue
from app.config import Settings
from app.identity import MembershipBody, Role
from app.models import (
    AuditEvent,
    Return,
    ReturnApproval,
    ReturnApprovalInvalidation,
    ReturnDryRun,
    ReturnReopening,
    ReturnVersion,
    Task,
    User,
    UserMembership,
)
from app.orchestrator import Orchestrator
from app.returns import drafting, service, workflow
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


# -- approve and reopen (ISS-0028) ----------------------------------------------------------------


def _in_review(flow: Flow) -> str:
    """The preparer enters the unknown cess (flagged untraced), dry-runs and requests review."""
    v1 = flow.get()["version"]
    version: str = flow.edit(v1, [{"field": OTHER, "amount": "12.00", "note": "x"}]).json()["version"]
    run = flow.dry_run(version)
    r = flow.post("request-review", {"version": version, "dry_run_id": run["dry_run_id"]})
    assert r.status_code == 200, r.text
    return version


def _approve(flow: Flow, auth: dict[str, str], version: str, ack: list[str] | None = None) -> Any:
    return flow.post(
        "approve", {"version": version, "acknowledged_flags": [OTHER] if ack is None else ack}, auth
    )


def _raw_user(
    factory: sessionmaker[Session], role: Role, body: str | None, number: str | None, tenant: str = "firm-a"
) -> str:
    """A user stored exactly as given (no API normalisation), with a membership history row."""
    with factory.begin() as s:
        return identity.create_user(
            s,
            tenant_id=tenant,
            name=f"{role} (synthetic)",
            role=role,
            membership_body=MembershipBody(body) if body else None,
            membership_number=number,
            client_id=None,
            actor="test",
        ).id


def _assert_nothing_approved(flow: Flow, factory: sessionmaker[Session]) -> None:
    after = flow.get()
    assert (after["state"], after["approvals"]) == ("in_review", [])
    assert _audit(factory, "return.approved") == []


def test_a_manager_who_prepared_nothing_approves_and_the_record_is_a_snapshot(
    flow: Flow, factory: sessionmaker[Session]
) -> None:
    version = _in_review(flow)
    manager = _user(factory, Role.MANAGER, number="990002")
    at = datetime(2026, 12, 4, 9, 30, tzinfo=UTC).replace(tzinfo=None)
    with factory.begin() as s:
        row = workflow.approve(s, s.get_one(User, manager), flow.return_id, version, [OTHER], now=at)
        approval_id = row.id
    expected = {
        "approval_id": approval_id,
        "return_id": flow.return_id,
        "version": version,
        "approved_by": {
            "user_id": manager,
            "name": "manager (synthetic)",
            "role": "manager",
            "membership_body": "ICAI",
            "membership_number": "990002",
        },
        "approved_at": "2026-12-04T09:30:00+00:00",
        "acknowledged_flags": [OTHER],
        "status": "valid",
    }
    assert flow.get()["approvals"] == [expected] and flow.get()["state"] == "approved"
    # A later rename, demotion or membership change never alters what was signed.
    with factory.begin() as s:
        signer = s.get_one(User, manager)
        signer.name = "renamed"
        identity.change_role(
            s,
            signer,
            role=Role.PREPARER,
            membership_body=MembershipBody.CPA,
            membership_number="1",
            actor="t",
        )
    assert flow.get()["approvals"] == [expected]
    (event,) = _audit(factory, "return.approved")
    assert (event.actor, event.subject) == (manager, flow.return_id)
    assert event.data == {
        "approval_id": approval_id,
        "version": version,
        "acknowledged_flags": [OTHER],
        "role": "manager",
        "membership_body": "ICAI",
        "membership_number": "990002",
    }


def test_the_approve_route_answers_201_with_the_record(flow: Flow, factory: sessionmaker[Session]) -> None:
    version = _in_review(flow)
    partner = _user(factory, Role.PARTNER, number="990001")
    r = _approve(flow, _auth(factory, partner), version)
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["version"], body["status"], body["approved_by"]["role"]) == (version, "valid", "partner")
    assert body["approved_at"].endswith("Z") or body["approved_at"].endswith("+00:00")
    assert flow.get()["approvals"] == [body]


@pytest.mark.parametrize("role", [Role.PREPARER, Role.ARTICLE, Role.CLIENT, Role.VIEWER])
def test_only_partners_and_managers_approve(flow: Flow, factory: sessionmaker[Session], role: Role) -> None:
    version = _in_review(flow)
    other = _auth(factory, _user(factory, role))
    assert _approve(flow, other, version).status_code == 403
    _assert_nothing_approved(flow, factory)


def test_the_preparer_never_approves_with_any_token_or_role(
    flow: Flow, factory: sessionmaker[Session]
) -> None:
    version = _in_review(flow)
    with factory.begin() as s:  # promoted after preparing, with a membership of their own
        identity.change_role(
            s,
            s.get_one(User, flow.preparer),
            role=Role.PARTNER,
            membership_body=MembershipBody.ICAI,
            membership_number="990010",
            actor="test",
        )
    for auth in (flow.auth, _auth(factory, flow.preparer)):  # the first token and a second one
        assert _approve(flow, auth, version).status_code == 403
    _assert_nothing_approved(flow, factory)


def test_a_manager_who_edited_never_approves(flow: Flow, factory: sessionmaker[Session]) -> None:
    v1 = flow.get()["version"]
    manager = _user(factory, Role.MANAGER, number="990002")
    v2 = flow.edit(v1, [{"field": OTHER, "amount": "12.00", "note": "x"}], _auth(factory, manager)).json()
    run = flow.dry_run(v2["version"])
    flow.post("request-review", {"version": v2["version"], "dry_run_id": run["dry_run_id"]})
    assert _approve(flow, _auth(factory, manager), v2["version"]).status_code == 403
    _assert_nothing_approved(flow, factory)


@pytest.mark.parametrize(
    ("preparer_number", "approver_number"),
    [("990002", "990 002"), ("ab-990 002", "AB990002"), (" x1 ", "X1")],
)
def test_a_second_account_with_the_preparers_membership_is_refused(
    flow: Flow, factory: sessionmaker[Session], preparer_number: str, approver_number: str
) -> None:
    """Stored without the API's normalisation (case, spaces, punctuation differ), so the unique
    constraint lets both exist; the four-eyes comparison still treats them as one membership."""
    manager = _raw_user(factory, Role.MANAGER, "ICAI", preparer_number)
    v1 = flow.get()["version"]
    version = flow.edit(
        v1, [{"field": OTHER, "amount": "12.00", "note": "x"}], _auth(factory, manager)
    ).json()["version"]
    run = flow.dry_run(version)
    flow.post("request-review", {"version": version, "dry_run_id": run["dry_run_id"]})
    twin = _raw_user(factory, Role.PARTNER, "ICAI", approver_number)
    assert _approve(flow, _auth(factory, twin), version).status_code == 403
    _assert_nothing_approved(flow, factory)
    # The same number under another professional body is another membership.
    other_body = _raw_user(factory, Role.MANAGER, "CPA", approver_number)
    assert _approve(flow, _auth(factory, other_body), version).status_code == 201


def test_moving_the_preparers_membership_to_a_new_account_does_not_help(
    flow: Flow, factory: sessionmaker[Session]
) -> None:
    """The manager who edited gives up their ICAI number; a new account takes it and tries to
    approve: the history of memberships still links the two."""
    manager = _user(factory, Role.MANAGER, number="990002")
    v1 = flow.get()["version"]
    version = flow.edit(
        v1, [{"field": OTHER, "amount": "12.00", "note": "x"}], _auth(factory, manager)
    ).json()["version"]
    run = flow.dry_run(version)
    flow.post("request-review", {"version": version, "dry_run_id": run["dry_run_id"]})
    with factory.begin() as s:
        identity.change_role(
            s,
            s.get_one(User, manager),
            role=Role.MANAGER,
            membership_body=MembershipBody.ICAI,
            membership_number="990099",
            actor="test",
        )
    twin = _user(factory, Role.MANAGER, number="990002")
    assert _approve(flow, _auth(factory, twin), version).status_code == 403
    # ... and the other way round: an approver who once held a preparer's current number.
    with factory.begin() as s:
        identity.change_role(
            s,
            s.get_one(User, twin),
            role=Role.MANAGER,
            membership_body=MembershipBody.ICAI,
            membership_number="990098",
            actor="test",
        )
    assert _approve(flow, _auth(factory, twin), version).status_code == 403
    _assert_nothing_approved(flow, factory)


def test_the_role_that_counts_is_the_one_in_the_database_now(
    flow: Flow, factory: sessionmaker[Session]
) -> None:
    """A manager demoted after their token was checked (the request's User object still says
    manager) cannot approve: the approver is read again inside the approval transaction."""
    version = _in_review(flow)
    manager = _user(factory, Role.MANAGER, number="990002")
    with factory.begin() as s:
        stale = s.get_one(User, manager)
    with factory.begin() as s:
        identity.change_role(
            s,
            s.get_one(User, manager),
            role=Role.PREPARER,
            membership_body=None,
            membership_number=None,
            actor="t",
        )
    assert stale.role == "manager"
    with pytest.raises(workflow.Forbidden, match="preparer"), factory.begin() as s:
        workflow.approve(s, stale, flow.return_id, version, [OTHER])
    _assert_nothing_approved(flow, factory)


def test_an_approver_needs_a_membership_on_record(flow: Flow, factory: sessionmaker[Session]) -> None:
    version = _in_review(flow)
    with factory.begin() as s:  # seeded outside app.identity, so no membership was enforced
        s.add(User(id="bare-partner", tenant_id="firm-a", name="bare", role="partner"))
    assert _approve(flow, _auth(factory, "bare-partner"), version).status_code == 403
    _assert_nothing_approved(flow, factory)


def test_approval_needs_review_the_current_version_and_every_flag(
    flow: Flow, factory: sessionmaker[Session]
) -> None:
    manager = _auth(factory, _user(factory, Role.MANAGER, number="990002"))
    v1 = flow.get()["version"]
    assert _approve(flow, manager, v1).status_code == 409  # a draft
    version = _in_review(flow)
    assert _approve(flow, manager, v1).status_code == 409  # stale version
    for ack in ([], [KNOWN], [OTHER, KNOWN], [OTHER, OTHER]):  # missing, wrong, extra, repeated
        assert _approve(flow, manager, version, ack).status_code == 409
    assert flow.post("approve", {"version": version}, manager).status_code == 422  # must be explicit
    _assert_nothing_approved(flow, factory)
    assert _approve(flow, manager, version).status_code == 201
    other = _auth(factory, _user(factory, Role.PARTNER, number="990001"))
    assert _approve(flow, other, version).status_code == 409  # already approved
    assert len(flow.get()["approvals"]) == 1


def test_a_return_without_flags_is_approved_with_an_empty_list(
    api: TestClient, factory: sessionmaker[Session], settings: Settings, form: TwoFigureForm
) -> None:
    form.cess = "0.00"
    flow = Flow(api, factory, settings)
    version = flow.get()["version"]
    run = flow.dry_run(version)
    flow.post("request-review", {"version": version, "dry_run_id": run["dry_run_id"]})
    manager = _auth(factory, _user(factory, Role.MANAGER, number="990002"))
    assert _approve(flow, manager, version, [OTHER]).status_code == 409
    r = _approve(flow, manager, version, [])
    assert r.status_code == 201 and r.json()["acknowledged_flags"] == []


def test_another_firm_gets_404_approving_or_reopening(flow: Flow, factory: sessionmaker[Session]) -> None:
    version = _in_review(flow)
    other = {
        **_auth(factory, _user(factory, Role.PARTNER, tenant="firm-b", number="990009")),
        "X-Lodgr-Tenant": "firm-a",
    }
    assert _approve(flow, other, version).status_code == 404
    assert flow.post("reopen", {"reason": "x"}, other).status_code == 404
    viewer_b = _auth(factory, _user(factory, Role.VIEWER, tenant="firm-b"))
    assert _approve(flow, viewer_b, version).status_code == 404  # existence first, then role
    _assert_nothing_approved(flow, factory)


def test_approve_and_reopen_need_a_token(flow: Flow) -> None:
    version = _in_review(flow)
    header_only = {"X-Lodgr-Tenant": "firm-a"}
    assert _approve(flow, header_only, version).status_code == 401
    assert flow.post("reopen", {"reason": "x"}, header_only).status_code == 401


def test_reopen_invalidates_every_approval_and_a_fresh_one_is_needed(
    flow: Flow, factory: sessionmaker[Session]
) -> None:
    version = _in_review(flow)
    manager = _auth(factory, _user(factory, Role.MANAGER, number="990002"))
    first = _approve(flow, manager, version).json()
    with factory() as s:
        ret = s.get_one(Return, flow.return_id)
        valid = service.valid_approval(s, ret, version)
        assert valid is not None and valid.id == first["approval_id"]
        assert service.valid_approval(s, ret, "0" * 64) is None
    reason = "client sent a revised register; PAN ABCPE1234F"
    r = flow.post("reopen", {"reason": reason})
    assert r.status_code == 200 and r.json()["state"] == "draft"
    assert [(a["approval_id"], a["status"]) for a in r.json()["approvals"]] == [
        (first["approval_id"], "invalidated")
    ]
    with factory() as s:
        ret = s.get_one(Return, flow.return_id)
        assert service.valid_approval(s, ret, version) is None
        (reopening,) = s.scalars(select(ReturnReopening))
        assert (reopening.from_state, reopening.version, reopening.reopened_by) == (
            "approved",
            version,
            flow.preparer,
        )
        assert "ABCPE1234F" not in reopening.reason
    (event,) = _audit(factory, "return.reopened")
    assert (event.actor, event.data) == (
        flow.preparer,
        {
            "reopening_id": reopening.id,
            "from_state": "approved",
            "version": version,
            "invalidated_approvals": [first["approval_id"]],
        },
    )
    assert "revised" not in json.dumps(event.data)  # the reason never reaches the audit log
    assert flow.post("reopen", {"reason": "again"}).status_code == 409  # already a draft
    # The same version sent for review again needs a fresh approval; the old one stays invalidated.
    run = flow.dry_run(version)
    flow.post("request-review", {"version": version, "dry_run_id": run["dry_run_id"]})
    with factory() as s:
        assert service.valid_approval(s, s.get_one(Return, flow.return_id), version) is None
    second = _approve(flow, manager, version).json()
    assert [(a["approval_id"], a["status"]) for a in flow.get()["approvals"]] == [
        (first["approval_id"], "invalidated"),
        (second["approval_id"], "valid"),
    ]


def test_reopen_from_review_and_who_may_reopen(flow: Flow, factory: sessionmaker[Session]) -> None:
    _in_review(flow)
    viewer = _auth(factory, _user(factory, Role.VIEWER))
    assert flow.post("reopen", {"reason": "x"}, viewer).status_code == 403
    assert flow.post("reopen", {"reason": "  "}).status_code == 422
    assert flow.post("reopen", {}).status_code == 422
    r = flow.post("reopen", {"reason": "reviewer sent it back"})
    assert r.status_code == 200 and (r.json()["state"], r.json()["approvals"]) == ("draft", [])
    (event,) = _audit(factory, "return.reopened")
    assert event.data["invalidated_approvals"] == []


@pytest.mark.parametrize(
    "table", [ReturnApproval, ReturnApprovalInvalidation, ReturnReopening, UserMembership]
)
def test_approvals_and_their_history_are_append_only(
    flow: Flow, factory: sessionmaker[Session], table: Any
) -> None:
    version = _in_review(flow)
    manager = _user(factory, Role.MANAGER, number="990002")
    _approve(flow, _auth(factory, manager), version)
    flow.post("reopen", {"reason": "x"})
    with factory() as s:
        assert s.scalars(select(table)).first() is not None
    with pytest.raises(DatabaseError, match="append-only"), factory.begin() as s:
        s.execute(update(table).values(tenant_id="firm-b"))
    with pytest.raises(DatabaseError, match="append-only"), factory.begin() as s:
        s.execute(delete(table))


def test_membership_history_and_keys(factory: sessionmaker[Session]) -> None:
    assert identity.membership_key("icai ", " ab-12 3") == ("ICAI", "AB123")
    assert identity.membership_key("ICAI", "--") is None
    assert identity.membership_key(None, "1") is None and identity.membership_key("ICAI", None) is None
    user = _user(factory, Role.MANAGER, number="990002")
    with factory.begin() as s:
        target = s.get_one(User, user)
        identity.change_role(
            s, target, role=Role.PARTNER, membership_body=None, membership_number=None, actor="t"
        )
        identity.change_role(
            s, target, role=Role.PARTNER, membership_body=MembershipBody.CPA, membership_number="7", actor="t"
        )
    with factory() as s:
        rows = [(m.membership_body, m.membership_number) for m in s.scalars(select(UserMembership))]
        assert rows == [("ICAI", "990002"), ("CPA", "7")]  # recorded once each, in order
        assert identity.memberships_held(s, "firm-a", [user]) == {("ICAI", "990002"), ("CPA", "7")}
        assert identity.memberships_held(s, "firm-b", [user]) == set()
        assert identity.memberships_held(s, "firm-a", []) == set()
