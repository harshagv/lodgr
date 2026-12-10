"""ISS-0040 / ISS-0045 / ISS-0046: the pack's ``computes:`` blocks convert to exactly the proven
mappings and rounding quantum.

The engines read each rule version's ``computes:`` block (app/returns/gstr3b.py ``mapping_of``,
app/returns/bas.py ``_label_mapping``). The entries below are the mappings the GSTR-3B and BAS code
tables held before ISS-0045 deleted them, quoting each version's ``notes``; golden datasets
in-gstr3b-2026-09 and au-bas-2026q1 pin the figures they give. Each pinned pack version's block must
convert to an object equal to its entry, and different blocks must convert to different entries,
so the equality is not vacuous.

The rounding rule's ``round`` block (ISS-0046) is pinned to the literal whole-dollar quantum,
``Decimal("1")``, the value the BAS code table held before ISS-0046 deleted it; bas.py reads the
block of the version in effect (``_rounding_quantum``).
"""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal
from types import MappingProxyType
from typing import get_args

import pytest
import yaml

from app.agents import AGENTS  # noqa: F401 - import order: app.returns.gstr3b needs the registry first
from app.config import ROOT
from app.returns import bas, gstr3b
from app.returns.sales_register import DOCUMENT_TYPES, SUPPLY_TYPES
from app.rules_engine import Rule, RulePack, load_pack, schema

APRIL_2026 = date(2026, 4, 1)
JULY_2026 = date(2026, 7, 1)

GSTR3B_ENTRIES: dict[tuple[str, date], gstr3b.SalesRegisterRows | gstr3b.EligibleItc] = {
    # "sales-register rows (Document Type Invoice, Debit Note or Credit Note) dated in the period
    # with Supply Type "Taxable"": the notes give ISS-0038's target; the block counts invoices only
    # until ISS-0038 lands (packs/README.md "Computation rules (M3)"), so a note makes the row unknown.
    ("in.gst.gstr3b.table_3_1_a", APRIL_2026): gstr3b.SalesRegisterRows(
        document_types=frozenset({"Invoice"}), supply_types=frozenset({"Taxable"})
    ),
    # "sales-register rows (Document Type Invoice, Debit Note or Credit Note) dated in the period
    # with Supply Type "Zero Rated"": invoices only until ISS-0038, as for 3.1(a).
    ("in.gst.gstr3b.table_3_1_b", APRIL_2026): gstr3b.SalesRegisterRows(
        document_types=frozenset({"Invoice"}), supply_types=frozenset({"Zero Rated"})
    ),
    # "sales-register rows (Document Type Invoice) dated in the period with Supply Type "Nil Rated"
    # or "Exempted" ... A debit or credit note with one of those Supply Types ... makes the row unknown"
    ("in.gst.gstr3b.table_3_1_c", APRIL_2026): gstr3b.SalesRegisterRows(
        document_types=frozenset({"Invoice"}), supply_types=frozenset({"Nil Rated", "Exempted"})
    ),
    # "sales-register rows (Document Type Invoice) dated in the period with Supply Type "Non-GST" ...
    # A debit or credit note with that Supply Type ... makes the row unknown"
    ("in.gst.gstr3b.table_3_1_e", APRIL_2026): gstr3b.SalesRegisterRows(
        document_types=frozenset({"Invoice"}), supply_types=frozenset({"Non-GST"})
    ),
    # "the eligible ITC of the gstr2b_itc match for the period ... invoices less credit notes, per
    # tax head"
    ("in.gst.gstr3b.table_4_a_5", APRIL_2026): gstr3b.EligibleItc(),
}

