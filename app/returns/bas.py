"""BAS draft (Australia, ISS-0026): labels G1, 1A and 1B from the client's Xero records.

Accounts method only. The records are the AUTHORISED Spend/Receive Money bank transactions of
``profile.xero_organisation`` dated in the period, read through the ``xero`` connector and parsed by
M2's ``parse_xero`` (app/reconcile/ledger_vs_feed_sources.py). Every line is classified by its
(``Type``, ``TaxType``) pair through ``MAPPINGS``, the one table of what each label rule version
counts; a pair no rule in effect names makes G1, 1A and 1B unknown (``mapping.xero:<Type>/<TaxType>``),
never dropped or guessed. Each label is the exact sum of its lines, then rounded down to whole
dollars by ``au.gst.bas.whole_dollars`` (``ROUNDING``); ``exact_amount`` keeps the cents. Every figure
cites the version of its label rule and the rounding rule in effect on the period's last day; with
no version in effect the figure is unknown (``rule.<id>``).

A line whose ``TaxType`` differs from its account's default (M2's ``gst_coding_mismatch``) is counted
as coded, never recoded, and flags every label the coding affects: the labels it is counted in, and
the labels it would be counted in under the account's default.

Unknown means unknown: no organisation, no answer from Xero, a currency other than AUD, transactions
on a bank account the connector does not read (ISS-0016), an unmapped line, a negative sum (the pack
does not encode negative BAS figures) or, for G1, no recorded GST-inclusive choice. Descriptions,
contact names and references are never read, so text in Xero cannot change a figure.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING
from urllib.parse import quote

import httpx

from app.connectors import Connector, ConnectorNotVerified
from app.returns.computation import DraftRequest, FormDraft
from app.returns.content import CURRENCY, ConnectorLine, Figure, Flag, FlagCode
from app.returns.rules import RuleLookup, missing_rule
from app.rules_engine import schema

# parse_xero is imported where used, not here: importing app.reconcile loads the agent registry,
# which imports app.returns.drafting, which imports this module to register ``compute``.
if TYPE_CHECKING:
    from app.reconcile.ledger_vs_feed_sources import BankTransaction, TaxLine, XeroBank

XERO = "xero"
LABEL_G1 = "au.gst.bas.label_g1"
LABEL_1A = "au.gst.bas.label_1a"
LABEL_1B = "au.gst.bas.label_1b"
WHOLE_DOLLARS = "au.gst.bas.whole_dollars"
INCLUDES_GST = "bas_g1_includes_gst"
ORGANISATION = "xero_organisation"


@dataclass(frozen=True)
class Label:
    field: str
    title: str
    rule_id: str


# The labels this pass drafts, in the order the return lists them.
LABELS = (
    Label("G1", "Total sales", LABEL_G1),
    Label("1A", "GST on sales", LABEL_1A),
    Label("1B", "GST on purchases", LABEL_1B),
)

# Labels on the BAS this pass does not draft: no figure, never zero (golden au-bas-2026q1 README:
# G2, G3, G10, G11, PAYG withholding and instalments, the summary labels).
NOT_PREPARED = (
    "G2",
    "G3",
    "G10",
    "G11",
    "W1",
    "W2",
    "W4",
    "W3",
    "W5",
    "4",
    "T1",
    "T2",
    "T3",
    "T11",
    "T7",
    "T8",
    "T9",
    "T4",
    "5A",
    "5B",
    "8A",
    "8B",
    "9",
)


class LineValue(StrEnum):
    TAX_AMOUNT = "tax_amount"  # the line's TaxAmount (the GST it carries)
    SALE = "sale"  # the line's value as a sale, GST included or not by the client's choice


@dataclass(frozen=True)
class LabelMapping:
    """What one version of a label rule counts.

    ``counts``: the (Xero ``Type``, ``TaxType``) pairs summed into the label. ``leaves_out``: the
    pairs the rule names and leaves out. A line whose pair no rule counts or leaves out is unmapped.
    ``gst_added``: for ``LineValue.SALE``, each ``LineAmountTypes`` the rule handles and whether its
    TaxAmount is added to LineAmount to make the GST-inclusive value; any other is unmapped.
    """

    counts: frozenset[tuple[str, str]]
    leaves_out: frozenset[tuple[str, str]]
    value: LineValue
    gst_added: Mapping[str, bool]


def label_mapping(computes: schema.XeroLabel) -> LabelMapping:
    """The mapping a label rule version's ``computes:`` block encodes (ISS-0040). ``MAPPINGS`` is
    still what ``compute`` reads; unit/test_rules_computes.py proves each entry has an equal block,
    so reading ``rule.computes`` through this instead (and deleting ``MAPPINGS``) changes no figure."""
    return LabelMapping(
        counts=frozenset((line.type, line.tax_type) for line in computes.counts),
        leaves_out=frozenset((line.type, line.tax_type) for line in computes.leaves_out),
        value=LineValue(computes.value),
        gst_added=MappingProxyType({str(kind): added for kind, added in computes.gst_added.items()}),
    )


# The one table of label mappings, keyed by (rule id, effective_from) of the pack rule version it
# encodes; each entry restates that version's ``notes`` (packs/au/gst/bas_labels). A rule version
# missing here makes the labels unknown (``mapping.<rule id>@<effective_from>``).
MAPPINGS: Mapping[tuple[str, date], LabelMapping] = MappingProxyType(
    {
        # "RECEIVE lines coded OUTPUT (taxable sales), EXEMPTOUTPUT (GST-free sales) or INPUTTAXED
        # (input-taxed sales) ... Line value: LineAmountTypes Inclusive -> LineAmount; Exclusive ->
        # LineAmount + TaxAmount; NoTax -> LineAmount; with bas_g1_includes_gst false the line's
        # TaxAmount is taken off. BASEXCLUDED lines ... are left out."
        (LABEL_G1, date(2026, 7, 1)): LabelMapping(
            counts=frozenset({("RECEIVE", "OUTPUT"), ("RECEIVE", "EXEMPTOUTPUT"), ("RECEIVE", "INPUTTAXED")}),
            leaves_out=frozenset({("RECEIVE", "BASEXCLUDED")}),
            value=LineValue.SALE,
            gst_added=MappingProxyType({"Inclusive": False, "Exclusive": True, "NoTax": False}),
        ),
        # "the sum of TaxAmount on RECEIVE lines coded OUTPUT."
        (LABEL_1A, date(2026, 7, 1)): LabelMapping(
            counts=frozenset({("RECEIVE", "OUTPUT")}),
            leaves_out=frozenset(),
            value=LineValue.TAX_AMOUNT,
            gst_added=MappingProxyType({}),
        ),
        # "the sum of TaxAmount on SPEND lines coded INPUT (INPUTTAXED and EXEMPTEXPENSES purchases
        # carry no credit)"; BASEXCLUDED (e.g. paying the ATO) is outside the BAS.
        (LABEL_1B, date(2026, 7, 1)): LabelMapping(
            counts=frozenset({("SPEND", "INPUT")}),
            leaves_out=frozenset(
                {("SPEND", "INPUTTAXED"), ("SPEND", "EXEMPTEXPENSES"), ("SPEND", "BASEXCLUDED")}
            ),
            value=LineValue.TAX_AMOUNT,
            gst_added=MappingProxyType({}),
        ),
    }
)

# "round down to whole dollars (don't show cents)": (rule id, effective_from) -> the quantum each
# label is rounded down to. Negative figures are not encoded (the same page: don't report them).
ROUNDING: Mapping[tuple[str, date], Decimal] = MappingProxyType(
    {(WHOLE_DOLLARS, date(2026, 7, 1)): Decimal(1)}
)


def round_down(exact: Decimal, quantum: Decimal) -> Decimal | None:
    """``exact`` rounded down to ``quantum``; None for a negative amount, which has no rule."""
    if exact < 0:
        return None
    return exact.quantize(quantum, rounding=ROUND_DOWN)


def unmapped(what: str, value: str | None) -> str:
    """The ``missing`` entry for Xero data no rule maps (``mapping.xero:<what>/<value>``)."""
    return f"mapping.xero:{what}/{value if value is not None else '(none)'}"


def _version_key(lookup: RuleLookup) -> tuple[str, date] | None:
    return None if lookup.rule is None else (lookup.rule.id, lookup.rule.effective_from)


def _missing_version(lookup: RuleLookup) -> str:
    """``rule.<id>`` when no version is in effect; ``mapping.<id>@<effective_from>`` when the version
    in effect has no entry in this module's tables."""
    if lookup.rule is None:
        return missing_rule(lookup.rule_id)
    return f"mapping.{lookup.rule.id}@{lookup.rule.effective_from.isoformat()}"


