"""Two people who set the profile of one client at the same moment, on real PostgreSQL (ISS-0100). They overlap for certain
(test_identity_postgres's harness): the first has written and is not through yet when the second runs into its lock.

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from sqlalchemy import select
from test_identity_postgres import Firm, firm  # noqa: F401 - ``firm`` is a fixture
from test_returns_postgres import Racer, _race

from app.models import AuditEvent, ClientProfile
from app.returns import service

pytestmark = pytest.mark.postgres

QRMP, NONE = {"gst_registered": True, "gst_scheme": "qrmp"}, {"gst_registered": False}


def _put(f: Firm, who: str, profile: dict[str, Any], race: str | None = None) -> httpx.Response:
    return f.request(who, "PUT", "/api/clients/a-client/profile", {"profile": profile}, race)


def _both_are_answered_and_the_later_one_stays(
    f: Firm, earlier: dict[str, Any], later: dict[str, Any]
) -> None:
    f.gates.add("A:held")
    first = Racer("A", lambda: _put(f, "preparer", earlier, race="A:held"))
    second = _race(f.pg, first, "A:held", lambda: _put(f, "manager", later))
    for answer, profile in ((first.value, earlier), (second.value, later)):
        assert answer.status_code == 200, answer.text
        assert answer.json() == {"client_id": "a-client", "profile": profile}
    with f.pg.factory() as s:
        assert [p.facts for p in s.scalars(select(ClientProfile))] == [later]
        events = s.scalars(
            select(AuditEvent).where(AuditEvent.action == "client.profile_set").order_by(AuditEvent.seq)
        )
        assert [(e.actor, e.data["profile"]) for e in events][-2:] == [
            (f.ids["preparer"], earlier),
            (f.ids["manager"], later),
        ]
    f.pg.chain_ok()


def test_two_first_profiles_at_the_same_moment_are_both_answered(firm: Firm) -> None:  # noqa: F811
    """PUT replaces the whole profile, so the second waits and replaces what the first has stored."""
    _both_are_answered_and_the_later_one_stays(firm, QRMP, NONE)


def test_a_profile_that_is_sent_again_while_another_replaces_it_stays(firm: Firm) -> None:  # noqa: F811
    """If the second looked before the first was through, it would find what it sends and store nothing."""
    assert _put(firm, "preparer", NONE).status_code == 200
    _both_are_answered_and_the_later_one_stays(firm, QRMP, NONE)


def test_a_first_profile_waits_for_a_draft_of_the_client_with_nothing_in_hand(
    firm: Firm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The draft holds the client and is about to write in the audit log. If the profile had that already while it waits
    for the client, each would wait for the other."""
    f = firm
    checked = service._preparer_or_refusal

    def pause_then_check(*args: Any) -> Any:  # the client is locked when record_draft asks
        f.gates.here("client")
        return checked(*args)

    monkeypatch.setattr(service, "_preparer_or_refusal", pause_then_check)
    task_id = f.pg.queue_draft(f.ids["preparer"])
    f.gates.add("A:compute")
    drafting = Racer("A", lambda: f.pg.run_draft())
    f.gates.reached("A:compute")  # past the first check, which is not the one meant here
    f.gates.add("A:client")
    f.gates.go("A:compute")
    answer = _race(f.pg, drafting, "A:client", lambda: _put(f, "manager", QRMP)).value
    assert answer.status_code == 200, answer.text
    task = f.pg.task(task_id)
    assert (task.status, task.attempts) == ("done", 1), task.error
    assert f.pg.actions("return.drafted", "client.profile_set") == ["return.drafted", "client.profile_set"]
    f.pg.chain_ok()