BAS_ENTRIES: dict[tuple[str, date], bas.LabelMapping] = {
    # "RECEIVE lines coded OUTPUT (taxable sales), EXEMPTOUTPUT (GST-free sales) or INPUTTAXED
    # (input-taxed sales) ... Line value: LineAmountTypes Inclusive -> LineAmount; Exclusive ->
    # LineAmount + TaxAmount; NoTax -> LineAmount; with bas_g1_includes_gst false the line's
    # TaxAmount is taken off. BASEXCLUDED lines ... are left out."
    (bas.LABEL_G1, JULY_2026): bas.LabelMapping(
        counts=frozenset({("RECEIVE", "OUTPUT"), ("RECEIVE", "EXEMPTOUTPUT"), ("RECEIVE", "INPUTTAXED")}),
        leaves_out=frozenset({("RECEIVE", "BASEXCLUDED")}),
        value=bas.LineValue.SALE,
        gst_added=MappingProxyType({"Inclusive": False, "Exclusive": True, "NoTax": False}),
    ),
    # "the sum of TaxAmount on RECEIVE lines coded OUTPUT."
    (bas.LABEL_1A, JULY_2026): bas.LabelMapping(
        counts=frozenset({("RECEIVE", "OUTPUT")}),
        leaves_out=frozenset(),
        value=bas.LineValue.TAX_AMOUNT,
        gst_added=MappingProxyType({}),
    ),
    # "the sum of TaxAmount on SPEND lines coded INPUT (INPUTTAXED and EXEMPTEXPENSES purchases
    # carry no credit)"; BASEXCLUDED (e.g. paying the ATO) is outside the BAS.
    (bas.LABEL_1B, JULY_2026): bas.LabelMapping(
        counts=frozenset({("SPEND", "INPUT")}),
        leaves_out=frozenset(
            {("SPEND", "INPUTTAXED"), ("SPEND", "EXEMPTEXPENSES"), ("SPEND", "BASEXCLUDED")}
        ),
        value=bas.LineValue.TAX_AMOUNT,
        gst_added=MappingProxyType({}),
    ),
}

# "round down to whole dollars (don't show cents)" (au.gst.bas.whole_dollars source_excerpt and notes:
# "the exact sum rounded down to whole dollars"): the quantum the BAS code table held for this
# version before ISS-0046 deleted it.
WHOLE_DOLLARS_KEY = (bas.WHOLE_DOLLARS, JULY_2026)
WHOLE_DOLLAR_QUANTUM = Decimal("1")
WHOLE_DOLLARS_BLOCK = "{kind: round, quantum: 1, direction: down}"

PACKS = {jurisdiction: load_pack(ROOT / "packs", jurisdiction) for jurisdiction in ("in", "au")}
GOLDEN_PERIOD_END = date(2026, 9, 30)  # in-gstr3b-2026-09 and au-bas-2026q1 both end here


def version(pack: RulePack, key: tuple[str, date]) -> Rule:
    """The pack's rule version ``key`` (rule id, effective_from)."""
    rule_id, effective_from = key
    (found,) = [r for r in pack.rules if r.id == rule_id and r.effective_from == effective_from]
    return found


def test_every_drafted_row_and_label_is_pinned_for_its_version_in_effect() -> None:
    """The entries cover what the golden periods draft, so no block the drafts read goes unpinned."""
    rule_ids = {"in": [row.rule_id for row in gstr3b.ROWS], "au": [label.rule_id for label in bas.LABELS]}
    in_effect = {
        jurisdiction: {
            (r.id, r.effective_from)
            for r in (PACKS[jurisdiction].active(i, GOLDEN_PERIOD_END, production=False) for i in ids)
        }
        for jurisdiction, ids in rule_ids.items()
    }
    assert set(GSTR3B_ENTRIES) == in_effect["in"]
    assert set(BAS_ENTRIES) == in_effect["au"]


@pytest.mark.parametrize("key", sorted(GSTR3B_ENTRIES))
def test_gstr3b_block_converts_to_the_pinned_entry(key: tuple[str, date]) -> None:
    rule = version(PACKS["in"], key)
    (row,) = [row for row in gstr3b.ROWS if row.rule_id == rule.id]
    assert isinstance(rule.computes, row.computes), f"{key}: no block of the row's kind"
    assert gstr3b.from_computes(rule.computes) == GSTR3B_ENTRIES[key]
    assert gstr3b.mapping_of(row, rule) == GSTR3B_ENTRIES[key]


