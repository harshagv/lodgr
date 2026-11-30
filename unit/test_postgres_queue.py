"""Queue behaviour on real PostgreSQL (SKIP LOCKED, advisory-locked audit chain).

Runs only with `-m postgres` and LODGR_TEST_DATABASE_URL set (CI's postgres-queue job).
"""

from __future__ import annotations

import threading
import uuid

import pytest
from payloads import VALID_PAYLOADS
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from app import audit, queue
from app.db import Base, init_db, make_engine, make_session_factory
from app.models import Tenant

pytestmark = pytest.mark.postgres


def test_concurrent_claims_never_share_a_task(pg_url: str) -> None:
    engine = make_engine(pg_url)
    Base.metadata.drop_all(engine)
    init_db(engine)
    factory = make_session_factory(engine)
    tenant = f"t-{uuid.uuid4().hex[:8]}"
    with factory.begin() as s:
        s.add(Tenant(id=tenant, name="PG"))
        s.flush()
        for _ in range(60):
            queue.enqueue(
                s,
                tenant_id=tenant,
                task_type="digest.requested",
                payload=VALID_PAYLOADS["digest.requested"],
                actor="test",
            )

    claimed: list[str] = []
    lock = threading.Lock()

    def worker(name: str) -> None:
        while (task := queue.claim(factory, name)) is not None:
            with lock:
                claimed.append(task.id)

    threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(claimed) == 60 and len(set(claimed)) == 60
    with factory() as s:
        assert audit.verify(s).ok
    with pytest.raises(DatabaseError, match="append-only"), factory.begin() as s:
        s.execute(text("DELETE FROM audit_events"))
