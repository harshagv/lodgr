"""GSTR-3B draft (India), first pass (ISS-0025): Tables 3.1(a), (b), (c), (e) from the sales register
and Table 4(A)(5) from the M2 GSTR-2B ITC match.

Golden: tests/golden/in-gstr3b-2026-09 (README has the arithmetic). Sources: GSTN FAQs on GSTR-3B,
question 6 (https://tutorial.gst.gov.in/userguide/returns/GSTR3B.htm) and "Create and submit
GSTR-3B" for the Table 3.1 columns, as quoted in the pack rules packs/in/gst/gstr3b_tables/.

Rules drive the figures. Each row names its pack rule; the version in effect on the period's last
day (``request.rule``) is cited on every figure of the row as ``{id, effective_from}``, and with no
version in effect the row is unknown with ``missing: rule.<id>``. Which source lines a row sums is
that version's ``computes:`` block (packs/in/gst/gstr3b_tables/, schema app/rules_engine/schema.py,
ISS-0045), converted by ``from_computes``. A version in effect without a block, or with a block of
another kind than the row takes (``Row.computes``), makes its row unknown (``mapping.<id>:<date>``),
never computed with another version's mapping.

Every column is the exact ``Decimal`` sum of what the sources record: no rate, threshold or rounding
is applied, so ``amount`` = ``computed_amount`` = ``exact_amount``. A source that is absent or
unreadable makes its rows unknown (never 0.00) with ``missing`` naming it. No model is involved.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property

from app.reconcile.gstr2b_documents import TAX_HEADS, UnreadableDocument
from app.reconcile.gstr2b_itc import (
    MatchUnknown,
    PeriodMatch,
    classified_documents,
    document_bytes,
    eligible_pairs,
    itc_total,
    match_period,
)
from app.returns.computation import DraftRequest, FormDraft
from app.returns.content import DocumentLine, Figure, RuleRef
from app.returns.rules import missing_rule
from app.returns.sales_register import SalesLine, read_sales_register
from app.rules_engine import Rule, schema

# Figure columns -> the source amount they sum (``Amounts`` attributes / ITC tax heads).
TABLE_3_1_COLUMNS = (
    ("taxable_value", "Total taxable value", "taxable_value"),
    ("integrated_tax", "Integrated tax", "igst"),
    ("central_tax", "Central tax", "cgst"),
    ("state_ut_tax", "State/UT tax", "sgst"),
    ("cess", "Cess", "cess"),
)
TABLE_4_COLUMNS = TABLE_3_1_COLUMNS[1:]  # Table 4 has no taxable value
AMOUNTS = ("taxable_value", *TAX_HEADS)


# The ``computes:`` kinds a row can take: Table 3.1 rows sum sales-register rows, Table 4(A)(5) is
# the eligible ITC of the GSTR-2B match.
type RowComputes = type[schema.SalesRegisterRows] | type[schema.EligibleItc]


@dataclass(frozen=True)
class Row:
    row: str
    label: str
    rule_id: str
    columns: tuple[tuple[str, str, str], ...]
    computes: RowComputes  # the kind of ``computes:`` block the row's rule versions carry


# The rows this pass drafts, in the order their figures are listed (tests/m3_support.py item 6).
ROWS: tuple[Row, ...] = (
    Row(
        "3.1(a)",
        "Outward taxable supplies (other than zero rated, nil rated and exempted)",
        "in.gst.gstr3b.table_3_1_a",
        TABLE_3_1_COLUMNS,
        schema.SalesRegisterRows,
    ),
    Row(
        "3.1(b)",
        "Outward taxable supplies (zero rated)",
        "in.gst.gstr3b.table_3_1_b",
        TABLE_3_1_COLUMNS,
        schema.SalesRegisterRows,
    ),
    Row(
        "3.1(c)",
        "Other outward supplies (nil rated, exempted)",
        "in.gst.gstr3b.table_3_1_c",
        TABLE_3_1_COLUMNS,
        schema.SalesRegisterRows,
    ),
    Row(
        "3.1(e)",
        "Non-GST outward supplies",
        "in.gst.gstr3b.table_3_1_e",
        TABLE_3_1_COLUMNS,
        schema.SalesRegisterRows,
    ),
    Row(
        "4(A)(5)",
        "ITC available: all other ITC",
        "in.gst.gstr3b.table_4_a_5",
        TABLE_4_COLUMNS,
        schema.EligibleItc,
    ),
)

# Rows this pass does not draft: listed in ``not_prepared``, never given a figure (never 0.00).
NOT_PREPARED: tuple[str, ...] = (
    "3.1(d)",
    "3.1.1",
    "3.2",
    "4(A)(1)",
    "4(A)(2)",
    "4(A)(3)",
    "4(A)(4)",
    "4(B)(1)",
    "4(B)(2)",
    "4(C)",
    "4(D)(1)",
    "4(D)(2)",
    "5",
    "5.1",
    "6.1",
)


@dataclass(frozen=True)
class Gap:
    """Why a row cannot be computed: the ``missing`` entries."""

    missing: tuple[str, ...]


@dataclass(frozen=True)
class Total:
    """A row's sums per source amount (``Amounts`` attribute / tax head) and the lines summed."""

    sums: dict[str, Decimal]
    lineage: tuple[DocumentLine, ...]


