"""Bank reconciliation (M2, India): a client uploads three months of bank statements and a Tally
export; Intake classifies them; Reconcile flags every unmatched entry, to the paisa.

Golden: in-reco-2026q2 (documents/bank_2026-0{7,8,9}.csv, documents/tally_daybook_2026q2.xml,
sim/tally.json, expected/bank_reco.json; every figure is worked out in its README). Sources:
CLAUDE.md "Agents" (Reconcile: bank reconciliation, Tally ledgers vs bank, mismatch list with
suggested fixes), non-negotiable 4 (lineage), 5 (unknown means unknown), 7 (connectors);
Tally XML format and sign convention: https://help.tallysolutions.com/sample-xml/.

Interface (``reconcile.requested`` {client_id, kind: "bank", period_start, period_end}; common
rules, lineage and money format in tests/m2_support.py item 5):

- Bank side: every line of the client's ``bank_statement`` documents whose ``Date`` is in the
  period; signed amount = Deposit Amt. - Withdrawal Amt.
- Book side: every Tally voucher dated in the period with a ledger entry for the ledger named by
  ``profile.tally_bank_ledger``; signed amount = -(that entry's AMOUNT) (Tally writes a debit, i.e.
  money into the bank, as a negative AMOUNT with ISDEEMEDPOSITIVE Yes). Vouchers that do not
  touch that ledger (journals) and vouchers outside the period are ignored. A voucher on two
  exports counts once ("Two exports of the same books" below).
- Matching, in this order, each entry used once: (1) same signed amount and same date ->
  ``matched``; (2) same signed amount, bank date 1-7 days after the book date ->
  ``timing_difference``; (3) a remaining book entry and bank line on the same date and in the
  same direction, when each is the only one left on that date in that direction ->
  ``amount_mismatch`` (``amount`` = bank - book); (4) a remaining book entry identical (date,
  signed amount, party ledger, narration) to an already matched one -> ``duplicate``;
  (5) remaining book entries -> ``missing_in_bank``; remaining bank lines -> ``missing_in_books``.
- ``data.matched``: ``{amount, book_date, bank_date, lineage}``; ``data.mismatches``:
  ``{category, amount, book_amount, bank_amount, book_date, bank_date, lineage, suggested_fix}``
  (null where a side is absent; dates ISO).
- ``data.totals``: ``opening_balance_per_bank`` (first line's Closing Balance minus its signed
  amount), ``closing_balance_per_bank``, ``bank_net_movement``, ``books_net_movement``,
  ``<category>_total`` for each mismatch category, and ``unexplained_difference`` = bank net -
  (books net - missing_in_bank - duplicate + missing_in_books + amount_mismatch), which is
  ``"0.00"`` when the mismatch list explains the whole difference.
- Books via the Tally connector (no uploaded export, ``profile.tally_company`` set): the simulator
  serves ``GET /tally/companies/{company}/ledgers`` -> ``{"export_xml": "<the Tally XML>"}``;
  book-side lineage is then ``{"connector": "tally", "locator": "voucher:<n>"}``. What comes back is read by the rules for an
  uploaded export (tests/m2_support.py item 4, "What Tally really writes"; cases: tests/scenarios/in/test_tally_exports_in.py).
  Tally's own answer has VERSION and STATUS in its header. An answer that is no export, because STATUS is not 1, it has no
  voucher or it cannot be read, makes the run ``unknown`` with ``missing: ["connector.tally"]``. It is never taken for books
  without an entry: that would make every line of the bank statements ``missing_in_books``.

Two exports of the same books (Team 1 ruling for ISS-0147, 2027-01-02; golden in-reco-2026q2 README section 9). A firm exports July
and later the quarter, or uploads an export again. The idea is the one for registers (tests/scenarios/in/test_itc_match_in.py,
"Several purchase registers", the user's decision of 2026-12-31) and for bank statements: what two files have in common counts
once, and where they do not say the same a person decides which is right. The upload order never decides it.

- **What makes two vouchers one.** The same ``GUID``. Tally gives one to each voucher: 36 characters for the company and a suffix for
  the voucher, which is not its ``VOUCHERNUMBER`` (https://help.tallysolutions.com/docs/faqs/faq/faq-import-and-export.htm, section 20,
  read 2027-01-02). With two GUIDs they are two, however alike they look. If one of them has no GUID, as in an export made by hand, or has one that
  several vouchers of its export have, they are one if ``VOUCHERTYPENAME``, ``VOUCHERNUMBER`` and ``DATE`` are the same; if one has no
  number either, if type, date, party, narration and bank amount are. Not used are ``REMOTEID``, the Voucher ID, which some programs give
  to all their vouchers alike (section 3 there), ``MASTERID``, which does not say of which company it is, and ``VCHKEY``, which Tally's
  help does not explain.
- **Vouchers of one export are never one**, not even equal ones: the books have both (``duplicate``, if the bank has one).
- **Every two exports must fit.** Looked at are the vouchers with an entry for the bank's ledger.

  | the two exports | then |
  |---|---|
  | **Separate:** no voucher in common, of whatever date (two months; payments and receipts) | every voucher of each counts |
  | **The same books:** what they have in common has the same date and bank amount on both, each voucher as often, and on the days that both cover neither lacks one that the other has | each voucher counts once |

  An export covers the days from its first voucher to its last, of whatever ledger: July's fits beside the quarter's. A difference counts
  only if the voucher is dated in the period on one of the two. Another party, narration or number is no difference: when a voucher is
  entered or deleted, Tally can number the later ones anew (https://help.tallysolutions.com/use-voucher-numbering-methods/, "Renumber
  Vouchers", read 2027-01-02).

  Registers have a third way, "a part and the whole", because branches have registers of their own. Books have none: a day book and an
  export of the bank's ledger have the same vouchers of the bank. So with payments on one export, receipts on a second and all of both
  on a third, the parts are withdrawn.
- **Which copy counts.** The first uploaded one is matched and cited, and its party and narration decide whether an entry that is left
  over is a ``duplicate``. That is all the upload order decides. The same file twice, byte for byte, is one export and is not mentioned.
- If any two do not fit, the run is ``unknown``: which of two amounts is right, or whether a voucher that one export lacks was cancelled or
  entered later, is not for Lodgr to say. ``missing`` is ``document:<id>`` of each export that does not fit with another, in upload
  order and of no other, and there are no ``matched``, ``mismatches`` or ``totals``. The summary and each ``suggested_fix`` then say of
  withdrawing what tests/scenarios/in/test_sales_registers_in.py item 12 a to c says, with exports and vouchers for registers and sales.
- ``data.book_findings`` says what was found, as ``{finding, lineage, suggested_fix}`` (``suggested_fix`` non-empty; the list is empty or absent
  when there is nothing to say, and has only what is the reason when the run is unknown). No page shows such a list, so the summary
  points at ``book_findings`` if it has anything, and only then: nothing is set aside in silence.

  | finding | outcome | when; lineage |
  |---|---|---|
  | ``repeated_vouchers`` | ok | vouchers of the period that are on more than one export. One finding; lineage: the copies set aside |
  | ``voucher_differs`` | unknown | a voucher to which two exports give another date or bank amount, one finding for each. Lineage: it on each export that has it |
  | ``not_on_every_export`` | unknown | vouchers that one of two exports of the same books lacks. One finding; lineage: these vouchers, on whichever exports they are |

  NOT COVERED. Two exports without GUIDs in which no voucher has the same type, number and date, as if two programs had made them, or
  Tally had numbered every voucher anew in between: they look separate and are added up, as before. And an export does not say for
  which days it was made, so a voucher from before the first or after the last one of the other export counts, also if that export
  lacks it because it was cancelled.

The bank statements (Team 1 rulings for ISS-0057 and ISS-0108, 2026-12-31,
ISS-0157, ISS-0136 and ISS-0146, 2027-01-02; golden in-reco-2026q2 README section 5).
The rules of tests/scenarios/au/test_ledger_vs_feed_au.py, "The bank statements", hold for India as they
stand there: order, a line on two statements, a day that comes back to a balance it had, breaks, ``unknown``
and "Not detectable, so not promised", with ``data.statement_findings`` under the same names, keys and
outcomes. A firm gets monthly statements, exports of a year or of one day, and the same dates once more
in another order; which of them it uploads, and in which order, must not change a figure. In short:

- **One run.** Each Closing Balance is the one before it plus the line's signed amount, over all the
  client's statements together. Lines run in date order and, within a day, in the bank's order, whether a
  file is listed oldest or newest first.
- **Counted once.** Where the end of one statement is the start of another, or one lies whole inside
  another (same dates, amounts and balances in the same order), the lines are the same ones. The first
  uploaded copy is matched and cited; ``repeated_lines`` (ok) names the others. Two equal payments of one
  day on **one** statement are two lines, always. Where the balances leave open whether it is one line or
  two: ``repeat_not_settled`` (unknown). The way out is a statement that covers the whole period, with a
  line before it and one after it, or withdrawing a copy.
- **A break** (``balances_do_not_run_on``) names the two lines, both dates and the difference. Between two
  lines of the period it makes the run ``unknown``. Beside the period (the nearest line before or after it
  does not run on) the run is ok with the finding, because what is missing may lie outside the period.
- **No line in the period** (``no_line_in_period``, unknown): a quiet month and a missing statement look
  the same.
- **A balance that nothing settles.** When the lines of a day run on in both orders (500.00 out and in
  again) and neither a balance row of their statement (below) nor a line around them shows which was first,
  the run is ok with ``line_order_not_settled``, and
  ``opening_balance_per_bank`` or ``closing_balance_per_bank``, or both, are there with the value null: never
  a likely one, and not left out. Every other figure is given, as none depends on it. A day beside it of which a
  file is missing shows nothing, and neither do two days beside it that contradict each other (ISS-0157).
- **A stray quotation mark never hides a line** (ISS-0146). A statement in which one cell has the end of a line and the date of
  the next cannot be read: unknown, ``missing: ["document:<id>"]``, and the summary names the line on which that cell begins. It
  may be the Narration, the Chq./Ref.No. or the Value Dt. A narration over several lines is read as before, whatever else is in it.
- **Unknown** keeps ``missing: ["document.bank_statement"]``, has the findings that caused it and no
  ``matched``, ``mismatches`` or ``totals``. The summary names both dates (ISO) of every break, also of an ok
  run.

Where India differs:

- **The layout always states a Closing Balance.** A line with that cell blank makes the statement
  unreadable, as before: unknown, ``missing: ["document:<id>"]``. So ``balance_not_stated``,
  ``placed_by_fit`` and all that Australia rules about blank balances cannot occur here.
- **A dated row that moves nothing** (an opening or closing balance row: both amounts blank or 0.00) is no
  line. It is never matched, never a mismatch of 0.00, does not count as a line in the period, and is left
  out when two statements are compared, or a month's own opening row would hide that its lines are those of
  the year's statement. Its balance is not ignored: within its own statement it has to run on with the rows
  beside it, or lines are missing from that file, which is a break like any other, with those two rows. What
  the bank calls the row is free text and is never read. A row without a date stays unreadable. A row with the
  same amount as withdrawal and as deposit is a line, of 0.00.
- **A statement of one day runs the way its own balance rows say** (the user's decision of 2026-12-31,
  ISS-0108). Where all lines of a statement are of one day and run on in both orders, the order in which they
  run on with its balance rows too is the bank's. The closing row says the same from the other end, and the
  file may be listed oldest or newest first. The opening and the closing balance are then given, without
  ``line_order_not_settled``. That holds also where another statement would run on with the other order:
  something is missing between the two then, and that is a break.

  | the balance rows of the statement | the order of its day |
  |---|---|
  | one at each end of the lines, of whatever days | settled |
  | only at one end, of the same day or of the day before | settled |
  | only at one end, of any other day | not settled by it. It may be the balance of another time: a file can end with the balance of the day on which it was made, and a payment that came back can have been taken again by then. But no other statement settles it against this row (below) |
  | between two lines | not settled by it: it may repeat a balance at the top of a page |
  | they run on with neither order | a break: lines are missing from that file |
  | they run on with both orders | not settled. One at each end gives both balances all the same (below) |

  A balance row never settles the order of another statement. Copies of the same lines are one set of lines
  (``repeated_lines``), so what the rows of one copy settle is settled, whichever copy was uploaded first. In a
  statement with lines of several days the dates show the order, not these rows.

  What a statement says of its own day goes before what another one makes of it (rulings for ISS-0136, 2027-01-02):

  - Where another statement leads to the one order, and a row at one end of the lines runs on with the other only, nothing
    settles it: the balance that depends on it is null, with ``line_order_not_settled``. No break is named for it, as the
    row may be the balance of another time. A statement that has the same lines and shows their order settles it.
  - One row at each end of the lines says with what the day begins and ends, also where the lines run on with them in both
    orders (which takes lines that state no balance, so it is Australia's). Both balances are the same in either order:
    they are given, without a finding, and other statements have to run on with them. Another statement with the same
    lines, listed from either end, is a copy (``repeated_lines``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from itertools import cycle, permutations
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden, load_json
from tests.m2_support import (
    as_sorted,
    bad_money,
    canonical,
    document_bytes,
    expected,
    expected_entry,
    ingest,
    normalise,
    reconcile,
    require_list,
    result_data,
    seed_reco_firm,
    upload_ok,
)
from tests.m3_support import says_how_to_withdraw

DATASET = "in-reco-2026q2"
BANK = ["bank_2026-07.csv", "bank_2026-08.csv", "bank_2026-09.csv"]
TALLY = "tally_daybook_2026q2.xml"
EXPECTED = expected(DATASET, "bank_reco.json")
MISMATCH_KEYS = ("category", "amount", "book_amount", "bank_amount", "book_date", "bank_date", "lineage")
MATCHED_KEYS = ("amount", "book_date", "bank_date", "lineage")


def run_bank_reco(h: Harness, names: list[str] | None = None) -> tuple[dict[str, Any], dict[str, str]]:
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    files = ingest(h, tenant_id, client_id, DATASET, names if names is not None else [*BANK, TALLY])
    task = reconcile(h, tenant_id, client_id, "bank", EXPECTED["period_start"], EXPECTED["period_end"])
    return task, files


def test_bank_reconciliation_matches_golden_mismatch_list(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (expected/bank_reco.json). Q2 2026-27 (Jul-Sep): an exact-match
    month, a cheque cleared three days after it was written (timing), bank charges and a customer
    deposit never booked (missing in books), a payment voucher entered twice (duplicate), a
    receipt booked at 54,000.00 but credited at 45,000.00 (amount mismatch) and a cheque not
    presented by 30 September (missing in bank). Each mismatch has a suggested fix."""
    task, files = run_bank_reco(harness)
    assert task["outcome"] == EXPECTED["outcome"], task["summary"]
    data = result_data(task)
    assert data.get("kind") == "bank"
    assert data.get("currency") == "INR"
    assert data.get("period") == f"{EXPECTED['period_start']}/{EXPECTED['period_end']}"
    mismatches = require_list(data, "mismatches", task)
    assert as_sorted([normalise(m, MISMATCH_KEYS, files) for m in mismatches]) == as_sorted(
        [expected_entry(m, MISMATCH_KEYS) for m in EXPECTED["mismatches"]]
    )
    for m in mismatches:
        assert isinstance(m.get("suggested_fix"), str) and m["suggested_fix"].strip(), m


