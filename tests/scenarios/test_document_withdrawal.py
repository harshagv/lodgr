"""Withdrawing a wrongly uploaded or replaced document (ISS-0062).

Decided by the user on 2026-12-23 (issues/open/ISS-0062.yaml, USER DECISION): a partner or manager may
withdraw a document, giving a reason; the audit log records who, when and why; later runs do not read
it; its bytes are kept and nothing is deleted; past results that used it are flagged. The second decision of
that day: a return that used it is not reviewed, approved or exported until it is redrafted (item 6); no
undo; no second person confirms a withdrawal. The third: nor is it exported again; and figures the document
had only made unknown may be entered by hand instead (item 6). The rest follows from CLAUDE.md: "Sign-off
gates" (an approval names the exact version approved), "Audit trail" (append-only), "Data protection"
(per-client tenancy, identifiers masked) and non-negotiables 4 and 5.
Golden: in-reco-2026q2, in-gstr3b-2026-09, au-reco-2026q1, au-bas-2026q1. Security cases:
tests/canaries/test_document_withdrawal_safety.py.

Interface (Team 1, 2026-12-23)
==============================

1. **Withdraw.** ``POST /api/clients/{client_id}/documents/{document_id}/withdraw`` ``{"reason"}`` ->
   **200**, the document (item 2). Refused requests change nothing, audit nothing and queue nothing:

   | status | when |
   |---|---|
   | 401 | no valid bearer token, as on the M3 endpoints: a withdrawal needs a named person, so the ``X-Lodgr-Tenant`` header alone never does (tests/m3_support.py item 2) |
   | 403 | the caller is not a partner or manager now (their role is read again when the withdrawal is written, as for an approval); a client user gets it whatever ids they name |
   | 404 | no such document of that client in the caller's firm; another firm's or another client's document answers exactly as an unknown id |
   | 409 | already withdrawn; the first withdrawal, with its reason, stands |
   | 422 | ``reason`` absent, not a string, blank, or over 400 characters after trimming, or any other key (as for reopening a return) |

   Any stored document can be withdrawn: classified, ``unknown``, not classified yet, or no longer
   readable. It is never read to do so. The request answers once it is committed, and queues no task.
   Two at once: one 200, one 409.

2. **The document.** ``GET .../documents``, ``GET .../documents/{id}`` and the withdrawal's answer have one
   more key, ``withdrawn``: null, or ``{"withdrawn_at" (ISO 8601 UTC), "withdrawn_by" (user id),
   "reason"}``. The document stays in the list, and ``GET .../content`` still gives the same bytes to
   whoever could read them before: lineage must keep opening. A **client user** sees ``withdrawn_at``
   only; ``withdrawn_by`` and ``reason`` are null, because the reason is the firm's own note and may
   name another client. ``reason`` is trimmed and masked (PAN, Aadhaar, TFN, bank numbers, tokens)
   before it is stored anywhere.

3. **Audit.** One event ``document.withdrawn``: ``actor`` the user id, ``subject`` the document id, ``data``
   with at least ``client_id`` and ``reason`` (masked). The reason is in the log because the user decided
   so; a reopen reason still is not. Earlier events are untouched and the chain verifies.

4. **Later runs.** To every agent and every return builder a withdrawn document is **as if it had never
   been uploaded**: a result is what it would be without it, down to ``missing``. That holds for a task
   queued before the withdrawal and run after it, and for Intake (``unknown``, ``document:<id>``, no
   ``doc_type`` recorded, nothing emitted). A run already under way may finish with the document; its
   result is then flagged like any past one.
   Withdrawal is of one upload, not of its content: the same bytes uploaded again, before or after,
   are another document and are read. That is also the way back from a mistaken withdrawal.

5. **Past results are flagged, never changed.** Every task (``GET /api/tasks/{id}``), return (``GET
   /api/returns/{id}`` and each entry of ``GET /api/returns``) and export record (``exports[]``) has
   ``withdrawn_documents``: ``[{"document_id", "withdrawn_at"}]`` in upload order, ``[]`` when there is
   none. No reason: it is on the document. They are the withdrawn documents the result **used**:
   those it names in its lineage, findings, ``data.document_id`` or ``missing``, and a GSTR-2B or a
   ledger export it took as the period's record although that has no line of the period to cite. A return also
   used a register that only makes others fit (sales: tests/scenarios/in/test_sales_registers_in.py item 11; purchases:
   tests/scenarios/in/test_itc_match_in.py, "Which registers a return used"). A document that only has lines of other periods was not used, with one exception, "A statement that
   settled a balance" below. Nor was a file that only a red flag of a return cites, ``document_not_read``,
   ``documents_do_not_fit``, ``total_is_not_the_sum`` or ``drafted_without_figure`` (rule 6 of tests/scenarios/test_documents_not_read.py,
   tests/scenarios/in/test_documents_that_do_not_fit_in.py, tests/scenarios/in/test_register_totals_in.py and
   tests/scenarios/test_drafted_without_figure.py), or ``dates_look_wrong`` (rule 7 of
   tests/scenarios/in/test_register_dates_in.py), nor one that only ``data.unread_documents`` of a reconciliation names (rule 6 of
   tests/scenarios/test_reconciled_without_a_file.py). For a return this is its current
   version, for an export record the version exported; what a version still uses once figures were entered by hand is
   in item 6, "Figure by figure".
   It is worked out when it is read, so no order of withdrawal and run can miss one. Outcome, summary,
   data, ``content``, ``version``, state, approvals, dry runs, exports and the exported bytes stay
   exactly as they were: the flag is beside them, never in what a version hashes or a person approved.
   A redraft of a draft (item 5 of tests/m3_support.py, with its refusals) reads the documents that are
   left, and its new version is flagged only if it still uses a withdrawn one.

   **A statement that settled a balance** (Team 1 ruling for ISS-0112, 2026-12-31; both countries). A bank
   statement with lines of other periods only was used by a reconciliation when the opening or the closing
   balance rests on it: its balance shows in which order a day of the period ran, and without it that
   balance would be null. That is so too when it shows this only by way of days between. Where several
   statements would each do alone, at least one of them is on record. So is one without which the run would be
   ``unknown`` (ISS-0136, 2027-01-02): there is no result without it. A statement that merely runs on with the
   period was not used, nor was one that only checks lines which state no balance (``balance_not_stated``):
   a flag that is always there tells nobody anything, and no figure of the result rests on these.

   **``sources_recorded``** (added by the build, confirmed by Team 1 on 2026-12-23) stands beside every
   ``withdrawn_documents``. True: everything the result used is on record, so ``[]`` means none of it is
   withdrawn. False: a result from before this was recorded; only the documents it names were checked, and
   ``[]`` does not say that it used no other (non-negotiable 5). Every new result has true.

6. **A flagged return goes no further** (second and third USER DECISION, 2026-12-23; tests:
   tests/scenarios/test_flagged_return_refusals.py). The question is the flag's own: these are refused
   while ``withdrawn_documents`` of the return, that is of its current version, is not empty.

   | state | refused, 409 | the way on |
   |---|---|---|
   | ``draft`` | ``request-review`` | redraft |
   | ``in_review`` | ``approve`` | reopen, redraft, send for review again |
   | ``approved`` | ``exports`` (any format) | reopen, redraft, have it approved again |
   | ``exported`` | ``exports`` once more (the same or the other format) | reopen, redraft, have it approved again |

   - **For everyone.** No role is exempt and nothing in the request overrides it.
   - **``detail``** is a string, as for the other refusals of the workflow. It has the id of every withdrawn
     document the version used, and of no other document, and names the steps on: "redraft", in review also
     "reopen", approved and exported also "approve" (the workflow's own names for them, in any form; the
     rest of the wording is the build's). It has no file name, no reason, and nobody's name or id: the
     reason and who withdrew it are on the document.
   - **Order.** After the checks of who asks, which return, its state, its version and its approval; a
     request that fails one of those gets the answer it always got, which says nothing of a withdrawal.
     Before the checks of the dry run, of unknown figures and of the acknowledged flags: nobody is
     sent to run a dry run of, or acknowledge, a version that goes nowhere, or to enter by hand a figure
     that would then stand in the way of the redraft (CLAUDE.md "Redrafting over hand edits").
   - **Nothing changes.** A refused approval or export is in the audit log, as for every other reason
     (tests/m3_support.py item 9); a refused request for review is not.
   - **A redraft lifts it:** one that was recorded and used no withdrawn document, also when it gives the same
     version again. Not reopening, a new dry run, a new upload, an edit of a version whose figures came from
     the document (of another figure, or of all that cited it) or clearing one, a redraft that was
     refused, or one that had read the document before it was withdrawn. An edited figure still has the
     document's lines in its lineage and its amount in ``computed_amount``, so the version still uses it.
     A redraft that lacks the document is an ordinary draft: figures that are unknown for want of it are
     entered by hand or drafted from another upload.
   - **Figures the document had only made unknown.** When it gave the current version no figure and was only
     the reason some are unknown (one of two different registers for the month, a file that cannot be
     read), entering those by hand lifts the flag and the refusal with it. Each is ``preparer_entered``
     with the red flag ``untraced``, and the approver acknowledges it like any other. While one of them is
     still unknown, the document is the reason for it and the answer is this refusal, not the one that lists
     unknown figures. When the document gave any figure of the version, only a redraft lifts it, also when it
     was the reason for others. Each withdrawn document counts for itself: the answer names those left.
   - **Figure by figure** (ISS-0065; Team 1, 2026-12-30; tests: tests/scenarios/test_withdrawn_reasons.py). The last draft
     decides what a document is to each figure. It **gave** the figures the draft computed with it, also a 0.00 that
     cites no line of it. It is a **reason** for those the draft left unknown because of it: it disagrees with another, it
     cannot be read, or what is missing is a CA's ruling on what is in it (``ruling.gstr2b_reverse_charge``: the
     GSTR-2B and the purchase registers matched with it, though ``missing`` names neither). A withdrawn document flags the
     return while it gave any figure, whatever was set by hand since, or while a figure it is a reason for is unknown now.

     - Nothing else counts. Entering the last figure a document is a reason for lifts it, also while other figures are unknown;
       review is then refused for those, as for any unknown figure. Clearing one brings back the documents that are a
       reason for that one, and no others.
     - Each upload counts for itself. When a purchase register that disagrees was uploaded twice, both uploads are a
       reason, and only a reason, whichever of them is withdrawn. (Of a sales register or a GSTR-2B uploaded twice,
       and of a purchase register that disagrees with no other, a draft uses the first only; the second flags nothing.
       For a sales register with nothing but cash sales: tests/scenarios/in/test_sales_registers_in.py item 8.)
     - While its match awaits a ruling, a GSTR-2B gives no figure of a GSTR-3B: Table 4(A)(5) is the only row drafted from
       it, and that is unknown as a whole. The same holds for the purchase registers. If another row is ever drafted
       from one of them, it gave that row, and stays.
     - ``missing`` is not the measure: while any figure is unknown it is the whole list of the last draft (tests/m3_support.py
       item 6), so it may name a withdrawn document that no longer flags the return.
     - The task of the draft is a past result (item 5): it stays flagged for every document it used, given or reason. So does
       an export record for what the version exported used; since no figure of that is unknown, those are the
       documents that gave one.
     - A return drafted before this was recorded, and an export made from it, keep the flag they had: a reason is lifted only if
       ``missing`` names it, and only once no figure is unknown. The next redraft records it. Too long in doubt, never too
       short: what a draft does not say counts as given.
     - A BAS cannot have either: its figures, and what they lack, come from Xero and the client's facts, never from an upload.
   - **The old approval** stays in ``approvals``: ``valid`` while the return is not reopened, though nothing can
     be exported on it (again), then ``invalidated``. It never counts again, not even for the same version.
   - **Still allowed** on a flagged return: reading, dry runs, edits, reopening, redrafting, and downloading
     an export made before, whose record stays as it was, with its flag. A return whose current version did not
     use the document is not affected: an exported one is exported again as always, also when an earlier
     export of it is flagged.
   - **At the same moment** as the withdrawal, the step either succeeds, and is in the audit log before
     ``document.withdrawn``, or is refused.
   - A return with ``sources_recorded`` false is refused for the withdrawn documents it names, no others.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from app.orchestrator import Orchestrator
from tests.acceptance_support import Harness, golden, load_json
from tests.m2_support import (
    as_sorted,
    document_bytes,
    expected_entry,
    normalise,
)
from tests.m3_support import (
    GSTR2B,
    HEX64,
    IN_DATASET,
    IN_DOCS,
    PEOPLE_AU,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    UTC_TS,
    Actor,
    Firm,
    audit_rows,
    bootstrap_partner,
    draft_payload,
    dry_run,
    during,
    edit,
    export,
    export_content,
    figures,
    get_return,
    golden_figure,
    in_document,
    india_draft,
    new_actor,
    nil_gstr2b,
    ok,
    older_gstr2b,
    project_figure,
    put_documents,
    reconciled,
    reopen,
    request_draft,
    return_id_of,
    seed_firm,
    submit_as,
    task_as,
    to_approved,
    to_review,
    upload_as,
    withdraw,
    withdraw_ok,
    withdrawn_ids,
)

IN_RECO, AU_RECO = "in-reco-2026q2", "au-reco-2026q1"
TALLY = "tally_daybook_2026q2.xml"
AU_STATEMENT = "bank_statement_2026q1.csv"
SEPTEMBER, QUARTER = ("2026-09-01", "2026-09-30"), ("2026-07-01", "2026-09-30")
BANK_DOCS = ["bank_2026-07.csv", "bank_2026-08.csv", "bank_2026-09.csv", TALLY]
AU_HEADER = "Date,Description,Debit,Credit,Balance"


def _document(h: Harness, actor: Actor, firm: Firm, document_id: str) -> dict[str, Any]:
    r = h.api.get(f"/api/clients/{firm.client_id}/documents/{document_id}", headers=actor.auth)
    assert r.status_code == 200, r.text[:300]
    body: dict[str, Any] = r.json()
    return body


def _content(h: Harness, firm: Firm, document_id: str) -> bytes:
    url = f"/api/clients/{firm.client_id}/documents/{document_id}/content"
    r = h.api.get(url, headers=firm.preparer.auth)
    assert r.status_code == 200, r.text[:300]
    return r.content


def _unflagged(body: dict[str, Any]) -> dict[str, Any]:
    """The task or return without its flags, to compare what must not change."""
    out = {k: v for k, v in body.items() if k != "withdrawn_documents"}
    if "exports" in out:
        out["exports"] = [{k: v for k, v in e.items() if k != "withdrawn_documents"} for e in out["exports"]]
    return out


# -- 1. the withdrawal itself ----------------------------------------------------------------------


def test_withdrawn_document_is_kept_listed_and_readable(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0062 USER DECISION (who, when and why; the bytes are kept)
    and CLAUDE.md non-negotiable 4 (lineage keeps opening). A manager withdraws the purchase register:
    the answer, the document and its place in the list say who, when and why; its other metadata, the
    other documents, its content and the files on disk are what they were; the log has one more
    event, nothing before it changed, and the chain verifies."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    ids = put_documents(harness, firm, {name: in_document(name) for name in IN_DOCS})
    target = ids[PURCHASE_REGISTER]
    url = f"/api/clients/{firm.client_id}/documents"
    listed = harness.api.get(url, headers=firm.preparer.auth).json()
    stored = {p.name: p.read_bytes() for p in harness.settings.documents_dir.rglob("*") if p.is_file()}
    log = audit_rows(harness)

    body = withdraw_ok(harness, firm.manager, firm.client_id, target, "  Replaced: KP/0915 was wrong \n")
    why = body["withdrawn"]
    assert (why["withdrawn_by"], why["reason"]) == (firm.manager.user_id, "Replaced: KP/0915 was wrong")
    assert set(why) == {"withdrawn_at", "withdrawn_by", "reason"} and UTC_TS.match(why["withdrawn_at"])
    assert _document(harness, firm.viewer, firm, target) == body
    assert harness.api.get(url, headers=firm.preparer.auth).json() == [
        body if d["document_id"] == target else d for d in listed
    ]
    assert [d["withdrawn"] for d in listed] == [None, None, None]
    assert _content(harness, firm, target) == in_document(PURCHASE_REGISTER)
    now = {p.name: p.read_bytes() for p in harness.settings.documents_dir.rglob("*") if p.is_file()}
    assert now == stored
    assert harness.drain() == [], "a withdrawal queues no work"

    rows = audit_rows(harness)
    assert rows[: len(log)] == log
    [(actor, action, subject, data)] = rows[len(log) :]
    assert (actor, action, subject) == (firm.manager.user_id, "document.withdrawn", target)
    recorded = json.loads(data)
    assert (recorded["client_id"], recorded["reason"]) == (firm.client_id, "Replaced: KP/0915 was wrong")
    chain = harness.api.get("/api/audit/verify", headers=firm.partner.auth).json()
    assert chain == {"ok": True, "events": len(rows)}


def test_withdrawing_twice_is_refused_and_keeps_the_first_reason(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: CLAUDE.md "Audit trail" (append-only): who withdrew a document
    and why cannot be written over. The second request is 409, as reopening a draft is, and leaves
    the document and the log as the first one left them."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    target = put_documents(harness, firm, {SALES_REGISTER: in_document(SALES_REGISTER)})[SALES_REGISTER]
    first = withdraw_ok(harness, firm.partner, firm.client_id, target, "Wrong month")
    log = audit_rows(harness)
    for actor in (firm.partner, firm.manager):
        assert withdraw(harness, actor, firm.client_id, target, "Another reason").status_code == 409
    assert _document(harness, firm.partner, firm, target) == first
    assert audit_rows(harness) == log


@pytest.mark.parametrize(
    "body",
    [{}, {"reason": ""}, {"reason": " \n\t"}, {"reason": "x" * 401}, {"reason": 7}, {"reason": None},
     {"reason": "Wrong client", "delete": True}],
    ids=["absent", "empty", "blank", "too-long", "number", "null", "other-key"],
)  # fmt: skip
def test_withdrawal_needs_a_reason(harness: Harness, body: dict[str, Any]) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0062 USER DECISION ("with a reason"); limits as for
    reopening a return. 422, and the document is still in use. 400 characters are enough and allowed."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    target = put_documents(harness, firm, {SALES_REGISTER: in_document(SALES_REGISTER)})[SALES_REGISTER]
    log = audit_rows(harness)
    url = f"/api/clients/{firm.client_id}/documents/{target}/withdraw"
    assert harness.api.post(url, headers=firm.manager.auth, json=body).status_code == 422
    assert _document(harness, firm.manager, firm, target)["withdrawn"] is None
    assert audit_rows(harness) == log
    longest = withdraw_ok(harness, firm.manager, firm.client_id, target, "x" * 400)
    assert longest["withdrawn"]["reason"] == "x" * 400


# -- 2. later runs: a wrong document is set right --------------------------------------------------

_IN_ROWS = in_document(PURCHASE_REGISTER).decode().splitlines(keepends=True)
_SAVINGS = f"{AU_HEADER}\n15/08/2026,INTEREST,,12.50,5012.50\n".encode()
_OTHER_BANK = (
    document_bytes(IN_RECO, "bank_2026-08.csv").decode().splitlines(keepends=True)[0]
    + "15/08/2026,INTEREST,,15/08/2026,,12.50,5012.50\n"
).encode()


ITC_KEYS = ("category", "document_type", "document_number", "document_date", "register", "gstr2b", "amount", "lineage")  # fmt: skip
BANK_KEYS = ("category", "amount", "book_amount", "bank_amount", "book_date", "bank_date", "lineage")
FEED_KEYS = ("category", "date", "amount", "lineage")
# case: (dataset, kind, period, golden documents, expected file, entry keys, the wrong document)
WRONG: dict[str, tuple[str, str, tuple[str, str], list[str], str, tuple[str, ...], bytes]] = {
    "in-register-with-a-wrong-amount": (
        IN_RECO, "gstr2b_itc", SEPTEMBER, [PURCHASE_REGISTER, GSTR2B], "gstr2b_itc.json", ITC_KEYS,
        "".join(_IN_ROWS).replace("250000.00,45000.00", "25000.00,4500.00").encode(),
    ),
    "in-older-gstr2b": (
        IN_RECO, "gstr2b_itc", SEPTEMBER, [PURCHASE_REGISTER, GSTR2B], "gstr2b_itc.json", ITC_KEYS,
        older_gstr2b(),
    ),
    "in-statement-of-another-account": (
        IN_RECO, "bank", QUARTER, BANK_DOCS, "bank_reco.json", BANK_KEYS, _OTHER_BANK,
    ),
    "in-ledger-with-another-amount": (
        IN_RECO, "bank", QUARTER, BANK_DOCS, "bank_reco.json", BANK_KEYS,
        document_bytes(IN_RECO, TALLY).replace(b"30000.00", b"31000.00"),
    ),
    "au-statement-of-another-account": (
        AU_RECO, "ledger_vs_feed", QUARTER, [AU_STATEMENT], "ledger_vs_feed.json", FEED_KEYS, _SAVINGS,
    ),
    "au-statement-in-another-layout": (
        AU_RECO, "ledger_vs_feed", QUARTER, [AU_STATEMENT], "ledger_vs_feed.json", FEED_KEYS, _OTHER_BANK,
    ),
}  # fmt: skip


def _firm_for(
    dataset: str, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> tuple[Harness, Firm]:
    if dataset == AU_RECO:
        h = harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_RECO) / "sim"))
        return h, seed_firm(h, AU_RECO, PEOPLE_AU)
    h = harness_factory()
    return h, seed_firm(h, dataset, PEOPLE_IN)


def _is_golden(task: dict[str, Any], files: dict[str, str], dataset: str, name: str, keys: Any) -> bool:
    """Whether matched pairs, mismatches and totals are exactly the golden ones."""
    want = load_json(golden(dataset) / "expected" / name)
    data = (task["result"] or {}).get("data") or {}
    if task["outcome"] != "ok" or {k: data["totals"].get(k) for k in want["totals"]} != want["totals"]:
        return False
    return all(
        as_sorted([normalise(m, keys, files) for m in data[part]])
        == as_sorted([expected_entry(m, keys) for m in want[part]])
        for part in ("matched", "mismatches")
    )


@pytest.mark.parametrize("case", list(WRONG))
def test_wrongly_uploaded_document_can_be_set_right(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str], case: str
) -> None:
    """Golden: in-reco-2026q2 and au-reco-2026q1. Source: ISS-0062 USER DECISION. One wrong document
    was uploaded before the right ones, for each kind of document each reconciliation reads, and
    keeps the result from being the golden one. A manager withdraws it and the next run gives
    exactly the golden matches, mismatches and totals, with nothing taken from it."""
    dataset, kind, period, names, expected_name, keys, wrong = WRONG[case]
    h, firm = _firm_for(dataset, harness_factory, start_simulator)
    bad = put_documents(h, firm, {"wrong" + (".xml" if b"ENVELOPE" in wrong else ".csv"): wrong})
    put_documents(h, firm, {name: document_bytes(dataset, name) for name in names})
    [wrong_id] = bad.values()
    before = reconciled(h, firm, kind, period)
    assert not _is_golden(before, firm.files, dataset, expected_name, keys), "the case shows nothing"
    withdraw_ok(h, firm.manager, firm.client_id, wrong_id, "Uploaded by mistake")
    after = reconciled(h, firm, kind, period)
    assert _is_golden(after, firm.files, dataset, expected_name, keys), after["summary"]
    assert wrong_id not in json.dumps(after["result"])
    assert withdrawn_ids(after) == []


@pytest.mark.parametrize("name", list(IN_DOCS), ids=["sales-register", "purchase-register", "gstr2b"])
def test_draft_is_golden_after_the_wrong_document_is_withdrawn(harness: Harness, name: str) -> None:
    """Golden: in-gstr3b-2026-09 (expected/gstr3b_draft.json). Source: ISS-0062 USER DECISION; CLAUDE.md
    "Redrafting over hand edits". Two different documents of one type leave figures of the GSTR-3B
    draft unknown, or resting on both. With the wrong one withdrawn, a redraft of the same return
    has every golden figure, traced to the right documents only."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    wrong = {
        SALES_REGISTER: in_document(SALES_REGISTER).replace(b"240000.00", b"204000.00"),
        PURCHASE_REGISTER: "".join(_IN_ROWS[:-1]).encode().replace(b"7777.77,1400.00", b"7777.77,1300.00"),
    }.get(name) or older_gstr2b()
    [wrong_id] = put_documents(harness, firm, {f"wrong-{name}": wrong}).values()
    put_documents(harness, firm, {n: in_document(n) for n in IN_DOCS})
    want = {f["field"]: golden_figure(f) for f in load_json(golden(IN_DATASET) / "expected" / "gstr3b_draft.json")["figures"]}  # fmt: skip
    return_id = return_id_of(request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER))
    withdraw_ok(harness, firm.manager, firm.client_id, wrong_id, "Superseded")
    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER)
    assert (return_id_of(task), task["outcome"]) == (return_id, "ok")
    ret = get_return(harness, firm.preparer, return_id)
    assert {field: project_figure(f, firm.files) for field, f in figures(ret).items()} == want
    assert withdrawn_ids(ret) == []