class Sources:
    """The client's period data, each source read at most once and only when a row needs it."""

    def __init__(self, request: DraftRequest) -> None:
        self._request = request
        self.used: set[str] = set()  # the uploads the figures rest on, or why there are none

    @cached_property
    def sales_lines(self) -> list[SalesLine] | Gap:
        """The lines dated in the period of the one sales register that has any. When two different
        registers do, the rows are unknown until a partner or manager withdraws the wrong one."""
        r = self._request
        found: list[tuple[str, list[SalesLine]]] = []
        for doc in classified_documents(r.data, r.client.id, "sales_register"):
            try:
                lines = read_sales_register(document_bytes(r.data, doc), doc.id)
            except UnreadableDocument:
                return Gap((f"document:{doc.id}",))
            in_period = [line for line in lines if r.period_start <= line.date <= r.period_end]
            if in_period:
                found.append((doc.id, in_period))
        if not found:
            return Gap(("document.sales_register",))
        if len(found) > 1:
            return Gap(tuple(f"document:{doc_id}" for doc_id, _ in found))
        self.used.add(found[0][0])
        return found[0][1]

    @cached_property
    def itc_match(self) -> PeriodMatch | Gap:
        """The M2 GSTR-2B ITC match for the period (app.reconcile.gstr2b_itc), unchanged; a gap when it is
        unknown, also when it is so only because documents of the GSTR-2B await a CA's ruling (ISS-0013)."""
        r = self._request
        try:
            found = match_period(r.data, r.client, r.period_start, r.period_end)
        except MatchUnknown as unknown:
            self.used.update(unknown.documents)
            return Gap(tuple(unknown.missing))
        self.used.update(found.documents)
        return Gap(tuple(found.missing)) if found.missing else found


@dataclass(frozen=True)
class SalesRegisterRows:
    """The row sums the sales-register lines dated in the period with one of ``supply_types``.
    Such a line whose Document Type is not in ``document_types`` (a credit or debit note, which
    this pass does not map) makes the row unknown rather than silently left out."""

    document_types: frozenset[str]
    supply_types: frozenset[str]

    def total(self, sources: Sources) -> Total | Gap:
        lines = sources.sales_lines
        if isinstance(lines, Gap):
            return lines
        selected = [line for line in lines if line.supply_type in self.supply_types]
        unmapped = sorted(
            {(line.document_type, line.supply_type) for line in selected}
            - {(kind, supply) for kind in self.document_types for supply in self.supply_types}
        )
        if unmapped:
            return Gap(tuple(f"mapping.sales_register:{kind}/{supply}" for kind, supply in unmapped))
        sums = {
            name: sum((getattr(line.amounts, name) for line in selected), Decimal("0.00")) for name in AMOUNTS
        }
        return Total(
            sums, tuple(DocumentLine(document_id=x.document_id, locator=x.locator) for x in selected)
        )


@dataclass(frozen=True)
class EligibleItc:
    """The row is the eligible ITC of the M2 match: documents on which the purchase register and an
    ``itcavl`` "Y" GSTR-2B document agree exactly, invoices and debit notes less credit notes, per tax
    head."""

    def total(self, sources: Sources) -> Total | Gap:
        found = sources.itc_match
        if isinstance(found, Gap):
            return found
        pairs = eligible_pairs(found.pairs)
        lineage = tuple(
            DocumentLine(**side.lineage())
            for p in pairs
            for side in (p.register, p.gstr2b)
            if side is not None
        )
        return Total(itc_total(p.document for p in pairs), lineage)


def from_computes(computes: schema.SalesRegisterRows | schema.EligibleItc) -> SalesRegisterRows | EligibleItc:
    """The mapping a rule version's ``computes:`` block encodes (ISS-0040). unit/test_rules_computes.py
    pins the pack's blocks to the entries they convert to. Every ``document_types`` effect is ``add``
    until ISS-0038 adds credit notes."""
    if isinstance(computes, schema.EligibleItc):
        return EligibleItc()
    return SalesRegisterRows(
        document_types=frozenset(computes.document_types), supply_types=frozenset(computes.supply_types)
    )


def mapping_of(row: Row, rule: Rule) -> SalesRegisterRows | EligibleItc | None:
    """What ``row`` sums under rule version ``rule``: its ``computes:`` block, converted. None when
    the version has no block or a block of another kind than the row takes (ISS-0045)."""
    computes = rule.computes
    if not isinstance(computes, row.computes):
        return None
    return from_computes(computes)


def _figures(row: Row, rules: tuple[RuleRef, ...], total: Total | None) -> list[Figure]:
    figures: list[Figure] = []
    for column, column_label, amount in row.columns:
        name, label = f"{row.row}.{column}", f"{row.row} {row.label}: {column_label}"
        if total is None:
            figures.append(Figure.unknown(name, label, rules))
        else:
            figures.append(Figure.computed(name, label, total.sums[amount], rules, total.lineage))
    return figures


def compute(request: DraftRequest) -> FormDraft:
    """The GSTR-3B figures this pass drafts, for ``request``'s client and period."""
    sources = Sources(request)
    figures: list[Figure] = []
    missing: list[str] = []
    for row in ROWS:
        lookup = request.rule(row.rule_id)
        rule, ref = lookup.rule, lookup.ref
        if rule is None or ref is None:
            figures += _figures(row, (), None)
            missing.append(missing_rule(row.rule_id))
            continue
        mapping = mapping_of(row, rule)
        result = (
            mapping.total(sources)
            if mapping is not None
            else Gap((f"mapping.{ref.id}:{ref.effective_from.isoformat()}",))
        )
        if isinstance(result, Gap):
            figures += _figures(row, (ref,), None)
            missing += result.missing
        else:
            figures += _figures(row, (ref,), result)
    return FormDraft(
        figures=tuple(figures),
        not_prepared=NOT_PREPARED,
        missing=tuple(dict.fromkeys(missing)),
        documents=tuple(sorted(sources.used)),
    )
