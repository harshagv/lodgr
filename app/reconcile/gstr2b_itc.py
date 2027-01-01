"""GSTR-2B vs purchase register ITC match (India) (ISS-0011).

``reconcile.requested {kind: "gstr2b_itc"}`` compares the client's purchase register rows dated in
the period with the documents of the GSTR-2B statement(s) whose ``rtnprd`` month lies in the period
and whose ``data.gstin`` is the client's own registration (``clients.registration_id``; ISS-0014).
A GSTR-2B is generated for one registered person, so a statement of any other GSTIN, or naming
none, is never used; a client with no GSTIN on record cannot be matched at all (interface:
tests/scenarios/in/test_itc_match_in.py, tests/canaries/test_document_tenancy.py and
tests/m2_support.py item 5; arithmetic: tests/golden/in-reco-2026q2/README.md). Documents are read only through the firm-scoped
``ctx.data``; nothing here calls a model, and no figure comes from anywhere but the two documents.

Several purchase registers with rows in the period (ISS-0063, ISS-0115; app/reconcile/purchase_registers.py):
documents that several of them have are counted once, registers with none in common are added, and registers
that do not fit make the run unknown, whatever the order of the uploads. ``data.register_findings`` says which
rows and why.

Document numbers are compared without regard to upper and lower case (ISS-0069; ``Numbered.compared_number``)
and shown as written. :func:`written_differently` finds the documents recognised only because of that, and
``register_findings`` and the summary say so.

**Set aside** (ISS-0013; app/reconcile/gstr2b_documents.py decides which). A reverse-charge document, an
amendment, an ISD credit or an import of goods awaits a CA's ruling. :func:`leave_out` takes the register
rows of these documents (same supplier GSTIN, number and type, compared as in the match) out before
anything is paired or summed, so neither side can reach a pair, a total or GSTR-3B. The run is ``unknown``,
``missing`` names each ruling, ``data.not_matched`` lists each document with its rows, and the rest of the
match is given as always. Where the contract leaves room, the reading without a figure is taken:

- An ordinary document with the supplier, number and type of a set-aside one (an invoice and its amendment
  in one statement) does not get the register's row back: which of the two was booked is not known. It is
  ``missing_in_register``, and its suggested fix points at ``not_matched``.
- A row booked under another GSTIN, number or type is not known to be the set-aside document's. It is held
  as ``missing_in_gstr2b``, never eligible; if it has the number, its suggested fix says so too.
- An amendment takes out the rows with its own number. The number it amends is not read: an original in the
  same statement under another number is matched like any document.
- A row is listed once, with the first document it belongs to. The register has no type for an ISD document
  or a bill of entry, so a row of any type with its supplier and number is its row.

**Credit notes in doubt** (ISS-0104; the user's decision of 2026-12-31, until a CA has ruled). An invoice that is
held means less ITC, a supplier's credit note that is held means more. So while GSTR-2B has a credit note that would
reduce the ITC and is not matched (``Pair.credit_note_in_doubt``), the match does not give the period's ITC: the run
is ``unknown``, ``missing`` names each such note, and Table 4(A)(5) of the GSTR-3B has no figure. Pairs and totals
stay as they are; no figure becomes another one.

**Booked in another month** (ISS-0116; tests/scenarios/in/test_late_invoice_in.py; the user's decision of 2026-12-31,
until a CA has ruled). The books date an invoice in one month and the supplier reports it in the next. Only register rows
dated in the period are compared, so its ITC is in neither month's. That stays so. But :func:`look_elsewhere` finds its rows
in other months, and the finding ``booked_in_another_month``, the summary and the advice of its entry say so.

Matching, in this order, each document used at most once:

1. Same key (supplier GSTIN, document number, document type): identical taxable value and taxes
   pair as ``matched``, a row with the document that writes the number as it does if there is one; if
   exactly one register row and one GSTR-2B document of the key are left, they are an ``amount_mismatch``.
2. Left-overs with the same document number, date, type and taxable value but a different supplier
   GSTIN, exactly one on each side, are a ``gstin_mismatch``.
3. Everything else is ``missing_in_gstr2b`` (register only) or ``missing_in_register``.

Wherever a pairing would be a guess (several candidates), the documents stay unpaired. ITC = IGST +
CGST + SGST + cess; a credit note counts negative, a debit note counts like an invoice (CGST Act
s.16(2)(a)). Eligible ITC is only what the register and an ``itcavl`` "Y" GSTR-2B document agree on
exactly (CGST Rules rule 36(4)(b)); amount and GSTIN mismatches are held in full for the preparer, never
resolved by picking one side's figure. It is the period's only while no credit note is in doubt (above).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Hashable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any, Literal, NamedTuple

from app.agents.base import AgentContext
from app.reconcile.gstr2b_documents import (
    TAX_HEADS,
    Gstr2b,
    SetAside,
    SetAsideReason,
    TaxDocument,
    UnreadableDocument,
    gstr2b_documents,
    own_gstin,
    read_gstr2b,
    read_purchase_register,
)
from app.reconcile.purchase_registers import CombinedRegisters, DocumentKey, combine, document_key
from app.reconcile.register_fit import withdrawing
from app.reconcile.shared import Lineage, money
from app.schemas import AgentResult, Outcome
from app.task_types import DocType, ReconcileRequested
from app.tenant_data import ClientFacts, DocumentInfo, TenantReader

Category = Literal["matched", "amount_mismatch", "gstin_mismatch", "missing_in_gstr2b", "missing_in_register"]

WITHDRAWING = withdrawing("purchase")  # in every text below that speaks of withdrawing a register

# Of ITC that is left out only because the books and GSTR-2B have it in different months. Which one takes it is not for
# Lodgr to say. "Add": who enters this ITC in place of the figure loses the rest of it.
BY_HAND = (
    "In which month this ITC is claimed is a question for a practising CA. Until the CA has answered, check that it was "
    "not claimed already, and then add it by hand to Table 4(A)(5) of the GSTR-3B."
)

SUGGESTED_FIX: dict[Category, str] = {
    "amount_mismatch": (
        "The register and GSTR-2B disagree on this document's taxable value or tax. Check the "
        "supplier's document: correct the register entry, or ask the supplier to amend what they "
        "reported. Its ITC is held until both agree."
    ),
    "gstin_mismatch": (
        "The register books this document under a different supplier GSTIN from the one in GSTR-2B. "
        "Confirm the GSTIN printed on the document and correct the register entry, or ask the "
        "supplier to amend what they reported. Its ITC is held until both agree."
    ),
    "missing_in_gstr2b": (
        "The supplier has not reported this document in GSTR-2B for the period, so its ITC is not in the figure. Ask "
        "the supplier to report it. If they do so in a later month, Lodgr takes its ITC by itself in neither month, "
        "because only register rows dated in the month are compared: it is then entered by hand in Table 4(A)(5) of the "
        "GSTR-3B. In which month is a question for a practising CA."
    ),
    "missing_in_register": (
        "This GSTR-2B document is not in the purchase register for the period. Check whether the "
        "purchase was received and should be booked, or was booked in another period; no ITC is "
        "taken on it until the register and GSTR-2B agree."
    ),
}

# Instead of "missing_in_register", for an invoice or debit note whose ITC is left out because of its month.
_OTHER_MONTH = "The purchase register has this document, but dates it in {months}, outside the period"
OTHER_MONTH_FIX = (
    f"{_OTHER_MONTH}. Only register rows dated in the period are compared, so its ITC is not in the figure. Do not book "
    f"it again. {BY_HAND}"
)
OTHER_MONTH_AND_AMOUNTS_FIX = (
    f"{_OTHER_MONTH}, and with other amounts. Check the supplier's document: correct the register entry, or ask the "
    "supplier to amend what they reported. Its ITC is held until both agree. Even then it is not in the figure, because "
    f"only register rows dated in the period are compared. {BY_HAND}"
)
DATED_OUTSIDE_FIX = (
    "This GSTR-2B document is not matched with the purchase register, and its date is outside the period. Check whether "
    "the purchase was received and should be booked, or is booked with another number. Booking it with its own date does "
    f"not bring its ITC into the figure, because only register rows dated in the period are compared. {BY_HAND}"
)

# Instead of those, for a credit note in doubt: what they say is right where nothing is claimed while one waits.
_REDUCES_ITC = (
    "This is a supplier's credit note in GSTR-2B. It reduces the ITC, and it is not matched with the purchase "
    "register, so no ITC figure is given for the period. "
)
CREDIT_NOTE_FIX = _REDUCES_ITC + (
    "Check the supplier's document. If it is reported right, book it as reported (supplier GSTIN, number, date and "
    "amounts) and upload the register again. The old one does not fit with the new one, so it has to be withdrawn. "
    f"{WITHDRAWING} Then run the match again. If the note is not reported right, or until then, enter Table 4(A)(5) of the "
    "GSTR-3B by hand."
)
LATE_CREDIT_NOTE_FIX = _REDUCES_ITC + (
    "Its date is outside the period, and only register rows dated in the period are compared, so booking it as "
    "reported does not settle this: enter Table 4(A)(5) of the GSTR-3B by hand."
)

SEE_NOT_MATCHED = (
    " GSTR-2B also has a document with this number that is set aside for a person to decide, with any "
    "register row of the same supplier, number and type (see not_matched). Check first whether it is this one."
)

# Why a document is set aside: what ``missing`` names, in this order, and what the summary calls it.
RULINGS: dict[SetAsideReason, tuple[str, str]] = {
    "reverse_charge": ("ruling.gstr2b_reverse_charge", "reverse charge"),
    "amendment": ("ruling.gstr2b_amendments", "amendments"),
    "isd": ("ruling.gstr2b_isd", "ISD credits"),
    "import_of_goods": ("ruling.gstr2b_imports", "imports of goods"),
}

# ``missing`` names a credit note in doubt as this and "<supplier GSTIN>/<number>".
CREDIT_NOTE = "match.gstr2b_credit_note:"

RegisterFinding = Literal[
    "repeated_documents",
    "number_written_differently",
    "booked_in_another_month",
    "document_differs",
    "not_on_every_register",
]

_UNTIL_THEN = "Then run the match again; until then there is no ITC figure for the period."
REGISTER_FIX: dict[RegisterFinding, str] = {
    "repeated_documents": (
        "These rows repeat documents of a purchase register uploaded earlier, with the same values, and "
        "were counted once. Nothing to do if a register was saved or exported again, or parts of the month were "
        "uploaded beside the whole."
    ),
    "number_written_differently": (
        "The number of each of these documents is not written alike everywhere, but only upper and lower case "
        "differ. That is ignored, so it was counted as one document. Nothing to do if that is right. If the "
        "numbers really belong to two documents, correct the wrong one in the books and upload the register "
        f"again. {WITHDRAWING} Then run the match again."
    ),
    "booked_in_another_month": (
        "These documents are in GSTR-2B for the period, and the purchase register dates them outside it (booked_in). "
        "Only register rows dated in the period are compared, so their ITC (credit) is not in the figure. Do not book "
        f"them again. {BY_HAND}"
    ),
    "document_differs": (
        "The purchase registers do not say the same of this document: its date or amounts differ, or it has more "
        "rows on one of them. Check the supplier's document: every register that is wrong or out of date has to be "
        f"corrected or withdrawn. {WITHDRAWING} {_UNTIL_THEN}"
    ),
    "not_on_every_register": (
        "These documents are on only one of two purchase registers that have other documents in common. If one is the "
        "whole month and the other a part of it, withdraw the part if all its purchases are on the whole, or upload the "
        "other parts. Never withdraw the whole while a part is missing. If documents were added or taken out since, "
        "withdraw the older register. If the same month is there in two sets of registers, say by branch and by "
        "half-month, withdraw all of one set if all its purchases are on the other. If documents in common are on one of "
        "them by mistake, take them out of that one. If two parts of the month overlap, take them out of one of the two, "
        f"so that they stay on the other. {WITHDRAWING} {_UNTIL_THEN}"
    ),
}


@dataclass(frozen=True)
class Pair:
    category: Category
    register: TaxDocument | None
    gstr2b: TaxDocument | None
    elsewhere: tuple[TaxDocument, ...] = ()  # its register rows in other months, if :attr:`itc_left_out`

    @property
    def document(self) -> TaxDocument:
        """The register row if there is one, else the GSTR-2B document."""
        doc = self.register or self.gstr2b
        if doc is None:
            raise ValueError("a pair has at least one side")
        return doc

    @property
    def amount(self) -> Decimal:
        """Amount mismatch: GSTR-2B ITC - register ITC; otherwise the ITC of :attr:`document`
        (identical on both sides when matched). Credit notes are negative."""
        if self.category == "amount_mismatch" and self.register and self.gstr2b:
            return self.gstr2b.signed_itc - self.register.signed_itc
        return self.document.signed_itc

    @property
    def eligible(self) -> bool:
        """Whether its ITC is eligible: matched exactly, with an ``itcavl`` "Y" GSTR-2B document."""
        return self.category == "matched" and self.gstr2b is not None and self.gstr2b.itc_available

    @property
    def credit_note_in_doubt(self) -> TaxDocument | None:
        """The GSTR-2B document if it is a credit note with ``itcavl`` "Y" that is not matched, and there is tax on
        it or on the register row beside it: without it the eligible ITC is too high. Else None."""
        doc = self.gstr2b
        if doc is None or self.category == "matched" or doc.document_type != "credit_note":
            return None
        taxed = any(side.amounts.itc for side in (doc, self.register) if side is not None)
        return doc if taxed and doc.itc_available else None

    @property
    def itc_left_out(self) -> bool:
        """Whether this is an invoice or debit note of GSTR-2B with ITC to take, and no row of the period goes with it."""
        doc = self.gstr2b
        if doc is None or self.category != "missing_in_register" or doc.document_type == "credit_note":
            return False
        return doc.itc_available and doc.amounts.itc > 0

    @property
    def booked_elsewhere(self) -> tuple[TaxDocument, ...]:
        """The rows ``elsewhere`` with the amounts of GSTR-2B: only the month keeps its ITC out."""
        return tuple(row for row in self.elsewhere if row.amounts == self.document.amounts)


def _group(
    docs: Iterable[TaxDocument], key: Callable[[TaxDocument], Hashable]
) -> dict[Any, list[TaxDocument]]:
    groups: dict[Any, list[TaxDocument]] = defaultdict(list)
    for doc in docs:
        groups[key(doc)].append(doc)
    return groups


def _key(doc: TaxDocument) -> tuple[str, str, str]:
    return (doc.gstin, doc.compared_number, doc.document_type)


def _loose_key(doc: TaxDocument) -> tuple[str, date, Decimal, str]:
    return (doc.compared_number, doc.date, doc.amounts.taxable_value, doc.document_type)


def _same_amounts(
    rows: list[TaxDocument], documents: list[TaxDocument]
) -> list[tuple[TaxDocument, TaxDocument]]:
    """The rows and GSTR-2B documents of one key that agree exactly. If there are more on one side, the first
    ones in the statement are taken, however the number is written, so that this never changes a figure; of the
    rows, first those that write it as the document does."""
    found: list[tuple[TaxDocument, TaxDocument]] = []
    by_amounts = _group(documents, lambda doc: doc.amounts)
    for amounts, equal in _group(rows, lambda row: row.amounts).items():
        alike = {number: iter(same) for number, same in _group(equal, lambda row: row.number).items()}
        taken = [
            (next(alike.get(doc.number, iter(())), None), doc)
            for doc in by_amounts.get(amounts, [])[: len(equal)]
        ]
        used = {id(row) for row, _ in taken}
        others = (row for row in equal if id(row) not in used)
        found += [(row or next(others), doc) for row, doc in taken]
    return found


def match(register: list[TaxDocument], gstr2b: list[TaxDocument]) -> list[Pair]:
    """Pair every register row and GSTR-2B document exactly once (rules in the module docstring),
    in register order, then the GSTR-2B-only documents in statement order."""
    pairs: list[Pair] = []
    left_register: list[TaxDocument] = []
    left_gstr2b: list[TaxDocument] = []
    by_key = _group(gstr2b, _key)
    for key, rows in _group(register, _key).items():
        candidates = by_key.pop(key, [])
        same = _same_amounts(rows, candidates)
        pairs += [Pair("matched", row, doc) for row, doc in same]
        paired = {id(side) for both in same for side in both}
        unpaired = [row for row in rows if id(row) not in paired]
        candidates = [doc for doc in candidates if id(doc) not in paired]
        if len(unpaired) == 1 and len(candidates) == 1:
            pairs.append(Pair("amount_mismatch", unpaired[0], candidates[0]))
        else:
            left_register += unpaired
            left_gstr2b += candidates
    left_gstr2b += [doc for docs in by_key.values() for doc in docs]

    loose = _group(left_gstr2b, _loose_key)
    for key, rows in _group(left_register, _loose_key).items():
        candidates = loose.get(key, [])
        if len(rows) == 1 and len(candidates) == 1 and rows[0].gstin != candidates[0].gstin:
            pairs.append(Pair("gstin_mismatch", rows[0], candidates.pop()))
        else:
            pairs += [Pair("missing_in_gstr2b", row, None) for row in rows]
    pairs += [Pair("missing_in_register", None, doc) for docs in loose.values() for doc in docs]

    position = {id(row): (0, i) for i, row in enumerate(register)} | {
        id(doc): (1, i) for i, doc in enumerate(gstr2b)
    }
    return sorted(pairs, key=lambda p: position[id(p.document)])


def look_elsewhere(pairs: list[Pair], outside: Iterable[TaxDocument]) -> list[Pair]:
    """The pairs. Each whose ITC is left out gets the rows of its document among ``outside``, those of other months."""
    wanted = {document_key(pair.document) for pair in pairs if pair.itc_left_out}
    if not wanted:
        return pairs
    rows = _group((row for row in outside if document_key(row) in wanted), document_key)
    return [
        replace(pair, elsewhere=tuple(rows.get(document_key(pair.document), ())))
        if pair.itc_left_out
        else pair
        for pair in pairs
    ]


# -- Documents awaiting a ruling ------------------------------------------------------------------


@dataclass(frozen=True)
class NotMatched:
    """A set-aside GSTR-2B document and the register rows that are its own."""

    document: SetAside
    rows: tuple[TaxDocument, ...]

    def lineage(self) -> list[Lineage]:
        return [self.document.lineage(), *(row.lineage() for row in self.rows)]

    def view(self) -> dict[str, Any]:
        return {
            "reason": self.document.reason,
            "section": self.document.section,
            "document_number": self.document.number,
            "lineage": self.lineage(),
        }


def leave_out(
    register: Iterable[TaxDocument], set_aside: list[SetAside]
) -> tuple[list[TaxDocument], tuple[NotMatched, ...]]:
    """The register rows left to match, and each set-aside document with the rows that are its own (module
    docstring). One step per row and document, however many share a number."""
    owner: dict[tuple[str, str, str], int] = {}
    for i, document in enumerate(set_aside):
        for document_type in document.types:
            owner.setdefault((document.gstin, document.compared_number, document_type), i)
    left: list[TaxDocument] = []
    rows: dict[int, list[TaxDocument]] = defaultdict(list)
    for row in register:
        i = owner.get(_key(row), -1)
        (left if i < 0 else rows[i]).append(row)
    return left, tuple(NotMatched(doc, tuple(rows.get(i, ()))) for i, doc in enumerate(set_aside))


def rulings(not_matched: Iterable[NotMatched]) -> list[str]:
    """What ``missing`` names for these documents."""
    reasons = {n.document.reason for n in not_matched}
    return [ruling for reason, (ruling, _) in RULINGS.items() if reason in reasons]


def _set_aside_note(not_matched: Collection[NotMatched]) -> str:
    if not not_matched:
        return ""
    count = Counter(n.document.reason for n in not_matched)
    kinds = ", ".join(f"{name}: {count[reason]}" for reason, (_, name) in RULINGS.items() if reason in count)
    return (
        f"{len(not_matched)} GSTR-2B document(s) set aside ({kinds}). Lodgr does not decide their ITC: a "
        "person has to. See not_matched. "
    )


def _left_out_note(not_matched: Collection[NotMatched]) -> str:
    if not not_matched:
        return ""
    rows = sum(len(n.rows) for n in not_matched)
    return f"The matches and totals leave them and their {rows} register row(s) out. "


# -- Credit notes in doubt ------------------------------------------------------------------------


def credit_notes_in_doubt(pairs: Iterable[Pair]) -> list[str]:
    """What ``missing`` names for them, each once: the supplier, as two can use one number, and the number as
    GSTR-2B writes it, with U+FFFD for a NUL (see app/storable.py)."""
    notes: dict[tuple[str, str], str] = {}
    for pair in pairs:
        if (doc := pair.credit_note_in_doubt) is not None:
            named = f"{CREDIT_NOTE}{doc.gstin}/{doc.number}".replace("\x00", "\ufffd")
            notes.setdefault((doc.gstin, doc.compared_number), named)
    return list(notes.values())


def credit_note_lines(pairs: Iterable[Pair], booked: Iterable[TaxDocument]) -> list[Lineage]:
    """Where credit notes in doubt are: in GSTR-2B, and every row that may be theirs, the one that they are paired with and
    those of ``booked``, register rows of any month, with the same number."""
    notes = [(doc, pair.register) for pair in pairs if (doc := pair.credit_note_in_doubt) is not None]
    wanted = {document_key(doc) for doc, _ in notes}
    rows = _group((row for row in booked if document_key(row) in wanted), document_key) if wanted else {}
    found = [side for doc, row in notes for side in (doc, row, *rows.get(document_key(doc), ()))]
    return [side.lineage() for side in found if side is not None]


def credit_note_summary(missing: Iterable[str]) -> str:
    """What the summary of a match or a draft says of the credit notes that its ``missing`` names."""
    count = sum(reason.startswith(CREDIT_NOTE) for reason in missing)
    if not count:
        return ""
    return (
        f" {count} supplier's credit note(s) in GSTR-2B are not matched with the purchase register. They reduce "
        "the ITC, so no eligible ITC is given for the period. Book them as reported, upload the register again and then "
        "withdraw the old one, or enter Table 4(A)(5) of the GSTR-3B by hand (the only way for one dated outside the "
        f"period). {WITHDRAWING}"
    )


# -- Numbers written differently -------------------------------------------------------------------


@dataclass(frozen=True)
class WrittenDifferently:
    """A document recognised only because upper and lower case is ignored: its rows on every register, the
    first uploaded one's first, and its GSTR-2B documents."""

    rows: tuple[TaxDocument, ...]
    gstr2b: tuple[TaxDocument | SetAside, ...]

    def view(self) -> dict[str, Any]:
        """How each side writes the number. If GSTR-2B has it in several ways, one that no register has."""
        register = list(dict.fromkeys(row.number for row in self.rows))
        gstr2b = [doc.number for doc in self.gstr2b]
        return {
            "gstin": self.rows[0].gstin,
            "document_type": self.rows[0].document_type,
            "register": register,
            "gstr2b": next((n for n in gstr2b if n not in register), gstr2b[0] if gstr2b else None),
        }


