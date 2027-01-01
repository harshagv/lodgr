"""Intake (M2): a client uploads documents; Intake stores them encrypted and classifies the
machine-readable ones from their structure, with no model.

Golden: in-reco-2026q2 (documents/, expected/classification.json). Sources: CLAUDE.md "Agents"
(Intake collects documents from the client upload portal and classifies them), non-negotiable 5
(unknown means unknown) and "Data protection" (encrypt documents at rest); format references in
tests/golden/in-reco-2026q2/README.md (Tally: https://help.tallysolutions.com/sample-xml/; GSTR-2B:
https://tutorial.gst.gov.in/userguide/returns/Manual_gstr2b.htm).

Interfaces (full text: tests/m2_support.py, items 1-4):

- ``POST /api/clients/{client_id}/documents`` (multipart part ``file``, optional ``source``) ->
  201 ``{document_id, client_id, filename, content_type, size, sha256, task_id}`` and one queued
  ``document.received`` task; 404 for another firm's or an unknown client.
- ``GET /api/clients/{client_id}/documents`` (list), ``.../{document_id}`` (metadata incl.
  ``doc_type``), ``.../{document_id}/content`` (original bytes).
- Documents are encrypted at rest under ``LODGR_DOCUMENTS_DIR``.
- Intake result: ``data = {document_id, doc_type, format}``, emits ``document.classified``; an
  unreadable or unrecognised file is ``doc_type: "unknown"``, outcome ``unknown``, nothing emitted.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden
from tests.m2_support import ID, document_bytes, expected, seed_reco_firm, upload, upload_ok
from tests.m3_support import database_bytes

DATASET = "in-reco-2026q2"
CLASSIFICATION = expected(DATASET, "classification.json")["documents"]


def _intake_result(h: Harness, tenant_id: str, upload_body: dict[str, Any]) -> dict[str, Any]:
    task = h.task(tenant_id, str(upload_body["task_id"]))
    assert task["task_type"] == "document.received", task
    assert task["status"] == "done", f"Intake did not finish: {task['status']} {task['error']}"
    return task


def classify(
    h: Harness, tenant_id: str, client_id: str, name: str, content: bytes, **kw: Any
) -> dict[str, Any]:
    body = upload_ok(h, tenant_id, client_id, name, content, **kw)
    h.drain()
    task = _intake_result(h, tenant_id, body)
    return {"upload": body, "task": task}


def test_upload_returns_document_id_sha256_and_queues_document_received(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (bank_2026-07.csv). Source: CLAUDE.md Intake (client upload portal)
    and app/task_types.py (document.received payload carries the document's sha256)."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    content = document_bytes(DATASET, "bank_2026-07.csv")
    body = upload_ok(harness, tenant_id, client_id, "bank_2026-07.csv", content)
    assert ID.match(str(body.get("document_id", ""))), body
    assert body.get("client_id") == client_id
    assert body.get("filename") == "bank_2026-07.csv"
    assert body.get("content_type") == "text/csv"
    assert body.get("size") == len(content)
    assert body.get("sha256") == hashlib.sha256(content).hexdigest()
    task = harness.task(tenant_id, str(body.get("task_id")))
    assert (task["task_type"], task["agent"], task["status"]) == ("document.received", "intake", "queued")


def test_uploaded_document_is_listed_and_returned_byte_for_byte(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (tally_daybook_2026q2.xml). Source: CLAUDE.md non-negotiable 4
    (every figure traces back to a source document: the reviewer must be able to open it)."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    content = document_bytes(DATASET, "tally_daybook_2026q2.xml")
    body = upload_ok(harness, tenant_id, client_id, "tally_daybook_2026q2.xml", content)
    doc_id = body["document_id"]
    base = f"/api/clients/{client_id}/documents"
    listed = harness.api.get(base, headers=harness.headers(tenant_id))
    assert listed.status_code == 200, listed.text[:300]
    assert [d.get("document_id") for d in listed.json()] == [doc_id]
    meta = harness.api.get(f"{base}/{doc_id}", headers=harness.headers(tenant_id))
    assert meta.status_code == 200, meta.text[:300]
    assert meta.json().get("sha256") == hashlib.sha256(content).hexdigest()
    raw = harness.api.get(f"{base}/{doc_id}/content", headers=harness.headers(tenant_id))
    assert raw.status_code == 200, raw.text[:300]
    assert raw.content == content


def test_documents_are_encrypted_at_rest(harness: Harness, tmp_path: Path) -> None:
    """Source: CLAUDE.md "Data protection" (encrypt documents at rest). Interface: the document store
    is the directory in the ``LODGR_DOCUMENTS_DIR`` setting (acceptance_support points it at
    tmp_path/documents). After an upload, and before any agent reads the document, the store holds
    something for it, and no file under tmp_path (store, SQLite database, journal) contains the
    plaintext or a file whose bytes hash to the plaintext's SHA-256. On PostgreSQL
    (``LODGR_TEST_DATABASE_URL``) the database is not under tmp_path, so the database's stored
    values (``tests.m3_support.database_bytes``) are checked too."""
    marker = "ZZZ-ENCRYPTION-AT-REST-CANARY-6c1f0b7e9a2d4c58"
    content = (
        "Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
        f"01/07/2026,{marker},REF1,01/07/2026,,1000.00,1000.00\n"
    ).encode()
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    upload_ok(harness, tenant_id, client_id, "statement.csv", content)
    store = tmp_path / "documents"
    stored = [p for p in store.rglob("*") if p.is_file()] if store.is_dir() else []
    assert stored, "the uploaded document must be stored under LODGR_DOCUMENTS_DIR"
    digest = hashlib.sha256(content).hexdigest()
    for path in (p for p in tmp_path.rglob("*") if p.is_file()):
        data = path.read_bytes()
        assert marker.encode() not in data, f"plaintext found in {path.relative_to(tmp_path)}"
        assert hashlib.sha256(data).hexdigest() != digest, f"{path.relative_to(tmp_path)} is the plaintext"
    assert marker.encode() not in database_bytes(harness), "plaintext found in the database"


@pytest.mark.parametrize("name", sorted(CLASSIFICATION))
def test_golden_documents_are_classified_from_structure_without_a_model(
    harness_factory: Callable[..., Harness], name: str
) -> None:
    """Golden: in-reco-2026q2 (expected/classification.json). Source: CLAUDE.md non-negotiable 3
    (models may classify, but machine-readable formats need none) and the format table in
    tests/m2_support.py. The model provider is ``none`` (refuses every call), so classification
    must be deterministic. Intake emits ``document.classified`` with the same doc_type, and the
    document's metadata shows it."""
    h = harness_factory(LODGR_MODEL_PROVIDER="none")
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    out = classify(h, tenant_id, client_id, name, document_bytes(DATASET, name))
    task, doc_id = out["task"], out["upload"]["document_id"]
    want = CLASSIFICATION[name]
    assert task["outcome"] == "ok", task["summary"]
    data = (task["result"] or {}).get("data", {})
    assert {k: data.get(k) for k in ("document_id", "doc_type", "format")} == {"document_id": doc_id, **want}
    assert (task["result"] or {}).get("emits") == [
        {
            "task_type": "document.classified",
            "payload": {"client_id": client_id, "document_id": doc_id, "doc_type": want["doc_type"]},
        }
    ]
    meta = h.api.get(f"/api/clients/{client_id}/documents/{doc_id}", headers=h.headers(tenant_id))
    assert meta.status_code == 200 and meta.json().get("doc_type") == want["doc_type"], meta.text[:300]


