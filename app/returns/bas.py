"""BAS draft (Australia, ISS-0026): labels G1, 1A and 1B from the client's Xero records.

Accounts method only. The records are the AUTHORISED Spend/Receive Money bank transactions of
``profile.xero_organisation`` dated in the period, read through the ``xero`` connector and parsed by
M2's ``parse_xero`` (app/reconcile/ledger_vs_feed_sources.py). Every line is classified by its
(``Type``, ``TaxType``) pair through the ``computes:`` block (kind ``xero_label``, ISS-0045) of each
label rule version in effect, converted by ``label_mapping``; a pair no label rule in effect names
makes G1, 1A and 1B unknown (``mapping.xero:<Type>/<TaxType>``), never dropped or guessed. Each label
is the exact sum of its lines, then rounded down to the quantum of the ``computes:`` block (kind
``round``, ISS-0046) of the ``au.gst.bas.whole_dollars`` version in effect, converted by
``rounding_quantum`` (whole dollars in the pack); ``exact_amount`` keeps the cents. Every figure
cites the version of its label rule and the rounding rule in effect on the period's last day; with
no version in effect the figure is unknown (``rule.<id>``), and a label version without an
``xero_label`` block (or a rounding version without a ``round`` block) makes every label unknown
(``mapping.<id>@<effective_from>``), never computed with another version's mapping or rounding.

A line whose ``TaxType`` differs from its account's default (M2's ``gst_coding_mismatch``) is counted
as coded, never recoded, and flags every label the coding affects: the labels it is counted in, and
the labels it would be counted in under the account's default. A line whose account is not in the
chart Xero returned (or that names none) has no default to check against: it is counted as coded too,
and flags every label it is counted in as ``gst_coding_unchecked`` (ISS-0039; whether it should make
them unknown instead is a practising CPA's to rule).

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
from app.returns.red_flags import drafted_without_figure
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

# Labels on the BAS this pass does not draft: no figure, never zero. Every other label a BAS can carry,
# whichever reporting option the client uses, in the order of golden au-bas-2026q1 ("Labels of the BAS"
# in its README). NOT CONFIRMED: the list is Team 1's transcription, not read off the ATO's
# instructions; a practising CPA still has to check it (ISS-0039).
NOT_PREPARED = (
    *("G2", "G3", "G10", "G11"),  # GST
    *("G21", "G22", "G23", "G24"),  # GST instalment
    *("W1", "W2", "W4", "W3", "W5"),  # PAYG tax withheld
    *("T1", "T2", "T3", "T11", "T7", "T8", "T9", "T4"),  # PAYG income tax instalment
    *("F1", "F2", "F3", "F4"),  # FBT instalment
    *("1C", "1E", "4", "5A", "6A", "7", "7A", "7C", "8A"),  # summary: owed to the ATO
    *("1D", "1F", "5B", "6B", "7D", "8B"),  # summary: owed to the business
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
    """The mapping a label rule version's ``computes:`` block encodes (ISS-0040). unit/test_rules_computes.py
    pins the pack's blocks to the mappings they convert to."""
    return LabelMapping(
        counts=frozenset((line.type, line.tax_type) for line in computes.counts),
        leaves_out=frozenset((line.type, line.tax_type) for line in computes.leaves_out),
        value=LineValue(computes.value),
        gst_added=MappingProxyType({str(kind): added for kind, added in computes.gst_added.items()}),
    )


def rounding_quantum(computes: schema.Round) -> Decimal:
    """The quantum a rounding rule version's ``computes:`` block (kind ``round``, ISS-0046) rounds
    each label down to, for ``round_down``. Written with the exponent of its decimal place (``1``,
    not ``1.0``), because ``round_down`` rounds to the quantum's exponent. unit/test_rules_computes.py
    pins the pack's block to whole dollars. The block's only ``direction`` is ``down``, which is
    ``round_down``."""
    return Decimal(1).scaleb(computes.quantum.adjusted())