def written_differently(
    registers: CombinedRegisters, pairs: Iterable[Pair], not_matched: Iterable[NotMatched]
) -> tuple[WrittenDifferently, ...]:
    """The documents with a row that is paired with a GSTR-2B document, or set aside with one, or that several
    registers have, only because upper and lower case is ignored; in register order. Each comes with all its
    rows and every GSTR-2B document found for it, paired or not. A few steps per row and document."""
    of_document: dict[DocumentKey, list[TaxDocument | SetAside]] = defaultdict(list)
    found = set(registers.recased)
    for pair in pairs:
        if pair.gstr2b is not None:
            key = document_key(pair.document)
            of_document[key].append(pair.gstr2b)
            if pair.document.number != pair.gstr2b.number:
                found.add(key)
    for n in not_matched:
        for key, rows in _group(n.rows, document_key).items():
            of_document[key].append(n.document)
            if any(row.number != n.document.number for row in rows):
                found.add(key)
    if not found:
        return ()
    by_document = _group((*registers.rows, *registers.repeated), document_key)
    return tuple(
        WrittenDifferently(tuple(rows), tuple(of_document.get(key, ())))
        for key, rows in by_document.items()
        if key in found
    )


# -- Output ---------------------------------------------------------------------------------------


def _side(doc: TaxDocument | None) -> dict[str, str] | None:
    if doc is None:
        return None
    heads = {head: money(value) for head, value in doc.amounts.heads().items()}
    return {"gstin": doc.gstin, "taxable_value": money(doc.amounts.taxable_value)} | heads


