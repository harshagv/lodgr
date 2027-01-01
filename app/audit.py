"""Hash-chained, append-only audit log.

Each event's hash covers the previous event's hash plus its own canonical JSON, so editing or
removing a row breaks verification. It does not if only the newest rows were removed, or if the hashes
from there on were computed anew: there is no key in them, so whoever can write to the database can.
Both are only detectable against an anchor kept outside Lodgr: the hash of an event, which covers all
before it. The record of each export of a return has that of its own event (``audit_hash``), and
``verify_for_firm`` takes it.

The record has the hash that the log has when it is read. So an anchor vouches for the time since it
was copied out of Lodgr, not since the export, and only for the events up to its own: later ones can be
gone, changed or made up.

It is one chain for all firms, so an event's hash also depends on the event before it, whoever's that is.
A firm that is shown the hash, and knows all of its own event, could test guesses about the one before
(ISS-0034). So the event of an export has a random ``salt`` that is shown nowhere (older ones have none),
and ``verify_for_firm`` finds no other event: a yes is as good as being shown the hash. Whoever shows
another event's hash has to give that event a salt as well.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, LargeBinary, Select, Text, case, cast, func, select, text
from sqlalchemy.orm import Session

from app.db import is_postgres
from app.masking import mask_data
from app.models import AuditEvent

GENESIS = "0" * 64
_COLUMNS = ("tenant_id", "at", "actor", "action", "subject", "data", "prev_hash", "hash")  # all but ``seq``
_PG_LOCK_KEY = 7_316_001  # arbitrary, fixed: serialises appends to the chain


def _canonical(event: dict[str, Any]) -> bytes:
    return json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def compute_hash(
    prev_hash: str, *, tenant_id: str, at: str, actor: str, action: str, subject: str, data: dict[str, Any]
) -> str:
    body = {
        "tenant_id": tenant_id,
        "at": at,
        "actor": actor,
        "action": action,
        "subject": subject,
        "data": data,
    }
    return hashlib.sha256(prev_hash.encode() + _canonical(body)).hexdigest()


def append(
    session: Session,
    *,
    tenant_id: str,
    actor: str,
    action: str,
    subject: str,
    data: dict[str, Any] | None = None,
) -> AuditEvent:
    """Append one event in the caller's transaction. ``data`` is masked before it is stored."""
    if is_postgres(session):
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _PG_LOCK_KEY})
    masked: dict[str, Any] = mask_data(data or {})
    # Round-trip through JSON so the hash covers exactly what the database will hand back.
    masked = json.loads(_canonical(masked))
    last = session.scalar(select(AuditEvent.hash).order_by(AuditEvent.seq.desc()).limit(1))
    prev = last or GENESIS
    at = datetime.now(UTC).isoformat(timespec="microseconds")
    event = AuditEvent(
        tenant_id=tenant_id,
        at=at,
        actor=actor,
        action=action,
        subject=subject,
        data=masked,
        prev_hash=prev,
        hash=compute_hash(
            prev, tenant_id=tenant_id, at=at, actor=actor, action=action, subject=subject, data=masked
        ),
    )
    session.add(event)
    session.flush()
    return event


def entries(session: Session) -> Select[*tuple[Any, ...]]:
    """The log as it is stored, for :func:`read_entry`: of each entry its number, then ``_COLUMNS`` as text.

    Somebody with access to the database can write anything into an entry (ISS-0132), so the database is not
    asked what ``data`` says: PostgreSQL ends the query at half of a character, and of two values under one
    name it takes the last, SQLite the first. SQLite also keeps anything in any column, and text that is not
    UTF-8 would end the query too. So its text comes as bytes, and NULL for what is no text."""
    columns = [getattr(AuditEvent, name) for name in _COLUMNS]
    texts: list[ColumnElement[Any]]
    if is_postgres(session):
        texts = [cast(c, Text) for c in columns]
    else:
        texts = [case((func.typeof(c) == "text", cast(c, LargeBinary))) for c in columns]
    return select(AuditEvent.seq, *texts)


