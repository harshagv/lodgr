"""A firm can keep an anchor of the audit log and see later whether the log still goes back to it (ISS-0096), and whether an
export is what the log says of it (ISS-0132).

Sources: CLAUDE.md "Audit trail" ("hash-chained, append-only log ... Exportable for peer review and quality-control
reviews"); app/audit.py ("Removing the newest rows is only detectable against an exported anchor (the last hash)"); ISS-0096;
ISS-0132.
Golden: in-gstr3b-2026-09.

The rule:

1. **What an export carries.** Every export record of a return (the answer to ``POST .../exports`` and each entry of ``exports``)
   has ``audit_hash``: the hash of its own event ``return.exported`` in the audit log, 64 hex digits. That hash covers the event
   and every event before it, of whatever firm. An export from before this was built shows it as well: its event is in the log.
   It is in the record only. The file, the dry run, the version and the approval are what they were.
2. **How a firm checks.** ``GET /api/audit/verify?anchor=<hash>`` answers as without it, and says ``anchor_found``: whether the
   log still has the event of an export of the firm with that hash. ``ok`` is then true only if the chain is sound **and** the
   anchor was found. Without ``anchor`` the answer is what it was, and has no such key. Anything but 64 hex digits is 422.
   **It reads the whole log when it is asked** (ISS-0133; Team 1, 2027-01-02), and never gives the result of an earlier check. Whoever asks wants to know
   about now, perhaps with an anchor copied an hour ago. An earlier result says nothing of a change since, nor of that anchor; and it would
   be one more line in the same database, which whoever changes the log can change as well.
3. **Any other hash,** another firm's or that of an event of the firm that is no export, gets the answer of one that nobody has. The
   log is one chain for all firms: a yes would confirm a guess of what another firm did just before that event (ISS-0034).
4. **What it shows, and what not.** A record reads its hash from the log as the log is when somebody asks. So an anchor vouches
   only from the moment it was copied out of Lodgr. A firm copies it when it exports, keeps it outside Lodgr, for example with
   the exported file, and keeps every one. A hash that is copied after the log was rewritten is found, and ``ok`` is true.
   - Found, and the chain is sound: nothing up to that export was changed or taken out since the anchor was copied. About the
     time before that it says nothing. An older anchor can, so a firm checks the older ones too.
   - Not found: the end of the log is gone from before that export on (somebody with access to the database, or an older backup
     that was put back), the log was written anew, or the event of that export itself was taken out. It can also be a hash
     that was copied wrongly.
   - Found, and ``ok`` is false: an event somewhere in the log does not fit, before that export or after it. The links show a
     change only if the hashes after it were not computed anew, and whoever can write to the database can do that.
   - After the newest anchor that a firm kept, events can be gone, changed or made up, also when ``ok`` is true, and no anchor
     says so. The case below asserts that for events that are gone: ``ok`` is no promise about events after the anchor.
5. **Whether an export is what the log says of it** (ISS-0132; Team 1, 2027-01-02). Whoever can write to the database can change an exported
   file together with the hash in its record. The chain is sound then and every anchor is found, as the log is what it was. But the log
   has the event of that export. So every export record has ``matches_log``. It is true only if ``version``, ``approval_id``, ``dry_run_id``,
   ``format``, ``sha256`` and ``exported_by`` (the event's actor) of the record are what its event says, and ``sha256`` is that of the file as it is
   stored now. In every other case it is false.
   - Also if the log has no event of this export that can be read: every export has written one since there are exports. ``audit_hash`` is null then, and
     tells this case from the other.
   - If there are several events of one export, the oldest counts. Another one can be added at the end, where it fits into the chain and
     no anchor shows it.
   - Whether the log itself is sound is what ``verify`` says.
6. **An export whose record is gone** (ISS-0132; Team 1, 2027-01-02). A return has ``exports_missing``: of each export that the log has an event of and that has no
   record, oldest first, ``{"export_id", "version", "format", "sha256", "audit_hash"}`` as the event says; ``[]`` if there is none. With the hash a firm can tell which
   of the files that it kept it was. An event that does not say these as Lodgr writes them is not listed: ``verify`` shows that it was changed.
   The return opens whatever an event says.
7. **The download of such an export is refused** (ISS-0132; proposed by Team 1 on 2027-01-02, for the user to decide). ``GET .../exports/{export_id}/content`` gives the
   file only if ``matches_log`` is true. What rule 5 shows stands on the return, and not in the file that somebody takes to the portal.
   Otherwise it is **409**, whatever does not match and also if the log has no event of the export, and never 500. The answer says that the audit log does not vouch
   for this file; not to upload it; to export the return again, which needs a valid approval of the current version as always; and
   that ``GET /api/audit/verify`` checks the log. Nothing of the file stands in it. Every other export is given as before, also while
   the log does not verify.

NOT COVERED by 2 and 3: how long ``verify`` takes. That is about 7 microseconds for each event of any firm (measured on 2027-01-02). So where several
firms share one Lodgr, a partner or manager who measures it often learns how many events all others have together, to about a hundred,
and never whose they are or what they say. It is left at that (ISS-0133): to hide it would cost what rule 2 is for.

NOT COVERED by 5 and 6: ``filename`` and ``exported_at`` of a record, which its event does not have; changes of the approval and the dry run that it names, and what
a dry run says of the version exported last; and somebody who computes the chain anew from an event on, which only an anchor shows.

Why the database is changed by hand here: nothing in the product can remove an event, or change an export.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Sequence
from typing import Any

import httpx
from sqlalchemy import TextClause, create_engine, text

from tests.acceptance_support import Harness, read_only_connection, without_tables_since_iss_0096
from tests.m3_support import (
    HEX64,
    IN_DOCS,
    PEOPLE_IN,
    Actor,
    Firm,
    dry_run,
    export,
    export_content,
    get_return,
    in_document,
    india_draft,
    ok,
    put_documents,
    reopen,
    request_draft,
    return_id_of,
    seed_firm,
    to_approved,
)

NOBODYS = "0" * 64
FROM_THE_NEWEST_EXPORT_ON = """DELETE FROM audit_events WHERE seq >=
    (SELECT max(seq) FROM audit_events WHERE action = 'return.exported')"""


# The log, the exports, and the two tables that say of each export what its version was made from.
GUARDED = ("audit_events", "return_exports", "return_documents_used", "return_computations")


def _by_hand(h: Harness, *statements: str | TextClause) -> None:
    """What somebody with access to the database can do: change it with the guards of the log and of the exports out of the way."""
    engine = create_engine(h.settings.database_url)
    try:
        with engine.begin() as conn:
            if conn.dialect.name == "sqlite":
                guards = text("SELECT name, tbl_name FROM sqlite_master WHERE type = 'trigger'")
                unlock = [
                    f'DROP TRIGGER "{name}"' for name, table in conn.execute(guards).all() if table in GUARDED
                ]
            else:
                unlock = [f"ALTER TABLE {table} DISABLE TRIGGER USER" for table in GUARDED]
            for statement in (*unlock, *statements):
                conn.execute(text(statement) if isinstance(statement, str) else statement)
    finally:
        engine.dispose()


def _export_events(h: Harness) -> list[tuple[str, str]]:
    """Of every ``return.exported`` event, oldest first: the return and the event's hash."""
    query = "SELECT subject, hash FROM audit_events WHERE action = 'return.exported' ORDER BY seq"
    with read_only_connection(h.settings.database_url) as conn:
        return [(str(subject), str(hash_)) for subject, hash_ in conn.execute(text(query))]


