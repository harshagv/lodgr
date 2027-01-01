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

**Several sales registers** (ISS-0105). They are put together by app.returns.sales_registers, or, where they do not fit,
Table 3.1 is unknown and ``missing`` names those that do not. One register is summed as it is. If there are too many
(ISS-0124), none is compared, and ``missing`` names none of them.

**Notes** (ISS-0106). What a source found that changes no figure, but that whoever signs should know, comes with the
row's result (``Noted``), known or not, and :func:`compute` makes one note of it for all the rows that have it. What
the draft's task says of a source (``Told``) comes the same way.

**Red flags** (ISS-0114, ISS-0142, ISS-0144, ISS-0145; app.returns.red_flags). A table has one of a kind, on one of its
figures (:func:`_flags`): for files that contradict each other (``Gap.do_not_fit``) and for anything else that leaves it empty,
on the first figure that is unknown for it; and, on its first figure, whatever the table comes to, for register lines whose
Total is not the sum of the line, which the readers mark, and for those whose date looks wrong
(app.returns.register_dates). Files that cannot be read are only named here
(``FormDraft.unread``): their flag is one for the whole return. What is wrong in them, and on which line, the draft's
task says (:func:`not_read`, ISS-0122).

**What it was made from** (ISS-0126): the uploads that the sources read, and what the figures did with them, as
app.returns.made_from tells it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from typing import Any

from app.masking import mask_text
from app.reconcile.gstr2b_documents import TAX_HEADS, TaxDocument, UnreadableDocument, own_gstin
from app.reconcile.gstr2b_itc import (
    WITHDRAWING,
    Books,
    FilesDoNotFit,
    MatchUnknown,
    PeriodMatch,
    Statements,
    Unread,
    credit_note_summary,
    document_bytes,
    eligible_pairs,
    itc_total,
    match_period,
    read_books,
    register_findings,
    unreadable_statements,
    what_to_claim,
)
from app.reconcile.other_months import month_of
from app.reconcile.register_fit import withdrawing
from app.returns.computation import DraftRequest, FormDraft
from app.returns.content import DocumentLine, Figure, Flag, Note, NotedDocument, RuleRef, money
from app.returns.made_from import SALES, Registers, held, not_booked, purchases_view, statements_view
from app.returns.red_flags import (
    dates_look_wrong,
    documents_do_not_fit,
    drafted_without_figure,
    total_is_not_the_sum,
)
from app.returns.register_dates import RegisterDates
from app.returns.rules import missing_rule
from app.returns.sales_register import SalesLine, read_sales_register
from app.returns.sales_registers import (
    NOTES,
    CombinedRegisters,
    combine,
    prove_one_register,
)
from app.returns.sales_registers import register_findings as sales_register_findings
from app.returns.sales_registers import remark as sales_registers_remark
from app.rules_engine import Rule, schema
from app.task_types import DocType
from app.withdrawals import named_documents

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

TABLE_3_1 = "3.1"  # made of the sales registers
TABLE_4A5 = "4(A)(5)"  # made of the purchase registers and GSTR-2B


@dataclass(frozen=True)
class Row:
    table: str
    row: str
    label: str
    rule_id: str
    columns: tuple[tuple[str, str, str], ...]
    computes: RowComputes  # the kind of ``computes:`` block the row's rule versions carry


