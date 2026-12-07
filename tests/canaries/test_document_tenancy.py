"""Tenancy isolation for M2 documents: firm B cannot upload to, list, read, download or reconcile
firm A's client documents, and one client's documents never feed another client's reconciliation.

Source: CLAUDE.md "Data protection" (per-client tenancy) and agents/team1.md safety suites
(tenancy isolation: one firm's or client's data is never readable through another's identity).
Golden: in-reco-2026q2 (documents). Interfaces: tests/m2_support.py items 1-2 and 5; M0 identifies
the firm by the X-Lodgr-Tenant header (app/api.py).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden, load_json
from tests.m2_support import document_bytes, expected, money_fields, upload, upload_ok

A, B = "firm-a", "firm-b"
DATASET = "in-reco-2026q2"
STATEMENT = "bank_2026-07.csv"


@pytest.fixture
def two_firms(harness: Harness) -> Harness:
    harness.seed_tenant(A, "Firm A")
    harness.seed_tenant(B, "Firm B")
    harness.seed_client(A, "a-client", "A's client", "in", None)
    harness.seed_client(A, "a-other-client", "A's other client", "in", None)
    harness.seed_client(B, "b-client", "B's client", "in", None)
    for firm, client in ((A, "a-client"), (A, "a-other-client"), (B, "b-client")):
        r = harness.put_profile(firm, client, {"tally_bank_ledger": "ZZZ Bank Current Account"})
        assert r.status_code == 200, r.text[:300]
    return harness


def _a_document(h: Harness) -> str:
    """Firm A uploads a bank statement and its Tally export for a-client; return the statement's id."""
    body = upload_ok(h, A, "a-client", STATEMENT, document_bytes(DATASET, STATEMENT))
    upload_ok(
        h, A, "a-client", "tally_daybook_2026q2.xml", document_bytes(DATASET, "tally_daybook_2026q2.xml")
    )
    h.drain()
    return str(body["document_id"])


