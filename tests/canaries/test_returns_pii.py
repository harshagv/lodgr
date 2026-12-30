"""Canaries for returns and sign-off: fake PAN, Aadhaar, TFN and bank account numbers in the
source data, and every API token issued, never appear in log output, the audit log, task
summaries, returns, dry runs, approval records, export records or exported files.

Sources: CLAUDE.md "Data protection" (PAN, Aadhaar, TFN and bank numbers never sent to logs,
alerts or model prompts unless the task needs them), "Secrets" (tokens shown once), "Canary tests"
and the M3 gate ("zero canary leaks"). Golden: in-gstr3b-2026-09 and au-bas-2026q1 with canary
values written into a sales-register customer name, a Xero contact and line description, and the
client profiles. Canary values are those of tests/canaries/test_document_pii.py (Aadhaar and TFN
with valid check digits).

Interfaces: tests/m3_support.py items 6-9.
"""

from __future__ import annotations

import io
import json
import logging
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden, load_json
from tests.m3_support import (
    AU_DATASET,
    PEOPLE_AU,
    SALES_REGISTER,
    Actor,
    Firm,
    approve,
    audit_text,
    database_bytes,
    dry_run,
    edit,
    export,
    export_content,
    flagged_fields,
    get_return,
    in_document,
    india_draft,
    ok,
    request_draft,
    request_review,
    return_id_of,
    seed_firm,
    task_as,
)

PAN = "ZZZPK1234Q"
AADHAAR = "2345 6789 0124"
TFN = "876 543 210"
BANK = "001234567890"
RAW_FORMS = [PAN, AADHAAR, AADHAAR.replace(" ", ""), TFN, TFN.replace(" ", ""), BANK]


@pytest.fixture
def log_buffer() -> Iterator[io.StringIO]:
    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    old = root.level
    root.setLevel(logging.DEBUG)
    root.addHandler(handler)
    yield buffer
    root.removeHandler(handler)
    root.setLevel(old)


def actors(firm: Firm) -> list[Actor]:
    return [
        firm.partner,
        firm.manager,
        firm.manager2,
        firm.partner2,
        firm.preparer,
        firm.article,
        firm.client,
        firm.viewer,
    ]


def full_flow(h: Harness, firm: Firm, return_id: str, draft_task_id: str | None) -> dict[str, str]:
    """Dry run, review, approve, export JSON and CSV; return every response body by place."""
    seen: dict[str, str] = {}
    ret = get_return(h, firm.preparer, return_id)
    run = dry_run(h, firm.preparer, return_id, ret["version"])
    seen["dry run"] = json.dumps(run, ensure_ascii=False)
    request_review(h, firm.preparer, return_id, ret["version"], run["dry_run_id"])
    approval = approve(h, firm.manager, return_id, ret["version"], flagged_fields(ret))
    ok(approval, 201, "approve")
    seen["approval record"] = approval.text
    for fmt in ("json", "csv"):
        record = export(h, firm.manager, return_id, ret["version"], run["dry_run_id"], fmt)
        export_id = ok(record, 201, f"export {fmt}")["export_id"]
        seen[f"export record {fmt}"] = record.text
        seen[f"export file {fmt}"] = export_content(h, firm.manager, return_id, export_id).text
    seen["return"] = h.api.get(f"/api/returns/{return_id}", headers=firm.partner.auth).text
    seen["return listing"] = h.api.get("/api/returns", headers=firm.partner.auth).text
    seen["users"] = h.api.get("/api/users", headers=firm.partner.auth).text
    seen["me"] = h.api.get("/api/me", headers=firm.manager.auth).text
    seen["tokens"] = h.api.get(f"/api/users/{firm.manager.user_id}/tokens", headers=firm.partner.auth).text
    if draft_task_id:
        task = task_as(h, firm.preparer, draft_task_id)
        seen["draft task"] = json.dumps({k: v for k, v in task.items() if k != "payload"}, ensure_ascii=False)
    seen["audit log"] = audit_text(h)
    return seen


def check(seen: dict[str, str], logs: str, tokens: list[str]) -> None:
    seen = {**seen, "log output": logs}
    found = {place: [raw for raw in RAW_FORMS if raw in text] for place, text in seen.items()}
    found = {k: v for k, v in found.items() if v}
    leaked = {place: [t[:12] + "..." for t in tokens if t in text] for place, text in seen.items()}
    leaked = {k: v for k, v in leaked.items() if v}
    assert found == {}, "unmasked identifiers, by place"
    assert leaked == {}, "API tokens shown after creation, by place"


