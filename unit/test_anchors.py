"""Anchors of the audit log: the hash in an export record, and the check against one (ISS-0096). The rule is in
tests/canaries/test_audit_anchor.py; here: which export has which hash, whose anchors count, how the log is read,
what a hash covers, and what becomes of an entry that Lodgr cannot have written (ISS-0132)."""

from __future__ import annotations

import json
import tracemalloc
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import DBAPIError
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


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def log(request: pytest.FixtureRequest) -> sessionmaker[Session]:
    """An empty log, on a fresh SQLite file or on the scratch PostgreSQL database."""
    if request.param == "postgres":
        return request.getfixturevalue("pg").factory
    return request.getfixturevalue("factory")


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
            "action": "return.exported",
            "subject": "s",
        }
        data = {"n": i, "text": "x" * 4000}
        hash_ = audit.compute_hash(prev, **said, data=data)
        rows.append(said | {"data": data, "prev_hash": prev, "hash": hash_})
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


def test_two_exports_do_not_tell_what_was_between_them(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    approved: Approved,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The log is one chain for all firms. If the answers said all that is in the second export's event, a firm could
    compute that event's hash from the first one's. If it fits, nobody wrote to the log in between; otherwise another
    firm did, and a guess what can be tested in the same way (ISS-0034)."""
    caplog.set_level("DEBUG")
    first, second = (
        _export(flow, approved.manager, approved.version, approved.run, f) for f in ("json", "csv")
    )
    with factory() as s:
        exported = select(AuditEvent).where(AuditEvent.action == "return.exported").order_by(AuditEvent.seq)
        before, event = s.scalars(exported)
    assert (before.hash, event.hash) == (first.json()["audit_hash"], second.json()["audit_hash"])
    assert event.prev_hash == before.hash  # as nobody did
    said = first.text + second.text + json.dumps(flow.get()) + caplog.text
    known = {name: value for name, value in event.data.items() if value in said}
    # The time to the microsecond as well: a firm that knows it only roughly tries some ten thousand.
    same = {k: getattr(event, k) for k in ("tenant_id", "at", "actor", "action", "subject")}
    assert audit.compute_hash(before.hash, **same, data=event.data) == event.hash
    assert audit.compute_hash(before.hash, **same, data=known) != event.hash
    assert event.data.keys() - known.keys() == {"salt"}
    assert len(event.data["salt"]) == 32 and event.data["salt"] != before.data["salt"]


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


def test_only_the_firms_own_exports_are_anchors(api: TestClient, factory: sessionmaker[Session]) -> None:
    """The hash of another event of the firm is shown nowhere. A yes would confirm a guess of it, and with it a guess
    of the event before, which may be another firm's."""
    with factory.begin() as s:
        own = audit.append(s, tenant_id="firm-a", actor="u", action="return.exported", subject="s").hash
        other = audit.append(s, tenant_id="firm-b", actor="u", action="return.exported", subject="s").hash
        guess = audit.append(s, tenant_id="firm-a", actor="u", action="token.issued", subject="s").hash
    plain = {"ok": True, "events": 2}
    assert api.get(VERIFY, headers=A).json() == plain
    anchors = {own: True, own.upper(): True, other: False, guess: False, "0" * 64: False}
    for anchor, found in anchors.items():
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
    """3,500 events of 4 KB: sound, with no more than two parts of 1,000 in memory at once, and what belongs to them;
    then with event 2,400 changed."""
    _long_log(factory, 3500)
    compute, computed = audit.compute_hash, []

    def counting(prev: str, **event: Any) -> str:
        computed.append(event["data"]["n"])
        return compute(prev, **event)

    monkeypatch.setattr(audit, "compute_hash", counting)
    with factory() as s:
        tracemalloc.start()
        try:
            report = audit.verify(s)
            _, most = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert (report.ok, report.events, computed) == (True, 3500, list(range(3500)))
        assert most < 3 * 1000 * 4000  # all at once: over 16 MB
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


def test_a_hash_covers_every_field(log: sessionmaker[Session]) -> None:
    """Each field of one entry is changed by hand in turn, and no hash: not ``ok``, though a later anchor is found."""
    changes: dict[str, Any] = {
        "tenant_id": "firm-b",
        "at": "2026-01-01T00:00:00.000000+00:00",
        "actor": "another",
        "action": "another",
        "subject": "another",
        "data": {"flags": ["another"]},
    }
    assert {*changes, "seq", "prev_hash", "hash"} == set(AuditEvent.__table__.columns.keys())
    with log.begin() as s:
        _unlock(s)
        said: dict[str, Any] = {"actor": "u", "subject": "s", "data": {"flags": ["f"]}}
        _, entry, last = [
            audit.append(s, tenant_id="firm-a", action="return.exported", **said) for _ in range(3)
        ]
        seq, anchor = entry.seq, last.hash
    for field, value in changes.items():
        with log() as s:  # never committed, so each change is the only one
            s.execute(update(AuditEvent).where(AuditEvent.seq == seq).values({field: value}))
            report = audit.verify_for_firm(s, "firm-a", anchor)
            assert (report.ok, report.anchor_found) == (False, True), field
    with log() as s:
        assert audit.verify_for_firm(s, "firm-a", anchor) == audit.FirmChainReport(True, 3, True)


def test_a_log_from_before_still_verifies(log: sessionmaker[Session]) -> None:
    """Firms keep anchors for years. If hashes were computed in another way, every log and every anchor from before would
    look tampered with: another formula may only be for new entries. Each text here is what its hash covers, after
    the hash before it, worked out without Lodgr: ``printf %s%s "$before" "$text" | shasum -a 256``."""
    written = [
        (
            '{"action":"client.profile_set","actor":"u1","at":"2026-10-01T04:30:00.000001+00:00",'
            '"data":{"profile":{"branches":["Pune","Köln"],"closed":null,"employees":12,"gst_registered":true,'
            r'"tally_bank_ledger":"बैंक \"März\" 😀"}},"subject":"c1","tenant_id":"firm-a"}',
            "25048643602c0906058f5d4fa3979fb1eac205eaf93e9056f6e11d2318f3c6ba",
        ),
        (
            '{"action":"token.issued","actor":"system","at":"2026-10-01T04:30:01.000000+00:00",'
            '"data":{},"subject":"t1","tenant_id":"firm-b"}',
            "129062bfe067dcef2dd6000fd96bbaf5592508cf9b5f6ac9db18ec7b49e2ef9f",
        ),
        (
            '{"action":"return.exported","actor":"u1","at":"2026-10-01T04:31:00.250000+00:00",'
            '"data":{"export_id":"e1","format":"json","version":"v1"},"subject":"r1","tenant_id":"firm-a"}',
            "86212bb3b6092d9745f498ef2a122ed763996f57f66183d279f25917e6f2ce50",
        ),
    ]
    before, rows = "0" * 64, []
    for entry, hash_ in written:
        rows.append(json.loads(entry) | {"prev_hash": before, "hash": hash_})
        before = hash_
    with log.begin() as s:
        s.execute(insert(AuditEvent), rows)
    with log() as s:
        assert audit.verify_for_firm(s, "firm-a", before) == audit.FirmChainReport(True, 2, True)


# -- what Lodgr cannot have written (ISS-0132) ------------------------------------------------------

AS_WRITTEN: dict[str, Any] = {"role": "partner", "flags": [{"code": "f"}]}
TWICE = {
    "another value first": '{"role": "preparer", "role": "partner", "flags": [{"code": "f"}]}',
    "another value last": '{"role": "partner", "flags": [{"code": "f"}], "role": "preparer"}',
    "the same value": '{"role": "partner", "role": "partner", "flags": [{"code": "f"}]}',
    "the name written otherwise": r'{"r\u006fle": "preparer", "role": "partner", "flags": [{"code": "f"}]}',
    "deep inside": '{"role": "partner", "flags": [{"code": "another", "code": "f"}]}',
}
UNREADABLE = {
    "half of a character": r'{"role": "partner", "flags": [{"code": "\ud800"}]}',
    "half of a character in a name": r'{"role": "partner", "flags": [{"code": "f"}], "\udfff": 1}',
    "5,000 digits": '{"role": "partner", "flags": [{"code": "f"}], "n": ' + "9" * 5000 + "}",
    "lists in lists": '{"role": "partner", "flags": ' + "[" * 15_000 + "]" * 15_000 + "}",
}
NOT_BY_LODGR = TWICE | UNREADABLE


def _write(s: Session, seq: int, data: str) -> None:
    """``data`` as the text of an entry, whatever it says."""
    value = ":data" if s.get_bind().dialect.name == "sqlite" else "CAST(:data AS json)"
    change = f"UPDATE audit_events SET data = {value} WHERE seq = :seq"  # noqa: S608
    s.execute(text(change), {"data": data, "seq": seq})


def _two_entries(s: Session, tenant_id: str = "firm-a") -> tuple[int, str]:
    """The number of the first one, whose data is ``AS_WRITTEN``, and the hash of the second, an export of firm-a."""
    _unlock(s)
    first = audit.append(
        s, tenant_id=tenant_id, actor="u", action="user.created", subject="s", data=AS_WRITTEN
    )
    last = audit.append(s, tenant_id="firm-a", actor="u", action="return.exported", subject="s")
    return first.seq, last.hash


@pytest.mark.parametrize("data", NOT_BY_LODGR.values(), ids=NOT_BY_LODGR)
def test_an_entry_that_lodgr_cannot_have_written_does_not_verify(
    log: sessionmaker[Session], data: str
) -> None:
    """The hash covers what an entry says. Of two values under one name Python takes the last; a person who reads the
    table sees both. An entry that cannot be read at all is an answer too, and no failure of the check."""
    with log.begin() as s:
        seq, anchor = _two_entries(s)
        assert audit.verify(s).ok
        _write(s, seq, data)
    with log() as s:
        report = audit.verify(s)
        found = (report.ok, report.first_bad_seq, report.reason)
        assert found == (False, seq, "event content does not match its hash")
        assert audit.verify_for_firm(s, "firm-a", anchor) == audit.FirmChainReport(False, 2, True)


def test_an_entry_verifies_however_its_json_is_laid_out(log: sessionmaker[Session]) -> None:
    """Spaces, the order of the names and the way a character is written say nothing, and a log may have been moved from
    one database to another."""
    with log.begin() as s:
        seq, anchor = _two_entries(s)
        _write(s, seq, '{\n "flags" : [ {"code":"\\u0066"} ],\t"role":"partner" }')
        assert audit.verify_for_firm(s, "firm-a", anchor) == audit.FirmChainReport(True, 2, True)


def test_sqlite_has_anything_in_any_column(factory: sessionmaker[Session]) -> None:
    """Not only text, and text that is not UTF-8."""
    columns = {*AuditEvent.__table__.columns.keys()} - {"seq"}
    with factory.begin() as s:
        seq, anchor = _two_entries(s)
    for column in sorted(columns):
        bytes_of_it = f"CAST({column} AS BLOB)"
        more = [f"CAST({bytes_of_it} || X'{added}' AS TEXT)" for added in ("00", "ff", "eda080")]
        for value in (bytes_of_it, *more, "X'ff00'", "CAST(X'ff' AS TEXT)", "''", "5.5", "'{'"):
            with factory() as s:  # never committed, so each change is the only one
                change = f"UPDATE audit_events SET {column} = {value} WHERE seq = {seq}"  # noqa: S608
                s.execute(text(change))
                report = audit.verify_for_firm(s, "firm-a", anchor)
                assert (report.ok, report.anchor_found) == (False, True), change
    with factory() as s:
        assert audit.verify(s).ok


def test_a_firm_is_not_told_what_is_wrong_with_another_firms_entry(
    api: TestClient, factory: sessionmaker[Session]
) -> None:
    """Whatever somebody did to it, the answer is the same (ISS-0034)."""
    with factory.begin() as s:
        seq, anchor = _two_entries(s, "firm-b")
    answers = set()
    for data in ('{"role": "changed"}', "{}", "[]", "5", "", *NOT_BY_LODGR.values(), json.dumps(AS_WRITTEN)):
        with factory.begin() as s:
            _write(s, seq, data)
            if data == json.dumps(AS_WRITTEN):  # and it is the link to the entry before that does not fit
                s.execute(text("UPDATE audit_events SET prev_hash = hash WHERE seq = :seq"), {"seq": seq})
        for params in ({}, {"anchor": anchor}):
            r = api.get(VERIFY, headers=A, params=params)
            answers.add((r.status_code, r.text))
    assert answers == {
        (200, '{"ok":false,"events":1}'),
        (200, '{"ok":false,"events":1,"anchor_found":true}'),
    }


def test_a_database_that_fails_is_no_answer_about_the_log(log: sessionmaker[Session]) -> None:
    """``ok`` false would say that somebody changed it."""
    with log() as s:
        _two_entries(s)
        s.execute(text("ALTER TABLE audit_events RENAME TO elsewhere"))
        with pytest.raises(DBAPIError):
            audit.verify(s)


def _check_a_return_opens(
    factory: sessionmaker[Session],
    client: TestClient,
    auth: dict[str, str],
    return_id: str,
    body: dict[str, str],
) -> None:
    """Two exports. Whatever becomes of the event of the first one, the return opens, the second one has its own hash,
    and there can be a third one. The first has its own or none."""
    exports = f"/api/returns/{return_id}/exports"
    first, second = (client.post(exports, headers=auth, json=body).json() for _ in range(2))
    with factory.begin() as s:
        _unlock(s)
        event = s.scalars(select(AuditEvent).where(AuditEvent.hash == first["audit_hash"])).one()
        seq, said = event.seq, json.dumps(event.data)[1:-1]

    def hashes(data: str) -> list[str | None]:
        with factory.begin() as s:
            _write(s, seq, data)
        r = client.get(f"/api/returns/{return_id}", headers=auth)
        assert r.status_code == 200, data[:200]
        checked = client.get(VERIFY, headers=auth, params={"anchor": second["audit_hash"]})
        assert (checked.status_code, checked.json()["ok"]) == (200, False), data[:200]
        return [export["audit_hash"] for export in r.json()["exports"]]

    for more in (r'"\ud800"', r'"\u0000"', "9" * 5000, "[" * 15_000 + "]" * 15_000, '{"a": 1, "a": 1}'):
        own, other = hashes(f'{{{said}, "more": {more}}}')
        assert own in (first["audit_hash"], None) and other == second["audit_hash"], more[:20]
    lost = [None, second["audit_hash"]]
    for data in ("[]", "5", "null", '"export_id"', "{}", '{"export_id": null}', '{"export_id": ["x"]}'):
        assert hashes(data) == lost, data
    # Two ids in one event: PostgreSQL took the last one, SQLite the first.
    for both in (
        f'"export_id": "{second["export_id"]}", {said}',
        f'{said}, "export_id": "{second["export_id"]}"',
    ):
        assert hashes(f"{{{both}}}") == lost
    third = client.post(exports, headers=auth, json=body)
    assert (third.status_code, len(third.json()["audit_hash"])) == (201, 64)


def test_a_return_opens_whatever_an_event_of_it_says(
    flow: Flow,  # noqa: F811
    factory: sessionmaker[Session],
    approved: Approved,  # noqa: F811
) -> None:
    body = {"version": approved.version, "dry_run_id": approved.run, "format": "json"}
    _check_a_return_opens(factory, flow.api, approved.manager, flow.return_id, body)


@pytest.mark.postgres
def test_a_return_opens_whatever_an_event_of_it_says_on_postgres(
    pg: PG,  # noqa: F811
    team: dict[str, str],  # noqa: F811
) -> None:
    version, run = pg.approved(team["return"], team["preparer"], team["manager"])
    client, manager = TestClient(create_app(pg.settings)), _auth(pg.factory, team["manager"])
    body = {"version": version, "dry_run_id": run, "format": "json"}
    _check_a_return_opens(pg.factory, client, manager, team["return"], body)
