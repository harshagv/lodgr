"""The return workflow (ISS-0027): edits under the red-flag guardrail, the export builder, dry runs
bound to (return, version), the request-review gate, stale versions, roles and tenancy, audit, and
the redraft refusal over hand-set figures. Approval and reopen (ISS-0028): every four-eyes refusal
path, flag acknowledgement, the approval snapshot, invalidation on reopen and append-only records.
Export (ISS-0029): every refusal of the gate, byte identity with the dry run, the export record,
re-export rules, the before/after report after an export, and no outbound call."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import count
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session, sessionmaker

from app import identity, queue
from app.config import Settings
from app.identity import MembershipBody, Role
from app.masking import mask_text
from app.models import (
    AuditEvent,
    Return,
    ReturnApproval,
    ReturnApprovalInvalidation,
    ReturnDryRun,
    ReturnExportRecord,
    ReturnPreparer,
    ReturnReopening,
    ReturnVersion,
    Task,
    User,
    UserMembership,
)
from app.orchestrator import Orchestrator
from app.returns import drafting, service, workflow
from app.returns import export as export_module
from app.returns.content import (
    ConnectorLine,
    DocumentLine,
    Figure,
    FigureStatus,
    Flag,
    FlagCode,
    NotHandSet,
    PreparerEntry,
    ReturnContent,
    RuleRef,
    canonical_json,
    version_of,
)
from app.returns.export import CSV_HEADER, build_export
from app.returns.workflow import REVERSAL, dry_run_report
from app.schemas import FigureEdit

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
            client_id="a-client" if role is Role.CLIENT else None,  # ISS-0032: client users have one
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


def _cess_of_a_version_that_looks_like_a_number(content: dict[str, Any]) -> str:
    """What the cess of ``content``, which is 1.00, has to be for a version whose first twelve characters are masked."""
    text = canonical_json(content)
    amounts = (f"{rupees}.00" for rupees in count(2))
    drafts = ((a, hashlib.sha256(text.replace('"1.00"', f'"{a}"').encode()).hexdigest()) for a in amounts)
    return next(amount for amount, version in drafts if mask_text(version[:12]) != version[:12])


def test_the_short_version_of_a_return_is_never_masked(
    flow: Flow, form: TwoFigureForm, factory: sessionmaker[Session], settings: Settings
) -> None:
    """One version in some 3,500 begins with twelve digits that pass for an Aadhaar number (ISS-0154). This is one."""
    form.cess = "1.00"
    _draft(factory, settings, flow.preparer)
    form.cess = _cess_of_a_version_that_looks_like_a_number(flow.get()["content"])
    summary = _draft(factory, settings, flow.preparer)["summary"]
    version = flow.get()["version"]
    assert mask_text(version[:12]) == f"{'•' * 8}{version[8:12]}"
    assert summary.endswith(f" Recorded as a new version (v{version[:12]}).")
    with factory() as s:
        name = workflow.export_filename(s.scalars(select(Return)).one(), version, "json")
    assert version[:12] in mask_text(f"Filed {name}, which has a wrong figure.")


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


# -- clearing a hand-set figure (ISS-0031) --------------------------------------------------------


def test_clearing_an_edited_figure_makes_it_computed_again() -> None:
    coding = Flag(
        code=FlagCode.GST_CODING_MISMATCH,
        message="TaxType overrides the account",
        lineage=(ConnectorLine(connector="xero", locator="/BankTransactions/1"),),
    )
    edited = _computed(flags=(coding,)).set_by_hand("7000.00", ENTRY)
    assert edited.cleared() == _computed(flags=(coding,))  # sources only, the computation's flag kept


def test_clearing_a_preparer_entered_figure_makes_it_unknown_again() -> None:
    unknown = Figure.unknown(OTHER, "Cess", (RULE_REF,))
    cleared = unknown.set_by_hand("12.00", ENTRY).cleared()
    assert cleared == unknown
    assert (cleared.amount, cleared.computed_amount, cleared.lineage, cleared.flags) == (None, None, (), ())


def test_only_a_hand_set_figure_can_be_cleared() -> None:
    for fig in (_computed(), Figure.unknown(OTHER, "Cess", (RULE_REF,))):
        with pytest.raises(NotHandSet):
            fig.cleared()


def test_a_partial_clear_restores_what_is_missing_and_is_audited(
    flow: Flow, factory: sessionmaker[Session], settings: Settings
) -> None:
    v1 = flow.get()["version"]
    hand = [
        {"field": OTHER, "amount": "12.00", "note": "client's letter"},
        {"field": KNOWN, "amount": "7000.00", "note": "credit note"},
    ]
    v2 = flow.edit(v1, hand).json()
    assert (v2["outcome"], v2["missing"]) == ("ok", [])
    run2 = flow.dry_run(v2["version"])
    article = _user(factory, Role.ARTICLE)
    r = flow.edit(
        v2["version"], [{"field": OTHER, "clear": True, "note": "wrong letter"}], _auth(factory, article)
    )
    assert r.status_code == 200, r.text
    v3 = r.json()
    assert v3["version"] not in (v1, v2["version"]) and v3["version"] == version_of(v3["content"])
    assert (v3["outcome"], v3["missing"], v3["state"]) == ("unknown", ["document.sales_register"], "draft")
    assert v3["prepared_by"] == [flow.preparer, article]
    figs = {f["field"]: f for f in v3["content"]["figures"]}
    assert (figs[OTHER]["status"], figs[OTHER]["amount"], figs[OTHER]["lineage"]) == ("unknown", None, [])
    assert figs[KNOWN]["status"] == "edited"  # not named, so untouched
    with factory() as s:
        row = s.scalars(select(ReturnVersion).where(ReturnVersion.version == v3["version"])).one()
        assert (row.created_by, row.task_id, row.missing) == (article, None, ["document.sales_register"])
    event = _audit(factory, "return.edited")[-1]
    assert (event.actor, event.subject) == (article, flow.return_id)
    assert event.data == {
        "from_version": v2["version"],
        "version": v3["version"],
        "fields": [OTHER],
        "new_version": True,
        "cleared": [OTHER],
    }
    assert "letter" not in json.dumps(event.data)  # notes never reach the audit log
    # A clear is a new version: the dry run of the version before no longer counts.
    stale = flow.post("request-review", {"version": v3["version"], "dry_run_id": run2["dry_run_id"]})
    assert stale.status_code == 409
    # Still hand-set (KNOWN): the redraft is refused. Cleared too: back to the draft, redraft allowed.
    assert _draft(factory, settings, flow.preparer)["outcome"] == "refused"
    v4 = flow.edit(v3["version"], [{"field": KNOWN, "clear": True}]).json()
    assert v4["version"] == v1 and (v4["outcome"], v4["missing"]) == ("unknown", ["document.sales_register"])
    assert _draft(factory, settings, flow.preparer)["outcome"] == "unknown"


def test_a_clear_finds_the_draft_it_sits_on_when_versions_repeat(
    flow: Flow, factory: sessionmaker[Session], settings: Settings, form: TwoFigureForm
) -> None:
    """Draft A (cess unknown), redraft C (cess computed), redraft back to A: A's row is reused, so
    the newest drafted row (C) lists nothing missing. Clearing cess must still restore A's list."""
    form.cess = "0.00"
    assert _draft(factory, settings, flow.preparer)["outcome"] == "ok"
    form.cess = None
    assert _draft(factory, settings, flow.preparer)["outcome"] == "unknown"
    v1 = flow.get()["version"]
    hand = [
        {"field": OTHER, "amount": "12.00", "note": "x"},
        {"field": KNOWN, "amount": "7000.00", "note": "y"},
    ]
    v2 = flow.edit(v1, hand).json()["version"]
    v3 = flow.edit(v2, [{"field": OTHER, "clear": True}]).json()
    assert (v3["outcome"], v3["missing"]) == ("unknown", ["document.sales_register"])


