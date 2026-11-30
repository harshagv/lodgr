"""Hash-chained, append-only audit log.

Each event's hash covers the previous event's hash plus its own canonical JSON, so editing or
removing any row except the newest breaks verification. Removing the newest rows is only detectable
against an exported anchor (the last hash); exports include it for peer-review files.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db import is_postgres
from app.masking import mask_data
from app.models import AuditEvent

GENESIS = "0" * 64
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


@dataclass(frozen=True)
class ChainReport:
    ok: bool
    events: int
    last_hash: str
    first_bad_seq: int | None = None
    reason: str | None = None


def verify(session: Session) -> ChainReport:
    prev = GENESIS
    count = 0
    for ev in session.scalars(select(AuditEvent).order_by(AuditEvent.seq)):
        count += 1
        if ev.prev_hash != prev:
            return ChainReport(False, count, prev, ev.seq, "prev_hash does not match previous event")
        expected = compute_hash(
            prev,
            tenant_id=ev.tenant_id,
            at=ev.at,
            actor=ev.actor,
            action=ev.action,
            subject=ev.subject,
            data=ev.data,
        )
        if ev.hash != expected:
            return ChainReport(False, count, prev, ev.seq, "event content does not match its hash")
        prev = ev.hash
    return ChainReport(True, count, prev)
