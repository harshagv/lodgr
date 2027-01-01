"""Computation rules (M3): pack rules with no due date that fix how a return figure is computed
(GSTR-3B and GSTR-1 tables, BAS labels, BAS rounding). Each has a ``kind: computation`` fixture whose cases
pin which version governs a period; the figures themselves are pinned by the golden datasets
in-gstr3b-2026-09, in-gstr1-2026-09 and au-bas-2026q1.

Sources: packs/README.md ("Computation rules"); each fixture file cites its official source
(https://tutorial.gst.gov.in/userguide/returns/GSTR3B.htm for GSTR-3B,
https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas
for BAS, https://cbic-gst.gov.in/pdf/central-tax/ct26-2022.pdf for GSTR-1). Non-negotiable 3: tax figures come from
deterministic, versioned rule packs.

Interface used (already in the rules engine): ``RulePack.active(rule_id, on, production=False)``
returns the version in effect on ``on`` (the period's last day) or raises ``RuleNotFound``; each
rule's ``computes`` (the ``computes:`` block, packs/README.md "Computation rules (M3)", ISS-0040 /
ISS-0045). The draft tests go through the task queue and the returns API with ``LODGR_PACKS_DIR``
pointed at a copy of packs/ (tests/m3_support.py items 5-8).
"""

from __future__ import annotations

import ast
import functools
import re
import shutil
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml

from app.rules_engine import RuleNotFound, RulePack, load_pack, schema
from tests.acceptance_support import ROOT, Harness, golden
from tests.gstr1_support import FIRM, REGISTER, Filers, sale
from tests.m3_support import (
    AU_DATASET,
    IN_DATASET,
    PEOPLE_AU,
    PEOPLE_IN,
    expected,
    figures,
    get_return,
    ingest_in,
    request_draft,
    return_id_of,
    seed_firm,
)

PACKS = ROOT / "packs"
EXPECTED_IDS = {
    "in": {
        "in.gst.gstr3b.table_3_1_a",
        "in.gst.gstr3b.table_3_1_b",
        "in.gst.gstr3b.table_3_1_c",
        "in.gst.gstr3b.table_3_1_e",
        "in.gst.gstr3b.table_4_a_5",
    },
    "au": {"au.gst.bas.label_g1", "au.gst.bas.label_1a", "au.gst.bas.label_1b", "au.gst.bas.whole_dollars"},
}
GSTR1_IDS = {  # apart from those above, as they map no column to a figure: a GSTR-1 has rows
    f"in.gst.gstr1.{name}"
    for name in ("table_4a", "table_5", "table_6a", "table_6b", "table_7", "table_8", "table_9b", "rates")
}


@functools.cache
def pack(jurisdiction: str) -> RulePack:
    return load_pack(PACKS, jurisdiction)


def computation_rules(jurisdiction: str) -> list[Any]:
    return [r for r in pack(jurisdiction).rules if not r.due]


def load(path: Path) -> dict[str, Any]:
    doc: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return doc


def cases() -> list[tuple[str, dict[str, Any]]]:
    out = []
    for j in ("in", "au"):
        for path in sorted({ROOT / r.fixtures for r in computation_rules(j)}):
            for i, case in enumerate(load(path)["cases"]):
                out.append((f"{j}/{path.stem}#{i}", {**case, "_jurisdiction": j}))
    return out


CASES = cases()


@pytest.mark.parametrize("jurisdiction", ["in", "au"])
def test_m3_computation_rules_exist(jurisdiction: str) -> None:
    """Source: packs/README.md ("Computation rules") and the rule files' sources. The first M3
    pass drafts GSTR-3B Tables 3.1(a), (b), (c), (e) and 4(A)(5), and BAS labels G1, 1A and 1B
    rounded down to whole dollars; each figure cites one of these rule ids."""
    assert {r.id for r in computation_rules(jurisdiction)} >= EXPECTED_IDS[jurisdiction]


