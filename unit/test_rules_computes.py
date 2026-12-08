"""ISS-0040 step 1: the ``computes:`` block can say exactly what the GSTR-3B and BAS code tables say.

For every entry of ``app.returns.gstr3b.MAPPINGS`` and ``app.returns.bas.MAPPINGS`` the block below,
written as YAML, is added to the pack rule version the entry is keyed by (read from packs/); the
rule must validate and its block must convert to an object equal to the entry. Step 2 then only
moves these blocks into the pack files and reads ``rule.computes`` in place of the tables, with no
figure changed. The blocks are the ones proposed to Team 1 for packs/in/gst/gstr3b_tables/ and
packs/au/gst/bas_labels/.
"""

from __future__ import annotations

import itertools
from datetime import date
from typing import Any, get_args

import pytest
import yaml

from app.agents import AGENTS  # noqa: F401 - import order: app.returns.gstr3b needs the registry first
from app.config import ROOT
from app.returns import bas, gstr3b
from app.returns.sales_register import DOCUMENT_TYPES, SUPPLY_TYPES
from app.rules_engine import Rule, RulePack, load_pack, schema

APRIL_2026 = date(2026, 4, 1)
JULY_2026 = date(2026, 7, 1)

GSTR3B_BLOCKS: dict[tuple[str, date], str] = {
    ("in.gst.gstr3b.table_3_1_a", APRIL_2026): """
        kind: sales_register_rows
        document_types: {Invoice: add}
        supply_types: [Taxable]
    """,
    ("in.gst.gstr3b.table_3_1_b", APRIL_2026): """
        kind: sales_register_rows
        document_types: {Invoice: add}
        supply_types: [Zero Rated]
    """,
    ("in.gst.gstr3b.table_3_1_c", APRIL_2026): """
        kind: sales_register_rows
        document_types: {Invoice: add}
        supply_types: [Nil Rated, Exempted]
    """,
    ("in.gst.gstr3b.table_3_1_e", APRIL_2026): """
        kind: sales_register_rows
        document_types: {Invoice: add}
        supply_types: [Non-GST]
    """,
    ("in.gst.gstr3b.table_4_a_5", APRIL_2026): """
        kind: eligible_itc
    """,
}

BAS_BLOCKS: dict[tuple[str, date], str] = {
    (bas.LABEL_G1, JULY_2026): """
        kind: xero_label
        counts:
          - {type: RECEIVE, tax_type: OUTPUT}
          - {type: RECEIVE, tax_type: EXEMPTOUTPUT}
          - {type: RECEIVE, tax_type: INPUTTAXED}
        leaves_out:
          - {type: RECEIVE, tax_type: BASEXCLUDED}
        value: sale
        gst_added: {Inclusive: false, Exclusive: true, NoTax: false}
    """,
    (bas.LABEL_1A, JULY_2026): """
        kind: xero_label
        counts:
          - {type: RECEIVE, tax_type: OUTPUT}
        value: tax_amount
    """,
    (bas.LABEL_1B, JULY_2026): """
        kind: xero_label
        counts:
          - {type: SPEND, tax_type: INPUT}
        leaves_out:
          - {type: SPEND, tax_type: INPUTTAXED}
          - {type: SPEND, tax_type: EXEMPTEXPENSES}
          - {type: SPEND, tax_type: BASEXCLUDED}
        value: tax_amount
    """,
}

PACKS = {jurisdiction: load_pack(ROOT / "packs", jurisdiction) for jurisdiction in ("in", "au")}


def with_block(pack: RulePack, key: tuple[str, date], block: str) -> Rule:
    """The pack's rule version ``key`` with ``block`` as its ``computes:``, validated afresh.

    Before ISS-0045 step A the pack file has no block; once Team 1 adds it, the pack's block must
    equal the proven one here, so the pack data is pinned to the code table too (ISS-0045 STEP 0).
    """
    rule_id, effective_from = key
    (version,) = [r for r in pack.rules if r.id == rule_id and r.effective_from == effective_from]
    data: dict[str, Any] = {**version.model_dump(exclude={"computes"}), "computes": yaml.safe_load(block)}
    rule = Rule.model_validate(data)
    assert version.computes is None or version.computes == rule.computes, (
        f"{rule_id}@{effective_from}: the pack's computes: block differs from the proven block"
    )
    return rule


def test_every_code_table_entry_has_a_block_and_no_more() -> None:
    assert set(GSTR3B_BLOCKS) == set(gstr3b.MAPPINGS)
    assert set(BAS_BLOCKS) == set(bas.MAPPINGS)


@pytest.mark.parametrize("key", sorted(GSTR3B_BLOCKS))
def test_gstr3b_block_converts_to_the_code_table_entry(key: tuple[str, date]) -> None:
    computes = with_block(PACKS["in"], key, GSTR3B_BLOCKS[key]).computes
    assert isinstance(computes, schema.SalesRegisterRows | schema.EligibleItc)
    assert gstr3b.from_computes(computes) == gstr3b.MAPPINGS[key]


@pytest.mark.parametrize("key", sorted(BAS_BLOCKS))
def test_bas_block_converts_to_the_code_table_entry(key: tuple[str, date]) -> None:
    computes = with_block(PACKS["au"], key, BAS_BLOCKS[key]).computes
    assert isinstance(computes, schema.XeroLabel)
    converted = bas.label_mapping(computes)
    assert converted == bas.MAPPINGS[key]
    assert isinstance(converted.value, bas.LineValue)  # the member, not just an equal string


def test_conversion_is_not_vacuous() -> None:
    """Different blocks convert to different entries, so equality above means the same mapping."""
    gstr3b_entries = [gstr3b.MAPPINGS[key] for key in GSTR3B_BLOCKS]
    bas_entries = [bas.MAPPINGS[key] for key in BAS_BLOCKS]
    for entries in (gstr3b_entries, bas_entries):
        assert all(a != b for a, b in itertools.combinations(entries, 2))
    g1 = schema.XeroLabel.model_validate(yaml.safe_load(BAS_BLOCKS[(bas.LABEL_G1, JULY_2026)]))
    for change in (
        {"gst_added": {**g1.gst_added, "NoTax": True}},
        {"leaves_out": ()},
        {"counts": g1.counts[:-1]},
    ):
        assert bas.label_mapping(g1.model_copy(update=change)) != bas.MAPPINGS[(bas.LABEL_G1, JULY_2026)]
    row = schema.SalesRegisterRows.model_validate(
        yaml.safe_load(GSTR3B_BLOCKS[("in.gst.gstr3b.table_3_1_c", APRIL_2026)])
    )
    narrowed = row.model_copy(update={"supply_types": ("Nil Rated",)})
    assert gstr3b.from_computes(narrowed) != gstr3b.MAPPINGS[("in.gst.gstr3b.table_3_1_c", APRIL_2026)]


def test_schema_value_sets_match_what_the_readers_accept() -> None:
    assert set(get_args(schema.SalesDocumentType)) == DOCUMENT_TYPES
    assert set(get_args(schema.SalesSupplyType)) == SUPPLY_TYPES
    assert set(get_args(schema.XeroLabel.model_fields["value"].annotation)) == {
        v.value for v in bas.LineValue
    }
