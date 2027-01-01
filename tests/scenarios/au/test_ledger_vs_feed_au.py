"""Xero ledger vs bank feed vs bank statement (M2, Australia), to the cent.

Golden: au-reco-2026q1 (documents/bank_statement_2026q1.csv, sim/xero.json,
expected/ledger_vs_feed.json; arithmetic in the README). Sources: CLAUDE.md "Agents" (Reconcile:
Xero ledgers vs bank feeds) and the Australia pack row (bank-feed coding in Xero, GST coding
checks); Xero Accounting API BankTransactions
(https://developer.xero.com/documentation/api/accounting/banktransactions: LineItem ``TaxType``
is "used as an override if the default Tax Code for the selected AccountCode is not correct";
the endpoint "does not allow access to any bank statements or direct bank feeds") and Types
(https://developer.xero.com/documentation/api/accounting/types: AU tax types OUTPUT, INPUT,
EXEMPTOUTPUT, INPUTTAXED, BASEXCLUDED, EXEMPTEXPENSES; bank transaction status AUTHORISED or
DELETED).

Interface (``reconcile.requested`` {client_id, kind: "ledger_vs_feed", period_start, period_end};
common rules in tests/m2_support.py item 5):

- Bank side: the client's ``bank_statement`` lines dated in the period (Australia layout
  ``Date,Description,Debit,Credit,Balance``, dates DD/MM/YYYY); signed = Credit - Debit.
- Xero side, through the ``xero`` connector for ``profile.xero_organisation``: the simulator serves
  ``GET /xero/organisations/{org}/bank-transactions`` -> ``{"BankAccount", "Accounts",
  "StatementLines", "BankTransactions"}``. ``Accounts`` and ``BankTransactions`` follow the Xero
  Accounting API; ``StatementLines`` (the feed: ``StatementLineID``, ``PostedDate``, signed
  ``Amount``) is Lodgr's simulator shape, because that API does not expose feeds. Only
  ``AUTHORISED`` transactions count; signed total = +Total for RECEIVE, -Total for SPEND.
- Matching by date and signed amount: statement line <-> feed line <-> bank transaction ->
  ``matched`` (lineage: the CSV line, the feed line and the transaction). A statement line with no
  feed line -> ``missing_in_feed``; a feed line with no transaction -> ``uncoded``. A transaction
  line whose ``TaxType`` differs from its account's default ``TaxType`` ->
  ``gst_coding_mismatch`` (``amount`` = the line's TaxAmount; extra keys ``account_code``,
  ``account_tax_type``, ``line_tax_type``, as Xero wrote them, an identifier in them masked (ISS-0128); lineage
  ``BankTransactions/<id>/LineItems/<i>``). It is flagged for the preparer, never recoded.
- ``data.matched``: ``{date, amount, lineage}``; ``data.mismatches``: ``{category, date, amount,
  lineage, suggested_fix, ...}``; ``data.totals``: ``opening_balance_per_bank``,
  ``closing_balance_per_bank``, ``bank_net_movement``, ``feed_net_movement``,
  ``ledger_net_movement``, ``missing_in_feed_total``, ``uncoded_total``,
  ``gst_coding_mismatch_total``, ``unexplained_difference`` (bank net - missing_in_feed - uncoded
  - ledger net; "0.00" when explained).
- Connector failures are unknown, never partial success: no organisation in the profile ->
  ``missing: ["profile.xero_organisation"]``; simulator unreachable -> ``connector.xero``.

Further categories, several bank accounts and currency (Team 1 rulings for ISS-0016, 2026-12-07;
golden au-reco-2026q1 README "ISS-0016 variants"):

- ``not_on_statement``: a feed line paired with an AUTHORISED transaction but with no statement
  line (``amount`` = the feed line's signed amount; lineage the feed line and the transaction).
  ``unmatched_transaction``: an AUTHORISED transaction with no feed line (``amount`` = its signed
  total; lineage the transaction). ``gst_coding_unchecked``: a transaction line whose
  ``AccountCode`` is not in ``Accounts`` or that has no ``TaxType`` (``amount`` = its TaxAmount;
  extra keys as for gst_coding_mismatch, null where absent; lineage the line). The names are kept
  as built; each has a non-empty ``suggested_fix``.
- ``data.totals`` also has ``not_on_statement_total``, ``unmatched_transaction_total`` and
  ``gst_coding_unchecked_total``, and ``unexplained_difference`` = bank net - missing_in_feed -
  uncoded + not_on_statement + unmatched_transaction - ledger net (zero when every line is
  explained, whichever categories occur). A feed line is explained when the statement or the ledger
  has it too; see "A feed line that only the feed has" below.
- **Several bank accounts.** The simulator may serve ``BankAccounts`` (a list of ``{AccountID,
  Code, Name, CurrencyCode}``) instead of ``BankAccount``, with each feed line carrying
  ``BankAccountID`` (Lodgr's simulator shape). The bank statement CSV does not say which account
  it is, so with more than one bank account the profile must name it: ``xero_bank_account`` (the
  account's ``Code``). Absent or not a bank account of the organisation -> outcome ``unknown``,
  ``missing: ["profile.xero_bank_account"]``. Named -> only that account's feed lines and
  transactions are reconciled; other accounts' data is neither matched nor flagged.
- **Currency.** ``data.currency`` is the reconciled bank account's ``CurrencyCode`` (Xero Accounts:
  bank accounts carry one); amounts are as the statement, feed and Xero record them, never
  converted and never labelled AUD when the account is not in AUD.

The bank statements (Team 1 rulings for ISS-0056, 2026-12-22, ISS-0058, 2026-12-25, ISS-0061,
2026-12-26, ISS-0091 and ISS-0093, 2026-12-30, ISS-0107, 2026-12-31, ISS-0157, ISS-0136
and ISS-0146, 2027-01-02; golden au-reco-2026q1 README, the "variants" of each). The lines of all
the client's statements must form **one run** of one account: each stated Balance is the stated balance before it
plus the lines between them.

- **Order.** Upload order never matters. Lines run in date order and, within a day, in the
  statement's own order, which may be oldest first or newest first: its dates show which, and when
  they are all one day or in neither order, the direction in which its balances run on. Nothing else
  is reordered. Statements without balances stand wherever the stated balances of their day and of the
  days around it allow, each once and whole: one, or several together, between two others whose gap they
  close, and each of the rest before the others or after them. Nothing is missing there. Where they fit in
  more than one way and the opening or closing balance depends on it, that one is null, with
  ``line_order_not_settled``. What is not tried, because there are too many, is not settled either: a break
  of that day then has ``line_order_not_settled`` beside it.
- **What the days around a day show of its order** (ruling for ISS-0157, 2027-01-02; README "ISS-0157 variants").
  Where the lines of a day run on in more than one order, the balance at which the day before ends and the one at
  which the day after begins show which is the bank's. They show nothing where

  - a statement of that other day is missing, so that its own statements do not run on: then nobody knows which of
    them stands next to the day in question. That gap is not mentioned unless a line of the period is beside it;
  - the two contradict each other: the day before leads to one order and the day after to another. A statement is
    missing on one side of the day, and no file says on which. The day before is not believed more than the day after.
    (Where one of the two leads to an order and the other to none, the one is enough: that is a plain break.)

  The balance that depends on the order is then null, with ``line_order_not_settled``. Where the two days contradict
  each other, that finding stands beside the break. The break is named after the day, as before, and the outcome is the
  one it has there: ok on the last day of the period, ``unknown`` if more days of the period follow.
- **A line on two statements is counted once** when the statements agree on it: the end of one and
  the start of the other, or the whole of one inside the other, are the same lines in the same
  order (date, signed amount and Balance, as far as both state it), and at least one of them states
  the same Balance on both. So are two statements whose lines are all the same in the same order and
  Balance cell, with or without balances (a re-upload). The first uploaded copy is the one matched
  and cited. Lines of a single statement are never merged: two payments of one date and amount are
  two lines.
- **A day that comes back to a balance it had** (a fee refunded and charged again) can have two lines
  with the same Balance too, so a line that both statements state alike may still be two lines. When
  the stated balances also let one statement go on where the other ends, directly or with lines of other
  statements of that day between them (the user's decision of 2026-12-26), it is one line only if the
  shared lines net to nil: then the totals are the same either way. Else it is ``repeat_not_settled``.
  Between them may stand any other statements, with balances or without, also several in a row, each of
  which goes on from the one before or overlaps it; but each only once, read in one direction, and a
  re-upload is no other statement. What is not tried, because there are too many, is not settled.
- **A blank Balance on one copy** (ruling for ISS-0059 and ISS-0060, 2026-12-23; README "ISS-0059 and
  ISS-0060 variants"). A blank says nothing: it neither agrees with a stated Balance nor contradicts
  it. So a blank anywhere in two statements that share a line both state does not undo the overlap,
  and the line counted once has the Balance that either copy states. When no shared line is stated on
  both, the other stated balances of the two statements decide. A statement has every line of the
  account from its first line to its last, so if the shared lines were two sets, one statement would
  end before the other begins. That leaves:

  | the stated balances of the two statements run on | then |
  |---|---|
  | when the shared lines are counted once, and not when one statement follows the other | one set: counted once, ``repeated_lines`` |
  | when one statement follows the other, and not when they are counted once | two sets: both counted, no finding |
  | either way, or neither | ``repeat_not_settled`` |

  Lines shared over more than one day cannot be two sets. That is only relied on when a balance is
  stated on one copy of a shared line, or on lines before and after them; with none the balances
  settle nothing. Where the statements can be laid over each other in more than one way (also
  because nothing shows in which direction one of them runs) and the balances leave more than one,
  leaving different lines, it is ``repeat_not_settled``. That goes for a statement of one day with a
  blank even if, as listed, it is a part of the other cell by cell (the user's decision of
  2026-12-25).
  Which statements are uploaded decides, not their order: a statement that settles a repeat settles it
  for every other copy of those lines (statements of other days alone settle none). So uploading one
  that states the balances and covers the whole period, with a line before it and one after it, leads
  out; a shorter one, from an earlier day than the lines in doubt to a later one, mostly does. Very
  rarely a file that is cut in the middle of a day with a payment and its reversal still stands in the way of
  either. The other way out is withdrawing a copy (ISS-0062).
- **A blank Balance is allowed.** The lines are then checked together, up to the next stated
  balance. ``opening_balance_per_bank`` (``closing_...``) is null when the first (last) line of the
  period states no balance; it is never worked out from other lines. A balance row can state it (next point).
- **A dated row that moves nothing** (an opening or closing balance row: Debit and Credit blank or 0.00; ruling
  for ISS-0107; README "ISS-0107 variants"). The rules of tests/scenarios/in/test_bank_reco_in.py, "A dated
  row that moves nothing" and "A statement of one day runs the way its own balance rows say", hold for
  Australia as they stand there. In short: the row is no line, so it is never matched or a mismatch of 0.00, a
  month with nothing else has no line, and it is left out when two statements are compared; its Balance has to
  run on within its own statement; and it says which way the lines of a one-day statement run. What differs,
  because a Balance may be blank here:

  - The row is held against the nearest stated Balance on either side of it in its statement, with the lines
    between them. A break names the row and the line, or other row, that states that Balance.
  - Where the two agree, the row states what the line beside it leaves blank: the Balance of the statement's
    first line is the row's before it plus that line, the Balance of its last line is the row's after it. It is
    then as good as stated on the line: the opening or closing balance is given, and the lines from there to
    the next stated Balance are checked, so they are not ``balance_not_stated``. A row that has no other stated
    Balance in its statement to agree with gives none, as it may be the balance of another time. Rows at both
    ends of the lines of one day agree with each other, also where the lines run on with them in both orders
    (ISS-0136; README "ISS-0136 variants"). What the rows of one copy of the same lines state holds for
    every copy, so a copy saved without the rows, or listed from the other end, is still a copy (``repeated_lines``).
  - A row of 0.00 with a blank Balance says nothing. A row with neither an amount nor a Balance makes the
    statement unreadable, as before: it may be a payment whose amount is lost.
- **A stray quotation mark never hides a line** (ruling for ISS-0146, 2027-01-02; README "ISS-0146 variants"; the rule of
  tests/scenarios/in/test_register_quotes_in.py, for a file that has no document types). A mark at the start of a cell opens it,
  and all up to the next mark is its text, commas and line breaks too (RFC 4180, section 2, items 5 to 7). So a ditto mark on two lines, or a name
  with one mark before it, makes one description of the lines between. What is left has the right number of columns, and its
  balances run on if the first line of the file is among the hidden ones, or if they are blank.

  - **A statement cannot be read** if in one cell, of whatever column, a line of the statement ends and the next one begins: money out,
    money in and balance between commas, directly after them a line break (a line feed, a carriage return or both), and
    then a date that the layout reads. Each of the three is blank or an amount as it stands in such a cell: without a comma,
    without a needless nought at its start (``0.50``, never ``000.00``), with a minus only if it is the balance. One of them at
    least is there, and money out and money in are not both there unless one is nil. Blanks around any of it do not matter.
  - The run is then ``unknown`` with ``missing: ["document:<id>"]``, also beside other statements, and the summary names the
    line on which the cell begins (``line 2``; the header is line 1). Intake calls the file a bank statement all the
    same. Nothing is repaired: which marks are text would be a guess.
  - **Read as before:** a description over as many lines as it needs, with commas, dates and amounts in it, also one like ``1,18,250.00`` or
    ``1,00,000.00`` at the end of a line and a date at the start of the next, an address with empty parts (``PERTH,,,``), and
    marks that are written twice.
  - Not noticed: a hidden line beside which a mark stands in the place of a date, an amount or a balance. That takes four marks
    or more (counted in the README of in-reco-2026q2, below 5z).
- **``data.statement_findings``** says what was found, as ``{finding, lineage, suggested_fix, ...}``
  (``suggested_fix`` non-empty; the list is empty or absent when there is nothing to say):

  | finding | outcome | when; lineage |
  |---|---|---|
  | ``balances_do_not_run_on`` | unknown between two lines of the period; ok when either is outside it | a stated balance does not follow from the stated balance before it: a statement is missing, or one is of another account. Lineage: those two lines. Extra keys: ``date_before``, ``date_after`` (their dates), ``balance_before`` (the earlier one's Balance), ``balance_after`` (the later one's Balance less every line after the earlier one, up to and including the later one), ``difference`` (after - before: the net movement that is missing) |
  | ``repeat_not_settled`` | unknown | two statements have a line of the same date and amount, and no balance settles whether it is one line or two (above). Lineage: those lines on both statements |
  | ``no_line_in_period`` | unknown | no statement has a line in the period. Lineage: empty |
  | ``repeated_lines`` | ok | lines counted once. Lineage: the copies set aside |
  | ``balance_not_stated`` | ok | lines nothing checks: no Balance of their own, and none stated before them or none after them. Lineage: those lines |
  | ``line_order_not_settled`` | ok; also beside a break of that day | the lines of one day run on in more than one order (a receipt and its reversal, or statements without balances that fit in more than one place), so the balance before or after them is not settled: ``opening_balance_per_bank`` or ``closing_...`` is null if it depends on it. One statement with every balance that covers the whole period, a day before it and a day after it, with a line on each side of the period, settles it; a shorter one, from the day before these lines to the day after, mostly does, but can also make the run ``unknown``. Lineage: those lines |
  | ``placed_by_fit`` | ok | statements without balances that stand where they do only because they fit there: a statement of that day that is missing would not show, and the totals would lack its lines. Said of a day when, in every order left, one or several of them close a gap between two others of that day, or some stand before the others and some after (the user's decisions of 2026-12-30). A statement with balances that covers several days and ends or begins on that day is one of the others; where two such statements leave those without balances only one place by their dates, they are not placed by their fitting. Not of a day that lies between two days with a stated balance, in the period or outside it: there the lines have to add up, and a missing statement shows as a break, unless its lines net to nil or a day beside is read in the wrong direction (see "Not detectable"). The statement that settles ``line_order_not_settled`` settles this too. Lineage: the lines of that day's statements without balances, except those that ``balance_not_stated`` names |

  The last three can stand side by side, as each says something else: which lines no balance checks; why the
  opening or closing balance is null; which lines are checked only by their fitting, so that the movement may
  lack a statement. No line is in the first and the last of them. Where one of the orders left has all
  statements without balances of the day on one side of the others, ``line_order_not_settled`` or
  ``balance_not_stated`` is enough. ``placed_by_fit`` changes no figure, and where it is absent that is no
  proof that nothing is missing (see "Not detectable").

  Only lines of the period matter, plus the nearest line on either side of it: that is how a
  missing first or last month shows. Such a break is reported but does not stop the run, because
  the missing movement may lie outside the period; a break with no line of the period in it or
  beside it is not mentioned, also where statements without balances, put otherwise, would bring it to the
  edge. The other findings name lines of the period only.
- **Unknown** here means ``missing: ["document.bank_statement"]``, only the findings that caused it,
  and no ``matched``, ``mismatches`` or ``totals``. The task summary names both dates (ISO) of every
  ``balances_do_not_run_on``, whatever the outcome; past 250 dates the first 250 and how many more
  there are. ``statement_findings`` has every one.
- **Not detectable, so not promised:** a statement that is the only one and of the wrong account (its
  own balances run on); a missing first or last month when no statement outside the period is
  uploaded; a gap when no line before it, or none after it, states a balance; a gap that the statements
  uploaded close by chance, because some without balances fit there (``placed_by_fit`` says so within a day, not
  where all of a day stand on one side of the others, next to the day before or after), because a day that comes
  back to a balance it had runs on without the missing one, or because a day can be read in the other
  direction and no balance row of its statement says which is right; that a statement lacks lines beside its
  balance rows, when the lines it has run on with these rows in one order only, and that is the wrong one;
  lines on two statements that are not the same ones, when they net to nil or when one statement lies whole
  in the other, even if it might as well overlap its end: counted once, they can leave too few lines and the
  total wrong, and beside a third statement that begins or ends within a day also too many (ISS-0102;
  statements that hold whole days avoid both); that the gap named is the one where the statement is missing:
  the balances may fit better elsewhere, and then a statement with every balance for the whole period shows
  it, mostly also one for the days named; a statement missing at the edge of the period, beside a repeat in
  doubt outside it, when one way to count those lines runs on to the period, or beside a day whose order is
  not settled. The feed lines
  without a statement line show there.

A feed line that only the feed has (Team 1 ruling for ISS-0055, 2026-12-22; README "ISS-0055
variants"). A feed line with no transaction and no statement line is ``uncoded``, as every feed line
with no transaction is: one mismatch, lineage the feed line alone, counted in ``uncoded_total`` only.
The names, their meanings and the formula are those the user confirmed (ISS-0016). Neither the bank
nor the ledger has the line, so nothing explains it, and it is what ``unexplained_difference``
shows: minus the sum of such lines. Two of them can cancel, so the mismatch list, not a zero, is the
proof that there are none. Its ``suggested_fix`` is not the one of an uncoded line that is on the
statement: whether the bank has the line at all comes before how to code it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from decimal import Decimal
from itertools import permutations
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.connectors import Connector, ConnectorNotVerified
from tests.acceptance_support import Harness, golden, load_json, make_settings
from tests.m2_support import (
    as_sorted,
    bad_money,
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

DATASET = "au-reco-2026q1"
STATEMENT = "bank_statement_2026q1.csv"
EXPECTED = expected(DATASET, "ledger_vs_feed.json")
BASE_KEYS = ("category", "date", "amount", "lineage")
GST_KEYS = (*BASE_KEYS, "account_code", "account_tax_type", "line_tax_type")


def keys_for(entry: dict[str, Any]) -> tuple[str, ...]:
    return GST_KEYS if entry.get("category") == "gst_coding_mismatch" else BASE_KEYS


def run(h: Harness) -> tuple[dict[str, Any], dict[str, str]]:
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    files = ingest(h, tenant_id, client_id, DATASET, [STATEMENT])
    task = reconcile(
        h, tenant_id, client_id, "ledger_vs_feed", EXPECTED["period_start"], EXPECTED["period_end"]
    )
    return task, files


@pytest.fixture
def with_sim(harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]) -> Harness:
    return harness_factory(LODGR_SIM_URL=start_simulator(golden(DATASET) / "sim"))


def test_simulator_serves_the_golden_xero_organisation(start_simulator: Callable[..., str]) -> None:
    """Golden: au-reco-2026q1 (sim/xero.json). Harness check: the simulator answers for the
    golden organisation, marks itself simulated, and 404s an unknown one."""
    base = start_simulator(golden(DATASET) / "sim")
    found = httpx.get(f"{base}/xero/organisations/karri-joinery/bank-transactions", timeout=10)
    assert found.status_code == 200
    assert found.json()["simulated"] is True
    assert len(found.json()["BankTransactions"]) == 8
    assert httpx.get(f"{base}/xero/organisations/nobody/bank-transactions", timeout=10).status_code == 404


def test_ledger_vs_feed_matches_golden_mismatch_list(with_sim: Harness) -> None:
    """Golden: au-reco-2026q1 (expected/ledger_vs_feed.json). July-September 2026: a customer
    receipt that reached the feed but was never coded (uncoded, 8,800.00), a receipt on the bank
    statement that never reached the feed (missing in feed, 3,300.00), and a bank fee on account
    404 (default INPUTTAXED) coded INPUT with 2.00 GST (GST-coding mismatch). A DELETED duplicate
    transaction is ignored."""
    task, files = run(with_sim)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    assert (data.get("kind"), data.get("currency")) == ("ledger_vs_feed", "AUD")
    got = require_list(data, "mismatches", task)
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(
        [expected_entry(m, keys_for(m)) for m in EXPECTED["mismatches"]]
    )
    for m in got:
        assert isinstance(m.get("suggested_fix"), str) and m["suggested_fix"].strip(), m


def test_ledger_vs_feed_totals_are_exact_to_the_cent(with_sim: Harness) -> None:
    """Golden: au-reco-2026q1 (expected/ledger_vs_feed.json totals). Opening 20,000.00, closing
    27,898.00; bank net 7,898.00 = feed net 4,598.00 + 3,300.00 missing in feed; feed net =
    ledger net -4,202.00 + 8,800.00 uncoded."""
    task, _ = run(with_sim)
    data = result_data(task)
    got = data.get("totals")
    assert isinstance(got, dict), task["summary"]
    assert {k: got.get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]
    assert bad_money(data) == []


def test_ledger_vs_feed_lineage_covers_every_line_once(with_sim: Harness) -> None:
    """Golden: au-reco-2026q1. Source: CLAUDE.md non-negotiable 4. The seven three-way matches are
    listed; every statement line (9), feed line (8) and authorised transaction (7) appears once
    across matched pairs and mismatches (the GST flag points at a transaction line, not the
    transaction); the DELETED transaction appears nowhere."""
    task, files = run(with_sim)
    data = result_data(task)
    matched = require_list(data, "matched", task)
    keys = ("date", "amount", "lineage")
    assert data.get("matched_count") == EXPECTED["matched_count"] == len(matched)
    assert as_sorted([normalise(m, keys, files) for m in matched]) == as_sorted(
        [expected_entry(m, keys) for m in EXPECTED["matched"]]
    )
    refs = [
        str(sorted(ref.items()))
        for entry in [*matched, *require_list(data, "mismatches", task)]
        for ref in normalise(entry, ("lineage",), files)["lineage"]
    ]
    assert len(refs) == len(set(refs)) == 9 + 8 + 7 + 1
    deleted = "b7000000-0000-4000-8000-000000000006"
    assert not any(deleted in r for r in refs)


def test_missing_xero_organisation_is_unknown(with_sim: Harness) -> None:
    """Golden: au-reco-2026q1. Source: CLAUDE.md non-negotiable 5. Without
    ``profile.xero_organisation`` there is no ledger to compare: unknown, never 'all uncoded'."""
    tenant_id, client_id = seed_reco_firm(with_sim, DATASET)
    assert with_sim.put_profile(tenant_id, client_id, {"gst_registered": True}).status_code == 200
    ingest(with_sim, tenant_id, client_id, DATASET, [STATEMENT])
    task = reconcile(with_sim, tenant_id, client_id, "ledger_vs_feed", "2026-07-01", "2026-09-30")
    assert task["outcome"] == "unknown", task["summary"]
    assert "profile.xero_organisation" in (task["result"] or {}).get("missing", [])


def test_unreachable_xero_is_unknown_not_partial(harness: Harness) -> None:
    """Golden: au-reco-2026q1. Source: CLAUDE.md non-negotiables 5 and 7. With no simulator
    listening (the harness default), the connector fails: outcome unknown, ``connector.xero``
    missing, and no statement line is reported as missing in feed."""
    task, _ = run(harness)
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert "connector.xero" in result.get("missing", [])
    mismatches = result.get("data", {}).get("mismatches") or []
    assert [m for m in mismatches if m.get("category") == "missing_in_feed"] == []


@pytest.mark.parametrize("name", ["xero", "tally"])
def test_m2_connectors_refuse_in_production(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Source: CLAUDE.md non-negotiable 7 (unverified connectors refuse rather than simulate
    success). The two connectors M2 reconciles through refuse in production before any network
    call (the full sweep is tests/scenarios/test_contract.py)."""

    def no_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError(f"{name} attempted a network call in production")

    monkeypatch.setattr(httpx, "get", no_network)
    settings = make_settings(
        tmp_path,
        LODGR_MODE="production",
        DATABASE_URL="postgresql+psycopg://lodgr@127.0.0.1:1/lodgr",
        LODGR_SECRET_KEY="p" * 48,
        LODGR_MODEL_PROVIDER="none",
    )
    with pytest.raises(ConnectorNotVerified):
        Connector(name, settings).get_json("/organisations/karri-joinery/bank-transactions")