@pytest.mark.parametrize(
    "figures",
    [
        [{"field": KNOWN, "clear": True}],  # computed: nothing to clear
        [{"field": OTHER, "clear": True}],  # unknown: nothing to clear
        [{"field": KNOWN, "clear": True, "amount": "7000.00", "note": "x"}],
        [{"field": KNOWN, "clear": False}],
        [{"field": KNOWN, "clear": "true"}],
        [{"field": KNOWN, "clear": None}],
        [{"field": KNOWN, "note": "x"}],
        [{"field": KNOWN, "clear": True, "note": ""}],
    ],
)
def test_invalid_clears_are_422_and_change_nothing(
    flow: Flow, factory: sessionmaker[Session], figures: list[dict[str, Any]]
) -> None:
    before = flow.get()
    assert flow.edit(before["version"], figures).status_code == 422
    after = flow.get()
    assert (after["version"], after["prepared_by"]) == (before["version"], before["prepared_by"])
    assert _audit(factory, "return.edited") == []


def test_a_clear_with_an_invalid_one_beside_it_changes_nothing(
    flow: Flow, factory: sessionmaker[Session]
) -> None:
    v1 = flow.get()["version"]
    v2 = flow.edit(v1, [{"field": OTHER, "amount": "12.00", "note": "x"}]).json()["version"]
    both = [{"field": OTHER, "clear": True}, {"field": KNOWN, "clear": True}]
    assert flow.edit(v2, both).status_code == 422
    assert flow.get()["version"] == v2 and len(_audit(factory, "return.edited")) == 1