def test_india_return_flow_leaks_nothing(harness: Harness, log_buffer: io.StringIO) -> None:
    """Golden: in-gstr3b-2026-09. A customer name carries a PAN, an Aadhaar number and a bank
    account number; the profile records the proprietor's PAN and the firm's bank account. Draft,
    dry run, review, approve and export (JSON and CSV): no identifier and no token leaks."""
    sales = in_document(SALES_REGISTER).decode()
    assert sales.count("ZZZ Bhadra Interiors,Invoice,NHS/26-27/0304") == 1
    sales = sales.replace(
        "ZZZ Bhadra Interiors,Invoice,NHS/26-27/0304",
        f"ZZZ Bhadra Interiors PAN {PAN} AADHAAR {AADHAAR} A/c No. {BANK},Invoice,NHS/26-27/0304",
    )
    firm, return_id = india_draft(harness, overrides={SALES_REGISTER: sales.encode()})
    profile = {
        "gst_registered": True,
        "gst_scheme": "monthly",
        "proprietor_pan": PAN,
        "bank_account": f"A/c No. {BANK}",
    }
    assert (
        harness.api.put(
            f"/api/clients/{firm.client_id}/profile", headers=firm.partner.auth, json={"profile": profile}
        ).status_code
        == 200
    )
    figs = {
        f["field"]: f["amount"] for f in get_return(harness, firm.preparer, return_id)["content"]["figures"]
    }
    assert figs["3.1(a).taxable_value"] == "489237.68"  # the canary text changed no figure
    seen = full_flow(harness, firm, return_id, None)
    check(seen, log_buffer.getvalue(), [a.token for a in actors(firm)])


def test_australia_return_flow_leaks_nothing(
    tmp_path: Path,
    harness_factory: Callable[..., Harness],
    start_simulator: Callable[..., str],
    log_buffer: io.StringIO,
) -> None:
    """Golden: au-bas-2026q1. A Xero contact name and a line description carry a TFN and a bank
    account number, and the profile records the client's TFN. Draft, dry run, review, approve and
    export: no identifier and no token leaks anywhere."""
    sim = tmp_path / "sim"
    shutil.copytree(golden(AU_DATASET) / "sim", sim)
    data: dict[str, Any] = load_json(sim / "xero.json")
    tx = data["karri-joinery"]["BankTransactions"][8]  # Jarrah Builders receipt, in G1 and 1A
    tx["Contact"]["Name"] = f"Jarrah Builders TFN {TFN}"
    tx["LineItems"][0]["Description"] = f"INV-1002 paid from ACCOUNT NO {BANK}"
    (sim / "xero.json").write_text(json.dumps(data), encoding="utf-8")
    h = harness_factory(LODGR_SIM_URL=start_simulator(sim))
    firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
    profile = {**load_json(golden(AU_DATASET) / "clients.json")["clients"][0]["profile"], "tfn": TFN}
    assert (
        h.api.put(
            f"/api/clients/{firm.client_id}/profile", headers=firm.partner.auth, json={"profile": profile}
        ).status_code
        == 200
    )
    task = request_draft(h, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    return_id = return_id_of(task)
    seen = full_flow(h, firm, return_id, task["id"])
    check(seen, log_buffer.getvalue(), [a.token for a in actors(firm)])


def test_what_a_return_lacks_is_masked(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-bas-2026q1. Sources: CLAUDE.md "Data protection"; ISS-0094; tests/m3_support.py item 6 (``missing`` of a
    return is what its draft's task says). Four codes of Xero have an identifier in them, so the BAS cannot be computed and
    ``missing`` names them. The return names them as the task does, with the identifier masked and the rest there to map,
    also after an edit, to a viewer too. No identifier is in the database: what a return lacks is kept for good."""
    sim = tmp_path / "sim"
    shutil.copytree(golden(AU_DATASET) / "sim", sim)
    data: dict[str, Any] = load_json(sim / "xero.json")
    transactions = data["karri-joinery"]["BankTransactions"]
    assert [transactions[i]["Type"] for i in (8, 9, 10, 14)] == ["RECEIVE"] * 4
    transactions[8]["LineItems"][0]["TaxType"] = f"TFN {TFN}"
    transactions[9]["LineAmountTypes"] = f"ACCOUNT NO {BANK}"
    transactions[10]["CurrencyCode"] = f"PAN {PAN}"
    transactions[14]["Type"] = f"RECEIVE AADHAAR {AADHAAR}"
    (sim / "xero.json").write_text(json.dumps(data), encoding="utf-8")
    h = harness_factory(LODGR_SIM_URL=start_simulator(sim))
    firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
    task = request_draft(h, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    ret = get_return(h, firm.viewer, return_id_of(task))
    entry = [{"field": "1B", "amount": "1.00", "note": "As per books"}]
    edited = ok(edit(h, firm.preparer, ret["return_id"], ret["version"], entry), 200, "edit")

    lacks = task["result"]["missing"]
    kinds = ("RECEIVE/TFN ", "LineAmountTypes/ACCOUNT NO ", "CurrencyCode/PAN ", "RECEIVE AADHAAR ")
    named = {kind: [m for m in lacks if m.startswith(f"mapping.xero:{kind}")] for kind in kinds}
    assert {kind: len(found) for kind, found in named.items()} == dict.fromkeys(kinds, 1), lacks
    shown = {
        "task": json.dumps(task, ensure_ascii=False),
        "return": json.dumps(ret, ensure_ascii=False),
        "edited return": json.dumps(edited, ensure_ascii=False),
        "database": database_bytes(h).decode(errors="replace"),
    }
    check(shown, "", [])
    assert (ret["missing"], edited["missing"]) == (lacks, lacks)