def test_xero_export_file_matches_simulator_data() -> None:
    """Golden: au-reco-2026q1. Harness check: the uploaded-export fixture holds the same
    BankTransactions the simulator serves."""
    served = load_json(golden(DATASET) / "sim" / "xero.json")["karri-joinery"]["BankTransactions"]
    exported = load_json(golden(DATASET) / "documents" / "xero_bank_transactions.json")["BankTransactions"]
    assert exported == served


# -- ISS-0016 variants (built from the golden simulator data in each test's tmp_path) -------------

CHEQUE_ID = "a0000000-0000-4000-8000-000000000090"
SAVINGS_ID = "a0000000-0000-4000-8000-000000000091"
EXTRA_KEYS = ("category", "date", "amount", "lineage", "account_code", "account_tax_type", "line_tax_type")


def _golden_org() -> dict[str, Any]:
    org: dict[str, Any] = load_json(golden(DATASET) / "sim" / "xero.json")["karri-joinery"]
    return org


def _transaction(
    number: int, kind: str, when: str, total: str, account: str, tax: str, gst: str
) -> dict[str, Any]:
    """A Xero BankTransaction on the cheque account, shaped like the golden ones."""
    t = json.loads(json.dumps(_golden_org()["BankTransactions"][2]))
    t["BankTransactionID"] = f"b7000000-0000-4000-8000-0000000000{number:02d}"
    t["Type"], t["Date"] = kind, when
    t["LineItems"] = [
        {
            **t["LineItems"][0],
            "LineItemID": f"11000000-0000-4000-8000-0000000000{number:02d}",
            "UnitAmount": json.loads(total),
            "LineAmount": json.loads(total),
            "AccountCode": account,
            "TaxType": tax,
            "TaxAmount": json.loads(gst),
        }
    ]
    t["Total"] = json.loads(total)
    t["TotalTax"] = json.loads(gst)
    t["SubTotal"] = json.loads(str(Decimal(total) - Decimal(gst)))
    return t


def _run_variant(
    tmp_path: Path,
    harness_factory: Callable[..., Harness],
    start_simulator: Callable[..., str],
    org: dict[str, Any],
    profile_extra: dict[str, Any] | None = None,
    statements: dict[str, bytes] | None = None,
    period: tuple[str, str] = ("2026-07-01", "2026-09-30"),
) -> tuple[dict[str, Any], dict[str, str]]:
    """Reconcile ``org`` with the golden statement, or with ``statements`` (uploaded in order)."""
    sim = tmp_path / "sim"
    sim.mkdir()
    (sim / "xero.json").write_text(json.dumps({"karri-joinery": org}), encoding="utf-8")
    h = harness_factory(LODGR_SIM_URL=start_simulator(sim))
    tenant_id, client_id = seed_reco_firm(h, DATASET)
    if profile_extra:
        profile = {**load_json(golden(DATASET) / "clients.json")["clients"][0]["profile"], **profile_extra}
        assert h.put_profile(tenant_id, client_id, profile).status_code == 200
    if statements is None:
        files = ingest(h, tenant_id, client_id, DATASET, [STATEMENT])
    else:
        files = {
            str(upload_ok(h, tenant_id, client_id, name, content)["document_id"]): name
            for name, content in statements.items()
        }
        h.drain()
    task = reconcile(h, tenant_id, client_id, "ledger_vs_feed", *period)
    return task, files


def _golden_mismatches() -> list[dict[str, Any]]:
    return [expected_entry(m, keys_for(m)) for m in EXPECTED["mismatches"]]


def _xero(locator: str) -> dict[str, str]:
    return {"connector": "xero", "locator": locator}


