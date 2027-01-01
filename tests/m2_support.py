"""Helpers for the M2 (Intake + Reconcile) acceptance tests, and the interfaces those tests define.

Golden: in-reco-2026q2, au-reco-2026q1 (tests/golden/<id>/README.md has every figure worked out).

Interfaces (defined by Team 1 for M2; Team 3 builds them):

1. Document upload, tenant-scoped like ``PUT /api/clients/{client_id}/profile``:

   ``POST /api/clients/{client_id}/documents`` with header ``X-Lodgr-Tenant`` and a
   ``multipart/form-data`` body: part ``file`` (the document; its filename and content type are kept
   as metadata only) and an optional text part ``source`` (``portal`` by default; ``email`` or
   ``whatsapp`` for documents a mail or WhatsApp collector hands over).
   -> **201** ``{"document_id", "client_id", "filename", "content_type", "size", "sha256",
   "task_id"}``. ``document_id`` matches ``app.task_types.Id`` (``^[A-Za-z0-9_.:-]{1,64}$``);
   ``sha256`` is the lower-case hex SHA-256 of the exact bytes received; ``size`` is their length.
   The upload enqueues exactly one ``document.received`` task (``task_id``) with payload
   ``{client_id, document_id, source, filename, content_type, sha256}`` (ISS-0017: the stored
   document's own id, so Intake never has to guess which of several uploads of the same bytes the
   task is about). Unknown firm or another firm's / unknown client: **404**, nothing stored,
   nothing queued. FastAPI needs ``python-multipart`` (or an equivalent parser) to read the body; a
   new runtime dependency needs the security reviewer's sign-off (requirements.txt header).

2. Reading documents back (same tenancy rule, 404 otherwise):

   - ``GET /api/clients/{client_id}/documents`` -> 200 list, upload order, of
     ``{"document_id", "client_id", "filename", "content_type", "size", "sha256", "doc_type"}``;
     ``doc_type`` is ``null`` until Intake has classified the document.
   - ``GET /api/clients/{client_id}/documents/{document_id}`` -> 200, one such object.
   - ``GET /api/clients/{client_id}/documents/{document_id}/content`` -> 200, the original bytes
     (this is where a reviewer's click-through lineage lands).

   A document also has ``withdrawn``, null unless a partner or manager withdrew it; no agent reads a
   withdrawn document (ISS-0062: tests/scenarios/test_document_withdrawal.py).

3. Encryption at rest: document bytes are stored encrypted under the directory named by the setting
   ``LODGR_DOCUMENTS_DIR`` (tests point it inside their tmp_path; see acceptance_support). Neither
   that directory nor the database may hold the plaintext.

4. Intake (``document.received`` -> AgentResult). The stored document is the one named by
   ``document_id`` (an optional payload field, ISS-0017) for the task's firm and ``client_id``,
   and its stored SHA-256 must equal the payload's ``sha256``; a ``document_id`` that is not a
   stored document of that client, or whose bytes have another SHA-256, is ``unknown`` with
   ``missing: ["document:<document_id>"]`` and nothing is classified. A payload without
   ``document_id`` (only ever submitted by hand; uploads always carry it) keeps the M2 lookup by
   ``client_id`` and ``sha256``. Machine-readable formats are classified from
   their **structure only**, with no model call (the filename and content type never decide):

   | format | doc_type | recognised by |
   |---|---|---|
   | ``bank_csv`` | ``bank_statement`` | CSV whose header row is ``Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance`` (India layout) or ``Date,Description,Debit,Credit,Balance`` (Australia layout) |
   | ``tally_xml`` | ``ledger_export`` | XML ``ENVELOPE`` with at least one ``VOUCHER``, unless its header has a ``STATUS`` other than 1 (Tally's XML format; below) |
   | ``purchase_register_csv`` | ``purchase_register`` | CSV with the columns ``Supplier GSTIN,Supplier Name,Document Type,Document Number,Document Date,Place of Supply,Taxable Value,IGST,CGST,SGST,Cess,Total``, in any order (below) |
   | ``gstr2b_json`` | ``gstr2b`` | JSON object with ``data.rtnprd`` and ``data.docdata`` (GSTR-2B download) |
   | ``xero_bank_transactions_json`` | ``ledger_export`` | JSON object with a top-level ``BankTransactions`` list (Xero Accounting API shape) |

   ``gstr2b`` and ``purchase_register`` are new ``DocType`` values. Result: outcome ``ok``,
   ``data = {"document_id", "doc_type", "format"}`` and ``emits = [document.classified {client_id,
   document_id, doc_type}]``. Anything unreadable or unrecognised (binary, truncated JSON, an
   unknown CSV header, XML that is not a Tally export, an encoding that Lodgr does not know): outcome ``unknown``, ``data.doc_type =
   "unknown"``, ``data.format = null``, ``missing`` names the document id, nothing emitted, and
   the document's metadata shows ``doc_type: "unknown"``. A ``document.received`` whose document is
   not stored is also ``unknown`` (never guessed). Text inside a document never changes any of this.

   **A register with its columns in another order** (the user's decision of 2026-12-31: "Read the register anyway if all its
   columns are there, in any order"; cases: tests/scenarios/in/test_register_columns_in.py). The rest is Team 1's ruling. The
   user was shown it in short on 2027-01-01 with its cost, that a file with an extra column is not read, was
   asked "Accept all nine rules as I recommend them?", and answered: "Yes, accept all".
   It holds for the two registers, ``purchase_register_csv`` and ``sales_register_csv`` (tests/m3_support.py item 5), and for
   no other format: a bank statement, Tally, GSTR-2B or Xero file is recognised as before.

   - A file is the register when its header has **exactly the columns of the layout, each once**. It is then read as if they
     stood in the layout's order: every value, every figure and every cited ``line:<n>`` is what it is for the ordinary file.
     ``format`` is the same too.
   - Of a column's name, spaces around it and upper and lower case do not matter, nor does a byte order mark before the first
     one. No two names of a layout are alike without them. Anything else is another name ("Taxable Amount", "GST No").
   - **One column more, one missing, or one twice: not recognised.** So is a file with the columns of both registers. An
     extra column can change what the lines mean: "Cancelled", "Reverse Charge" or "Amount in USD" would be passed over in
     silence, and the figure would look right. It costs that a firm whose export has a remarks column, or an empty one at
     the end, has to take it out first. It is told so: a file that is not recognised is a red flag on the client's
     returns (tests/scenarios/test_documents_not_read.py).
   - As before, a file in which a line has more or fewer cells than the header is not recognised.

   **A file that is nearly a register** (ISS-0141; Team 1, 2027-01-02; case: tests/scenarios/in/test_register_columns_in.py). It stays
   ``unknown``, with the same outcome, ``data`` and ``missing``, but the summary of its Intake task says what keeps it from being read:

   - which columns of the register are not there, by Lodgr's names, and at which places those stand that are none of it, or are there a
     second time (the first column is 1). If the columns are right, the first line that has more or fewer cells than the header, as ``line:<n>``
     counts them. No other number, no name of a column that is there, and **no text from the file**.
   - **Nearly** is: the first line has **at least seven** of the register's columns, and they are more than half of its own. Six are not enough: Taxable
     Value, IGST, CGST, SGST, Cess and Total stand in a price list or a summary by HSN code too.
   - **Which register.** Ten columns are in both. Only Supplier GSTIN and Supplier Name tell purchases, only Customer GSTIN, Customer
     Name and Supply Type tell sales. With none of these, or with some of both, the summary names both registers and what keeps the file from being each: a firm
     that is told of its sales that Supplier GSTIN is missing would make purchases of them, and claim their tax.
   - Any other file that is not recognised keeps the sentence that it has today. The red flag of a return stays as it is too
     (tests/scenarios/test_documents_not_read.py): it names the file, and the file's task says why.

   **What Tally really writes** (Team 1's ruling, 2027-01-01; cases: tests/scenarios/in/test_tally_exports_in.py; golden
   in-reco-2026q2, README section 6). What comes out of Tally itself differs from the examples in Tally's help, and Lodgr could not
   read it. The rules below change no figure: a file that was read is read as before.

   - **Characters that XML does not have.** Tally writes the reference ``&#4;`` before the words that it reserves. The top of all its
     groups is ``&#4; Primary``, and a GST field that nobody filled in says ``&#4; Not Applicable``. XML 1.0 has no such character, not
     even as a reference (https://www.w3.org/TR/xml/#charsets, https://www.w3.org/TR/xml/#sec-references), so a parser refuses the whole
     file. Before a file is read as XML, **one U+FFFD is put in the place of each** character that XML 1.0 does not have. That holds for
     every reference to one, decimal or hexadecimal, with leading zeros and of any length (also for a number past the last character), and
     for every one that stands in the file as itself. The encoding makes no difference: a file that is read without such
     characters is read with them.
   - **They are replaced, not taken out.** ``&#4; Primary`` and ``Primary`` are two names in Tally: the first is Tally's own, the second one
     that the firm made up. They stay two wherever Lodgr compares names: the bank's ledger (``profile.tally_bank_ledger``), and the party
     and narration of two equal payments. Without the character, or with a space for it, another ledger could pass for the bank's. The same
     character written in two ways is the same, and every other reference (``&amp;``, ``&#8377;``, ``&#10;``) is read as before, so
     the firm's own names are what they were.
   - **Nothing else is repaired.** As before, all of these are ``unknown``: a file that is cut off, a tag that is not closed, a bare ``&``, a
     DTD or an entity, bytes that its encoding does not have, such a character inside a tag, and a reference that would only come into
     being if something were taken out (``&#&#4;65;``). The stored bytes, their ``size`` and their ``sha256`` are those of the upload.
   - **How much a file may hold** (ISS-0148). At most **1,000,000 elements and attributes together**, and elements at most **100 deep** in each
     other, the ``ENVELOPE`` being the first. With more it is ``unknown`` like any other file that cannot be read; as the answer of the
     connector, ``connector.tally`` is missing. Without a limit one upload takes about 1 GB of a worker's memory. No export comes near: 25 MB,
     the most that an upload may have, hold about 600,000, 8 deep (README section 6). Whoever lets larger files in raises the number too.
     Reading has to stop at the limit, as a count of the finished tree comes too late. So a file with one tag, comment or instruction of
     more than 1 MB may be refused as well: a parser hands such a thing over only when it has all of it.
   - **Which envelope is an export.** One with at least one ``VOUCHER``, whatever its header says. The file that a person exports has
     ``TALLYREQUEST`` there; the answer that Tally gives to a program has ``VERSION`` and ``STATUS`` and no ``TALLYREQUEST``
     (https://help.tallysolutions.com/xml-integration/). If ``HEADER/STATUS`` is there, it has to be 1. Anything else (0; Tally's help also
     names -1) is Tally's word that the request failed, and then it is no export even with vouchers in it, as they may be only a
     part. Without a voucher, a request, a list of masters and an answer about a time without entries look alike: ``unknown``.
   - **An encoding that Lodgr does not know** makes a file unreadable like any other fault: ``unknown``, with the document named. The task
     does not fail.
   - An export that an older Lodgr stored as ``unknown`` stays so until it is uploaded again (tests/scenarios/test_documents_not_read.py
     item 7).

   NOT COVERED: two names that differ only in which of these characters they have; half of a character that stands as itself in a file
   in UTF-16.

   **How much a JSON or a CSV file may hold** (ISS-0159; Team 1, 2027-01-02; cases: tests/scenarios/in/test_intake_in.py; the counts: golden
   in-reco-2026q2, README "How much a JSON file can hold"). With more it is ``unknown`` like any other file that cannot be read. Without a
   limit one upload takes 1.3 to 1.6 GB of a worker's memory. Every register, statement and export of 25 MB that Team 1 could make is
   still read; no figure changes.

   - **JSON:** at most **1,000,000 lists and objects** together, **3,000,000 commas** and **1,000 different names** of keys. 25 MB, the most that
     an upload may have, hold about 280,000, 1,700,000 and 34 as the golden GSTR-2B, and at most 700,000 and 2,900,000 in the densest that
     Team 1 could make. They are three numbers because each costs by itself: an object with one value in it, a number (Lodgr reads the
     file a second time, and then exactly), and a name that stands there only once. Brackets and commas inside a text may be counted or not.
   - **CSV:** at most **1,000 fields on a line**, where a register has 13. A line is what CSV means by it: with line breaks inside quotation marks
     it runs over many lines of the file. A comma inside a cell makes no field, so a register with stray quotation marks stays a
     register that cannot be read (tests/scenarios/in/test_register_quotes_in.py). Every file is first looked at as a CSV: a GSTR-2B that stands
     on one line is none, and is read as before.
   - As with XML, reading has to stop at the limit, as a count of what was read comes too late, and whoever lets larger files in raises the
     numbers. They hold wherever Lodgr reads such a file, also for a match or a return.

   NOT COVERED: how much all the files that one run reads may hold together (ISS-0161); these limits, and those for XML, are for one file.

5. Reconcile (``document.classified`` is accepted with outcome ``ok``; the reconciliation itself runs
   on ``reconcile.requested {client_id, kind, period_start, period_end}``) using the client's
   classified documents and, where the kind needs one, a connector:

   - ``bank`` (India): bank side = every ``bank_statement`` line dated in the period; book side =
     vouchers dated in the period that touch the ledger named by ``profile.tally_bank_ledger``,
     from the client's uploaded ``ledger_export`` (Tally XML), else from the ``tally`` connector
     when ``profile.tally_company`` is set.
   - ``gstr2b_itc`` (India): ``purchase_register`` rows dated in the period vs the ``gstr2b``
     document(s) whose ``rtnprd`` month lies in the period **and whose ``data.gstin`` is the
     client's own registration** (``clients.registration_id``, compared after trimming and
     upper-casing; ISS-0014). A statement for any other GSTIN, or with no readable
     ``data.gstin``, is never used: it contributes no figure and no lineage, and if no statement
     of the client's own GSTIN covers a month, the month is missing as ``document.gstr2b``. A
     client with no ``registration_id`` on record cannot be matched at all: outcome ``unknown``,
     ``missing`` includes ``client.registration_id`` (never assumed to match).
     ISS-0138, the user's decision of 2027-01-02: for a quarter of a client that files by the quarter the one of the last month is enough
     (tests/scenarios/in/test_quarterly_gstr2b_in.py).
   - ``ledger_vs_feed`` (Australia): ``bank_statement`` lines vs the Xero bank feed and bank
     transactions from the ``xero`` connector for ``profile.xero_organisation``.

   Result ``data``: ``{"kind", "period": "<start>/<end>", "currency": "INR"|"AUD", "matched": [...],
   "matched_count", "mismatches": [...], "totals": {...}}``; outcome ``ok``. Every mismatch has
   ``category``, ``amount``, ``lineage`` and ``suggested_fix`` (non-empty text for the preparer; it
   proposes, never posts). Kind-specific fields and categories are in the scenario modules.

   **Files that were not read** (ISS-0121; rules and cases in tests/scenarios/test_reconciled_without_a_file.py): ``data`` also has
   ``unread_documents``, the client's uploads that Lodgr does not recognise or this run could not read, also when the run is ``unknown``;
   an empty list when there are none. The summary says how many they are and what to do. No figure, category or outcome depends on it.

   **Money:** every amount is a string with exactly two decimals (``^-?\\d+\\.\\d{2}$``), computed
   with Decimal, compared exactly. Signed bank amounts: + money into the account, - money out.

   **Lineage** (non-negotiable 4): every matched pair and every mismatch lists where each figure
   came from: ``{"document_id", "locator"}`` for an uploaded document or ``{"connector",
   "locator"}`` for connector data. Locators: ``line:<n>`` for CSV (1-based physical line, the
   header is line 1); ``voucher:<n>`` for Tally XML (1-based position of the ``VOUCHER`` element in
   the file); an RFC 6901 JSON Pointer for GSTR-2B (``/data/docdata/b2b/0/inv/1``); ``file`` for a
   whole file (only in ``unread_documents`` and in the two red flags of a return that are about files:
   tests/scenarios/test_documents_not_read.py, tests/scenarios/in/test_documents_that_do_not_fit_in.py); for Xero,
   ``StatementLines/<StatementLineID>``, ``BankTransactions/<BankTransactionID>`` or
   ``BankTransactions/<id>/LineItems/<index>``, and what those ids may be: tests/scenarios/test_what_a_connector_sends.py (ISS-0128).
   Every source line in scope appears exactly once.
   (``bank`` and ``ledger_vs_feed``: a bank statement line repeated on a later upload is cited in
   ``data.statement_findings`` instead of a second time in a pair or mismatch; ISS-0056, ISS-0057.
   ``gstr2b_itc``: likewise a purchase register row counted once, in ``data.register_findings``;
   ISS-0063. Its finding ``number_written_differently`` cites again what a pair cites; ISS-0069.)

   **Unknown means unknown:** a required input that is absent makes the outcome ``unknown`` with
   ``missing`` naming it: ``document.<doc_type>`` (e.g. ``document.gstr2b``; for
   ``document.bank_statement`` also when the uploaded statements do not form one continuous record of
   the account, ISS-0056, ISS-0057),
   ``profile.<key>``, ``client.<field>`` for a fact of the client record itself (e.g.
   ``client.registration_id``), ``connector.<name>`` when the connector cannot be reached or, with ``tally``, its answer is
   no export (item 4), or, with ``xero``, it has an id that is none of Xero's (ISS-0128), or
   ``ruling.<topic>`` when the input is present but its treatment awaits a practising CA's or
   CPA's ruling that Lodgr does not make (e.g. ``ruling.gstr2b_reverse_charge``; ISS-0013), or
   ``match.gstr2b_credit_note:<supplier GSTIN>/<number>`` when GSTR-2B has a credit note that the
   books do not have as reported (ISS-0104).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx

from tests.acceptance_support import Harness, golden, load_json, seed_golden_firm

MONEY = re.compile(r"^-?\d+\.\d{2}$")
ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
CONTENT_TYPES = {".csv": "text/csv", ".xml": "application/xml", ".json": "application/json"}
INTAKE_TASK_TYPES = {"document.received", "document.classified", "reconcile.requested"}


def document_bytes(dataset_id: str, name: str) -> bytes:
    return (golden(dataset_id) / "documents" / name).read_bytes()


def upload(
    h: Harness,
    tenant_id: str,
    client_id: str,
    filename: str,
    content: bytes,
    content_type: str | None = None,
    source: str | None = None,
) -> httpx.Response:
    """``POST /api/clients/{client_id}/documents`` (multipart part ``file``; optional ``source``)."""
    ctype = content_type or CONTENT_TYPES.get(Path(filename).suffix, "application/octet-stream")
    data = {"source": source} if source is not None else None
    return h.api.post(
        f"/api/clients/{client_id}/documents",
        headers=h.headers(tenant_id),
        files={"file": (filename, content, ctype)},
        data=data,
    )


def upload_ok(
    h: Harness, tenant_id: str, client_id: str, filename: str, content: bytes, **kw: Any
) -> dict[str, Any]:
    r = upload(h, tenant_id, client_id, filename, content, **kw)
    assert r.status_code == 201, (
        f"POST /api/clients/{client_id}/documents -> {r.status_code}: the M2 upload endpoint is "
        f"needed (interface: tests/m2_support.py). Body: {r.text[:300]}"
    )
    body: dict[str, Any] = r.json()
    return body


def seed_reco_firm(h: Harness, dataset_id: str) -> tuple[str, str]:
    """Seed the dataset's firm and its one client (profile through the API); return both ids."""
    tenant_id, dataset = seed_golden_firm(h, dataset_id)
    return tenant_id, str(dataset["clients"][0]["id"])


