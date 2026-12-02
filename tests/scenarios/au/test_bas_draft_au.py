"""BAS draft (M3, Australia): G1, 1A and 1B from the client's Xero records, rounded down to whole
dollars, every figure with lineage and its rule versions; a GST-coding override flags 1B for the
reviewer; then the sign-off flow to a JSON export that matches the golden file.

Golden: au-bas-2026q1 (sim/xero.json: the M2 au-reco-2026q1 organisation after reconciliation,
plus synthetic sales; expected/bas_draft.json, expected/bas_draft_g1_excluding_gst.json,
expected/bas_export.json; arithmetic in the README). Sources:
- ATO, Step 1: Sales (G1 under the accounts method: GST-free, input-taxed and taxable sales; GST
  included only if the business chose GST-inclusive amounts):
  https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas/step-1-sales
- ATO, Step 5: Summary (1A and 1B taken from the records under the accounts method):
  https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas/step-5-summary
- ATO, Instructions for completing your BAS ("round down to whole dollars (don't show cents)"):
  https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas
- Xero Accounting API types (AU tax types; LineAmountTypes Exclusive / Inclusive / NoTax):
  https://developer.xero.com/documentation/api/accounting/types

Interfaces: tests/m3_support.py (items 5-8); the Xero connector and simulator endpoint are M2's
(tests/scenarios/au/test_ledger_vs_feed_au.py).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests.acceptance_support import Harness, golden, load_json
from tests.m3_support import (
    AU_DATASET,
    PEOPLE_AU,
    approve,
    australia_draft,
    dry_run,
    expected,
    export,
    export_content,
    figures,
    get_return,
    golden_figure,
    ok,
    pack_version,
    project_figure,
    request_draft,
    request_review,
    seed_firm,
    sha256_hex,
)

EXPECTED = expected(AU_DATASET, "bas_draft.json")
EXPECTED_EXCL = expected(AU_DATASET, "bas_draft_g1_excluding_gst.json")
EXPECTED_EXPORT = expected(AU_DATASET, "bas_export.json")


@pytest.fixture
def with_sim(harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]) -> Harness:
    return harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_DATASET) / "sim"))


def test_simulator_serves_the_post_reconciliation_organisation(start_simulator: Callable[..., str]) -> None:
    """Golden: au-bas-2026q1 (sim/xero.json). Harness check: the simulator serves the dataset, and
    every M2 bank transaction (au-reco-2026q1) is carried over unchanged, so the BAS purchases are
    the reconciled M2 data."""
    base = start_simulator(golden(AU_DATASET) / "sim")
    served = httpx.get(f"{base}/xero/organisations/karri-joinery/bank-transactions", timeout=10).json()
    assert served["simulated"] is True and len(served["BankTransactions"]) == 15
    m2 = load_json(golden("au-reco-2026q1") / "sim" / "xero.json")["karri-joinery"]["BankTransactions"]
    assert served["BankTransactions"][: len(m2)] == m2


def test_bas_draft_matches_golden(with_sim: Harness) -> None:
    """Golden: au-bas-2026q1 (expected/bas_draft.json). July-September 2026, GST-inclusive G1:
    G1 = 5,500 + 8,800 + 3,300 + 1,650.40 GST-free + 2,200 (2,000 + 200 GST on an Exclusive line)
    = 21,450.40 -> 21,450.00; 1A = 1,800.00; 1B = 532.05 -> 532.00. The owner's loan (BASEXCLUDED),
    the ATO payment, the DELETED duplicate and the October receipt are left out."""
    firm, return_id = australia_draft(with_sim)
    ret = get_return(with_sim, firm.preparer, return_id)
    assert ret["outcome"] == "ok", ret.get("missing")
    got = {field: project_figure(f, firm.files) for field, f in figures(ret).items()}
    assert got == {f["field"]: golden_figure(f) for f in EXPECTED["figures"]}
    content = ret["content"]
    assert (content["form"], content["registration_id"], content["period"], content["currency"]) == (
        "BAS",
        "45900000029",
        "2026-07-01/2026-09-30",
        "AUD",
    )
    assert content["pack_version"] == pack_version("au")
    assert set(EXPECTED["not_prepared_includes"]) <= set(content["not_prepared"])
    assert set(figures(ret)).isdisjoint(content["not_prepared"])


def test_amounts_round_down_to_whole_dollars(with_sim: Harness) -> None:
    """Source: ATO, Instructions for completing your BAS ("round down to whole dollars (don't show
    cents)"), rule au.gst.bas.whole_dollars. 1B's exact 532.05 is reported as 532.00 (never 533 or
    532.05) and G1's 21,450.40 as 21,450.00; both cite the rounding rule."""
    firm, return_id = australia_draft(with_sim)
    figs = figures(get_return(with_sim, firm.preparer, return_id))
    assert (figs["1B"]["exact_amount"], figs["1B"]["amount"]) == ("532.05", "532.00")
    assert (figs["G1"]["exact_amount"], figs["G1"]["amount"]) == ("21450.40", "21450.00")
    for fig in figs.values():
        assert "au.gst.bas.whole_dollars" in {r["id"] for r in fig["rules"]}