def test_bank_reconciliation_totals_are_exact(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (expected/bank_reco.json totals; arithmetic in the README). Opening
    5,00,000.00, closing 5,84,733.95, bank net 84,733.95, books net 15,923.95; the mismatch list
    explains the whole difference, so unexplained_difference is 0.00. Every money value in the
    result is an exact two-decimal string."""
    task, _ = run_bank_reco(harness)
    data = result_data(task)
    totals = data.get("totals")
    assert isinstance(totals, dict), task["summary"]
    assert {k: totals.get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]
    assert bad_money(data) == []


def test_bank_reconciliation_matched_pairs_and_lineage_cover_every_line_once(harness: Harness) -> None:
    """Golden: in-reco-2026q2. Source: CLAUDE.md non-negotiable 4 (every figure traces back to a
    source document or ledger line). The eight exact matches are listed with lineage; across
    matched pairs and mismatches every bank line (12) and every in-period bank voucher (12)
    appears exactly once; the June voucher (voucher:1) and the depreciation journal (voucher:6)
    appear nowhere."""
    task, files = run_bank_reco(harness)
    data = result_data(task)
    matched = require_list(data, "matched", task)
    assert data.get("matched_count") == EXPECTED["matched_count"] == len(matched)
    assert as_sorted([normalise(m, MATCHED_KEYS, files) for m in matched]) == as_sorted(
        [expected_entry(m, MATCHED_KEYS) for m in EXPECTED["matched"]]
    )
    seen = [
        (ref["file"], ref["locator"])
        for entry in [*matched, *require_list(data, "mismatches", task)]
        for ref in normalise(entry, ("lineage",), files)["lineage"]
    ]
    want = [
        (ref["file"], ref["locator"])
        for entry in [*EXPECTED["matched"], *EXPECTED["mismatches"]]
        for ref in entry["lineage"]
    ]
    assert sorted(seen) == sorted(want)
    assert len(want) == 24 and len(set(want)) == 24
    assert (TALLY, "voucher:1") not in seen and (TALLY, "voucher:6") not in seen


def test_tally_books_synced_through_the_connector_give_the_same_mismatches(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: in-reco-2026q2 (sim/tally.json serves the same export as documents/). Source:
    CLAUDE.md M2 (Tally sync) and non-negotiable 7 (demo/test connectors talk only to the
    simulator). With no uploaded export and ``profile.tally_company`` set, the books come from
    the ``tally`` connector; the mismatch list is the golden one with book-side lineage
    ``{"connector": "tally", "locator": "voucher:<n>"}``."""
    h = harness_factory(LODGR_SIM_URL=start_simulator(golden(DATASET) / "sim"))
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    profile = load_json(golden(DATASET) / "clients.json")["clients"][0]["profile"]
    r = h.put_profile(tenant_id, client_id, {**profile, "tally_company": "narmada-hardware"})
    assert r.status_code == 200, r.text[:300]
    files = ingest(h, tenant_id, client_id, DATASET, BANK)
    task = reconcile(h, tenant_id, client_id, "bank", EXPECTED["period_start"], EXPECTED["period_end"])
    assert task["outcome"] == "ok", task["summary"]

    def via_connector(ref: dict[str, Any]) -> dict[str, Any]:
        return {"connector": "tally", "locator": ref["locator"]} if ref.get("file") == TALLY else ref

    want = [
        {
            **expected_entry(m, MISMATCH_KEYS),
            "lineage": sorted(map(via_connector, m["lineage"]), key=canonical),
        }
        for m in EXPECTED["mismatches"]
    ]
    got = [normalise(m, MISMATCH_KEYS, files) for m in require_list(result_data(task), "mismatches", task)]
    assert as_sorted(got) == as_sorted(want)


def test_simulator_tally_export_is_the_golden_file() -> None:
    """Golden: in-reco-2026q2. Harness check: sim/tally.json serves byte-for-byte the export in
    documents/, so the upload and connector paths reconcile the same books."""
    served = load_json(golden(DATASET) / "sim" / "tally.json")["narmada-hardware"]["export_xml"]
    assert served == (golden(DATASET) / "documents" / TALLY).read_text(encoding="utf-8")


def test_bank_reconciliation_without_books_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (bank statements only). Source: CLAUDE.md non-negotiable 5. No Tally
    export uploaded and no Tally company in the profile: the outcome is unknown and ``missing``
    names ``document.ledger_export``; nothing is reported as unmatched."""
    task, _ = run_bank_reco(harness, BANK)
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.ledger_export" in (task["result"] or {}).get("missing", [])


def test_bank_reconciliation_without_statements_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (Tally export only). Source: CLAUDE.md non-negotiable 5: missing
    names ``document.bank_statement``."""
    task, _ = run_bank_reco(harness, [TALLY])
    assert task["outcome"] == "unknown", task["summary"]
    assert "document.bank_statement" in (task["result"] or {}).get("missing", [])


def test_bank_ledger_name_missing_from_profile_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2. Source: CLAUDE.md non-negotiable 5. Which Tally ledger is the bank
    is a client fact (``profile.tally_bank_ledger``), never guessed from ledger names."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    r = harness.put_profile(tenant_id, client_id, {"gst_registered": True})
    assert r.status_code == 200, r.text[:300]
    ingest(harness, tenant_id, client_id, DATASET, [*BANK, TALLY])
    task = reconcile(harness, tenant_id, client_id, "bank", EXPECTED["period_start"], EXPECTED["period_end"])
    assert task["outcome"] == "unknown", task["summary"]
    assert "profile.tally_bank_ledger" in (task["result"] or {}).get("missing", [])


def test_bank_statements_with_a_missing_month_are_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (July and September statements, no August). Source: CLAUDE.md
    non-negotiable 5. July closes at 5,19,989.50 and September starts from 7,67,224.07 (6,17,224.07
    + 1,50,000.00), so the bank record is incomplete: unknown, no mismatch, no total."""
    task, _ = run_bank_reco(harness, [BANK[0], BANK[2], TALLY])
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert result.get("missing") == ["document.bank_statement"]
    assert {"matched", "mismatches", "totals"} & set(result.get("data") or {}) == set()


def test_no_bank_statement_line_in_the_period_is_unknown(harness: Harness) -> None:
    """Golden: in-reco-2026q2 (July statement, period August 2026). Source: CLAUDE.md non-negotiable
    5: a quiet month and a missing statement look the same, so nothing is reported as unmatched."""
    tenant_id, client_id = seed_reco_firm(harness, DATASET)
    ingest(harness, tenant_id, client_id, DATASET, [BANK[0], TALLY])
    task = reconcile(harness, tenant_id, client_id, "bank", "2026-08-01", "2026-08-31")
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert result.get("missing") == ["document.bank_statement"]
    assert not (result.get("data") or {}).get("mismatches")


# -- the bank statements (ISS-0057) ----------------------------------------------------------------

HEADER, *JULY = document_bytes(DATASET, BANK[0]).decode().splitlines()
AUGUST, SEPTEMBER = (document_bytes(DATASET, name).decode().splitlines()[1:] for name in BANK[1:])
QUARTER = [*JULY, *AUGUST, *SEPTEMBER]
QUARTER_PERIOD = (EXPECTED["period_start"], EXPECTED["period_end"])
JUNE_LINE = "29/06/2026,CASH DEPOSIT,,29/06/2026,,10000.00,500000.00"
OCTOBER_LINE = "05/10/2026,CHQ PAID-000103,000103,05/10/2026,18000.00,,566733.95"
Ordered = tuple[tuple[str, ...], dict[str, Any], dict[str, str]]
Runner = Callable[..., list[Ordered]]


def _row(day: str, amount: str, balance: str, text: str = "IMPS") -> str:
    """A statement row; ``amount`` is signed (+ into the account) or empty for a row that moves nothing."""
    out, into = (amount[1:], "") if amount.startswith("-") else ("", amount)
    return f"{day},{text},,{day},{out},{into},{balance}"


@pytest.fixture
def run_statements(harness: Harness) -> Runner:
    """Reconcile the golden books with these statements (name -> rows), uploaded in each of ``orders``
    (default: every one), each time for a client of its own in one firm. ``crlf`` names the statements
    saved with CRLF line endings. With ``exports`` (name -> bytes) an order names these too, in place of the
    golden books; ``periods`` has another period for some orders."""

    def go(
        statements: dict[str, list[str]],
        orders: Iterable[Iterable[str]] | None = None,
        period: tuple[str, str] = QUARTER_PERIOD,
        crlf: tuple[str, ...] = (),
        exports: dict[str, bytes] | None = None,
        periods: dict[tuple[str, ...], tuple[str, str]] | None = None,
    ) -> list[Ordered]:
        tenant_id, _ = seed_reco_firm(harness, DATASET)
        client = load_json(golden(DATASET) / "clients.json")["clients"][0]
        books = exports or {TALLY: document_bytes(DATASET, TALLY)}
        out = []
        for n, names in enumerate(orders or permutations(statements)):
            order, client_id = tuple(names), f"in-reco-order-{n}"
            harness.seed_client(tenant_id, client_id, client["name"], "in", client["registration_id"])
            assert harness.put_profile(tenant_id, client_id, client["profile"]).status_code == 200
            files: dict[str, str] = {}
            for name in order if exports else (TALLY, *order):
                eol = "\r\n" if name in crlf else "\n"
                rows = [HEADER, *statements.get(name, [])]
                raw = books[name] if name in books else "".join(f"{row}{eol}" for row in rows).encode()
                files[str(upload_ok(harness, tenant_id, client_id, name, raw)["document_id"])] = name
            when = (periods or {}).get(order, period)
            out.append((order, reconcile(harness, tenant_id, client_id, "bank", *when), files))
        return out

    return go


def _at(name: str, *lines: int) -> list[dict[str, str]]:
    return [{"file": name, "locator": f"line:{n}"} for n in lines]


def _finding(name: str, lineage: list[dict[str, str]], **extra: str) -> dict[str, Any]:
    return expected_entry({"finding": name, **extra, "lineage": lineage}, ("finding", *extra, "lineage"))


def _break(before: tuple[str, int, str, str], after: tuple[str, int, str, str], difference: str) -> Any:
    """The finding for two lines, each (file, line, date, balance), that do not run on."""
    return _finding(
        "balances_do_not_run_on",
        [*_at(*before[:2]), *_at(*after[:2])],
        date_before=before[2],
        date_after=after[2],
        balance_before=before[3],
        balance_after=after[3],
        difference=difference,
    )


def _assert_findings(
    task: dict[str, Any], files: dict[str, str], *want: dict[str, Any], key: str = "statement_findings"
) -> None:
    """``data.statement_findings``, or the list ``key``, is exactly ``want``, each with a suggested fix, and the
    summary names both dates of every break."""
    found = (task["result"] or {}).get("data", {}).get(key) or []
    for f in found:
        assert isinstance(f.get("suggested_fix"), str) and f["suggested_fix"].strip(), f
    got = [normalise(f, tuple(k for k in f if k != "suggested_fix"), files) for f in found]
    assert as_sorted(got) == as_sorted(list(want)), task["summary"]
    dates = {f[k] for f in want for k in ("date_before", "date_after") if k in f}
    assert [d for d in sorted(dates) if d not in task["summary"]] == [], task["summary"]


def _assert_unknown(task: dict[str, Any]) -> None:
    """Unknown for want of a usable bank statement, with no reconciliation figure at all."""
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert result.get("missing") == ["document.bank_statement"]
    assert {"matched", "mismatches", "totals"} & set(result.get("data") or {}) == set()


def _assert_totals(task: dict[str, Any], **want: str | None) -> None:
    """An ok run with these totals; a balance that nothing settles is there, as null."""
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    totals = data.get("totals") or {}
    assert {k: totals.get(k, "<absent>") for k in want} == want
    assert bad_money(data) == []


def _assert_golden(ordered: Ordered, statements: dict[str, list[str]]) -> list[dict[str, str]]:
    """Matched pairs, mismatches and totals are the golden ones, each bank line cited where the first
    uploaded statement that has it has it. Returns where the other copies of those lines are."""
    order, task, files = ordered
    cited, copies = {}, []
    for golden_name, rows in zip(BANK, (JULY, AUGUST, SEPTEMBER), strict=True):
        for n, row in enumerate(rows, start=2):
            places = [_at(f, statements[f].index(row) + 2)[0] for f in order if row in statements[f]]
            cited[canonical(_at(golden_name, n)[0])] = places[0]
            copies += places[1:]
    _assert_golden_at(order, task, files, cited)
    return copies


def _assert_golden_at(
    order: tuple[str, ...], task: dict[str, Any], files: dict[str, str], cited: dict[str, dict[str, str]]
) -> None:
    """The golden matched pairs, mismatches and totals, with ``cited`` for where a golden entry is cited now."""

    def moved(entry: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
        refs = [cited.get(canonical(r), r) for r in entry["lineage"]]
        return expected_entry({**entry, "lineage": refs}, keys)

    _assert_totals(task, **EXPECTED["totals"])
    data = result_data(task)
    for key, keys in (("matched", MATCHED_KEYS), ("mismatches", MISMATCH_KEYS)):
        got = [normalise(m, keys, files) for m in require_list(data, key, task)]
        assert as_sorted(got) == as_sorted([moved(m, keys) for m in EXPECTED[key]]), order


def _listed(task: dict[str, Any]) -> list[tuple[str, str, str]]:
    """The mismatches as (category, amount, date in the books or else at the bank), sorted."""
    return sorted(
        (m["category"], m["amount"], m["book_date"] or m["bank_date"])
        for m in require_list(result_data(task), "mismatches", task)
    )


_YEAR = [JUNE_LINE, *QUARTER, OCTOBER_LINE][::-1]


@pytest.mark.parametrize(
    ("statements", "orders"),
    [
        ({"jul-aug.csv": JULY + AUGUST, "aug-sep.csv": AUGUST + SEPTEMBER}, None),
        ({"aug-to-18.csv": AUGUST[:3], "aug.csv": AUGUST, "jul.csv": JULY, "sep.csv": SEPTEMBER}, "2"),
        ({"year.csv": _YEAR, "jul.csv": JULY, "aug.csv": AUGUST, "sep.csv": SEPTEMBER}, "2"),
    ],
    ids=["two-months-each", "month-exported-again-with-one-line-more", "year-newest-first-and-months"],
)
def test_overlapping_bank_statements(
    run_statements: Runner, statements: dict[str, list[str]], orders: str | None
) -> None:
    """Golden: in-reco-2026q2 README 5a-5c. August is on two statements with the same dates, amounts and
    balances; or August was exported on the 18th and again at the end of the month; or the firm has the
    months and a year's export that is listed newest first. Each line is one line: golden figures (bank net
    84,733.95; with August twice it would be 3,31,968.52), cited from the first upload, and the copies of
    lines in the period are named, whatever was uploaded first. Source: CLAUDE.md non-negotiable 4."""
    names = list(statements)
    for ordered in run_statements(statements, [names, names[::-1]] if orders else None):
        copies = _assert_golden(ordered, statements)
        _assert_findings(*ordered[1:], _finding("repeated_lines", copies))


@pytest.mark.parametrize("crlf", [("again.csv",), ()], ids=["saved-again", "same-file"])
def test_same_statement_exported_twice(run_statements: Runner, crlf: tuple[str, ...]) -> None:
    """Golden: in-reco-2026q2 README 5d. The quarter's twelve lines saved again with CRLF line endings, or the
    very same file uploaded twice, are a re-upload, not twelve more payments: golden figures, and lines 2-13 of
    the second file are named, so that nobody has to wonder what became of it."""
    statements = {"quarter.csv": QUARTER, "again.csv": QUARTER}
    (ordered,) = run_statements(statements, [list(statements)], crlf=crlf)
    _assert_golden(ordered, statements)
    _assert_findings(*ordered[1:], _finding("repeated_lines", _at("again.csv", *range(2, 14))))


@pytest.mark.parametrize(
    "statements",
    [
        {"jul.csv": JULY[::-1], "aug.csv": AUGUST, "sep.csv": SEPTEMBER},
        {"quarter.csv": QUARTER[::-1]},
    ],
    ids=["one-month", "quarter"],
)
def test_newest_first_statement(run_statements: Runner, statements: dict[str, list[str]]) -> None:
    """Golden: in-reco-2026q2 README 5e. A statement listed newest first, with two lines on 31 July (the
    cheque, then the charges: 5,43,000.00 - 22,420.50 - 590.00 = 5,19,989.50), is the same record: golden
    figures, opening 5,00,000.00, no finding."""
    (ordered,) = run_statements(statements, [list(statements)])
    assert _assert_golden(ordered, statements) == []
    _assert_findings(*ordered[1:])


_OUT, _BACK = _row("20/07/2026", "-500.00", "1000.00"), _row("20/07/2026", "500.00", "1500.00")
_DAY_BEFORE = _row("19/07/2026", "1500.00", "1500.00")


@pytest.mark.parametrize(
    ("statements", "balance", "findings"),
    [
        (
            {"day.csv": [_OUT, _BACK]},
            None,
            [_finding("line_order_not_settled", _at("day.csv", 2, 3))],
        ),
        (
            {"day.csv": [_OUT, _BACK], "again.csv": [_OUT, _BACK]},
            None,
            [
                _finding("line_order_not_settled", _at("day.csv", 2, 3)),
                _finding("repeated_lines", _at("again.csv", 2, 3)),
            ],
        ),
        ({"day.csv": [_BACK, _OUT], "day-before.csv": [_DAY_BEFORE]}, "1500.00", []),
    ],
    ids=["one-statement", "exported-twice", "newest-first-after-a-line-of-the-day-before"],
)
def test_day_that_comes_back_to_its_opening_balance(
    run_statements: Runner,
    statements: dict[str, list[str]],
    balance: str | None,
    findings: list[dict[str, Any]],
) -> None:
    """Golden: in-reco-2026q2 README 5f, 20 July 2026. 500.00 out (balance 1,000.00) and 500.00 back
    (1,500.00), neither booked. Read from the top the day starts at 1,500.00, read from the bottom at
    1,000.00, and both run on: the opening and closing balances are null and the reason is named. A copy
    of the file runs on from the first one too, but the payments are two, not four. Where the day before
    closes at 1,500.00, that settles it: 1,500.00 and 1,500.00, also when the file lists the later line
    first. Source: CLAUDE.md non-negotiable 5."""
    for _, task, files in run_statements(
        statements, [list(statements)], ("2026-07-20", "2026-07-20"), ("again.csv",)
    ):
        _assert_totals(
            task,
            opening_balance_per_bank=balance,
            closing_balance_per_bank=balance,
            bank_net_movement="0.00",
            books_net_movement="0.00",
            missing_in_books_total="0.00",
            unexplained_difference="0.00",
        )
        got = [
            normalise(m, ("category", "amount", "lineage"), files) for m in result_data(task)["mismatches"]
        ]
        want = [
            {
                "category": "missing_in_books",
                "amount": amount,
                "lineage": _at("day.csv", statements["day.csv"].index(row) + 2),
            }
            for amount, row in (("-500.00", _OUT), ("500.00", _BACK))
        ]
        assert as_sorted(got) == as_sorted(want)
        _assert_findings(task, files, *findings)


_PAIR = [
    AUGUST[0],
    AUGUST[1],
    _row("10/08/2026", "-25000.00", "705989.50", "RTGS DR-CAUVERY ELECTRICALS"),
    _row("18/08/2026", "-8765.43", "697224.07"),
    _row("24/08/2026", "45000.00", "742224.07"),
]
_AFTER_PAIR = [
    _row("02/09/2026", "-150000.00", "592224.07"),
    _row("12/09/2026", "35400.00", "627624.07"),
    _row("20/09/2026", "-67890.12", "559733.95"),
]


@pytest.mark.parametrize("overlapping", [False, True], ids=["one-statement-each", "on-two-statements"])
def test_two_equal_payments_of_one_day_are_two_lines(run_statements: Runner, overlapping: bool) -> None:
    """Golden: in-reco-2026q2 README 5g. The bank paid Cauvery Electricals 25,000.00 twice on 10 August
    (balances 7,30,989.50 and 7,05,989.50), so both vouchers have a line and neither is a duplicate: nine
    matches, bank net 84,733.95 - 25,000.00 = 59,733.95. A second statement with all of August changes
    nothing: still two payments, its five lines named."""
    statements = {"jul-aug.csv": JULY + _PAIR, "sep.csv": _AFTER_PAIR}
    if overlapping:
        statements["sep.csv"] = _PAIR + _AFTER_PAIR
    for order, task, files in run_statements(statements):
        _assert_totals(
            task,
            opening_balance_per_bank="500000.00",
            closing_balance_per_bank="559733.95",
            bank_net_movement="59733.95",
            books_net_movement="15923.95",
            duplicate_total="0.00",
            unexplained_difference="0.00",
        )
        data = result_data(task)
        assert data["matched_count"] == 9
        pair = [
            normalise(m, ("lineage",), files)["lineage"]
            for m in data["matched"]
            if m["amount"] == "-25000.00"
        ]
        lines = [r for refs in pair for r in refs]
        copies = {"jul-aug.csv": _at("jul-aug.csv", *range(7, 12)), "sep.csv": _at("sep.csv", *range(2, 7))}
        first = order[0] if overlapping else "jul-aug.csv"
        want = [
            *copies[first][1:3],
            {"file": TALLY, "locator": "voucher:8"},
            {"file": TALLY, "locator": "voucher:9"},
        ]
        assert as_sorted(lines) == as_sorted(want)
        _assert_findings(
            task, files, *([_finding("repeated_lines", copies[order[1]])] if overlapping else [])
        )


def test_break_inside_the_period_is_named(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5h. August was not uploaded: July closes at 5,19,989.50, September
    starts from 6,17,224.07 + 1,50,000.00 = 7,67,224.07, so 2,47,234.57 is missing between 31 July and
    2 September (2,36,000.00 - 25,000.00 - 8,765.43 + 45,000.00). Unknown, and the preparer is told where
    and how much, whichever was uploaded first."""
    for _, task, files in run_statements({"jul.csv": JULY, "sep.csv": SEPTEMBER}):
        _assert_unknown(task)
        gap = _break(
            ("jul.csv", 6, "2026-07-31", "519989.50"),
            ("sep.csv", 2, "2026-09-02", "767224.07"),
            "247234.57",
        )
        _assert_findings(task, files, gap)


