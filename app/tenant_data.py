"""Read-only access to one firm's rows for agents.

An agent gets a ``TenantReader`` bound to its task's firm through ``AgentContext``. The firm filter
is applied here, in ``_clients`` and nowhere else, so an agent cannot read another firm's clients by
forgetting a filter: no method takes a tenant id. Results are plain frozen values, never ORM
objects, so nothing an agent holds can lazy-load further rows or be written back.

Documents are read the same way: ``_documents`` filters by this firm, and content is decrypted with
the firm and client of the metadata row, so another firm's document id never yields bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, and_, select
from sqlalchemy.orm import Session, sessionmaker

from app.documents import DocumentStore
from app.models import Client, ClientProfile, Document


@dataclass(frozen=True)
class ClientFacts:
    """A client and its compliance profile; ``profile`` is None when none has been recorded.
    ``registration_id`` is the public GSTIN or ABN, None when not recorded."""

    id: str
    jurisdiction: str
    profile: dict[str, Any] | None
    registration_id: str | None = None


@dataclass(frozen=True)
class DocumentInfo:
    """A stored document's metadata; ``doc_type`` is None until Intake has classified it."""

    id: str
    client_id: str
    filename: str
    content_type: str
    size: int
    sha256: str
    source: str
    doc_type: str | None


class TenantReader:
    def __init__(
        self, factory: sessionmaker[Session], tenant_id: str, documents: DocumentStore | None = None
    ) -> None:
        self._factory = factory
        self.tenant_id = tenant_id
        self._store = documents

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
                    registration_id=client.registration_id,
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

    def _documents(self, client_id: str) -> Select[Document]:
        """Every query on documents starts here: filtered to this firm and one of its clients."""
        return (
            select(Document)
            .where(Document.tenant_id == self.tenant_id, Document.client_id == client_id)
            .order_by(Document.seq)
        )

    def _read_documents(self, query: Select[Document]) -> list[DocumentInfo]:
        with self._factory() as session:
            return [
                DocumentInfo(
                    id=d.id,
                    client_id=d.client_id,
                    filename=d.filename,
                    content_type=d.content_type,
                    size=d.size,
                    sha256=d.sha256,
                    source=d.source,
                    doc_type=d.doc_type,
                )
                for d in session.scalars(query)
            ]

    def documents(self, client_id: str, *, sha256: str | None = None) -> list[DocumentInfo]:
        """This firm's documents for ``client_id`` in upload order (only those with ``sha256`` if given)."""
        query = self._documents(client_id)
        if sha256 is not None:
            query = query.where(Document.sha256 == sha256)
        return self._read_documents(query)

    def document(self, client_id: str, document_id: str) -> DocumentInfo | None:
        """This firm's document ``document_id`` of ``client_id``, or None if there is no such document."""
        found = self._read_documents(self._documents(client_id).where(Document.id == document_id))
        return found[0] if found else None

    def document_content(self, client_id: str, document_id: str) -> bytes | None:
        """The decrypted bytes of this firm's document, or None if there is no such document.

        Raises app.documents.DocumentIntegrityError if the stored file is missing or was tampered with.
        """
        if self._store is None:
            raise RuntimeError("this TenantReader was built without a document store")
        doc = self.document(client_id, document_id)
        if doc is None:
            return None
        return self._store.get(self.tenant_id, doc.client_id, doc.id)