def _no_name_twice(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    said = dict(pairs)
    if len(said) < len(pairs):
        raise ValueError("a name is given twice")
    return said


def read_entry(stored: Sequence[str | bytes | None]) -> dict[str, Any] | None:
    """An entry of :func:`entries` (without its number) by column, and ``data`` as what it says.

    None if nobody can say what that is. Lodgr wrote no such entry: one that is no text or no JSON, that has
    a number of more digits or lists in more lists than can be read, or that gives a name twice. Python would
    take the last of the two values, but whoever reads the table sees both."""
    if None in stored:
        return None
    try:
        entry: dict[str, Any] = {
            name: value.decode() if isinstance(value, bytes) else value
            for name, value in zip(_COLUMNS, stored, strict=True)
        }
        entry["data"] = json.loads(entry["data"], object_pairs_hook=_no_name_twice)
    except (ValueError, RecursionError):
        return None
    return entry


def has_canonical_form(entry: dict[str, Any]) -> bool:
    """Whether an entry of :func:`read_entry` can have a hash at all. Lodgr wrote no other: half of a character has
    no bytes, and lists can be in too many lists."""
    try:
        _canonical(entry)
    except (ValueError, RecursionError):
        return False
    return True


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    events: int
    last_hash: str
    first_bad_seq: int | None = None
    reason: str | None = None


def verify(session: Session) -> ChainReport:
    """Read the whole log, oldest first and a part at a time, so that a long one does not fill the memory.

    An entry that cannot be read, or that has no canonical form, is content that does not match its hash
    (ISS-0132). A database that fails says nothing about the log: that error is raised."""
    prev = GENESIS
    count = 0
    log = entries(session).order_by(AuditEvent.seq).execution_options(yield_per=1000)
    for seq, *stored in session.execute(log):
        count += 1
        entry = read_entry(stored)
        if entry is None:
            return ChainReport(False, count, prev, seq, "event content does not match its hash")
        prev_hash, hash_ = entry.pop("prev_hash"), entry.pop("hash")
        if prev_hash != prev:
            return ChainReport(False, count, prev, seq, "prev_hash does not match previous event")
        try:
            expected = compute_hash(prev, **entry)
        except (ValueError, RecursionError):  # half of a character has no bytes; lists in too many lists
            expected = None
        if hash_ != expected:
            return ChainReport(False, count, prev, seq, "event content does not match its hash")
        prev = hash_
    return ChainReport(True, count, prev)


@dataclass(frozen=True)
class FirmChainReport:
    """What one firm may learn about the chain: whether it verifies, how many of the events in it are
    the firm's own, and whether the anchor it gave (None: it gave none) is that of one of its exports.
    Nothing that depends on another firm's events (their count, the chain head, a failure's position or
    cause) is in it."""

    ok: bool
    events: int
    anchor_found: bool | None = None


def verify_for_firm(session: Session, tenant_id: str, anchor: str | None = None) -> FirmChainReport:
    """Verify the whole chain (it is one chain across firms, so a firm's events are only as sound
    as every link before them) and report it in firm terms. ``events`` is the firm's own total,
    counted separately so a failure does not reveal where in the log it happened.

    With ``anchor``, the ``audit_hash`` of an export that the firm kept (ISS-0096), it is ``ok`` only if
    the log still has the event of that export too. Any other hash is one that nobody has: another firm's,
    and that of another event of the firm, as a yes would confirm a guess (module docstring)."""
    ok = verify(session).ok
    events = (
        session.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.tenant_id == tenant_id))
        or 0
    )
    if anchor is None:
        return FirmChainReport(ok=ok, events=events)
    kept = select(AuditEvent.seq).where(
        AuditEvent.tenant_id == tenant_id, AuditEvent.action == "return.exported", AuditEvent.hash == anchor
    )
    found = session.scalar(kept) is not None
    return FirmChainReport(ok=ok and found, events=events, anchor_found=found)
