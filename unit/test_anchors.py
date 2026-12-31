"""Anchors of the audit log: the hash in an export record, and the check against one (ISS-0096). The rule is in
tests/canaries/test_audit_anchor.py; here: which export has which hash, whose anchors count, and how the log is read."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text
from sqlalchemy.orm import Session, sessionmaker
from test_returns_postgres import PG, pg, team  # noqa: F401 - fixtures
from test_returns_workflow import (  # noqa: F401 - ``approved``, ``flow`` and ``form`` are fixtures
    Approved,
    Flow,
    _auth,
    _export,
    _user,
    approved,
    flow,
    form,
)

from app import audit
from app.api import create_app
from app.identity import Role
from app.models import AuditEvent

VERIFY = "/api/audit/verify"
A = {"X-Lodgr-Tenant": "firm-a"}


def _exports(factory: sessionmaker[Session]) -> list[str]:
    """The hash of every export's event, oldest first."""
    exported = select(AuditEvent.hash).where(AuditEvent.action == "return.exported").order_by(AuditEvent.seq)
    with factory() as s:
        return list(s.scalars(exported))


def _unlock(s: Session) -> None:
    """What only somebody with access to the database can do."""
    if s.get_bind().dialect.name == "sqlite":
        for op in ("update", "delete"):
            s.execute(text(f"DROP TRIGGER audit_events_no_{op}"))
    else:
        s.execute(text("ALTER TABLE audit_events DISABLE TRIGGER USER"))


def _long_log(factory: sessionmaker[Session], events: int) -> None:
    prev, rows = audit.GENESIS, []
    for i in range(events):
        said: dict[str, Any] = {
            "tenant_id": "firm-a",
            "at": f"t{i}",
            "actor": "u",
            "action": "x",
            "subject": "s",
        }
        hash_ = audit.compute_hash(prev, **said, data={"n": i})
        rows.append(said | {"data": {"n": i}, "prev_hash": prev, "hash": hash_})
        prev = hash_
    with factory.begin() as s:
        s.execute(insert(AuditEvent), rows)


def test_each_export_has_the_hash_of_its_own_event(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    approved: Approved,  # noqa: F811
) -> None:
    answers = [
        _export(flow, approved.manager, approved.version, approved.run, f) for f in ("json", "csv", "json")
    ]
    records = [r.json() for r in answers]
    assert [r["audit_hash"] for r in records] == _exports(factory)
    assert len({r["audit_hash"] for r in records}) == 3
    assert flow.get()["exports"] == records


def test_an_export_whose_event_is_gone_has_no_hash(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    approved: Approved,  # noqa: F811
) -> None:
    """Unknown is null, never the hash of another event."""
    first = _export(flow, approved.manager, approved.version, approved.run).json()
    _export(flow, approved.manager, approved.version, approved.run, "csv")
    with factory.begin() as s:
        _unlock(s)
        s.execute(text("DELETE FROM audit_events WHERE seq = (SELECT max(seq) FROM audit_events)"))
    assert [r["audit_hash"] for r in flow.get()["exports"]] == [first["audit_hash"], None]


def test_an_anchor_is_any_event_of_the_firm_itself(api: TestClient, factory: sessionmaker[Session]) -> None:
    with factory.begin() as s:
        own = audit.append(s, tenant_id="firm-a", actor="u", action="x", subject="s").hash
        other = audit.append(s, tenant_id="firm-b", actor="u", action="x", subject="s").hash
    plain = {"ok": True, "events": 1}
    assert api.get(VERIFY, headers=A).json() == plain
    for anchor, found in ((own, True), (own.upper(), True), (other, False), ("0" * 64, False)):
        r = api.get(VERIFY, headers=A, params={"anchor": anchor})
        assert r.json() == plain | {"ok": found, "anchor_found": found}
    for no_hash in ("", own[:-1], own + "0", own + "\n", " " + own, "g" * 64, "\x00" * 64):
        assert api.get(VERIFY, headers=A, params={"anchor": no_hash}).status_code == 422, no_hash


def test_only_who_may_verify_may_ask_for_an_anchor(api: TestClient, factory: sessionmaker[Session]) -> None:
    params = {"anchor": "0" * 64}
    assert api.get(VERIFY, params=params).status_code == 401
    preparer = _auth(factory, _user(factory, Role.PREPARER))
    assert api.get(VERIFY, headers=preparer, params=params).status_code == 403


def _check_long_log(factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch) -> None:
    """3,500 events: sound, with no more than two parts of 1,000 in memory at once; then with event 2,400 changed."""
    _long_log(factory, 3500)
    compute, held = audit.compute_hash, []

    def counting(prev: str, **event: Any) -> str:
        held.append(len(s.identity_map))
        return compute(prev, **event)

    monkeypatch.setattr(audit, "compute_hash", counting)
    with factory() as s:
        report = audit.verify(s)
        assert (report.ok, report.events, len(held)) == (True, 3500, 3500)
        assert max(held) <= 2000
    with factory.begin() as s:
        _unlock(s)
        s.execute(text("UPDATE audit_events SET actor = 'someone else' WHERE seq = 2400"))
    with factory() as s:
        anchor = s.scalar(select(AuditEvent.hash).where(AuditEvent.seq == 3400))
        assert anchor is not None
        report = audit.verify(s)
        assert (report.ok, report.first_bad_seq) == (False, 2400)
        # Stopped in the middle of the log, the same transaction goes on.
        assert audit.verify_for_firm(s, "firm-a", anchor) == audit.FirmChainReport(False, 3500, True)


def test_a_long_log_is_read_in_parts(factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch) -> None:
    _check_long_log(factory, monkeypatch)


@pytest.mark.postgres
def test_a_long_log_is_read_in_parts_on_postgres(
    pg: PG,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _check_long_log(pg.factory, monkeypatch)


@pytest.mark.postgres
def test_anchors_on_postgres(pg: PG, team: dict[str, str]) -> None:  # noqa: F811
    """The hash in the record comes out of the event's JSON, which each database reads in its own way."""
    version, run = pg.approved(team["return"], team["preparer"], team["manager"])
    client, manager = TestClient(create_app(pg.settings)), _auth(pg.factory, team["manager"])
    body = {"version": version, "dry_run_id": run, "format": "json"}
    r = client.post(f"/api/returns/{team['return']}/exports", headers=manager, json=body)
    assert [r.json()["audit_hash"]] == _exports(pg.factory)
    answer = client.get(VERIFY, headers=manager, params={"anchor": r.json()["audit_hash"]}).json()
    assert (answer["ok"], answer["anchor_found"]) == (True, True)
    with pg.factory.begin() as s:
        _unlock(s)
        s.execute(text("DELETE FROM audit_events WHERE action = 'return.exported'"))
    answer = client.get(VERIFY, headers=manager, params={"anchor": r.json()["audit_hash"]}).json()
    assert (answer["ok"], answer["anchor_found"]) == (False, False)
