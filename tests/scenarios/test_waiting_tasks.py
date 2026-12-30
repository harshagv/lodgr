"""A firm sees that its tasks wait and for how long, so also when no worker is taking them (ISS-0079).

Sources: ISS-0079; CLAUDE.md non-negotiable 5 (say what is not known, never let it look like nothing) and "Data protection"
(tenancy). Golden: in-gstr3b-2026-09.

The rule. ``GET /api/queue`` -> 200 ``{"waiting", "oldest_waiting_since", "running"}``, about the tasks of the firm:

- ``waiting``: how many a worker could take now and none has taken. A task that failed and is tried again later (some 30 seconds)
  does not wait for a worker until then.
- ``oldest_waiting_since``: since when the first of them could have been taken (ISO 8601 UTC), null when none waits.
- ``running``: how many a worker is at work on. One that a worker took and did not finish within its lease (ten minutes)
  counts as waiting again, from the end of the lease: that worker is gone.

It says no more than that. One worker does one task at a time and a Health Check may take nine minutes, so a wait is no proof
that no worker runs, and the answer does not claim it. What to look for is a wait that grows while nothing is ``running``.

For the firm's staff in any role; a client user is 403, no valid token 401. No ids, and nothing that depends on another firm:
that others wait as well is not said. ``/healthz`` stays as it is: it says whether the API answers, and needs no login.

Not testable without waiting ten minutes: a lease that ended.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.orchestrator import Orchestrator
from tests.acceptance_support import Harness
from tests.m3_support import (
    IN_DATASET,
    PEOPLE_IN,
    UTC_TS,
    Actor,
    Firm,
    bootstrap_partner,
    draft_payload,
    during,
    ok,
    seed_firm,
    submit_as,
    task_as,
)

NOTHING = {"waiting": 0, "oldest_waiting_since": None, "running": 0}


def _queue(h: Harness, who: Actor) -> dict[str, Any]:
    return ok(h.api.get("/api/queue", headers=who.auth), 200, "GET /api/queue")


def _submit(h: Harness, firm: Firm) -> str:
    payload = draft_payload(firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    return str(ok(submit_as(h, firm.preparer, "return.draft_requested", payload), 202, "submit")["id"])


def _since(queue: dict[str, Any]) -> datetime:
    stamp = queue["oldest_waiting_since"]
    assert isinstance(stamp, str) and UTC_TS.match(stamp), stamp
    return datetime.fromisoformat(stamp)


def test_a_firm_sees_that_its_tasks_are_not_being_worked_on(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0079. Two tasks are submitted and no worker runs: both wait, since the first was
    submitted. A worker takes one: that one is running and the other waits, since it was submitted. When both are done
    nothing waits."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    assert _queue(harness, firm.viewer) == NOTHING
    start = datetime.now(UTC)
    first = _submit(harness, firm)
    between = datetime.now(UTC)
    second = _submit(harness, firm)
    end = datetime.now(UTC)
    idle = _queue(harness, firm.viewer)
    assert idle == {"waiting": 2, "oldest_waiting_since": idle["oldest_waiting_since"], "running": 0}
    assert start <= _since(idle) <= between
    assert task_as(harness, firm.preparer, first)["status"] == "queued"

    seen: list[dict[str, Any]] = []
    agents = during("returns_prep", lambda: seen.append(_queue(harness, firm.viewer)))
    worker = Orchestrator(harness.factory, harness.settings, agents=agents)
    assert [worker.run_once(), worker.run_once(), worker.run_once()] == [first, second, None]
    assert [(q["waiting"], q["running"]) for q in seen] == [(1, 1), (0, 1)]
    assert between <= _since(seen[0]) <= end
    assert seen[1]["oldest_waiting_since"] is None
    assert _queue(harness, firm.viewer) == NOTHING


def test_what_a_firm_sees_of_the_queue_is_its_own(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: ISS-0079; CLAUDE.md "Data protection". One firm's task waits. Every role of its staff
    sees that; its client user may not ask, and another firm sees an empty queue. The task then fails at the first try: it is
    tried again later, so it does not wait for a worker now."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    harness.seed_tenant("firm-other-in", "Another CA firm on the same deployment (synthetic)")
    stranger = bootstrap_partner(harness, "firm-other-in", PEOPLE_IN["partner"])
    task_id = _submit(harness, firm)
    staff = (firm.partner, firm.manager, firm.preparer, firm.article, firm.viewer)
    assert [_queue(harness, who)["waiting"] for who in staff] == [1] * len(staff)
    assert _queue(harness, stranger) == NOTHING
    assert harness.api.get("/api/queue", headers=firm.client.auth).status_code == 403
    assert harness.api.get("/api/queue").status_code == 401

    def fails() -> None:
        raise RuntimeError("the agent failed")

    agents = during("returns_prep", fails)
    assert Orchestrator(harness.factory, harness.settings, agents=agents).run_once() == task_id
    task = task_as(harness, firm.preparer, task_id)
    assert (task["status"], task["attempts"]) == ("queued", 1)
    assert _queue(harness, firm.partner) == NOTHING
