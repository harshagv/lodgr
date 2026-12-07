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


# -- ISS-0039: the not_prepared label list, and lines on accounts missing from the chart -----------

DRAFTED = ("G1", "1A", "1B")
UNCHECKED = "gst_coding_unchecked"


def test_not_prepared_lists_every_label_not_drafted(with_sim: Harness) -> None:
    """Golden: au-bas-2026q1 (expected/bas_draft.json ``not_prepared``; README "Labels of the BAS").
    Sources: ATO, Instructions for completing your BAS ("Leave labels blank if they don't apply to
    you"; the GST, PAYG withholding, PAYG instalment, FBT instalment and summary sections),
    https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas,
    and Step 5: Summary (1A, 1C, 1E, 4, 5A, 6A, 7, 7A, 7C, 8A owed; 1B, 1D, 1F, 5B, 6B, 7D, 8B
    owed to you; 9),
    https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas/step-5-summary.
    Every label a BAS can carry is either drafted (G1, 1A, 1B) or named in ``not_prepared``,
    exactly once, never both: ``not_prepared`` equals the golden list exactly (the list is Team 1's
    transcription awaiting a practising CPA's confirmation; README)."""
    firm, return_id = australia_draft(with_sim)
    content = get_return(with_sim, firm.preparer, return_id)["content"]
    listed = content["not_prepared"]
    assert len(listed) == len(set(listed)), f"a label is listed twice: {listed}"
    assert sorted(listed) == sorted(EXPECTED["not_prepared"]), (
        f"missing from not_prepared: {sorted(set(EXPECTED['not_prepared']) - set(listed))}; "
        f"not a BAS label: {sorted(set(listed) - set(EXPECTED['not_prepared']))}"
    )
    assert tuple(figures(get_return(with_sim, firm.preparer, return_id))) == DRAFTED
    assert set(DRAFTED).isdisjoint(listed)


def test_line_on_an_account_missing_from_the_chart_is_flagged(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-bas-2026q1 README "ISS-0039 variant" (sim/xero.json plus a SPEND of 110.00
    (10.00 GST, INPUT) on account 469 and a RECEIVE of 330.00 (30.00 GST, OUTPUT) on account 205,
    neither in the organisation's chart of accounts). Sources: Xero Accounting API, Accounts
    (each account's default TaxType) and BankTransactions (a line's TaxType may override it),
    https://developer.xero.com/documentation/api/accounting/accounts; CLAUDE.md "Model
    guardrails" (any number not checked is flagged, never silent). A line whose account is not in
    the chart cannot have its GST coding checked against the account default, so every label it
    is counted in carries a red flag ``gst_coding_unchecked`` with exactly that line in the flag's
    lineage (G1 and 1A for the sale, 1B for the purchase), and approval must acknowledge it.
    Whether such a line stays counted (as gst_coding_mismatch lines are) or makes its labels
    unknown awaits a CPA's ruling, so the amounts are not asserted."""
    sim = tmp_path / "sim"
    shutil.copytree(golden(AU_DATASET) / "sim", sim)
    data: dict[str, Any] = load_json(sim / "xero.json")
    org = data["karri-joinery"]
    assert {"469", "205"}.isdisjoint({a["Code"] for a in org["Accounts"]})
    spend = json.loads(json.dumps(org["BankTransactions"][2]))  # the 461 INPUT stationery purchase
    spend["BankTransactionID"] = "b7000000-0000-4000-8000-000000000017"
    spend["Date"] = "2026-09-15"
    spend["LineItems"][0].update(
        {"AccountCode": "469", "UnitAmount": 110, "LineAmount": 110, "TaxAmount": 10, "TaxType": "INPUT"}
    )
    spend.update({"SubTotal": 100, "TotalTax": 10, "Total": 110})
    receive = json.loads(json.dumps(org["BankTransactions"][8]))  # golden #9, a 200 OUTPUT sale
    assert receive["Type"] == "RECEIVE" and receive["LineAmountTypes"] == "Inclusive"
    receive["BankTransactionID"] = "b7000000-0000-4000-8000-000000000018"
    receive["Date"] = "2026-09-16"
    receive["LineItems"] = [
        {
            **receive["LineItems"][0],
            "AccountCode": "205",
            "UnitAmount": 330,
            "LineAmount": 330,
            "TaxAmount": 30,
            "TaxType": "OUTPUT",
        }
    ]
    receive.update({"SubTotal": 300, "TotalTax": 30, "Total": 330})
    org["BankTransactions"] += [spend, receive]
    (sim / "xero.json").write_text(json.dumps(data), encoding="utf-8")
    h = harness_factory(LODGR_SIM_URL=start_simulator(sim))
    firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
    task = request_draft(h, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    ret = get_return(h, firm.preparer, task["result"]["data"]["return_id"])
    line = "BankTransactions/{}/LineItems/0"
    unchecked = {
        field: [f["lineage"] for f in fig.get("flags") or [] if f.get("code") == UNCHECKED]
        for field, fig in figures(ret).items()
    }
    sale = [{"connector": "xero", "locator": line.format(receive["BankTransactionID"])}]
    purchase = [{"connector": "xero", "locator": line.format(spend["BankTransactionID"])}]
    assert unchecked == {"G1": [sale], "1A": [sale], "1B": [purchase]}
    # The existing override flag on 1B (golden #4) is still there beside the new one.
    assert "gst_coding_mismatch" in [f.get("code") for f in figures(ret)["1B"]["flags"]]