def test_every_computation_rule_has_a_computation_fixture() -> None:
    """Source: packs/README.md (``fixtures`` must exist; computation fixtures carry ``kind:
    computation``). The fixture's ``rules`` list matches the rules pointing at it, and every case
    names one of them, a whole period and exactly ``in_effect``."""
    covered: set[str] = set()
    for j in ("in", "au"):
        for path in sorted({ROOT / r.fixtures for r in computation_rules(j)}):
            doc = load(path)
            assert doc.get("kind") == "computation", path
            owned = {r.id for r in pack(j).rules if ROOT / r.fixtures == path}
            assert set(doc["rules"]) == owned, path
            for case in doc["cases"]:
                where = f"{path.name}: {case.get('name')}"
                assert case.get("name") and case.get("rule_id") in doc["rules"], where
                start, end = case["period"]
                assert isinstance(start, date) and isinstance(end, date) and start <= end, where
                assert isinstance(case["expect"].get("in_effect"), bool), where
                covered.add(case["rule_id"])
    all_ids = {r.id for j in ("in", "au") for r in computation_rules(j)}
    assert covered == all_ids


def test_every_computation_version_is_exercised() -> None:
    """Source: agents/team1.md (effective-date boundaries). Each version has an ``in_effect: true``
    case whose period ends inside its range, and the rule has an ``in_effect: false`` case before
    its first version (unchecked periods are never guessed)."""
    for j in ("in", "au"):
        for rule in computation_rules(j):
            mine = [c for _, c in CASES if c["rule_id"] == rule.id]
            assert any(c["expect"]["in_effect"] and rule.in_effect(c["period"][1]) for c in mine), rule.id
            assert any(not c["expect"]["in_effect"] for c in mine), rule.id


def test_computation_rules_have_no_due_or_conditions() -> None:
    """Source: packs/README.md ("Computation rules": no ``due`` block, so the calendar never lists
    them; no ``applies_if`` in this pass, the facts a figure needs are named by the draft)."""
    for j in ("in", "au"):
        for rule in computation_rules(j):
            assert rule.due == {} and rule.applies_if == {}, rule.id
            assert rule.form in {"GSTR-3B", "GSTR-1", "BAS"}, rule.id


@pytest.mark.parametrize("case", [c for _, c in CASES], ids=[i for i, _ in CASES])
def test_rules_engine_picks_the_governing_version(case: dict[str, Any]) -> None:
    """Source: the fixture file's cited source. The version in effect on the period's last day
    governs (packs/README.md "Periods and versions"); none -> RuleNotFound."""
    rule_pack = pack(case["_jurisdiction"])
    on = case["period"][1]
    expect = case["expect"]
    if not expect["in_effect"]:
        with pytest.raises(RuleNotFound):
            rule_pack.active(case["rule_id"], on, production=False)
        return
    rule = rule_pack.active(case["rule_id"], on, production=False)
    if "version_effective_from" in expect:
        assert rule.effective_from == expect["version_effective_from"]
    if "form" in expect:
        assert rule.form == expect["form"]


# -- computes: blocks (ISS-0040 / ISS-0045 / ISS-0046) ---------------------------------------------

# The golden drafts whose figures cite the rules the drafts use (expected/*.json ``rules``).
DRAFTS = {"in": (IN_DATASET, "gstr3b_draft.json"), "au": (AU_DATASET, "bas_draft.json")}
# The rounding step every BAS label applies after summing (kind ``round``, ISS-0046).
WHOLE_DOLLARS = "au.gst.bas.whole_dollars"


def computes_kind(jurisdiction: str, field: str, rule_id: str) -> str:
    """The computes: kind a figure's rule needs (packs/README.md "Computation rules (M3)"): Table
    3.1 rows sum sales-register rows, Table 4(A)(5) is the eligible ITC of the GSTR-2B match, BAS
    labels sum Xero lines, and the BAS rounding rule rounds each label's sum."""
    if rule_id == WHOLE_DOLLARS:
        return "round"
    if jurisdiction == "au":
        return "xero_label"
    return "eligible_itc" if field.startswith("4(A)(5).") else "sales_register_rows"