def suggested_fix(pair: Pair, first: date, last: date) -> str:
    """What to do about a mismatch in the period from ``first`` to ``last``."""
    if (note := pair.credit_note_in_doubt) is not None:
        return CREDIT_NOTE_FIX if first <= note.date <= last else LATE_CREDIT_NOTE_FIX
    if rows := pair.booked_elsewhere or pair.elsewhere:
        booked_in = dict.fromkeys(f"{day:%B %Y}" for day in sorted(row.date for row in rows))
        fix = OTHER_MONTH_FIX if pair.booked_elsewhere else OTHER_MONTH_AND_AMOUNTS_FIX
        return fix.format(months=" and ".join(booked_in))
    if pair.itc_left_out and not month_of(first) <= month_of(pair.document.date) <= month_of(last):
        return DATED_OUTSIDE_FIX
    return SUGGESTED_FIX[pair.category]


def entry(
    pair: Pair, set_aside_numbers: Collection[str] = (), first: date = date.min, last: date = date.max
) -> dict[str, Any]:
    """The pair as a result for the period from ``first`` to ``last`` shows it. ``set_aside_numbers``: a mismatch
    with one of these document numbers (``compared_number``) says that a set-aside document has it too."""
    doc = pair.document
    out: dict[str, Any] = {
        "category": pair.category,
        "document_type": doc.document_type,
        "document_number": doc.number,
        "document_date": doc.date.isoformat(),
        "register": _side(pair.register),
        "gstr2b": _side(pair.gstr2b),
        "itc_available": pair.gstr2b.itc_available if pair.gstr2b else None,
        "amount": money(pair.amount),
        "lineage": [side.lineage() for side in (pair.register, pair.gstr2b) if side is not None],
    }
    if pair.category != "matched":
        seen = SEE_NOT_MATCHED if doc.compared_number in set_aside_numbers else ""
        out["suggested_fix"] = suggested_fix(pair, first, last) + seen
    return out