def _ref(txn: BankTransaction, line: TaxLine) -> ConnectorLine:
    return ConnectorLine(connector=XERO, locator=f"BankTransactions/{txn.id}/LineItems/{line.index}")


@dataclass
class _Tally:
    """One label's running sum, the lines it sums and the lines that flag it."""

    exact: Decimal = Decimal("0.00")
    lineage: list[ConnectorLine] = dataclass_field(default_factory=list)
    miscoded: list[ConnectorLine] = dataclass_field(default_factory=list)


def sale_value(
    line: TaxLine, line_amount_types: str | None, gst_added: Mapping[str, bool], includes_gst: bool
) -> Decimal | str:
    """A sale line's value for G1 (GST included or not by the client's choice), or the ``missing``
    entry when the line's ``LineAmountTypes`` is not mapped or it has no ``LineAmount``."""
    if line_amount_types is None or line_amount_types not in gst_added:
        return unmapped("LineAmountTypes", line_amount_types)
    if line.line_amount is None:
        return unmapped("LineAmount", None)
    inclusive = line.line_amount + (line.tax_amount if gst_added[line_amount_types] else Decimal(0))
    return inclusive if includes_gst else inclusive - line.tax_amount


def tally(
    xero: XeroBank,
    start: date,
    end: date,
    mappings: Mapping[str, LabelMapping],
    includes_gst: bool | None,
) -> tuple[dict[str, _Tally], list[str]]:
    """Each label's sum, lineage and miscoded lines over the period, and what is unmapped.

    ``mappings`` holds the mapping of every label (field -> mapping). G1's sale values are summed
    only when ``includes_gst`` is known. An unmapped line, currency or bank account makes the whole
    tally unusable: the caller marks every label unknown when the second item is not empty.
    """
    sums = {name: _Tally() for name in mappings}
    gaps: list[str] = []
    known = frozenset().union(*(m.counts | m.leaves_out for m in mappings.values()))
    if any(start <= day <= end for day in xero.other_account_dates):
        gaps.append(unmapped("BankAccount", "other"))
    for txn in (t for t in xero.transactions if start <= t.date <= end):
        if txn.currency != CURRENCY["au"]:
            gaps.append(unmapped("CurrencyCode", txn.currency))
        for line in txn.lines:
            pair = (txn.kind, line.tax_type or "")
            if pair not in known:
                gaps.append(unmapped(txn.kind, line.tax_type))
                continue
            default = xero.account_tax_types.get(line.account_code) if line.account_code else None
            miscoded = default is not None and default != line.tax_type
            for name, mapping in mappings.items():
                counted = pair in mapping.counts
                if miscoded and (counted or (txn.kind, default) in mapping.counts):
                    sums[name].miscoded.append(_ref(txn, line))
                if not counted:
                    continue
                if mapping.value is LineValue.TAX_AMOUNT:
                    value: Decimal | str = line.tax_amount
                elif includes_gst is None:
                    continue  # G1 is unknown without the client's choice; nothing to sum
                else:
                    value = sale_value(line, txn.line_amount_types, mapping.gst_added, includes_gst)
                if isinstance(value, str):
                    gaps.append(value)
                    continue
                sums[name].exact += value
                sums[name].lineage.append(_ref(txn, line))
    return sums, list(dict.fromkeys(gaps))