def ingest(
    h: Harness,
    tenant_id: str,
    client_id: str,
    dataset_id: str,
    names: list[str],
    overrides: dict[str, bytes] | None = None,
) -> dict[str, str]:
    """Upload golden documents (``overrides`` replaces a file's bytes), run the worker until the
    queue is empty, check Intake finished each one, and return ``{document_id: filename}``."""
    ids: dict[str, str] = {}
    for name in names:
        content = (overrides or {}).get(name, document_bytes(dataset_id, name))
        body = upload_ok(h, tenant_id, client_id, name, content)
        ids[str(body["document_id"])] = name
    h.drain()
    return ids


def reconcile(h: Harness, tenant_id: str, client_id: str, kind: str, start: str, end: str) -> dict[str, Any]:
    payload = {"client_id": client_id, "kind": kind, "period_start": start, "period_end": end}
    return h.run_task(tenant_id, "reconcile.requested", payload)


def result_data(task: dict[str, Any]) -> dict[str, Any]:
    data = (task["result"] or {}).get("data")
    assert isinstance(data, dict), f"no result.data; outcome={task['outcome']!r} summary={task['summary']!r}"
    return data


def require_list(data: dict[str, Any], key: str, task: dict[str, Any]) -> list[dict[str, Any]]:
    value = data.get(key)
    assert isinstance(value, list), (
        f"result.data.{key} must be a list; outcome={task['outcome']!r} summary={task['summary']!r}"
    )
    return value


