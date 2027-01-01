"""The red flags that a draft raises about what it had to work with, files and facts: one function for each, with what it says
(ISS-0114, ISS-0142, ISS-0144, ISS-0145). The contracts are tests/scenarios/test_documents_not_read.py and
test_drafted_without_figure.py, and in tests/scenarios/in/ test_documents_that_do_not_fit_in.py, test_register_totals_in.py and
test_register_dates_in.py.

Such a flag is about the return or one of its tables, not about the lines of one figure. It stands on one figure, known or
not (``Figure.flagged``), so that an approver reads it once. Whoever raises it says on which: app.returns.drafting for the
return as a whole, app.returns.gstr3b for a table, app.returns.bas for the BAS. There it stays until the next draft, also when
somebody enters the amount by hand. So a message says what the draft found, never that a figure is missing now.

A message has no file name and nothing else from a file: a name can be a person's, and who may read the return can open
the file. That a flag cites a file does not mean that the return used it (app.withdrawals).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence

from app.returns.content import DocumentLine, Flag, FlagCode
from app.task_types import DocType

# Of files that contradict each other, by ``doc_type``: what they are, the table that has no figure for it, and what is on them
# if they are registers, which are withdrawn in a way of their own.
_DO_NOT_FIT: dict[DocType, tuple[str, str, str | None]] = {
    "sales_register": ("sales registers", "Table 3.1", "sale"),
    "purchase_register": ("purchase registers", "Table 4(A)(5)", "purchase"),
    "gstr2b": ("different GSTR-2Bs for one month", "Table 4(A)(5)", None),
}
# Why figures were left empty, by how the entry of ``missing`` begins: the first line that fits. "{}" is how many such entries
# there are, "{1}" how many sales registers, and "{2}" how many there may be. An entry can hold an identifier or a text from Xero,
# so it is never quoted.
_LEFT_EMPTY = (
    ("document.sales_register", "no sales register for the period"),
    ("limit.sales_registers", "{1} sales registers (limit {2})"),
    ("document.purchase_register", "no purchase register for the period"),
    ("document.gstr2b", "no GSTR-2B for the period"),
    ("client.registration_id", "the client has no GSTIN on record"),
    (
        "match.gstr2b_credit_note:",
        "{} supplier's credit note(s) in GSTR-2B are not matched with the purchase register",
    ),
    ("ruling.gstr2b_reverse_charge", "reverse charge awaits a CA's ruling"),
    ("ruling.gstr2b_amendments", "amendments await a CA's ruling"),
    ("ruling.gstr2b_isd", "ISD credits await a CA's ruling"),
    ("ruling.gstr2b_imports", "imports of goods await a CA's ruling"),
    ("rule.au.gst.bas.whole_dollars:negative", "a total is below zero, and no rule covers that"),
    ("rule.", "no rule is in effect for the period"),
    (
        "mapping.sales_register:",
        "the sales register has credit or debit notes, which Lodgr does not add up yet",
    ),
    ("mapping.xero:", "Xero has entries that no rule covers"),
    ("mapping.", "Lodgr cannot compute the rule that is in effect"),
    ("profile.xero_organisation", "the client's Xero organisation is not on record"),
    ("profile.bas_g1_includes_gst", "it is not on record whether G1 includes GST"),
    ("connector.xero", "Xero gave no answer that Lodgr can read"),
    ("", "something else is missing"),  # what no entry above is about
)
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


def total_is_not_the_sum(lines: Sequence[DocumentLine]) -> Flag:
    """``lines`` are of registers of one table, and the Total of each is not the sum of its amounts."""
    message = (
        f"{len(lines)} register line(s) have a Total that is not the sum of their amounts. Check that the file is whole: "
        "anything cut off at its end is not in this return. If lines are missing or amounts are wrong, upload the right file and "
        "draft again; if the two do not fit, Lodgr says how to replace the old one. Freight or a round-off in a Total look the "
        "same. No Total is used for a figure."
    )
    return Flag(code=FlagCode.TOTAL_IS_NOT_THE_SUM, message=message, lineage=tuple(lines))


def dates_look_wrong(exchanged: Sequence[DocumentLine], of_another_year: Sequence[DocumentLine]) -> Flag:
    """Lines of registers of one table in which day and month look exchanged, and lines of which the year looks wrong. A line can
    be among both. It says how to withdraw a register in fewer words than ``withdrawing``, or it could not say what this is about."""
    lines = tuple(dict.fromkeys([*exchanged, *of_another_year]))
    looks = ["day and month look exchanged"] if exchanged else []
    if of_another_year:
        looks.append("the year looks wrong")
    message = (
        f"In {len(lines)} register line(s) {' or '.join(looks)}. With the other date they would enter or leave this return. "
        "Check the dates in the file. If they are wrong, upload a corrected file first, then withdraw the old one. Withdraw it "
        "only if all on it that is right is also on a register that stays. Once withdrawn, none of it counts, in any month. "
        "Then draft again."
    )
    return Flag(code=FlagCode.DATES_LOOK_WRONG, message=message, lineage=lines)


def drafted_without_figure(
    what: str, missing: Iterable[str], lines: Iterable[DocumentLine] = (), too_many: int = 0
) -> Flag:
    """Figures of ``what`` were left empty for what ``missing`` names, and that is about ``lines``. ``too_many``: how many sales
    registers there are, if that is a reason. What to do about them takes nearly all of a message, so it is only told where
    that is the one reason; the summary of the draft's task has it in any case."""
    # Imported here: as in documents_do_not_fit.
    from app.reconcile.register_fit import withdrawing
    from app.returns.sales_registers import MOST_REGISTERS

    reasons = Counter(
        next(words for start, words in _LEFT_EMPTY if entry.startswith(start))
        for entry in dict.fromkeys(missing)
    )
    why = "; ".join(words.format(n, too_many, MOST_REGISTERS) for words, n in reasons.items())
    if too_many and len(reasons) == 1:
        message = (
            f"{what} is empty: {why}. Merge some, each sale once. {withdrawing('sale')} Then draft again."
        )
    else:
        message = (
            f"Lodgr left figures of {what} empty: {why}. An amount entered by hand is not checked against this. Once it is "
            "settled, clear the amounts entered by hand and draft again."
        )
    return Flag(code=FlagCode.DRAFTED_WITHOUT_FIGURE, message=message, lineage=tuple(dict.fromkeys(lines)))


def _about_files(code: FlagCode, message: str, documents: Sequence[str]) -> Flag:
    lineage = tuple(DocumentLine(document_id=document_id, locator="file") for document_id in documents)
    return Flag(code=code, message=message, lineage=lineage)
