"""Which of the client's files a reconciliation did not read (ISS-0121). The contract is
tests/scenarios/test_reconciled_without_a_file.py.

A kind takes the files of the types it needs, and one that Intake does not know is of no type. So the run passes it by and is
``ok``, though payments in it then look as if nobody had booked them, or the closing balance is not the bank's. Therefore each
run that is ``ok`` or ``unknown`` lists the files it did not read, and its summary says how many they are and what to do.

It is information only: no figure, category, outcome or ``missing`` is another one because of it, so it raises no number in
app.computations, and a file that only this list names was not used (app.withdrawals).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from app.agents.base import AgentContext
from app.documents import DocumentIntegrityError
from app.reconcile import bank_statement_in, ledger_vs_feed_sources
from app.reconcile.gstr2b_itc import Statements, read_books, unreadable_statements
from app.reconcile.shared import document_ref
from app.schemas import LONGEST_SUMMARY, AgentResult, Outcome
from app.task_types import ReconcileRequested
from app.tenant_data import ClientFacts, DocumentInfo, TenantReader, files_not_read
from app.withdrawals import UNREAD, named_documents


def with_unread(
    ctx: AgentContext, payload: ReconcileRequested, uploads: Sequence[DocumentInfo], result: AgentResult
) -> AgentResult:
    """``result``, and which of ``uploads``, the list of files that the run worked from, it did not read."""
    if result.outcome not in (Outcome.OK, Outcome.UNKNOWN):
        return result  # nothing was reconciled: refused, or a kind that is not built
    files = files_not_read(uploads, _could_not_read(ctx, payload, uploads, result.missing))
    said = _said(len(files)) if files else ""
    if len(result.summary + said) > LONGEST_SUMMARY:  # a match names every month without a GSTR-2B: 34 years
        said = ""
    listed = {UNREAD: [document_ref(document_id, "file") for document_id in files]}
    return result.model_copy(update={"data": result.data | listed, "summary": result.summary + said})


def _said(count: int) -> str:
    """What a summary says of ``count`` files, in no more than 400 characters. It names none: every scanned bill is one."""
    return (
        f" Lodgr could not read {count} file(s) of this client, or had not looked at them yet, so nothing in them is in this "
        "result (see unread_documents). Open each one. If it belongs here, upload it in a form that Lodgr reads. Then have a "
        "partner or manager withdraw the one that cannot be read, and run this again."
    )


def _could_not_read(
    ctx: AgentContext, payload: ReconcileRequested, uploads: Sequence[DocumentInfo], missing: Collection[str]
) -> list[str]:
    """The uploads that Intake knows, and that this kind of run needs and cannot read. All of them, so that nobody corrects one
    and only then hears of the next; but a bank run that stops at the statements leaves the books to the next one."""
    named = named_documents(None, missing)
    unread = [doc for doc in uploads if doc.id in named]
    if payload.kind == "gstr2b_itc":
        # ``missing`` names the first of these files only, and in the same way files that do not fit together.
        client = ctx.data.client(payload.client_id)
        return _by_the_match(ctx.data, client, payload) if unread and client else []
    if not ctx.data.documents_read:  # it stopped before the first file, as something else is missing
        statements = (doc for doc in uploads if doc.doc_type == "bank_statement")
        unread = [doc for doc in statements if not _is_readable(ctx, payload, doc)]
    same = {(doc.doc_type, doc.sha256) for doc in unread}  # ``missing`` names a file by its first upload
    return [doc.id for doc in uploads if (doc.doc_type, doc.sha256) in same]


def _by_the_match(data: TenantReader, client: ClientFacts, payload: ReconcileRequested) -> list[str]:
    """Every purchase register and GSTR-2B that the match has to read and cannot, also one that it did not come to."""
    found = [file.document_id for file in read_books(data, client.id).unread]
    statements = Statements(data, client, payload.period_start, payload.period_end)
    for doc in statements.uploads:
        statements.uploads = [doc]  # each by itself: one that is damaged in the store would stop it
        try:
            found += [file.document_id for file in unreadable_statements(statements)]
        except DocumentIntegrityError:
            found.append(doc.id)
    return found


def _is_readable(ctx: AgentContext, payload: ReconcileRequested, statement: DocumentInfo) -> bool:
    """Whether the run could read this bank statement."""
    try:
        content = ctx.data.document_content(statement.client_id, statement.id) or b""
        if payload.kind == "bank":
            bank_statement_in.parse_statement(content)
        else:
            ledger_vs_feed_sources.parse_statement(statement.id, content)
    except (
        DocumentIntegrityError,
        bank_statement_in.UnreadableStatement,
        ledger_vs_feed_sources.MalformedSource,
    ):
        return False
    return True
