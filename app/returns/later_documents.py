"""The files of a client that came after a return was drafted (ISS-0143). The contract is
tests/scenarios/test_documents_after_the_draft.py.

A draft works from one list of the client's files, which it takes before it reads the first of them
(app.returns.drafting). Which files were on it is recorded with the draft (``ReturnDocumentsTold``), and what is not on that
record came after: no times are compared. Of these files a return lists, in every state, each that may have something for
it, until the file is withdrawn or the return is drafted again. Nobody has to acknowledge the list, and it stops nothing.

For a register or a GSTR-2B that depends on its dates. A return is opened often and a register can have 20 MiB, so
Intake finds them out once, when it looks at the file (:func:`dates_of`), and they are recorded beside it
(``DocumentDates``). A file that Intake looked at before they were kept has no such record. What cannot be told is listed:
to leave it out would say that nothing came.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from datetime import date
from itertools import groupby
from operator import attrgetter
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models import Document, DocumentDates, DocumentWithdrawal, Return
from app.returns.register_dates import brought_in
from app.schemas import Dates
from app.task_types import DocType
from app.withdrawals import utc_text

# ``doc_type`` of a file that Intake has not looked at yet, or knows no format for: nobody can tell what is in it.
NOT_RECOGNISED: tuple[DocType | None, ...] = (None, "unknown")

# The types of file that the figures of each form are made from. A later one of any other type is not listed.
READ_FOR: dict[str, tuple[DocType, ...]] = {
    "GSTR-3B": ("sales_register", "purchase_register", "gstr2b"),
    "BAS": (),  # its figures come from Xero
}

# Ten years. A register is for a month, a quarter or a year, but one that is made to be so can have a month of its own on
# each of hundreds of thousands of lines, and its dates are read each time a return of the client is opened. So of a file
# with lines of more months than this no dates are kept, and every return lists it, as they cannot be told.
MOST_MONTHS = 120

MESSAGE = (
    "Nothing of this file is in the return: it came, or was recognised, only after the return was drafted. To have it read, "
    "draft the return again. For that, reopen the return first if it is no longer a draft, and clear the figures that were "
    "entered by hand."
)


def dates_of(content: bytes, doc_type: DocType) -> Dates | None:
    """When what is in a sales register, a purchase register or a GSTR-2B is dated: the first and the last day of each
    month that it has something of. A GSTR-2B is for a whole month. For a return of whole months that is as good as every
    single date; for one of a part of a month it may list a file too many, never one too few. Where day and month of a
    register look exchanged, its lines may be of other months than they say, and these follow with their days: a return that
    they would come into lists it, as a draft names them there (app.returns.register_dates, ISS-0145).

    None when it cannot be told: the file cannot be read; or it has lines of several months and the Total of its last line
    is off, so that lines of any month may have been cut off behind it (a draft flags it then, app.returns.gstr3b); or it has
    lines of more than ``MOST_MONTHS`` months. None for a file of any other type too, as no return asks for it."""
    # Imported here: app.reconcile loads the agents, and Intake, which takes this module, is one of them.
    from app.reconcile.gstr2b_documents import (
        TaxDocument,
        UnreadableDocument,
        read_gstr2b,
        read_purchase_register,
    )
    from app.returns.sales_register import SalesLine, read_sales_register

    lines: list[SalesLine] | list[TaxDocument]
    try:
        if doc_type == "gstr2b":
            return (read_gstr2b(content).days,)
        if doc_type == "sales_register":
            lines = read_sales_register(content, "")
        elif doc_type == "purchase_register":
            lines = read_purchase_register(content, "")
        else:
            return None
    except UnreadableDocument:
        return None
    days = {line.date for line in lines}
    months = _by_month(days)
    if len(months) > 1 and lines[-1].total_off:
        return None
    if len(months) <= MOST_MONTHS:
        months += _by_month(brought_in(days))
    return months if len(months) <= MOST_MONTHS else None


def _by_month(days: Iterable[date]) -> Dates:
    """The first and the last of ``days`` in each month."""
    months = [list(of_month) for _, of_month in groupby(sorted(days), key=attrgetter("year", "month"))]
    return tuple((of_month[0].isoformat(), of_month[-1].isoformat()) for of_month in months)


def _may_belong(ret: Return, doc_type: str | None, dates: list[list[str]] | None) -> bool:
    """Whether a file can have something for ``ret``: nobody knows what it is; or the form is made from files of its type,
    and it has something of the return's period or its ``dates`` cannot be told."""
    if doc_type in NOT_RECOGNISED:
        return True
    if doc_type not in READ_FOR[ret.form]:
        return False
    first, last = ret.period_start.isoformat(), ret.period_end.isoformat()
    return dates is None or any(start <= last and end >= first for start, end in dates)


def later_documents(session: Session, ret: Return, told: Collection[str]) -> list[dict[str, Any]]:
    """The client's files that the last draft of ``ret`` was not ``told`` of and that may belong to it, in upload order,
    as the return shows them: no file name, and nothing else from a file."""
    withdrawn = select(DocumentWithdrawal.seq).where(DocumentWithdrawal.document_id == Document.id)
    dated = and_(DocumentDates.document_id == Document.id, DocumentDates.tenant_id == Document.tenant_id)
    rows = session.execute(
        select(Document.id, Document.doc_type, Document.created_at, DocumentDates.dates)
        .outerjoin(DocumentDates, dated)
        .where(Document.tenant_id == ret.tenant_id, Document.client_id == ret.client_id, ~withdrawn.exists())
        .order_by(Document.seq, DocumentDates.seq)
    )
    known = set(told)
    later = {row.id: row for row in rows if row.id not in known}  # by what Intake found last
    return [
        {
            "document_id": row.id,
            "doc_type": row.doc_type,
            "uploaded_at": utc_text(row.created_at),
            "message": MESSAGE,
        }
        for row in later.values()
        if _may_belong(ret, row.doc_type, row.dates)
    ]