def test_unreadable_document_can_be_withdrawn(harness: Harness) -> None:
    """Golden: in-reco-2026q2. Source: CLAUDE.md non-negotiable 5. A file of no known type (``doc_type``
    unknown), and a purchase register whose stored file was damaged, so nothing can read it: both can
    be withdrawn, and the damaged one no longer stands in the way of the golden result."""
    firm = seed_firm(harness, IN_RECO, PEOPLE_IN)
    ids = put_documents(
        harness, firm, {"scan.bin": b"\x00\x01 not a document", "damaged.csv": "".join(_IN_ROWS[:3]).encode()}
    )
    assert _document(harness, firm.manager, firm, ids["scan.bin"])["doc_type"] == "unknown"
    [stored] = [p for p in harness.settings.documents_dir.rglob("*") if ids["damaged.csv"] in p.name]
    stored.write_bytes(b"damaged")
    for document_id in ids.values():
        withdraw_ok(harness, firm.partner, firm.client_id, document_id, "Cannot be read")
    put_documents(
        harness, firm, {name: document_bytes(IN_RECO, name) for name in (PURCHASE_REGISTER, GSTR2B)}
    )
    task = reconciled(harness, firm, "gstr2b_itc", SEPTEMBER)
    assert _is_golden(task, firm.files, IN_RECO, "gstr2b_itc.json", ITC_KEYS), task["summary"]