def _booked_elsewhere_view(pair: Pair) -> dict[str, Any]:
    """A document of the finding ``booked_in_another_month``: the months its rows are dated in, and its ITC."""
    doc = pair.document
    return {
        "gstin": doc.gstin,
        "document_type": doc.document_type,
        "document_number": doc.number,
        "booked_in": sorted({row.date.isoformat()[:7] for row in pair.booked_elsewhere}),
        "credit": _total_view(itc_total([doc])),
    }


def eligible_pairs(pairs: Iterable[Pair]) -> list[Pair]:
    """The pairs whose ITC is eligible."""
    return [pair for pair in pairs if pair.eligible]


def itc_total(docs: Iterable[TaxDocument]) -> dict[str, Decimal]:
    """Signed ITC per tax head (credit notes subtract, invoices and debit notes add)."""
    total = dict.fromkeys(TAX_HEADS, Decimal("0.00"))
    for doc in docs:
        for head, value in doc.amounts.heads().items():
            total[head] += doc.sign * value
    return total


def _total_view(heads: dict[str, Decimal]) -> dict[str, str]:
    return {head: money(value) for head, value in heads.items()} | {
        "total": money(sum(heads.values(), Decimal(0)))
    }


def totals(
    register: list[TaxDocument], gstr2b: list[TaxDocument], pairs: list[Pair]
) -> dict[str, dict[str, str]]:
    """Register ITC, GSTR-2B ITC (``itcavl`` "Y"), eligible ITC (matched with ``itcavl`` "Y") and
    ITC on hold (register - eligible), per tax head and in total."""
    register_itc = itc_total(register)
    eligible = itc_total(p.document for p in eligible_pairs(pairs))
    return {
        "register_itc": _total_view(register_itc),
        "gstr2b_itc": _total_view(itc_total(doc for doc in gstr2b if doc.itc_available)),
        "eligible_itc": _total_view(eligible),
        "itc_on_hold": _total_view({head: register_itc[head] - eligible[head] for head in TAX_HEADS}),
    }