def test_feed_line_not_on_statement_is_flagged(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (a): feed line sl-0009 of 25 Sep 2026,
    -150.00, coded by transaction #9 (SPEND 461 INPUT, GST 13.64), not on the uploaded statement.
    Source: Xero Accounting API BankTransactions,
    https://developer.xero.com/documentation/api/accounting/banktransactions, and CLAUDE.md
    non-negotiable 4 (every line accounted for). It is ``not_on_statement`` -150.00 with the feed
    line and the transaction as lineage; feed net 4,448.00, ledger net -4,352.00,
    not_on_statement_total -150.00 and the difference stays explained: 7,898.00 - 3,300.00 -
    8,800.00 + (-150.00) + 0.00 - (-4,352.00) = 0.00."""
    org = _golden_org()
    txn = _transaction(9, "SPEND", "2026-09-25", "150", "461", "INPUT", "13.64")
    org["BankTransactions"].append(txn)
    org["StatementLines"].append(
        {
            "StatementLineID": "sl-0009",
            "PostedDate": "2026-09-25",
            "Amount": -150,
            "Payee": "",
            "Description": "OFFICE SUPPLIES",
            "Reference": "",
        }
    )
    task, files = _run_variant(tmp_path, harness_factory, start_simulator, org)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    got = require_list(data, "mismatches", task)
    entry = {
        "category": "not_on_statement",
        "date": "2026-09-25",
        "amount": "-150.00",
        "lineage": sorted(
            [_xero("StatementLines/sl-0009"), _xero(f"BankTransactions/{txn['BankTransactionID']}")], key=str
        ),
    }
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(
        [*_golden_mismatches(), expected_entry(entry, BASE_KEYS)]
    )
    assert all(isinstance(m.get("suggested_fix"), str) and m["suggested_fix"].strip() for m in got)
    totals = data.get("totals") or {}
    assert {
        k: totals.get(k)
        for k in (
            "feed_net_movement",
            "ledger_net_movement",
            "not_on_statement_total",
            "unmatched_transaction_total",
            "unexplained_difference",
        )
    } == {
        "feed_net_movement": "4448.00",
        "ledger_net_movement": "-4352.00",
        "not_on_statement_total": "-150.00",
        "unmatched_transaction_total": "0.00",
        "unexplained_difference": "0.00",
    }


def test_transaction_without_feed_line_is_flagged(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (b): transaction #10 of 12 Sep 2026, SPEND
    310 INPUT 330.00 (GST 30.00), entered by hand with no feed line and no statement line. Source:
    Xero Accounting API BankTransactions (as above) and CLAUDE.md non-negotiable 4. It is
    ``unmatched_transaction`` -330.00 with the transaction as lineage; ledger net -4,532.00,
    unmatched_transaction_total -330.00, and the difference stays explained (0.00)."""
    org = _golden_org()
    txn = _transaction(10, "SPEND", "2026-09-12", "330", "310", "INPUT", "30")
    org["BankTransactions"].append(txn)
    task, files = _run_variant(tmp_path, harness_factory, start_simulator, org)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    got = require_list(data, "mismatches", task)
    entry = {
        "category": "unmatched_transaction",
        "date": "2026-09-12",
        "amount": "-330.00",
        "lineage": [_xero(f"BankTransactions/{txn['BankTransactionID']}")],
    }
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(
        [*_golden_mismatches(), expected_entry(entry, BASE_KEYS)]
    )
    totals = data.get("totals") or {}
    assert {
        k: totals.get(k)
        for k in (
            "ledger_net_movement",
            "not_on_statement_total",
            "unmatched_transaction_total",
            "unexplained_difference",
        )
    } == {
        "ledger_net_movement": "-4532.00",
        "not_on_statement_total": "0.00",
        "unmatched_transaction_total": "-330.00",
        "unexplained_difference": "0.00",
    }


def test_line_without_checkable_gst_coding_is_flagged(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (c): transaction #3's line moved to
    account 469 (not in the chart) and transaction #7's line with no TaxType. Source: Xero
    Accounting API Accounts (an account's default TaxType),
    https://developer.xero.com/documentation/api/accounting/accounts, and CLAUDE.md "Model
    guardrails" (never silent). Both stay three-way matched; each line is
    ``gst_coding_unchecked`` with its TaxAmount (20.00; 90.00), the account code, the account's
    default (null for 469) and the line's tax type (null for #7); gst_coding_unchecked_total
    110.00; gst_coding_mismatch_total stays 2.00."""
    org = _golden_org()
    org["BankTransactions"][2]["LineItems"][0]["AccountCode"] = "469"
    del org["BankTransactions"][6]["LineItems"][0]["TaxType"]
    task, files = _run_variant(tmp_path, harness_factory, start_simulator, org)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    unchecked = [
        m for m in require_list(data, "mismatches", task) if m.get("category") == "gst_coding_unchecked"
    ]
    assert as_sorted([normalise(m, EXTRA_KEYS, files) for m in unchecked]) == as_sorted(
        [
            {
                "category": "gst_coding_unchecked",
                "date": "2026-07-15",
                "amount": "20.00",
                "lineage": [_xero("BankTransactions/b7000000-0000-4000-8000-000000000003/LineItems/0")],
                "account_code": "469",
                "account_tax_type": None,
                "line_tax_type": "INPUT",
            },
            {
                "category": "gst_coding_unchecked",
                "date": "2026-09-05",
                "amount": "90.00",
                "lineage": [_xero("BankTransactions/b7000000-0000-4000-8000-000000000007/LineItems/0")],
                "account_code": "445",
                "account_tax_type": "INPUT",
                "line_tax_type": None,
            },
        ]
    )
    assert all(m["suggested_fix"].strip() for m in unchecked)
    totals = data.get("totals") or {}
    assert (totals.get("gst_coding_unchecked_total"), totals.get("gst_coding_mismatch_total")) == (
        "110.00",
        "2.00",
    )
    assert data.get("matched_count") == EXPECTED["matched_count"]


def _two_account_org() -> dict[str, Any]:
    """The golden organisation with a second bank account (savings, 091) that has its own feed
    line and transaction (30 Sep interest +12.50)."""
    org = _golden_org()
    del org["BankAccount"]
    org["BankAccounts"] = [
        {"AccountID": CHEQUE_ID, "Code": "090", "Name": "Business Cheque Account", "CurrencyCode": "AUD"},
        {"AccountID": SAVINGS_ID, "Code": "091", "Name": "Business Savings Account", "CurrencyCode": "AUD"},
    ]
    org["Accounts"].append(
        {
            "AccountID": SAVINGS_ID,
            "Code": "091",
            "Name": "Business Savings Account",
            "Type": "BANK",
            "TaxType": "BASEXCLUDED",
        }
    )
    for line in org["StatementLines"]:
        line["BankAccountID"] = CHEQUE_ID
    org["StatementLines"].append(
        {
            "StatementLineID": "sl-0101",
            "BankAccountID": SAVINGS_ID,
            "PostedDate": "2026-09-30",
            "Amount": 12.5,
            "Payee": "",
            "Description": "INTEREST",
            "Reference": "",
        }
    )
    interest = _transaction(11, "RECEIVE", "2026-09-30", "12.50", "270", "INPUTTAXED", "0")
    interest["BankAccount"] = {"AccountID": SAVINGS_ID, "Code": "091", "Name": "Business Savings Account"}
    org["BankTransactions"].append(interest)
    return org


def test_client_with_two_bank_accounts_reconciles_the_named_one(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (d), with ``profile.xero_bank_account:
    "090"``. Source: Xero Accounting API Accounts (an organisation has several BANK accounts,
    each with its own Code) and CLAUDE.md non-negotiable 5. Only the cheque account is
    reconciled against the uploaded statement: mismatches, matched pairs and totals are exactly
    the golden ones; the savings account's feed line and interest receipt appear nowhere."""
    task, files = _run_variant(
        tmp_path, harness_factory, start_simulator, _two_account_org(), {"xero_bank_account": "090"}
    )
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    got = require_list(data, "mismatches", task)
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(_golden_mismatches())
    assert {k: (data.get("totals") or {}).get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]
    assert data.get("matched_count") == EXPECTED["matched_count"]
    assert "sl-0101" not in json.dumps(data) and "000000000011" not in json.dumps(data)


def test_client_with_two_bank_accounts_and_none_named_is_unknown(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (d), golden profile (no
    ``xero_bank_account``). Source: CLAUDE.md non-negotiable 5: the statement CSV does not say
    which account it is, so Lodgr never guesses: outcome unknown, ``profile.xero_bank_account``
    missing, no mismatch reported."""
    task, _ = _run_variant(tmp_path, harness_factory, start_simulator, _two_account_org())
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert "profile.xero_bank_account" in result.get("missing", [])
    assert not (result.get("data") or {}).get("mismatches")


def test_non_aud_bank_account_is_reported_in_its_currency(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0016 variants" (e): the same organisation with its bank
    account and transactions in USD (CurrencyCode "USD"). Source: Xero Accounting API Accounts
    (bank accounts carry a CurrencyCode) and BankTransactions (CurrencyCode),
    https://developer.xero.com/documentation/api/accounting/banktransactions; CLAUDE.md
    non-negotiable 5. The figures are the account's own, so ``data.currency`` is "USD", never
    "AUD"; mismatches and totals are the golden ones, unconverted."""
    org = _golden_org()
    org["BankAccount"]["CurrencyCode"] = "USD"
    for txn in org["BankTransactions"]:
        txn["CurrencyCode"] = "USD"
    task, files = _run_variant(tmp_path, harness_factory, start_simulator, org)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    assert data.get("currency") == "USD", f"a USD account reported as {data.get('currency')!r}"
    got = require_list(data, "mismatches", task)
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(_golden_mismatches())
    assert {k: (data.get("totals") or {}).get(k) for k in EXPECTED["totals"]} == EXPECTED["totals"]


# -- ISS-0056 variants (statements cut from the golden CSV) ----------------------------------------

HEADER, *_ROWS = (golden(DATASET) / "documents" / STATEMENT).read_text(encoding="utf-8").splitlines()
LINE = dict(enumerate(_ROWS, start=2))  # golden CSV line number -> its text
JULY = [LINE[n] for n in (2, 3, 4, 5)]
AUGUST = [LINE[n] for n in (6, 7)]
SEPTEMBER = [LINE[n] for n in (8, 9, 10)]
QUARTER = [*JULY, *AUGUST, *SEPTEMBER]
BEFORE = "29/06/2026,TRANSFER IN,,1000.00,20000.00"
AFTER = "02/10/2026,TRANSFER OUT,500.00,,27398.00"
SECOND_FEE = "31/07/2026,ACCOUNT KEEPING FEE,22.00,,23916.00"
CARD_FEE = "31/07/2026,CARD FEE,5.00,,23933.00"
JULY_PERIOD = ("2026-07-01", "2026-07-31")
Runner = Callable[..., tuple[dict[str, Any], dict[str, str]]]


def _blank(row: str) -> str:
    """The row with an empty Balance cell."""
    return row.rsplit(",", 1)[0] + ","


def _csv(rows: list[str], eol: str) -> bytes:
    return "".join(f"{row}{eol}" for row in [HEADER, *rows]).encode()


@pytest.fixture
def run_statements(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> Runner:
    """Reconcile the golden organisation with these statements (name -> rows), uploaded in order;
    ``crlf`` names those saved with CRLF line endings."""

    def go(statements: dict[str, list[str]], **kw: Any) -> tuple[dict[str, Any], dict[str, str]]:
        org = kw.pop("org", None) or _golden_org()
        crlf = kw.pop("crlf", ())
        uploads = {name: _csv(rows, "\r\n" if name in crlf else "\n") for name, rows in statements.items()}
        return _run_variant(tmp_path, harness_factory, start_simulator, org, statements=uploads, **kw)

    return go


def _at(name: str, *lines: int) -> list[dict[str, str]]:
    return [{"file": name, "locator": f"line:{n}"} for n in lines]


def _findings(task: dict[str, Any], files: dict[str, str]) -> list[dict[str, Any]]:
    """``data.statement_findings`` with file names in the lineage; each must carry a suggested fix,
    which is checked here and left out."""
    found = (task["result"] or {}).get("data", {}).get("statement_findings") or []
    out = []
    for f in found:
        assert isinstance(f.get("suggested_fix"), str) and f["suggested_fix"].strip(), f
        keys = tuple(k for k in f if k != "suggested_fix")
        out.append(normalise(f, keys, files))
    return as_sorted(out)


def _finding(name: str, lineage: list[dict[str, str]], **extra: str) -> dict[str, Any]:
    return expected_entry({"finding": name, **extra, "lineage": lineage}, ("finding", *extra, "lineage"))


def _assert_golden(
    task: dict[str, Any],
    files: dict[str, str],
    statements: dict[str, list[str]],
    totals: dict[str, Any] | None = None,
) -> None:
    """Matched pairs, mismatches and totals are the golden ones, each statement line cited where the
    first uploaded statement that has it has it."""
    place: dict[str, dict[str, str]] = {}
    for name, rows in statements.items():
        for n, row in enumerate(rows, start=2):
            place.setdefault(_blank(row), _at(name, n)[0])
    where = {f"line:{n}": place[_blank(row)] for n, row in LINE.items()}

    def moved(entry: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
        refs = [where[r["locator"]] if "file" in r else r for r in entry["lineage"]]
        return expected_entry({**entry, "lineage": refs}, keys)

    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    want = {**EXPECTED["totals"], **(totals or {})}
    assert {k: (data.get("totals") or {}).get(k, "<absent>") for k in want} == want
    for key, keys_of in (("mismatches", keys_for), ("matched", lambda _m: ("date", "amount", "lineage"))):
        got = [normalise(m, keys_of(m), files) for m in require_list(data, key, task)]
        assert as_sorted(got) == as_sorted([moved(m, keys_of(m)) for m in EXPECTED[key]])
    assert bad_money(data) == []


def _assert_unknown(task: dict[str, Any]) -> None:
    """Unknown for want of a usable bank statement, with no reconciliation figure at all."""
    assert task["outcome"] == "unknown", task["summary"]
    result = task["result"] or {}
    assert result.get("missing") == ["document.bank_statement"]
    assert {"matched", "mismatches", "totals"} & set(result.get("data") or {}) == set()


@pytest.mark.parametrize(
    "statements",
    [
        {"jul.csv": JULY, "aug.csv": AUGUST, "sep.csv": SEPTEMBER},
        {"sep.csv": SEPTEMBER, "jul.csv": JULY, "aug.csv": AUGUST},
        {"jul.csv": JULY, "aug.csv": AUGUST[::-1], "sep.csv": SEPTEMBER},
        {"quarter.csv": [LINE[n] for n in (2, 6, 9, 3, 4, 5, 7, 8, 10)]},
    ],
    ids=["in-order", "september-first", "august-newest-first", "receipts-then-payments"],
)
def test_monthly_statements_give_the_golden_result(
    run_statements: Runner, statements: dict[str, list[str]]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (a). The golden statement as three monthly
    ones, in any upload order and either line order, or as one that lists the receipts before the
    payments, is the same bank record: golden figures, no finding."""
    task, files = run_statements(statements)
    _assert_golden(task, files, statements)
    assert _findings(task, files) == []


_AUGUST_DAY_END = [_blank(LINE[6]), LINE[7]]


@pytest.mark.parametrize(
    ("statements", "set_aside"),
    [
        ({"jul-aug.csv": JULY + AUGUST, "aug-sep.csv": AUGUST + SEPTEMBER}, _at("aug-sep.csv", 2, 3)),
        ({"aug-sep.csv": AUGUST + SEPTEMBER, "jul-aug.csv": JULY + AUGUST}, _at("jul-aug.csv", 6, 7)),
        ({"quarter.csv": QUARTER, "aug.csv": AUGUST}, _at("aug.csv", 2, 3)),
        ({"aug.csv": AUGUST, "quarter.csv": QUARTER}, _at("quarter.csv", 6, 7)),
        (
            {"jul-aug.csv": JULY + _AUGUST_DAY_END, "aug-sep.csv": _AUGUST_DAY_END + SEPTEMBER},
            _at("aug-sep.csv", 2, 3),
        ),
    ],
    ids=["overlap", "overlap-later-first", "quarter-and-month", "month-and-quarter", "one-balance-blank"],
)
def test_overlapping_bank_statements(
    run_statements: Runner, statements: dict[str, list[str]], set_aside: list[dict[str, str]]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (b). August is on both statements with the
    same dates, amounts and balances, so its two lines are the same lines: counted once (bank net
    7,898.00, not 13,948.00), cited from the first upload, and the copies set aside are reported.
    Source: CLAUDE.md non-negotiable 4 (every source line is accounted for)."""
    task, files = run_statements(statements)
    _assert_golden(task, files, statements)
    assert _findings(task, files) == [_finding("repeated_lines", set_aside)]


@pytest.mark.parametrize("balances", [True, False], ids=["with-balances", "without-balances"])
def test_same_statement_exported_twice(run_statements: Runner, balances: bool) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (c). The same nine lines saved with other
    line endings are a re-upload, not nine more payments: golden figures (bank net 7,898.00, not
    15,796.00). Without balances the opening and closing balances are null and the lines are
    reported as unchecked."""
    rows = QUARTER if balances else [_blank(r) for r in QUARTER]
    statements = {"export.csv": rows, "export-again.csv": rows}
    task, files = run_statements(statements, crlf=("export-again.csv",))
    nulls = {"opening_balance_per_bank": None, "closing_balance_per_bank": None}
    _assert_golden(task, files, statements, None if balances else nulls)
    want = [_finding("repeated_lines", _at("export-again.csv", *range(2, 11)))]
    if not balances:
        want.append(_finding("balance_not_stated", _at("export.csv", *range(2, 11))))
    assert _findings(task, files) == as_sorted(want)


@pytest.mark.parametrize("overlapping", [False, True], ids=["one-statement", "two-statements"])
def test_two_payments_of_one_date_and_amount_are_two_lines(run_statements: Runner, overlapping: bool) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (d), July 2026. The bank charged the 22.00
    fee twice on 31 July (balances 23,938.00 and 23,916.00); the feed has it once. Whether or not a
    second statement repeats that day, the bank has two fees: bank net 3,916.00, one
    ``missing_in_feed`` of -22.00, difference 3,916.00 + 22.00 - 3,938.00 = 0.00. That feeds do lose
    genuine repeats is reported by Xero users:
    https://productideas.xero.com/forums/967136-banking-chart-of-accounts/suggestions/46965058-bank-feed-don-t-remove-duplicate-statement-lines"""
    statements = {"july.csv": [*JULY, SECOND_FEE]}
    if overlapping:
        statements["31-july.csv"] = [LINE[5], SECOND_FEE]
    task, files = run_statements(statements, period=JULY_PERIOD)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    totals = {
        "opening_balance_per_bank": "20000.00",
        "closing_balance_per_bank": "23916.00",
        "bank_net_movement": "3916.00",
        "feed_net_movement": "3938.00",
        "ledger_net_movement": "3938.00",
        "missing_in_feed_total": "-22.00",
        "unexplained_difference": "0.00",
    }
    assert {k: (data.get("totals") or {}).get(k) for k in totals} == totals
    missing = [m for m in require_list(data, "mismatches", task) if m["category"] == "missing_in_feed"]
    assert [(m["date"], m["amount"]) for m in missing] == [("2026-07-31", "-22.00")]
    assert _findings(task, files) == (
        [_finding("repeated_lines", _at("31-july.csv", 2, 3))] if overlapping else []
    )


@pytest.mark.parametrize(
    ("rows", "period", "totals"),
    [
        (
            [CARD_FEE, *JULY[::-1]],
            JULY_PERIOD,
            {
                "opening_balance_per_bank": "20000.00",
                "closing_balance_per_bank": "23933.00",
                "bank_net_movement": "3933.00",
            },
        ),
        (
            [CARD_FEE, LINE[5]],
            ("2026-07-31", "2026-07-31"),
            {
                "opening_balance_per_bank": "23960.00",
                "closing_balance_per_bank": "23933.00",
                "bank_net_movement": "-27.00",
            },
        ),
    ],
    ids=["month", "one-day"],
)
def test_newest_first_statement(
    run_statements: Runner, rows: list[str], period: tuple[str, str], totals: dict[str, str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (e). A statement listed newest first, with
    two lines on 31 July (the 22.00 fee, then a 5.00 card fee the feed lacks). The dates give the
    direction; for a single day the balances do: 23,960.00 - 22.00 - 5.00 = 23,933.00. Opening and
    closing are the bank's own, nothing is refused and there is no finding."""
    task, files = run_statements({"newest-first.csv": rows}, period=period)
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    want = {**totals, "missing_in_feed_total": "-5.00", "unexplained_difference": "0.00"}
    assert {k: (data.get("totals") or {}).get(k) for k in want} == want
    missing = [
        normalise(m, BASE_KEYS, files)
        for m in require_list(data, "mismatches", task)
        if m["category"] == "missing_in_feed"
    ]
    assert [(m["amount"], m["lineage"]) for m in missing] == [("-5.00", _at("newest-first.csv", 2))]
    assert _findings(task, files) == []


@pytest.mark.parametrize(
    ("september", "line_after", "date_after"),
    [(SEPTEMBER, 2, "2026-09-05"), ([_blank(LINE[8]), *SEPTEMBER[1:]], 3, "2026-09-18")],
    ids=["balances-stated", "next-balance-blank"],
)
def test_bank_statements_with_a_gap(
    run_statements: Runner, september: list[str], line_after: int, date_after: str
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (f). August was not uploaded. July ends at
    23,938.00 and September starts from 29,988.00, so 6,050.00 (8,800.00 - 2,750.00) is missing
    inside the period. Source: CLAUDE.md non-negotiable 5: unknown, and the finding tells the
    preparer between which two lines and by how much. If September's first Balance is blank the
    next stated one shows the same: 32,298.00 - 3,300.00 + 990.00 = 29,988.00."""
    task, files = run_statements({"jul.csv": JULY, "sep.csv": september})
    _assert_unknown(task)
    assert _findings(task, files) == [
        _finding(
            "balances_do_not_run_on",
            [*_at("jul.csv", 5), *_at("sep.csv", line_after)],
            date_before="2026-07-31",
            date_after=date_after,
            balance_before="23938.00",
            balance_after="29988.00",
            difference="6050.00",
        )
    ]
    assert "2026-07-31" in task["summary"] and date_after in task["summary"], task["summary"]


def test_statement_of_another_bank_account(run_statements: Runner) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (g). Two bank accounts, "090" named, and
    the savings account's statement (30 Sep interest 12.50, balance 5,012.50) uploaded as well.
    Nothing says whose statement it is, but 5,000.00 before the interest does not follow from the
    cheque account's 32,298.00 or 27,898.00. Source: CLAUDE.md non-negotiable 5: unknown, and the
    finding points at the savings line."""
    statements = {"cheque.csv": QUARTER, "savings.csv": ["30/09/2026,INTEREST,,12.50,5012.50"]}
    task, files = run_statements(
        statements, org=_two_account_org(), profile_extra={"xero_bank_account": "090"}
    )
    _assert_unknown(task)
    found = _findings(task, files)
    assert found and {f["finding"] for f in found} == {"balances_do_not_run_on"}
    assert any(_at("savings.csv", 2)[0] in f["lineage"] for f in found), found


@pytest.mark.parametrize("monthly", [False, True], ids=["one-statement", "monthly"])
def test_statement_without_balances_is_reconciled_and_flagged(run_statements: Runner, monthly: bool) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (h). No line states a balance, so nothing can
    be checked, but nothing contradicts the lines either: golden matches, mismatches and movements,
    opening and closing null (never worked out), and all nine lines reported as unchecked. Source:
    CLAUDE.md non-negotiable 5."""
    months = {"jul.csv": JULY, "aug.csv": AUGUST, "sep.csv": SEPTEMBER} if monthly else {"q.csv": QUARTER}
    statements = {name: [_blank(r) for r in rows] for name, rows in months.items()}
    task, files = run_statements(statements)
    nulls = {"opening_balance_per_bank": None, "closing_balance_per_bank": None}
    _assert_golden(task, files, statements, nulls)
    lines = [ref for name, rows in statements.items() for ref in _at(name, *range(2, len(rows) + 2))]
    assert _findings(task, files) == [_finding("balance_not_stated", lines)]


def test_blank_balances_between_stated_ones_are_checked_together(run_statements: Runner) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (i). Lines 3, 4 and 6 state no balance; the
    stated ones around them do run on (25,500.00 - 1,320.00 - 220.00 - 22.00 = 23,938.00;
    23,938.00 + 8,800.00 - 2,750.00 = 29,988.00): golden result, no finding."""
    statements = {"q.csv": [_blank(row) if n in (3, 4, 6) else row for n, row in LINE.items()]}
    task, files = run_statements(statements)
    _assert_golden(task, files, statements)
    assert _findings(task, files) == []


@pytest.mark.parametrize(
    ("statements", "in_doubt"),
    [
        (
            {
                "jul-aug.csv": [_blank(r) for r in JULY + AUGUST],
                "aug-sep.csv": [_blank(r) for r in AUGUST + SEPTEMBER],
            },
            [*_at("jul-aug.csv", 6, 7), *_at("aug-sep.csv", 2, 3)],
        ),
        (
            {"july.csv": JULY, "from-31-july.csv": [_blank(r) for r in (LINE[5], *AUGUST, *SEPTEMBER)]},
            [*_at("july.csv", 5), *_at("from-31-july.csv", 2)],
        ),
        (
            {"blank.csv": [_blank(LINE[5])], "stated.csv": [LINE[5]]},
            [*_at("blank.csv", 2), *_at("stated.csv", 2)],
        ),
    ],
    ids=["neither-states", "nothing-stated-after", "one-day-each"],
)
def test_repeat_that_no_balance_settles_is_unknown(
    run_statements: Runner, statements: dict[str, list[str]], in_doubt: list[dict[str, str]]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (j) and "ISS-0059 and ISS-0060 variants" (r). August
    is on two statements and neither states a balance; or the 31 July fee ends one statement (at
    23,938.00) and starts another that states nothing; or it is the only line of both. The lines may
    be the same, or as many more like them; the balance that would tell is not there. Source:
    CLAUDE.md non-negotiable 5: unknown, never counted once or twice on a guess."""
    task, files = run_statements(statements)
    _assert_unknown(task)
    assert _findings(task, files) == [_finding("repeat_not_settled", in_doubt)]


@pytest.mark.parametrize("rows", [[BEFORE], []], ids=["earlier-lines-only", "no-lines"])
def test_no_statement_line_in_the_period_is_unknown(run_statements: Runner, rows: list[str]) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (k). The only statement has no line in July
    to September. A quiet quarter and a missing statement look the same, so the bank side is
    unknown, as in India's bank reconciliation. Source: CLAUDE.md non-negotiable 5."""
    task, files = run_statements({"statement.csv": rows})
    _assert_unknown(task)
    assert _findings(task, files) == [_finding("no_line_in_period", [])]


@pytest.mark.parametrize(
    "statements",
    [
        {"long.csv": [BEFORE, *QUARTER, AFTER]},
        {"june.csv": [BEFORE], "quarter.csv": QUARTER, "october.csv": [AFTER]},
        {"may.csv": ["15/05/2026,TRANSFER IN,,500.00,7000.00"], "long.csv": [BEFORE, *QUARTER]},
    ],
    ids=["one-statement", "three-statements", "older-gap"],
)
def test_statement_lines_outside_the_period_do_not_count(
    run_statements: Runner, statements: dict[str, list[str]]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (l). Lines of 29 June and 2 October run on
    from and to the quarter's: golden figures (opening 20,000.00, closing 27,898.00), no finding. A
    gap between May and June (7,000.00, then 19,000.00) is not this period's and is not
    mentioned."""
    task, files = run_statements(statements)
    _assert_golden(task, files, statements)
    assert _findings(task, files) == []


@pytest.mark.parametrize(
    ("statements", "lineage", "finding", "totals"),
    [
        (
            {"june.csv": [BEFORE], "aug-sep.csv": AUGUST + SEPTEMBER},
            [*_at("june.csv", 2), *_at("aug-sep.csv", 2)],
            {
                "date_before": "2026-06-29",
                "date_after": "2026-08-12",
                "balance_before": "20000.00",
                "balance_after": "23938.00",
                "difference": "3938.00",
            },
            {
                "opening_balance_per_bank": "23938.00",
                "closing_balance_per_bank": "27898.00",
                "bank_net_movement": "3960.00",
                "missing_in_feed_total": "3300.00",
                "not_on_statement_total": "3938.00",
                "unexplained_difference": "0.00",
            },
        ),
        (
            {"jul-aug.csv": JULY + AUGUST, "october.csv": [AFTER]},
            [*_at("jul-aug.csv", 7), *_at("october.csv", 2)],
            {
                "date_before": "2026-08-20",
                "date_after": "2026-10-02",
                "balance_before": "29988.00",
                "balance_after": "27898.00",
                "difference": "-2090.00",
            },
            {
                "opening_balance_per_bank": "20000.00",
                "closing_balance_per_bank": "29988.00",
                "bank_net_movement": "9988.00",
                "missing_in_feed_total": "0.00",
                "not_on_statement_total": "-5390.00",
                "unexplained_difference": "0.00",
            },
        ),
    ],
    ids=["july-missing", "september-missing"],
)
def test_gap_at_the_edge_of_the_period_is_flagged(
    run_statements: Runner,
    statements: dict[str, list[str]],
    lineage: list[dict[str, str]],
    finding: dict[str, str],
    totals: dict[str, str],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0056 variants" (m). The first or last month was not uploaded
    but a statement beyond it was, and its balance does not run on to the quarter's. The missing
    movement may lie outside the period, so the run is not refused; it is never silent either
    (CLAUDE.md non-negotiable 5): the finding and the summary say where."""
    task, files = run_statements(statements)
    assert task["outcome"] == "ok", task["summary"]
    got = result_data(task).get("totals") or {}
    assert {k: got.get(k) for k in totals} == totals
    assert _findings(task, files) == [_finding("balances_do_not_run_on", lineage, **finding)]
    assert all(finding[k] in task["summary"] for k in ("date_before", "date_after")), task["summary"]


# -- ISS-0059 and ISS-0060 variants: a balance left blank on one copy ------------------------------

SEPT_5_BLANK = [_blank(row) if n == 8 else row for n, row in LINE.items()]
NO_BALANCES = [_blank(row) for row in QUARTER]
REFUND = "31/07/2026,ACCOUNT KEEPING FEE REFUND,,22.00,23938.00"
# The bank's August and September when the 22.00 fee was charged twice on 31 July (README (q)).
AFTER_TWO_FEES = [
    "12/08/2026,PAYMENT FROM JARRAH BUILDERS,,8800.00,32716.00",
    "20/08/2026,HARDWARE WHOLESALE,2750.00,,29966.00",
    "05/09/2026,ELECTRICITY RETAILER,990.00,,28976.00",
    "18/09/2026,PAYMENT FROM TUART KITCHENS,,3300.00,32276.00",
    "30/09/2026,ATO BPAY,4400.00,,27876.00",
]


def _upload_orders(statements: dict[str, list[str]]) -> list[dict[str, list[str]]]:
    return [statements, dict(reversed(statements.items()))]


def _assert_totals(task: dict[str, Any], want: dict[str, str]) -> None:
    assert task["outcome"] == "ok", task["summary"]
    totals = result_data(task).get("totals") or {}
    assert {k: totals.get(k) for k in want} == want


@pytest.mark.parametrize("order", [0, 1], ids=["blank-copy-last", "blank-copy-first"])
@pytest.mark.parametrize("blank", [2, 8, 10], ids=["first-line", "5-september", "last-line"])
def test_blank_on_one_copy_takes_the_balance_of_the_other(
    run_statements: Runner, blank: int, order: int
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0059 and ISS-0060 variants" (n). The quarter uploaded twice, one
    copy with one Balance blank. The other eight lines are the same on both with their balances, so
    they are the same statement: the golden result, opening 20,000.00 and closing 27,898.00 included
    even when it is the first or last line that is blank on the copy cited, and only
    ``repeated_lines``."""
    copy = [_blank(row) if n == blank else row for n, row in LINE.items()]
    statements = _upload_orders({"quarter.csv": QUARTER, "copy.csv": copy})[order]
    task, files = run_statements(statements)
    _assert_golden(task, files, statements)
    assert _findings(task, files) == [_finding("repeated_lines", _at(list(statements)[1], *range(2, 11)))]


@pytest.mark.parametrize(
    ("period", "totals", "aside"),
    [
        (JULY_PERIOD, ("20000.00", "23938.00", "3938.00"), (2, 3, 4, 5)),
        (("2026-08-01", "2026-08-31"), ("23938.00", "29988.00", "6050.00"), (6, 7)),
    ],
    ids=["july", "august"],
)
def test_blank_outside_the_period_does_not_undo_an_overlap(
    run_statements: Runner, period: tuple[str, str], totals: tuple[str, str, str], aside: tuple[int, ...]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0059 and ISS-0060 variants" (n). The same two files, for July and
    for August alone. What is blank is a September line, and only lines of the period matter: the
    month's own opening, closing and net, each line once, no break between a line and its copy."""
    task, files = run_statements({"quarter.csv": QUARTER, "copy.csv": SEPT_5_BLANK}, period=period)
    opening, closing, net = totals
    _assert_totals(
        task,
        {
            "opening_balance_per_bank": opening,
            "closing_balance_per_bank": closing,
            "bank_net_movement": net,
            "unexplained_difference": "0.00",
        },
    )
    assert _findings(task, files) == [_finding("repeated_lines", _at("copy.csv", *aside))]


def test_reversal_on_two_statements_is_counted_once(run_statements: Runner) -> None:
    """Golden: au-reco-2026q1 README "ISS-0059 and ISS-0060 variants" (o), July. On 31 July the bank charged
    the fee again (23,916.00) and refunded it (23,938.00). Two later statements both have both lines
    with their balances; the line of 12 August is blank on one. Counted twice the two lines still net to nil, so
    no balance shows it: they must be recognised, not checked afterwards. One -22.00 and one 22.00
    ``missing_in_feed``, never two of each."""
    both = [SECOND_FEE, REFUND]
    statements = {"july.csv": JULY, "first.csv": [*both, LINE[6]], "second.csv": [*both, _blank(LINE[6])]}
    task, files = run_statements(statements, period=JULY_PERIOD)
    want = {
        "opening_balance_per_bank": "20000.00",
        "closing_balance_per_bank": "23938.00",
        "bank_net_movement": "3938.00",
        "missing_in_feed_total": "0.00",
        "unexplained_difference": "0.00",
    }
    _assert_totals(task, want)
    missing = [
        m for m in require_list(result_data(task), "mismatches", task) if m["category"] == "missing_in_feed"
    ]
    assert sorted(m["amount"] for m in missing) == ["-22.00", "22.00"]
    assert _findings(task, files) == [_finding("repeated_lines", _at("second.csv", 2, 3))]


@pytest.mark.parametrize("order", [0, 1], ids=["earlier-export-first", "later-export-first"])
@pytest.mark.parametrize("since", [0, 3], ids=["from-1-july", "from-31-july"])
def test_export_made_during_a_day_and_a_later_one(run_statements: Runner, since: int, order: int) -> None:
    """Golden: au-reco-2026q1 README "ISS-0059 and ISS-0060 variants" (p), July. A bank that prints a balance
    on the last line of each day only. The first export was made during 31 July, after one fee, so
    that line shows 23,938.00; the later one has the day's second fee, so it shows 23,916.00 there and
    leaves the first fee blank. The two may share all of July or that one line only. It is one fee:
    23,938.00 - 22.00 = 23,916.00, where counting it again would give 23,894.00. Bank net 3,916.00,
    one ``missing_in_feed`` of -22.00, as in "ISS-0056 variants" (d)."""
    later = [*JULY[:3], _blank(LINE[5]), SECOND_FEE, *AFTER_TWO_FEES[:2]][since:]
    statements = _upload_orders({"earlier.csv": JULY, "later.csv": later})[order]
    task, files = run_statements(statements, period=JULY_PERIOD)
    want = {
        "opening_balance_per_bank": "20000.00",
        "closing_balance_per_bank": "23916.00",
        "bank_net_movement": "3916.00",
        "missing_in_feed_total": "-22.00",
        "unexplained_difference": "0.00",
    }
    _assert_totals(task, want)
    shared = (
        _at("later.csv", *range(2, 6 - since)) if order == 0 else _at("earlier.csv", *range(2 + since, 6))
    )
    assert _findings(task, files) == [_finding("repeated_lines", shared)]


@pytest.mark.parametrize("order", [0, 1], ids=["july-first", "july-last"])
@pytest.mark.parametrize("fees", [1, 2])
def test_balances_tell_one_payment_from_two(run_statements: Runner, fees: int, order: int) -> None:
    """Golden: au-reco-2026q1 README "ISS-0059 and ISS-0060 variants" (q). July ends with the 22.00 fee at
    23,938.00; the next statement starts with a 22.00 fee of the same day without a balance. If its
    next line shows 32,738.00 (23,938.00 + 8,800.00) it is the same fee, counted once: the golden
    result. If it shows 32,716.00, 22.00 less, the bank charged two: both counted, bank net 7,876.00,
    closing 27,876.00, and nothing to report. Neither is a guess: each balance fits one count only."""
    after = AUGUST + SEPTEMBER if fees == 1 else AFTER_TWO_FEES
    statements = _upload_orders({"july.csv": JULY, "later.csv": [_blank(LINE[5]), *after]})[order]
    task, files = run_statements(statements)
    if fees == 1:
        _assert_golden(task, files, statements)
        aside = _at("later.csv", 2) if order == 0 else _at("july.csv", 5)
        assert _findings(task, files) == [_finding("repeated_lines", aside)]
        return
    want = {
        "opening_balance_per_bank": "20000.00",
        "closing_balance_per_bank": "27876.00",
        "bank_net_movement": "7876.00",
        "missing_in_feed_total": "3278.00",
        "unexplained_difference": "0.00",
    }
    _assert_totals(task, want)
    assert _findings(task, files) == []


def test_repeat_settled_by_the_balances_of_one_statement(run_statements: Runner) -> None:
    """Golden: au-reco-2026q1 README "ISS-0059 and ISS-0060 variants" (s); until 2026-12-23 this was "ISS-0056
    variants" (j) with balances on one, and unknown. July-August states its balances, August-September
    none. From 23,938.00 to 32,738.00 and 29,988.00 there is room for one 8,800.00 and one -2,750.00,
    so August is there once. September is on the second statement only and nothing checks it:
    closing null, ``balance_not_stated``."""
    statements = {"jul-aug.csv": JULY + AUGUST, "aug-sep.csv": [_blank(r) for r in AUGUST + SEPTEMBER]}
    task, files = run_statements(statements)
    _assert_golden(task, files, statements, {"closing_balance_per_bank": None})
    assert _findings(task, files) == as_sorted(
        [
            _finding("repeated_lines", _at("aug-sep.csv", 2, 3)),
            _finding("balance_not_stated", _at("aug-sep.csv", 4, 5, 6)),
        ]
    )


_HALVES = {"jul-aug.csv": NO_BALANCES[:6], "aug-sep.csv": NO_BALANCES[4:]}
_STATED = {"stated.csv": QUARTER}
_MONTHS = {"jul.csv": JULY, "aug.csv": AUGUST, "sep.csv": SEPTEMBER}


@pytest.mark.parametrize(
    ("statements", "aside"),
    [
        ({"blank.csv": NO_BALANCES, **_STATED}, _at("stated.csv", *range(2, 11))),
        ({**_STATED, "blank.csv": NO_BALANCES}, _at("blank.csv", *range(2, 11))),
        (
            {"blank.csv": NO_BALANCES, **_MONTHS},
            [*_at("jul.csv", 2, 3, 4, 5), *_at("aug.csv", 2, 3), *_at("sep.csv", 2, 3, 4)],
        ),
        ({**_HALVES, **_STATED}, [*_at("aug-sep.csv", 2, 3), *_at("stated.csv", *range(2, 11))]),
        ({**_STATED, **_HALVES}, [*_at("jul-aug.csv", *range(2, 8)), *_at("aug-sep.csv", *range(2, 7))]),
    ],
    ids=[
        "advised-upload",
        "with-balances-first",
        "advised-upload-monthly",
        "after-unknown",
        "before-unknown",
    ],
)
def test_statement_with_balances_added_to_one_without(
    run_statements: Runner, statements: dict[str, list[str]], aside: list[dict[str, str]]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0059 and ISS-0060 variants" (t). What ``balance_not_stated`` and
    ``repeat_not_settled`` advise: upload a statement with balances. Added to the quarter without
    balances, or to the two unsettled halves, in any order, it settles them: the golden result with
    opening 20,000.00 and closing 27,898.00, and only ``repeated_lines``. Source: CLAUDE.md
    non-negotiable 5; ISS-0060 (a suggested_fix leads somewhere)."""
    task, files = run_statements(statements)
    _assert_golden(task, files, statements)
    assert _findings(task, files) == [_finding("repeated_lines", aside)]


def test_balances_for_part_of_the_period_leave_the_rest_unchecked(run_statements: Runner) -> None:
    """Golden: au-reco-2026q1 README "ISS-0059 and ISS-0060 variants" (u). Only August's statement with
    balances is added to the quarter without: no worse than before. August is settled; July and
    September are still reported as unchecked, opening and closing still null."""
    statements = {"blank.csv": NO_BALANCES, "aug.csv": AUGUST}
    task, files = run_statements(statements)
    nulls = {"opening_balance_per_bank": None, "closing_balance_per_bank": None}
    _assert_golden(task, files, statements, nulls)
    assert _findings(task, files) == as_sorted(
        [
            _finding("repeated_lines", _at("aug.csv", 2, 3)),
            _finding("balance_not_stated", _at("blank.csv", 2, 3, 4, 5, 8, 9, 10)),
        ]
    )


@pytest.mark.parametrize("fees", [1, 2])
def test_advised_statement_settles_a_repeat_either_way(run_statements: Runner, fees: int) -> None:
    """Golden: au-reco-2026q1 README "ISS-0059 and ISS-0060 variants" (r), after its advice was followed. The
    unknown case with nothing stated after 31 July, plus a statement from 31 July on that shows every
    balance. It settles all three: one fee gives the golden bank net 7,898.00, two give 7,876.00."""
    after = AUGUST + SEPTEMBER if fees == 1 else AFTER_TWO_FEES
    first = LINE[5] if fees == 1 else SECOND_FEE
    statements = {
        "july.csv": JULY,
        "from-31-july.csv": [_blank(r) for r in (LINE[5], *AUGUST, *SEPTEMBER)],
        "advised.csv": [first, *after],
    }
    task, files = run_statements(statements)
    net, closing = ("7898.00", "27898.00") if fees == 1 else ("7876.00", "27876.00")
    want = {
        "opening_balance_per_bank": "20000.00",
        "closing_balance_per_bank": closing,
        "bank_net_movement": net,
        "unexplained_difference": "0.00",
    }
    _assert_totals(task, want)
    later = [*_at("advised.csv", *range(2, 8))]
    aside = [*_at("from-31-july.csv", 2), *later] if fees == 1 else later
    assert _findings(task, files) == [_finding("repeated_lines", aside)]


# -- ISS-0058 variants: single days whose order or copies nothing settles --------------------------

CARD_AFTER_TWO = "31/07/2026,CARD FEE,5.00,,23911.00"
REFUND_AFTER_CARD = "31/07/2026,ACCOUNT KEEPING FEE REFUND,,22.00,23933.00"
REFUND_OF_FIRST = "31/07/2026,ACCOUNT KEEPING FEE REFUND,,22.00,23960.00"
FEE_3_AUG = "03/08/2026,ACCOUNT KEEPING FEE,22.00,,23916.00"
REFUND_3_AUG = "03/08/2026,ACCOUNT KEEPING FEE REFUND,,22.00,23938.00"
CARD_3_AUG = "03/08/2026,CARD FEE,5.00,,23933.00"
FEE_BLANK = _blank(LINE[5])


@pytest.mark.parametrize(
    ("beside", "ends"),
    [
        ({}, (None, None)),
        ({"july.csv": JULY}, ("20000.00", "23938.00")),
        ({"august.csv": AUGUST}, ("23938.00", "23938.00")),
    ],
    ids=["alone", "with-the-days-before", "with-the-days-after"],
)
def test_day_that_runs_on_both_ways(
    run_statements: Runner, beside: dict[str, list[str]], ends: tuple[str | None, str | None]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0058 variants" (v), July. A statement of 31 July with a fee and
    its refund, nothing else: 23,938.00 to 23,916.00 and back, or 23,916.00 to 23,938.00 and back.
    Its movement is nil either way, its opening and closing balance are not known: null, and
    ``line_order_not_settled``. The days before it, or those after it, settle both."""
    task, files = run_statements({"day.csv": [SECOND_FEE, REFUND], **beside}, period=JULY_PERIOD)
    assert task["outcome"] == "ok", task["summary"]
    totals = result_data(task)["totals"]
    assert (totals["opening_balance_per_bank"], totals["closing_balance_per_bank"]) == ends
    assert totals["bank_net_movement"] == ("3938.00" if "july.csv" in beside else "0.00")
    settled = [] if beside else [_finding("line_order_not_settled", _at("day.csv", 2, 3))]
    assert _findings(task, files) == settled


# Two files that share one line, and the days before them; then what the bank had from 15 July to 12 August.
_EITHER_DIRECTION = {"day.csv": [SECOND_FEE, REFUND], "later.csv": [SECOND_FEE, *AFTER_TWO_FEES]}
_FIRST_OR_LAST = {"day.csv": [LINE[5]], "later.csv": [REFUND_OF_FIRST, LINE[5], *AUGUST, *SEPTEMBER]}


@pytest.mark.parametrize("order", [0, 1], ids=["later-last", "later-first"])
@pytest.mark.parametrize(
    ("statements", "in_doubt"),
    [
        (_EITHER_DIRECTION, [*_at("day.csv", 2), *_at("later.csv", 2)]),
        ({"july.csv": JULY, **_EITHER_DIRECTION}, [*_at("day.csv", 2), *_at("later.csv", 2)]),
        (_FIRST_OR_LAST, [*_at("day.csv", 2), *_at("later.csv", 3)]),
        ({"july.csv": JULY[:3], **_FIRST_OR_LAST}, [*_at("day.csv", 2), *_at("later.csv", 3)]),
    ],
    ids=[
        "either-direction",
        "either-direction-and-the-days-before",
        "first-or-last-of-three",
        "first-or-last-of-three-and-the-days-before",
    ],
)
def test_one_day_statement_that_fits_in_two_places(
    run_statements: Runner, statements: dict[str, list[str]], in_doubt: list[dict[str, str]], order: int
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0058 variants" (w). On 31 July a fee is charged, refunded and
    charged again, so two of its lines have one date, amount and Balance. A file of a part of that day
    and one that goes on to September share one such line: the same one, or the first and the last of
    the three. The balances of the two files fit both, and the totals differ by 22.00. A file of the days
    before could tell which, but files of other days are not asked (contract, "Which statements are
    uploaded decides"). Source: CLAUDE.md non-negotiable 5: unknown, not counted once on a guess, and no
    break where nothing is missing."""
    task, files = run_statements(_upload_orders(statements)[order])
    _assert_unknown(task)
    assert _findings(task, files) == [_finding("repeat_not_settled", in_doubt)]


@pytest.mark.parametrize(
    ("statements", "advised", "totals"),
    [
        (
            {"july.csv": JULY, **_EITHER_DIRECTION},
            [LINE[4], LINE[5], SECOND_FEE, REFUND, SECOND_FEE, AFTER_TWO_FEES[0]],
            ("27876.00", "7876.00", "3278.00"),
        ),
        (
            {"july.csv": JULY[:3], **_FIRST_OR_LAST},
            [LINE[4], LINE[5], REFUND_OF_FIRST, LINE[5], LINE[6]],
            ("27898.00", "7898.00", "3300.00"),
        ),
        (
            {
                "july.csv": JULY[:3],
                "day.csv": [FEE_BLANK, FEE_BLANK, CARD_AFTER_TWO],
                "copy.csv": [FEE_BLANK, CARD_AFTER_TWO],
            },
            [LINE[4], LINE[5], SECOND_FEE, CARD_AFTER_TWO, "12/08/2026,DEPOSIT,,8800.00,32711.00"],
            ("32711.00", "12711.00", "-27.00"),
        ),
    ],
    ids=["either-direction", "first-or-last-of-three", "cell-by-cell"],
)
def test_advised_statement_settles_a_one_day_statement(
    run_statements: Runner,
    statements: dict[str, list[str]],
    advised: list[str],
    totals: tuple[str, str, str],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0058 variants" (w) and (z), after the advice was followed: a
    statement with every balance from an earlier day than the lines in doubt to a later one. It has
    each of them in its place, so every other file is a copy of a part of it."""
    task, files = run_statements({**statements, "advised.csv": advised})
    closing, net, missing = totals
    want = {
        "opening_balance_per_bank": "20000.00",
        "closing_balance_per_bank": closing,
        "bank_net_movement": net,
        "missing_in_feed_total": missing,
        "unexplained_difference": "0.00",
    }
    _assert_totals(task, want)
    assert {f["finding"] for f in _findings(task, files)} == {"repeated_lines"}


@pytest.mark.parametrize("order", [0, 1], ids=["longer-first", "longer-last"])
@pytest.mark.parametrize(
    ("longer", "other", "closing", "aside"),
    [
        (
            [*JULY, FEE_3_AUG, REFUND_3_AUG],
            [FEE_3_AUG, REFUND_3_AUG, CARD_3_AUG],
            "23933.00",
            ((6, 7), (2, 3)),
        ),
        (
            [*JULY, FEE_3_AUG, REFUND_3_AUG, CARD_3_AUG],
            [FEE_3_AUG, REFUND_3_AUG],
            "23933.00",
            ((6, 7), (2, 3)),
        ),
        ([*JULY, FEE_3_AUG, REFUND_3_AUG], [REFUND_3_AUG, FEE_3_AUG], "23938.00", ((6, 7), (2, 3))),
    ],
    ids=["exported-during-the-day", "a-part-of-the-day", "listed-the-other-way-round"],
)
def test_day_that_comes_back_to_its_balance_is_counted_once(
    run_statements: Runner,
    longer: list[str],
    other: list[str],
    closing: str,
    aside: tuple[tuple[int, ...], tuple[int, ...]],
    order: int,
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0058 variants" (x), 1 July to 3 August. A fee of 3 August and its
    refund are on two files with their balances. The second could go on where the first ends,
    23,938.00, but the two lines net to nil, so the totals are the same either way: one fee and one
    refund, as in "ISS-0059 and ISS-0060 variants" (o)."""
    statements = _upload_orders({"longer.csv": longer, "other.csv": other})[order]
    task, files = run_statements(statements, period=("2026-07-01", "2026-08-03"))
    net = str(Decimal(closing) - Decimal("20000.00"))
    want = {
        "opening_balance_per_bank": "20000.00",
        "closing_balance_per_bank": closing,
        "bank_net_movement": net,
        "unexplained_difference": "0.00",
    }
    _assert_totals(task, want)
    copies = _at("other.csv", *aside[1]) if order == 0 else _at("longer.csv", *aside[0])
    assert _findings(task, files) == [_finding("repeated_lines", copies)]


_AROUND_A_CARD_FEE = {"fee.csv": [SECOND_FEE], "refund.csv": [REFUND_AFTER_CARD]}


@pytest.mark.parametrize("order", [0, 1], ids=["blank-last", "blank-first"])
@pytest.mark.parametrize(
    ("beside", "opening", "net"),
    [({}, "23938.00", "-5.00"), ({"july.csv": JULY}, "20000.00", "3933.00")],
    ids=["three-files", "with-the-days-before"],
)
def test_one_day_statement_without_balances_between_two_others_is_named(
    run_statements: Runner, beside: dict[str, list[str]], opening: str, net: str, order: int
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0058 variants" (y), July. Three files of 31 July with one line
    each: a fee (23,916.00), a card fee of 5.00 without a balance, a refund (23,933.00). The card fee
    closes the gap: 23,916.00 - 5.00 + 22.00 = 23,933.00. So no break is named; that it stands there rests on its
    fitting only, and ``placed_by_fit`` says so (ISS-0093, the user's decision of 2026-12-30)."""
    statements = {**beside, **_AROUND_A_CARD_FEE, "card.csv": [_blank(CARD_FEE)]}
    task, files = run_statements(_upload_orders(statements)[order], period=JULY_PERIOD)
    want = {
        "opening_balance_per_bank": opening,
        "closing_balance_per_bank": "23933.00",
        "bank_net_movement": net,
        "unexplained_difference": "0.00",
    }
    _assert_totals(task, want)
    assert _findings(task, files) == [_finding("placed_by_fit", _at("card.csv", 2))]


@pytest.mark.parametrize(
    ("beside", "card"),
    [
        ({}, "31/07/2026,CARD FEE,8.00,,"),
        ({}, "30/07/2026,CARD FEE,5.00,,"),
        ({"july.csv": JULY}, "31/07/2026,CARD FEE REFUND,,5.00,"),
    ],
    ids=["another-amount", "another-day", "the-other-sign"],
)
def test_gap_that_no_statement_closes_is_still_a_break(
    run_statements: Runner, beside: dict[str, list[str]], card: str
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0058 variants" (y), July. The same two files around a gap of
    5.00, and a line without a balance that does not close it: something is missing. Source: CLAUDE.md
    non-negotiable 5."""
    task, files = run_statements({**beside, **_AROUND_A_CARD_FEE, "card.csv": [card]}, period=JULY_PERIOD)
    _assert_unknown(task)
    assert "balances_do_not_run_on" in {f["finding"] for f in _findings(task, files)}


@pytest.mark.parametrize("order", [0, 1], ids=["longer-first", "longer-last"])
@pytest.mark.parametrize("around", [False, True], ids=["alone", "with-the-days-around"])
def test_one_day_statement_that_lies_in_another_cell_by_cell(
    run_statements: Runner, around: bool, order: int
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0058 variants" (z), July. Source: the user's decision of
    2026-12-25 (ISS-0058 point 7). Two files of 31 July: fee, fee, card fee (23,911.00); and fee, card
    fee (23,911.00), the fees without a balance. The second is the end of the first, or, listed newest
    first, the same card fee and a third fee after it. Nothing shows which. With the days around it
    the bank has three fees (23,889.00 before 12 August): still no break, because nothing is missing."""
    statements = {
        "day.csv": [FEE_BLANK, FEE_BLANK, CARD_AFTER_TWO],
        "other.csv": [FEE_BLANK, CARD_AFTER_TWO],
    }
    if around:
        after = "12/08/2026,PAYMENT FROM JARRAH BUILDERS,,8800.00,32689.00"
        statements = {"before.csv": JULY[:3], **statements, "after.csv": [after]}
    task, files = run_statements(_upload_orders(statements)[order], period=JULY_PERIOD)
    _assert_unknown(task)
    in_doubt = [*_at("day.csv", 2, 3, 4), *_at("other.csv", 2, 3)]
    assert _findings(task, files) == [_finding("repeat_not_settled", in_doubt)]


@pytest.mark.parametrize(
    ("longer", "other", "aside"),
    [
        (
            [FEE_BLANK, FEE_BLANK, CARD_AFTER_TWO],
            [FEE_BLANK, CARD_AFTER_TWO, "12/08/2026,DEPOSIT,,8800.00,32711.00"],
            (2, 3),
        ),
        ([LINE[5], FEE_BLANK, CARD_AFTER_TWO], [SECOND_FEE, CARD_AFTER_TWO], (2, 3)),
        (
            [FEE_BLANK, FEE_BLANK, CARD_AFTER_TWO],
            [FEE_BLANK, FEE_BLANK, CARD_AFTER_TWO],
            (2, 3, 4),
        ),
        ([FEE_BLANK, CARD_FEE, FEE_BLANK], [FEE_BLANK, CARD_FEE], (2, 3)),
    ],
    ids=[
        "dates-show-the-direction",
        "balances-show-the-direction",
        "uploaded-twice",
        "same-lines-either-way",
    ],
)
def test_one_day_statement_with_a_blank_is_counted_once(
    run_statements: Runner, longer: list[str], other: list[str], aside: tuple[int, ...]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0058 variants" (z), July. What the user's decision leaves as it was:
    a blank does not matter where the direction of both is shown, where the two files are the same, or where
    both readings leave the same lines. Two fees and one card fee: -49.00."""
    task, files = run_statements({"day.csv": longer, "other.csv": other}, period=JULY_PERIOD)
    _assert_totals(task, {"bank_net_movement": "-49.00", "unexplained_difference": "0.00"})
    found = [f for f in _findings(task, files) if f["finding"] == "repeated_lines"]
    assert found == [_finding("repeated_lines", _at("other.csv", *aside))]


# -- ISS-0061 variants: a line stated alike, and a third statement of that day ---------------------


def _july(opening: str, *lines: tuple[int, str]) -> list[str]:
    """Rows of one account from ``opening`` on: (day of July, signed amount), each with its balance."""
    balance, rows = Decimal(opening), []
    for day, amount in lines:
        balance += Decimal(amount)
        cells = f"{amount[1:]}," if amount.startswith("-") else f",{amount}"
        rows.append(f"{day:02}/07/2026,LINE,{cells},{balance}")
    return rows


Ordered = tuple[tuple[str, ...], dict[str, Any], dict[str, str]]  # the names as uploaded, task, files


@pytest.fixture
def run_orders(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> Callable[..., list[Ordered]]:
    """Reconcile July (or ``period``) with these statements, uploaded in each of ``orders`` (default: every
    one), each time for a client of its own with the golden organisation."""

    def go(
        statements: dict[str, list[str]],
        orders: Iterable[Iterable[str]] | None = None,
        period: tuple[str, str] = JULY_PERIOD,
    ) -> list[Ordered]:
        h = harness_factory(LODGR_SIM_URL=start_simulator(golden(DATASET) / "sim"))
        tenant_id, _ = seed_reco_firm(h, DATASET)
        profile = load_json(golden(DATASET) / "clients.json")["clients"][0]["profile"]
        out = []
        for n, names in enumerate(orders or permutations(statements)):
            order, client_id = tuple(names), f"au-reco-order-{n}"
            h.seed_client(tenant_id, client_id, "Karri Joinery Pty Ltd (synthetic)", "au", None)
            assert h.put_profile(tenant_id, client_id, profile).status_code == 200
            files = {
                str(
                    upload_ok(h, tenant_id, client_id, name, _csv(statements[name], "\n"))["document_id"]
                ): name
                for name in order
            }
            out.append((order, reconcile(h, tenant_id, client_id, "ledger_vs_feed", *period), files))
        return out

    return go


# The bank's own record of each example, and the files cut from it.
_BANK_A = _july(
    "100.00", (1, "10.00"), (2, "10.00"), (2, "-10.00"), (2, "10.00"), (3, "10.00"), (3, "-10.00")
)
_BANK_B = _july(
    "100.00", (1, "-10.00"), (2, "-10.00"), (2, "10.00"), (2, "-10.00"), (3, "10.00"), (3, "10.00")
)
_BANK_C = _july("100.00", (2, "-13.00"), (2, "2.00"), (2, "11.00"), (2, "-13.00"), (2, "5.00"))
_FILES_A = {"a.csv": _BANK_A[:2], "b.csv": _BANK_A[2:5], "c.csv": _BANK_A[:2:-1]}
_FILES_B = {"a.csv": _BANK_B[3:], "b.csv": _BANK_B[:2], "c.csv": _BANK_B[2:5]}
_FILES_C = {"a.csv": [_BANK_C[1]], "b.csv": _BANK_C[3:], "c.csv": [_blank(_BANK_C[2])], "d.csv": [_BANK_C[0]]}


@pytest.mark.parametrize(
    ("statements", "one", "other"),
    [
        (_FILES_A, {"a.csv": 3}, {"b.csv": 3, "c.csv": 4}),
        (_FILES_B, {"b.csv": 3}, {"a.csv": 2, "c.csv": 3}),
        (_FILES_C, {"d.csv": 2}, {"b.csv": 2}),
    ],
    ids=["a-line-too-many", "a-false-break", "a-line-too-few"],
)
def test_line_stated_alike_that_a_third_statement_shows_to_be_two(
    run_orders: Callable[..., list[Ordered]],
    statements: dict[str, list[str]],
    one: dict[str, int],
    other: dict[str, int],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0061 variants" (aa), (ab), (ac), July, in every upload order.
    Source: the user's decision of 2026-12-26 and CLAUDE.md non-negotiable 5. Two files state a line of 2
    July with the same Balance. They are two lines, and the rest of the day, on one more file or on
    two (one of them without a balance), stands between them. Unknown, with ``repeat_not_settled`` for
    these two lines, each on the first upload that has it: no total, and no break where nothing is
    missing."""
    for order, task, files in run_orders(statements):
        _assert_unknown(task)
        first = [next(_at(name, line[name])[0] for name in order if name in line) for line in (one, other)]
        assert _findings(task, files) == [_finding("repeat_not_settled", first)], order


def test_other_days_do_not_settle_a_line_with_other_statements_between(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0061 variants" (ac), July, with a statement of 1 July that ends at
    100.00. It shows which of the two lines comes first, but files of other days settle no repeat
    (contract, "Which statements are uploaded decides"). No break from 100.00 to 87.00."""
    statements = {**_FILES_C, "before.csv": _july("95.00", (1, "5.00"))}
    for order, task, files in run_orders(statements, [statements, reversed(statements)]):
        _assert_unknown(task)
        in_doubt = [*_at("b.csv", 2), *_at("d.csv", 2)]
        assert _findings(task, files) == [_finding("repeat_not_settled", in_doubt)], order


def test_many_statements_between_two_leave_a_line_in_doubt(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0061 variants" (ad), July. A fee of 30.00 on 2 July, thirty receipts
    of 1.00 on a file each, and the same fee again, both ending at 70.00. However many statements stand
    between the two, and wherever a search for them gives up, the result is not an ok run with one fee, nor
    a break."""
    day = _july("70.00", *[(2, "1.00")] * 30)
    fee = _july("100.00", (2, "-30.00"))
    statements = {
        "first.csv": [*_july("95.00", (1, "5.00")), *fee],
        "last.csv": [*fee, *_july("70.00", (3, "5.00"))],
    }
    statements |= {f"receipt-{n:02}.csv": [row] for n, row in enumerate(day)}
    ((_, task, files),) = run_orders(statements, [statements])
    _assert_unknown(task)
    in_doubt = [*_at("first.csv", 3), *_at("last.csv", 2)]
    assert _findings(task, files) == [_finding("repeat_not_settled", in_doubt)]


@pytest.mark.parametrize(
    ("statements", "advised", "totals"),
    [
        (_FILES_A, _BANK_A, ("100.00", "120.00", "20.00")),
        (_FILES_B, _BANK_B, ("100.00", "100.00", "0.00")),
        (
            _FILES_C,
            [*_july("95.00", (1, "5.00")), *_BANK_C, *_july("92.00", (3, "1.00"))],
            ("95.00", "93.00", "-2.00"),
        ),
    ],
    ids=["a-line-too-many", "a-false-break", "a-line-too-few"],
)
def test_advised_statement_settles_a_line_with_others_between(
    run_orders: Callable[..., list[Ordered]],
    statements: dict[str, list[str]],
    advised: list[str],
    totals: tuple[str, str, str],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0061 variants" (aa), (ab), (ac), July, after the advice was followed:
    a statement with every balance from an earlier day than the lines in doubt to a later one, uploaded
    first or last. The totals are the bank's, and every other file is a copy of a part of it."""
    every = {**statements, "advised.csv": advised}
    keys = (
        "opening_balance_per_bank",
        "closing_balance_per_bank",
        "bank_net_movement",
        "unexplained_difference",
    )
    for _, task, files in run_orders(every, [every, reversed(every)]):
        _assert_totals(task, dict(zip(keys, (*totals, "0.00"), strict=True)))
        assert {f["finding"] for f in _findings(task, files)} == {"repeated_lines"}


_SHOP = _july("100.00", (1, "500.00"), (2, "-22.00"), (2, "-67.00"), (2, "-13.00"), (3, "-8.00"))
_THREE_DAYS = _july("95.00", (1, "5.00"), (2, "-10.00"), (2, "10.00"), (2, "-10.00"), (3, "-10.00"))
_NIL = _july("100.00", (1, "-22.00"), (2, "-22.00"), (2, "22.00"), (3, "5.00"))
_FEE_AND_CHARGE = _july("95.00", (2, "30.00"), (3, "-5.00"), (3, "-13.00"), (3, "13.00"))
_AGAIN = _july("95.00", (1, "5.00"), (2, "-10.00"), (2, "10.00"))


@pytest.mark.parametrize(
    ("statements", "totals"),
    [
        ({"a.csv": _SHOP[:3], "b.csv": _SHOP[1:], "c.csv": [_SHOP[3]]}, ("100.00", "490.00", "390.00")),
        (
            {"a.csv": _SHOP[:3], "b.csv": _SHOP[1:], "c.csv": [_blank(r) for r in _SHOP[1:4]]},
            ("100.00", "490.00", "390.00"),
        ),
        (
            {"a.csv": _FEE_AND_CHARGE[:2], "b.csv": [_FEE_AND_CHARGE[1]], "c.csv": _FEE_AND_CHARGE[:1:-1]},
            ("95.00", "120.00", "25.00"),
        ),
        (
            {"a.csv": _THREE_DAYS[:4], "b.csv": _THREE_DAYS[1:], "c.csv": _THREE_DAYS[1:4]},
            ("95.00", "80.00", "-15.00"),
        ),
        ({"a.csv": _NIL[:3], "b.csv": _NIL[1:], "c.csv": _NIL[2:0:-1]}, ("100.00", "83.00", "-17.00")),
        (
            {"a.csv": _AGAIN[:1], "b.csv": [_AGAIN[1]], "b-again.csv": [_AGAIN[1]], "c.csv": [_AGAIN[2]]},
            ("95.00", "100.00", "5.00"),
        ),
    ],
    ids=[
        "the-day-goes-on",
        "the-day-without-balances",
        "a-charge-and-its-reversal",
        "whole-days",
        "nets-to-nil",
        "uploaded-twice",
    ],
)
def test_overlap_that_no_other_statement_contradicts_is_counted_once(
    run_orders: Callable[..., list[Ordered]], statements: dict[str, list[str]], totals: tuple[str, str, str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0061 variants" (ae), July, in every upload order. Two files share a
    line, and a third one of that day does not fit between them as a second set would need it (or need not
    be asked: the shared lines net to nil, or the two are one file uploaded twice). Source: CLAUDE.md
    non-negotiable 5: what the statements settle is not called unknown."""
    keys = (
        "opening_balance_per_bank",
        "closing_balance_per_bank",
        "bank_net_movement",
        "unexplained_difference",
    )
    for _, task, files in run_orders(statements):
        _assert_totals(task, dict(zip(keys, (*totals, "0.00"), strict=True)))
        assert {f["finding"] for f in _findings(task, files)} == {"repeated_lines"}


def test_quarter_in_overlapping_exports_gives_the_golden_result(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0061 variants" (af). The golden statement in three exports that
    overlap over days and over parts of them, in every upload order: the golden totals, each copy
    reported."""
    statements = {
        "to-august.csv": [*JULY, *AUGUST],
        "middle.csv": QUARTER[3:7],
        "from-august.csv": QUARTER[4:],
    }
    for _, task, files in run_orders(statements, period=("2026-07-01", "2026-09-30")):
        _assert_totals(task, EXPECTED["totals"])
        assert {f["finding"] for f in _findings(task, files)} == {"repeated_lines"}


# -- ISS-0091 variants: several statements of one day without balances -------------------------------


def _files(rows: list[str], *cuts: str) -> dict[str, list[str]]:
    """Files a.csv, b.csv, ... cut from ``rows``: "2" is that line, "1-3" those lines, "~" before it leaves their
    balances out."""
    out = {}
    for letter, cut in zip("abcdefghijklmnop", cuts, strict=False):
        first, _, last = cut.lstrip("~").partition("-")
        lines = rows[int(first) - 1 : int(last or first)]
        out[f"{letter}.csv"] = [_blank(row) for row in lines] if cut.startswith("~") else lines
    return out


_TOTALS = (
    "opening_balance_per_bank",
    "closing_balance_per_bank",
    "bank_net_movement",
    "unexplained_difference",
)
_ENDING_AT_100 = {"june.csv": ["30/06/2026,LINE,,1.00,100.00"]}
_AROUND = _july("100.00", (1, "-5.00"), (1, "-13.00"), (1, "45.00"), (2, "-7.00"))
_IN_A_GAP = _july("100.00", (2, "30.00"), (2, "-20.00"), (2, "8.00"), (2, "-4.00"), (2, "9.00"))
_BY_CHANCE = _july("100.00", (1, "-5.00"), (1, "-13.00"), (1, "45.00"), (2, "-5.00"), (2, "5.00"))
_BOTH = _july(
    "100.00", (1, "1.00"), (2, "2.50"), (2, "-20.00"), (2, "8.00"), (2, "-4.00"), (2, "9.00"), (2, "0.70"),
    (3, "-1.00"),
)  # fmt: skip
_FOUR_DAYS = _july(
    "100.00", (1, "1.00"), (2, "2.50"), (2, "-20.00"), (2, "0.70"), (3, "6.00"), (3, "-3.10"), (4, "4.40"), (4, "11.00"),
    (4, "-12.00"), (4, "0.35"), (5, "1.00"),
)  # fmt: skip
_SIX = _july("100.00", (1, "1.00"), *[(2, f"{n}.{n}0") for n in range(1, 4)], (2, "-20.00"),
             *[(2, f"-{n}.0{n}") for n in range(5, 8)], (3, "-1.00"))  # fmt: skip
_SIX_IN_A_GAP = _july("100.00", (2, "1.00"), *[(2, f"{n}.{n}0") for n in range(1, 7)], (2, "-1.00"))
_FILES_AROUND = _files(_AROUND, "~1", "2", "~3", "4")
_FILES_IN_A_GAP = _files(_IN_A_GAP, "1-2", "~3", "~4", "5")
_FILES_BY_CHANCE = _files(_BY_CHANCE, "~1", "2", "~3", "4", "~5")
_FILES_OF_BOTH = _files(_BOTH, "1", "~2", "3", "~4", "~5", "6", "~7", "8")


def _thirty_by_chance() -> dict[str, list[str]]:
    """F of the README, the +45.00 in 28 files instead of one."""
    parts = [Decimal(n * n * 17 + 100 * n + 3) / (-100 if n % 3 == 0 else 100) for n in range(1, 28)]
    day = [(1, f"{amount}") for amount in (*parts, 45 - sum(parts))]
    rows = _july("100.00", (1, "-5.00"), (1, "-13.00"), *day, (2, "-5.00"), (2, "5.00"))
    return {
        f"{n:02}.csv": [row if row[-6:] in (",82.00", "122.00") else _blank(row)]
        for n, row in enumerate(rows)
    }


def _notes(notes: dict[str, str]) -> list[dict[str, Any]]:
    """Findings from their names and lines: "a:2 b:3" is line 2 of a.csv and line 3 of b.csv."""
    out = []
    for name, lines in notes.items():
        places = [line.split(":") for line in lines.split()]
        out.append(_finding(name, [_at(f"{file}.csv", int(n))[0] for file, n in places]))
    return as_sorted(out)


def _some_orders(statements: dict[str, list[str]]) -> list[list[str]]:
    """Every upload order of up to four files, of more a few."""
    names = list(statements)
    if len(names) < 5:
        return [list(order) for order in permutations(names)]
    return [names, names[::-1], names[1::2] + names[::2], sorted(names, key=lambda n: ord(n[0]) * 7 % 11)]


@pytest.mark.parametrize(
    ("statements", "totals", "notes"),
    [
        (_FILES_AROUND, (None, "120.00", "20.00"), {"balance_not_stated": "a:2", "placed_by_fit": "c:2"}),
        ({**_FILES_BY_CHANCE, **_ENDING_AT_100}, (None, None, "27.00"), {"balance_not_stated": "e:2"}),
        (_files(_FOUR_DAYS, "1", "~2", "3", "~4", "~5", "~6", "~7", "8-9", "~10", "11"), ("100.00", "91.85", "-8.15"), {}),
        (_files(_SIX, "1", "~2", "~3", "~4", "5", "~6", "~7", "~8", "9"), ("100.00", "68.42", "-31.58"), {}),
    ],
    ids=["one-each-named", "one-each-on-two-days", "four-days", "three-each"],
)  # fmt: skip
def test_statements_without_balances_before_and_after_the_others_of_their_day(
    run_orders: Callable[..., list[Ordered]],
    statements: dict[str, list[str]],
    totals: tuple[str | None, str | None, str],
    notes: dict[str, str],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0091 variants" (ag), (aj), (ak), (al), July. Source: CLAUDE.md non-negotiable 5. Of the
    files of a day that state no balance some belong before the one that does and some after it, on one day or on
    several. The days around leave one way in which every balance follows from the one before it. So no break is
    named and nothing is left open; a balance is null where the first or last line states none. ``placed_by_fit``
    stands where no earlier day states a balance (ISS-0093): the files of (ag) are also what is left of (at), where
    one is missing."""
    for order, task, files in run_orders(statements, _some_orders(statements)):
        _assert_totals(task, dict(zip(_TOTALS, (*totals, "0.00"), strict=True)))
        assert _findings(task, files) == _notes(notes), order


@pytest.mark.parametrize(
    ("statements", "totals", "notes"),
    [
        (_FILES_IN_A_GAP, ("100.00", "123.00", "23.00"), {"placed_by_fit": "b:2 c:2"}),
        (_FILES_OF_BOTH, ("100.00", "96.20", "-3.80"), {}),
        (
            _files(_SIX_IN_A_GAP, "1", "~2", "~3", "~4", "~5", "~6", "~7", "8"),
            ("100.00", "123.10", "23.10"),
            {"placed_by_fit": "b:2 c:2 d:2 e:2 f:2 g:2"},
        ),
    ],
    ids=["two-named", "two-and-one-on-either-side", "six-named"],
)
def test_two_statements_without_balances_close_a_gap_together(
    run_orders: Callable[..., list[Ordered]],
    statements: dict[str, list[str]],
    totals: tuple[str, str, str],
    notes: dict[str, str],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0091 variants" (ah), (am), (an), July. Source: CLAUDE.md non-negotiable 5. Two
    or more files without a balance close the gap between two others of their day, though none does alone; in one case
    another one stands before those and another after them. The files run on, so no break is named. In which order
    they stand in the gap is not known and changes nothing. That they stand there rests on their fitting only, and
    ``placed_by_fit`` says so (ISS-0093), but not between two days that state a balance."""
    for order, task, files in run_orders(statements, _some_orders(statements)):
        _assert_totals(task, dict(zip(_TOTALS, (*totals, "0.00"), strict=True)))
        assert _findings(task, files) == _notes(notes), order


@pytest.mark.parametrize("statements", [_FILES_BY_CHANCE, _thirty_by_chance()], ids=["five", "thirty-two"])
def test_an_end_is_open_when_the_place_of_a_statement_without_balances_is_not_settled(
    run_orders: Callable[..., list[Ordered]], statements: dict[str, list[str]]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0091 variants" (ai), July; the five files in every upload order. Source:
    CLAUDE.md non-negotiable 5 (never guess a value). The bank went from 100.00 to 127.00. With the -5.00 of 1 July
    after the -13.00 and the +5.00 before the -5.00 of 2 July the files run on as well, from 95.00 to 122.00. So
    neither balance is given, and ``line_order_not_settled`` says why; also where there are too many files to try every
    place. The movement is the same either way."""
    five = len(statements) == 5
    for order, task, files in run_orders(statements, None if five else _some_orders(statements)[:2]):
        _assert_totals(task, dict(zip(_TOTALS, (None, None, "27.00", "0.00"), strict=True)))
        lines = [_at(name, 2)[0] for name in statements]
        assert _findings(task, files) == [_finding("line_order_not_settled", lines)], order


@pytest.mark.parametrize(
    ("statements", "advised", "totals"),
    [
        (_FILES_AROUND, [*_AROUND, *_july("120.00", (3, "1.00"))], ("100.00", "121.00", "21.00")),
        (
            _FILES_IN_A_GAP,
            [*_july("99.00", (1, "1.00")), *_IN_A_GAP, *_july("123.00", (3, "1.00"))],
            ("99.00", "124.00", "25.00"),
        ),
        (_FILES_BY_CHANCE, [*_BY_CHANCE, *_july("127.00", (3, "1.00"))], ("100.00", "128.00", "28.00")),
    ],
    ids=["one-each", "two-in-a-gap", "by-chance"],
)
def test_advised_statement_settles_statements_without_balances(
    run_orders: Callable[..., list[Ordered]],
    statements: dict[str, list[str]],
    advised: list[str],
    totals: tuple[str, str, str],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0091 variants" (ag), (ah), (ai), July, after the advice was followed: a statement
    with every balance, from the day before (30 June where the lines begin on 1 July) to the day after, uploaded first
    or last. Every other file is a copy of a part of it, and the totals are the bank's."""
    if advised[0].startswith("01/07/2026,LINE,5.00"):
        advised = [*_ENDING_AT_100["june.csv"], *advised]
    every = {**statements, "advised.csv": advised}
    for _, task, files in run_orders(every, [every, reversed(every)]):
        _assert_totals(task, dict(zip(_TOTALS, (*totals, "0.00"), strict=True)))
        assert {f["finding"] for f in _findings(task, files)} == {"repeated_lines"}


_GAP_OF_EIGHT = {"a.csv": _IN_A_GAP[:2], "d.csv": _july("118.00", (2, "9.00"))}


def _no_balance(*lines: tuple[int, str]) -> list[str]:
    return [_blank(row) for row in _july("0.00", *lines)]


@pytest.mark.parametrize(
    "statements",
    [
        {name: rows for name, rows in _FILES_IN_A_GAP.items() if name != "c.csv"},
        _FILES_IN_A_GAP | {"c.csv": _no_balance((2, "-5.00"))},
        _FILES_IN_A_GAP | {"c.csv": _no_balance((1, "-4.00"))},
        _GAP_OF_EIGHT | {"b.csv": _no_balance((2, "4.00")), "again.csv": _no_balance((2, "4.00"))},
        _GAP_OF_EIGHT | {"b.csv": _no_balance((2, "8.00"), (2, "1.00"))},
        _FILES_AROUND | {"a.csv": _no_balance((1, "-6.00"))} | _ENDING_AT_100,
    ],
    ids=["one-is-missing", "another-amount", "another-day", "one-file-twice", "a-part-of-a-file", "no-place"],
)
def test_gap_that_several_statements_do_not_close_is_still_a_break(
    run_orders: Callable[..., list[Ordered]], statements: dict[str, list[str]]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0091 variants" (ao), July. Source: CLAUDE.md non-negotiable 5. Files without
    balances that no order of the day makes run on: one of those that would is missing, has another amount or is of
    another day; one counts once however often it was uploaded, and only as a whole; or the balances around leave no
    place for it. Something is missing, and it is still said."""
    for order, task, files in run_orders(statements, _some_orders(statements)):
        found = {f["finding"] for f in _findings(task, files)}
        if "june.csv" in statements and task["outcome"] == "ok":
            assert "balances_do_not_run_on" in found, order  # between 30 June and the period
            continue
        _assert_unknown(task)
        assert "balances_do_not_run_on" in found and "repeat_not_settled" not in found, order


def test_a_line_that_may_be_on_two_statements_stays_in_doubt_beside_a_gap(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0091 variants" (ap), July. Source: ISS-0059 ruling ("either way:
    ``repeat_not_settled``"). The files of (ah), and the +9.00 once more on a file without a balance: it is the last line
    again, or one more payment after it. That files may stand in more places settles no repeat."""
    statements = _FILES_IN_A_GAP | {"e.csv": _no_balance((2, "9.00"))}
    for order, task, files in run_orders(statements, _some_orders(statements)):
        _assert_unknown(task)
        in_doubt = [*_at("d.csv", 2), *_at("e.csv", 2)]
        assert _findings(task, files) == [_finding("repeat_not_settled", in_doubt)], order


@pytest.mark.parametrize("place", ["alone", "between-two-days", "in-a-gap"])
def test_too_many_statements_without_balances_to_try_every_place(
    run_orders: Callable[..., list[Ordered]], place: str
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0091 variants" (aq), July. Fifteen files without a balance belong before the one that
    states one and fifteen after it, or all thirty between two: a thousand million ways to choose, so a build that tries
    them all does not come to an end here. What is not tried is not settled. Either the result is right, or the
    balances are null, or a break is named, and then never without ``line_order_not_settled`` beside it."""
    amounts = [Decimal(n * n * 17 + 100 * n + 3) / (-100 if n % 3 == 0 else 100) for n in range(1, 31)]
    day = [(2, f"{amount}") for amount in amounts]
    middle = (
        [(2, "-20.00"), *day, (2, "-7.00")] if place == "in-a-gap" else [*day[:15], (2, "-20.00"), *day[15:]]
    )
    rows = _july("100.00", *([] if place == "alone" else [(1, "1.00")]), *middle, (3, "-1.00"))
    if place == "alone":
        rows.pop()
    stated = (",1.00,101.00", ",20.00,,", ",7.00,,", ",1.00,,")
    statements = {
        f"{n:02}.csv": [row if any(cells in row for cells in stated) else _blank(row)]
        for n, row in enumerate(rows)
    }
    closing = rows[-1].rsplit(",", 1)[1]
    ((_, task, files),) = run_orders(statements, [statements])
    found = {f["finding"] for f in _findings(task, files)}
    if place != "alone" and task["outcome"] == "unknown":
        _assert_unknown(task)
        assert found == {"balances_do_not_run_on", "line_order_not_settled"}
        return
    ends = (None, None) if place == "alone" else ("100.00", closing)
    net = f"{Decimal(closing) - 100}"
    _assert_totals(task, dict(zip(_TOTALS, (*ends, net, "0.00"), strict=True)))
    assert place != "alone" or "line_order_not_settled" in found


# -- ISS-0093 variants: statements that stand where they do only because they fit --------------------

_IN_DOUBT = _july(
    "100.00", (2, "15.00"), (2, "-20.00"), (2, "30.00"), (2, "15.00"), (2, "5.00"), (2, "-30.00")
)
_SILENT = _july("100.00", (2, "15.00"), (2, "30.00"), (2, "-5.00"), (2, "-20.00"), (2, "5.00"))
_THREE_GAPS = _july(
    "100.00", (2, "10.00"), (2, "3.00"), (2, "1.50"), (2, "-2.00"), (3, "20.00"), (3, "-4.00"), (3, "-1.25"), (3, "6.00"),
    (4, "-7.00"), (4, "2.20"), (4, "0.40"), (4, "1.00"),
)  # fmt: skip
_FILES_IN_DOUBT = _files(_IN_DOUBT, "1-2", "3", "4", "~5", "~6")
_FILES_IN_DOUBT["a.csv"] = [_blank(_IN_DOUBT[0]), _IN_DOUBT[1]]
_FILES_SILENT = _files(_SILENT, "1", "2", "~3", "~4", "5")
_ON_3_JULY = {"z.csv": _july("123.00", (3, "-1.00"))}
_ALONE = _july("100.00", (2, "10.00"), (2, "4.00"), (2, "9.00"), (2, "8.00"), (2, "-4.00"), (3, "1.00"))
_FROM_THE_DAY_BEFORE = _july("100.00", (1, "1.00"), (2, "5.00"), (2, "-3.00"), (2, "7.00"), (2, "-3.00"))
_TO_THE_DAY_AFTER = _july("100.00", (2, "5.00"), (2, "-3.00"), (2, "7.00"), (3, "1.00"))
_THREE_DAYS = _july("100.00", (1, "1.00"), (2, "5.00"), (2, "-3.00"), (2, "7.00"), (3, "1.00"))
_FIRST_OR_BETWEEN = _july(
    "104.00", (1, "1.00"), (2, "-5.00"), (2, "5.00"), (2, "2.00"), (2, "-2.00"), (2, "5.00")
)


def _without(statements: dict[str, list[str]], *names: str) -> dict[str, list[str]]:
    return {name: rows for name, rows in statements.items() if name not in names}


@pytest.mark.parametrize(
    ("statements", "period", "totals", "notes"),
    [
        (
            _without(_FILES_IN_DOUBT, "b.csv"),
            JULY_PERIOD,
            ("125.00", None, "-15.00"),
            {"balance_not_stated": "a:2", "placed_by_fit": "d:2 e:2"},
        ),
        (_without(_FILES_SILENT, "b.csv"), JULY_PERIOD, ("120.00", "115.00", "-5.00"), {"placed_by_fit": "c:2 d:2"}),
        (
            _FILES_SILENT,
            JULY_PERIOD,
            (None, None, "25.00"),
            {"line_order_not_settled": "a:2 b:2 c:2 d:2 e:2", "placed_by_fit": "c:2 d:2"},
        ),
        (
            _without(_FILES_OF_BOTH, "h.csv"),
            JULY_PERIOD,
            ("100.00", None, "-2.80"),
            {"balance_not_stated": "g:2", "placed_by_fit": "b:2 d:2 e:2"},
        ),
        (
            _files(_july("100.00", (1, "1.00"), (2, "2.50"), (2, "-20.00"), (2, "0.70")), "1", "~2", "3", "~4"),
            JULY_PERIOD,
            ("100.00", None, "-15.80"),
            {"balance_not_stated": "d:2", "placed_by_fit": "b:2"},
        ),
        (
            _FILES_IN_A_GAP | {"e.csv": _no_balance((2, "-7.00"))},
            JULY_PERIOD,
            (None, None, "16.00"),
            {
                "balance_not_stated": "e:2",
                "line_order_not_settled": "a:2 a:3 b:2 c:2 d:2 e:2",
                "placed_by_fit": "b:2 c:2",
            },
        ),
        (
            _files(_THREE_GAPS, "1", "~2", "~3", "4", "5", "~6", "~7", "8", "9", "~10", "~11", "12"),
            JULY_PERIOD,
            ("100.00", "129.85", "29.85"),
            {"placed_by_fit": "b:2 c:2 j:2 k:2"},
        ),
        (
            _FILES_IN_A_GAP | {"b.csv": _no_balance((2, "8.00"), (2, "-3.00")), "c.csv": _no_balance((2, "-1.00"))},
            JULY_PERIOD,
            ("100.00", "123.00", "23.00"),
            {"placed_by_fit": "b:2 b:3 c:2"},
        ),
        (
            _FILES_IN_A_GAP | _ENDING_AT_100,
            JULY_PERIOD,
            ("100.00", "123.00", "23.00"),
            {"placed_by_fit": "b:2 c:2"},
        ),
        (
            _FILES_IN_A_GAP | _ON_3_JULY,
            ("2026-07-01", "2026-07-02"),
            ("100.00", "123.00", "23.00"),
            {"placed_by_fit": "b:2 c:2"},
        ),
        (_files(_ALONE, "1", "~2", "3"), JULY_PERIOD, ("100.00", "123.00", "23.00"), {"placed_by_fit": "b:2"}),
        (
            _files(_ALONE, "1", "~2", "3", "~4", "~5", "6"),
            JULY_PERIOD,
            ("100.00", "128.00", "28.00"),
            {"placed_by_fit": "b:2 d:2 e:2"},
        ),
        (
            _without(_files(_FROM_THE_DAY_BEFORE, "1-2", "3", "4", "~5"), "b.csv"),
            JULY_PERIOD,
            ("100.00", "110.00", "10.00"),
            {"placed_by_fit": "d:2"},
        ),
        (
            _files(_TO_THE_DAY_AFTER, "1", "~2", "3-4"),
            JULY_PERIOD,
            ("100.00", "110.00", "10.00"),
            {"placed_by_fit": "b:2"},
        ),
    ],
    ids=[
        "a-repeat-was-in-doubt",
        "nothing-was-said",
        "with-the-missing-file",
        "in-a-gap-and-around-it",
        "one-before-and-one-after",
        "beside-both-other-notes",
        "first-and-last-day-only",
        "a-file-of-two-lines",
        "after-a-stated-balance",
        "before-a-stated-balance-outside-the-period",
        "one-alone",
        "one-alone-or-two-together",
        "after-one-that-ends-on-that-day",
        "before-one-that-begins-on-that-day",
    ],
)  # fmt: skip
def test_statements_placed_only_because_they_fit_are_named(
    run_orders: Callable[..., list[Ordered]],
    statements: dict[str, list[str]],
    period: tuple[str, str],
    totals: tuple[str | None, str | None, str],
    notes: dict[str, str],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0093 variants" (ar), (as), (au) to (ax), (be), July. Source: the user's decisions of
    2026-12-30 ("Add a note"; one statement alone in a gap: "Yes, cover it too") and CLAUDE.md non-negotiable 5. In every
    order that is left, one or several files without a balance close a gap between two others of their day, or some stand
    before the others and some after, and no balance is stated on an earlier day or none on a later one. The run
    is ok, right or (first two cases and the last but one, a file is missing) wrong, and nothing in the files tells which.
    ``placed_by_fit`` names those files, never a line that ``balance_not_stated`` names; the other notes and the totals are
    the same as without it."""
    for order, task, files in run_orders(statements, _some_orders(statements), period):
        _assert_totals(task, dict(zip(_TOTALS, (*totals, "0.00"), strict=True)))
        assert _findings(task, files) == _notes(notes), order


@pytest.mark.parametrize("order", [0, 1], ids=["copy-last", "copy-first"])
def test_a_statement_placed_because_it_fits_is_cited_on_the_first_upload(
    run_orders: Callable[..., list[Ordered]], order: int
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0093 variants" (au), July: (ah) with the +8.00 uploaded twice. Source: contract,
    "The first uploaded copy is the one matched and cited". The copy set aside is in ``repeated_lines``, the other one in
    ``placed_by_fit``."""
    statements = _FILES_IN_A_GAP | {"again.csv": _FILES_IN_A_GAP["b.csv"]}
    names = list(statements) if order == 0 else list(statements)[::-1]
    ((_, task, files),) = run_orders(statements, [names])
    _assert_totals(task, dict(zip(_TOTALS, ("100.00", "123.00", "23.00", "0.00"), strict=True)))
    first, second = ("b", "again") if order == 0 else ("again", "b")
    assert _findings(task, files) == _notes(
        {"repeated_lines": f"{second}:2", "placed_by_fit": f"{first}:2 c:2"}
    )


@pytest.mark.parametrize(
    ("statements", "period", "totals", "notes"),
    [
        (
            _FILES_IN_DOUBT,
            JULY_PERIOD,
            (None, None, "15.00"),
            {"balance_not_stated": "a:2 d:2 e:2", "line_order_not_settled": "a:2 a:3 b:2 c:2 d:2 e:2"},
        ),
        (
            _files(_july("100.00", (2, "10.00"), (2, "5.00"), (2, "-5.00"), (2, "3.00")), "1", "~2", "~3", "4"),
            JULY_PERIOD,
            (None, None, "13.00"),
            {"balance_not_stated": "b:2 c:2", "line_order_not_settled": "a:2 b:2 c:2 d:2"},
        ),
        (
            _files(_july("100.00", (1, "1.00"), (2, "2.00"), (2, "3.00"), (2, "-4.00")), "1", "~2", "~3", "4"),
            JULY_PERIOD,
            ("100.00", "102.00", "2.00"),
            {},
        ),
        (
            _files(_july("100.00", (1, "1.00"), (2, "-5.00"), (2, "5.00")), "1", "~2", "3"),
            JULY_PERIOD,
            ("100.00", "101.00", "1.00"),
            {},
        ),
        (
            _FILES_IN_A_GAP | _ENDING_AT_100 | _ON_3_JULY,
            ("2026-07-01", "2026-07-02"),
            ("100.00", "123.00", "23.00"),
            {},
        ),
        (_FILES_IN_A_GAP | _ON_3_JULY, ("2026-07-03", "2026-07-31"), ("123.00", "122.00", "-1.00"), {}),
        (_files(_IN_A_GAP, "1-2", "3", "4", "5"), JULY_PERIOD, ("100.00", "123.00", "23.00"), {}),
        (_files(_THREE_DAYS, "1-2", "~3", "4", "5"), JULY_PERIOD, ("100.00", "111.00", "11.00"), {}),
        (
            {
                "a.csv": [_blank(_THREE_DAYS[0]), _THREE_DAYS[1]],
                "b.csv": [_blank(_THREE_DAYS[2])],
                "c.csv": [_THREE_DAYS[3], _blank(_THREE_DAYS[4])],
            },
            JULY_PERIOD,
            (None, None, "11.00"),
            {"balance_not_stated": "a:2 c:3"},
        ),
        (_files(_FIRST_OR_BETWEEN, "1", "~2", "3", "4-5", "6"), JULY_PERIOD, ("104.00", "110.00", "6.00"), {}),
    ],
    ids=[
        "one-order-has-all-on-one-side",
        "two-that-cancel-out",
        "next-to-the-day-before",
        "back-to-the-balance-of-the-day-before",
        "between-two-stated-balances-outside-the-period",
        "on-a-day-outside-the-period",
        "every-balance-stated",
        "after-one-that-ends-on-that-day-and-before-the-day-after",
        "only-one-place-by-its-date",
        "first-of-the-day-in-one-order-only",
    ],
)  # fmt: skip
def test_no_note_where_no_statement_is_placed_only_because_it_fits(
    run_orders: Callable[..., list[Ordered]],
    statements: dict[str, list[str]],
    period: tuple[str, str],
    totals: tuple[str | None, str | None, str],
    notes: dict[str, str],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0093 variants" (ay), (az), (bf). Source: contract, the row of
    ``placed_by_fit``. One of the orders left has all files without a balance on one side of the others, so nothing
    is closed by them; the balances of an earlier and of a later day, here outside the period, prove the sum of the day; the day is
    outside the period; every line has its balance; or the dates leave the file only one place. What the other notes say is enough."""
    for order, task, files in run_orders(statements, _some_orders(statements), period):
        _assert_totals(task, dict(zip(_TOTALS, (*totals, "0.00"), strict=True)))
        assert _findings(task, files) == _notes(notes), order


@pytest.mark.parametrize("missing", ["b.csv", "c.csv", "d.csv", "e.csv", "f.csv", "g.csv"])
def test_a_missing_statement_shows_between_two_days_that_state_a_balance(
    run_orders: Callable[..., list[Ordered]], missing: str
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0093 variants" (az), July: (am) without one of its files of 2 July. Source: contract,
    the row of ``placed_by_fit``. The lines between 1 and 3 July have to move the balance from 101.00 to 97.20, so whichever file
    is missing, no order of the others runs on. That is why (am) has no note."""
    statements = _without(_FILES_OF_BOTH, missing)
    for order, task, files in run_orders(statements, [statements, reversed(statements)]):
        _assert_unknown(task)
        found = {f["finding"] for f in _findings(task, files)}
        assert "balances_do_not_run_on" in found and "placed_by_fit" not in found, order


@pytest.mark.parametrize("reason", ["a-break", "a-repeat"])
def test_an_unknown_run_does_not_say_which_statements_were_placed_because_they_fit(
    run_orders: Callable[..., list[Ordered]], reason: str
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0093 variants" (ba), July. Source: contract, "Unknown here means ... only the findings that
    caused it". The files of (ah), and on 4 July a break, or a line that may be one or two. Nothing was reconciled, so there is no
    total that could lack a statement."""
    more = {"y.csv": _july("121.00", (4, "-1.00")), "z.csv": _july("120.00", (5, "-1.00"))}
    want = _finding(
        "balances_do_not_run_on",
        [*_at("d.csv", 2), *_at("y.csv", 2)],
        date_before="2026-07-02",
        date_after="2026-07-04",
        balance_before="123.00",
        balance_after="121.00",
        difference="-2.00",
    )
    if reason == "a-repeat":
        more = {"y.csv": _no_balance((4, "-1.00")), "z.csv": _no_balance((4, "-1.00"), (4, "-3.00"))}
        want = _finding("repeat_not_settled", [*_at("y.csv", 2), *_at("z.csv", 2)])
    statements = _FILES_IN_A_GAP | more
    for order, task, files in run_orders(statements, _some_orders(statements)):
        _assert_unknown(task)
        assert _findings(task, files) == [want], order


_ON_THE_LAST_DAY = _july(
    "9999.00",
    (1, "1.00"),
    (2, "-958.00"),
    (2, "-898.00"),
    (2, "-899.00"),
    (2, "-315.00"),
    (3, "-971.00"),
    (3, "-590.00"),
)


@pytest.mark.parametrize(
    ("statements", "bank"),
    [
        (_without(_FILES_IN_DOUBT, "b.csv"), _IN_DOUBT),
        (_without(_FILES_SILENT, "b.csv"), _SILENT),
        (_without(_FILES_OF_BOTH, "h.csv"), _BOTH[:-1]),
        (_FILES_AROUND, _AROUND),
        (_files(_ON_THE_LAST_DAY[1:], "1", "~2", "3", "~4", "~5", "~6"), _ON_THE_LAST_DAY),
    ],
    ids=[
        "a-repeat-was-in-doubt",
        "nothing-was-said",
        "in-a-gap-and-around-it",
        "one-each",
        "lines-on-the-last-day",
    ],
)
def test_a_statement_for_the_whole_period_makes_the_note_go_away(
    run_orders: Callable[..., list[Ordered]], statements: dict[str, list[str]], bank: list[str]
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0093 variants" (bb), July, after the advice of ``placed_by_fit`` and ``line_order_not_settled`` was
    followed: one statement with every line and balance from 30 June to 1 August, uploaded first or last. Every other file is
    a copy of a part of it, the totals are the bank's, also where a file was missing, and only ``repeated_lines`` is
    left. In the last case a statement from 1 to 3 July would not do: two lines of 3 July without a balance might be more
    payments after it."""

    def balance(row: str) -> Decimal:
        return Decimal(row.rsplit(",", 1)[1])

    cells = bank[0].split(",")
    opening = balance(bank[0]) - (Decimal(cells[3]) if cells[3] else -Decimal(cells[2]))
    closing = balance(bank[-1])
    advised = [
        f"30/06/2026,LINE,,1.00,{opening}",
        *bank,
        f"01/08/2026,LINE,,1.00,{closing + 1}",
    ]
    every = {**statements, "advised.csv": advised}
    for order, task, files in run_orders(every, [every, reversed(every)]):
        totals = (f"{opening}", f"{closing}", f"{closing - opening}", "0.00")
        _assert_totals(task, dict(zip(_TOTALS, totals, strict=True)))
        assert {f["finding"] for f in _findings(task, files)} == {"repeated_lines"}, order


def test_a_break_that_may_be_in_either_of_two_equal_gaps_leaves_the_order_open(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0093 variants" (bc), July, in every upload order. Source: contract, the row of
    ``line_order_not_settled`` ("also beside a break of that day"). Two gaps of 5.00 and one file of 5.00 without a balance:
    it closes either, so which one the missing statement belongs in is not settled."""
    rows = [_july(opening, (5, "10.00")) for opening in ("100.00", "115.00", "130.00")]
    statements = dict(zip(("a.csv", "b.csv", "c.csv"), rows, strict=True)) | {
        "d.csv": _no_balance((5, "5.00"))
    }
    for order, task, files in run_orders(statements):
        _assert_unknown(task)
        found = _findings(task, files)
        assert {f["finding"] for f in found} == {"balances_do_not_run_on", "line_order_not_settled"}, order
        (gap,) = [f for f in found if f["finding"] == "balances_do_not_run_on"]
        assert gap["difference"] == "5.00", order
        assert _notes({"line_order_not_settled": "a:2 b:2 c:2 d:2"})[0] in found, order


def test_a_break_between_days_outside_the_period_is_not_brought_to_its_edge(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0093 variants" (bd), 5 to 31 July. Source: contract, "Only lines of the period matter".
    The +3.00 of 3 July is not uploaded. With the -5.00 of 4 July before the -13.00 and the +45.00 after it the files run on
    from 4 July, and the gap lies between 2 and 4 July. No line of the period is missing, and nothing is said; both on one
    side would show a break at the edge that is not there. Nor is a note given for 4 July, which is outside the period."""
    rows = _july("99.00", (2, "1.00"), (3, "3.00"), (4, "-5.00"), (4, "-13.00"), (4, "45.00"), (5, "-7.00"))
    statements = _without(_files(rows, "1", "2", "~3", "4", "~5", "6"), "b.csv")
    for order, task, files in run_orders(statements, _some_orders(statements), ("2026-07-05", "2026-07-31")):
        _assert_totals(task, dict(zip(_TOTALS, ("130.00", "123.00", "-7.00", "0.00"), strict=True)))
        assert _findings(task, files) == [], order


# -- ISS-0107 variants: opening and closing balance rows ---------------------------------------------


def _balance(day: int, balance: str, zero: str = "") -> str:
    """A row of July that moves nothing: Debit and Credit blank, or 0.00 as Credit if ``zero``."""
    return f"{day:02}/07/2026,BALANCE,,{zero},{balance}"


def test_opening_and_closing_balance_rows_are_no_lines(run_orders: Callable[..., list[Ordered]]) -> None:
    """Golden: au-reco-2026q1 README "ISS-0107 variants" (bb), in either upload order. The quarter, and August's
    own statement with an opening row of 23,938.00 and a closing one of 29,988.00, one with blank amounts and one
    with 0.00. They can be read, are no mismatch, and do not hide that August's two lines are those of the
    quarter: the golden result, and only those lines are named as repeated."""
    august = ["01/08/2026,OPENING BALANCE,,,23938.00", *AUGUST, "31/08/2026,CLOSING BALANCE,,0.00,29988.00"]
    statements = {"quarter.csv": QUARTER, "aug.csv": august}
    again = {"quarter.csv": _at("quarter.csv", 6, 7), "aug.csv": _at("aug.csv", 3, 4)}
    for order, task, files in run_orders(statements, period=("2026-07-01", "2026-09-30")):
        _assert_golden(task, files, {name: statements[name] for name in order})
        assert _findings(task, files) == [_finding("repeated_lines", again[order[1]])], order


def test_month_with_only_an_opening_balance_row_is_named(run_orders: Callable[..., list[Ordered]]) -> None:
    """Golden: au-reco-2026q1 README "ISS-0107 variants" (bc), August 2026. Source: CLAUDE.md non-negotiable 5.
    August's statement has an opening balance row and nothing else, with blank amounts or with 0.00. A quiet
    month and a missing statement look the same: unknown with ``no_line_in_period``, as without that file."""
    statements = {
        "jul.csv": JULY,
        "blank.csv": ["01/08/2026,OPENING BALANCE,,,23938.00"],
        "zero.csv": ["01/08/2026,OPENING BALANCE,,0.00,23938.00"],
    }
    orders = [["jul.csv", "blank.csv"], ["jul.csv", "zero.csv"]]
    for order, task, files in run_orders(statements, orders, ("2026-08-01", "2026-08-31")):
        _assert_unknown(task)
        assert _findings(task, files) == [_finding("no_line_in_period", [])], order


def test_balance_row_that_the_next_stated_balance_does_not_follow_is_a_break(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0107 variants" (bd), July. Source: CLAUDE.md non-negotiable 5. The
    statement opens at 1,000.00. After -50.00, whose Balance is blank, and +20.00 it states 900.00, so it was
    930.00 before them: 70.00 is missing from the file. Unknown; the row and the line with the Balance are named."""
    rows = [_balance(1, "1000.00"), "02/07/2026,LINE,50.00,,", "03/07/2026,LINE,,20.00,900.00"]
    ((_, task, files),) = run_orders({"jul.csv": rows})
    _assert_unknown(task)
    gap = {
        "date_before": "2026-07-01",
        "date_after": "2026-07-03",
        "balance_before": "1000.00",
        "balance_after": "930.00",
        "difference": "-70.00",
    }
    assert _findings(task, files) == [_finding("balances_do_not_run_on", _at("jul.csv", 2, 4), **gap)]


# From 1,000.00: -50.00 (950.00), +20.00 (970.00), -5.00 (965.00).
_THREE = _july("1000.00", (2, "-50.00"), (3, "20.00"), (6, "-5.00"))
_THREE_BLANK = [_blank(row) for row in _THREE]
_BY_DAY_END = [_THREE_BLANK[0], _THREE[1], _THREE_BLANK[2]]


def test_balance_rows_state_what_the_lines_beside_them_leave_blank(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0107 variants" (be), July; each file alone, for a client of its own.
    From 1,000.00 to 965.00 in three lines. A statement that prints a balance on some lines only, or on none, says
    where it begins and ends in its opening and closing rows: these are the opening and closing balance, and
    as they agree with the rest the lines are checked. Where nothing in the file agrees or disagrees with its one
    row, or the row's own Balance is blank, the file is read as if it had none. Source: CLAUDE.md non-negotiable 5."""
    rows_around = (_balance(1, "1000.00"), _balance(31, "965.00"))
    files = {
        "some.csv": ([rows_around[0], *_BY_DAY_END, rows_around[1]], ("1000.00", "965.00"), ()),
        "some-newest-first.csv": (
            [rows_around[1], *_BY_DAY_END[::-1], rows_around[0]],
            ("1000.00", "965.00"),
            (),
        ),
        "none.csv": ([rows_around[0], *_THREE_BLANK, rows_around[1]], ("1000.00", "965.00"), ()),
        "one-row.csv": ([rows_around[0], *_THREE_BLANK], (None, None), (3, 4, 5)),
        "blank-row.csv": ([_balance(1, "", "0.00"), _THREE_BLANK[0], *_THREE[1:]], (None, "965.00"), (3,)),
    }
    statements = {name: rows for name, (rows, _, _) in files.items()}
    for (name,), task, ids in run_orders(statements, [[name] for name in files]):
        _, ends, unchecked = files[name]
        _assert_totals(task, dict(zip(_TOTALS, (*ends, "-35.00", "0.00"), strict=True)))
        notes = [_finding("balance_not_stated", _at(name, *unchecked))] if unchecked else []
        assert _findings(task, ids) == notes, name


def test_copy_without_the_balance_rows_is_still_a_copy(run_orders: Callable[..., list[Ordered]]) -> None:
    """Golden: au-reco-2026q1 README "ISS-0107 variants" (bh), July, in either upload order. Lines without a Balance,
    once with their opening and closing rows and once saved without them: the three lines above, and one day that
    is listed newest first, -30.00 and -20.00 between 950.00 and 1,000.00. The rows state what the first and the
    last line leave blank; that must not make the copies different, or count a line twice. Each line once, both
    balances, and only the later copy is named."""
    day = [_blank(row) for row in _july("1000.00", (20, "-20.00"), (20, "-30.00"))][::-1]
    statements = {
        "rows.csv": [_balance(1, "1000.00"), *_THREE_BLANK, _balance(31, "965.00")],
        "plain.csv": _THREE_BLANK,
        "day-rows.csv": [_balance(20, "950.00"), *day, _balance(20, "1000.00")],
        "day-plain.csv": day,
    }
    lines = {"rows.csv": (3, 4, 5), "plain.csv": (2, 3, 4), "day-rows.csv": (3, 4), "day-plain.csv": (2, 3)}
    month, twentieth = ("rows.csv", "plain.csv"), ("day-rows.csv", "day-plain.csv")
    orders = [month, month[::-1], twentieth, twentieth[::-1]]
    for order, task, files in run_orders(statements, orders):
        closing, net = ("965.00", "-35.00") if set(order) == set(month) else ("950.00", "-50.00")
        _assert_totals(task, dict(zip(_TOTALS, ("1000.00", closing, net, "0.00"), strict=True)))
        assert _findings(task, files) == [_finding("repeated_lines", _at(order[1], *lines[order[1]]))], order


def test_row_with_neither_an_amount_nor_a_balance_makes_the_statement_unreadable(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0107 variants" (bf), July. Source: CLAUDE.md non-negotiable 5. A dated row
    with nothing in it may be a payment whose amount is lost, and with no Balance after it nothing would show
    that. The statement cannot be read, as before, and the run is unknown and names it."""
    rows = [_balance(1, "1000.00"), _THREE_BLANK[0], "02/07/2026,CARD PAYMENT,,,", *_THREE_BLANK[1:]]
    ((_, task, files),) = run_orders({"jul.csv": rows})
    assert task["outcome"] == "unknown", task["summary"]
    assert (task["result"] or {}).get("missing") == [f"document:{next(iter(files))}"]


def test_balance_rows_settle_the_order_of_their_own_day(run_orders: Callable[..., list[Ordered]]) -> None:
    """Golden: au-reco-2026q1 README "ISS-0107 variants" (bg), 20 July; each file alone, for a client of its own.
    Source: the user's decision of 2026-12-31 on ISS-0108, for Australia too. 500.00 in and out again run on from
    1,000.00 as listed and from 1,500.00 from the bottom; the file's own row says which. So it does for -20.00
    without a Balance and -30.00 to 950.00: from 1,000.00 as listed, or from 980.00 with the -30.00 first, and
    then the closing balance is stated nowhere. A single row of the day after settles nothing."""
    pair = _july("1000.00", (20, "500.00"), (20, "-500.00"))
    blank = [_blank(row) for row in _july("1000.00", (20, "-20.00"))] + _july("980.00", (20, "-30.00"))
    unsettled, unchecked = "line_order_not_settled", "balance_not_stated"
    files: dict[str, tuple[list[str], tuple[str | None, str | None, str], dict[str, tuple[int, ...]]]] = {
        "opening.csv": ([_balance(20, "1500.00"), *pair], ("1500.00", "1500.00", "0.00"), {}),
        "closing.csv": ([*pair, _balance(20, "1000.00")], ("1000.00", "1000.00", "0.00"), {}),
        "blank-as-listed.csv": ([_balance(20, "1000.00"), *blank], ("1000.00", "950.00", "-50.00"), {}),
        "blank-newest-first.csv": (
            [_balance(20, "980.00"), *blank],
            ("980.00", None, "-50.00"),
            {unchecked: (3,)},
        ),
        "day-after.csv": ([*pair, _balance(21, "1500.00")], (None, None, "0.00"), {unsettled: (2, 3)}),
    }
    statements = {name: rows for name, (rows, _, _) in files.items()}
    for (name,), task, ids in run_orders(statements, [[name] for name in files]):
        _, totals, notes = files[name]
        _assert_totals(task, dict(zip(_TOTALS, (*totals, "0.00"), strict=True)))
        assert _findings(task, ids) == as_sorted([_finding(f, _at(name, *at)) for f, at in notes.items()]), (
            name
        )


# -- ISS-0136 variants: the rows of a day against what other files make of it ------------------------


def test_another_file_does_not_overrule_the_balance_rows_of_a_day(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0136 variants" (bk), July, in either upload order. Source: CLAUDE.md
    non-negotiable 5. 6 July comes back to 2,300.00 and says so. The file of 10 July has -500.00 (2,300.00) and +500.00
    (2,800.00), and begins with a row of 8 July, 2,800.00. From 2,300.00 its lines would run on the other way round and end
    there; by its own row they end at 2,800.00. The closing balance is not given, and the lines are named."""
    statements = {
        "6-jul.csv": [*_july("2300.00", (6, "500.00"), (6, "-500.00")), _balance(6, "2300.00")],
        "10-jul.csv": [_balance(8, "2800.00"), *_july("2800.00", (10, "-500.00"), (10, "500.00"))],
    }
    for order, task, files in run_orders(statements):
        _assert_totals(task, dict(zip(_TOTALS, ("2300.00", None, "0.00", "0.00"), strict=True)))
        assert _findings(task, files) == [_finding("line_order_not_settled", _at("10-jul.csv", 3, 4))], order


def test_rows_at_both_ends_of_a_day_give_its_balances_in_either_order(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0136 variants" (bl), July. +500.00 and -200.00 of 20 July, without a Balance,
    between rows of 1 July, 1,000.00, and 31 July, 1,300.00. In whichever order they ran, the day began with 1,000.00 and
    ended with 1,300.00: both are given and nothing is left unchecked. The same two lines in another file are a copy, listed
    the other way round or with balances that show the other order."""
    day = _no_balance((20, "500.00"), (20, "-200.00"))
    statements = {
        "rows.csv": [_balance(1, "1000.00"), *day, _balance(31, "1300.00")],
        "other-way.csv": day[::-1],
        "stated.csv": _july("1000.00", (20, "-200.00"), (20, "500.00")),
    }
    orders = [
        ["rows.csv"],
        ["rows.csv", "other-way.csv"],
        ["other-way.csv", "rows.csv"],
        ["rows.csv", "stated.csv"],
    ]
    for order, task, files in run_orders(statements, orders):
        _assert_totals(task, dict(zip(_TOTALS, ("1000.00", "1300.00", "300.00", "0.00"), strict=True)))
        copy = _at(order[-1], 3, 4) if order[-1] == "rows.csv" else _at(order[-1], 2, 3)
        want = [_finding("repeated_lines", copy)] if len(order) > 1 else []
        assert _findings(task, files) == want, order


def test_a_gap_after_a_day_with_rows_at_both_ends_is_named(run_orders: Callable[..., list[Ordered]]) -> None:
    """Golden: au-reco-2026q1 README "ISS-0136 variants" (bm), July. Source: CLAUDE.md non-negotiable 5. 2 July has +300.00
    and -200.00, without a Balance, between rows of 800.00 and 900.00; the file of 5 July begins with a row of 800.00.
    -100.00 is on no file. Unknown, and both days are named, as if 2 July had one line of +100.00."""
    statements = {
        "2-jul.csv": [
            _balance(2, "800.00"),
            *_no_balance((2, "300.00"), (2, "-200.00")),
            _balance(2, "900.00"),
        ],
        "5-jul.csv": [_balance(5, "800.00"), *_july("800.00", (5, "300.00"))],
    }
    gap = {
        "date_before": "2026-07-02",
        "date_after": "2026-07-05",
        "balance_before": "900.00",
        "balance_after": "800.00",
        "difference": "-100.00",
    }
    for order, task, files in run_orders(statements):
        _assert_unknown(task)
        # Either of the two lines of 2 July may be its last one.
        either = [
            [_finding("balances_do_not_run_on", [*_at("2-jul.csv", line), *_at("5-jul.csv", 3)], **gap)]
            for line in (3, 4)
        ]
        assert _findings(task, files) in either, order


# -- ISS-0157 variants: what the days around show of the order of a day -----------------------------


def test_a_day_that_lacks_a_statement_settles_nothing_beside_it(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0157 variants" (bi), July. Source: CLAUDE.md non-negotiable 5. 31 July has
    -7.00, without a Balance, and +10.00 (110.00), in two files. Of 1 August there are the first line, +10.00 (120.00),
    and the last one, +5.00 (108.00); the -17.00 between them is on no file. So 1 August began with 110.00 or, if the
    +5.00 came first, with 103.00, and the -7.00 is the first line of 31 July or the last one. Neither balance is
    known, and the reason is named."""
    statements = {
        "fee.csv": ["31/07/2026,LINE,7.00,,"],
        "deposit.csv": ["31/07/2026,LINE,,10.00,110.00"],
        "first.csv": ["01/08/2026,LINE,,10.00,120.00"],
        "last.csv": ["01/08/2026,LINE,,5.00,108.00"],
    }
    ((_, task, files),) = run_orders(statements, [list(statements)])
    _assert_totals(task, dict(zip(_TOTALS, (None, None, "3.00", "0.00"), strict=True)))
    lines = [*_at("fee.csv", 2), *_at("deposit.csv", 2)]
    # ``balance_not_stated`` may be there too, for the -7.00.
    found = [f for f in _findings(task, files) if f["finding"] != "balance_not_stated"]
    assert found == [_finding("line_order_not_settled", lines)]


def test_two_days_that_contradict_each_other_settle_nothing_between_them(
    run_orders: Callable[..., list[Ordered]],
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0157 variants" (bj), July. Source: CLAUDE.md non-negotiable 5. A day has -20.00
    (80.00) and +20.00 (100.00). The day before ends with 80.00, the day after begins with 100.00: 20.00 is missing,
    before that day or after it. If it is 31 July the run is ok with the break after it, as it was, and the closing
    balance is null. If it is 1 July the run is unknown with the break after it, as it was. ``line_order_not_settled``
    stands beside the break each time."""
    statements = {
        "30-jul.csv": ["30/07/2026,LINE,5.00,,80.00"],
        "31-jul.csv": ["31/07/2026,LINE,20.00,,80.00", "31/07/2026,LINE,,20.00,100.00"],
        "1-aug.csv": ["01/08/2026,LINE,,10.00,110.00"],
        "30-jun.csv": ["30/06/2026,LINE,5.00,,80.00"],
        "1-jul.csv": ["01/07/2026,LINE,20.00,,80.00", "01/07/2026,LINE,,20.00,100.00"],
        "2-jul.csv": ["02/07/2026,LINE,,10.00,110.00"],
    }

    def findings(day: str, after: str, *dates: str) -> list[dict[str, Any]]:
        gap = {
            **dict(zip(("date_before", "date_after"), dates, strict=True)),
            "balance_before": "80.00",
            "balance_after": "100.00",
            "difference": "20.00",
        }
        lines = [*_at(day, 2), *_at(after, 2)]
        return as_sorted(
            [
                _finding("balances_do_not_run_on", lines, **gap),
                _finding("line_order_not_settled", _at(day, 2, 3)),
            ]
        )

    names = list(statements)
    (_, ends, its_files), (_, begins, files) = run_orders(statements, [names[:3], names[3:]])
    _assert_totals(ends, dict(zip(_TOTALS, ("85.00", None, "-5.00", "0.00"), strict=True)))
    assert _findings(ends, its_files) == findings("31-jul.csv", "1-aug.csv", "2026-07-31", "2026-08-01")
    _assert_unknown(begins)
    assert _findings(begins, files) == findings("1-jul.csv", "2-jul.csv", "2026-07-01", "2026-07-02")


# -- ISS-0146 variants: a stray quotation mark ------------------------------------------------------


def test_a_stray_quotation_mark_never_hides_a_bank_line(run_orders: Callable[..., list[Ordered]]) -> None:
    """Golden: au-reco-2026q1 README "ISS-0146 variants" (bn), July; each file alone, for a client of its own. Sources: CLAUDE.md
    non-negotiable 5; RFC 4180, section 2, items 5 to 7. With a ditto mark for the description of the first two lines the 5,500.00
    of 1 July is part of a description, and the month opened at 25,500.00. With one on two later lines of a statement
    without balances 1,320.00 is gone and nothing shows it. And a name with a mark before it and another one with a mark after it,
    with dates of one digit. The statement cannot be read, and the line where the cell begins is named."""
    cells = [row.split(",") for row in JULY]
    short = [[f"{int(day[:2])}/7/2026", *rest] for day, *rest in cells]

    def marked(rows: list[list[str]], texts: dict[int, str]) -> list[str]:
        return [
            ",".join([day, texts.get(n, text), *rest]) for n, (day, text, *rest) in enumerate(rows, start=2)
        ]

    statements = {
        "first.csv": marked(cells, {2: '"', 3: '"'}),
        "no-balances.csv": [_blank(row) for row in marked(cells, {3: '"', 4: '"'})],
        "name.csv": marked(short, {2: f'"{cells[0][1]}', 5: f'{cells[3][1]}"'}),
    }
    begins = {"first.csv": 2, "no-balances.csv": 3, "name.csv": 2}
    for (name,), task, files in run_orders(statements, [[name] for name in statements]):
        assert task["outcome"] == "unknown", (name, task["summary"])
        result = task["result"] or {}
        assert result.get("missing") == [f"document:{next(iter(files))}"], name
        assert {"matched", "mismatches", "totals"} & set(result.get("data") or {}) == set(), name
        assert re.search(rf"\bline {begins[name]}\b", task["summary"]), (name, task["summary"])


def test_a_description_over_several_lines_is_read_as_before(run_statements: Runner) -> None:
    """Golden: au-reco-2026q1 README "ISS-0146 variants" (bo): the golden result. Source: RFC 4180, section 2, items 6 and 7. A
    bank writes a long description over several lines of one cell, and there may be dates, amounts and commas in it, and names
    in marks that are written twice. Each line is cited where it begins in the file."""
    texts = [
        "PAYMENT FROM MARRI HOMES\nCONTRACT, 1,320,250.00\n01/07/2026, PART 3",
        'TIMBER ""MERCHANTS"", PERTH,,,\r\n08/07/2026',
        "INV 7, 1320.00\r8/7/2026, INV 8, 1,00,000.00\n09/07/2026, THANK YOU",
    ]
    rows, lines = [], []  # the rows of the file, and the golden row on the line of the file where it begins
    for n, row in enumerate(QUARTER):
        text = texts[n % len(texts)]
        day, _, rest = row.split(",", 2)
        rows.append(f'{day},"{text}",{rest}')
        lines += [row, *[""] * (len(text.splitlines()) - 1)]
    task, files = run_statements({"quarter.csv": rows})
    _assert_golden(task, files, {"quarter.csv": lines})
    assert _findings(task, files) == []


# -- ISS-0055 variants -----------------------------------------------------------------------------


def _with_feed_only_lines(*amounts: str) -> dict[str, Any]:
    """The golden organisation plus feed lines sl-0009, sl-0010 of 25 Sep 2026 with no transaction
    and no statement line."""
    org = _golden_org()
    for n, amount in enumerate(amounts, start=9):
        line = {"StatementLineID": f"sl-{n:04d}", "PostedDate": "2026-09-25", "Amount": json.loads(amount)}
        org["StatementLines"].append({**line, "Payee": "", "Description": "", "Reference": ""})
    return org


@pytest.mark.parametrize(
    ("amounts", "feed_net", "uncoded", "difference"),
    [
        (["-9.00"], "4589.00", "8791.00", "9.00"),
        (["1234.56"], "5832.56", "10034.56", "-1234.56"),
        (["-9.00", "9.00"], "4598.00", "8800.00", "0.00"),
    ],
    ids=["payment", "receipt", "two-that-cancel"],
)
def test_unexplained_difference_is_what_only_the_feed_has(
    run_statements: Runner, amounts: list[str], feed_net: str, uncoded: str, difference: str
) -> None:
    """Golden: au-reco-2026q1 README "ISS-0055 variants". Categories and formula as the user confirmed
    them (issues/resolved/ISS-0016.yaml, USER DECISION). Each line only the feed has is ``uncoded``
    once, lineage the feed line alone, and moves the difference by minus its amount: for -9.00,
    7,898.00 - 3,300.00 - 8,791.00 + 0.00 + 0.00 + 4,202.00 = 9.00. Two that cancel leave 0.00 and
    are still both listed."""
    statements = {STATEMENT: QUARTER}
    task, files = run_statements(statements, org=_with_feed_only_lines(*amounts))
    assert task["outcome"] == "ok", task["summary"]
    data = result_data(task)
    extra = [
        {
            "category": "uncoded",
            "date": "2026-09-25",
            "amount": amount,
            "lineage": [_xero(f"StatementLines/sl-{n:04d}")],
        }
        for n, amount in enumerate(amounts, start=9)
    ]
    got = require_list(data, "mismatches", task)
    assert as_sorted([normalise(m, keys_for(m), files) for m in got]) == as_sorted(
        [*_golden_mismatches(), *extra]
    )
    totals = {
        "bank_net_movement": "7898.00",
        "feed_net_movement": feed_net,
        "ledger_net_movement": "-4202.00",
        "missing_in_feed_total": "3300.00",
        "uncoded_total": uncoded,
        "not_on_statement_total": "0.00",
        "unmatched_transaction_total": "0.00",
        "unexplained_difference": difference,
    }
    assert {k: (data.get("totals") or {}).get(k) for k in totals} == totals


def test_uncoded_feed_line_not_on_statement(run_statements: Runner) -> None:
    """Golden: au-reco-2026q1 README "ISS-0055 variants" (-9.00). Source: CLAUDE.md non-negotiable 5.
    The golden uncoded 8,800.00 is on the statement and only needs coding; the -9.00 is not, so the
    advice for it cannot be the same text: coding it would record a payment the bank does not
    show."""
    task, _ = run_statements({STATEMENT: QUARTER}, org=_with_feed_only_lines("-9.00"))
    uncoded = [m for m in require_list(result_data(task), "mismatches", task) if m["category"] == "uncoded"]
    fixes = {m["amount"]: m["suggested_fix"] for m in uncoded}
    assert set(fixes) == {"8800.00", "-9.00"} and all(f.strip() for f in fixes.values())
    assert fixes["-9.00"] != fixes["8800.00"], "the line the bank does not show gets the ordinary advice"