# The rows this pass drafts, in the order their figures are listed (tests/m3_support.py item 6).
ROWS: tuple[Row, ...] = (
    Row(
        TABLE_3_1,
        "3.1(a)",
        "Outward taxable supplies (other than zero rated, nil rated and exempted)",
        "in.gst.gstr3b.table_3_1_a",
        TABLE_3_1_COLUMNS,
        schema.SalesRegisterRows,
    ),
    Row(
        TABLE_3_1,
        "3.1(b)",
        "Outward taxable supplies (zero rated)",
        "in.gst.gstr3b.table_3_1_b",
        TABLE_3_1_COLUMNS,
        schema.SalesRegisterRows,
    ),
    Row(
        TABLE_3_1,
        "3.1(c)",
        "Other outward supplies (nil rated, exempted)",
        "in.gst.gstr3b.table_3_1_c",
        TABLE_3_1_COLUMNS,
        schema.SalesRegisterRows,
    ),
    Row(
        TABLE_3_1,
        "3.1(e)",
        "Non-GST outward supplies",
        "in.gst.gstr3b.table_3_1_e",
        TABLE_3_1_COLUMNS,
        schema.SalesRegisterRows,
    ),
    Row(
        TABLE_4A5,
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


# What a draft says of a finding of the ITC match, with how many rows or documents it is about, and the ITC left out. Of the
# last two it goes on with what there is to claim (``what_to_claim``).
MATCH_NOTES = {
    "repeated_documents": (
        "A purchase register was repeated: {} row(s) of documents already on one uploaded earlier, with the same "
        "values, were counted once. Nothing to do if a register was saved or exported again, or parts of the month were "
        "uploaded beside the whole. If a purchase on them is wrong, correct it in the books and upload the register "
        f"again. {WITHDRAWING} Then draft the return again."
    ),
    "number_written_differently": (
        "{} document(s) were recognised only because upper and lower case is ignored in a document number, and each "
        "was counted as one document. Nothing to do if that is right; the GSTR-2B match shows how each number is "
        "written (register_findings). If the numbers really belong to two documents, correct the wrong one in the "
        f"books and upload the register again. {WITHDRAWING} Then draft the return again."
    ),
    "booked_in_another_month": (
        "{} document(s) of GSTR-2B for the period are booked in another month (see documents). Their ITC, INR {} in all, is "
        "not in the figures. "
    ),
    "reported_in_another_month": (
        "{} document(s) booked in the period are in GSTR-2B for another month (see documents). Their ITC, INR {} in all, is "
        "not in the figures. "
    ),
}


@dataclass(frozen=True)
class Noted:
    """A :class:`Note` before it is known which figures it is about."""

    code: str
    message: str
    lineage: tuple[DocumentLine, ...]
    documents: tuple[NotedDocument, ...] | None = None


@dataclass(frozen=True, eq=False)
class Told:
    """What the draft's task says of a source: ``FormDraft.register_findings`` and a part of ``FormDraft.remark``."""

    findings: tuple[dict[str, Any], ...]
    remark: str


@dataclass(frozen=True)
class Gap:
    """Why a row cannot be computed: the ``missing`` entries, the uploads that are the reason and the lines it is about, if
    any are, the red flag for files that do not fit together, if it is that, and how many sales registers there are, if they
    are too many."""

    missing: tuple[str, ...]
    documents: tuple[str, ...] = ()
    lines: tuple[DocumentLine, ...] = ()
    notes: tuple[Noted, ...] = ()
    told: Told | None = None
    do_not_fit: Flag | None = None
    too_many: int = 0


@dataclass(frozen=True)
class Total:
    """A row's sums per source amount (``Amounts`` attribute / tax head), the lines summed, and the uploads it
    was computed with, also when none of their lines is summed."""

    sums: dict[str, Decimal]
    lineage: tuple[DocumentLine, ...]
    documents: tuple[str, ...]
    notes: tuple[Noted, ...] = ()
    told: Told | None = None


@dataclass(frozen=True)
class Sales:
    """The sales register lines of the period that count, and what there is to say of the registers they are from."""

    lines: Sequence[SalesLine]
    repeated: Sequence[SalesLine]  # of documents that an earlier register has too: not counted again
    documents: tuple[str, ...]  # the registers behind them
    notes: tuple[Noted, ...] = ()
    told: Told | None = None


def match_notes(found: PeriodMatch) -> tuple[Noted, ...]:
    """What the ITC match says of the purchase registers behind it, for whoever signs the return."""
    messages = {
        "repeated_documents": MATCH_NOTES["repeated_documents"].format(len(found.repeated)),
        "number_written_differently": MATCH_NOTES["number_written_differently"].format(
            len(found.written_differently)
        ),
    }
    for code, named in found.named.items():
        itc = sum(itc_total(one.document for one in named).values(), Decimal())
        messages[code] = MATCH_NOTES[code].format(len(named), money(itc)) + what_to_claim(code, named)
    return tuple(
        Noted(
            code=finding["finding"],
            message=messages[finding["finding"]],
            lineage=tuple(DocumentLine(**line) for line in finding["lineage"]),
            documents=_noted_documents(finding) if finding["finding"] in found.named else None,
        )
        for finding in register_findings(found)
    )


def _noted_documents(finding: dict[str, Any]) -> tuple[NotedDocument, ...]:
    """The documents of a finding. A number can hold an identifier, so it is masked as in ``missing`` (ISS-0094)."""
    return tuple(
        NotedDocument(**document | {"document_number": mask_text(document["document_number"])})
        for document in finding["documents"]
    )


def sales_notes(found: CombinedRegisters, findings: Iterable[dict[str, Any]]) -> tuple[Noted, ...]:
    """The ``findings`` of sales registers that fit, for whoever signs the return."""
    about = {
        "repeated_documents": (found.counted_once, len(found.repeated)),
        "number_written_differently": (len(found.recased),),
    }
    return tuple(
        Noted(
            code=finding["finding"],
            message=NOTES[finding["finding"]].format(*about[finding["finding"]]),
            lineage=tuple(DocumentLine(**line) for line in finding["lineage"]),
        )
        for finding in findings
    )


# Of so many files for a table that could not be read the summary says which they are, and why; the others it only counts.
NAMED = 5
# How it calls them, and what it says of withdrawing them.
KINDS: dict[DocType, tuple[str, str]] = {
    "sales_register": ("sales register", withdrawing("sale")),
    "purchase_register": ("purchase register", withdrawing("purchase")),
    "gstr2b": (
        "GSTR-2B",
        "A partner or manager can withdraw a GSTR-2B that is the wrong file, with a reason.",
    ),
}


def not_read(table: str, files: Sequence[Unread]) -> str:
    """What the summary of the draft's task says of files that could not be read, so that ``table`` has no figure, with a space
    before it. Of each it says the line or the place that is wrong: a spreadsheet may not show it (ISS-0122)."""
    each = [f"{KINDS[file.doc_type][0]} document {file.document_id} ({file.why})" for file in files[:NAMED]]
    if len(files) > NAMED:
        each.append(f"{len(files) - NAMED} more, which the red flag of the return names")
    ways_out = dict.fromkeys(KINDS[file.doc_type][1] for file in files)
    return (
        f" Table {table} has no figure, as {len(files)} file(s) could not be read: {'; '.join(each)}. A person needs to look "
        f"at each one. {' '.join(ways_out)}"
    )


class Sources:
    """The client's period data, each source read at most once. What there is to say of the files themselves is collected
    while they are read, by the table they are for: ``unread``, the uploads that could not be read, all of them, though a
    source's ``missing`` names only the first; the register lines whose Total is off (:meth:`off_totals`) or whose date looks
    wrong (:meth:`wrong_dates`); and what the return is made from (:meth:`made_from`)."""

    def __init__(self, request: DraftRequest) -> None:
        self._request = request
        self.unread: dict[str, list[Unread]] = {TABLE_3_1: [], TABLE_4A5: []}
        self._off_totals: dict[str, list[DocumentLine]] = {TABLE_3_1: [], TABLE_4A5: []}
        period = (request.period_start, request.period_end)
        self._dates = {
            TABLE_3_1: RegisterDates(period, purchases=False),
            TABLE_4A5: RegisterDates(period, purchases=True),
        }
        self._sales_registers = Registers(SALES, *period)

    def off_totals(self, table: str) -> list[DocumentLine]:
        """The lines to tell of in the registers that ``table`` is made of. These are read for it if no row asked for them,
        because no rule is in effect: somebody will enter the amounts by hand then, and from the same registers."""
        _ = self.sales if table == TABLE_3_1 else self.books
        return self._off_totals[table]

    def wrong_dates(self, table: str) -> tuple[list[DocumentLine], list[DocumentLine]]:
        """The lines of the same registers in which day and month look exchanged, and those of which the year looks wrong
        (ISS-0145)."""
        _ = self.sales if table == TABLE_3_1 else self.books
        return self._dates[table].found()

    def _look_at_totals(self, table: str, register: Sequence[SalesLine] | Sequence[TaxDocument]) -> None:
        """Collect the lines of one register whose Total is off: those dated in the period, and the last of the file, as
        lines of the period may have been cut off behind it. None of a register with lines of one other month only: what
        was cut off there was most likely of that month, and its return tells of it (ISS-0142)."""
        r = self._request

        def in_period(line: SalesLine | TaxDocument) -> bool:
            return r.period_start <= line.date <= r.period_end

        if any(map(in_period, register)) or len({month_of(line.date) for line in register}) > 1:
            self._off_totals[table] += [
                DocumentLine(document_id=line.document_id, locator=line.locator)
                for line in register
                if line.total_off and (in_period(line) or line is register[-1])
            ]

    @cached_property
    def sales(self) -> Sales | Gap:
        """The lines dated in the period of the client's sales registers, each document once; a gap when a register is
        unreadable, whatever its period, or when those with lines in the period are too many or do not fit together. A file
        uploaded again is not read again, unless two shops could have the same one."""
        r = self._request
        period, own = (r.period_start, r.period_end), own_gstin(r.client.registration_id)
        registers: list[list[SalesLine]] = []
        unread = self.unread[TABLE_3_1]
        seen: set[str] = set()  # files that were read
        settled: set[str] = set()  # those of them that count once at most, however often they were uploaded
        for doc in r.data.documents(r.client.id):
            if doc.doc_type != "sales_register":
                continue
            if doc.sha256 in settled:
                self._sales_registers.add_copy(doc.id, doc.sha256)
                continue
            try:
                lines = read_sales_register(document_bytes(r.data, doc), doc.id, own)
            except UnreadableDocument as why:
                unread.append(Unread("sales_register", doc.id, str(why)))
                continue
            if doc.sha256 not in seen:
                seen.add(doc.sha256)
                self._look_at_totals(TABLE_3_1, lines)
                self._dates[TABLE_3_1].add(lines)
            self._sales_registers.add(doc.id, doc.sha256, lines)
            in_period = [line for line in lines if r.period_start <= line.date <= r.period_end]
            if in_period:
                registers.append(in_period)
            if not in_period or prove_one_register(lines, period):
                settled.add(doc.sha256)
        if unread:
            first = unread[0].document_id
            return Gap((f"document:{first}",), (first,))
        if not registers:
            return Gap(("document.sales_register",))
        found = combine(registers, period)
        findings = sales_register_findings(found)
        told = Told(findings, sales_registers_remark(found))
        if found.too_many:
            return Gap(("limit.sales_registers",), told=told, too_many=found.registers)
        if found.concerned:
            named = tuple(registers[i][0].document_id for i in found.concerned)
            flag = documents_do_not_fit("sales_register", named)
            return Gap(
                tuple(f"document:{document_id}" for document_id in named), named, told=told, do_not_fit=flag
            )
        behind = tuple(registers[i][0].document_id for i in found.behind)
        return Sales(found.lines, found.repeated, behind, sales_notes(found, findings), told)

    @cached_property
    def books(self) -> Books:
        """The client's purchase registers, for the ITC match."""
        found = read_books(self._request.data, self._request.client.id)
        self.unread[TABLE_4A5] += found.unread
        for register in found.rows:
            self._look_at_totals(TABLE_4A5, register)
            self._dates[TABLE_4A5].add(register)
        return found

    @cached_property
    def statements(self) -> Statements:
        """The client's GSTR-2Bs, for the ITC match."""
        r = self._request
        return Statements(r.data, r.client, r.period_start, r.period_end)

    @cached_property
    def itc_match(self) -> PeriodMatch | Gap:
        """The M2 GSTR-2B ITC match for the period (app.reconcile.gstr2b_itc), unchanged; a gap when it is
        unknown, also when it is so only because documents of the GSTR-2B await a CA's ruling (ISS-0013) or a
        supplier's credit note is not matched (ISS-0104)."""
        r = self._request
        try:
            found = match_period(self.books, self.statements, r.period_start, r.period_end)
        except MatchUnknown as unknown:
            named = named_documents(None, unknown.missing)
            if named:  # files stopped it, perhaps before it came to a GSTR-2B that cannot be read
                self.unread[TABLE_4A5] += unreadable_statements(self.statements)
            flag = None
            if isinstance(unknown, FilesDoNotFit):
                flag = documents_do_not_fit(unknown.doc_type, unknown.named)
            lines = tuple(DocumentLine(**line) for line in unknown.lines)
            return Gap(tuple(unknown.missing), tuple({*unknown.documents, *named}), lines, do_not_fit=flag)
        if not found.missing:
            return found
        lines = tuple(DocumentLine(**line) for line in found.lines)
        return Gap(tuple(found.missing), found.documents, lines, match_notes(found))

    def made_from(self, tables: Collection[str]) -> dict[str, Any]:
        """What the return is made from, and what was left out (app.returns.made_from). ``tables`` are those with a figure.
        The files of one without are there all the same, as they may be the reason."""
        r, sales = self._request, self.sales
        counted = sales.repeated if TABLE_3_1 in tables and isinstance(sales, Sales) else ()
        found = self.itc_match if TABLE_4A5 in tables else None
        match = found if isinstance(found, PeriodMatch) else None
        unread = {file.document_id for file in self.unread[TABLE_4A5]}
        return {
            "sales_register": self._sales_registers.view(counted),
            "purchase_register": {
                **purchases_view(self.books, r.period_start, r.period_end, match.repeated if match else ()),
                "held": held(match) if match else None,
            },
            "gstr2b": {
                **statements_view(self.statements, unread),
                "not_booked": not_booked(match) if match else None,
            },
        }


@dataclass(frozen=True)
class SalesRegisterRows:
    """The row sums the sales-register lines dated in the period with one of ``supply_types``.
    Such a line whose Document Type is not in ``document_types`` (a credit or debit note, which
    this pass does not map) makes the row unknown rather than silently left out."""

    document_types: frozenset[str]
    supply_types: frozenset[str]

    def total(self, sources: Sources) -> Total | Gap:
        sales = sources.sales
        if isinstance(sales, Gap):
            return sales
        selected = [line for line in sales.lines if line.supply_type in self.supply_types]
        unmapped = sorted(
            {(line.document_type, line.supply_type) for line in selected}
            - {(kind, supply) for kind in self.document_types for supply in self.supply_types}
        )
        if unmapped:
            missing = tuple(f"mapping.sales_register:{kind}/{supply}" for kind, supply in unmapped)
            return Gap(missing, sales.documents, notes=sales.notes, told=sales.told)
        sums = {
            name: sum((getattr(line.amounts, name) for line in selected), Decimal("0.00")) for name in AMOUNTS
        }
        lineage = tuple(DocumentLine(document_id=x.document_id, locator=x.locator) for x in selected)
        return Total(sums, lineage, sales.documents, sales.notes, sales.told)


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
        lineage = tuple(DocumentLine(**line) for p in pairs for line in p.lineage())
        return Total(itc_total(p.document for p in pairs), lineage, found.documents, match_notes(found))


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


def _without_files(missing: Iterable[str]) -> list[str]:
    """The entries of ``missing`` but those that name a file, for which there are other red flags."""
    return [entry for entry in missing if not named_documents(None, [entry])]


def _flags(
    table: str, rows: Sequence[tuple[str, Total | Gap]], sources: Sources
) -> Iterator[tuple[str, Flag]]:
    """The red flags of ``table``, one of a kind, each with the figure it is on. ``rows``: the first figure of each of its
    rows, and what the row came to."""
    gaps = [(field, result) for field, result in rows if isinstance(result, Gap)]
    do_not_fit = [(field, gap.do_not_fit) for field, gap in gaps if gap.do_not_fit is not None]
    yield from do_not_fit[:1]
    if empty := [(field, gap) for field, gap in gaps if _without_files(gap.missing)]:
        reasons = _without_files(entry for _, gap in empty for entry in gap.missing)
        lines = [line for _, gap in empty for line in gap.lines]
        registers = max(gap.too_many for _, gap in empty)
        yield empty[0][0], drafted_without_figure(f"Table {table}", reasons, lines, registers)
    if off := sources.off_totals(table):
        yield rows[0][0], total_is_not_the_sum(off)
    exchanged, of_another_year = sources.wrong_dates(table)
    if exchanged or of_another_year:
        yield rows[0][0], dates_look_wrong(exchanged, of_another_year)


def compute(request: DraftRequest) -> FormDraft:
    """The GSTR-3B figures this pass drafts, for ``request``'s client and period, and the uploads behind each: those
    it was computed with, or why it is unknown."""
    sources = Sources(request)
    figures: list[Figure] = []
    missing: list[str] = []
    behind: dict[str, tuple[str, ...]] = {}
    noted: dict[Noted, list[str]] = {}
    told: dict[Told, None] = {}  # each once, in the order of the rows
    tables: dict[str, list[tuple[str, Total | Gap]]] = defaultdict(list)  # as _flags takes them
    for row in ROWS:
        lookup = request.rule(row.rule_id)
        rule, ref = lookup.rule, lookup.ref
        rules: tuple[RuleRef, ...] = ()
        result: Total | Gap
        if rule is None or ref is None:
            result = Gap((missing_rule(row.rule_id),))
        else:
            rules, mapping = (ref,), mapping_of(row, rule)
            result = (
                mapping.total(sources)
                if mapping is not None
                else Gap((f"mapping.{ref.id}:{ref.effective_from.isoformat()}",))
            )
        if isinstance(result, Gap):
            drafted = _figures(row, rules, None)
            missing += result.missing
        else:
            drafted = _figures(row, rules, result)
        tables[row.table].append((drafted[0].field, result))
        figures += drafted
        behind |= {figure.field: tuple(sorted(result.documents)) for figure in drafted}
        for note in result.notes:
            noted.setdefault(note, []).extend(figure.field for figure in drafted)
        if result.told is not None:
            told[result.told] = None
    flags: dict[str, list[Flag]] = defaultdict(list)
    for table, rows in tables.items():
        for field, flag in _flags(table, rows, sources):
            flags[field].append(flag)
    said = [source.remark for source in told]
    said += [not_read(table, files) for table, files in sources.unread.items() if files]
    return FormDraft(
        figures=tuple(figure.flagged(*flags[figure.field]) for figure in figures),
        not_prepared=NOT_PREPARED,
        missing=tuple(dict.fromkeys(missing)),
        documents=tuple(sorted({document_id for ids in behind.values() for document_id in ids})),
        documents_by_figure=behind,
        remark="".join(said) + credit_note_summary(missing),
        notes=tuple(
            Note(
                code=note.code,
                message=note.message,
                fields=tuple(fields),
                lineage=note.lineage,
                documents=note.documents,
            )
            for note, fields in noted.items()
        ),
        register_findings=tuple(finding for source in told for finding in source.findings),
        unread=tuple(file.document_id for files in sources.unread.values() for file in files),
        made_from=sources.made_from(
            {table for table, rows in tables.items() if any(isinstance(total, Total) for _, total in rows)}
        ),
    )