# -- Reading the client's documents --------------------------------------------------------------


class MatchUnknown(Exception):
    """A required input is absent, unreadable or contradicted: there is no match, and the run is
    ``unknown`` with ``missing``. ``data`` is what can be said all the same: ``register_findings`` when the
    purchase registers disagree, ``not_matched`` when the GSTR-2B that is there has set-aside documents.
    ``documents`` are reasons for it that ``missing`` does not name, and ``lines`` what ``missing`` is about, if it is lines."""

    def __init__(
        self,
        summary: str,
        missing: list[str],
        data: dict[str, Any] | None = None,
        documents: tuple[str, ...] = (),
        lines: Iterable[Lineage] = (),
    ) -> None:
        super().__init__(summary)
        self.summary = summary
        self.missing = missing
        self.data = data or {}
        self.documents = documents
        self.lines = tuple(lines)


class CannotBeRead(MatchUnknown):
    """There is no match because an upload cannot be read. ``why`` says what is wrong in it, and where."""

    def __init__(self, summary: str, document_id: str, why: str) -> None:
        super().__init__(summary, [f"document:{document_id}"])
        self.why = why


class FilesDoNotFit(MatchUnknown):
    """There is no match because uploads of one ``doc_type`` contradict each other: purchase registers, or GSTR-2Bs for one
    month. ``named`` are those a person has to decide between, and ``missing`` names just these."""

    def __init__(
        self,
        summary: str,
        doc_type: DocType,
        named: tuple[str, ...],
        data: dict[str, Any] | None = None,
        documents: tuple[str, ...] = (),
    ) -> None:
        super().__init__(summary, [f"document:{document_id}" for document_id in named], data, documents)
        self.doc_type = doc_type
        self.named = named