def lineage_ref(ref: Any, files: dict[str, str]) -> dict[str, Any]:
    """A lineage entry with its document id replaced by the golden file name it was uploaded as."""
    if isinstance(ref, dict) and "document_id" in ref:
        name = files.get(str(ref["document_id"]), f"<not an uploaded document: {ref['document_id']}>")
        return {"file": name, "locator": ref.get("locator")}
    if isinstance(ref, dict) and "connector" in ref:
        return {"connector": ref["connector"], "locator": ref.get("locator")}
    return {"unrecognised lineage entry": ref}


def normalise(entry: dict[str, Any], keys: tuple[str, ...], files: dict[str, str]) -> dict[str, Any]:
    """Project an entry to ``keys``; lineage becomes a sorted list of file/connector references."""
    out = {k: entry.get(k, "<absent>") for k in keys}
    if "lineage" in keys:
        refs = entry.get("lineage")
        refs = refs if isinstance(refs, list) else [refs]
        out["lineage"] = sorted((lineage_ref(r, files) for r in refs), key=canonical)
    return out


def expected_entry(entry: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    out = {k: entry.get(k, "<absent>") for k in keys}
    if "lineage" in keys:
        out["lineage"] = sorted(entry["lineage"], key=canonical)
    return out


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def as_sorted(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(entries, key=canonical)


def money_fields(value: Any, path: str = "data") -> list[tuple[str, Any]]:
    """Every (path, value) under a key naming money: amount, *_amount, totals, taxes."""
    money_keys = {"amount", "taxable_value", "igst", "cgst", "sgst", "cess", "total"}
    found: list[tuple[str, Any]] = []
    if isinstance(value, dict):
        for k, v in value.items():
            sub = f"{path}.{k}"
            if isinstance(v, dict | list):
                found += money_fields(v, sub)
            elif k in money_keys or k.endswith("_amount") or (path.endswith(".totals") and v is not None):
                found.append((sub, v))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found += money_fields(v, f"{path}[{i}]")
    return found


def bad_money(data: dict[str, Any]) -> list[tuple[str, Any]]:
    """Money values that are not exact two-decimal strings (null is allowed: 'no figure')."""
    return [
        (p, v) for p, v in money_fields(data) if v is not None and not (isinstance(v, str) and MONEY.match(v))
    ]


def processed_tasks(h: Harness, tenant_id: str, task_ids: list[str]) -> list[dict[str, Any]]:
    return [h.task(tenant_id, t) for t in task_ids]


def expected(dataset_id: str, name: str) -> dict[str, Any]:
    data: dict[str, Any] = load_json(golden(dataset_id) / "expected" / name)
    return data