def round_down(exact: Decimal, quantum: Decimal) -> Decimal | None:
    """``exact`` rounded down to ``quantum``; None for a negative amount, which has no rule."""
    if exact < 0:
        return None
    return exact.quantize(quantum, rounding=ROUND_DOWN)


def unmapped(what: str, value: str | None) -> str:
    """The ``missing`` entry for Xero data no rule maps (``mapping.xero:<what>/<value>``), with U+FFFD for a NUL (see
    app/storable.py)."""
    return f"mapping.xero:{what}/{value if value is not None else '(none)'}".replace("\x00", "\ufffd")


def _rounding_quantum(lookup: RuleLookup) -> Decimal | None:
    """The quantum of the rounding rule version in effect, from its ``computes:`` block; None when
    no version is in effect or the version has no ``round`` block."""
    computes = None if lookup.rule is None else lookup.rule.computes
    return rounding_quantum(computes) if isinstance(computes, schema.Round) else None


def _label_mapping(lookup: RuleLookup) -> LabelMapping | None:
    """The mapping of the label rule version in effect, from its ``computes:`` block; None when no
    version is in effect or the version has no ``xero_label`` block."""
    computes = None if lookup.rule is None else lookup.rule.computes
    return label_mapping(computes) if isinstance(computes, schema.XeroLabel) else None


def _missing_version(lookup: RuleLookup) -> str:
    """``rule.<id>`` when no version is in effect; ``mapping.<id>@<effective_from>`` when the version
    in effect has no mapping (a label version without an ``xero_label`` block, a rounding version
    without a ``round`` block)."""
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
    unchecked: list[ConnectorLine] = dataclass_field(default_factory=list)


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
    """Each label's sum, lineage, miscoded and unchecked lines over the period, and what is unmapped.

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
                if default is None:
                    sums[name].unchecked.append(_ref(txn, line))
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


def _flags(total: _Tally) -> tuple[Flag, ...]:
    flags = []
    if total.miscoded:
        message = (
            f"{len(total.miscoded)} Xero line(s) that this figure counts, or would count under the "
            "account's default tax type, carry a tax type other than their account's default. Lodgr "
            "takes each line as coded and has not recoded it: check the coding."
        )
        flags.append(Flag(code=FlagCode.GST_CODING_MISMATCH, message=message, lineage=tuple(total.miscoded)))
    if total.unchecked:
        message = (
            f"{len(total.unchecked)} Xero line(s) that this figure counts have no account in the chart "
            "of accounts Xero returned, so their GST coding could not be checked against an account's "
            "default tax type. Lodgr counts each line as coded: check the account and the coding in Xero."
        )
        flags.append(
            Flag(code=FlagCode.GST_CODING_UNCHECKED, message=message, lineage=tuple(total.unchecked))
        )
    return tuple(flags)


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
        mapping = _label_mapping(lookup)
        if mapping is None:
            missing.append(_missing_version(lookup))
        else:
            mappings[name] = mapping
    quantum = _rounding_quantum(rounding_rule)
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
        # The line classification is joint across the labels, so a label without a mapping drafts none.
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
            flags=_flags(total),
        )
    return _draft(figures, missing)


def _draft(figures: Mapping[str, Figure | None], missing: list[str]) -> FormDraft:
    """The first label without a figure has the red flag that says why (ISS-0144). No upload gives a label its figure, so
    it is never for a file."""
    drafted = [f for f in figures.values() if f is not None]
    unknown = next((i for i, f in enumerate(drafted) if f.amount is None), None)
    if unknown is not None:
        drafted[unknown] = drafted[unknown].flagged(drafted_without_figure("this BAS", missing))
    return FormDraft(
        figures=tuple(drafted),
        not_prepared=NOT_PREPARED,
        missing=tuple(missing),
        made_from={},  # its figures come from Xero
    )