def test_g1_excluding_gst_when_the_client_chose_it(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-bas-2026q1 (expected/bas_draft_g1_excluding_gst.json). Source: ATO Step 1
    (accounts method: "Include the GST on the taxable sales only if you have chosen to report
    amounts that include GST"). With profile ``bas_g1_includes_gst: false``, G1 = 21,450.40 -
    1,800.00 = 19,650.40 -> 19,650.00; 1A and 1B are unchanged."""
    h = harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_DATASET) / "sim"))
    firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
    profile = {
        **load_json(golden(AU_DATASET) / "clients.json")["clients"][0]["profile"],
        "bas_g1_includes_gst": False,
    }
    assert (
        h.api.put(
            f"/api/clients/{firm.client_id}/profile", headers=firm.partner.auth, json={"profile": profile}
        ).status_code
        == 200
    )
    task = request_draft(h, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    ret = get_return(h, firm.preparer, task["result"]["data"]["return_id"])
    got = {field: project_figure(f, firm.files) for field, f in figures(ret).items()}
    assert got == {f["field"]: golden_figure(f) for f in EXPECTED_EXCL["figures"]}


def test_g1_is_unknown_without_the_gst_inclusive_choice(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Source: ATO Step 1 (G1 depends on the client's choice) and CLAUDE.md non-negotiable 5.
    Without ``profile.bas_g1_includes_gst`` G1 is unknown (no amount) and named in missing; 1A
    and 1B are still drafted."""
    h = harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_DATASET) / "sim"))
    firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
    profile = {"gst_registered": True, "bas_cycle": "quarterly", "xero_organisation": "karri-joinery"}
    assert (
        h.api.put(
            f"/api/clients/{firm.client_id}/profile", headers=firm.partner.auth, json={"profile": profile}
        ).status_code
        == 200
    )
    task = request_draft(h, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    assert task["outcome"] == "unknown" and "profile.bas_g1_includes_gst" in task["result"]["missing"]
    figs = figures(get_return(h, firm.preparer, task["result"]["data"]["return_id"]))
    assert (figs["G1"]["status"], figs["G1"]["amount"]) == ("unknown", None)
    assert (figs["1A"]["amount"], figs["1B"]["amount"]) == ("1800.00", "532.00")


def test_gst_coding_override_flags_1b(with_sim: Harness) -> None:
    """Golden: au-bas-2026q1 (the 404 Bank Fees line, account default INPUTTAXED, coded INPUT with
    2.00 GST; the M2 gst_coding_mismatch). Source: Xero BankTransactions (``TaxType`` overrides the
    account default) and CLAUDE.md "Model guardrails" (never a silent number). 1B counts the line
    as coded, is flagged red with that line in the flag's lineage, and approval must acknowledge
    it."""
    firm, return_id = australia_draft(with_sim)
    ret = get_return(with_sim, firm.preparer, return_id)
    flags = figures(ret)["1B"]["flags"]
    assert [f["code"] for f in flags] == ["gst_coding_mismatch"]
    assert flags[0]["lineage"] == [
        {"connector": "xero", "locator": "BankTransactions/b7000000-0000-4000-8000-000000000004/LineItems/0"}
    ]
    run = dry_run(with_sim, firm.preparer, return_id, ret["version"])
    request_review(with_sim, firm.preparer, return_id, ret["version"], run["dry_run_id"])
    assert approve(with_sim, firm.manager, return_id, ret["version"], []).status_code == 409
    approval = ok(approve(with_sim, firm.manager, return_id, ret["version"], ["1B"]), 201, "approve with ack")
    assert approval["acknowledged_flags"] == ["1B"]


def test_unreachable_xero_is_unknown(harness: Harness) -> None:
    """Golden: au-bas-2026q1. Source: CLAUDE.md non-negotiables 5 and 7. With no simulator
    listening, nothing is drafted from guesses: outcome unknown, ``connector.xero`` missing, no
    figure has an amount."""
    firm = seed_firm(harness, AU_DATASET, PEOPLE_AU)
    task = request_draft(harness, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    assert task["outcome"] == "unknown" and "connector.xero" in task["result"]["missing"]
    return_id = task["result"].get("data", {}).get("return_id")
    if return_id:
        assert all(
            f["amount"] is None for f in figures(get_return(harness, firm.preparer, return_id)).values()
        )


def test_unmapped_tax_type_makes_the_labels_unknown(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-bas-2026q1 plus one export sale coded with the Xero system tax type EXEMPTEXPORT
    (listed on https://developer.xero.com/documentation/api/accounting/types, not mapped in this
    pass; packs/au/gst/bas_labels notes). Source: CLAUDE.md non-negotiable 5. The draft does not
    drop or guess the line: G1, 1A and 1B are unknown and missing names
    ``mapping.xero:RECEIVE/EXEMPTEXPORT``."""
    sim = tmp_path / "sim"
    shutil.copytree(golden(AU_DATASET) / "sim", sim)
    data: dict[str, Any] = load_json(sim / "xero.json")
    extra = json.loads(json.dumps(data["karri-joinery"]["BankTransactions"][10]))  # the GST-free sale
    extra["BankTransactionID"] = "b7000000-0000-4000-8000-000000000016"
    extra["Date"] = "2026-09-29"
    extra["LineItems"][0]["TaxType"] = "EXEMPTEXPORT"
    data["karri-joinery"]["BankTransactions"].append(extra)
    (sim / "xero.json").write_text(json.dumps(data), encoding="utf-8")
    h = harness_factory(LODGR_SIM_URL=start_simulator(sim))
    firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
    task = request_draft(h, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    assert task["outcome"] == "unknown" and "mapping.xero:RECEIVE/EXEMPTEXPORT" in task["result"]["missing"]
    figs = figures(get_return(h, firm.preparer, task["result"]["data"]["return_id"]))
    assert {k: (f["status"], f["amount"]) for k, f in figs.items()} == {
        "G1": ("unknown", None),
        "1A": ("unknown", None),
        "1B": ("unknown", None),
    }


def test_preparer_to_manager_to_golden_json_export(with_sim: Harness) -> None:
    """Golden: au-bas-2026q1 (expected/bas_export.json). Source: CLAUDE.md "Human-in-the-loop"
    and "Sign-off gates" (TPB-registered manager approves the exact version). The export equals the
    golden file, says it was not submitted, and is the dry run's preview byte for byte."""
    firm, return_id = australia_draft(with_sim)
    version = get_return(with_sim, firm.preparer, return_id)["version"]
    run = dry_run(with_sim, firm.preparer, return_id, version)
    request_review(with_sim, firm.preparer, return_id, version, run["dry_run_id"])
    approval = ok(approve(with_sim, firm.manager, return_id, version, ["1B"]), 201, "manager approves")
    assert (approval["approved_by"]["membership_body"], approval["approved_by"]["membership_number"]) == (
        "TPB",
        "99000002",
    )
    record = ok(export(with_sim, firm.manager, return_id, version, run["dry_run_id"]), 201, "export")
    file = export_content(with_sim, firm.manager, return_id, record["export_id"])
    assert sha256_hex(file.content) == record["sha256"] == run["export_sha256"]
    body = json.loads(file.content)
    projected = {
        **{k: v for k, v in body.items() if k not in {"notice", "not_prepared"}},
        "return_id": "<return_id>",
        "version": "<version>",
        "figures": [{k: v for k, v in f.items() if k != "label"} for f in body["figures"]],
    }
    assert projected == EXPECTED_EXPORT
    assert body["submitted_to_portal"] is False