def test_every_mapped_computation_rule_carries_a_computes_block() -> None:
    """Golden: in-gstr3b-2026-09, au-bas-2026q1 (the rules each drafted figure cites). Sources:
    packs/README.md "Computation rules (M3)"; CLAUDE.md non-negotiable 3 (rules are versioned data);
    https://tutorial.gst.gov.in/userguide/returns/GSTR3B.htm (FAQ 6: Table 3.1 rows from the outward
    supplies, 4A(5) "All other ITC");
    https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas/step-1-sales
    and .../step-5-summary (G1, 1A, 1B from the records);
    https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas
    ("round down to whole dollars (don't show cents)").

    Every GSTR-3B table rule, BAS label rule and the BAS rounding rule the drafts use carries, in
    every version in the pack, a ``computes:`` block of the kind its figure needs, so the mapping
    and the rounding step are pack data and not code (ISS-0045 STEP A; ISS-0046 for the rounding
    rule's ``round`` block)."""
    used: dict[tuple[str, str], str] = {}
    for jurisdiction, (dataset, name) in DRAFTS.items():
        for fig in expected(dataset, name)["figures"]:
            for ref in fig["rules"]:
                kind = computes_kind(jurisdiction, fig["field"], ref["id"])
                assert used.setdefault((jurisdiction, ref["id"]), kind) == kind, ref["id"]
    assert {rule_id for _, rule_id in used} == EXPECTED_IDS["in"] | EXPECTED_IDS["au"]
    for (jurisdiction, rule_id), kind in sorted(used.items()):
        versions = [r for r in pack(jurisdiction).rules if r.id == rule_id]
        assert versions, rule_id
        for version in versions:
            where = f"{rule_id}@{version.effective_from}"
            assert version.computes is not None, f"{where}: no computes: block"
            assert version.computes.kind == kind, where


# -- packs/README.md names only code that exists (ISS-0047) ----------------------------------------

README_SECTION = "## Computation rules (M3)"
# A repository file the README names: app/..., unit/..., packs/... and the like, with an extension.
REPO_PATH = re.compile(r"(?<![\w/])(?:app|unit|tests|packs|scripts|sim)/[\w./-]*\w\.(?:py|yaml|json|md)\b")
# A `module.NAME` the README names: `bas.rounding_quantum`, `gstr3b.from_computes`.
MODULE_NAME = re.compile(r"([a-z_][a-z0-9_]*)\.([A-Za-z_]\w*)")
CONSTANT = re.compile(r"[A-Z][A-Z0-9_]+")  # `MAPPINGS`, or a closed-list value such as `BASEXCLUDED`
# Bare upper-case words the section may use as data, not code: the Xero values the schema accepts.
XERO_VALUES = set(get_args(schema.XeroType)) | set(get_args(schema.XeroTaxType))


def readme_section(title: str) -> str:
    """The text of packs/README.md from the ``## title`` heading to the next ``## `` heading."""
    text = (PACKS / "README.md").read_text(encoding="utf-8")
    start = text.index(f"\n{title}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else len(text)]


def top_level_names(path: Path) -> set[str]:
    """The names a Python module defines at top level (assignments, functions, classes, imports)."""
    names: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.TypeAlias):
            names.add(node.name.id)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            names |= {(a.asname or a.name).split(".")[0] for a in node.names}
    return names