def test_a_clear_is_refused_outside_draft(flow: Flow, factory: sessionmaker[Session]) -> None:
    v1 = flow.get()["version"]
    v2 = flow.edit(v1, [{"field": OTHER, "amount": "12.00", "note": "x"}]).json()["version"]
    run = flow.dry_run(v2)
    assert flow.post("request-review", {"version": v2, "dry_run_id": run["dry_run_id"]}).status_code == 200
    assert flow.edit(v2, [{"field": OTHER, "clear": True}]).status_code == 409
    assert flow.edit(v1, [{"field": OTHER, "clear": True}]).status_code == 409
    after = flow.get()
    assert (after["state"], after["version"]) == ("in_review", v2)
    assert len(_audit(factory, "return.edited")) == 1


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
    """A user stored exactly as given (no API normalisation), with a membership history row.

    Written as rows, not through app.identity, which since ISS-0035 refuses a membership another
    user of the firm holds however formatted: a database from before then may still hold such
    twins (init_db reports them and merges nothing), and four-eyes must hold for them too."""
    with factory.begin() as s:
        user = User(tenant_id=tenant, name=f"{role} (synthetic)", role=role.value)
        user.membership_body, user.membership_number = body, number
        s.add(user)
        s.flush()
        if body is not None and number is not None:
            s.add(
                UserMembership(
                    tenant_id=tenant, user_id=user.id, membership_body=body, membership_number=number
                )
            )
        return user.id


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
    [
        ("990002", "990 002"),
        ("ab-990 002", "AB990002"),
        (" x1 ", "X1"),
        ("990002", "\uff19\uff19\uff10\uff10\uff10\uff12"),  # full width (ISS-0130)
        ("\u096f\u096f\u0966\u0966\u0966\u0968", "990002"),  # Devanagari
    ],
)
def test_a_second_account_with_the_preparers_membership_is_refused(
    flow: Flow, factory: sessionmaker[Session], preparer_number: str, approver_number: str
) -> None:
    """Stored without the API's normalisation (case, spaces, punctuation or script differ), so the unique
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


@pytest.mark.parametrize("action", ["edit", "dry_run", "request_review", "reopen"])
def test_the_role_that_counts_for_every_preparing_action_is_the_one_now(
    flow: Flow, factory: sessionmaker[Session], action: str
) -> None:
    """ISS-0048: a preparer demoted to viewer after their token was checked (the request's User
    object still says preparer) can no longer edit, dry-run, request review or reopen: like approve
    and export, each action reads the user again inside its transaction. Nothing is written."""
    version, run = flow.get()["version"], ""
    if action == "request_review":
        version = flow.edit(version, [{"field": OTHER, "amount": "12.00", "note": "x"}]).json()["version"]
        run = flow.dry_run(version)["dry_run_id"]
    elif action == "reopen":
        version = _in_review(flow)
        assert (
            _approve(flow, _auth(factory, _user(factory, Role.MANAGER, number="990002")), version).status_code
            == 201
        )
    preparer = _user(factory, Role.PREPARER)
    with factory.begin() as s:
        stale = s.get_one(User, preparer)
    with factory.begin() as s:
        identity.change_role(
            s,
            s.get_one(User, preparer),
            role=Role.VIEWER,
            membership_body=None,
            membership_number=None,
            actor="t",
        )
    assert stale.role == "preparer"
    before = flow.get()
    with factory() as s:
        events = len(s.scalars(select(AuditEvent.seq)).all())
    with pytest.raises(workflow.Forbidden, match="role viewer may not"), factory.begin() as s:
        if action == "edit":
            workflow.edit(
                s,
                stale,
                flow.return_id,
                version,
                [FigureEdit(field=OTHER, amount="12.00", note="x")],
            )
        elif action == "dry_run":
            workflow.dry_run(s, stale, flow.return_id, version)
        elif action == "request_review":
            workflow.request_review(s, stale, flow.return_id, version, run)
        else:
            workflow.reopen(s, stale, flow.return_id, "recheck")
    assert flow.get() == before
    with factory() as s:
        assert len(s.scalars(select(AuditEvent.seq)).all()) == events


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


@pytest.mark.parametrize(
    "codes",
    [
        (FlagCode.GST_CODING_MISMATCH,),
        (FlagCode.GST_CODING_UNCHECKED,),
        (FlagCode.GST_CODING_MISMATCH, FlagCode.GST_CODING_UNCHECKED),
    ],
)
def test_a_flag_the_computation_raised_is_acknowledged_and_exported(
    api: TestClient,
    factory: sessionmaker[Session],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    codes: tuple[FlagCode, ...],
) -> None:
    """ISS-0039: each GST-coding flag stops an approval that does not name its figure, and is in both
    export formats. Two flags on one figure are acknowledged by naming the figure once."""
    line = ConnectorLine(connector="xero", locator="BankTransactions/1/LineItems/0")
    flags = tuple(Flag(code=c, message="check the coding", lineage=(line,)) for c in codes)

    def one_flagged_figure(request: drafting.DraftRequest) -> drafting.FormDraft:
        ref = request.rule(RULE).ref
        assert ref is not None
        fig = Figure.computed(KNOWN, "A figure", Decimal("5.00"), (ref,), (line,), flags=flags)
        return drafting.FormDraft((fig,), ("6.1",))

    monkeypatch.setitem(drafting.COMPUTATIONS, ("in", "GSTR-3B"), one_flagged_figure)
    flow = Flow(api, factory, settings)
    version = flow.get()["version"]
    run = flow.dry_run(version)["dry_run_id"]
    assert flow.post("request-review", {"version": version, "dry_run_id": run}).status_code == 200
    manager = _auth(factory, _user(factory, Role.MANAGER, number="990002"))
    refused = _approve(flow, manager, version, [])
    assert refused.status_code == 409 and KNOWN in refused.text
    approval = _approve(flow, manager, version, [KNOWN])
    assert approval.status_code == 201 and approval.json()["acknowledged_flags"] == [KNOWN]
    names = [c.value for c in codes]
    record = _export(flow, manager, version, run).json()
    assert json.loads(_content(flow, record["export_id"]).content)["figures"][0]["flags"] == names
    record = _export(flow, manager, version, run, "csv").json()
    rows = list(csv.DictReader(io.StringIO(_content(flow, record["export_id"]).content.decode("utf-8"))))
    assert [r["flags"] for r in rows] == [";".join(names)]


def test_another_firm_gets_404_approving_or_reopening(flow: Flow, factory: sessionmaker[Session]) -> None:
    version = _in_review(flow)
    other = {
        **_auth(factory, _user(factory, Role.PARTNER, tenant="firm-b", number="990009")),
        "X-Lodgr-Tenant": "firm-a",
    }
    assert _approve(flow, other, version).status_code == 404
    assert flow.post("reopen", {"reason": "x"}, other).status_code == 404
    viewer_b = _auth(factory, _user(factory, Role.VIEWER, tenant="firm-b"))
    assert _approve(flow, viewer_b, version).status_code == 403  # the role first (ISS-0131)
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


# -- execute = export only (ISS-0029) -------------------------------------------------------------


class Approved:
    """A return taken through dry run, review and a manager's approval of ``version``."""

    def __init__(self, flow: Flow, factory: sessionmaker[Session]) -> None:
        v1 = flow.get()["version"]
        self.draft_version = v1
        self.draft_run: str = flow.dry_run(v1)["dry_run_id"]
        self.version: str = flow.edit(v1, [{"field": OTHER, "amount": "12.00", "note": "x"}]).json()[
            "version"
        ]
        run = flow.dry_run(self.version)
        self.run: str = run["dry_run_id"]
        self.export_sha256: str = run["export_sha256"]
        r = flow.post("request-review", {"version": self.version, "dry_run_id": self.run})
        assert r.status_code == 200, r.text
        self.manager = _auth(factory, _user(factory, Role.MANAGER, number="990002"))
        approval = _approve(flow, self.manager, self.version)
        assert approval.status_code == 201, approval.text
        self.approval_id: str = approval.json()["approval_id"]