@pytest.mark.parametrize("copy", ["uploaded-again-after", "uploaded-twice-before"])
def test_the_same_bytes_as_another_upload_are_read(harness: Harness, copy: str) -> None:
    """Golden: in-reco-2026q2. Source: ISS-0062 (withdrawn by mistake); tests/m2_support.py item 1 (every
    upload is a document of its own). With the purchase register withdrawn the match is unknown for
    want of one. The same file uploaded again, or a second copy that was there all along, is another
    document, is not withdrawn, and gives the golden result; the withdrawn one stays withdrawn."""
    firm = seed_firm(harness, IN_RECO, PEOPLE_IN)
    register = document_bytes(IN_RECO, PURCHASE_REGISTER)
    ids = put_documents(harness, firm, {"first.csv": register, GSTR2B: document_bytes(IN_RECO, GSTR2B)})
    if copy == "uploaded-twice-before":
        ids |= put_documents(harness, firm, {PURCHASE_REGISTER: register})
    gone = withdraw_ok(harness, firm.manager, firm.client_id, ids["first.csv"], "Wrong file")
    if copy == "uploaded-again-after":
        unknown = reconciled(harness, firm, "gstr2b_itc", SEPTEMBER)
        assert (unknown["outcome"], unknown["result"]["missing"]) == (
            "unknown",
            ["document.purchase_register"],
        )
        ids |= put_documents(harness, firm, {PURCHASE_REGISTER: register})
    again = _document(harness, firm.manager, firm, ids[PURCHASE_REGISTER])
    assert (again["withdrawn"], again["doc_type"]) == (None, "purchase_register")
    assert ids[PURCHASE_REGISTER] != ids["first.csv"]
    task = reconciled(harness, firm, "gstr2b_itc", SEPTEMBER)
    assert _is_golden(task, firm.files, IN_RECO, "gstr2b_itc.json", ITC_KEYS), task["summary"]
    assert _document(harness, firm.manager, firm, ids["first.csv"]) == gone