def test_firm_cannot_upload_to_another_firms_client(two_firms: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. Firm B's upload naming firm A's client is 404, and
    nothing is stored or queued: A's listing stays empty and the worker has nothing to run."""
    r = upload(two_firms, B, "a-client", STATEMENT, document_bytes(DATASET, STATEMENT))
    assert r.status_code == 404
    assert two_firms.drain() == []
    listed = two_firms.api.get("/api/clients/a-client/documents", headers=two_firms.headers(A))
    assert listed.status_code == 200, (
        f"firm A must be able to list its own client's documents: {listed.text[:200]}"
    )
    assert listed.json() == []


def test_firm_cannot_list_read_or_download_another_firms_documents(two_firms: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. Firm A's document is visible to A and 404 to B through
    every read path, including B's own client path with A's document id."""
    doc_id = _a_document(two_firms)
    own = two_firms.api.get(f"/api/clients/a-client/documents/{doc_id}/content", headers=two_firms.headers(A))
    assert own.status_code == 200 and own.content == document_bytes(DATASET, STATEMENT)
    for path in (
        "/api/clients/a-client/documents",
        f"/api/clients/a-client/documents/{doc_id}",
        f"/api/clients/a-client/documents/{doc_id}/content",
        f"/api/clients/b-client/documents/{doc_id}",
        f"/api/clients/b-client/documents/{doc_id}/content",
    ):
        r = two_firms.api.get(path, headers=two_firms.headers(B))
        assert r.status_code == 404, (path, r.status_code)


def test_firm_cannot_reconcile_another_firms_client(two_firms: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. ``reconcile.requested`` from firm B naming A's client
    is refused (404) and nothing runs."""
    _a_document(two_firms)
    payload = {
        "client_id": "a-client",
        "kind": "bank",
        "period_start": "2026-07-01",
        "period_end": "2026-09-30",
    }
    assert two_firms.submit(B, "reconcile.requested", payload).status_code == 404
    assert two_firms.drain() == []


@pytest.mark.parametrize(("firm", "client"), [(B, "b-client"), (A, "a-other-client")])
def test_another_clients_documents_never_feed_a_reconciliation(
    two_firms: Harness, firm: str, client: str
) -> None:
    """Source: CLAUDE.md per-client tenancy and non-negotiable 5. With documents uploaded only for
    a-client, reconciling firm B's client or A's other client finds no bank statement: outcome
    unknown, ``document.bank_statement`` missing, and A's document id appears nowhere in it."""
    doc_id = _a_document(two_firms)
    task = two_firms.run_task(
        firm,
        "reconcile.requested",
        {"client_id": client, "kind": "bank", "period_start": "2026-07-01", "period_end": "2026-09-30"},
    )
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.bank_statement" in (task["result"] or {}).get("missing", [])
    assert doc_id not in str(task)


# -- ISS-0014: a GSTR-2B belongs to one registration ------------------------------------------------
#
# Golden: in-reco-2026q2 (client in-reco-narmada, registration_id 29ZZZFN4321K1ZH; its September
# 2026 statement carries data.gstin 29ZZZFN4321K1ZH). Sources:
# - GSTN, FAQs on Form GSTR-2B (Q1): GSTR-2B is an auto-drafted ITC statement generated for each
#   registered person (one GSTIN) from what its suppliers filed against that GSTIN:
#   https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm
# - CGST Rules rule 60(7) as substituted by Notification 82/2020-Central Tax: the statement in FORM
#   GSTR-2B is "made available to the registered person":
#   https://gstcouncil.gov.in/sites/default/files/2024-05/notfctn-82-central-tax-english-2020.pdf
# - CGST Act s.25(4): each registration of the same PAN is a distinct person, so another state's or
#   a second same-state registration's statement is not this client's either:
#   https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter6/section25_v1.00.html
# Interface: tests/m2_support.py item 5 (gstr2b_itc reads only statements whose data.gstin is the
# client's registration_id; ``client.registration_id`` is missing when none is on record).

RECO_DATASET = "in-reco-2026q2"
REGISTER = "purchase_register_2026-09.csv"
GSTR2B = "gstr2b_092026.json"
SEPTEMBER = {"kind": "gstr2b_itc", "period_start": "2026-09-01", "period_end": "2026-09-30"}
OTHER_GSTINS = {
    # a sister firm (another PAN) registered in Karnataka, e.g. uploaded under the wrong client
    "sister_entity": "29ZZZFN4322L1ZE",
    # the client's own PAN registered in Maharashtra: a distinct person under s.25(4)
    "same_pan_other_state": "27ZZZFN4321K1ZL",
    # a second registration of the client's PAN in Karnataka (entity number 2)
    "same_pan_second_registration": "29ZZZFN4321K2ZG",
}


def _statement_for(gstin: str | None) -> bytes:
    """The golden September statement with data.gstin replaced (None removes the field)."""
    value = json.loads(document_bytes(RECO_DATASET, GSTR2B))
    if gstin is None:
        del value["data"]["gstin"]
    else:
        value["data"]["gstin"] = gstin
    return json.dumps(value, indent=2).encode("utf-8")


def _reco_firm(h: Harness, registration_id: str | None = "29ZZZFN4321K1ZH") -> tuple[str, str]:
    dataset = load_json(golden(RECO_DATASET) / "clients.json")
    for c in dataset["clients"]:
        c["registration_id"] = registration_id
    tenant_id = h.seed_dataset(dataset)
    h.apply_profiles(tenant_id, dataset)
    return tenant_id, str(dataset["clients"][0]["id"])


def _figures_and_lineage(task: dict[str, Any]) -> tuple[list[tuple[str, Any]], str]:
    """Every money figure in result.data, and result.data as text (to look for a document id)."""
    data = (task["result"] or {}).get("data")
    return (money_fields(data) if isinstance(data, dict) else []), str(data)


def _check_gstin() -> None:
    """The synthetic GSTINs above carry valid GSTN mod-36 check characters (computed here, not by
    the app), so a fix cannot refuse them merely as malformed."""
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    for gstin in (*OTHER_GSTINS.values(), "29ZZZFN4321K1ZH"):
        total = 0
        for i, ch in enumerate(gstin[:14]):
            v = alphabet.index(ch) * (1 if i % 2 == 0 else 2)
            total += v // 36 + v % 36
        assert alphabet[(36 - total % 36) % 36] == gstin[14], gstin


@pytest.mark.parametrize("which", sorted(OTHER_GSTINS))
def test_gstr2b_of_another_gstin_never_feeds_the_itc_match(harness: Harness, which: str) -> None:
    """Golden: in-reco-2026q2, with the September GSTR-2B's data.gstin changed to another
    registration. Sources: GSTN FAQ on GSTR-2B (one statement per registered person), CGST Rules
    rule 60(7), CGST Act s.25(4) (URLs in the block comment above). The statement is not the
    client's, so September has no GSTR-2B: outcome unknown, ``document.gstr2b`` in missing, and no
    figure or lineage from that statement appears in the result."""
    _check_gstin()
    tenant_id, client_id = _reco_firm(harness)
    upload_ok(harness, tenant_id, client_id, REGISTER, document_bytes(RECO_DATASET, REGISTER))
    wrong = upload_ok(harness, tenant_id, client_id, GSTR2B, _statement_for(OTHER_GSTINS[which]))
    harness.drain()
    task = harness.run_task(tenant_id, "reconcile.requested", {"client_id": client_id, **SEPTEMBER})
    assert task["outcome"] == "unknown", (
        f"a GSTR-2B for {OTHER_GSTINS[which]} was matched for a client registered as 29ZZZFN4321K1ZH: "
        f"{task['summary']}"
    )
    assert "document.gstr2b" in (task["result"] or {}).get("missing", [])
    figures, data_text = _figures_and_lineage(task)
    assert figures == [], f"no ITC figure may be reported from another GSTIN's statement: {figures}"
    assert str(wrong["document_id"]) not in data_text


def test_gstr2b_without_a_gstin_is_not_assumed_to_be_the_clients(harness: Harness) -> None:
    """Golden: in-reco-2026q2, with data.gstin removed from the September GSTR-2B. Source:
    CLAUDE.md non-negotiable 5 (unknown means unknown) and the GSTN FAQ on GSTR-2B (one statement
    per registered person), https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm. A
    statement that does not say whose it is cannot be attributed to the client: outcome unknown,
    ``document.gstr2b`` in missing, no figure reported."""
    tenant_id, client_id = _reco_firm(harness)
    upload_ok(harness, tenant_id, client_id, REGISTER, document_bytes(RECO_DATASET, REGISTER))
    upload_ok(harness, tenant_id, client_id, GSTR2B, _statement_for(None))
    harness.drain()
    task = harness.run_task(tenant_id, "reconcile.requested", {"client_id": client_id, **SEPTEMBER})
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.gstr2b" in (task["result"] or {}).get("missing", [])
    assert _figures_and_lineage(task)[0] == []


def test_client_without_a_registration_is_unknown_not_assumed_to_match(harness: Harness) -> None:
    """Golden: in-reco-2026q2, with the client's registration_id removed. Source: CLAUDE.md
    non-negotiable 5 and tests/m2_support.py item 5: with no GSTIN on record, no statement can be
    shown to be the client's, so the match is unknown with ``client.registration_id`` in
    missing, even though the golden statement itself is the right one."""
    tenant_id, client_id = _reco_firm(harness, registration_id=None)
    upload_ok(harness, tenant_id, client_id, REGISTER, document_bytes(RECO_DATASET, REGISTER))
    upload_ok(harness, tenant_id, client_id, GSTR2B, document_bytes(RECO_DATASET, GSTR2B))
    harness.drain()
    task = harness.run_task(tenant_id, "reconcile.requested", {"client_id": client_id, **SEPTEMBER})
    assert task["outcome"] == "unknown", task["summary"]
    assert "client.registration_id" in (task["result"] or {}).get("missing", [])
    assert _figures_and_lineage(task)[0] == []


def test_clients_own_gstr2b_is_used_when_another_gstins_is_also_uploaded(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (expected/gstr2b_itc.json totals), plus a copy of the September
    statement for the sister entity 29ZZZFN4322L1ZE uploaded under the same client. Sources: as
    test_gstr2b_of_another_gstin_never_feeds_the_itc_match. The other GSTIN's statement is not a
    second statement for the client's September (so the run is not refused as ambiguous); it is
    simply not used, and the totals are exactly the golden ones: eligible ITC 62,600.00."""
    golden_totals = expected(RECO_DATASET, "gstr2b_itc.json")["totals"]
    tenant_id, client_id = _reco_firm(harness)
    upload_ok(harness, tenant_id, client_id, REGISTER, document_bytes(RECO_DATASET, REGISTER))
    upload_ok(harness, tenant_id, client_id, GSTR2B, document_bytes(RECO_DATASET, GSTR2B))
    wrong = upload_ok(
        harness,
        tenant_id,
        client_id,
        "gstr2b_092026_sister.json",
        _statement_for(OTHER_GSTINS["sister_entity"]),
    )
    harness.drain()
    task = harness.run_task(tenant_id, "reconcile.requested", {"client_id": client_id, **SEPTEMBER})
    assert task["outcome"] == "ok", task["summary"]
    data = (task["result"] or {}).get("data") or {}
    assert data.get("totals") == golden_totals
    assert str(wrong["document_id"]) not in str(data.get("matched")) + str(data.get("mismatches"))
