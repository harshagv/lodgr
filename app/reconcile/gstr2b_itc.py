"""GSTR-2B vs purchase register ITC match (India) (ISS-0011).

``reconcile.requested {kind: "gstr2b_itc"}`` compares the client's purchase register rows dated in
the period with the documents of the GSTR-2B statement(s) whose ``rtnprd`` month lies in the period
and whose ``data.gstin`` is the client's own registration (``clients.registration_id``; ISS-0014).
A GSTR-2B is generated for one registered person, so a statement of any other GSTIN, or naming
none, is never used; a client with no GSTIN on record cannot be matched at all (interface:
tests/scenarios/in/test_itc_match_in.py, tests/canaries/test_document_tenancy.py and
tests/m2_support.py item 5; arithmetic: tests/golden/in-reco-2026q2/README.md). Documents are read only through the firm-scoped
``ctx.data``; nothing here calls a model, and no figure comes from anywhere but the two documents.

Several purchase registers with rows in the period (ISS-0063; app/reconcile/purchase_registers.py):
documents that a later register repeats are counted once, registers with none in common are added, and
registers that disagree make the run unknown. ``data.register_findings`` says which rows and why.

Matching, in this order, each document used at most once:

1. Same key (supplier GSTIN, document number, document type): identical taxable value and taxes
   pair as ``matched``; if exactly one register row and one GSTR-2B document of the key are left,
   they are an ``amount_mismatch``.
2. Left-overs with the same document number, date, type and taxable value but a different supplier
   GSTIN, exactly one on each side, are a ``gstin_mismatch``.
3. Everything else is ``missing_in_gstr2b`` (register only) or ``missing_in_register``.

Wherever a pairing would be a guess (several candidates), the documents stay unpaired. ITC = IGST +
CGST + SGST + cess, and a credit note counts negative. Eligible ITC is only what the register and an
``itcavl`` "Y" GSTR-2B document agree on exactly (CGST Rules rule 36(4)(b)); amount and GSTIN
mismatches are held in full for the preparer, never resolved by picking one side's figure.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from app.agents.base import AgentContext
from app.reconcile.gstr2b_documents import (
    TAX_HEADS,
    Gstr2b,
    TaxDocument,
    UnreadableDocument,
    gstr2b_documents,
    own_gstin,
    read_gstr2b,
    read_purchase_register,
)
from app.reconcile.purchase_registers import CombinedRegisters, combine
from app.reconcile.shared import money
from app.schemas import AgentResult, Outcome
from app.task_types import ReconcileRequested
from app.tenant_data import ClientFacts, DocumentInfo, TenantReader

Category = Literal["matched", "amount_mismatch", "gstin_mismatch", "missing_in_gstr2b", "missing_in_register"]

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
        "The supplier has not reported this document in GSTR-2B for the period. Ask the supplier to "
        "report it; it stays out of eligible ITC until it appears in GSTR-2B and agrees with the "
        "register."
    ),
    "missing_in_register": (
        "This GSTR-2B document is not in the purchase register for the period. Check whether the "
        "purchase was received and should be booked, or was booked in another period; no ITC is "
        "taken on it until the register and GSTR-2B agree."
    ),
}

RegisterFinding = Literal["repeated_documents", "document_differs", "not_on_later_register"]

_DECIDE = (
    "Until that is settled no ITC figure is given for the period. A partner or manager can withdraw the "
    "wrong register, with a reason (it is kept, but no longer read); then run the match again."
)
REGISTER_FIX: dict[RegisterFinding, str] = {
    "repeated_documents": (
        "These rows repeat documents of a purchase register uploaded earlier, with the same values, and "
        "were counted once. Nothing to do if the register was saved or exported again."
    ),
    "document_differs": (
        "The uploaded purchase registers give this document different dates or amounts, or book it a "
        "different number of times. Check the supplier's document and confirm which register is right. "
        + _DECIDE
    ),
    "not_on_later_register": (
        "These documents are not on a purchase register that was uploaded, or uploaded again, later and "
        "repeats others of the same register. Confirm whether they were taken out on purpose or corrected "
        "(supplier GSTIN, number, type or date), or whether the later file is an older or partial export. "
        + _DECIDE
    ),
}


@dataclass(frozen=True)
class Pair:
    category: Category
    register: TaxDocument | None
    gstr2b: TaxDocument | None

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


def _group(
    docs: Iterable[TaxDocument], key: Callable[[TaxDocument], Hashable]
) -> dict[Any, list[TaxDocument]]:
    groups: dict[Any, list[TaxDocument]] = defaultdict(list)
    for doc in docs:
        groups[key(doc)].append(doc)
    return groups


def _key(doc: TaxDocument) -> tuple[str, str, str]:
    return (doc.gstin, doc.number, doc.document_type)


def _loose_key(doc: TaxDocument) -> tuple[str, date, Decimal, str]:
    return (doc.number, doc.date, doc.amounts.taxable_value, doc.document_type)


def match(register: list[TaxDocument], gstr2b: list[TaxDocument]) -> list[Pair]:
    """Pair every register row and GSTR-2B document exactly once (rules in the module docstring),
    in register order, then the GSTR-2B-only documents in statement order."""
    pairs: list[Pair] = []
    left_register: list[TaxDocument] = []
    left_gstr2b: list[TaxDocument] = []
    by_key = _group(gstr2b, _key)
    for key, rows in _group(register, _key).items():
        candidates = by_key.pop(key, [])
        unpaired: list[TaxDocument] = []
        for row in rows:
            same = next((doc for doc in candidates if doc.amounts == row.amounts), None)
            if same is None:
                unpaired.append(row)
            else:
                candidates.remove(same)
                pairs.append(Pair("matched", row, same))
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


# -- Output ---------------------------------------------------------------------------------------


def _side(doc: TaxDocument | None) -> dict[str, str] | None:
    if doc is None:
        return None
    heads = {head: money(value) for head, value in doc.amounts.heads().items()}
    return {"gstin": doc.gstin, "taxable_value": money(doc.amounts.taxable_value)} | heads


def entry(pair: Pair) -> dict[str, Any]:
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
        out["suggested_fix"] = SUGGESTED_FIX[pair.category]
    return out


def eligible_pairs(pairs: Iterable[Pair]) -> list[Pair]:
    """The pairs whose ITC is eligible: matched exactly, with an ``itcavl`` "Y" GSTR-2B document."""
    return [p for p in pairs if p.category == "matched" and p.gstr2b is not None and p.gstr2b.itc_available]


def itc_total(docs: Iterable[TaxDocument]) -> dict[str, Decimal]:
    """Signed ITC per tax head (credit notes subtract)."""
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
    """A required input is absent, unreadable or contradicted: the match is ``unknown`` with
    ``missing``, and with ``register_findings`` when the purchase registers disagree. ``documents`` are
    reasons for it that ``missing`` does not name."""

    def __init__(
        self,
        summary: str,
        missing: list[str],
        register_findings: list[dict[str, Any]] | None = None,
        documents: tuple[str, ...] = (),
    ) -> None:
        super().__init__(summary)
        self.summary = summary
        self.missing = missing
        self.register_findings = register_findings or []
        self.documents = documents


def months(start: date, end: date) -> list[tuple[int, int]]:
    """Every (year, month) with at least one day in ``start``..``end``."""
    found: list[tuple[int, int]] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        found.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return found


def classified_documents(data: TenantReader, client_id: str, doc_type: str) -> list[DocumentInfo]:
    """The client's documents classified as ``doc_type``, in upload order; a re-upload of the same
    bytes is the same document."""
    seen: set[str] = set()
    found: list[DocumentInfo] = []
    for doc in data.documents(client_id):
        if doc.doc_type == doc_type and doc.sha256 not in seen:
            seen.add(doc.sha256)
            found.append(doc)
    return found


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
        raise MatchUnknown(
            f"The {label} document {doc.id} could not be read ({exc}), so no ITC figure was prepared. "
            "A person needs to look at it; a partner or manager can withdraw it if it is the wrong file.",
            [f"document:{doc.id}"],
        ) from None


def _register_finding(name: RegisterFinding, rows: Iterable[TaxDocument], **extra: str) -> dict[str, Any]:
    lineage = [row.lineage() for row in rows]
    return {"finding": name, **extra, "lineage": lineage, "suggested_fix": REGISTER_FIX[name]}


def _registers_disagree(
    found: CombinedRegisters, documents: list[DocumentInfo], uploads: list[tuple[str, int]]
) -> MatchUnknown:
    """Unknown, naming the registers a person must decide between and only the findings that say why.
    ``uploads`` (document id, index into ``documents``) says which files were uploaded more than once:
    each upload of a register concerned is a reason, as its last one decides what is later."""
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
    if found.gone:
        findings.append(_register_finding("not_on_later_register", found.gone))
        reasons.append(f"{len(found.gone)} row(s) are of documents that a later register no longer has")
    return MatchUnknown(
        f"{len(found.concerned)} of the client's purchase registers for the period disagree: "
        f"{'; '.join(reasons)}. A person must say which register is right, so no ITC figure was "
        "prepared. See register_findings for the rows and the way out.",
        [f"document:{documents[i].id}" for i in found.concerned],
        findings,
        tuple(document_id for document_id, i in uploads if i in found.concerned),
    )


def _register_rows(data: TenantReader, client_id: str, start: date, end: date) -> CombinedRegisters:
    """Rows dated in the period from every purchase register, each document once. Raises
    :class:`MatchUnknown` when a register is unreadable (whatever its period) or registers disagree."""
    documents: list[DocumentInfo] = []  # each different file, by first upload
    index: dict[str, int] = {}
    uploads: list[tuple[str, int]] = []
    for doc in data.documents(client_id):
        if doc.doc_type == "purchase_register":
            if doc.sha256 not in index:
                index[doc.sha256] = len(documents)
                documents.append(doc)
            uploads.append((doc.id, index[doc.sha256]))
    registers: list[list[TaxDocument]] = []
    for doc in documents:
        with _readable(doc, "purchase register"):
            rows = read_purchase_register(document_bytes(data, doc), doc.id)
        registers.append([row for row in rows if start <= row.date <= end])
    found = combine(registers, [i for _, i in uploads])
    if not found.agreed:
        raise _registers_disagree(found, documents, uploads)
    return found


@dataclass(frozen=True)
class Gstr2bRows:
    """The documents of the client's own GSTR-2B statements for the period, the uploads they are read
    from (one per month; a statement can have no document at all), the months (MM/YYYY) with no such
    statement, and how many statements for the period's months were not used because their
    ``data.gstin`` is not the client's (or is absent)."""

    rows: list[TaxDocument]
    statements: tuple[str, ...]
    absent: list[str]
    not_own: int


