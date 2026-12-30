"""Seed the demo firm and its synthetic clients from sim/data/clients.json (idempotent)."""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from app import audit
from app.config import ROOT
from app.db import take_turn
from app.models import Client, Tenant

DEMO_TENANT = "demo-firm"
CLIENTS_FILE = ROOT / "sim" / "data" / "clients.json"


def seed_demo(factory: sessionmaker[Session], clients_file: Path = CLIENTS_FILE) -> int:
    """Create the demo tenant and clients that do not exist yet. Returns how many were added."""
    records = json.loads(clients_file.read_text(encoding="utf-8"))
    added = 0
    with factory.begin() as session:
        take_turn(session)  # another process may be starting on the same new database
        if session.get(Tenant, DEMO_TENANT) is None:
            session.add(Tenant(id=DEMO_TENANT, name="Demo Practice (synthetic data)", demo=True))
            session.flush()
            audit.append(
                session,
                tenant_id=DEMO_TENANT,
                actor="system:seed",
                action="tenant.created",
                subject=DEMO_TENANT,
                data={"demo": True},
            )
        for rec in records:
            if session.get(Client, rec["id"]) is None:
                session.add(
                    Client(
                        id=rec["id"],
                        tenant_id=DEMO_TENANT,
                        name=rec["name"],
                        jurisdiction=rec["jurisdiction"],
                        registration_id=rec.get("registration_id"),
                    )
                )
                added += 1
        if added:
            audit.append(
                session,
                tenant_id=DEMO_TENANT,
                actor="system:seed",
                action="clients.seeded",
                subject=DEMO_TENANT,
                data={"count": added},
            )
    return added
