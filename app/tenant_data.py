"""Read-only access to one firm's rows for agents.

An agent gets a ``TenantReader`` bound to its task's firm through ``AgentContext``. The firm filter
is applied here, in ``_clients`` and nowhere else, so an agent cannot read another firm's clients by
forgetting a filter: no method takes a tenant id. Results are plain frozen values, never ORM
objects, so nothing an agent holds can lazy-load further rows or be written back.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, and_, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import Client, ClientProfile


@dataclass(frozen=True)
class ClientFacts:
    """A client and its compliance profile; ``profile`` is None when none has been recorded."""

    id: str
    jurisdiction: str
    profile: dict[str, Any] | None


class TenantReader:
    def __init__(self, factory: sessionmaker[Session], tenant_id: str) -> None:
        self._factory = factory
        self.tenant_id = tenant_id

    def _clients(self) -> Select[Client, ClientProfile]:
        """Every query on clients and profiles starts here: both tables filtered to this firm."""
        profile_join = and_(ClientProfile.client_id == Client.id, ClientProfile.tenant_id == self.tenant_id)
        return (
            select(Client, ClientProfile)
            .outerjoin(ClientProfile, profile_join)
            .where(Client.tenant_id == self.tenant_id)
        )

    def _read(self, query: Select[Client, ClientProfile]) -> list[ClientFacts]:
        with self._factory() as session:
            return [
                ClientFacts(
                    id=client.id,
                    jurisdiction=client.jurisdiction,
                    profile=dict(profile.facts) if profile is not None else None,
                )
                for client, profile in session.execute(query)
            ]

    def client(self, client_id: str) -> ClientFacts | None:
        """This firm's client ``client_id``, or None if the firm has no such client."""
        found = self._read(self._clients().where(Client.id == client_id))
        return found[0] if found else None

    def clients(self) -> list[ClientFacts]:
        """All of this firm's clients, ordered by id."""
        return self._read(self._clients().order_by(Client.id))