def _events_that_are_no_export(h: Harness, firm: Firm) -> dict[str, str]:
    """Of each other action that the firm has in the log, the hash of the newest event."""
    query = "SELECT action, hash FROM audit_events WHERE tenant_id = :firm AND action != 'return.exported' ORDER BY seq"
    with read_only_connection(h.settings.database_url) as conn:
        found = conn.execute(text(query), {"firm": firm.tenant_id})
        return {str(action): str(hash_) for action, hash_ in found}


def _verify(h: Harness, who: Actor, anchor: str | None = None) -> dict[str, Any]:
    params = {} if anchor is None else {"anchor": anchor}
    return ok(h.api.get("/api/audit/verify", headers=who.auth, params=params), 200, "verify the log")


def _anchor(record: dict[str, Any]) -> str:
    assert "audit_hash" in record, "an export record has no hash of its audit event (rule 1)"
    assert isinstance(record["audit_hash"], str) and HEX64.match(record["audit_hash"]), record["audit_hash"]
    return record["audit_hash"]


def _exported(
    h: Harness, firm: Firm, return_id: str, formats: Sequence[str] = ("json",)
) -> list[dict[str, Any]]:
    """Take the draft to approval and export it in each format; the records."""
    version, run_id, _ = to_approved(h, firm, return_id)
    return [ok(export(h, firm.manager, return_id, version, run_id, f), 201, "export") for f in formats]