@pytest.mark.parametrize("key", sorted(BAS_ENTRIES))
def test_bas_block_converts_to_the_pinned_entry(key: tuple[str, date]) -> None:
    computes = version(PACKS["au"], key).computes
    assert isinstance(computes, schema.XeroLabel), f"{key}: no xero_label block"
    converted = bas.label_mapping(computes)
    assert converted == BAS_ENTRIES[key]
    assert isinstance(converted.value, bas.LineValue)  # the member, not just an equal string


def test_round_block_converts_to_the_quantum() -> None:
    """The whole_dollars block converts to whole dollars (the literal ``Decimal("1")``),
    exponent included (round_down rounds to the quantum's exponent), and rounds every amount the
    same way. The pack version must carry exactly this block (ISS-0046 STEP 2)."""
    literal = schema.Round.model_validate(yaml.safe_load(WHOLE_DOLLARS_BLOCK))
    quantum = bas.rounding_quantum(literal)
    assert quantum == WHOLE_DOLLAR_QUANTUM
    assert quantum.as_tuple() == WHOLE_DOLLAR_QUANTUM.as_tuple()
    for exact, whole in (
        ("0.00", "0"),
        ("0.99", "0"),
        ("7.99", "7"),
        ("532.05", "532"),
        ("21450.40", "21450"),
    ):
        rounded = bas.round_down(Decimal(exact), quantum)
        assert rounded == bas.round_down(Decimal(exact), WHOLE_DOLLAR_QUANTUM)
        assert rounded is not None and rounded.as_tuple() == Decimal(whole).as_tuple(), exact
    # Written as 1.0 (YAML float) it is the same quantum; other quanta convert to other values.
    assert bas.rounding_quantum(literal.model_copy(update={"quantum": Decimal("1.0")})).as_tuple() == (
        quantum.as_tuple()
    )
    for other in ("0.01", "10"):
        assert bas.rounding_quantum(literal.model_copy(update={"quantum": Decimal(other)})) != quantum
    computes = version(PACKS["au"], WHOLE_DOLLARS_KEY).computes
    assert computes == literal, f"{WHOLE_DOLLARS_KEY}: the pack's block differs from the proven block"
    assert isinstance(computes, schema.Round)
    assert bas.rounding_quantum(computes).as_tuple() == quantum.as_tuple()


def test_conversion_is_not_vacuous() -> None:
    """Different blocks convert to different entries, so equality above means the same mapping."""
    for entries in (list(GSTR3B_ENTRIES.values()), list(BAS_ENTRIES.values())):
        assert all(a != b for a, b in itertools.combinations(entries, 2))
    g1_key = (bas.LABEL_G1, JULY_2026)
    g1 = version(PACKS["au"], g1_key).computes
    assert isinstance(g1, schema.XeroLabel)
    for change in (
        {"gst_added": {**g1.gst_added, "NoTax": True}},
        {"leaves_out": ()},
        {"counts": g1.counts[:-1]},
    ):
        assert bas.label_mapping(g1.model_copy(update=change)) != BAS_ENTRIES[g1_key]
    c_key = ("in.gst.gstr3b.table_3_1_c", APRIL_2026)
    row = version(PACKS["in"], c_key).computes
    assert isinstance(row, schema.SalesRegisterRows)
    for update in (
        {"supply_types": ("Nil Rated",)},
        {"document_types": {"Invoice": "add", "Debit Note": "add"}},
    ):
        assert gstr3b.from_computes(row.model_copy(update=update)) != GSTR3B_ENTRIES[c_key]


def test_schema_value_sets_match_what_the_readers_accept() -> None:
    assert set(get_args(schema.SalesDocumentType)) == DOCUMENT_TYPES
    assert set(get_args(schema.SalesSupplyType)) == SUPPLY_TYPES
    assert set(get_args(schema.XeroLabel.model_fields["value"].annotation)) == {
        v.value for v in bas.LineValue
    }