def months(start: date, end: date) -> list[tuple[int, int]]:
    """Every (year, month) with at least one day in ``start``..``end``."""
    found: list[tuple[int, int]] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        found.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return found


def month_of(day: date) -> tuple[int, int]:
    return day.year, day.month


def document_bytes(data: TenantReader, doc: DocumentInfo) -> bytes:
    """The stored document's bytes; a document that is gone is unreadable."""
    content = data.document_content(doc.client_id, doc.id)
    if content is None:
        raise UnreadableDocument("the stored document is gone")
    return content


@contextmanager
def _readable(doc: DocumentInfo, label: str) -> Iterator[None]:
    """An unreadable document makes the whole run unknown, naming the document."""
    try:
        yield
    except UnreadableDocument as exc:
        wrong_file = "A partner or manager can withdraw it if it is the wrong file."
        raise CannotBeRead(
            f"The {label} document {doc.id} could not be read ({exc}), so no ITC figure was prepared. A person needs "
            f"to look at it. {WITHDRAWING if doc.doc_type == 'purchase_register' else wrong_file}",
            doc.id,
            str(exc),
        ) from None


def _register_finding(
    name: RegisterFinding, cited: Iterable[TaxDocument | SetAside], **extra: Any
) -> dict[str, Any]:
    lineage = [document.lineage() for document in cited]
    return {"finding": name, **extra, "lineage": lineage, "suggested_fix": REGISTER_FIX[name]}


def _registers_disagree(
    found: CombinedRegisters, documents: list[DocumentInfo], uploads: list[tuple[str, int]]
) -> FilesDoNotFit:
    """Unknown, naming the registers a person must decide between, by their first upload, and only the findings
    that say why. ``uploads`` (document id, index into ``documents``) says which files were uploaded more than
    once: each upload of a register concerned is a reason, as it takes the withdrawal of all to be rid of it."""
    findings = [
        _register_finding(
            "document_differs",
            rows,
            gstin=rows[0].gstin,
            document_type=rows[0].document_type,
            document_number=rows[0].number,
        )
        for rows in found.differing
    ]
    reasons = []
    if found.differing:
        reasons.append(f"{len(found.differing)} document(s) have different values or numbers of entries")
    if found.lacking:
        findings.append(_register_finding("not_on_every_register", found.lacking))
        reasons.append(f"{len(found.lacking)} row(s) are of documents that another one of them lacks")
    return FilesDoNotFit(
        f"{len(found.concerned)} of the client's purchase registers for the period disagree: "
        f"{'; '.join(reasons)}. A person must decide what is right, so no ITC figure was prepared. See "
        f"register_findings for the rows and what to do. {WITHDRAWING}",
        "purchase_register",
        tuple(documents[i].id for i in found.concerned),
        {"register_findings": findings},
        tuple(document_id for document_id, i in uploads if i in found.concerned),
    )


class Unread(NamedTuple):
    """An upload that a figure needs and that cannot be read. ``why`` says what is wrong in it, and where."""

    doc_type: DocType
    document_id: str
    why: str


@dataclass(frozen=True)
class Books:
    """The client's purchase registers, each different file read once, by first upload: before anything is decided, so that
    a draft can tell of all of them whatever the match comes to (ISS-0114, ISS-0122, ISS-0142)."""

    documents: list[DocumentInfo]
    rows: list[list[TaxDocument]]  # of each of ``documents``, and none of one that cannot be read
    uploads: list[tuple[str, int]]  # every upload, and which of ``documents`` it is
    unreadable: dict[int, CannotBeRead]  # which of ``documents`` cannot be read, and what a match says then

    @property
    def unread(self) -> list[Unread]:
        """Every upload that cannot be read."""
        return [
            Unread("purchase_register", document_id, self.unreadable[i].why)
            for document_id, i in self.uploads
            if i in self.unreadable
        ]


def read_books(data: TenantReader, client_id: str) -> Books:
    """Read every purchase register of the client, also after one that cannot be read."""
    documents: list[DocumentInfo] = []
    index: dict[str, int] = {}
    uploads: list[tuple[str, int]] = []
    for doc in data.documents(client_id):
        if doc.doc_type == "purchase_register":
            if doc.sha256 not in index:
                index[doc.sha256] = len(documents)
                documents.append(doc)
            uploads.append((doc.id, index[doc.sha256]))
    rows: list[list[TaxDocument]] = [[] for _ in documents]
    unreadable: dict[int, CannotBeRead] = {}
    for i, doc in enumerate(documents):
        try:
            with _readable(doc, "purchase register"):
                rows[i] = read_purchase_register(document_bytes(data, doc), doc.id)
        except CannotBeRead as unknown:
            unreadable[i] = unknown
    return Books(documents, rows, uploads, unreadable)


def _register_rows(books: Books, start: date, end: date) -> tuple[CombinedRegisters, list[TaxDocument]]:
    """Rows dated in the period from every purchase register, each document once; and all rows of other months. Raises
    :class:`MatchUnknown` when a register is unreadable (whatever its period) or registers disagree."""
    for unknown in books.unreadable.values():
        raise unknown
    found = combine([[row for row in rows if start <= row.date <= end] for rows in books.rows])
    if not found.agreed:
        raise _registers_disagree(found, books.documents, books.uploads)
    first, last = month_of(start), month_of(end)
    return found, [row for rows in books.rows for row in rows if not first <= month_of(row.date) <= last]


NotUsed = Literal["outside_period", "other_gstin"]


