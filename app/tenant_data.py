"""Read-only access to one firm's rows for agents.

An agent gets a ``TenantReader`` bound to its task's firm through ``AgentContext``. The firm filter
is applied here, in ``_clients`` and nowhere else, so an agent cannot read another firm's clients by
forgetting a filter: no method takes a tenant id. Results are plain frozen values, never ORM
objects, so nothing an agent holds can lazy-load further rows or be written back.

Documents are read the same way: ``_documents`` filters by this firm, and content is decrypted with
the firm and client of the metadata row, so another firm's document id never yields bytes. A withdrawn
document (ISS-0062) is left out there too, so to an agent it is as if it had never been uploaded.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, and_, select
from sqlalchemy.orm import Session, sessionmaker

from app.documents import DocumentStore
from app.models import Client, ClientProfile, Document, DocumentWithdrawal
from app.task_types import NOT_RECOGNISED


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


def files_not_read(uploads: Sequence[DocumentInfo], unread: Iterable[str]) -> tuple[str, ...]:
    """The client's files that Lodgr could not read, as a return flags them (app.returns.drafting) and a reconciliation lists
    them (app.reconcile.unread): those of ``uploads``, the list that the run works from, that Intake does not know, unless it
    knows another one with the same bytes, and ``unread``, those that it knows and the run could not read."""
    known = {doc.sha256 for doc in uploads if doc.doc_type not in NOT_RECOGNISED}
    return (*(doc.id for doc in uploads if doc.sha256 not in known), *unread)


class TenantReader:
    """One run's view of the firm. ``documents_read`` is the ids whose content it handed out: what the
    run used unless its agent says better (app.orchestrator)."""

    def __init__(
        self, factory: sessionmaker[Session], tenant_id: str, documents: DocumentStore | None = None
    ) -> None:
        self._factory = factory
        self.tenant_id = tenant_id
        self._store = documents
        self._held: dict[str, list[DocumentInfo]] = {}  # by client, see ``hold_documents``
        self._listed: dict[str, DocumentInfo] = {}  # every document this run has been told of, by id
        self.documents_read: set[str] = set()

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
        """Every query on documents starts here: filtered to this firm and one of its clients, without
        those withdrawn."""
        withdrawn = select(DocumentWithdrawal.seq).where(DocumentWithdrawal.document_id == Document.id)
        return (
            select(Document)
            .where(Document.tenant_id == self.tenant_id, Document.client_id == client_id, ~withdrawn.exists())
            .order_by(Document.seq)
        )

    def _read_documents(self, query: Select[Document]) -> list[DocumentInfo]:
        with self._factory() as session:
            found = [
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
        self._listed |= {d.id: d for d in found}
        return found

    def documents(self, client_id: str, *, sha256: str | None = None) -> list[DocumentInfo]:
        """This firm's documents for ``client_id`` in upload order (only those with ``sha256`` if given)."""
        if client_id in self._held:
            return [doc for doc in self._held[client_id] if sha256 in (None, doc.sha256)]
        query = self._documents(client_id)
        if sha256 is not None:
            query = query.where(Document.sha256 == sha256)
        return self._read_documents(query)

    def hold_documents(self, client_id: str) -> list[DocumentInfo]:
        """:meth:`documents` for ``client_id``, and the same list whenever this run asks for them again: what is
        uploaded, classified or withdrawn from now on is not for it (a draft of a return, ISS-0143; a reconciliation,
        ISS-0121)."""
        self._held[client_id] = self.documents(client_id)
        return self.documents(client_id)

    def document(self, client_id: str, document_id: str) -> DocumentInfo | None:
        """This firm's document ``document_id`` of ``client_id``, or None if there is no such document."""
        found = self._read_documents(self._documents(client_id).where(Document.id == document_id))
        return found[0] if found else None

    def document_content(self, client_id: str, document_id: str) -> bytes | None:
        """The decrypted bytes of this firm's document, or None if there is no such document. One this
        run was already told of is read even if it has been withdrawn since: the run finishes with what
        it started from, and its result is flagged (app.withdrawals).

        Raises app.documents.DocumentIntegrityError if the stored file is missing or was tampered with.
        """
        if self._store is None:
            raise RuntimeError("this TenantReader was built without a document store")
        doc = self._listed.get(document_id) or self.document(client_id, document_id)
        if doc is None or doc.client_id != client_id:
            return None
        content = self._store.get(self.tenant_id, doc.client_id, doc.id)
        self.documents_read.add(doc.id)
        return content
