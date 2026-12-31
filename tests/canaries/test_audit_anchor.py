"""A firm can keep an anchor of the audit log and see later whether the log still goes back to it (ISS-0096).

Sources: CLAUDE.md "Audit trail" ("hash-chained, append-only log ... Exportable for peer review and quality-control
reviews"); app/audit.py ("Removing the newest rows is only detectable against an exported anchor (the last hash)"); ISS-0096.
Golden: in-gstr3b-2026-09.

The rule:

1. **What an export carries.** Every export record of a return (the answer to ``POST .../exports`` and each entry of ``exports``)
   has ``audit_hash``: the hash of its own event ``return.exported`` in the audit log, 64 hex digits. That hash covers the event
   and every event before it, of whatever firm. An export from before this was built shows it as well: its event is in the log.
   It is in the record only. The file, the dry run, the version and the approval are what they were.
2. **How a firm checks.** ``GET /api/audit/verify?anchor=<hash>`` answers as without it, and says ``anchor_found``: whether the
   log still has the event of an export of the firm with that hash. ``ok`` is then true only if the chain is sound **and** the
   anchor was found. Without ``anchor`` the answer is what it was, and has no such key. Anything but 64 hex digits is 422.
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

Why the database is changed by hand here: nothing in the product can remove an event.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import create_engine, text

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


def _by_hand(h: Harness, *statements: str) -> None:
    """What somebody with access to the database can do: change it with the guards of the log out of the way."""
    engine = create_engine(h.settings.database_url)
    try:
        with engine.begin() as conn:
            if conn.dialect.name == "sqlite":
                guards = text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'audit_events'"
                )
                unlock = [f'DROP TRIGGER "{name}"' for name in conn.execute(guards).scalars().all()]
            else:
                unlock = ["ALTER TABLE audit_events DISABLE TRIGGER USER"]
            for statement in (*unlock, *statements):
                conn.execute(text(statement))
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