_UNPAID = ("missing_in_bank", "-18000.00", "2026-09-29")
_TWICE = ("duplicate", "-25000.00", "2026-08-10")
_SHORT = ("amount_mismatch", "-9000.00", "2026-08-24")


@pytest.mark.parametrize(
    ("statements", "totals", "mismatches", "gap"),
    [
        (
            {"jun.csv": [_row("29/06/2026", "10000.00", "400000.00")], "quarter.csv": QUARTER},
            EXPECTED["totals"],
            [(m["category"], m["amount"], m["book_date"] or m["bank_date"]) for m in EXPECTED["mismatches"]],
            (
                ("jun.csv", 2, "2026-06-29", "400000.00"),
                ("quarter.csv", 2, "2026-07-03", "500000.00"),
                "100000.00",
            ),
        ),
        (
            {"jun.csv": [JUNE_LINE], "aug-sep.csv": AUGUST + SEPTEMBER},
            {
                "opening_balance_per_bank": "519989.50",
                "closing_balance_per_bank": "584733.95",
                "bank_net_movement": "64744.45",
                "timing_difference_total": "0.00",
                "missing_in_books_total": "35400.00",
                "missing_in_bank_total": "2579.50",
                "unexplained_difference": "0.00",
            },
            [
                ("missing_in_bank", "118000.00", "2026-07-03"),
                ("missing_in_bank", "-45000.00", "2026-07-07"),
                ("missing_in_bank", "-30000.00", "2026-07-15"),
                ("missing_in_bank", "-22420.50", "2026-07-28"),
                ("missing_in_books", "35400.00", "2026-09-12"),
                *(_TWICE, _SHORT, _UNPAID),
            ],
            (
                ("jun.csv", 2, "2026-06-29", "500000.00"),
                ("aug-sep.csv", 2, "2026-08-05", "519989.50"),
                "19989.50",
            ),
        ),
        (
            {"jul-aug.csv": JULY + AUGUST, "oct.csv": [OCTOBER_LINE]},
            {
                "opening_balance_per_bank": "500000.00",
                "closing_balance_per_bank": "767224.07",
                "bank_net_movement": "267224.07",
                "timing_difference_total": "-22420.50",
                "missing_in_books_total": "-590.00",
                "missing_in_bank_total": "-235890.12",
                "unexplained_difference": "0.00",
            },
            [
                ("timing_difference", "-22420.50", "2026-07-28"),
                ("missing_in_books", "-590.00", "2026-07-31"),
                ("missing_in_bank", "-150000.00", "2026-09-02"),
                ("missing_in_bank", "-67890.12", "2026-09-20"),
                *(_TWICE, _SHORT, _UNPAID),
            ],
            (
                ("jul-aug.csv", 10, "2026-08-24", "767224.07"),
                ("oct.csv", 2, "2026-10-05", "584733.95"),
                "-182490.12",
            ),
        ),
    ],
    ids=["june-incomplete", "july-not-uploaded", "september-not-uploaded"],
)
def test_gap_at_the_edge_of_the_period_is_flagged(
    run_statements: Runner,
    statements: dict[str, list[str]],
    totals: dict[str, str],
    mismatches: list[tuple[str, str, str]],
    gap: tuple[Any, Any, str],
) -> None:
    """Golden: in-reco-2026q2 README 5i. The nearest line before (after) the period does not run on to the
    first (last) one in it: a line of June closing at 4,00,000.00 where July starts from 5,00,000.00; or no
    July statement; or no September one. The figures are those of the lines that are there, and the finding
    names both lines and what is missing between them, or the vouchers of a month that nobody uploaded
    would only look unpaid. Source: CLAUDE.md non-negotiable 5."""
    ((_, task, files),) = run_statements(statements, [list(statements)])
    _assert_totals(task, **totals)
    assert _listed(task) == sorted(mismatches)
    _assert_findings(task, files, _break(*gap))