class Statements:
    """The client's GSTR-2Bs as a match of ``start``..``end`` takes them. ``seen`` has, by the hash of each file that was read,
    the first and the last day of its month, and why the match does not use it, if it does not. So a draft can tell of all of
    them, whatever the match comes to (ISS-0126). What is in them is not kept: a client has one for every month."""

    def __init__(self, data: TenantReader, client: ClientFacts, start: date, end: date) -> None:
        self.gstin = own_gstin(client.registration_id)
        self.months = months(start, end)
        self.uploads = [doc for doc in data.documents(client.id) if doc.doc_type == "gstr2b"]
        self.seen: dict[str, tuple[tuple[str, str], NotUsed | None]] = {}
        self._data = data

    def files(self) -> list[DocumentInfo]:
        """Each different file, by its first upload: a re-upload of the same bytes is the same document."""
        first: dict[str, DocumentInfo] = {}
        for doc in self.uploads:
            first.setdefault(doc.sha256, doc)
        return list(first.values())

    def read(self, doc: DocumentInfo) -> tuple[Gstr2b, NotUsed | None]:
        """The statement, and why the match does not use it: it is for another month, or not of the client's GSTIN (none is, if
        the client has no GSTIN on record: a statement naming none never matches such a client)."""
        statement = read_gstr2b(document_bytes(self._data, doc))
        not_used: NotUsed | None = None
        if (statement.year, statement.month) not in self.months:
            not_used = "outside_period"
        elif self.gstin is None or statement.gstin != self.gstin:
            not_used = "other_gstin"
        self.seen[doc.sha256] = statement.days, not_used
        return statement, not_used


@dataclass(frozen=True)
class Gstr2bRows:
    """The documents of the client's own GSTR-2B statements for the period, those to match and those set
    aside, the uploads they are read from (one per month; a statement can have no document at all), the
    months (MM/YYYY) with no such statement, and how many statements for the period's months were not used
    because their ``data.gstin`` is not the client's (or is absent)."""

    rows: list[TaxDocument]
    set_aside: list[SetAside]
    statements: tuple[str, ...]
    absent: list[str]
    not_own: int


def _gstr2b_rows(statements: Statements) -> Gstr2bRows:
    """Read every GSTR-2B of the client (an unreadable one makes the run unknown, as its month and
    GSTIN cannot be known), then keep only the statements that the match uses."""
    own: dict[tuple[int, int], list[tuple[DocumentInfo, Gstr2b]]] = defaultdict(list)
    not_own = 0
    for doc in statements.files():
        with _readable(doc, "GSTR-2B"):
            statement, not_used = statements.read(doc)
        if not_used is None:
            own[(statement.year, statement.month)].append((doc, statement))
        elif not_used == "other_gstin":
            not_own += 1  # another registration's statement: no figure, no lineage, not a duplicate
    rows: list[TaxDocument] = []
    set_aside: list[SetAside] = []
    for (year, month), found in sorted(own.items()):
        if len(found) > 1:
            raise FilesDoNotFit(
                f"More than one different GSTR-2B for {month:02d}/{year} was uploaded; a person must "
                "say which one applies, so no ITC figure was prepared. A partner or manager can withdraw "
                "the other, with a reason; then run the match again.",
                "gstr2b",
                tuple(doc.id for doc, _ in found),
            )
        doc, statement = found[0]
        with _readable(doc, "GSTR-2B"):
            documents = gstr2b_documents(statement, doc.id)
        rows += documents.to_match
        set_aside += documents.set_aside
    absent = [f"{month:02d}/{year}" for year, month in statements.months if (year, month) not in own]
    taken = tuple(doc.id for found in own.values() for doc, _ in found)
    return Gstr2bRows(rows=rows, set_aside=set_aside, statements=taken, absent=absent, not_own=not_own)


def unreadable_statements(statements: Statements) -> list[Unread]:
    """Every GSTR-2B that a match of the period has to read and cannot, in upload order. :func:`match_period` stops at the
    first of them, or before it at registers; a return tells of them all (ISS-0114)."""
    found = []
    for doc in statements.uploads:
        try:
            statement, not_used = statements.read(doc)
            if not_used is None:
                gstr2b_documents(statement, doc.id)
        except UnreadableDocument as why:
            found.append(Unread("gstr2b", doc.id, str(why)))
    return found


@dataclass(frozen=True)
class PeriodMatch:
    """The ITC match of one client's period: both sides and how they paired, without the documents set
    aside. While there are any, or a credit note is in doubt, ``missing`` says so and the match does not give
    the period's ITC."""

    register: list[TaxDocument]
    gstr2b: list[TaxDocument]
    pairs: list[Pair]
    not_own_gstr2b: int = 0  # statements of another (or no) GSTIN for the period, not used
    repeated: tuple[TaxDocument, ...] = ()  # register rows set aside: a later copy of a document
    written_differently: tuple[WrittenDifferently, ...] = ()  # recognised only because case is ignored
    documents: tuple[str, ...] = ()  # the uploads it rests on: registers, GSTR-2Bs
    not_matched: tuple[NotMatched, ...] = ()  # GSTR-2B documents set aside, with their register rows
    lines: tuple[Lineage, ...] = ()  # what ``missing`` is about

    @property
    def missing(self) -> list[str]:
        return [*rulings(self.not_matched), *credit_notes_in_doubt(self.pairs)]

    @property
    def booked_elsewhere(self) -> list[Pair]:
        """The documents of GSTR-2B whose ITC is not here only because the books date them in another month, each once."""
        return list(
            {document_key(pair.document): pair for pair in self.pairs if pair.booked_elsewhere}.values()
        )


def _not_own_note(count: int) -> str:
    if not count:
        return ""
    return (
        f" {count} GSTR-2B statement(s) for the period name a GSTIN other than the client's "
        "registration, or none, and were not used."
    )


def _repeated_note(count: int) -> str:
    if not count:
        return ""
    return (
        f" A purchase register was repeated: {count} row(s) of documents already on one uploaded earlier "
        "were counted once. See register_findings."
    )