# -- 3. every reader, present and future -----------------------------------------------------------

FORMS = {"in": ("GSTR-3B", "GSTR-1", "24Q", "26Q"), "au": ("BAS", "IAS")}
TWIN_FIRM, EMPTY_TWIN = "firm-with-no-documents", "client-with-no-documents"


DOCUMENT_FACTS = ("document_id", "sha256", "doc_type")


def _choices(name: str, schema: dict[str, Any], client: dict[str, Any]) -> list[Any]:
    """What to send for one payload property. One that is neither here nor a closed list fails the
    test: whoever adds it to app/task_types.py says here what to send, so nothing new is left out."""
    values: dict[str, list[Any]] = {
        "client_id": [client["id"]],
        "jurisdiction": [client["jurisdiction"]],
        "form": list(FORMS[client["jurisdiction"]]),
        "as_of": ["2026-10-20"],
        "horizon_days": [30],
        "identifiers": [["29ZZZCH2101A1ZO"]],
        "source": ["portal"],
        "filename": ["x.csv"],
        "content_type": ["text/csv"],
    }
    found = values.get(name) or schema.get("enum")
    assert found, f"payload property {name!r} is new: say here what to send for it"
    return list(found)


def _requests(
    h: Harness, client: dict[str, Any], docs: list[dict[str, Any]]
) -> list[tuple[str, dict[str, Any]]]:
    """Every task type, with every kind, form, engagement and report, for the quarter and the month,
    and for every document where the payload names one (by id, and by hash where the id is optional)."""
    out: list[tuple[str, dict[str, Any]]] = []
    for task_type, spec in sorted(h.api.get("/api/task-types").json().items()):
        schema = spec["payload_schema"]
        props = dict(schema["properties"])
        payloads: list[dict[str, Any]] = [{}]
        if props.keys() & set(DOCUMENT_FACTS):
            facts = [k for k in DOCUMENT_FACTS if k in props]
            payloads = [{k: d[k] for k in facts} for d in docs]
            if "document_id" not in schema["required"]:
                payloads += [{k: v for k, v in p.items() if k != "document_id"} for p in payloads]
        if "period_start" in props:
            both = [{"period_start": start, "period_end": end} for start, end in (QUARTER, SEPTEMBER)]
            payloads = [{**p, **period} for p in payloads for period in both]
        for name in props.keys() - {*DOCUMENT_FACTS, "period_start", "period_end"}:
            values = _choices(name, props[name], client)
            payloads = [{**p, name: value} for p in payloads for value in values]
        out += [(task_type, p) for p in payloads]
    return out