def _gstr2b_rows(data: TenantReader, client_id: str, gstin: str | None, start: date, end: date) -> Gstr2bRows:
    """Read every GSTR-2B of the client (an unreadable one makes the run unknown, as its month and
    GSTIN cannot be known), then keep only the statements of ``gstin`` for the period's months
    (none when ``gstin`` is None: a statement naming no GSTIN never matches a client without one)."""
    wanted = months(start, end)
    statements: dict[tuple[int, int], list[tuple[DocumentInfo, Gstr2b]]] = defaultdict(list)
    not_own = 0
    for doc in classified_documents(data, client_id, "gstr2b"):
        with _readable(doc, "GSTR-2B"):
            statement = read_gstr2b(document_bytes(data, doc))
        if (statement.year, statement.month) not in wanted:
            continue
        if gstin is None or statement.gstin != gstin:
            not_own += 1  # another registration's statement: no figure, no lineage, not a duplicate
            continue
        statements[(statement.year, statement.month)].append((doc, statement))
    rows: list[TaxDocument] = []
    for (year, month), found in sorted(statements.items()):
        if len(found) > 1:
            raise MatchUnknown(
                f"More than one different GSTR-2B for {month:02d}/{year} was uploaded; a person must "
                "say which one applies, so no ITC figure was prepared. A partner or manager can withdraw "
                "the other, with a reason; then run the match again.",
                [f"document:{doc.id}" for doc, _ in found],
            )
        doc, statement = found[0]
        with _readable(doc, "GSTR-2B"):
            rows += gstr2b_documents(statement, doc.id)
    absent = [f"{month:02d}/{year}" for year, month in wanted if (year, month) not in statements]
    taken = tuple(doc.id for found in statements.values() for doc, _ in found)
    return Gstr2bRows(rows=rows, statements=taken, absent=absent, not_own=not_own)