def _export(
    flow: Flow,
    auth: dict[str, str] | None,
    version: str,
    dry_run_id: str | None,
    fmt: str = "json",
) -> Any:
    body: dict[str, Any] = {"version": version, "format": fmt}
    if dry_run_id is not None:
        body["dry_run_id"] = dry_run_id
    return flow.post("exports", body, auth)


def _content(flow: Flow, export_id: str, auth: dict[str, str] | None = None) -> Any:
    return flow.api.get(
        f"/api/returns/{flow.return_id}/exports/{export_id}/content", headers=auth or flow.auth
    )


def _assert_nothing_exported(flow: Flow, factory: sessionmaker[Session], state: str = "approved") -> None:
    after = flow.get()
    assert (after["state"], after["exports"]) == (state, [])
    assert _audit(factory, "return.exported") == []
    with factory() as s:
        assert s.scalars(select(ReturnExportRecord)).first() is None


@pytest.fixture
def approved(flow: Flow, factory: sessionmaker[Session]) -> Approved:
    return Approved(flow, factory)


def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: Any, **_k: Any) -> None:
        raise AssertionError("an export must never make an outbound call")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)


def test_the_export_is_the_dry_runs_bytes_recorded_and_never_a_submission(
    flow: Flow, factory: sessionmaker[Session], approved: Approved, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_network(monkeypatch)
    r = _export(flow, approved.manager, approved.version, approved.run)
    assert r.status_code == 201, r.text
    record = r.json()
    with factory() as s:
        version_row = s.scalars(select(ReturnVersion).where(ReturnVersion.version == approved.version)).one()
        built = build_export(flow.return_id, version_row)
        manager_id = s.scalars(select(User).where(User.role == "manager")).one().id
    assert record["sha256"] == approved.export_sha256 == built.sha256
    assert {k: record[k] for k in ("return_id", "version", "approval_id", "dry_run_id", "format")} == {
        "return_id": flow.return_id,
        "version": approved.version,
        "approval_id": approved.approval_id,
        "dry_run_id": approved.run,
        "format": "json",
    }
    assert record["exported_by"] == manager_id
    assert record["filename"] == f"GSTR-3B_2026-09-01_2026-09-30_v{approved.version[:12]}.json"
    file = _content(flow, record["export_id"])
    assert file.status_code == 200 and file.content == built.json_bytes()
    assert json.loads(file.content)["submitted_to_portal"] is False
    assert file.headers["content-type"].startswith("application/json")
    assert file.headers["content-disposition"] == f'attachment; filename="{record["filename"]}"'
    assert (file.headers["x-content-type-options"], file.headers["cache-control"]) == ("nosniff", "no-store")
    after = flow.get()
    assert (after["state"], after["version"], after["exports"]) == ("exported", approved.version, [record])
    (event,) = _audit(factory, "return.exported")
    assert (event.actor, event.subject) == (manager_id, flow.return_id)
    assert event.data == {
        "export_id": record["export_id"],
        "version": approved.version,
        "approval_id": approved.approval_id,
        "dry_run_id": approved.run,
        "format": "json",
        "sha256": record["sha256"],
        "export_sha256": approved.export_sha256,
        "salt": event.data["salt"],  # random, and in no answer (unit/test_anchors.py)
    }

    # CSV from the same builder: its own hash, the dry run's JSON hash still checked.
    csv_record = _export(flow, flow.auth, approved.version, approved.run, "csv").json()
    csv_file = _content(flow, csv_record["export_id"])
    assert csv_file.content == built.csv_bytes()
    assert csv_record["sha256"] == hashlib.sha256(built.csv_bytes()).hexdigest()
    assert csv_file.headers["content-type"].startswith("text/csv")
    assert csv_record["filename"].endswith(".csv")


def test_no_export_without_naming_a_dry_run_or_with_a_bad_body(
    flow: Flow, factory: sessionmaker[Session], approved: Approved
) -> None:
    assert _export(flow, approved.manager, approved.version, None).status_code == 422
    assert _export(flow, approved.manager, approved.version, "").status_code == 422
    assert _export(flow, approved.manager, approved.version, approved.run, "pdf").status_code == 422
    body = {"version": approved.version, "dry_run_id": approved.run}
    assert flow.post("exports", body, approved.manager).status_code == 422  # no format
    extra = {**body, "format": "json", "submit": True}
    assert flow.post("exports", extra, approved.manager).status_code == 422
    assert _export(flow, approved.manager, "not-a-version", approved.run).status_code == 422
    _assert_nothing_exported(flow, factory)


def test_no_export_before_approval(flow: Flow, factory: sessionmaker[Session]) -> None:
    v1 = flow.get()["version"]
    version = flow.edit(v1, [{"field": OTHER, "amount": "12.00", "note": "x"}]).json()["version"]
    run = flow.dry_run(version)["dry_run_id"]
    assert _export(flow, None, version, run).status_code == 409  # draft
    flow.post("request-review", {"version": version, "dry_run_id": run})
    partner = _auth(factory, _user(factory, Role.PARTNER, number="990001"))
    assert _export(flow, partner, version, run).status_code == 409  # in review, no approval
    _assert_nothing_exported(flow, factory, "in_review")


def test_no_export_of_a_stale_version_or_with_another_versions_dry_run(
    flow: Flow, factory: sessionmaker[Session], approved: Approved
) -> None:
    assert _export(flow, approved.manager, approved.draft_version, approved.run).status_code == 409
    assert _export(flow, approved.manager, "0" * 64, approved.run).status_code == 409
    assert _export(flow, approved.manager, approved.version, approved.draft_run).status_code == 409
    assert _export(flow, approved.manager, approved.version, "no-such-run").status_code == 409
    _assert_nothing_exported(flow, factory)


@pytest.mark.parametrize("tenant", ["firm-a", "firm-b"])
def test_no_export_with_another_returns_dry_run(
    flow: Flow, factory: sessionmaker[Session], approved: Approved, tenant: str
) -> None:
    """A dry run of the same version (same content, same hash) bound to another return, in this firm
    or another, never stands in for this return's."""
    with factory.begin() as s:
        requester = flow.preparer if tenant == "firm-a" else _user(factory, Role.PREPARER, tenant="firm-b")
        other = Return(
            tenant_id=tenant,
            client_id="a-client" if tenant == "firm-a" else "b-client",
            jurisdiction="in",
            form="GSTR-3B",
            period_start=date(2026, 8, 1),
            period_end=date(2026, 8, 31),
            state="approved",
            version=approved.version,
        )
        s.add(other)
        s.flush()
        foreign = ReturnDryRun(
            return_id=other.id,
            tenant_id=tenant,
            version=approved.version,
            export_sha256=approved.export_sha256,
            report={},
            created_by=requester,
        )
        s.add(foreign)
        s.flush()
        foreign_id = foreign.id
    assert _export(flow, approved.manager, approved.version, foreign_id).status_code == 409
    _assert_nothing_exported(flow, factory)


def test_an_invalidated_approval_or_one_of_another_version_never_exports(
    flow: Flow, factory: sessionmaker[Session], approved: Approved
) -> None:
    assert flow.post("reopen", {"reason": "x"}).status_code == 200
    assert _export(flow, approved.manager, approved.version, approved.run).status_code == 409  # draft
    # Even with the state forced back to approved, the only approval is invalidated.
    with factory.begin() as s:
        s.get_one(Return, flow.return_id).state = "approved"
    assert _export(flow, approved.manager, approved.version, approved.run).status_code == 409
    # A valid approval of another version does not count either.
    with factory.begin() as s:
        ret = s.get_one(Return, flow.return_id)
        ret.state = "in_review"
    second = _approve(flow, approved.manager, approved.version)
    assert second.status_code == 201
    with factory.begin() as s:
        s.get_one(Return, flow.return_id).version = approved.draft_version  # a stored, unapproved version
    assert _export(flow, approved.manager, approved.draft_version, approved.draft_run).status_code == 409
    _assert_nothing_exported(flow, factory)


DEVANAGARI = "\u096f\u096f\u0966\u0966\u0966\u0968"  # 990002


@pytest.mark.parametrize("exported_before", [False, True], ids=["first export", "exported before"])
@pytest.mark.parametrize(
    ("preparers", "approvers"),
    [("990002", DEVANAGARI), ("99-0002", "990002"), ("990002", None)],
    ids=["another script", "a hyphen", "one account"],
)
def test_an_approval_that_a_preparer_gave_before_an_update_lets_nothing_be_exported(
    flow: Flow,
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    preparers: str,
    approvers: str | None,
    exported_before: bool,
) -> None:
    """ISS-0151. An earlier version took the two numbers for two people (the digits of another script until ISS-0130, a
    hyphen until ISS-0035), and no route can make such an approval any more. The export asks the rule as it is now."""
    editor = _raw_user(factory, Role.MANAGER, "ICAI", preparers)
    approver = editor if approvers is None else _raw_user(factory, Role.PARTNER, "ICAI", approvers)
    cess = [{"field": OTHER, "amount": "12.00", "note": "x"}]
    version = flow.edit(flow.get()["version"], cess, _auth(factory, editor)).json()["version"]
    run = flow.dry_run(version)["dry_run_id"]
    review = {"version": version, "dry_run_id": run}
    assert flow.post("request-review", review).status_code == 200
    with monkeypatch.context() as earlier:
        earlier.setattr(workflow, "four_eyes_refusal", lambda *_: None)
        assert _approve(flow, _auth(factory, approver), version).status_code == 201
        if exported_before:
            assert _export(flow, flow.auth, version, run).status_code == 201
    before = flow.get()

    for named, fmt in ((run, "json"), (run, "csv"), ("no-such-run", "json")):  # asked before the dry run
        r = _export(flow, flow.auth, version, named, fmt)
        assert r.status_code == 409, r.text
        said = r.json()["detail"]
        assert said.startswith(
            f"this return cannot be {'exported again' if exported_before else 'exported'}: "
        )
        assert "four-eyes rule" in said and "reopen it" in said and "another partner or manager" in said
        assert not [part for part in (preparers, approvers, "synthetic") if part and part in said]
    assert flow.get() == before and len(before["exports"]) == exported_before
    for earlier_export in before["exports"]:
        file = _content(flow, earlier_export["export_id"])
        assert hashlib.sha256(file.content).hexdigest() == earlier_export["sha256"]
    refusals = [(e.actor, e.subject, e.data["version"]) for e in _audit(factory, "return.export_refused")]
    assert refusals == [(flow.preparer, flow.return_id, version)] * 3

    assert flow.post("reopen", {"reason": "the approver counts as a preparer"}).status_code == 200
    assert flow.post("request-review", review).status_code == 200
    assert _approve(flow, _auth(factory, approver), version).status_code == 403
    somebody_else = _auth(factory, _user(factory, Role.MANAGER, number="990003"))
    assert _approve(flow, somebody_else, version).status_code == 201
    assert _export(flow, flow.auth, version, run).status_code == 201


def _give(factory: sessionmaker[Session], user_id: str, role: Role, number: str | None = None) -> None:
    with factory.begin() as s:
        body = MembershipBody.ICAI if number else None
        user = s.get_one(User, user_id)
        identity.change_role(s, user, role=role, membership_body=body, membership_number=number, actor="t")


def _approver(factory: sessionmaker[Session]) -> str:
    with factory() as s:
        return s.scalars(select(ReturnApproval.approved_by)).one()


@pytest.mark.parametrize("given_to", ["the approver", "a preparer"])
def test_an_approval_stops_counting_once_one_membership_was_both_theirs(
    flow: Flow, factory: sessionmaker[Session], approved: Approved, given_to: str
) -> None:
    """Every step is allowed, and the two never have the number at the same time (ISS-0151)."""
    approver, preparer = _approver(factory), flow.preparer
    _give(factory, preparer, Role.MANAGER, "990001")
    _give(factory, preparer, Role.MANAGER, "990011")
    _give(factory, approver, Role.MANAGER, "990012")
    assert _export(flow, flow.auth, approved.version, approved.run).status_code == 201
    if given_to == "the approver":
        _give(factory, approver, Role.MANAGER, "990001")
    else:
        _give(factory, preparer, Role.MANAGER, "990002")  # with which the approver signed
    assert _export(flow, flow.auth, approved.version, approved.run).status_code == 409


@pytest.mark.parametrize(
    "since", ["lowered", "new number", "no preparer's number", "another firm's preparer"]
)
def test_an_approval_counts_while_its_approver_is_none_of_the_preparers(
    flow: Flow, factory: sessionmaker[Session], approved: Approved, since: str
) -> None:
    """Only the person is compared, and only with who prepared this return: not the role they have now, and nobody else
    who has or had the number."""
    if since == "lowered":
        _give(factory, _approver(factory), Role.VIEWER)
    elif since == "new number":
        _give(factory, _approver(factory), Role.MANAGER, "990012")
    elif since == "no preparer's number":
        _raw_user(factory, Role.MANAGER, "ICAI", DEVANAGARI)
    else:
        theirs = _raw_user(factory, Role.MANAGER, "ICAI", "990002", tenant="firm-b")
        with factory.begin() as s:
            ret = Return(
                tenant_id="firm-b",
                client_id="b-client",
                jurisdiction="in",
                form="GSTR-3B",
                period_start=date(2026, 9, 1),
                period_end=date(2026, 9, 30),
                state="approved",
                version=approved.version,
            )
            s.add(ret)
            s.flush()
            s.add(ReturnPreparer(return_id=ret.id, tenant_id="firm-b", user_id=theirs))
    for fmt in ("json", "csv"):  # a first export and a second one
        r = _export(flow, flow.auth, approved.version, approved.run, fmt)
        assert (r.status_code, r.json().get("approval_id")) == (201, approved.approval_id), r.text


def test_an_export_that_no_longer_matches_its_dry_run_is_refused(
    flow: Flow, factory: sessionmaker[Session], approved: Approved, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the export builder's output changed since the dry run (an upgrade), the human must see
    the new bytes in a fresh dry run first."""
    monkeypatch.setattr(export_module, "NOTICE", "changed after the dry run")
    assert _export(flow, approved.manager, approved.version, approved.run).status_code == 409
    _assert_nothing_exported(flow, factory)
    fresh = flow.dry_run(approved.version)["dry_run_id"]
    r = _export(flow, approved.manager, approved.version, fresh)
    assert r.status_code == 201 and r.json()["dry_run_id"] == fresh


@pytest.mark.parametrize("role", list(Role))
def test_preparing_roles_export_readers_do_not(
    flow: Flow, factory: sessionmaker[Session], approved: Approved, role: Role
) -> None:
    number = "990077" if role in (Role.PARTNER, Role.MANAGER) else None
    auth = _auth(factory, _user(factory, role, number=number))
    r = _export(flow, auth, approved.version, approved.run)
    if role in (Role.VIEWER, Role.CLIENT):
        assert r.status_code == 403
        _assert_nothing_exported(flow, factory)
    else:
        assert r.status_code == 201, r.text


def test_the_role_that_counts_for_export_is_the_one_now(
    flow: Flow, factory: sessionmaker[Session], approved: Approved
) -> None:
    user = _user(factory, Role.PREPARER)
    auth = _auth(factory, user)
    with factory.begin() as s:
        identity.change_role(
            s,
            s.get_one(User, user),
            role=Role.VIEWER,
            membership_body=None,
            membership_number=None,
            actor="t",
        )
    assert _export(flow, auth, approved.version, approved.run).status_code == 403
    _assert_nothing_exported(flow, factory)


def test_another_firm_cannot_export_or_download(
    flow: Flow, factory: sessionmaker[Session], approved: Approved
) -> None:
    other = {
        **_auth(factory, _user(factory, Role.MANAGER, tenant="firm-b", number="990009")),
        "X-Lodgr-Tenant": "firm-a",
    }
    viewer_b = _auth(factory, _user(factory, Role.VIEWER, tenant="firm-b"))
    assert _export(flow, other, approved.version, approved.run).status_code == 404
    assert _export(flow, viewer_b, approved.version, approved.run).status_code == 403  # the role first
    _assert_nothing_exported(flow, factory)
    record = _export(flow, approved.manager, approved.version, approved.run).json()
    assert _content(flow, record["export_id"], other).status_code == 404
    assert _content(flow, record["export_id"], viewer_b).status_code == 404


def test_export_and_download_need_a_token(flow: Flow, approved: Approved) -> None:
    header_only = {"X-Lodgr-Tenant": "firm-a"}
    bogus = {"Authorization": "Bearer lodgr_" + "z" * 44}
    assert _export(flow, header_only, approved.version, approved.run).status_code == 401
    assert _export(flow, bogus, approved.version, approved.run).status_code == 401
    record = _export(flow, approved.manager, approved.version, approved.run).json()
    assert _content(flow, record["export_id"], header_only).status_code == 401
    assert _content(flow, record["export_id"], bogus).status_code == 401


def test_who_may_download_and_unknown_exports(
    flow: Flow, factory: sessionmaker[Session], approved: Approved
) -> None:
    record = _export(flow, approved.manager, approved.version, approved.run).json()
    viewer = _auth(factory, _user(factory, Role.VIEWER))
    client = _auth(factory, _user(factory, Role.CLIENT))
    assert _content(flow, record["export_id"], viewer).status_code == 200
    assert _content(flow, record["export_id"], client).status_code == 403
    assert _content(flow, "no-such-export").status_code == 404
    other_return = flow.api.get(
        f"/api/returns/{'0' * 32}/exports/{record['export_id']}/content", headers=flow.auth
    )
    assert other_return.status_code == 404


def test_a_tampered_export_is_never_served(
    flow: Flow, factory: sessionmaker[Session], approved: Approved
) -> None:
    record = _export(flow, approved.manager, approved.version, approved.run).json()
    with factory.begin() as s:  # someone with disk access drops the guard and edits the file
        s.execute(text("DROP TRIGGER return_exports_no_update"))
        s.execute(update(ReturnExportRecord).values(content=b"{}"))
    assert _content(flow, record["export_id"]).status_code == 500


def test_re_export_rules(flow: Flow, factory: sessionmaker[Session], approved: Approved) -> None:
    first = _export(flow, approved.manager, approved.version, approved.run).json()
    # Exported: the same approved version may be exported again (another format, another dry run).
    again = _export(flow, approved.manager, approved.version, approved.run, "csv")
    assert again.status_code == 201
    later_run = flow.dry_run(approved.version)
    assert later_run["report"]["before"]["exported_version"] == approved.version
    assert later_run["report"]["changes"] == []
    third = _export(flow, approved.manager, approved.version, later_run["dry_run_id"])
    assert third.status_code == 201 and third.json()["sha256"] == first["sha256"]
    assert [e["export_id"] for e in flow.get()["exports"]] == [
        first["export_id"],
        again.json()["export_id"],
        third.json()["export_id"],
    ]
    # Reopen: back to draft, approval invalidated; a re-export needs review, a dry run and a fresh
    # approval of the version then current.
    assert flow.post("reopen", {"reason": "x"}).status_code == 200
    assert _export(flow, approved.manager, approved.version, approved.run).status_code == 409
    run = flow.dry_run(approved.version)["dry_run_id"]
    flow.post("request-review", {"version": approved.version, "dry_run_id": run})
    assert _export(flow, approved.manager, approved.version, run).status_code == 409
    fresh = _approve(flow, approved.manager, approved.version).json()
    r = _export(flow, approved.manager, approved.version, run)
    assert r.status_code == 201 and r.json()["approval_id"] == fresh["approval_id"] != approved.approval_id
    assert len(flow.get()["exports"]) == 4


def test_a_dry_run_after_an_export_compares_with_the_exported_version(
    flow: Flow, factory: sessionmaker[Session], approved: Approved
) -> None:
    _export(flow, approved.manager, approved.version, approved.run)
    flow.post("reopen", {"reason": "x"})
    v3 = flow.edit(approved.version, [{"field": KNOWN, "amount": "7000.00", "note": "credit note"}]).json()
    report = flow.dry_run(v3["version"])["report"]
    assert report["before"] == {
        "exported_version": approved.version,
        "figures": {KNOWN: "7250.00", OTHER: "12.00"},
    }
    assert report["after"] == {"version": v3["version"], "figures": {KNOWN: "7000.00", OTHER: "12.00"}}
    assert report["changes"] == [{"field": KNOWN, "before": "7250.00", "after": "7000.00"}]


def test_exports_are_append_only(flow: Flow, factory: sessionmaker[Session], approved: Approved) -> None:
    _export(flow, approved.manager, approved.version, approved.run)
    with pytest.raises(DatabaseError, match="append-only"), factory.begin() as s:
        s.execute(update(ReturnExportRecord).values(sha256="0" * 64))
    with pytest.raises(DatabaseError, match="append-only"), factory.begin() as s:
        s.execute(delete(ReturnExportRecord))


def test_no_export_route_or_task_type_files_anything(flow: Flow) -> None:
    paths = flow.api.get("/api/openapi.json").json()["paths"]
    segments = {seg for p in paths if p.startswith("/api/returns") for seg in p.split("/")}
    assert {"exports", "content"} <= segments
    assert segments.isdisjoint({"file", "filing", "lodge", "lodgement", "submit", "gstn", "ato"})
    names = flow.api.get("/api/task-types").json()
    assert not any(w in n for n in names for w in ("approv", "export", "file", "lodge", "sign"))