@pytest.mark.parametrize(
    ("name", "as_name", "as_type"),
    [
        ("gstr2b_092026.json", "bank_statement_sep.csv", "text/csv"),
        ("bank_2026-09.csv", "GSTR2B_092026.json", "application/json"),
        ("purchase_register_2026-09.csv", "tally_export.xml", "application/xml"),
    ],
)
def test_filename_and_content_type_never_decide_the_doc_type(
    harness: Harness, name: str, as_name: str, as_type: str
) -> None:
    """Golden: in-reco-2026q2. Source: CLAUDE.md non-negotiable 5 (never guess): a client may name
    a file anything; classification follows the bytes."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    out = classify(
        harness, tenant_id, client_id, as_name, document_bytes(DATASET, name), content_type=as_type
    )
    data = (out["task"]["result"] or {}).get("data", {})
    assert data.get("doc_type") == CLASSIFICATION[name]["doc_type"], out["task"]["summary"]


def _truncated_gstr2b() -> bytes:
    return document_bytes(DATASET, "gstr2b_092026.json")[:400]


def _not_tally_xml() -> bytes:
    return b'<?xml version="1.0"?><invoice><number>INV-1</number><total>1180.00</total></invoice>\n'


def _tally_xml_in(encoding: str) -> bytes:
    """The golden export with a first line that names this encoding."""
    export = document_bytes(DATASET, "tally_daybook_2026q2.xml")
    return f'<?xml version="1.0" encoding="{encoding}"?>\n'.encode() + export


UNRECOGNISED: dict[str, tuple[str, bytes]] = {
    "binary": ("scan.csv", bytes(range(256)) * 4),
    "truncated_gstr2b_json": ("gstr2b_092026.json", _truncated_gstr2b()),
    "unknown_csv_header": ("bank.csv", b"Name,Age,City\nAsha,34,Mysuru\n"),
    "xml_not_tally": ("daybook.xml", _not_tally_xml()),
    "json_without_gstr2b_shape": ("gstr2b.json", json.dumps({"data": {"note": "empty"}}).encode()),
    "xml_in_an_encoding_nobody_knows": ("daybook.xml", _tally_xml_in("x-tally")),
    "xml_in_a_name_that_is_no_encoding": ("daybook.xml", _tally_xml_in("hex")),
}


@pytest.mark.parametrize("case", sorted(UNRECOGNISED))
def test_unreadable_or_unrecognised_file_is_unknown_never_guessed(harness: Harness, case: str) -> None:
    """Source: CLAUDE.md non-negotiable 5 ("if a document is missing or unreadable, say so; never
    guess a value"). Intake reports doc_type ``unknown`` (outcome ``unknown``, ``missing`` naming
    the document), emits nothing, and the document's metadata says ``unknown``. So it does with an XML file in an
    encoding that it does not know (golden: in-reco-2026q2, the export with such a first line): the task does not fail."""
    filename, content = UNRECOGNISED[case]
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    out = classify(harness, tenant_id, client_id, filename, content)
    task, doc_id = out["task"], str(out["upload"]["document_id"])
    result = task["result"] or {}
    assert task["outcome"] == "unknown", task["summary"]
    assert result.get("data", {}).get("doc_type") == "unknown"
    assert result.get("data", {}).get("format") is None
    assert result.get("emits") == []
    assert any(doc_id in m for m in result.get("missing", [])), result.get("missing")
    meta = harness.api.get(f"/api/clients/{client_id}/documents/{doc_id}", headers=harness.headers(tenant_id))
    assert meta.status_code == 200 and meta.json().get("doc_type") == "unknown", meta.text[:300]


def test_document_received_for_a_document_never_stored_is_unknown(harness: Harness) -> None:
    """Source: CLAUDE.md non-negotiable 5. A ``document.received`` task queued directly (e.g. by a
    mail collector) for bytes Lodgr never stored is reported unknown, not classified."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    payload = {
        "client_id": client_id,
        "source": "email",
        "filename": "bank_2026-07.csv",
        "content_type": "text/csv",
        "sha256": "c" * 64,
    }
    task = harness.run_task(tenant_id, "document.received", payload)
    assert task["outcome"] == "unknown", task["summary"]
    assert (task["result"] or {}).get("emits") == []