@dataclass(frozen=True)
class PeriodMatch:
    """The ITC match of one client's period: both sides and how they paired."""

    register: list[TaxDocument]
    gstr2b: list[TaxDocument]
    pairs: list[Pair]
    not_own_gstr2b: int = 0  # statements of another (or no) GSTIN for the period, not used
    repeated: tuple[TaxDocument, ...] = ()  # register rows set aside: a later copy of a document
    documents: tuple[str, ...] = ()  # the uploads it rests on: registers with a row used, GSTR-2Bs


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


def match_period(data: TenantReader, client: ClientFacts, start: date, end: date) -> PeriodMatch:
    """Read the client's purchase register rows and its own GSTR-2B documents for ``start``..``end``
    through the firm-scoped ``data`` and match them. Raises :class:`MatchUnknown` when a side is
    absent or unreadable, the purchase registers disagree, or the client has no GSTIN on record. Shared
    by the Reconcile kind below and the GSTR-3B draft (Table 4(A)(5))."""
    registers = _register_rows(data, client.id, start, end)
    register = list(registers.rows)
    gstin = own_gstin(client.registration_id)
    # Read the statements even without a GSTIN, so an unreadable one is still reported.
    found = _gstr2b_rows(data, client.id, gstin, start, end)
    gaps: dict[str, str] = {}
    if gstin is None:
        gaps["client.registration_id"] = (
            "the client has no GSTIN on record, so no GSTR-2B can be shown to be its own"
        )
    if not register:
        gaps["document.purchase_register"] = "no purchase register row is dated in the period"
    if gstin is not None and found.absent:
        gaps["document.gstr2b"] = f"no GSTR-2B of the client's GSTIN for {', '.join(found.absent)}"
    if gaps:
        raise MatchUnknown(
            f"Cannot match ITC: {'; '.join(gaps.values())}. Record or upload it and run the match again."
            + (_not_own_note(found.not_own) if gstin is not None else ""),
            list(gaps),
        )
    gstr2b = found.rows
    return PeriodMatch(
        register=register,
        gstr2b=gstr2b,
        pairs=match(register, gstr2b),
        not_own_gstr2b=found.not_own,
        repeated=registers.repeated,
        documents=tuple(sorted({*(row.document_id for row in register), *found.statements})),
    )