def _written_note(count: int) -> str:
    if not count:
        return ""
    return (
        f" {count} document(s) were recognised only because upper and lower case is ignored in a document "
        "number. See register_findings."
    )


def _booked_elsewhere_note(count: int) -> str:
    if not count:
        return ""
    return (
        f" {count} document(s) of GSTR-2B are in the purchase register under another month, so their ITC is not in the "
        "figure. See register_findings."
    )


def match_period(books: Books, statements: Statements, start: date, end: date) -> PeriodMatch:
    """Read the client's own GSTR-2B documents for ``start``..``end``, among its ``statements``, and match them with
    the rows of its purchase registers, ``books``. Raises :class:`MatchUnknown` when a side is
    absent or unreadable, the purchase registers disagree, or the client has no GSTIN on record. Shared
    by the Reconcile kind below and the GSTR-3B draft (Table 4(A)(5))."""
    registers, outside = _register_rows(books, start, end)
    gstin = statements.gstin
    # Read the statements even without a GSTIN, so an unreadable one is still reported.
    found = _gstr2b_rows(statements)
    register, not_matched = leave_out(registers.rows, found.set_aside)
    gaps: dict[str, str] = {}
    if gstin is None:
        gaps["client.registration_id"] = (
            "the client has no GSTIN on record, so no GSTR-2B can be shown to be its own"
        )
    if not registers.rows:
        gaps["document.purchase_register"] = "no purchase register row is dated in the period"
    if gstin is not None and found.absent:
        gaps["document.gstr2b"] = f"no GSTR-2B of the client's GSTIN for {', '.join(found.absent)}"
    awaiting = [line for n in not_matched for line in n.lineage()]
    if gaps:
        raise MatchUnknown(
            _set_aside_note(not_matched)
            + f"Cannot match ITC: {'; '.join(gaps.values())}. Record or upload it and run the match again."
            + (_not_own_note(found.not_own) if gstin is not None else ""),
            [*gaps, *rulings(not_matched)],
            {"not_matched": [n.view() for n in not_matched]} if not_matched else {},
            tuple(sorted({line["document_id"] for line in awaiting})),
            awaiting,
        )
    gstr2b = found.rows
    # The ITC of a document set aside is not out for the month alone, so its rows of other months say nothing.
    outside, _ = leave_out(outside, found.set_aside)
    pairs = look_elsewhere(match(register, gstr2b), outside)
    return PeriodMatch(
        register=register,
        gstr2b=gstr2b,
        pairs=pairs,
        not_own_gstr2b=found.not_own,
        repeated=registers.repeated,
        written_differently=written_differently(registers, pairs, not_matched),
        documents=tuple(sorted({*registers.behind, *found.statements})),
        not_matched=not_matched,
        lines=(*awaiting, *credit_note_lines(pairs, (*register, *outside))),
    )


def register_findings(found: PeriodMatch) -> list[dict[str, Any]]:
    """What a match that was made says of the purchase registers behind it; a GSTR-3B draft notes the same."""
    findings = []
    if found.repeated:
        findings.append(_register_finding("repeated_documents", found.repeated))
    if written := found.written_differently:
        cited = dict.fromkeys(document for w in written for document in (*w.rows, *w.gstr2b))
        findings.append(
            _register_finding("number_written_differently", cited, documents=[w.view() for w in written])
        )
    if late := found.booked_elsewhere:
        cited = dict.fromkeys(
            document for pair in late for document in (*pair.booked_elsewhere, pair.document)
        )
        documents = [_booked_elsewhere_view(pair) for pair in late]
        findings.append(_register_finding("booked_in_another_month", cited, documents=documents))
    return findings


def _prepare(ctx: AgentContext, payload: ReconcileRequested) -> AgentResult:
    client = ctx.data.client(payload.client_id)
    if client is None:
        raise MatchUnknown("This firm has no client with that id, so nothing was reconciled.", ["client"])
    first, last = payload.period_start, payload.period_end
    statements = Statements(ctx.data, client, first, last)
    found = match_period(read_books(ctx.data, client.id), statements, first, last)
    register, gstr2b, pairs = found.register, found.gstr2b, found.pairs
    not_matched = [n.view() for n in found.not_matched]
    set_aside_numbers = {n.document.compared_number for n in found.not_matched}
    matched = [entry(p) for p in pairs if p.category == "matched"]
    mismatches = [entry(p, set_aside_numbers, first, last) for p in pairs if p.category != "matched"]
    total = totals(register, gstr2b, pairs)
    return AgentResult(
        outcome=Outcome.UNKNOWN if found.missing else Outcome.OK,
        summary=(
            _set_aside_note(found.not_matched)
            + _left_out_note(found.not_matched)
            + f"Matched {len(matched)} documents; {len(mismatches)} mismatches held for the preparer."
            + (
                credit_note_summary(found.missing)
                or f" Eligible ITC INR {total['eligible_itc']['total']} of INR {total['register_itc']['total']} "
                f"in the register; INR {total['itc_on_hold']['total']} on hold."
            )
            + " Prepared for review, not filed."
            + _repeated_note(len(found.repeated))
            + _written_note(len(found.written_differently))
            + _booked_elsewhere_note(len(found.booked_elsewhere))
            + _not_own_note(found.not_own_gstr2b)
        ),
        data={
            "kind": payload.kind,
            "period": f"{first.isoformat()}/{last.isoformat()}",
            "currency": "INR",
            "matched": matched,
            "matched_count": len(matched),
            "mismatches": mismatches,
            "totals": total,
            "register_findings": register_findings(found),
            **({"not_matched": not_matched} if not_matched else {}),
        },
        missing=found.missing,
        documents_used=found.documents,
    )


def reconcile(ctx: AgentContext, payload: ReconcileRequested) -> AgentResult:
    try:
        return _prepare(ctx, payload)
    except MatchUnknown as unknown:
        return AgentResult(
            outcome=Outcome.UNKNOWN,
            summary=unknown.summary,
            data=unknown.data,
            missing=unknown.missing,
            documents_used=unknown.documents,
        )