def _flag(lines: list[ConnectorLine]) -> tuple[Flag, ...]:
    if not lines:
        return ()
    message = (
        f"{len(lines)} Xero line(s) that this figure counts, or would count under the account's "
        "default tax type, carry a tax type other than their account's default. Lodgr takes each "
        "line as coded and has not recoded it: check the coding."
    )
    return (Flag(code=FlagCode.GST_CODING_MISMATCH, message=message, lineage=tuple(lines)),)


def _read_xero(request: DraftRequest, organisation: str) -> XeroBank | None:
    """The organisation's bank account from Xero, or None when Xero could not be read.

    In production the unverified connector raises ``ConnectorNotVerified`` before any network call;
    that propagates, so the draft is refused rather than marked unknown.
    """
    from app.reconcile.ledger_vs_feed_sources import parse_xero  # imported here: see the module imports

    connector = Connector(XERO, request.settings)
    connector.base_url()
    try:
        return parse_xero(
            connector.get_json(f"/organisations/{quote(organisation, safe='')}/bank-transactions")
        )
    except (httpx.HTTPError, ValueError, ConnectorNotVerified):
        return None


def compute(request: DraftRequest) -> FormDraft:
    """G1, 1A and 1B for ``request``'s period (registered as ``COMPUTATIONS[("au", "BAS")]``)."""
    rounding_rule = request.rule(WHOLE_DOLLARS)
    label_rules = {label.field: request.rule(label.rule_id) for label in LABELS}
    rules = {
        label.field: tuple(
            ref for ref in (label_rules[label.field].ref, rounding_rule.ref) if ref is not None
        )
        for label in LABELS
    }

    def unknown(fields: set[str]) -> dict[str, Figure | None]:
        return {
            label.field: Figure.unknown(label.field, label.title, rules[label.field])
            if label.field in fields
            else None
            for label in LABELS
        }

    every = {label.field for label in LABELS}
    missing: list[str] = []
    mappings: dict[str, LabelMapping] = {}
    for name, lookup in label_rules.items():
        key = _version_key(lookup)
        if key is None or key not in MAPPINGS:
            missing.append(_missing_version(lookup))
        else:
            mappings[name] = MAPPINGS[key]
    rounding_key = _version_key(rounding_rule)
    quantum = ROUNDING.get(rounding_key) if rounding_key is not None else None
    if quantum is None:
        missing.append(_missing_version(rounding_rule))

    profile = request.client.profile or {}
    organisation = profile.get(ORGANISATION)
    choice = profile.get(INCLUDES_GST)
    includes_gst = choice if isinstance(choice, bool) else None
    if includes_gst is None:
        missing.append(f"profile.{INCLUDES_GST}")
    if not isinstance(organisation, str) or not organisation.strip():
        missing.append(f"profile.{ORGANISATION}")
        return _draft(unknown(every), missing)
    if len(mappings) != len(LABELS) or quantum is None:
        # The line classification is joint across the labels, so an incomplete table drafts none.
        return _draft(unknown(every), missing)

    xero = _read_xero(request, organisation.strip())
    if xero is None:
        return _draft(unknown(every), [*missing, f"connector.{XERO}"])
    sums, gaps = tally(xero, request.period_start, request.period_end, mappings, includes_gst)
    if gaps:
        return _draft(unknown(every), [*missing, *gaps])

    figures = unknown(set() if includes_gst is not None else {"G1"})
    for label in LABELS:
        if figures[label.field] is not None:
            continue
        total = sums[label.field]
        shown = round_down(total.exact, quantum)
        if shown is None:
            figures[label.field] = Figure.unknown(label.field, label.title, rules[label.field])
            missing.append(f"rule.{WHOLE_DOLLARS}:negative")
            continue
        figures[label.field] = Figure.computed(
            label.field,
            label.title,
            total.exact,
            rules[label.field],
            tuple(total.lineage),
            amount=shown,
            flags=_flag(total.miscoded),
        )
    return _draft(figures, missing)


def _draft(figures: Mapping[str, Figure | None], missing: list[str]) -> FormDraft:
    return FormDraft(
        figures=tuple(f for f in figures.values() if f is not None),
        not_prepared=NOT_PREPARED,
        missing=tuple(missing),
    )
