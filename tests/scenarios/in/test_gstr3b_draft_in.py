"""GSTR-3B draft (M3, India): Tables 3.1(a), (b), (c), (e) from the sales register and Table
4(A)(5) from the M2 ITC match, exact to the paisa, every figure with lineage and its rule version;
then the whole sign-off flow to a JSON export that matches the golden file.

Golden: in-gstr3b-2026-09 (documents/sales_register_2026-09.csv; purchase register and GSTR-2B
reused from in-reco-2026q2; expected/gstr3b_draft.json, expected/gstr3b_export.json; arithmetic in
the README). Sources:
- GSTN, FAQs on Form GSTR-3B, question 6 (3.1(a) from GSTR-1 4A/5/7..., 3.1(b) from 6A exports and
  6B SEZ supplies, 3.1(c) from Table 8 nil rated and exempted, 3.1(e) from Table 8 non-GST, 4A(5)
  "All other ITC" on a net basis): https://tutorial.gst.gov.in/userguide/returns/GSTR3B.htm
- GSTN, Create and submit GSTR-3B (Table 3.1 columns "Total Taxable value, Integrated Tax, Central
  Tax, State/UT Tax and CESS"): https://tutorial.gst.gov.in/userguide/returns/Create_and_Submit_GSTR3B.htm
- CLAUDE.md non-negotiables 1, 3, 4, 5 and "Architecture" (portal filing is export-only).

Interfaces: tests/m3_support.py (items 5-8).
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable
from decimal import Decimal

from tests.acceptance_support import Harness
from tests.m3_support import (
    GSTR2B,
    HEX64,
    IN_DATASET,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    UTC_TS,
    approve,
    canonical_bytes,
    dry_run,
    expected,
    export,
    export_content,
    figures,
    get_return,
    golden_figure,
    india_draft,
    ok,
    pack_version,
    project_figure,
    request_draft,
    request_review,
    sha256_hex,
)

EXPECTED = expected(IN_DATASET, "gstr3b_draft.json")
EXPECTED_EXPORT = expected(IN_DATASET, "gstr3b_export.json")


def test_sales_register_is_classified(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (documents/sales_register_2026-09.csv). Interface item 5: Intake
    recognises the sales-register header from its structure (format ``sales_register_csv``) and
    classifies it as the new doc_type ``sales_register``, with no model call."""
    firm, _ = india_draft(harness)
    listing = harness.api.get(f"/api/clients/{firm.client_id}/documents", headers=firm.preparer.auth)
    assert listing.status_code == 200, listing.text[:300]
    types = {d["filename"]: d["doc_type"] for d in listing.json()}
    assert types == {
        SALES_REGISTER: "sales_register",
        PURCHASE_REGISTER: "purchase_register",
        GSTR2B: "gstr2b",
    }


