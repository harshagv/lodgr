"""M0 contract: the task queue accepts exactly the declared task types, rejects everything else,
production refuses to start, and every connector refuses in production.

Source: CLAUDE.md, "Milestones" (M0: app accepts every agent's task type), "Conventions decided at
M0" (production is refused at M0) and non-negotiable 7 (unverified connectors refuse rather than
simulate success). Task types and payload schemas: app/task_types.py.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.api import StartupRefused, create_app
from app.connectors import CONNECTORS, Connector, ConnectorNotVerified
from app.schemas import Outcome
from app.task_types import TASK_TYPES
from tests.acceptance_support import ROOT, Harness, make_settings

FIRM = "firm-contract"
CLIENT = "contract-client"

VALID: dict[str, dict[str, Any]] = {
    "health_check.requested": {"jurisdiction": "in", "identifiers": ["29ZZZCH2101A1ZO"]},
    "document.received": {
        "client_id": CLIENT,
        "source": "portal",
        "filename": "bank-statement-sep-2026.pdf",
        "content_type": "application/pdf",
        "sha256": "0" * 64,
    },
    "document.classified": {"client_id": CLIENT, "document_id": "doc-1", "doc_type": "bank_statement"},
    "reconcile.requested": {
        "client_id": CLIENT,
        "kind": "gstr2b_itc",
        "period_start": "2026-07-01",
        "period_end": "2026-09-30",
    },
    "return.draft_requested": {
        "client_id": CLIENT,
        "jurisdiction": "in",
        "form": "GSTR-3B",
        "period_start": "2026-09-01",
        "period_end": "2026-09-30",
    },
    "calendar.build_requested": {"client_id": CLIENT, "as_of": "2026-12-20", "horizon_days": 45},
    "digest.requested": {"as_of": "2026-12-20"},
    "notice.received": {"client_id": CLIENT, "document_id": "doc-2"},
    "engagement.prepare_requested": {
        "client_id": CLIENT,
        "engagement": "tax_audit_3cd",
        "period_start": "2025-04-01",
        "period_end": "2026-03-31",
    },
    "practice.report_requested": {"report": "wip", "period_start": "2026-11-01", "period_end": "2026-11-30"},
}

INVALID: list[tuple[str, dict[str, Any]]] = [
    ("reconcile.requested", {**VALID["reconcile.requested"], "period_end": "2026-06-30"}),
    ("digest.requested", {"as_of": "2026-12-20", "surprise": 1}),
    ("digest.requested", {"as_of": "not-a-date"}),
    ("digest.requested", {}),
    ("health_check.requested", {"jurisdiction": "in", "identifiers": []}),
    ("health_check.requested", {"jurisdiction": "in", "identifiers": ["29ZZZCH2101A1ZO"] * 1001}),
    ("health_check.requested", {"jurisdiction": "uk", "identifiers": ["29ZZZCH2101A1ZO"]}),
    ("calendar.build_requested", {**VALID["calendar.build_requested"], "horizon_days": 0}),
    ("calendar.build_requested", {**VALID["calendar.build_requested"], "horizon_days": 401}),
    ("document.received", {**VALID["document.received"], "sha256": "not-a-hash"}),
    ("document.classified", {**VALID["document.classified"], "doc_type": "selfie"}),
]

PRODUCTION_ENV = {
    "LODGR_MODE": "production",
    "DATABASE_URL": "postgresql+psycopg://lodgr@127.0.0.1:1/lodgr",
    "LODGR_SECRET_KEY": "p" * 48,
    "LODGR_MODEL_PROVIDER": "none",
}


@pytest.fixture
def contract(harness: Harness) -> Harness:
    harness.seed_tenant(FIRM, "Contract-test firm")
    harness.seed_client(FIRM, CLIENT, "Contract client", "in", "29ZZZCH2101A1ZO")
    return harness


def test_sample_payloads_cover_every_task_type() -> None:
    """Source: app/task_types.py (TASK_TYPES). Keeps this file in step with the queue contract."""
    assert set(VALID) == set(TASK_TYPES)


@pytest.mark.parametrize("task_type", sorted(TASK_TYPES))
def test_every_task_type_is_accepted_and_completes(contract: Harness, task_type: str) -> None:
    """Source: CLAUDE.md M0 (app accepts every agent's task type). The task is queued for the
    declared agent, and the worker finishes it with a schema-valid outcome and a summary."""
    r = contract.submit(FIRM, task_type, VALID[task_type])
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "queued"
    assert body["agent"] == TASK_TYPES[task_type].agent
    assert body["tenant_id"] == FIRM
    contract.drain()
    task = contract.task(FIRM, body["id"])
    assert task["status"] == "done", task["error"]
    assert task["outcome"] in {o.value for o in Outcome}
    assert task["summary"]


def test_unknown_task_type_is_rejected(contract: Harness) -> None:
    """Source: CLAUDE.md (agents talk only through typed tasks); app/task_types.py."""
    for task_type in ("return.file", "calendar.build", ""):
        r = contract.submit(FIRM, task_type, {})
        assert r.status_code == 422, task_type


@pytest.mark.parametrize(
    ("task_type", "payload"), INVALID, ids=[f"{t}-{i}" for i, (t, _) in enumerate(INVALID)]
)
def test_invalid_payload_is_rejected(contract: Harness, task_type: str, payload: dict[str, Any]) -> None:
    """Source: app/task_types.py payload schemas (extra fields forbidden, ordered periods, 1-1000
    identifiers, horizon 1-400 days)."""
    r = contract.submit(FIRM, task_type, payload)
    assert r.status_code == 422, r.text


def test_task_for_unknown_client_is_rejected(contract: Harness) -> None:
    """Source: CLAUDE.md (per-client tenancy). A client id that does not exist is 404, not queued."""
    payload = {**VALID["calendar.build_requested"], "client_id": "no-such-client"}
    assert contract.submit(FIRM, "calendar.build_requested", payload).status_code == 404


def test_task_types_endpoint_lists_exactly_the_contract(contract: Harness) -> None:
    """Source: app/task_types.py. GET /api/task-types publishes every type with its agent."""
    listed = contract.api.get("/api/task-types").json()
    assert {name: t["agent"] for name, t in listed.items()} == {n: s.agent for n, s in TASK_TYPES.items()}


def test_production_mode_refuses_to_start(tmp_path: Path) -> None:
    """Source: CLAUDE.md "Production is refused at M0" (no authentication, roles or sign-off gates)."""
    settings = make_settings(tmp_path, **PRODUCTION_ENV)
    with pytest.raises(StartupRefused):
        create_app(settings)


def test_check_config_fails_in_production(tmp_path: Path) -> None:
    """Source: CLAUDE.md "make check-config fails in production mode until authentication, roles
    and sign-off gates exist". Runs the CLI offline (it only reads settings)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("LODGR_") and k != "DATABASE_URL"}
    env.update(PRODUCTION_ENV)
    env["LODGR_PACKS_DIR"] = str(ROOT / "packs")
    proc = subprocess.run(
        [sys.executable, "-m", "app", "check-config"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode != 0
    assert "production mode is not available" in proc.stderr


@pytest.mark.parametrize("name", sorted(CONNECTORS))
def test_every_connector_refuses_in_production(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Source: CLAUDE.md non-negotiable 7 (connectors not verified against a live account refuse
    to act rather than simulate success). No connector is verified_live yet, so each must raise
    ConnectorNotVerified before any network call."""

    def no_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(f"connector {name} attempted a network call in production")

    monkeypatch.setattr(httpx, "get", no_network)
    settings = make_settings(tmp_path, **PRODUCTION_ENV)
    connector = Connector(name, settings)
    with pytest.raises(ConnectorNotVerified):
        connector.base_url()
    with pytest.raises(ConnectorNotVerified):
        connector.get_json("/anything")
