"""The red flags that a draft raises about files of the client (ISS-0114): one entry for each reason, with what it says. The
contracts are tests/scenarios/test_documents_not_read.py and tests/scenarios/in/test_documents_that_do_not_fit_in.py.

Such a flag is about the return or one of its tables, not about the lines of one figure. It stands on one figure, known or
not (``Figure.flagged``), so that an approver reads it once. Whoever raises it says on which: app.returns.drafting for the
return as a whole, app.returns.gstr3b for a table. There it stays until the next draft, also when somebody enters the
amount by hand. So a message says what the draft found, never that a figure is missing now.

A message has no file name and nothing else from a file: a name can be a person's, and who may read the return can open
the file. That a flag cites a file does not mean that the return used it (app.withdrawals).
"""

from __future__ import annotations

from collections.abc import Sequence

from app.returns.content import DocumentLine, Flag, FlagCode
from app.task_types import DocType

# Of files that contradict each other, by ``doc_type``: what they are, the table that has no figure for it, and what is on them
# if they are registers, which are withdrawn in a way of their own.
_DO_NOT_FIT: dict[DocType, tuple[str, str, str | None]] = {
    "sales_register": ("sales registers", "Table 3.1", "sale"),
    "purchase_register": ("purchase registers", "Table 4(A)(5)", "purchase"),
    "gstr2b": ("different GSTR-2Bs for one month", "Table 4(A)(5)", None),
}
_NOT_THE_PORTALS = (
    "The portal makes one for a month, so compare them with the one that is there. A partner or manager can withdraw those "
    "that are not the portal's, with a reason."
)


def document_not_read(documents: Sequence[str]) -> Flag:
    """``documents`` are uploads that Lodgr could not read, or had not looked at yet."""
    return _about_files(
        FlagCode.DOCUMENT_NOT_READ,
        f"Lodgr could not read {len(documents)} file(s) of this client, or had not looked at them yet, so nothing in "
        "them is in the draft of this return. Open each one. If it belongs in this return, upload it in a form that Lodgr "
        "reads. Then have a partner or manager withdraw the one that cannot be read, and draft again.",
        documents,
    )


def documents_do_not_fit(doc_type: DocType, documents: Sequence[str]) -> Flag:
    """``documents`` are all of ``doc_type`` and contradict each other, so their table has no figure."""
    # Imported here: app.reconcile loads the agents, and these the forms, which take this module.
    from app.reconcile.register_fit import withdrawing

    files, table, on_them = _DO_NOT_FIT[doc_type]
    way_out = withdrawing(on_them) if on_them else _NOT_THE_PORTALS
    message = f"{len(documents)} {files} do not fit together, so {table} was left empty. {way_out} Then draft again."
    return _about_files(FlagCode.DOCUMENTS_DO_NOT_FIT, message, documents)


def _about_files(code: FlagCode, message: str, documents: Sequence[str]) -> Flag:
    lineage = tuple(DocumentLine(document_id=document_id, locator="file") for document_id in documents)
    return Flag(code=code, message=message, lineage=lineage)