_DOUBT = {
    "to-20.csv": [_row("19/07/2026", "10000.00", "10000.00"), _row("20/07/2026", "-500.00", "9500.00")],
    "credit.csv": [_row("20/07/2026", "500.00", "10000.00")],
    "from-20.csv": [_row("20/07/2026", "-500.00", "9500.00"), _row("20/07/2026", "-200.00", "9300.00")],
}
_WHOLE = [
    *_DOUBT["to-20.csv"],
    *_DOUBT["credit.csv"],
    *_DOUBT["from-20.csv"],
    _row("21/07/2026", "700.00", "10000.00"),
    _row("22/07/2026", "-50.00", "9950.00"),
]


def test_repeat_that_no_balance_settles_is_unknown(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5j. 20 July: 500.00 charged (9,500.00), given back (10,000.00), charged
    again (9,500.00), then 200.00 (9,300.00), exported in three pieces. The first and the last piece both
    have -500.00 to 9,500.00, so they look like an overlap, but the credit fits between them, so they can be
    two charges. That is not one line for certain (the user's decision of 2026-12-26 for Australia): unknown,
    and the finding names the line on both."""
    days = ("2026-07-20", "2026-07-21")
    doubt = _finding("repeat_not_settled", [*_at("to-20.csv", 3), *_at("from-20.csv", 2)])
    for _, task, files in run_statements(_DOUBT, [list(_DOUBT), list(_DOUBT)[::-1]], days):
        _assert_unknown(task)
        _assert_findings(task, files, doubt)


def test_statement_that_covers_the_days_settles_a_repeat(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5j. The way out of the case above without withdrawing anything: the
    statement of 19-22 July, uploaded last or first, which has a line on each side of the period of
    20-21 July. Four lines on 20 July and one on the 21st, bank net
    -500.00 + 500.00 - 500.00 - 200.00 + 700.00 = 0.00, from 10,000.00 to 10,000.00."""
    statements = {**_DOUBT, "whole.csv": _WHOLE}
    names = list(statements)
    pieces = [*_at("to-20.csv", 3), *_at("credit.csv", 2), *_at("from-20.csv", 2, 3)]
    for order, task, files in run_statements(statements, [names, names[::-1]], ("2026-07-20", "2026-07-21")):
        _assert_totals(
            task,
            opening_balance_per_bank="10000.00",
            closing_balance_per_bank="10000.00",
            bank_net_movement="0.00",
            unexplained_difference="0.00",
        )
        amounts = ("-500.00", "500.00", "-500.00", "-200.00", "700.00")
        assert sorted(a for _, a, _ in _listed(task)) == sorted(amounts)
        copies = pieces if order[0] == "whole.csv" else _at("whole.csv", 3, 4, 5, 6)
        _assert_findings(task, files, _finding("repeated_lines", copies))


def test_copy_that_lacks_a_line_in_the_middle_is_unknown(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5k. The quarter, and an export of August without the payment of
    10 August (a filter, or a line the bank added later). Its lines are neither the end of one statement and
    the start of the other nor one lying whole inside the other, and its own balances do not run on: unknown,
    nothing counted twice, and a finding points at the odd file. Which break is named is not ruled here
    (see "Not detectable" in the Australian contract)."""
    statements = {"quarter.csv": QUARTER, "short.csv": [AUGUST[0], *AUGUST[2:]]}
    for _, task, files in run_statements(statements):
        _assert_unknown(task)
        found = result_data(task).get("statement_findings") or []
        cited = [r for f in found for r in normalise(f, ("lineage",), files)["lineage"]]
        assert {f["finding"] for f in found} <= {"balances_do_not_run_on", "repeat_not_settled"}
        assert "short.csv" in {r["file"] for r in cited}, task["summary"]


_AUGUST_OPENING = _row("01/08/2026", "", "519989.50", "OPENING BALANCE")


@pytest.mark.parametrize(
    "rows", [JULY, [*JULY, _AUGUST_OPENING]], ids=["july-only", "opening-balance-row-only"]
)
def test_month_without_a_statement_line_is_named(run_statements: Runner, rows: list[str]) -> None:
    """Golden: in-reco-2026q2 README 5l (August 2026, and no line of August). A quiet month and a missing
    statement look the same: unknown with ``no_line_in_period``. An opening balance row of 1 August is no
    line, so it does not make the month one without movement."""
    ((_, task, files),) = run_statements({"jul.csv": rows}, period=("2026-08-01", "2026-08-31"))
    _assert_unknown(task)
    _assert_findings(task, files, _finding("no_line_in_period", []))


def test_opening_and_closing_balance_rows_are_no_lines(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5m. The quarter's export, and August's own with an opening balance row
    of 1 August (5,19,989.50) and a closing one of 31 August (7,67,224.07). The rows are neither payments nor
    entries missing in the books, and do not hide that August's four lines are those of the quarter: golden
    figures, and only lines are named as repeated."""
    closing = _row("31/08/2026", "0.00", "767224.07", "CLOSING BALANCE")
    statements = {"quarter.csv": QUARTER, "aug.csv": [_AUGUST_OPENING, *AUGUST, closing]}
    for ordered in run_statements(statements):
        copies = _assert_golden(ordered, statements)
        _assert_findings(*ordered[1:], _finding("repeated_lines", copies))


def test_opening_balance_row_that_does_not_lead_to_the_first_line_is_a_break(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5n, August 2026. The file says it opens at 5,19,989.50, but its first
    line starts from 7,30,989.50 + 25,000.00 = 7,55,989.50: the deposit of 5 August, 2,36,000.00, is not in
    it. Unknown, and the row and the line are named. Source: CLAUDE.md non-negotiable 5."""
    statements = {"aug.csv": [_AUGUST_OPENING, *AUGUST[1:]]}
    ((_, task, files),) = run_statements(statements, period=("2026-08-01", "2026-08-31"))
    _assert_unknown(task)
    gap = _break(
        ("aug.csv", 2, "2026-08-01", "519989.50"), ("aug.csv", 3, "2026-08-10", "755989.50"), "236000.00"
    )
    _assert_findings(task, files, gap)


def test_line_without_a_closing_balance_makes_the_statement_unreadable(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5o. India's layout states a Closing Balance on every line. With the one
    of 10 August blank the statement cannot be read, and the run is unknown and names that document.
    Source: CLAUDE.md non-negotiable 5."""
    blank = [AUGUST[0], AUGUST[1].rsplit(",", 1)[0] + ",", *AUGUST[2:]]
    ((_, task, files),) = run_statements({"quarter.csv": [*JULY, *blank, *SEPTEMBER]})
    assert task["outcome"] == "unknown", task["summary"]
    ids = [d for d, name in files.items() if name == "quarter.csv"]
    assert (task["result"] or {}).get("missing") == [f"document:{ids[0]}"]


# -- a statement of one day and its own balance rows (ISS-0108) --------------------------------------


def _balance(day: str, balance: str, zero: str = "") -> str:
    """A row that moves nothing, with both amounts blank, or 0.00 as deposit if ``zero``."""
    return _row(day, zero, balance, "BALANCE")


# 20 July: +500.00 (1,500.00), -500.00 (1,000.00); read from the bottom, the -500.00 comes first.
_IN_OUT = [_BACK, _OUT]
_DAY_PERIOD = ("2026-07-20", "2026-07-20")
_NOTHING_MOVED = {
    "bank_net_movement": "0.00",
    "missing_in_books_total": "0.00",
    "unexplained_difference": "0.00",
}


def test_balance_rows_settle_the_order_of_their_own_day(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5p, 20 July 2026; each file alone, for a client of its own. Source: the
    user's decision of 2026-12-31 on ISS-0108. 500.00 in and out again run on from 1,000.00 as listed and from
    1,500.00 from the bottom. The file's own balance rows say which: both, only the one before the lines (of the
    day or of the day before), only the one after them, or both of other days; in a file that is listed oldest or
    newest first. The day opens and closes at what they say, and there is nothing to report."""
    twentieth = "20/07/2026"
    files = {
        "both.csv": ([_balance(twentieth, "1000.00"), *_IN_OUT, _balance(twentieth, "1000.00", "0.00")], "1000.00"),
        "both-from-1500.csv": ([_balance(twentieth, "1500.00"), *_IN_OUT, _balance(twentieth, "1500.00")], "1500.00"),
        "opening-only.csv": ([_balance(twentieth, "1500.00"), *_IN_OUT], "1500.00"),
        "closing-only.csv": ([*_IN_OUT, _balance(twentieth, "1000.00")], "1000.00"),
        "day-before.csv": ([_balance("19/07/2026", "1500.00"), *_IN_OUT], "1500.00"),
        "newest-first.csv": ([_OUT, _BACK, _balance("19/07/2026", "1000.00")], "1000.00"),
        "whole-month.csv": ([_balance("01/07/2026", "1500.00"), *_IN_OUT, _balance("31/07/2026", "1500.00")], "1500.00"),
    }  # fmt: skip
    statements = {name: rows for name, (rows, _) in files.items()}
    for (name,), task, ids in run_statements(statements, [[name] for name in files], _DAY_PERIOD):
        balance = files[name][1]
        _assert_totals(
            task, opening_balance_per_bank=balance, closing_balance_per_bank=balance, **_NOTHING_MOVED
        )
        assert result_data(task)["bank_line_count"] == 2, name
        _assert_findings(task, ids)


def test_balance_row_that_may_mislead_settles_nothing(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5q, 20 July 2026. Source: CLAUDE.md non-negotiable 5. The same two lines, with
    a row that would fit one order only but may be the balance of another time or place: alone and of the day
    after (as if the payment that came back was taken again on the 21st), alone and of the first of the month, between the
    two lines, or in another file. Both balances stay null, and ``line_order_not_settled`` names the lines. These
    files are read as they were before."""
    files = {
        "day-after.csv": ([*_IN_OUT, _balance("21/07/2026", "1500.00")], (2, 3)),
        "first-of-month.csv": ([_balance("01/07/2026", "1500.00"), *_IN_OUT], (3, 4)),
        "between.csv": ([_BACK, _balance("20/07/2026", "1500.00"), _OUT], (2, 4)),
        "no-row.csv": (_IN_OUT, (2, 3)),
    }
    statements = {name: rows for name, (rows, _) in files.items()}
    statements["row-only.csv"] = [_balance("20/07/2026", "1500.00")]
    orders = [["day-after.csv"], ["first-of-month.csv"], ["between.csv"], ["row-only.csv", "no-row.csv"]]
    for order, task, ids in run_statements(statements, orders, _DAY_PERIOD):
        _assert_totals(task, opening_balance_per_bank=None, closing_balance_per_bank=None, **_NOTHING_MOVED)
        _assert_findings(task, ids, _finding("line_order_not_settled", _at(order[-1], *files[order[-1]][1])))


def test_balance_rows_that_fit_neither_order_are_a_break(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5r, 20 July 2026. Source: CLAUDE.md non-negotiable 5. The file opens at
    1,000.00 and closes at 1,500.00, but its two lines net to nil: 500.00 is not in it. Unknown, as before, with
    a break beside one of the two rows (either may be the one)."""
    rows = [_balance("20/07/2026", "1000.00"), *_IN_OUT, _balance("20/07/2026", "1500.00")]
    ((_, task, _),) = run_statements({"day.csv": rows}, period=_DAY_PERIOD)
    _assert_unknown(task)
    (found,) = result_data(task)["statement_findings"]
    assert found["finding"] == "balances_do_not_run_on"
    assert {"line:2", "line:5"} & {ref["locator"] for ref in found["lineage"]}
    assert found["difference"] in ("500.00", "-500.00")


_FROM_1000 = [_balance("20/07/2026", "1000.00"), *_IN_OUT, _balance("20/07/2026", "1000.00")]


@pytest.mark.parametrize(
    ("statements", "opening", "net", "copies"),
    [
        (
            {
                "morning.csv": [_row("20/07/2026", "-200.00", "1500.00"), _OUT, _BACK],
                "from-1000.csv": _FROM_1000,
            },
            "1700.00",
            "-700.00",
            {"morning.csv": (4,), "from-1000.csv": (3,)},
        ),
        (
            {"no-rows.csv": _IN_OUT, "from-1000.csv": _FROM_1000},
            "1000.00",
            "0.00",
            {"no-rows.csv": (2, 3), "from-1000.csv": (3, 4)},
        ),
    ],
    ids=["a-payment-more", "a-copy-without-the-rows"],
)
def test_one_day_statement_is_not_read_against_its_opening_balance(
    run_statements: Runner,
    statements: dict[str, list[str]],
    opening: str,
    net: str,
    copies: dict[str, tuple[int, ...]],
) -> None:
    """Golden: in-reco-2026q2 README 5s, 20 July 2026, in either upload order. Source: the user's decision of
    2026-12-31 on ISS-0108. (1) 200.00 and 500.00 out, 500.00 back, 500.00 out, in two files that share the
    500.00 that came back. Read from the bottom the second file would be the last two lines of the first,
    and the last payment lost; its rows say that it starts at 1,000.00. Four lines, 1,700.00 to 1,000.00, net
    -700.00. (2) The day with its rows, and the same two lines saved without them: what the rows settle holds for the
    copy too, also when the copy came first."""
    for order, task, files in run_statements(statements, period=_DAY_PERIOD):
        _assert_totals(
            task,
            opening_balance_per_bank=opening,
            closing_balance_per_bank="1000.00",
            bank_net_movement=net,
            missing_in_books_total=net,
        )
        assert result_data(task)["bank_line_count"] == (4 if net == "-700.00" else 2)
        _assert_findings(task, files, _finding("repeated_lines", _at(order[1], *copies[order[1]])))


def test_missing_month_beside_a_day_that_its_balance_rows_settle_is_named(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5t, June to August 2026. Source: the user's decision of 2026-12-31 on
    ISS-0108 and CLAUDE.md non-negotiable 5. 30 June opens and closes at 1,000.00, by its own rows. July, net
    +500.00, was not uploaded, and August starts from 1,500.00, which 30 June read from the bottom would lead to.
    Unknown, and both lines and the 500.00 are named."""
    june = [
        _balance("30/06/2026", "1000.00"),
        _row("30/06/2026", "500.00", "1500.00"),
        _row("30/06/2026", "-500.00", "1000.00"),
        _balance("30/06/2026", "1000.00"),
    ]
    statements = {"june.csv": june, "august.csv": [_row("05/08/2026", "200.00", "1700.00")]}
    gap = _break(
        ("june.csv", 4, "2026-06-30", "1000.00"), ("august.csv", 2, "2026-08-05", "1500.00"), "500.00"
    )
    for _, task, files in run_statements(statements, period=("2026-06-01", "2026-08-31")):
        _assert_unknown(task)
        _assert_findings(task, files, gap)


def test_another_file_does_not_overrule_the_balance_rows_of_a_day(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5x, 6 to 20 July 2026. Source: CLAUDE.md non-negotiable 5. A file of one day has
    +500.00 (1,500.00) and -500.00 (1,000.00), and ends with a row of 21 July, 1,000.00. (1) The file of 10 July ends with
    1,500.00, from which the lines run on the other way round: then the day ends with 1,500.00, but the file's own row says
    1,000.00. Neither is given. (2) The same with a file of the same day that begins with 1,500.00. (3) A file that has the
    two lines and the days around them shows their order, and that the row was the balance of another time: 1,500.00.
    (4) A row before the lines says 2,800.00, and the file of 6 July leads to 2,300.00. (5) A row between the two lines
    may only repeat the one above it: it speaks against no order, and the file of 10 July settles the day, as before."""
    lines = [_row("20/07/2026", "500.00", "1500.00"), _row("20/07/2026", "-500.00", "1000.00")]
    statements = {
        "10-jul.csv": [_row("10/07/2026", "100.00", "1500.00")],
        "20-jul.csv": [*lines, _balance("21/07/2026", "1000.00")],
        "more.csv": [_row("20/07/2026", "70.00", "1570.00")],
        "around.csv": [
            _row("10/07/2026", "100.00", "1500.00"),
            *lines[::-1],
            _row("21/07/2026", "-500.00", "1000.00"),
        ],
        "6-jul.csv": [
            _row("06/07/2026", "500.00", "2800.00"),
            _row("06/07/2026", "-500.00", "2300.00"),
            _balance("06/07/2026", "2300.00"),
        ],
        "row-before.csv": [
            _balance("08/07/2026", "2800.00"),
            _row("10/07/2026", "-500.00", "2300.00"),
            _row("10/07/2026", "500.00", "2800.00"),
        ],
        "row-between.csv": [lines[0], _balance("20/07/2026", "1500.00"), lines[1]],
    }

    def doubt(*refs: dict[str, str]) -> list[dict[str, Any]]:
        return [_finding("line_order_not_settled", list(refs))]

    day = _at("20-jul.csv", 2, 3)
    again = [_finding("repeated_lines", _at("around.csv", 2, 3, 4))]
    cases: dict[tuple[str, ...], tuple[str, str | None, str, list[dict[str, Any]]]] = {
        ("10-jul.csv", "20-jul.csv"): ("1400.00", None, "100.00", doubt(*day)),
        ("more.csv", "20-jul.csv", "10-jul.csv"): (
            "1400.00",
            None,
            "170.00",
            doubt(*day, *_at("more.csv", 2)),
        ),
        ("10-jul.csv", "20-jul.csv", "around.csv"): ("1400.00", "1500.00", "100.00", again),
        ("row-before.csv", "6-jul.csv"): ("2300.00", None, "0.00", doubt(*_at("row-before.csv", 3, 4))),
        ("10-jul.csv", "row-between.csv"): ("1400.00", "1500.00", "100.00", []),
    }
    for order, task, files in run_statements(statements, cases, ("2026-07-06", "2026-07-20")):
        opening, closing, net, findings = cases[order]
        _assert_totals(
            task,
            opening_balance_per_bank=opening,
            closing_balance_per_bank=closing,
            bank_net_movement=net,
            unexplained_difference="0.00",
        )
        _assert_findings(task, files, *findings)


# -- what the days around show of the order of a day (ISS-0157) --------------------------------------

_JULY_PERIOD = ("2026-07-01", "2026-07-31")


def test_a_day_that_lacks_a_statement_settles_nothing_beside_it(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5u and 5v, July 2026, every file of one day. Source: CLAUDE.md non-negotiable 5.
    31 July has -10.00 (100.00) and +10.00 (110.00), the later one first in its file. Of 1 August there are the first line,
    +10.00 (120.00), and the last one, +5.00 (105.00), but not the -20.00 (100.00) between them. So 1 August began with
    110.00 or, if the +5.00 came first, with 100.00, and 31 July can end with either: both balances are null. With
    the missing file they are 110.00. And two days of July that run on with each other, beside 30 June, of which a
    file is missing: nothing is missing in July, so the run is ok and has both balances."""
    statements = {
        "31-jul.csv": [_row("31/07/2026", "10.00", "110.00"), _row("31/07/2026", "-10.00", "100.00")],
        "aug-first.csv": [_row("01/08/2026", "10.00", "120.00")],
        "aug-between.csv": [_row("01/08/2026", "-20.00", "100.00")],
        "aug-last.csv": [_row("01/08/2026", "5.00", "105.00")],
        "jun-first.csv": [_row("30/06/2026", "-1.00", "102.00")],
        "jun-last.csv": [_row("30/06/2026", "1.00", "104.00")],
        "1-jul.csv": [_row("01/07/2026", "-2.00", "102.00"), _row("01/07/2026", "2.00", "104.00")],
        "2-jul.csv": [_row("02/07/2026", "2.00", "106.00"), _row("02/07/2026", "-1.00", "105.00")],
    }
    doubt = _finding("line_order_not_settled", _at("31-jul.csv", 2, 3))
    august = ("aug-first.csv", "aug-last.csv")
    cases: dict[tuple[str, ...], tuple[str | None, str | None, str, list[dict[str, Any]]]] = {
        ("31-jul.csv", *august): (None, None, "0.00", [doubt]),
        (*august, "aug-between.csv", "31-jul.csv"): ("110.00", "110.00", "0.00", []),
        ("jun-last.csv", "jun-first.csv", "1-jul.csv", "2-jul.csv"): ("104.00", "105.00", "1.00", []),
    }
    for order, task, files in run_statements(statements, cases, _JULY_PERIOD):
        opening, closing, net, findings = cases[order]
        _assert_totals(
            task,
            opening_balance_per_bank=opening,
            closing_balance_per_bank=closing,
            bank_net_movement=net,
            unexplained_difference="0.00",
        )
        _assert_findings(task, files, *findings)


def test_two_days_that_contradict_each_other_settle_nothing_between_them(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5w, July 2026. Source: CLAUDE.md non-negotiable 5. 30 July ends with 80.00. 31 July has
    -20.00 (80.00) and +20.00 (100.00), and 1 August begins with 100.00. So 31 July ended with 80.00, if what is missing
    came after it, or with 100.00, if it came before. The break is named after 31 July and the run is ok, as it was;
    the closing balance is null, and ``line_order_not_settled`` stands beside the break. Where 1 August begins with
    500.00, which neither order leads to, the day before is enough: 80.00, and the break alone."""
    statements = {
        "30-jul.csv": [_row("30/07/2026", "-5.00", "80.00")],
        "31-jul.csv": [_row("31/07/2026", "-20.00", "80.00"), _row("31/07/2026", "20.00", "100.00")],
        "aug-100.csv": [_row("01/08/2026", "10.00", "110.00")],
        "aug-500.csv": [_row("01/08/2026", "10.00", "510.00")],
    }
    doubt = _finding("line_order_not_settled", _at("31-jul.csv", 2, 3))
    cases: dict[tuple[str, ...], tuple[str | None, str, str, list[dict[str, Any]]]] = {
        ("30-jul.csv", "31-jul.csv", "aug-100.csv"): (None, "100.00", "20.00", [doubt]),
        ("aug-500.csv", "31-jul.csv", "30-jul.csv"): ("80.00", "500.00", "420.00", []),
    }
    for order, task, files in run_statements(statements, cases, _JULY_PERIOD):
        closing, after, missing, findings = cases[order]
        _assert_totals(
            task,
            opening_balance_per_bank="85.00",
            closing_balance_per_bank=closing,
            bank_net_movement="-5.00",
            unexplained_difference="0.00",
        )
        august = next(name for name in order if name.startswith("aug"))
        gap = _break(("31-jul.csv", 2, "2026-07-31", "80.00"), (august, 2, "2026-08-01", after), missing)
        _assert_findings(task, files, gap, *findings)


# -- a stray quotation mark (ISS-0146) ---------------------------------------------------------------


def _ditto(rows: list[str], column: int, *lines: int) -> list[str]:
    """The statement with a ditto mark in this column of these lines of the file (the header is line 1)."""
    cells = [row.split(",") for row in rows]
    for n in lines:
        cells[n - 2][column] = '"'
    return [",".join(row) for row in cells]


def test_a_stray_quotation_mark_never_hides_a_bank_line(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5y, July 2026. Sources: CLAUDE.md non-negotiable 5; RFC 4180, section 2, items 5 to 7. A mark
    at the start of a cell opens it, and all up to the next mark is its text. With a ditto mark on the first two lines, 1,18,000.00
    is part of a narration: four lines are left, the run was ok, and the month opened at 6,18,000.00. The statement cannot be
    read, and the line where the cell begins is named: for marks in the narration, in the reference (after a narration that rightly
    takes two lines, and beside a right statement) and in the value date of two later lines, and for a name with a
    mark before it and another name with one after it, in a file with blanks around its cells."""
    name = JULY[0].split(",")[1]
    two_lines = [JULY[0].replace(name, '"NEFT CR\nTUNGABHADRA BUILDERS"'), *JULY[1:]]
    wide = [[f" {cell} " for cell in row.split(",")] for row in JULY]
    wide[0][1], wide[1][1] = f'"{wide[0][1]}', f'{wide[1][1]}"'
    statements = {
        "narration.csv": _ditto(JULY, 1, 2, 3),
        "reference.csv": _ditto(two_lines, 2, 2, 6),
        "value-date.csv": _ditto(JULY, 3, 3, 4),
        "name.csv": [",".join(row) for row in wide],
        "aug.csv": AUGUST,
    }
    begins = {"narration.csv": 2, "reference.csv": 3, "value-date.csv": 3, "name.csv": 2}
    orders = [["narration.csv"], ["aug.csv", "reference.csv"], ["value-date.csv"], ["name.csv"]]
    for order, task, files in run_statements(statements, orders, _JULY_PERIOD, crlf=("name.csv",)):
        assert task["outcome"] == "unknown", (order, task["summary"])
        result, marked = task["result"] or {}, order[-1]
        assert result.get("missing") == [f"document:{d}" for d, n in files.items() if n == marked], order
        assert {"matched", "mismatches", "totals"} & set(result.get("data") or {}) == set(), order
        assert re.search(rf"\bline {begins[marked]}\b", task["summary"]), (order, task["summary"])


def test_a_narration_over_several_lines_is_read_as_before(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 5z: section 1 exactly. Source: RFC 4180, section 2, items 6 and 7. A bank or a spreadsheet writes
    a long narration over several lines of one cell, and there may be invoices with their dates and amounts in it, an address of
    which parts are empty, and names in marks that are written twice. An amount in the Indian grouping falls into three pieces between commas, like the end of a line of
    the statement; with a date on the next line it must not be taken for one. Each payment is cited on the line where it begins."""
    texts = [
        "NEFT CR\nINV 0712, 1,18,250.00\n07/07/2026, INV 0713, LESS 250.00",
        "03/07/2026, ADVANCE, 1,00,000.00\n07/07/2026, REST, 45,000.00",
        'CHQ PAID\r\n""ZZZ STEEL"" TRADERS, HOSUR,,,\r\n15/07/2026',
        "RENT RS 30000.00\r01/07/2026, 31/07/2026",
    ]
    rows, lines = [], []  # the rows of the file, and the golden row on the line of the file where it begins
    for row, text in zip(QUARTER, cycle(texts), strict=False):
        day, _, rest = row.split(",", 2)
        rows.append(f'{day},"{text}",{rest}')
        lines += [row, *[""] * (len(text.splitlines()) - 1)]
    ((order, task, files),) = run_statements({"quarter.csv": rows}, crlf=("quarter.csv",))
    _assert_golden((order, task, files), {"quarter.csv": lines})
    _assert_findings(task, files)


# -- two exports of the same books (ISS-0147) --------------------------------------------------------

_STATEMENTS = dict(zip(BANK, (JULY, AUGUST, SEPTEMBER), strict=True))
_TOP, *_VOUCHERS = re.split(r"(?=   <TALLYMESSAGE>)", document_bytes(DATASET, TALLY).decode())
_VOUCHERS[-1], _END = _VOUCHERS[-1].split("  </DATA>", 1)
_ALL = list(range(1, 15))  # the golden vouchers: 1 is of 25 June, 6 a journal without the bank
_JULY_VOUCHERS = [2, 3, 4, 5, 6]


def _guid(n: int) -> str:
    """The GUID of the n-th golden voucher, as Tally makes them: 36 characters for the company, then the voucher."""
    return f"00000000-0000-4000-8000-000000000147-{n:08x}"


def _books(
    vouchers: Iterable[int], *changes: tuple[int, str, str], guid: Callable[[int], str] | None = None
) -> bytes:
    """An export with these golden vouchers, in this order, with ``changes`` (voucher, old text, new text)."""
    parts = []
    for n in vouchers:
        text = _VOUCHERS[n - 1]
        for _, old, new in (c for c in changes if c[0] == n):
            assert old in text, (n, old)
            text = text.replace(old, new)
        if guid is not None:
            text = text.replace("     <DATE>", f"     <GUID>{guid(n)}</GUID>\n     <DATE>")
        parts.append(text)
    return "".join([_TOP, *parts, "  </DATA>", _END]).encode()


def _voucher(name: str, n: int) -> dict[str, str]:
    return {"file": name, "locator": f"voucher:{n}"}


def _assert_golden_books(ordered: Ordered, exports: dict[str, list[int]]) -> list[dict[str, str]]:
    """The golden result, each voucher cited where the first uploaded export that has it has it (``exports``: the
    golden vouchers on each). Returns where the other copies of those of the period are."""
    order, task, files = ordered
    cited, copies = {}, []
    for n in _ALL:
        places = [_voucher(f, exports[f].index(n) + 1) for f in order if n in exports.get(f, [])]
        cited[canonical(_voucher(TALLY, n))] = places[0]
        copies += places[1:] if n not in (1, 6) else []
    _assert_golden_at(order, task, files, cited)
    return copies


def _assert_book_findings(task: dict[str, Any], files: dict[str, str], *want: dict[str, Any]) -> None:
    """``data.book_findings`` is exactly ``want``, and the summary points at it if there is anything."""
    _assert_findings(task, files, *want, key="book_findings")
    assert ("book_findings" in task["summary"]) == bool(want), task["summary"]


def test_the_same_books_exported_twice_count_once(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 9a to 9c: section 1 exactly, and the copies are named. Sources: CLAUDE.md non-negotiable 4;
    https://help.tallysolutions.com/docs/faqs/faq/faq-import-and-export.htm, section 20 (the GUID of a voucher) and section 3 (programs that
    give all their vouchers one ID). The golden export, which has no GUIDs, with other line ends and once more with GUIDs; July's
    export and later the quarter's, in either order, when Tally had numbered the payments anew and a narration was changed; and
    the export of a program that gives all vouchers one GUID and no number. In the last one the two payments to Cauvery Electricals
    are alike in everything, and the books have both."""
    payments = {3: 46, 4: 47, 5: 48, 8: 49, 9: 50, 10: 51, 12: 52, 13: 53, 14: 54}
    anew = [(n, f">{v}</VOUCHERNUMBER>", f">{v + 1}</VOUCHERNUMBER>") for n, v in payments.items()]
    program = re.sub(rb" *<VOUCHERNUMBER>\d+</VOUCHERNUMBER>\n", b"", _books(_ALL, guid=lambda _: _guid(1)))
    exports = {
        "golden.xml": _books(_ALL),
        "line-ends.xml": _books(_ALL).replace(b"\n", b"\r\n"),
        "guids.xml": _books(_ALL, guid=_guid),
        "july.xml": _books(_JULY_VOUCHERS, guid=_guid),
        "quarter.xml": _books(_ALL, *anew, (4, "Office rent for July 2026", "Rent of July"), guid=_guid),
        "program.xml": program,
        "program-again.xml": program.replace(b"\n", b"\r\n"),
    }
    orders = [
        ["golden.xml", "line-ends.xml", "guids.xml"],
        ["july.xml", "quarter.xml"],
        ["quarter.xml", "july.xml"],
        ["program.xml", "program-again.xml"],
    ]
    vouchers = dict.fromkeys(exports, _ALL) | {"july.xml": _JULY_VOUCHERS}
    for ordered in run_statements(_STATEMENTS, [[*BANK, *order] for order in orders], exports=exports):
        copies = _assert_golden_books(ordered, vouchers)
        _assert_book_findings(*ordered[1:], _finding("repeated_vouchers", copies))


def test_two_vouchers_that_look_alike_on_two_exports_are_two(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 9d: section 1 exactly. Source: CLAUDE.md non-negotiable 4. The second payment of 25,000.00 to Cauvery
    Electricals is on an export of its own. It is alike in everything but the number; and, with GUIDs, in the number too. Both are in the
    books, the bank paid one, and the other one is the ``duplicate`` that it is today. Nothing is set aside."""
    others = [n for n in _ALL if n != 9]
    same_number = (9, ">50</VOUCHERNUMBER>", ">49</VOUCHERNUMBER>")
    exports = {
        "books.xml": _books(others),
        "second.xml": _books([9]),
        "books-guids.xml": _books(others, guid=_guid),
        "second-guid.xml": _books([9], same_number, guid=_guid),
    }
    vouchers = {name: others if name.startswith("books") else [9] for name in exports}
    orders = [[*BANK, "books.xml", "second.xml"], [*BANK, "books-guids.xml", "second-guid.xml"]]
    for ordered in run_statements(_STATEMENTS, orders, exports=exports):
        assert _assert_golden_books(ordered, vouchers) == []
        _assert_book_findings(*ordered[1:])


def test_two_exports_that_do_not_say_the_same_are_unknown(run_statements: Runner) -> None:
    """Golden: in-reco-2026q2 README 9e to 9h. Source: CLAUDE.md non-negotiable 5; the user's decision of 2026-12-31 for registers. The rent
    of July is 30,000.00 on one export and 31,000.00 on the other; the payment that was entered twice is cancelled, and the
    books are exported again, beside July's export, which fits with both and is not named; the last cheque is dated 29 September or 1 October;
    and an export has the cheque of 25 June and the journal of 31 July, but not what the bank paid and received between them: the only voucher in
    common is of June. Each time a person decides. For August the first two agree, so that run has its figures."""
    exports = {
        "july.xml": _books(_JULY_VOUCHERS, guid=_guid),
        "rent.xml": _books(_ALL, (4, "30000.00", "31000.00"), guid=_guid),
        "twice.xml": _books(_ALL),
        "cancelled.xml": _books([n for n in _ALL if n != 9]),
        "september.xml": _books(_ALL, guid=_guid),
        "october.xml": _books(_ALL, (14, "20260929", "20261001"), guid=_guid),
        "early.xml": _books([1, 6]),
    }
    lacks, differs = "not_on_every_export", "voucher_differs"
    # the exports as uploaded: those that do not fit, the finding and its lineage
    cases: dict[tuple[str, ...], tuple[tuple[str, ...], str, list[dict[str, str]]]] = {
        ("july.xml", "rent.xml"): (
            ("july.xml", "rent.xml"),
            differs,
            [_voucher("july.xml", 3), _voucher("rent.xml", 4)],
        ),
        ("twice.xml", "july.xml", "cancelled.xml"): (
            ("twice.xml", "cancelled.xml"),
            lacks,
            [_voucher("twice.xml", 9)],
        ),
        ("cancelled.xml", "twice.xml"): (
            ("cancelled.xml", "twice.xml"),
            lacks,
            [_voucher("twice.xml", 9)],
        ),
        ("september.xml", "october.xml"): (
            ("september.xml", "october.xml"),
            differs,
            [_voucher("september.xml", 14), _voucher("october.xml", 14)],
        ),
        ("early.xml", "september.xml"): (
            ("early.xml", "september.xml"),
            lacks,
            [_voucher("september.xml", n) for n in (2, 3, 4, 5)],
        ),
    }
    august = (*BANK, "rent.xml", "july.xml")
    *ran, (_, task_of_august, files_of_august) = run_statements(
        _STATEMENTS,
        [*((*BANK, *names) for names in cases), august],
        exports=exports,
        periods={august: ("2026-08-01", "2026-08-31")},
    )
    for (_, task, files), (names, (wrong, finding, lineage)) in zip(ran, cases.items(), strict=True):
        assert task["outcome"] == "unknown", (names, task["summary"])
        result = task["result"] or {}
        ids = {name: document_id for document_id, name in files.items()}
        assert result.get("missing") == [f"document:{ids[name]}" for name in wrong], names
        assert {"matched", "mismatches", "totals"} & set(result.get("data") or {}) == set(), names
        _assert_book_findings(task, files, _finding(finding, lineage))
        for text in (task["summary"], *(f["suggested_fix"] for f in result["data"]["book_findings"])):
            says_how_to_withdraw(text)
    _assert_totals(
        task_of_august,
        opening_balance_per_bank="519989.50",
        closing_balance_per_bank="767224.07",
        bank_net_movement="247234.57",
        books_net_movement="231234.57",
        duplicate_total="-25000.00",
        amount_mismatch_total="-9000.00",
        unexplained_difference="0.00",
    )
    _assert_book_findings(task_of_august, files_of_august)
