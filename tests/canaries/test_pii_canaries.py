"""Canaries: fake PAN, Aadhaar, TFN and bank numbers must never appear unmasked in the audit log,
log output or API-visible errors.

Source: CLAUDE.md "Human-in-the-loop and safety" (PAN, Aadhaar, TFN and bank numbers masked in the
UI and never sent to logs, alerts or model prompts) and "Canary tests" (fail the build if any
appears where it should not).

The canary values are synthetic: the PAN uses the ZZZ prefix; the Aadhaar and TFN carry valid
check digits (so the masker must recognise them) but are made-up numbers.

The audit log has no export endpoint yet, so the canary reads the test database file directly with
sqlite3, as a peer reviewer would read an exported log.
"""

from __future__ import annotations

import io
import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from typing import ClassVar

import pytest

from app.agents import AGENTS, Agent, AgentContext, AgentInfo
from app.agents.base import Access
from app.orchestrator import Orchestrator
from app.schemas import AgentResult, Outcome
from app.task_types import Payload
from tests.acceptance_support import Harness

FIRM = "firm-canary"
CLIENT = "canary-client"
PAN = "ZZZPK1234Q"
AADHAAR = "2345 6789 0124"
TFN = "876 543 210"
BANK = "001234567890"
PII_TEXT = f"PAN {PAN} Aadhaar {AADHAAR} TFN {TFN} A/c No. {BANK}"
# Every raw form that must never appear: as written and with separators removed.
RAW_FORMS = [PAN, AADHAAR, AADHAAR.replace(" ", ""), TFN, TFN.replace(" ", ""), BANK]


def leaks(text: str) -> list[str]:
    return [raw for raw in RAW_FORMS if raw in text]


class LeakyIntake(Agent):
    """Test double for the intake agent: fails with an error message full of canary values."""

    info: ClassVar[AgentInfo] = AgentInfo(
        name="intake",
        title="Intake (canary double)",
        job="Raises an error that quotes personal identifiers.",
        access=Access.MAILBOX_OR_UPLOAD,
        pricing="n/a",
        consumes=("document.received",),
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        raise RuntimeError(f"could not parse statement for {PII_TEXT}")


@pytest.fixture
def log_buffer() -> Iterator[io.StringIO]:
    """A root-logger handler attached before the app starts, like a deployment's log handler."""
    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    old_level = root.level
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    yield buffer
    root.removeHandler(handler)
    root.setLevel(old_level)


@pytest.fixture
def canary(log_buffer: io.StringIO, harness_factory: Callable[..., Harness]) -> Harness:
    del log_buffer  # requested first so the app's log masking is installed on its handler
    h = harness_factory()
    h.seed_tenant(FIRM, "Canary firm")
    h.seed_client(FIRM, CLIENT, "Canary client", "in", None)
    return h


def audit_text(h: Harness) -> str:
    path = h.settings.database_url.removeprefix("sqlite:///")
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT actor, action, subject, data FROM audit_events ORDER BY seq").fetchall()
    assert rows, "the audit log should have events for the task"
    return "\n".join(" ".join(str(col) for col in row) for row in rows)


def submit_document_with_pii(h: Harness) -> str:
    payload = {
        "client_id": CLIENT,
        "source": "email",
        "filename": f"Form16 {PAN} {AADHAAR} {TFN} A-c No. {BANK}.pdf",
        "content_type": "application/pdf",
        "sha256": "a" * 64,
    }
    r = h.submit(FIRM, "document.received", payload)
    assert r.status_code == 202, r.text
    return str(r.json()["id"])


class SummaryIntake(Agent):
    """Test double for the intake agent: succeeds with a human-readable summary that quotes the
    client's identifiers, as a real summary of a Form 16 or bank statement might."""

    info: ClassVar[AgentInfo] = AgentInfo(
        name="intake",
        title="Intake (canary double)",
        job="Returns a summary that quotes personal identifiers.",
        access=Access.MAILBOX_OR_UPLOAD,
        pricing="n/a",
        consumes=("document.received",),
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(outcome=Outcome.OK, summary=f"classified statement for {PII_TEXT}")


def run_with_leaky_agent(h: Harness, agent: Agent | None = None) -> None:
    worker = Orchestrator(
        h.factory, h.settings, agents={**AGENTS, "intake": agent or LeakyIntake()}, worker_id="canary"
    )
    assert worker.run_once() is not None


def test_pii_in_task_payload_never_reaches_audit_log_or_logs(
    canary: Harness, log_buffer: io.StringIO
) -> None:
    """Source: CLAUDE.md canary tests. A filename carrying PAN, Aadhaar, TFN and a bank number is
    queued and processed; neither the audit log nor the log output may contain them unmasked."""
    submit_document_with_pii(canary)
    canary.drain()
    assert leaks(audit_text(canary)) == []
    assert leaks(log_buffer.getvalue()) == []


def test_agent_error_with_pii_is_masked_in_audit_log_and_logs(
    canary: Harness, log_buffer: io.StringIO
) -> None:
    """Source: CLAUDE.md canary tests and audit trail. An agent failure quoting identifiers is
    recorded (audit: task.retry_scheduled; log: warning) only in masked form."""
    submit_document_with_pii(canary)
    run_with_leaky_agent(canary)
    text = audit_text(canary)
    assert "task.retry_scheduled" in text
    assert leaks(text) == []
    assert "could not parse statement" in log_buffer.getvalue(), "the failure should still be logged"
    assert leaks(log_buffer.getvalue()) == []


def test_agent_error_shown_through_the_api_is_masked(canary: Harness) -> None:
    """Source: CLAUDE.md data protection (PAN, Aadhaar, TFN and bank numbers masked in the UI).
    GET /api/tasks/{id} is what the UI shows; its ``error`` field must carry the masked text."""
    task_id = submit_document_with_pii(canary)
    run_with_leaky_agent(canary)
    task = canary.task(FIRM, task_id)
    assert task["error"], "the failed attempt should be visible"
    assert "could not parse statement" in task["error"]
    assert leaks(task["error"]) == []


def test_agent_summary_shown_through_the_api_is_masked_everywhere(canary: Harness) -> None:
    """Source: CLAUDE.md "Human-in-the-loop and safety", data protection (PAN, Aadhaar, TFN and bank
    numbers masked in the UI) and "Canary tests". An agent's summary quoting identifiers must not
    appear unmasked anywhere in GET /api/tasks/{id}, which is what the UI shows: neither in
    ``summary`` nor in the stored result's copy, ``result.summary``. ``result.data`` is excluded:
    whether structured data may carry identifiers is a pending human decision."""
    r = canary.submit(
        FIRM,
        "document.received",
        {
            "client_id": CLIENT,
            "source": "email",
            "filename": "form16.pdf",
            "content_type": "application/pdf",
            "sha256": "b" * 64,
        },
    )
    assert r.status_code == 202, r.text
    run_with_leaky_agent(canary, SummaryIntake())
    task = canary.task(FIRM, str(r.json()["id"]))
    assert task["status"] == "done" and task["outcome"] == "ok", task
    assert "classified statement for" in (task["summary"] or ""), "the summary should still be shown"
    fields = {k: v for k, v in task.items() if k != "result"}
    fields |= {f"result.{k}": v for k, v in (task["result"] or {}).items() if k != "data"}
    found = {name: leaks(json.dumps(value, ensure_ascii=False)) for name, value in fields.items()}
    assert {name: raw for name, raw in found.items() if raw} == {}, "unmasked identifiers, by field"