def test_a_return_export_carries_the_hash_of_its_own_audit_event(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0096; rules 1 and 2. A return is exported as JSON and as CSV. Each record has
    the hash that the log has for that export, and shows it in the return too, also after the return is reopened, and when
    the export was made before this was built. The dry run and the files do not have it. The log verifies against each."""
    firm, return_id = india_draft(harness)
    records = _exported(harness, firm, return_id, ("json", "csv"))
    hashes = [_anchor(r) for r in records]
    assert [(return_id, h) for h in hashes] == _export_events(harness)
    ret = get_return(harness, firm.viewer, return_id)
    assert ret["exports"] == records
    run = dry_run(harness, firm.preparer, return_id, ret["version"])
    files = [export_content(harness, firm.viewer, return_id, r["export_id"]) for r in records]
    seen = f"{run} {ret['content']} {ret['approvals']} {ret['dry_runs']} {[f.text for f in files]}"
    assert [h for h in hashes if h in seen] == []

    plain = _verify(harness, firm.partner)
    assert plain.keys() == {"ok", "events"} and plain["ok"] is True
    assert [_verify(harness, firm.partner, h) for h in hashes] == [plain | {"anchor_found": True}] * 2
    ok(reopen(harness, firm.preparer, return_id), 200, "reopen")
    without_tables_since_iss_0096(harness)
    assert [_anchor(r) for r in get_return(harness, firm.viewer, return_id)["exports"]] == hashes


def test_a_log_that_lost_its_newest_events_does_not_verify_against_an_anchor(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0096; rules 2 and 4. A return is exported twice, and the firm keeps both
    anchors. The end of the log is then removed, back to before the second export: the chain that is left is sound, and only
    the second anchor shows that something is gone. The first one cannot know, and is still good. Work goes on, and the
    log grows again: the lost anchor stays lost. An event changed by hand before the anchor is ``ok`` false as ever,
    and so is an empty log for whoever has an anchor."""
    firm, return_id = india_draft(harness)
    first, second = (_anchor(r) for r in _exported(harness, firm, return_id, ("json", "csv")))
    before = _verify(harness, firm.partner)
    assert before["ok"] is True

    _by_hand(harness, FROM_THE_NEWEST_EXPORT_ON)
    left = {"ok": True, "events": before["events"] - 1}
    assert _verify(harness, firm.partner) == left, "without an anchor nothing shows"
    assert _verify(harness, firm.partner, first) == left | {"anchor_found": True}
    assert _verify(harness, firm.partner, second) == left | {"ok": False, "anchor_found": False}

    ok(reopen(harness, firm.preparer, return_id), 200, "reopen")
    [again] = _exported(harness, firm, return_id)
    found = {name: _verify(harness, firm.partner, h) for name, h in (("first", first), ("second", second), ("new", _anchor(again)))}  # fmt: skip
    assert {name: (v["ok"], v["anchor_found"]) for name, v in found.items()} == {
        "first": (True, True),
        "second": (False, False),
        "new": (True, True),
    }

    _by_hand(harness, "UPDATE audit_events SET actor = 'someone else' WHERE seq = 3")
    changed = _verify(harness, firm.partner, first)
    assert (changed["ok"], changed["anchor_found"]) == (False, True)
    _by_hand(harness, "DELETE FROM audit_events")
    assert _verify(harness, firm.partner) == {"ok": True, "events": 0}
    assert _verify(harness, firm.partner, first) == {"ok": False, "events": 0, "anchor_found": False}


def test_an_anchor_of_another_firm_is_one_that_nobody_has(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, the same business as a client of two firms. Sources: ISS-0096, ISS-0034; rule 3; CLAUDE.md "Data
    protection" (tenancy). Each firm finds its own anchor. To the other it is a hash that no event has, word for word. So is, to
    the firm itself, the hash of any event of its own that is no export, such as the approval or an export that was refused: a
    firm can work such a hash out for each guess of what stands before the event, and a yes would tell it which guess is
    right. What is no hash is 422."""
    firm, return_id = india_draft(harness)
    other = seed_firm(harness, "in-reco-2026q2", PEOPLE_IN)
    put_documents(harness, other, {name: in_document(name) for name in IN_DOCS})
    others = return_id_of(
        request_draft(harness, other.preparer, other, "GSTR-3B", "2026-09-01", "2026-09-30")
    )
    [ours], [theirs] = _exported(harness, firm, return_id), _exported(harness, other, others)
    for who, own, foreign in ((firm, ours, theirs), (other, theirs, ours)):
        assert _verify(harness, who.partner, _anchor(own))["anchor_found"] is True
        nobodys = _verify(harness, who.partner, NOBODYS)
        assert (nobodys["ok"], nobodys["anchor_found"]) == (False, False)
        assert _verify(harness, who.partner, _anchor(foreign)) == nobodys

    assert export(harness, firm.manager, return_id, NOBODYS, ours["dry_run_id"]).status_code == 409
    no_exports = _events_that_are_no_export(harness, firm)
    assert {"return.approved", "return.export_refused"} <= no_exports.keys()
    nobodys = _verify(harness, firm.partner, NOBODYS)
    told = {action: _verify(harness, firm.partner, hash_) for action, hash_ in no_exports.items()}
    assert told == dict.fromkeys(told, nobodys), "a hash is found that is no export's"
    for no_hash in ("", "abc", NOBODYS + "0", "PAN ZZZPK1234Q"):
        r = harness.api.get("/api/audit/verify", headers=firm.partner.auth, params={"anchor": no_hash})
        assert r.status_code == 422, no_hash


# -- an export, and what the log says of it (rules 5 and 6, ISS-0132) ---------------------------------


def _sql(statement: str, **values: Any) -> TextClause:
    return text(statement).bindparams(**values)


def _event_of(h: Harness, record: dict[str, Any]) -> str:
    """What the event of this export says, as it is stored."""
    query = "SELECT CAST(data AS TEXT) FROM audit_events WHERE hash = :hash"
    with read_only_connection(h.settings.database_url) as conn:
        return str(conn.execute(text(query), {"hash": record["audit_hash"]}).scalar_one())


def _says(hash_: str, data: str) -> str:
    """The event with this hash says something else. (Written out, as PostgreSQL takes no bound text for a JSON column.)"""
    return f"UPDATE audit_events SET data = '{data}' WHERE hash = '{hash_}'"  # noqa: S608


def _exported_twice(h: Harness, firm: Firm, return_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The same version exported with two approvals and two dry runs."""
    [first] = _exported(h, firm, return_id)
    ok(reopen(h, firm.preparer, return_id), 200, "reopen")
    [second] = _exported(h, firm, return_id)
    assert first["version"] == second["version"]
    assert all(first[key] != second[key] for key in ("approval_id", "dry_run_id", "audit_hash"))
    return first, second


def _changed_in_the_database(
    h: Harness, firm: Firm, first: dict[str, Any], second: dict[str, Any]
) -> Iterator[tuple[str, str | None]]:
    """Every way in which the first export is not what the log says, one at a time: what was changed, and the ``audit_hash`` that the
    record then has. Each is put right again before the next."""
    anchor = first["audit_hash"]
    content = export_content(h, firm.viewer, first["return_id"], first["export_id"]).content
    wrong = content.replace(b'"submitted_to_portal":false', b'"submitted_to_portal":true')
    assert wrong != content
    another = {"content": wrong, "sha256": hashlib.sha256(wrong).hexdigest()}

    def record(**columns: Any) -> TextClause:
        names = ", ".join(f"{name} = :{name}" for name in columns)
        return _sql(f"UPDATE return_exports SET {names} WHERE id = :id", id=first["export_id"], **columns)  # noqa: S608

    changes: dict[str, dict[str, Any]] = {
        "the file": {"content": wrong},
        "the file and its hash": another,
        "version": {"version": NOBODYS},
        "approval": {"approval_id": second["approval_id"]},
        "dry run": {"dry_run_id": second["dry_run_id"]},
        "format": {"format": "csv"},
        "who exported it": {"exported_by": firm.partner.user_id},
    }
    as_it_was = first | {"content": content}
    for what, columns in changes.items():
        _by_hand(h, record(**columns))
        yield what, anchor
        _by_hand(h, record(**{name: as_it_was[name] for name in columns}))

    said = _event_of(h, first)
    another_event = """INSERT INTO audit_events (tenant_id, at, actor, action, subject, data, prev_hash, hash)
        SELECT tenant_id, at, actor, action, subject, data, hash, :new FROM audit_events WHERE hash = :old"""
    _by_hand(
        h,
        record(**another),
        _sql(another_event, new=NOBODYS, old=anchor),
        _says(NOBODYS, json.dumps(json.loads(said) | {"sha256": another["sha256"]})),
    )
    yield "the file and its hash, and a later event that says so", anchor
    without = "DELETE FROM audit_events WHERE hash = :hash"
    _by_hand(h, _sql(without, hash=NOBODYS), record(content=content, sha256=first["sha256"]))

    _by_hand(h, _says(anchor, said[:-1] + ', "sha256": "' + first["sha256"] + '"}'))
    yield "a name twice in the event", None
    _by_hand(h, _sql(without, hash=anchor))
    yield "the event is gone", None


def test_a_return_says_which_export_is_not_what_the_log_says(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, exported with one approval and, after it was reopened, with another. Source: ISS-0132; rule 5. The first
    export or its event is changed in the database, each time in another way. The return says so of that export, and of the second one that it
    is sound. With another file and its hash in the record the log verifies all the same, and the anchor is found: nothing else shows it."""
    firm, return_id = india_draft(harness)
    first, second = _exported_twice(harness, firm, return_id)

    def shown() -> list[tuple[Any, Any]]:
        exports = get_return(harness, firm.viewer, return_id)["exports"]
        return [(export.get("matches_log", "no such key"), export["audit_hash"]) for export in exports]

    sound = [(True, _anchor(first)), (True, _anchor(second))]
    assert shown() == sound
    seen = []
    for what, audit_hash in _changed_in_the_database(harness, firm, first, second):
        assert shown() == [(False, audit_hash), sound[1]], what
        if what == "the file and its hash":
            found = _verify(harness, firm.partner, first["audit_hash"])
            assert (found["ok"], found["anchor_found"]) == (True, True)
        seen.append(what)
    assert len(seen) == 10


def test_a_file_that_the_log_does_not_vouch_for_is_not_given_out(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, exported with one approval and, after it was reopened, with another. Source: ISS-0132; rule 7. The first
    export or its event is changed in the database, each time in another way. Its file is refused each time, with what to do. The second one
    is given byte for byte, also when the event of the first is gone and the log does not verify."""
    firm, return_id = india_draft(harness)
    exports = _exported_twice(harness, firm, return_id)

    def downloads() -> list[httpx.Response]:
        return [export_content(harness, firm.viewer, return_id, e["export_id"]) for e in exports]

    given = downloads()
    assert [d.status_code for d in given] == [200, 200]
    assert [hashlib.sha256(d.content).hexdigest() for d in given] == [e["sha256"] for e in exports]
    for what, _ in _changed_in_the_database(harness, firm, *exports):
        refused, sound = downloads()
        assert (sound.status_code, sound.content) == (200, given[1].content), what
        assert refused.status_code == 409, what
        said = refused.json()["detail"]
        for word in ("audit log", "upload", "export", "approv", "/api/audit/verify"):
            assert word in said.lower(), (what, word, said)
        assert "submitted_to_portal" not in refused.text, what
        assert "content-disposition" not in refused.headers, what
    assert _verify(harness, firm.partner)["ok"] is False


def test_a_return_names_an_export_whose_record_is_gone(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, exported as JSON and as CSV. Source: ISS-0132; rule 6. The records are deleted, one after the other: the
    return has one export fewer and names it, with the hash that its file had. An event that somebody changed is no export that Lodgr can
    name: with half of a character, a number or other text for the version the return opens, and that text stands nowhere in it."""
    firm, return_id = india_draft(harness)
    records = _exported(harness, firm, return_id, ("json", "csv"))
    named = [{k: r[k] for k in ("export_id", "version", "format", "sha256", "audit_hash")} for r in records]

    def shown() -> tuple[list[dict[str, Any]], Any]:
        ret = get_return(harness, firm.viewer, return_id)
        return ret["exports"], ret.get("exports_missing", "no such key")

    assert shown() == (records, [])
    for n, record in enumerate(records, start=1):
        _by_hand(
            harness,
            _sql("DELETE FROM return_documents_used WHERE export_id = :id", id=record["export_id"]),
            _sql("DELETE FROM return_computations WHERE export_id = :id", id=record["export_id"]),
            _sql("DELETE FROM return_exports WHERE id = :id", id=record["export_id"]),
        )
        assert shown() == (records[n:], named[:n])

    said = json.loads(_event_of(harness, records[1]))
    for other in (r'"\ud800"', "5", '"PAN ZZZPK1234Q"'):
        data = json.dumps(said | {"version": "?"}).replace('"?"', other)
        _by_hand(harness, _says(records[1]["audit_hash"], data))
        assert shown() == ([], named[:1]), other