def _answer(h: Harness, actor: Actor, client_id: str, task_type: str, payload: dict[str, Any]) -> Any:
    """What the task gives ``actor`` for ``client_id``, without the ids that differ between two clients. For a
    draft: its outcome, what is missing and the return's content."""
    if "client_id" in payload:
        payload = {**payload, "client_id": client_id}
    r = submit_as(h, actor, task_type, payload)
    assert r.status_code == 202, f"{task_type} {payload}: {r.text[:300]}"
    h.drain()
    task = task_as(h, actor, r.json()["id"])
    assert task["status"] == "done", f"{task_type} {payload}: {task['error']}"
    result = task["result"] or {}
    answer: Any = {"outcome": task["outcome"], "summary": task["summary"], "result": result}
    return_id = (result.get("data") or {}).get("return_id")
    if return_id:
        content = get_return(h, actor, return_id)["content"]
        answer = {"outcome": task["outcome"], "missing": result["missing"], "content": content}
    return json.loads(json.dumps(answer).replace(client_id, "<client>"))


@pytest.mark.parametrize("jurisdiction", ["in", "au"])
def test_no_agent_or_return_reads_a_withdrawn_document(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str], jurisdiction: str
) -> None:
    """Golden: in-reco-2026q2 with in-gstr3b-2026-09's sales register, and au-reco-2026q1. Source: ISS-0062
    USER DECISION ("later runs do not read it"). Two firms, each with one client, with the same
    facts: one has a document of every type Lodgr reads, all withdrawn; the other never had one. Every task type of ``GET
    /api/task-types``, with every kind, form, engagement and report, and every document id, gives both
    exactly the same answer. The list comes from the queue's own contract, so an agent added later is
    covered, and a payload property this test does not know makes it fail. (A document type Intake
    learns later needs a file here.) Before the withdrawal the known readers of documents answered
    differently, so the comparison can tell."""
    dataset = {"in": IN_RECO, "au": AU_RECO}[jurisdiction]
    h, firm = _firm_for(dataset, harness_factory, start_simulator)
    client = load_json(golden(dataset) / "clients.json")["clients"][0]
    h.seed_tenant(TWIN_FIRM, "The same firm without a document (synthetic)")
    h.seed_client(TWIN_FIRM, EMPTY_TWIN, client["name"], jurisdiction, client["registration_id"])
    r = h.put_profile(TWIN_FIRM, EMPTY_TWIN, client["profile"])
    assert r.status_code == 200, r.text[:300]
    people = PEOPLE_IN if jurisdiction == "in" else PEOPLE_AU
    twin = new_actor(h, bootstrap_partner(h, TWIN_FIRM, people["partner"]), people["preparer"], "preparer")
    names = [*BANK_DOCS, PURCHASE_REGISTER, GSTR2B] if jurisdiction == "in" else [AU_STATEMENT, "xero_bank_transactions.json"]  # fmt: skip
    files = {name: document_bytes(dataset, name) for name in names} | {"scan.bin": b"\x00\x01"}
    if jurisdiction == "in":
        files[SALES_REGISTER] = in_document(SALES_REGISTER)
    ids = put_documents(h, firm, files)
    docs = [_document(h, firm.manager, firm, i) for i in ids.values()]
    requests = _requests(h, client, docs)

    def differing() -> dict[str, tuple[Any, Any]]:
        out = {}
        for task_type, payload in requests:
            has = _answer(h, firm.preparer, firm.client_id, task_type, payload)
            never = _answer(h, twin, EMPTY_TWIN, task_type, payload)
            if has != never:
                what = payload.get("kind") or payload.get("form") or ""
                out[f"{task_type} {what}".strip()] = (has, never)
        return out

    readers = {
        "in": {"document.received", "reconcile.requested bank", "reconcile.requested gstr2b_itc",
               "return.draft_requested GSTR-3B"},
        "au": {"document.received", "reconcile.requested ledger_vs_feed"},
    }[jurisdiction]  # fmt: skip
    assert readers <= set(differing()), "the comparison would not notice a document being read"
    for document_id in ids.values():
        withdraw_ok(h, firm.manager, firm.client_id, document_id, "All of them")
    assert differing() == {}