@pytest.mark.parametrize("doc_type", ["gstr2b", "purchase_register"])
def test_queue_accepts_the_new_m2_doc_types(harness: Harness, doc_type: str) -> None:
    """Golden: in-reco-2026q2 (expected/classification.json uses them). Source: app/task_types.py
    (DocType) extended for M2: the GSTR-2B statement and the purchase register are document types
    Reconcile consumes (CLAUDE.md: GSTR-2B vs purchase-register ITC matching)."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    payload = {"client_id": client_id, "document_id": "doc-m2", "doc_type": doc_type}
    r = harness.submit(tenant_id, "document.classified", payload)
    assert r.status_code == 202, r.text[:300]


def test_golden_documents_exist() -> None:
    """Golden: in-reco-2026q2. Harness check: every file the classification table names exists."""
    missing = [n for n in CLASSIFICATION if not (golden(DATASET) / "documents" / n).is_file()]
    assert missing == []


def test_upload_rejects_unknown_firm(harness: Harness) -> None:
    """Source: CLAUDE.md per-client tenancy. No firm identity, no upload."""
    _, client_id = seed_reco_firm(harness, DATASET)
    r = upload(harness, "firm-does-not-exist", client_id, "bank_2026-07.csv", b"x")
    assert r.status_code == 404


# -- ISS-0017: document.received names the stored document ------------------------------------------


def _received(client_id: str, document_id: str, content: bytes) -> dict[str, Any]:
    return {
        "client_id": client_id,
        "document_id": document_id,
        "source": "portal",
        "filename": "bank_2026-07.csv",
        "content_type": "text/csv",
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def test_document_received_carries_the_document_id(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (bank_2026-07.csv uploaded twice). Sources: tests/m2_support.py items
    1 and 4 (ISS-0017) and CLAUDE.md non-negotiable 5 (Intake never guesses which document a task
    is about). Each upload's own task classifies exactly its own document (data.document_id is the
    upload's id), and a ``document.received`` naming the second upload's ``document_id`` is
    accepted (202) and classifies exactly that document, even though an identical document of the
    same client was stored first."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    content = document_bytes(DATASET, "bank_2026-07.csv")
    first = upload_ok(harness, tenant_id, client_id, "bank_2026-07.csv", content)
    second = upload_ok(harness, tenant_id, client_id, "bank_2026-07.csv", content)
    assert first["document_id"] != second["document_id"]
    r = harness.submit(
        tenant_id, "document.received", _received(client_id, str(second["document_id"]), content)
    )
    assert r.status_code == 202, f"document.received with document_id -> {r.status_code}: {r.text[:300]}"
    harness.drain()
    for body in (first, second):
        task = _intake_result(harness, tenant_id, body)
        assert (task["result"] or {}).get("data", {}).get("document_id") == body["document_id"]
    named = harness.task(tenant_id, str(r.json()["id"]))
    assert named["status"] == "done", named["error"]
    assert (named["result"] or {}).get("data", {}).get("document_id") == second["document_id"]
    listed = harness.api.get(f"/api/clients/{client_id}/documents", headers=harness.headers(tenant_id)).json()
    assert [d["doc_type"] for d in listed] == ["bank_statement", "bank_statement"]


@pytest.mark.parametrize("case", ["another_clients_document", "bytes_of_another_document"])
def test_document_received_for_a_document_it_does_not_match_is_unknown(harness: Harness, case: str) -> None:
    """Golden: in-reco-2026q2 (bank_2026-07.csv, bank_2026-08.csv). Sources: tests/m2_support.py
    item 4 (ISS-0017), CLAUDE.md non-negotiable 5 and "Data protection" (per-client tenancy). A
    ``document.received`` whose ``document_id`` is another client's document, or whose
    ``sha256`` is not that document's, classifies nothing: outcome unknown with
    ``document:<document_id>`` in missing; the named document's metadata is unchanged."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    harness.seed_client(tenant_id, "in-reco-other", "ZZZ Other Client", "in", None)
    july = document_bytes(DATASET, "bank_2026-07.csv")
    august = document_bytes(DATASET, "bank_2026-08.csv")
    body = upload_ok(harness, tenant_id, client_id, "bank_2026-07.csv", july)
    harness.drain()
    doc_id = str(body["document_id"])
    payload = (
        _received("in-reco-other", doc_id, july)
        if case == "another_clients_document"
        else _received(client_id, doc_id, august)
    )
    r = harness.submit(tenant_id, "document.received", payload)
    assert r.status_code == 202, f"document.received with document_id -> {r.status_code}: {r.text[:300]}"
    harness.drain()
    task = harness.task(tenant_id, str(r.json()["id"]))
    assert task["outcome"] == "unknown", task["summary"]
    assert f"document:{doc_id}" in (task["result"] or {}).get("missing", [])
    assert (task["result"] or {}).get("emits", []) in ([], None)
    meta = harness.api.get(f"/api/clients/{client_id}/documents/{doc_id}", headers=harness.headers(tenant_id))
    assert meta.json()["doc_type"] == "bank_statement"


