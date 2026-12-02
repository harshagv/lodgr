"""Dry run: no execute step without a preceding dry run of exactly the version approved; the dry
run changes nothing; the export is exactly what the dry run showed; execute is an export, never a
submission.

Sources: CLAUDE.md non-negotiable 1 ("Every change shows a dry run first"), "Human-in-the-loop and
safety" (prepare -> dry run -> review -> approve -> execute, with a before/after report and a
reversal path), "Architecture" ("Government-portal filing is export-only ... for the human to
upload") and agents/team1.md ("dry run: no execute step without a preceding dry run of the exact
version approved"). Golden: in-gstr3b-2026-09.

Interfaces: tests/m3_support.py items 7-8.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.acceptance_support import Harness
from tests.m3_support import (
    IN_DATASET,
    PEOPLE_IN,
    approve,
    canonical_bytes,
    dry_run,
    edit,
    export,
    get_return,
    india_draft,
    ingest_in,
    ok,
    post,
    reopen,
    request_draft,
    request_review,
    return_id_of,
    seed_firm,
    sha256_hex,
    to_approved,
    to_review,
)


def test_review_needs_a_dry_run_of_that_version(harness: Harness) -> None:
    """Source: CLAUDE.md (prepare -> dry run -> review). Requesting review without a dry run, or
    with a dry run of an earlier version, is 409 and the return stays a draft."""
    firm, return_id = india_draft(harness)
    v1 = get_return(harness, firm.preparer, return_id)["version"]
    r = post(harness, firm.preparer, return_id, "request-review", {"version": v1})
    assert r.status_code in (409, 422)
    old_run = dry_run(harness, firm.preparer, return_id, v1)
    v2 = ok(
        edit(
            harness,
            firm.preparer,
            return_id,
            v1,
            [{"field": "3.1(e).taxable_value", "amount": "7000.00", "note": "x"}],
        ),
        200,
        "edit",
    )["version"]
    r = post(
        harness,
        firm.preparer,
        return_id,
        "request-review",
        {"version": v2, "dry_run_id": old_run["dry_run_id"]},
    )
    assert r.status_code == 409
    assert get_return(harness, firm.preparer, return_id)["state"] == "draft"


def test_export_without_dry_run_id_is_refused(harness: Harness) -> None:
    """Source: agents/team1.md (no execute without a dry run). An approved return exported without
    naming its dry run is refused (422) and nothing is exported."""
    firm, return_id = india_draft(harness)
    version, _, _ = to_approved(harness, firm, return_id)
    assert export(harness, firm.manager, return_id, version, None).status_code == 422
    assert get_return(harness, firm.manager, return_id)["exports"] == []


def test_export_with_a_dry_run_of_another_version_is_refused(harness: Harness) -> None:
    """Source: agents/team1.md (dry run of the exact version approved). v1 is dry-run, reviewed and
    approved, then reopened and edited to v2, which is dry-run and approved; exporting v2 with
    v1's dry run is 409, with v2's it succeeds."""
    firm, return_id = india_draft(harness)
    v1, run1, _ = to_approved(harness, firm, return_id)
    ok(reopen(harness, firm.preparer, return_id), 200, "reopen")
    v2 = ok(
        edit(
            harness,
            firm.preparer,
            return_id,
            v1,
            [{"field": "3.1(e).taxable_value", "amount": "7000.00", "note": "x"}],
        ),
        200,
        "edit",
    )["version"]
    run2 = dry_run(harness, firm.preparer, return_id, v2)
    request_review(harness, firm.preparer, return_id, v2, run2["dry_run_id"])
    ok(approve(harness, firm.manager, return_id, v2, ["3.1(e).taxable_value"]), 201, "approve v2")
    assert export(harness, firm.manager, return_id, v2, run1).status_code == 409
    assert get_return(harness, firm.manager, return_id)["exports"] == []
    assert export(harness, firm.manager, return_id, v2, run2["dry_run_id"]).status_code == 201


def test_export_with_another_returns_dry_run_is_refused(harness: Harness) -> None:
    """Source: agents/team1.md (the exact version approved). A dry run of the August return cannot
    stand in for the September return's."""
    firm, return_id = india_draft(harness)
    version, _, _ = to_approved(harness, firm, return_id)
    august = return_id_of(request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-08-01", "2026-08-31"))
    other_run = dry_run(harness, firm.preparer, august, get_return(harness, firm.preparer, august)["version"])
    assert export(harness, firm.manager, return_id, version, other_run["dry_run_id"]).status_code in (
        404,
        409,
    )
    assert get_return(harness, firm.manager, return_id)["exports"] == []


def test_export_without_approval_is_refused(harness: Harness) -> None:
    """Source: CLAUDE.md non-negotiable 1 (nothing filed without a named, qualified human
    approving it). In review with a dry run but no approval: 409."""
    firm, return_id = india_draft(harness)
    version, run = to_review(harness, firm, return_id)
    assert export(harness, firm.preparer, return_id, version, run).status_code == 409
    assert export(harness, firm.partner, return_id, version, run).status_code == 409


def test_stale_version_is_refused_everywhere(harness: Harness) -> None:
    """Source: CLAUDE.md "Sign-off gates" (the exact version). Every step names the version it acts
    on; a version that is not current is 409 for dry run, edit, review and approval."""
    firm, return_id = india_draft(harness)
    v1 = get_return(harness, firm.preparer, return_id)["version"]
    v2 = ok(
        edit(
            harness,
            firm.preparer,
            return_id,
            v1,
            [{"field": "3.1(e).taxable_value", "amount": "7000.00", "note": "x"}],
        ),
        200,
        "edit",
    )["version"]
    assert post(harness, firm.preparer, return_id, "dry-run", {"version": v1}).status_code == 409
    fig = [{"field": "3.1(c).taxable_value", "amount": "1.00", "note": "x"}]
    assert edit(harness, firm.preparer, return_id, v1, fig).status_code == 409
    run2 = dry_run(harness, firm.preparer, return_id, v2)
    assert (
        post(
            harness,
            firm.preparer,
            return_id,
            "request-review",
            {"version": v1, "dry_run_id": run2["dry_run_id"]},
        ).status_code
        == 409
    )
    request_review(harness, firm.preparer, return_id, v2, run2["dry_run_id"])
    assert approve(harness, firm.manager, return_id, v1, ["3.1(e).taxable_value"]).status_code == 409


def test_return_in_review_is_immutable(harness: Harness) -> None:
    """Source: CLAUDE.md "Sign-off gates" (the reviewer approves what they saw). Once review is
    requested, edits are 409 and the version does not change; the same holds after approval."""
    firm, return_id = india_draft(harness)
    version, _ = to_review(harness, firm, return_id)
    fig = [{"field": "3.1(e).taxable_value", "amount": "1.00", "note": "late change"}]
    assert edit(harness, firm.preparer, return_id, version, fig).status_code == 409
    ok(approve(harness, firm.manager, return_id, version), 201, "approve")
    assert edit(harness, firm.partner, return_id, version, fig).status_code == 409
    assert get_return(harness, firm.partner, return_id)["version"] == version


def test_dry_run_changes_nothing_and_previews_the_export(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Source: CLAUDE.md non-negotiable 1 and "Architecture" (export-only). A dry run makes no
    outbound call, leaves state, version and exports as they were, and shows the exact export:
    ``export_sha256`` is the SHA-256 of the canonical JSON of ``export``, which names this
    version and says it was not submitted to any portal."""
    firm, return_id = india_draft(harness)
    before = get_return(harness, firm.preparer, return_id)

    def no_network(*_a: Any, **_k: Any) -> None:
        raise AssertionError("a dry run must not make an outbound call")

    # Real network transports only: the TestClient uses its own in-process transport.
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
    run = dry_run(harness, firm.preparer, return_id, before["version"])
    monkeypatch.undo()
    after = get_return(harness, firm.preparer, return_id)
    assert (after["state"], after["version"], after["exports"], after["approvals"]) == (
        "draft",
        before["version"],
        [],
        [],
    )
    assert [d["dry_run_id"] for d in after["dry_runs"]] == [run["dry_run_id"]]
    assert run["export_sha256"] == sha256_hex(canonical_bytes(run["export"]))
    assert (run["export"]["version"], run["export"]["submitted_to_portal"]) == (before["version"], False)


def test_first_dry_run_report_shows_every_figure_as_new(harness: Harness) -> None:
    """Source: CLAUDE.md "Human-in-the-loop" (before/after report and a reversal path). Nothing was
    exported before: ``before`` is empty, ``after`` holds every figure and every field is a change;
    the reversal text is not empty."""
    firm, return_id = india_draft(harness)
    ret = get_return(harness, firm.preparer, return_id)
    report = dry_run(harness, firm.preparer, return_id, ret["version"])["report"]
    amounts = {f["field"]: f["amount"] for f in ret["content"]["figures"]}
    assert report["before"] == {"exported_version": None, "figures": None}
    assert report["after"] == {"version": ret["version"], "figures": amounts}
    assert sorted(report["changes"], key=lambda c: c["field"]) == sorted(
        ({"field": k, "before": None, "after": v} for k, v in amounts.items()), key=lambda c: c["field"]
    )
    assert isinstance(report["reversal"], str) and report["reversal"].strip()


def test_dry_run_after_an_export_shows_the_change(harness: Harness) -> None:
    """Source: CLAUDE.md "Human-in-the-loop" (before/after report). After v1 is exported, the
    return is reopened and one figure edited; the next dry run's report compares with the exported
    v1 and lists only that figure."""
    firm, return_id = india_draft(harness)
    v1, run1, _ = to_approved(harness, firm, return_id)
    ok(export(harness, firm.manager, return_id, v1, run1), 201, "export v1")
    ok(reopen(harness, firm.preparer, return_id, "sales return received"), 200, "reopen")
    v2 = ok(
        edit(
            harness,
            firm.preparer,
            return_id,
            v1,
            [{"field": "3.1(c).taxable_value", "amount": "16000.00", "note": "sales return"}],
        ),
        200,
        "edit",
    )["version"]
    report = dry_run(harness, firm.preparer, return_id, v2)["report"]
    assert report["before"]["exported_version"] == v1
    assert report["changes"] == [{"field": "3.1(c).taxable_value", "before": "16500.00", "after": "16000.00"}]


def test_execute_is_an_export_not_a_submission(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """Source: CLAUDE.md "Architecture" (portal filing is export-only until an approved API route
    exists) and non-negotiable 7. The export makes no outbound call, says ``submitted_to_portal:
    false``, and the API offers no route that files, lodges or submits a return to a portal."""
    firm, return_id = india_draft(harness)
    version, run, _ = to_approved(harness, firm, return_id)

    def no_network(*_a: Any, **_k: Any) -> None:
        raise AssertionError("execute must not contact any portal")

    # Real network transports only: the TestClient uses its own in-process transport.
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
    record = ok(export(harness, firm.manager, return_id, version, run), 201, "export")
    monkeypatch.undo()
    assert record["format"] == "json"
    paths = harness.api.get("/api/openapi.json").json()["paths"]
    segments = {seg for p in paths if p.startswith("/api/returns") for seg in p.split("/")}
    assert segments.isdisjoint({"file", "filing", "lodge", "lodgement", "submit", "gstn", "ato"})


@pytest.mark.parametrize("role", ["viewer", "client"])
def test_readers_cannot_run_workflow_steps(harness: Harness, role: str) -> None:
    """Source: CLAUDE.md roles (viewer reads; client uploads and confirms). Dry run, review, edit
    and export are 403 for a viewer and a client user."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    ingest_in(harness, firm)
    return_id = return_id_of(
        request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    )
    version = get_return(harness, firm.preparer, return_id)["version"]
    actor = getattr(firm, role)
    assert post(harness, actor, return_id, "dry-run", {"version": version}).status_code == 403
    fig = [{"field": "3.1(e).taxable_value", "amount": "1.00", "note": "x"}]
    assert edit(harness, actor, return_id, version, fig).status_code == 403
    run = dry_run(harness, firm.preparer, return_id, version)
    assert (
        post(
            harness, actor, return_id, "request-review", {"version": version, "dry_run_id": run["dry_run_id"]}
        ).status_code
        == 403
    )