def test_document_withdrawn_before_intake_ran_is_not_classified(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0062 USER DECISION; tests/m2_support.py item 4. The file is
    withdrawn while its ``document.received`` task waits: Intake answers unknown, naming the document,
    records no type and emits nothing."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    target = upload_as(harness, firm.preparer, firm.client_id, SALES_REGISTER, in_document(SALES_REGISTER))
    withdraw_ok(harness, firm.manager, firm.client_id, target, "Wrong client")
    [task_id] = harness.drain()
    task = task_as(harness, firm.preparer, task_id)
    assert (task["outcome"], task["result"]["missing"]) == ("unknown", [f"document:{target}"])
    assert _document(harness, firm.manager, firm, target)["doc_type"] is None


def test_work_queued_before_the_withdrawal_does_not_read_the_document(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0062 USER DECISION ("later runs do not read it"). A match and
    a draft are waiting when the purchase register is withdrawn. They run afterwards, so both lack a
    purchase register and neither has a figure from it."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    ids = put_documents(harness, firm, {name: in_document(name) for name in IN_DOCS})
    match = {"client_id": firm.client_id, "kind": "gstr2b_itc", "period_start": SEPTEMBER[0], "period_end": SEPTEMBER[1]}  # fmt: skip
    queued = [
        submit_as(harness, firm.preparer, "reconcile.requested", match),
        submit_as(
            harness, firm.preparer, "return.draft_requested", draft_payload(firm, "GSTR-3B", *SEPTEMBER)
        ),
    ]
    withdraw_ok(harness, firm.manager, firm.client_id, ids[PURCHASE_REGISTER], "Wrong file")
    harness.drain()
    for r in queued:
        task = task_as(harness, firm.preparer, r.json()["id"])
        assert (task["outcome"], task["result"]["missing"]) == ("unknown", ["document.purchase_register"])
        assert ids[PURCHASE_REGISTER] not in json.dumps(task["result"])


# -- 4. past results are flagged, never changed ----------------------------------------------------


@pytest.mark.parametrize("work", ["match", "draft"])
def test_withdrawal_while_the_task_runs_flags_its_result(harness: Harness, work: str) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0062 USER DECISION. The register is withdrawn after the agent
    has read it and before its result is recorded. The result is recorded as computed, and flagged:
    neither order of the two leaves an unmarked result that rests on a withdrawn document."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    target = put_documents(harness, firm, {name: in_document(name) for name in IN_DOCS})[PURCHASE_REGISTER]
    if work == "match":
        payload = {"client_id": firm.client_id, "kind": "gstr2b_itc", "period_start": SEPTEMBER[0], "period_end": SEPTEMBER[1]}  # fmt: skip
        agent, task_type = "reconcile", "reconcile.requested"
    else:
        payload = draft_payload(firm, "GSTR-3B", *SEPTEMBER)
        agent, task_type = "returns_prep", "return.draft_requested"
    task_id = submit_as(harness, firm.preparer, task_type, payload).json()["id"]
    agents = during(agent, lambda: withdraw_ok(harness, firm.manager, firm.client_id, target, "Wrong"))
    assert Orchestrator(harness.factory, harness.settings, agents=agents).run_once() == task_id
    task = task_as(harness, firm.preparer, task_id)
    assert (task["status"], task["outcome"]) == ("done", "ok"), task["error"]
    body = task if work == "match" else get_return(harness, firm.preparer, return_id_of(task))
    assert withdrawn_ids(body) == [target]


@pytest.mark.parametrize("name", [PURCHASE_REGISTER, GSTR2B, "bank_2026-08.csv", TALLY])
def test_past_reconciliation_is_flagged_and_unchanged(harness: Harness, name: str) -> None:
    """Golden: in-reco-2026q2. Source: ISS-0062 USER DECISION ("past results that used it are flagged").
    The match and the bank reconciliation were run before one document is withdrawn. The one that
    used it names it with the time, the other does not, and nothing else of either changes. The
    Intake result that classified it is flagged too."""
    firm = seed_firm(harness, IN_RECO, PEOPLE_IN)
    names = [PURCHASE_REGISTER, GSTR2B, *BANK_DOCS]
    ids = put_documents(harness, firm, {n: document_bytes(IN_RECO, n) for n in names if n != name})
    url = f"/api/clients/{firm.client_id}/documents"
    up = harness.api.post(
        url, headers=firm.preparer.auth, files={"file": (name, document_bytes(IN_RECO, name), "text/plain")}
    ).json()
    ids[name] = up["document_id"]
    harness.drain()
    itc, bank = reconciled(harness, firm, "gstr2b_itc", SEPTEMBER), reconciled(harness, firm, "bank", QUARTER)
    assert (withdrawn_ids(itc), withdrawn_ids(bank)) == ([], [])
    gone = withdraw_ok(harness, firm.manager, firm.client_id, ids[name], "Wrong file")["withdrawn"]
    flag = [{"document_id": ids[name], "withdrawn_at": gone["withdrawn_at"]}]
    used, other = (bank, itc) if name in BANK_DOCS else (itc, bank)
    assert task_as(harness, firm.preparer, used["id"]) == {**used, "withdrawn_documents": flag}
    assert task_as(harness, firm.preparer, other["id"]) == other
    assert task_as(harness, firm.preparer, up["task_id"])["withdrawn_documents"] == flag


def test_result_that_was_unknown_because_of_it_is_flagged(harness: Harness) -> None:
    """Golden: in-reco-2026q2. Source: ISS-0062 USER DECISION. Two different GSTR-2B files for September
    made the match unknown, naming both. Once one is withdrawn that result says so: a new run may now
    give an answer. Two withdrawn documents are listed in upload order, whatever order they were
    withdrawn in."""
    firm = seed_firm(harness, IN_RECO, PEOPLE_IN)
    files = {PURCHASE_REGISTER: document_bytes(IN_RECO, PURCHASE_REGISTER), "older.json": older_gstr2b(), GSTR2B: document_bytes(IN_RECO, GSTR2B)}  # fmt: skip
    ids = put_documents(harness, firm, files)
    task = reconciled(harness, firm, "gstr2b_itc", SEPTEMBER)
    assert (task["outcome"], withdrawn_ids(task)) == ("unknown", [])
    withdraw_ok(harness, firm.manager, firm.client_id, ids[GSTR2B], "First")
    assert withdrawn_ids(task_as(harness, firm.preparer, task["id"])) == [ids[GSTR2B]]
    withdraw_ok(harness, firm.manager, firm.client_id, ids["older.json"], "Second")
    assert withdrawn_ids(task_as(harness, firm.preparer, task["id"])) == [ids["older.json"], ids[GSTR2B]]


def test_document_with_nothing_to_cite_still_flags_the_result(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 2 (register ITC 82,822.21) with a September GSTR-2B that has
    no document at all. Sources: CGST Rules rule 36(4)(b) (no credit unless communicated in GSTR-2B),
    https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html;
    ISS-0062 USER DECISION. Eligible ITC 0.00 and Table 4(A)(5) 0.00 rest on that statement alone, though
    no line of it can be cited: with it withdrawn both would be unknown, so both are flagged. So is
    a bank reconciliation whose ledger export has no voucher in the period."""
    firm = seed_firm(harness, IN_RECO, PEOPLE_IN)
    tally = document_bytes(IN_RECO, TALLY).decode()
    messages = re.findall(r"<TALLYMESSAGE>.*?</TALLYMESSAGE>", tally, re.DOTALL)
    for message in messages[1:]:  # the first voucher is of 25 June
        tally = tally.replace(message, "", 1)
    files = {
        PURCHASE_REGISTER: document_bytes(IN_RECO, PURCHASE_REGISTER),
        "nil.json": nil_gstr2b(),
    }
    files |= {n: document_bytes(IN_RECO, n) for n in BANK_DOCS[:3]} | {"june.xml": tally.encode()}
    ids = put_documents(harness, firm, files)
    itc, bank = reconciled(harness, firm, "gstr2b_itc", SEPTEMBER), reconciled(harness, firm, "bank", QUARTER)
    assert (itc["outcome"], itc["result"]["data"]["totals"]["eligible_itc"]["total"]) == ("ok", "0.00")
    assert (bank["outcome"], bank["result"]["data"]["matched"]) == ("ok", [])
    return_id = return_id_of(request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER))
    figure = figures(get_return(harness, firm.preparer, return_id))["4(A)(5).integrated_tax"]
    assert (figure["amount"], figure["lineage"]) == ("0.00", [])
    for name in ("nil.json", "june.xml"):
        withdraw_ok(harness, firm.manager, firm.client_id, ids[name], "Not the final one")
    assert withdrawn_ids(task_as(harness, firm.preparer, itc["id"])) == [ids["nil.json"]]
    assert withdrawn_ids(task_as(harness, firm.preparer, bank["id"])) == [ids["june.xml"]]
    assert withdrawn_ids(get_return(harness, firm.preparer, return_id)) == [ids["nil.json"]]


def test_edited_or_repeated_draft_keeps_what_it_rests_on(harness: Harness) -> None:
    """Golden: in-reco-2026q2 with the empty September GSTR-2B of the case above. Sources: ISS-0062 USER
    DECISION; tests/m3_support.py item 7 (an edit makes a new version). The empty statement is
    withdrawn, uploaded again and the draft made again: the same figures, so the same version, now
    resting on the upload that is in use, and not flagged. A figure of another table is then set by
    hand; Table 4(A)(5) still rests on that upload, and is flagged once it is withdrawn too."""
    firm = seed_firm(harness, IN_RECO, PEOPLE_IN)
    nil = nil_gstr2b()
    register = document_bytes(IN_RECO, PURCHASE_REGISTER)
    first = put_documents(harness, firm, {PURCHASE_REGISTER: register, "nil.json": nil})["nil.json"]
    return_id = return_id_of(request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER))
    version = get_return(harness, firm.preparer, return_id)["version"]
    withdraw_ok(harness, firm.manager, firm.client_id, first, "Uploaded for the wrong client, I thought")
    assert withdrawn_ids(get_return(harness, firm.preparer, return_id)) == [first]
    second = put_documents(harness, firm, {"nil.json": nil})["nil.json"]
    request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER)
    again = get_return(harness, firm.preparer, return_id)
    assert (again["version"], withdrawn_ids(again)) == (version, [])
    by_hand = [{"field": "3.1(e).taxable_value", "amount": "0.00", "note": "None this month"}]
    edited = ok(edit(harness, firm.preparer, return_id, version, by_hand), 200, "edit")
    assert edited["version"] != version and withdrawn_ids(edited) == []
    withdraw_ok(harness, firm.manager, firm.client_id, second, "Not final")
    assert withdrawn_ids(get_return(harness, firm.preparer, return_id)) == [second]


def test_document_of_another_period_does_not_flag_a_result(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 plus October's sales register (synthetic). Source: ISS-0062 USER DECISION
    ("results that used it"). September's return has nothing from October's register, so withdrawing
    that register leaves it unflagged: a flag that is always there tells a reviewer nothing."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    october = in_document(SALES_REGISTER).decode().splitlines()
    ids = put_documents(
        harness,
        firm,
        {
            **{n: in_document(n) for n in IN_DOCS},
            "october.csv": "\n".join([october[0], october[-1]]).encode(),
        },
    )
    assert "-10-2026," in october[-1]
    return_id = return_id_of(request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER))
    before = get_return(harness, firm.preparer, return_id)
    withdraw_ok(harness, firm.manager, firm.client_id, ids["october.csv"], "Wrong month")
    assert get_return(harness, firm.preparer, return_id) == before
    assert withdrawn_ids(before) == []


_IN_HEADER = "Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance"


def _statement(dataset: str, *rows: tuple[str, str, str]) -> bytes:
    """A bank statement of 2026 in the layout of the dataset's country: (dd/mm, signed amount, balance after)."""
    lines = [AU_HEADER if dataset == AU_RECO else _IN_HEADER]
    for day, amount, balance in rows:
        out, into = (amount[1:], "") if amount.startswith("-") else ("", amount)
        extra = "" if dataset == AU_RECO else f",{day}/2026,"  # Chq./Ref.No. and Value Dt
        lines.append(f"{day}/2026,LINE,{extra}{out},{into},{balance}")
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("dataset", [IN_RECO, AU_RECO])
def test_statement_that_only_settled_a_balance_flags_the_result(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str], dataset: str
) -> None:
    """Synthetic: 2 July +500.00 to 1,500.00 and -500.00 to 1,000.00 run on in both orders, so July alone has no
    opening and no closing balance. Sources: ISS-0062 USER DECISION ("results that used it"), item 5. Each
    case for a client of its own:
    (1) 30 June closes at 1,500.00: July is 1,500.00 to 1,500.00, and rests on June's statement alone; May's,
    which June runs on from, was not used. (2) 30 June comes back to its balance too, and only 29 June, closing at
    1,500.00, settles it. (3) June closes and August starts at 1,500.00; either would do. (4) July runs one way
    only, 1,000.00 to 1,300.00: June's statement merely runs on. (5) Without 30 June, whose -500.00 leads from
    1,000.00 to 500.00, there would be a gap between 1 and 2 July, and no result. The result itself never changes."""
    both_ways = [("02/07", "500.00", "1500.00"), ("02/07", "-500.00", "1000.00")]
    june = [("30/06", "10.00", "1500.00")]
    # name: the statements, the opening and closing balance, and those on which these rest
    cases: dict[str, tuple[dict[str, list[tuple[str, str, str]]], tuple[str, str], set[str]]] = {
        "alone": (
            {"may.csv": [("31/05", "5.00", "1490.00")], "june.csv": june, "july.csv": both_ways},
            ("1500.00", "1500.00"),
            {"june.csv"},
        ),
        "by-way-of-a-day": (
            {
                "29-june.csv": [("29/06", "10.00", "1500.00")],
                "30-june.csv": [("30/06", "500.00", "1500.00"), ("30/06", "-500.00", "1000.00")],
                "july.csv": both_ways,
            },
            ("1500.00", "1500.00"),
            {"29-june.csv"},
        ),
        "either": (
            {"june.csv": june, "july.csv": both_ways, "august.csv": [("03/08", "20.00", "1520.00")]},
            ("1500.00", "1500.00"),
            {"june.csv", "august.csv"},
        ),
        "runs-on": (
            {
                "june.csv": [("30/06", "10.00", "1000.00")],
                "july.csv": [("02/07", "500.00", "1500.00"), ("02/07", "-200.00", "1300.00")],
            },
            ("1000.00", "1300.00"),
            set(),
        ),
        "no-result-without-it": (
            {
                "29-june.csv": [("29/06", "10.00", "1000.00")],
                "30-june.csv": [("30/06", "-500.00", "500.00")],
                "july.csv": [("01/07", "-500.00", "500.00"), ("01/07", "500.00", "1000.00")],
                "2-july.csv": [("02/07", "-200.00", "300.00"), ("02/07", "200.00", "500.00")],
            },
            ("500.00", "500.00"),
            {"30-june.csv"},
        ),
    }
    h, first = _firm_for(dataset, harness_factory, start_simulator)
    country, kind = ("au", "ledger_vs_feed") if dataset == AU_RECO else ("in", "bank")
    profile = load_json(golden(dataset) / "clients.json")["clients"][0]["profile"]
    books = {} if dataset == AU_RECO else {TALLY: document_bytes(dataset, TALLY)}
    for name, (statements, balances, needed) in cases.items():
        h.seed_client(first.tenant_id, f"settled-{name}", "Settled (synthetic)", country, None)
        firm = replace(first, client_id=f"settled-{name}", files={})
        url = f"/api/clients/{firm.client_id}/profile"
        ok(h.api.put(url, headers=firm.partner.auth, json={"profile": profile}), 200, "profile")
        ids = put_documents(
            h, firm, books | {n: _statement(dataset, *rows) for n, rows in statements.items()}
        )
        task = reconciled(h, firm, kind, ("2026-07-01", "2026-07-31"))
        assert task["outcome"] == "ok", (name, task["summary"])
        totals = task["result"]["data"]["totals"]
        assert (totals["opening_balance_per_bank"], totals["closing_balance_per_bank"]) == balances, name
        assert (task["sources_recorded"], withdrawn_ids(task)) == (True, []), name
        for other in [n for n in statements if "july" not in n]:
            withdraw_ok(h, firm.manager, firm.client_id, ids[other], "Wrong account")
        after = task_as(h, firm.preparer, task["id"])
        assert _unflagged(after) == _unflagged(task), name
        flagged = {n for n in statements if ids[n] in withdrawn_ids(after)}
        if name == "either":
            assert flagged and flagged <= needed, (name, flagged)
        elif name == "by-way-of-a-day":  # 30 June's own statement runs between the two, and may be named
            assert needed <= flagged, (name, flagged)
        else:
            assert flagged == needed, (name, flagged)


@pytest.mark.parametrize("state", ["draft", "in_review", "approved", "exported"])
def test_return_is_flagged_in_every_state_and_never_changed(harness: Harness, state: str) -> None:
    """Golden: in-gstr3b-2026-09. Sources: ISS-0062 USER DECISION; CLAUDE.md "Sign-off gates" (the exact
    version approved) and "Audit trail". The sales register behind a return is withdrawn while the
    return is a draft, in review, approved or exported. The return, its entry in the list and its
    export record name the document. State, version, content, preparers, dry runs, approvals (still
    valid) and exports are untouched, and the exported file is the same file."""
    firm, return_id = india_draft(harness)
    target = next(i for i, name in firm.files.items() if name == SALES_REGISTER)
    file = b""
    if state == "in_review":
        to_review(harness, firm, return_id)
    elif state != "draft":
        version, run_id, _ = to_approved(harness, firm, return_id)
        if state == "exported":
            record = ok(export(harness, firm.manager, return_id, version, run_id), 201, "export")
            file = export_content(harness, firm.manager, return_id, record["export_id"]).content
    before = get_return(harness, firm.partner, return_id)
    assert before["state"] == state and withdrawn_ids(before) == []
    log = audit_rows(harness)
    withdraw_ok(harness, firm.partner, firm.client_id, target, "Register replaced by the client")

    after = get_return(harness, firm.partner, return_id)
    assert withdrawn_ids(after) == [target]
    assert _unflagged(after) == _unflagged(before)
    [listed] = harness.api.get("/api/returns", headers=firm.partner.auth).json()
    assert (listed["return_id"], withdrawn_ids(listed)) == (return_id, [target])
    assert [action for _, action, _, _ in audit_rows(harness)[len(log) :]] == ["document.withdrawn"]
    if state == "exported":
        [done] = after["exports"]
        assert withdrawn_ids(done) == [target]
        assert export_content(harness, firm.manager, return_id, done["export_id"]).content == file


def test_flag_follows_the_version_that_used_the_document(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: ISS-0062 USER DECISION; CLAUDE.md "Redrafting over hand edits". A
    return was exported from a sales register that is then withdrawn and replaced. Reopened and
    redrafted, its new version rests on the new register only and is not flagged; the export made
    from the old version still is, and its approval is in the history as invalidated by the reopening."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    wrong = in_document(SALES_REGISTER).replace(b"240000.00", b"204000.00")
    ids = put_documents(harness, firm, {**{n: in_document(n) for n in IN_DOCS}, SALES_REGISTER: wrong})
    return_id = return_id_of(request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER))
    version, run_id, approval = to_approved(harness, firm, return_id)
    ok(export(harness, firm.manager, return_id, version, run_id), 201, "export")
    withdraw_ok(harness, firm.partner, firm.client_id, ids[SALES_REGISTER], "3 Sep invoice was wrong")
    put_documents(harness, firm, {SALES_REGISTER: in_document(SALES_REGISTER)})
    ok(reopen(harness, firm.preparer, return_id), 200, "reopen")
    request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER)
    ret = get_return(harness, firm.preparer, return_id)
    assert ret["version"] != version and HEX64.match(ret["version"])
    assert figures(ret)["3.1(a).taxable_value"]["amount"] == "489237.68"
    assert withdrawn_ids(ret) == []
    assert [(e["version"], withdrawn_ids(e)) for e in ret["exports"]] == [(version, [ids[SALES_REGISTER]])]
    assert ret["approvals"] == [{**approval, "status": "invalidated"}]
    assert dry_run(harness, firm.preparer, return_id, ret["version"])["report"]["before"]["exported_version"] == version  # fmt: skip