def _prepare(ctx: AgentContext, payload: ReconcileRequested) -> AgentResult:
    client = ctx.data.client(payload.client_id)
    if client is None:
        raise MatchUnknown("This firm has no client with that id, so nothing was reconciled.", ["client"])
    found = match_period(ctx.data, client, payload.period_start, payload.period_end)
    register, gstr2b, pairs = found.register, found.gstr2b, found.pairs
    matched = [entry(p) for p in pairs if p.category == "matched"]
    mismatches = [entry(p) for p in pairs if p.category != "matched"]
    total = totals(register, gstr2b, pairs)
    return AgentResult(
        outcome=Outcome.OK,
        summary=(
            f"Matched {len(matched)} documents; {len(mismatches)} mismatches held for the preparer. "
            f"Eligible ITC INR {total['eligible_itc']['total']} of INR {total['register_itc']['total']} "
            f"in the register; INR {total['itc_on_hold']['total']} on hold. Prepared for review, not filed."
            + _repeated_note(len(found.repeated))
            + _not_own_note(found.not_own_gstr2b)
        ),
        data={
            "kind": payload.kind,
            "period": f"{payload.period_start.isoformat()}/{payload.period_end.isoformat()}",
            "currency": "INR",
            "matched": matched,
            "matched_count": len(matched),
            "mismatches": mismatches,
            "totals": total,
            "register_findings": (
                [_register_finding("repeated_documents", found.repeated)] if found.repeated else []
            ),
        },
        documents_used=found.documents,
    )


def reconcile(ctx: AgentContext, payload: ReconcileRequested) -> AgentResult:
    try:
        return _prepare(ctx, payload)
    except MatchUnknown as unknown:
        findings = unknown.register_findings
        return AgentResult(
            outcome=Outcome.UNKNOWN,
            summary=unknown.summary,
            data={"register_findings": findings} if findings else {},
            missing=unknown.missing,
            documents_used=unknown.documents,
        )