def test_packs_readme_names_only_code_that_exists() -> None:
    """Source: packs/README.md "Computation rules (M3)", the reference pack authors and reviewers
    rely on; ISS-0047 (after ISS-0045 deleted the engines' ``MAPPINGS`` code tables, the section
    still said the engines apply them).

    Every piece of code the section names must exist on this checkout:
    - a repository file path (``app/returns/bas.py``, ``unit/test_rules_computes.py``, the pack files
      in its examples) is a file on disk;
    - ``module.NAME`` whose module is a Python file under app/ (``bas.rounding_quantum``) names a
      file the section also gives by path, and NAME is defined at the top level of that file;
    - a bare upper-case word in backticks is either a Xero ``Type``/``TaxType`` value the schema
      accepts (``RECEIVE``, ``BASEXCLUDED``) or a name defined at the top level of a module the
      section gives by path (``MAPPINGS`` is neither once ISS-0045 deleted it).
    The names it must find (``bas.rounding_quantum``, the two engines and the schema) keep it from
    passing vacuously; if the section stops naming the converter, the README and this list change
    together."""
    section = readme_section(README_SECTION)
    problems: list[str] = []

    paths = set(REPO_PATH.findall(section))
    problems += [f"{p}: no such file" for p in sorted(paths) if not (ROOT / p).is_file()]
    modules: dict[str, set[str]] = {}
    for p in sorted(paths):
        if p.startswith("app/") and p.endswith(".py") and (ROOT / p).is_file():
            modules.setdefault(Path(p).stem, set()).update(top_level_names(ROOT / p))
    app_stems = {path.stem for path in (ROOT / "app").rglob("*.py")}

    code_names: set[str] = set()
    constants: set[str] = set()
    for token in re.findall(r"`([^`\n]+)`", section):
        if m := MODULE_NAME.fullmatch(token):
            module, name = m.groups()
            if module not in app_stems:
                continue  # not a module name (e.g. a rule id or a key path)
            code_names.add(token)
            if module not in modules:
                problems.append(f"`{token}`: the section does not name the file of module {module}")
            elif name not in modules[module]:
                problems.append(f"`{token}`: {module} defines no {name}")
        elif CONSTANT.fullmatch(token):
            constants.add(token)
            if token not in XERO_VALUES and not any(token in names for names in modules.values()):
                problems.append(
                    f"`{token}`: neither a Xero value the schema accepts nor defined in {sorted(modules)}"
                )

    assert problems == [], "\n".join(problems)
    assert {"bas.rounding_quantum"} <= code_names, code_names
    assert {
        "app/returns/gstr3b.py",
        "app/returns/bas.py",
        "app/rules_engine/schema.py",
        "unit/test_rules_computes.py",
    } <= paths, paths
    assert {"RECEIVE", "SPEND", "BASEXCLUDED"} <= constants, constants