def test_gstr3b_draft_matches_golden(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (expected/gstr3b_draft.json). September 2026: 3.1(a) taxable
    4,89,237.68 with IGST 33,390.09 and CGST = SGST 27,336.35 (two B2B intra-state invoices, one
    inter-state, one B2C summary); 3.1(b) 3,10,000.00 to an SEZ developer; 3.1(c) 16,500.00 nil
    rated + exempted; 3.1(e) 7,250.00 non-GST; August and October invoices left out; 4(A)(5) the
    M2 eligible ITC 46,400.00 / 8,100.00 / 8,100.00 / 0.00. Every figure: amount, status, rule
    version and lineage exactly as the golden file."""
    firm, return_id = india_draft(harness)
    ret = get_return(harness, firm.preparer, return_id)
    assert ret["outcome"] == "ok", ret.get("missing")
    got = {field: project_figure(f, firm.files) for field, f in figures(ret).items()}
    want = {f["field"]: golden_figure(f) for f in EXPECTED["figures"]}
    assert got == want
    content = ret["content"]
    assert (content["form"], content["jurisdiction"], content["client_id"]) == (
        "GSTR-3B",
        "in",
        firm.client_id,
    )
    assert (content["registration_id"], content["period"], content["currency"]) == (
        EXPECTED["registration_id"],
        EXPECTED["period"],
        "INR",
    )


def test_gstr3b_figures_add_up_to_the_paisa(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (README arithmetic). Recomputed from the register with Decimal:
    3.1(a) taxable = 2,40,000.00 + 1,85,500.50 + 48,305.08 + 15,432.10 = 4,89,237.68; CGST =
    21,600.00 + 4,347.46 + 1,388.89 = 27,336.35."""
    firm, return_id = india_draft(harness)
    figs = figures(get_return(harness, firm.preparer, return_id))
    taxable = sum(Decimal(v) for v in ("240000.00", "185500.50", "48305.08", "15432.10"))
    cgst = Decimal("21600.00") + Decimal("4347.46") + Decimal("1388.89")
    assert Decimal(figs["3.1(a).taxable_value"]["amount"]) == taxable == Decimal("489237.68")
    assert (
        Decimal(figs["3.1(a).central_tax"]["amount"])
        == cgst
        == Decimal(figs["3.1(a).state_ut_tax"]["amount"])
    )


def test_version_is_the_hash_of_the_content(harness: Harness) -> None:
    """Source: CLAUDE.md "Sign-off gates" (approval names the exact version approved). Interface
    item 6: version = SHA-256 of the canonical JSON of ``content``; content records the pack
    version the figures were computed with."""
    firm, return_id = india_draft(harness)
    ret = get_return(harness, firm.preparer, return_id)
    assert HEX64.match(ret["version"])
    assert ret["version"] == sha256_hex(canonical_bytes(ret["content"]))
    assert ret["content"]["pack_version"] == pack_version("in")
    assert ret["state"] == "draft" and ret["prepared_by"] == [firm.preparer.user_id]


def test_rows_not_prepared_are_listed_never_zero(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: CLAUDE.md non-negotiable 5. Rows this pass does not draft
    (3.1(d) reverse charge, 4(B) reversals, 4(C) net ITC, 6.1 payment ...) are named in
    ``not_prepared`` and have no figure at all: a blank the preparer must complete, never 0.00."""
    firm, return_id = india_draft(harness)
    ret = get_return(harness, firm.preparer, return_id)
    listed = ret["content"].get("not_prepared")
    assert isinstance(listed, list)
    assert set(EXPECTED["not_prepared_includes"]) <= set(listed)
    rows = {field.rsplit(".", 1)[0] for field in figures(ret)}
    assert rows.isdisjoint(listed)


def test_draft_without_sales_register_is_unknown(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (purchase register and GSTR-2B only). Source: CLAUDE.md
    non-negotiable 5. Every 3.1 figure is ``unknown`` with no amount; missing names
    ``document.sales_register``; 4(A)(5) is still computed from the ITC match."""
    firm, return_id = india_draft(harness, [PURCHASE_REGISTER, GSTR2B])
    ret = get_return(harness, firm.preparer, return_id)
    assert ret["outcome"] == "unknown" and "document.sales_register" in ret["missing"]
    for field, fig in figures(ret).items():
        if field.startswith("3.1"):
            assert (fig["status"], fig["amount"], fig["computed_amount"]) == ("unknown", None, None), field
    assert figures(ret)["4(A)(5).integrated_tax"]["amount"] == "46400.00"


def test_draft_without_gstr2b_leaves_itc_unknown(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (sales and purchase registers only). Source: CGST Rules rule
    36(4)(b), no ITC unless communicated in GSTR-2B,
    https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html.
    4(A)(5) is unknown (never 0.00 and never the register's 82,822.21); missing names
    ``document.gstr2b``; the 3.1 figures are still drafted."""
    firm, return_id = india_draft(harness, [SALES_REGISTER, PURCHASE_REGISTER])
    ret = get_return(harness, firm.preparer, return_id)
    assert ret["outcome"] == "unknown" and "document.gstr2b" in ret["missing"]
    figs = figures(ret)
    for col in ("integrated_tax", "central_tax", "state_ut_tax", "cess"):
        assert (figs[f"4(A)(5).{col}"]["status"], figs[f"4(A)(5).{col}"]["amount"]) == ("unknown", None)
    assert figs["3.1(a).taxable_value"]["amount"] == "489237.68"


def test_period_before_the_rule_version_is_unknown(harness: Harness) -> None:
    """Source: packs/in/gst/gstr3b_tables/*.yaml (effective_from 2026-04-01: earlier periods were
    not checked) and packs/README.md "Periods and versions". A March 2026 draft has no rule version
    for its figures: outcome unknown, missing names ``rule.in.gst.gstr3b.table_3_1_a``, and no
    figure carries an amount."""
    firm, _ = india_draft(harness)
    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-03-01", "2026-03-31")
    assert task["outcome"] == "unknown", task["summary"]
    assert "rule.in.gst.gstr3b.table_3_1_a" in (task["result"] or {}).get("missing", [])
    return_id = (task["result"] or {}).get("data", {}).get("return_id")
    if return_id:
        assert all(
            f["amount"] is None for f in figures(get_return(harness, firm.preparer, return_id)).values()
        )


def test_figures_are_computed_without_any_model(harness_factory: Callable[..., Harness]) -> None:
    """Source: CLAUDE.md non-negotiable 3 (LLMs never decide a tax number). With
    ``LODGR_MODEL_PROVIDER=none`` (every model call refused) the draft is still complete and equal
    to the golden figures."""
    h = harness_factory(LODGR_MODEL_PROVIDER="none")
    firm, return_id = india_draft(h)
    got = {field: f["amount"] for field, f in figures(get_return(h, firm.preparer, return_id)).items()}
    assert got == {f["field"]: f["amount"] for f in EXPECTED["figures"]}


def test_preparer_to_manager_to_golden_json_export(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (expected/gstr3b_export.json). Source: CLAUDE.md "Human-in-the-loop"
    (prepare -> dry run -> review -> approve -> execute) and agents/team1.md scenario example. The
    preparer drafts, dry-runs and requests review; the preparer cannot approve; the manager
    approves the exact version (name, ICAI number, timestamp); the JSON export equals the golden
    file and is byte-for-byte the dry run's preview."""
    firm, return_id = india_draft(harness)
    version = get_return(harness, firm.preparer, return_id)["version"]
    run = dry_run(harness, firm.preparer, return_id, version)
    assert run["version"] == version
    request_review(harness, firm.preparer, return_id, version, run["dry_run_id"])
    assert approve(harness, firm.preparer, return_id, version).status_code == 403
    approval = ok(approve(harness, firm.manager, return_id, version), 201, "manager approves")
    by = approval["approved_by"]
    assert (approval["version"], approval["status"]) == (version, "valid")
    assert (by["user_id"], by["membership_body"], by["membership_number"]) == (
        firm.manager.user_id,
        "ICAI",
        "990002",
    )
    assert by["name"] == firm.manager.name and UTC_TS.match(approval["approved_at"])

    record = ok(export(harness, firm.manager, return_id, version, run["dry_run_id"]), 201, "export")
    assert (record["approval_id"], record["dry_run_id"], record["version"]) == (
        approval["approval_id"],
        run["dry_run_id"],
        version,
    )
    file = export_content(harness, firm.manager, return_id, record["export_id"])
    assert file.status_code == 200
    assert sha256_hex(file.content) == record["sha256"] == run["export_sha256"]
    body = json.loads(file.content)
    assert body == run["export"]
    assert (body["return_id"], body["version"]) == (return_id, version)
    projected = {
        **{k: v for k, v in body.items() if k not in {"notice", "not_prepared"}},
        "return_id": "<return_id>",
        "version": "<version>",
        "figures": [{k: v for k, v in f.items() if k != "label"} for f in body["figures"]],
    }
    assert projected == EXPECTED_EXPORT
    assert body["notice"].strip() and set(EXPECTED["not_prepared_includes"]) <= set(body["not_prepared"])
    assert get_return(harness, firm.manager, return_id)["state"] == "exported"


def test_csv_export_lists_every_figure(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Interface item 8: the CSV export has the header
    ``field,label,amount,status,flags`` and one row per figure with the golden amount."""
    firm, return_id = india_draft(harness)
    version = get_return(harness, firm.preparer, return_id)["version"]
    run = dry_run(harness, firm.preparer, return_id, version)
    request_review(harness, firm.preparer, return_id, version, run["dry_run_id"])
    ok(approve(harness, firm.manager, return_id, version), 201, "manager approves")
    record = ok(
        export(harness, firm.preparer, return_id, version, run["dry_run_id"], "csv"), 201, "csv export"
    )
    file = export_content(harness, firm.preparer, return_id, record["export_id"])
    rows = list(csv.DictReader(io.StringIO(file.content.decode("utf-8"))))
    assert list(rows[0]) == ["field", "label", "amount", "status", "flags"]
    assert [(r["field"], r["amount"]) for r in rows] == [
        (f["field"], f["amount"]) for f in EXPECTED["figures"]
    ]
    assert sha256_hex(file.content) == record["sha256"]


def test_redraft_while_in_review_is_refused(harness: Harness) -> None:
    """Source: CLAUDE.md "Sign-off gates" (the exact version approved). Interface item 5: asking
    for the same return again while it is in review is refused and changes nothing."""
    firm, return_id = india_draft(harness)
    before = get_return(harness, firm.preparer, return_id)
    run = dry_run(harness, firm.preparer, return_id, before["version"])
    request_review(harness, firm.preparer, return_id, before["version"], run["dry_run_id"])
    task = request_draft(harness, firm.manager, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    assert task["outcome"] == "refused", task["summary"]
    after = get_return(harness, firm.preparer, return_id)
    assert (after["state"], after["version"], after["prepared_by"]) == (
        "in_review",
        before["version"],
        [firm.preparer.user_id],
    )