# -- ISS-0159: how much a JSON or a CSV file may hold ----------------------------------------------


def _doc_types(h: Harness, files: dict[str, bytes]) -> dict[str, Any]:
    """What Intake says each of these uploads of one client is. Each task ends, and its outcome says the same."""
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    uploads = {name: upload_ok(h, tenant_id, client_id, name, raw) for name, raw in files.items()}
    h.drain()
    tasks = {name: _intake_result(h, tenant_id, body) for name, body in uploads.items()}
    found = {name: (task["result"] or {}).get("data", {}).get("doc_type") for name, task in tasks.items()}
    assert {name: task["outcome"] == "unknown" for name, task in tasks.items()} == {
        name: doc_type == "unknown" for name, doc_type in found.items()
    }
    return found


def _list(*values: tuple[bytes, int]) -> bytes:
    """A JSON list with each of ``values`` as often as it says."""
    return b"[" + b",".join(value + (b"," + value) * (often - 1) for value, often in values) + b"]"


def _names(how_many: int) -> bytes:
    return json.dumps({f"n{n}": 0 for n in range(how_many)}).encode()


def test_a_json_file_with_more_values_than_any_export_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (gstr2b_092026.json; README "How much a JSON file can hold"). Source: tests/m2_support.py item 4, "How much a
    JSON or a CSV file may hold" (ISS-0159); CLAUDE.md "Data protection": an upload is untrusted. Each file is the golden GSTR-2B on one
    line with one more key, which nobody reads, and has no other fault: 1,200,000 lists and objects, half of each; 3,300,000 numbers; 1,100
    different names. What is a little under all three limits at once is the GSTR-2B as before: 880,000 lists and objects, 2,700,000
    commas, and 850 names beside one that stands there 2,000 times."""
    golden_file = json.loads(document_bytes(DATASET, "gstr2b_092026.json"))
    statement = json.dumps(golden_file, separators=(",", ":")).encode()
    many = {
        "lists-and-objects": _list((b"[],{}", 600_000)),
        "numbers": _list((b"0", 3_300_000)),
        "names": _names(1_100),
        "a-little-under": _list(
            (b"[],{}", 439_000), (b'{"n":0}', 2_000), (b'""', 1_819_000), (_names(850), 1)
        ),
    }
    files = {f"{name}.json": statement[:-1] + b',"more":' + more + b"}" for name, more in many.items()}
    want = dict.fromkeys(files, "unknown") | {"a-little-under.json": "gstr2b"}
    assert _doc_types(harness, files) == want


def test_a_csv_line_with_more_fields_than_any_register_has_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (purchase_register_2026-09.csv). Source: tests/m2_support.py item 4, "How much a JSON or a CSV file may hold"
    (ISS-0159). 1,100 fields on a line are no register, whether the line is the first or the last of the file, or runs over 1,100 lines
    of the file because each field has a line break in quotation marks. They never were one; what the limit is for is a worker's memory, which
    no test here measures. What it may not do is refuse a register for the commas inside one cell: there are 1,300 of them between two stray
    quotation marks that are 120 lines apart, and the file is still a purchase register."""
    register = document_bytes(DATASET, "purchase_register_2026-09.csv").splitlines(keepends=True)
    line = register[1]
    typed = line.replace(b"ZZZ Steel Traders", b'"', 1)
    assert typed != line
    files = {
        "one-line.csv": b"," * 1_099,
        "one-line-over-many.csv": b'"\n",' * 1_099 + b'"\n"',
        "a-register-and-a-long-line.csv": b"".join(register) + b"," * 1_099 + b"\n",
        "a-register-with-marks.csv": b"".join([register[0], typed, *[line] * 119, typed]),
    }
    want = dict.fromkeys(files, "unknown") | {"a-register-with-marks.csv": "purchase_register"}
    assert _doc_types(harness, files) == want