def copy_packs(tmp_path: Path, rule_file: str, change: Callable[[dict[str, Any]], None]) -> Path:
    """A copy of packs/ under ``tmp_path`` with one rule file changed by ``change`` (YAML round trip)."""
    packs = tmp_path / "packs"
    shutil.copytree(PACKS, packs)
    path = packs / rule_file
    rule: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(rule)
    path.write_text(yaml.safe_dump(rule, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return packs


def draft_with(
    packs: Path,
    jurisdiction: str,
    harness_factory: Callable[..., Harness],
    start_simulator: Callable[..., str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The golden period's draft (GSTR-3B September 2026, or BAS July-September 2026) made by an app
    whose ``LODGR_PACKS_DIR`` is ``packs``: the finished task and the return."""
    if jurisdiction == "in":
        h = harness_factory(LODGR_PACKS_DIR=str(packs))
        firm = seed_firm(h, IN_DATASET, PEOPLE_IN)
        ingest_in(h, firm)
        task = request_draft(h, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    else:
        sim = start_simulator(golden(AU_DATASET) / "sim")
        h = harness_factory(LODGR_PACKS_DIR=str(packs), LODGR_SIM_URL=sim)
        firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
        task = request_draft(h, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    ret = get_return(h, firm.preparer, return_id_of(task))
    # The draft was computed with the copied pack, not packs/.
    assert ret["content"]["pack_version"] == load_pack(packs, jurisdiction).version
    return task, ret


def nil_rated_only(rule: dict[str, Any]) -> None:
    assert rule["computes"]["supply_types"] == ["Nil Rated", "Exempted"]
    rule["computes"]["supply_types"] = ["Nil Rated"]


def exclusive_lines_without_gst(rule: dict[str, Any]) -> None:
    assert rule["computes"]["gst_added"]["Exclusive"] is True
    rule["computes"]["gst_added"]["Exclusive"] = False


@pytest.mark.parametrize(
    ("jurisdiction", "rule_file", "change", "changed"),
    [
        pytest.param(
            "in",
            "in/gst/gstr3b_tables/table_3_1_c.yaml",
            nil_rated_only,
            # Only line 7 (nil rated, 12,000.00); the exempt line 8 (4,500.00) drops out.
            {
                "3.1(c).taxable_value": {
                    "amount": "12000.00",
                    "exact_amount": "12000.00",
                    "lineage": ["line:7"],
                }
            },
            id="gstr3b-3.1c-nil-rated-only",
        ),
        pytest.param(
            "au",
            "au/gst/bas_labels/label_g1.yaml",
            exclusive_lines_without_gst,
            # Line #15 (2,000.00 + 200.00 GST, Exclusive) counts 2,000.00: 21,450.40 - 200.00.
            {"G1": {"amount": "21250.00", "exact_amount": "21250.40"}},
            id="bas-g1-exclusive-without-gst",
        ),
    ],
)
def test_drafts_read_the_mapping_from_the_rule_version(
    tmp_path: Path,
    harness_factory: Callable[..., Harness],
    start_simulator: Callable[..., str],
    jurisdiction: str,
    rule_file: str,
    change: Callable[[dict[str, Any]], None],
    changed: dict[str, dict[str, Any]],
) -> None:
    """Golden: in-gstr3b-2026-09 (README: 3.1(c) = 12,000.00 nil rated + 4,500.00 exempted) and
    au-bas-2026q1 (README: G1 line #15 is Exclusive, 2,000.00 + 200.00 GST). Sources:
    packs/README.md "Computation rules (M3)" (the figure follows the ``computes:`` block of the
    version in effect); CLAUDE.md non-negotiable 3 (packs are data);
    https://tutorial.gst.gov.in/userguide/returns/GSTR3B.htm and
    https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas/step-1-sales
    (the rules' cited sources).

    With a copy of packs/ in which one rule version's block is changed (3.1(c) narrowed to
    ``[Nil Rated]``; G1 with ``gst_added.Exclusive: false``), the draft's figure changes exactly as
    the block says and every other figure stays the golden one. The changed blocks are test
    inputs, not proposed rules.

    Pins that app/returns/gstr3b.py and bas.py take the mapping from ``rule.computes`` of the
    version in effect (ISS-0045): an engine that ignored the pack's block would keep 3.1(c) at
    16,500.00 and G1 at 21,450.00."""
    packs = copy_packs(tmp_path, rule_file, change)
    _, ret = draft_with(packs, jurisdiction, harness_factory, start_simulator)
    assert ret["outcome"] == "ok", ret.get("missing")
    dataset, name = DRAFTS[jurisdiction]
    want = {f["field"]: (f["amount"], f["exact_amount"]) for f in expected(dataset, name)["figures"]}
    for field, values in changed.items():
        want[field] = (values["amount"], values["exact_amount"])
    figs = figures(ret)
    assert {field: (f["amount"], f["exact_amount"]) for field, f in figs.items()} == want
    for field, values in changed.items():
        if "lineage" in values:
            assert sorted(ref["locator"] for ref in figs[field]["lineage"]) == values["lineage"]


def by_rule_id(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(refs, key=lambda r: str(r["id"]))


def drop_block(rule: dict[str, Any]) -> None:
    assert "computes" in rule
    del rule["computes"]


@pytest.mark.parametrize(
    ("jurisdiction", "rule_file", "marker", "unknown"),
    [
        pytest.param(
            "in",
            "in/gst/gstr3b_tables/table_3_1_c.yaml",
            "mapping.in.gst.gstr3b.table_3_1_c:2026-04-01",
            {
                f"3.1(c).{c}"
                for c in ("taxable_value", "integrated_tax", "central_tax", "state_ut_tax", "cess")
            },
            id="gstr3b-3.1c",
        ),
        pytest.param(
            "au",
            "au/gst/bas_labels/label_1a.yaml",
            "mapping.au.gst.bas.label_1a@2026-07-01",
            # The line classification is joint across the labels, so no label is drafted.
            {"G1", "1A", "1B"},
            id="bas-1a",
        ),
    ],
)
def test_a_rule_version_without_a_computes_block_is_unknown(
    tmp_path: Path,
    harness_factory: Callable[..., Harness],
    start_simulator: Callable[..., str],
    jurisdiction: str,
    rule_file: str,
    marker: str,
    unknown: set[str],
) -> None:
    """Golden: in-gstr3b-2026-09, au-bas-2026q1. Sources: packs/README.md "Computation rules (M3)"
    (a version without a block makes its figure unknown, ``mapping.<id>...``, never computed with
    another version's mapping); CLAUDE.md non-negotiable 5 (unknown means unknown); markers as
    pinned today by unit/test_gstr3b.py and unit/test_returns_bas.py (``mapping.<id>:<date>`` for
    GSTR-3B, ``mapping.<id>@<date>`` for BAS).

    With a copy of packs/ whose version in effect of table_3_1_c (or label_1a) has no
    ``computes:`` block, the draft is unknown with exactly that marker missing: the affected
    figures have no amount but still cite the version in effect; every other figure is the golden
    one.

    Pins that the engines never fall back to a mapping held anywhere but the version in effect
    (ISS-0045): a block-less version gives its exact unknown marker, not a computed figure."""
    packs = copy_packs(tmp_path, rule_file, drop_block)
    task, ret = draft_with(packs, jurisdiction, harness_factory, start_simulator)
    assert task["outcome"] == "unknown", task["summary"]
    assert task["result"]["missing"] == [marker]
    assert ret["outcome"] == "unknown" and ret["missing"] == [marker]
    dataset, name = DRAFTS[jurisdiction]
    golden_figs = {f["field"]: f for f in expected(dataset, name)["figures"]}
    figs = figures(ret)
    assert set(figs) == set(golden_figs)
    for field, fig in figs.items():
        if field in unknown:
            assert (fig["status"], fig["amount"], fig["computed_amount"]) == ("unknown", None, None), field
            assert by_rule_id(fig["rules"]) == by_rule_id(golden_figs[field]["rules"]), field
        else:
            assert (fig["status"], fig["amount"]) == ("computed", golden_figs[field]["amount"]), field


# -- the BAS rounding step is the rule version's round block (ISS-0046) ----------------------------

WHOLE_DOLLARS_FILE = "au/gst/bas_labels/whole_dollars.yaml"
WHOLE_DOLLARS_MARKER = "mapping.au.gst.bas.whole_dollars@2026-07-01"
# packs/README.md "Computation rules (M3)": the whole_dollars@2026-07-01 block, round down to $1.
WHOLE_DOLLARS_BLOCK = {"kind": "round", "quantum": 1, "direction": "down"}


def whole_dollars_block(rule: dict[str, Any]) -> dict[str, Any]:
    block: dict[str, Any] = rule["computes"]
    assert block == WHOLE_DOLLARS_BLOCK
    return block


def quantum(value: int | float) -> Callable[[dict[str, Any]], None]:
    def change(rule: dict[str, Any]) -> None:
        whole_dollars_block(rule)["quantum"] = value

    return change


def no_round_block(rule: dict[str, Any]) -> None:
    whole_dollars_block(rule)
    del rule["computes"]


def label_1a_block(rule: dict[str, Any]) -> None:
    """A block of another kind: label_1a's ``xero_label`` block, which the schema accepts on an au
    computation rule but which is no rounding step."""
    whole_dollars_block(rule)
    rule["computes"] = load(PACKS / "au/gst/bas_labels/label_1a.yaml")["computes"]


@pytest.mark.parametrize(
    ("change", "shown"),
    [
        pytest.param(no_round_block, None, id="no-block"),
        pytest.param(label_1a_block, None, id="block-of-another-kind"),
        # Golden exact sums: G1 21,450.40, 1A 1,800.00, 1B 532.05 (au-bas-2026q1 README).
        pytest.param(quantum(0.01), {"G1": "21450.40", "1A": "1800.00", "1B": "532.05"}, id="quantum-0.01"),
        pytest.param(quantum(100), {"G1": "21400.00", "1A": "1800.00", "1B": "500.00"}, id="quantum-100"),
    ],
)
def test_bas_rounding_reads_the_rule_version(
    tmp_path: Path,
    harness_factory: Callable[..., Harness],
    start_simulator: Callable[..., str],
    change: Callable[[dict[str, Any]], None],
    shown: dict[str, str] | None,
) -> None:
    """Golden: au-bas-2026q1 (README: G1 = 21,450.40 -> 21,450.00, 1A = 1,800.00, 1B = 532.05 ->
    532.00, each "rounded down to whole dollars after summing"). Sources:
    https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas
    ("round down to whole dollars (don't show cents)", the rule's cited source); packs/README.md
    "Computation rules (M3)" (the ``round`` kind; a version in effect without a block, or with a
    block of another kind, makes its figures unknown, ``mapping.<id>@<date>`` for BAS, never
    computed with another version's mapping); CLAUDE.md non-negotiables 3 (packs are data) and 5
    (unknown means unknown); ISS-0046.

    With a copy of packs/ in which the version in effect of au.gst.bas.whole_dollars (2026-07-01)
    is changed:
    - no ``computes:`` block, or a block of another kind (label_1a's ``xero_label`` block): the
      draft is unknown with exactly ``mapping.au.gst.bas.whole_dollars@2026-07-01`` missing, and G1,
      1A and 1B have no amount but still cite their label rule and whole_dollars@2026-07-01;
    - ``quantum: 0.01`` or ``quantum: 100``: the draft is ok and each label's amount is its golden
      exact sum rounded down to that quantum (exact_amount keeps the cents), citing the same rules.
    The changed blocks are test inputs, not proposed rules.

    Pins that app/returns/bas.py takes the rounding step from the ``round`` block of the
    whole_dollars version in effect (ISS-0046 STEP 3), not from a code table: an engine that
    rounded with a code table would still draft the golden 21,450.00 / 1,800.00 / 532.00 in every
    case."""
    packs = copy_packs(tmp_path, WHOLE_DOLLARS_FILE, change)
    task, ret = draft_with(packs, "au", harness_factory, start_simulator)
    dataset, name = DRAFTS["au"]
    golden_figs = {f["field"]: f for f in expected(dataset, name)["figures"]}
    figs = figures(ret)
    assert set(figs) == set(golden_figs) == {"G1", "1A", "1B"}
    if shown is None:
        assert task["outcome"] == "unknown", task["summary"]
        assert task["result"]["missing"] == [WHOLE_DOLLARS_MARKER]
        assert ret["outcome"] == "unknown" and ret["missing"] == [WHOLE_DOLLARS_MARKER]
        for field, fig in figs.items():
            assert (fig["status"], fig["amount"], fig["computed_amount"], fig.get("exact_amount")) == (
                "unknown",
                None,
                None,
                None,
            ), field
            assert by_rule_id(fig["rules"]) == by_rule_id(golden_figs[field]["rules"]), field
        return
    assert ret["outcome"] == "ok", ret.get("missing")
    assert {
        field: (f["status"], f["amount"], f["computed_amount"], f["exact_amount"])
        for field, f in figs.items()
    } == {
        field: ("computed", amount, amount, golden_figs[field]["exact_amount"])
        for field, amount in shown.items()
    }
    for field, fig in figs.items():
        assert by_rule_id(fig["rules"]) == by_rule_id(golden_figs[field]["rules"]), field


def test_gstr1_rules_exist() -> None:
    """Each table that a GSTR-1 draft fills has a rule, and so have the rates. The two with numbers have all of them (packs/README.md,
    "GSTR-1 tables"), in quotation marks, as a binary fraction is no amount.

    Source: https://cbic-gst.gov.in/pdf/central-tax/ct26-2022.pdf (FORM GSTR-1 and its instructions as in force). Contract:
    tests/scenarios/in/test_gstr1_draft_in.py item 3."""
    rules = [r for r in computation_rules("in") if r.id.startswith("in.gst.gstr1.")]
    assert {r.id for r in rules} == GSTR1_IDS
    for rule in rules:
        numbers = {k: v for k, v in (rule.threshold or {}).items() if k != "currency"}
        if rule.id.endswith(".table_5"):
            assert set(numbers) == {"invoice_value_above"}
        elif rule.id.endswith(".rates"):
            assert set(numbers) == {"rates_percent", "off_by_at_most", "others_off_by_at_least_times"}
            assert isinstance(numbers.pop("others_off_by_at_least_times"), int)
            rates = numbers.pop("rates_percent")
            assert all(re.fullmatch(r"\d+\.\d\d", r) for r in rates) and rates == sorted(
                set(rates), key=Decimal
            )
        else:
            assert numbers == {}
        assert all(re.fullmatch(r"\d+\.\d\d", value) for value in numbers.values()), rule.id


def test_gstr1_drafts_read_the_limit_and_the_rates_from_the_rule_version(
    harness_factory: Callable[..., Harness], tmp_path: Path
) -> None:
    """Neither the limit of Table 5 nor the rates stand in the code. A sale of 59,000.00 to a consumer in Kerala is in Table 7 and, by a pack with
    a limit of 50,000.00, in Table 5. A line at 12% has no rate, and has one by a pack that lists 12%. If one of the rules has no
    version for the month, no table has a row or a total, and the rule is named.

    Source: https://gstcouncil.gov.in/sites/default/files/2024-09/central-tax-12-2024-11072024.pdf (rule 59(4): a notification changed the
    limit in 2024); non-negotiable 3. Contract: tests/scenarios/in/test_gstr1_draft_in.py items 1, 4 and 6."""
    lines = [
        sale("", "B/1", "50000.00", igst="9000.00", place="32"),
        sale(FIRM, "B/2", "1000.00", half="60.00"),
    ]

    filers = Filers(harness_factory())

    def drafted(packs: Path) -> tuple[list[tuple[str, str]], list[str]]:
        filers.h = harness_factory(LODGR_PACKS_DIR=str(packs))  # another app on the same database
        got = filers.lines(*lines)
        return [(row["table"], row["rate"]) for row in got.rows], got.named()

    def lower(rule: dict[str, Any]) -> None:
        rule["threshold"]["invoice_value_above"] = "50000.00"

    def more(rule: dict[str, Any]) -> None:
        rule["threshold"]["rates_percent"].append("12.00")

    def later(rule: dict[str, Any]) -> None:
        rule["effective_from"] = date(2026, 10, 1)

    tables = "in/gst/gstr1_tables"
    no_rate = [f"line.rate:{REGISTER}:3"]
    assert drafted(PACKS) == ([("7B", "18.00")], no_rate)
    assert drafted(copy_packs(tmp_path / "limit", f"{tables}/table_5.yaml", lower)) == (
        [("5", "18.00")],
        no_rate,
    )
    assert drafted(copy_packs(tmp_path / "rates", f"{tables}/rates.yaml", more)) == (
        [("4A", "12.00"), ("7B", "18.00")],
        [],
    )
    assert drafted(copy_packs(tmp_path / "later", f"{tables}/table_8.yaml", later)) == (
        [],
        ["rule.in.gst.gstr1.table_8"],
    )
