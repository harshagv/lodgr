# Golden dataset: au-reco-2026q1

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CPA.** Team 1 built the data and worked out every
expected figure by hand on 2026-12-01 (arithmetic below). Until a named CPA with membership number
sets `checked_by` and `checked_on`, treat every expected figure and category as unverified.

## What it models

One synthetic CPA practice (`firm-reco-au`) and one client, **Karri Joinery Pty Ltd** (synthetic,
`au-reco-karri`, ABN `45900000029`, a valid-checksum `9000000xx` ABN), for the September 2026 BAS
quarter (July-September 2026): the bank statement the client uploads (CSV) reconciled against the
Xero organisation `karri-joinery` served by the simulator (`sim/xero.json`): its bank feed, its
coded bank transactions and its chart of accounts (`reconcile.requested` kind `ledger_vs_feed`).
Contacts and descriptions are invented. Interfaces: `tests/m2_support.py` and
`tests/scenarios/au/test_ledger_vs_feed_au.py`.

`clients.json`: the practice, the client and its profile (`xero_organisation`).

## Formats and the sources they follow

| Data | Format | Source |
|---|---|---|
| `documents/bank_statement_2026q1.csv` | `Date,Description,Debit,Credit,Balance`, dates DD/MM/YYYY | Lodgr's chosen layout (modelled on common Australian bank CSV exports; banks publish no standard) |
| `sim/xero.json` `BankTransactions` | Xero Accounting API BankTransaction: `BankTransactionID`, `Type` (RECEIVE/SPEND), `Status` (AUTHORISED/DELETED), `Date`, `Reference`, `Contact`, `BankAccount`, `IsReconciled`, `CurrencyCode`, `LineAmountTypes`, `LineItems[]` (`AccountCode`, `TaxType`, `TaxAmount`, `LineAmount`, ...), `SubTotal`, `TotalTax`, `Total` | https://developer.xero.com/documentation/api/accounting/banktransactions and https://developer.xero.com/documentation/api/accounting/types (AU tax types OUTPUT, INPUT, EXEMPTOUTPUT, INPUTTAXED, BASEXCLUDED, EXEMPTEXPENSES) |
| `sim/xero.json` `Accounts` | Xero Account: `AccountID`, `Code`, `Name`, `Type`, `TaxType` (the account's default tax rate) | https://developer.xero.com/documentation/api/accounting/accounts (GET Accounts returns `Code`, `Name`, `Type`, `TaxType`, `AccountID`, ...) |
| `sim/xero.json` `StatementLines` | **Lodgr's simulator shape** for the bank feed: `StatementLineID`, `PostedDate`, signed `Amount`, `Payee`, `Description`, `Reference` | Xero's BankTransactions endpoint "does not allow access to any bank statements or direct bank feeds" (banktransactions page), so the feed is modelled separately |
| `documents/xero_bank_transactions.json` | `{"BankTransactions": [...]}`, the same transactions, used only to test that Intake classifies an uploaded Xero export | as above |

The chart of accounts is this dataset's own (not Xero's default chart): 404 Bank Fees defaults to
INPUTTAXED, 310 Purchases / 445 Light, Power, Heating / 461 Printing & Stationery to INPUT, 200
Sales to OUTPUT, 090 bank and 820 GST to BASEXCLUDED.

## Reconciliation (`expected/ledger_vs_feed.json`)

Signed: + into the bank, - out. Matching by date and signed amount; only AUTHORISED transactions.

| CSV line | Date | Amount | Feed line | Xero transaction | Result |
|---|---|---|---|---|---|
| 2 | 1 Jul | +5,500.00 | sl-0001 | #1 RECEIVE 200 OUTPUT, GST 500.00 | matched |
| 3 | 8 Jul | -1,320.00 | sl-0002 | #2 SPEND 310 INPUT, GST 120.00 | matched |
| 4 | 15 Jul | -220.00 | sl-0003 | #3 SPEND 461 INPUT, GST 20.00 | matched |
| 5 | 31 Jul | -22.00 | sl-0004 | #4 SPEND 404 coded **INPUT**, GST 2.00 | matched; **gst_coding_mismatch** 2.00 (account default INPUTTAXED) |
| 6 | 12 Aug | +8,800.00 | sl-0005 | none | **uncoded** 8,800.00 |
| 7 | 20 Aug | -2,750.00 | sl-0006 | #5 SPEND 310 INPUT, GST 250.00 (#6, its DELETED copy, ignored) | matched |
| 8 | 5 Sep | -990.00 | sl-0007 | #7 SPEND 445 INPUT, GST 90.00 | matched |
| 9 | 18 Sep | +3,300.00 | none | none | **missing_in_feed** 3,300.00 |
| 10 | 30 Sep | -4,400.00 | sl-0008 | #8 SPEND 820 BASEXCLUDED | matched |

Totals: opening 20,000.00 (first balance 25,500.00 less 5,500.00); closing 27,898.00; bank net
**7,898.00**; feed net = 7,898.00 - 3,300.00 = **4,598.00**; ledger net (AUTHORISED only) =
5,500 - 1,320 - 220 - 22 - 2,750 - 990 - 4,400 = **-4,202.00** = 4,598.00 - 8,800.00; unexplained
**0.00**. Seven three-way matches.

The GST check is deliberately mechanical: a line whose tax type overrides its account's default is
flagged for review, with the GST it claims as the amount. Whether the bank fee is in fact an
input-taxed financial supply (no GST credit; ATO BAS worksheet G14 lists input-taxed purchases as
"purchases without GST in the price",
https://www.ato.gov.au/businesses-and-organisations/gst-excise-and-indirect-taxes/gst/completing-your-bas-for-gst/complete-your-bas/step-4-calculating-purchases-using-the-calculation-worksheet)
is the CPA's call; Lodgr never recodes it.

## ISS-0016 variants (added 2026-12-07, awaiting CPA sign-off)

`tests/scenarios/au/test_ledger_vs_feed_au.py` builds each variant from `sim/xero.json` in the
test's tmp_path (the statement CSV is unchanged):

| Variant | Change to the Xero organisation | Expected |
|---|---|---|
| (a) feed line not on the statement | feed line `sl-0009` 25 Sep -150.00 and transaction #9 SPEND 461 INPUT 150.00 (GST 13.64) | `not_on_statement` -150.00 (feed line + transaction); feed net **4,448.00**; ledger net **-4,352.00**; `not_on_statement_total` -150.00; unexplained 7,898.00 - 3,300.00 - 8,800.00 + (-150.00) + 0.00 - (-4,352.00) = **0.00** |
| (b) transaction without a feed line | transaction #10 SPEND 310 INPUT 330.00 (GST 30.00), 12 Sep, no feed line | `unmatched_transaction` -330.00 (transaction); ledger net **-4,532.00**; `unmatched_transaction_total` -330.00; unexplained **0.00** |
| (c) coding that cannot be checked | #3's line on account 469 (not in the chart); #7's line without a TaxType | two `gst_coding_unchecked` entries: 20.00 (469, default null, INPUT) and 90.00 (445, default INPUT, line null); `gst_coding_unchecked_total` **110.00**; still seven matches |
| (d) two bank accounts | `BankAccounts` [090 cheque, 091 savings] instead of `BankAccount`; feed lines carry `BankAccountID`; savings has feed line `sl-0101` and transaction #11 (+12.50 interest, 30 Sep) | with `profile.xero_bank_account: "090"`: exactly section above, savings data nowhere; without it: **unknown**, `profile.xero_bank_account` missing |
| (e) USD account | `BankAccount.CurrencyCode` and every transaction's `CurrencyCode` "USD" | `data.currency` **"USD"**; figures as section above, unconverted |

Team 1 rulings (ISS-0016): the three categories keep the names the fixer built
(`not_on_statement`, `unmatched_transaction`, `gst_coding_unchecked`); the unexplained difference
adds back `not_on_statement` and `unmatched_transaction` so it is zero whenever every line is
explained; with several bank accounts the profile names the one the statement belongs to (the CSV
has no account number), never guessed; a non-AUD account is reported in its own currency.
`BankAccounts` and `StatementLines[].BankAccountID` are Lodgr's simulator shape (the Xero API
exposes no feed). A CPA should confirm the currency choice (report in the account's currency
rather than unknown).

## ISS-0056 variants (added 2026-12-22, awaiting CPA sign-off)

`checked_by` stays null for these too. Each variant is cut in the test from the nine lines of
`documents/bank_statement_2026q1.csv` ("line n" is that file's line n) plus the lines below. "Blank"
means the Balance cell is emptied. The Xero organisation is unchanged except in (g). Synthetic data.

| Extra line | Date | Amount | Balance | So the balance before it was |
|---|---|---|---|---|
| older | 15 May | +500.00 | 7,000.00 | 6,500.00 |
| before | 29 Jun | +1,000.00 | 20,000.00 | 19,000.00 |
| second fee | 31 Jul | -22.00 | 23,916.00 | 23,938.00 (line 5's balance) |
| card fee | 31 Jul | -5.00 | 23,933.00 | 23,938.00 (line 5's balance) |
| after | 2 Oct | -500.00 | 27,398.00 | 27,898.00 (line 10's balance) |
| savings | 30 Sep | +12.50 | 5,012.50 | 5,000.00 (another account) |

Net per month, from the lines: July 5,500.00 - 1,320.00 - 220.00 - 22.00 = **3,938.00** (20,000.00 to
23,938.00); August 8,800.00 - 2,750.00 = **6,050.00** (to 29,988.00); September -990.00 + 3,300.00 -
4,400.00 = **-2,090.00** (to 27,898.00). Together 7,898.00.

| Variant | Statements | Expected |
|---|---|---|
| (a) monthly | July (2-5), August (6-7), September (8-10); any upload order; August newest first | the golden result; no finding |
| (b) overlap | July-August and August-September, or the quarter and August; either upload order; also with line 6 blank on both | the golden result: August counted once, bank net 7,898.00 (twice would be 7,898.00 + 6,050.00 = 13,948.00); `repeated_lines`: August's two lines on the later upload |
| (c) exported twice | lines 2-10, and the same with CRLF line endings; with balances, and all blank | the golden result (twice would be 15,796.00); `repeated_lines`: the second file's nine lines. All blank: opening and closing null, and `balance_not_stated` for the first file's nine lines |
| (d) two equal payments, July only | July + second fee; alone, or with a second statement of 31 July (both fees) | bank net 3,938.00 - 22.00 = **3,916.00**, opening 20,000.00, closing 23,916.00; feed and ledger 3,938.00; one `missing_in_feed` -22.00; unexplained 3,916.00 + 22.00 - 3,938.00 = **0.00**; with the second statement `repeated_lines`: its two lines |
| (e) newest first | card fee, then July from line 5 back to line 2 (July); card fee, line 5 (31 July only) | July: opening 20,000.00, closing **23,933.00**, bank net 3,938.00 - 5.00 = **3,933.00**. 31 July: opening 23,938.00 + 22.00 = **23,960.00**, closing 23,933.00, bank net **-27.00**. Both: card fee `missing_in_feed` -5.00, unexplained 0.00; no finding |
| (f) gap | July and September; also with line 8 blank | **unknown**. `balances_do_not_run_on`: 31 Jul 23,938.00; the next stated balance implies 28,998.00 + 990.00 = 29,988.00 (line 8), or 32,298.00 - 3,300.00 + 990.00 = 29,988.00 (line 9, line 8 blank); difference **6,050.00** = August's net |
| (g) another account | lines 2-10 and the savings line; two bank accounts, "090" named (ISS-0016 variant (d)) | **unknown**. The savings line implies 5,000.00 before it; the cheque account stands at 32,298.00 or 27,898.00 |
| (h) no balances | the quarter, or the three months, all blank | the golden matches, mismatches and movements; opening and closing null; `balance_not_stated`: all nine lines |
| (i) some balances | the quarter with lines 3, 4 and 6 blank | the golden result: 25,500.00 - 1,320.00 - 220.00 - 22.00 = 23,938.00 (line 5) and 23,938.00 + 8,800.00 - 2,750.00 = 29,988.00 (line 7); no finding |
| (j) unsettled repeat | July-August (all blank) and August-September (all blank). With balances on July-August: variant (s) below, since 2026-12-23 | **unknown**. `repeat_not_settled`: August's two lines on both statements |
| (k) nothing in the period | only the "before" line; or a statement with no line | **unknown**. `no_line_in_period` |
| (l) longer statements | "before" + the quarter + "after", as one statement or three; "older" with "before" + the quarter | the golden result; no finding. 7,000.00 does not run on to 19,000.00, but that gap is not in or beside the period |
| (m) first or last month missing | "before" with August-September; July-August with "after" | **ok**, flagged. July missing: 20,000.00, then 32,738.00 - 8,800.00 = 23,938.00, difference **3,938.00** = July's net; bank net 6,050.00 - 2,090.00 = **3,960.00**, opening 23,938.00; July's four coded feed lines `not_on_statement` 3,938.00; unexplained 3,960.00 - 3,300.00 - 8,800.00 + 3,938.00 + 4,202.00 = **0.00**. September missing: 29,988.00, then 27,398.00 + 500.00 = 27,898.00, difference **-2,090.00** = September's net; bank net 3,938.00 + 6,050.00 = **9,988.00**, closing 29,988.00; `not_on_statement` -990.00 - 4,400.00 = -5,390.00; unexplained 9,988.00 - 0.00 - 8,800.00 - 5,390.00 + 4,202.00 = **0.00** |

Rulings and reasons (the full contract is in the test module's docstring):

- **A break inside the period is unknown**, as in India's bank reconciliation: money moved that no
  statement shows, so every bank total would be wrong (CLAUDE.md non-negotiable 5). The finding gives
  the two lines, both balances and the amount missing.
- **A repeat that the balances prove is counted once.** India answers unknown here. Lodgr departs from
  that because nothing is guessed (the bank printed the same balance after the same payment, in the
  same sequence), because a quarterly statement on top of monthly ones is ordinary practice, and
  because an uploaded document cannot be withdrawn, so a refusal would be permanent.
- **Without balances** a statement is reconciled and flagged: nothing contradicts it, and the layout
  has always allowed the cell to be blank. A possible repeat that no balance settles is unknown.
- **A break at the edge of the period is flagged, not refused**: the missing movement may be outside
  the period (a firm that last uploaded a statement a year ago), or it may be the quarter's first
  month. A CPA should confirm flagged rather than unknown.

## ISS-0059 and ISS-0060 variants (added 2026-12-23, awaiting CPA sign-off)

`checked_by` stays null for these too. What a blank Balance on one copy of a line means. "Line n",
"second fee" and "Blank" are as in the section above; the Xero organisation is unchanged. Synthetic data.

| Extra line | Date | Amount | Balance | So the balance before it was |
|---|---|---|---|---|
| refund | 31 Jul | +22.00 | 23,938.00 | 23,916.00 (the second fee's balance) |
| lines 6 to 10 after two fees | as lines 6 to 10 | as lines 6 to 10 | 32,716.00; 29,966.00; 28,976.00; 32,276.00; 27,876.00 | each 22.00 less than in the golden file: 23,916.00 + 8,800.00; - 2,750.00; - 990.00; + 3,300.00; - 4,400.00 |

| Variant | Statements | Expected |
|---|---|---|
| (n) one blank | the quarter, and the quarter with line 2, 8 or 10 blank; either upload order | the golden result, opening 20,000.00 and closing 27,898.00; `repeated_lines`: the later upload's nine lines. With line 8 blank, July alone: 20,000.00 to 23,938.00, net 3,938.00; August alone: 23,938.00 to 29,988.00, net 6,050.00 |
| (o) reversal | July (2-5); second fee, refund, line 6; the same with line 6 blank | July: net 3,938.00 - 22.00 + 22.00 = **3,938.00**, closing 23,938.00; `missing_in_feed` -22.00 and +22.00, total 0.00; unexplained 3,938.00 - 0.00 - 3,938.00 = **0.00**; `repeated_lines`: the third file's two July lines. Counted twice the net is 3,938.00 as well, so the balances cannot show it |
| (p) balance on a day's last line | July (2-5, exported during 31 July); lines 2-4, line 5 blank, second fee, lines 6 and 7 after two fees; or the same from line 5 on | July: closing **23,916.00**, net **3,916.00**, one `missing_in_feed` -22.00, unexplained 3,916.00 + 22.00 - 3,938.00 = **0.00**. Line 5 is one fee: 23,938.00 - 22.00 = 23,916.00; twice, 23,938.00 - 22.00 - 22.00 = 23,894.00 |
| (q) one or two | July; line 5 blank and lines 6-10 as in the golden file, or as after two fees | One fee: 23,938.00 + 8,800.00 = 32,738.00, the golden result. Two: 23,938.00 - 22.00 + 8,800.00 = 32,716.00; closing 27,876.00, bank net 7,898.00 - 22.00 = **7,876.00**, `missing_in_feed` total 3,300.00 - 22.00 = **3,278.00**, unexplained 7,876.00 - 3,278.00 - 8,800.00 + 4,202.00 = **0.00**; no finding |
| (r) nothing settles it | July; lines 5-10 all blank. Or line 5 alone, blank and stated | **unknown**, `repeat_not_settled`: line 5 on both. After 23,938.00 nothing is stated, so one fee and two fit alike. Adding a statement from 31 July on with every balance settles it: one fee, net 7,898.00; two, net 7,876.00 |
| (s) one statement states | July-August with balances, August-September all blank | the golden result, closing null. From 23,938.00 to 29,988.00 is 6,050.00: August once (twice would be 12,100.00). `repeated_lines`: August on the second; `balance_not_stated`: lines 8-10 |
| (t) balances added | the quarter all blank, and the quarter or the three months with balances; July-August and August-September all blank, and the quarter with balances; either order | the golden result, opening 20,000.00, closing 27,898.00; `repeated_lines` only |
| (u) balances for one month | the quarter all blank, and August with balances | the golden result, opening and closing null; `repeated_lines`: August; `balance_not_stated`: lines 2-5 and 8-10 |

Rulings and reasons (the full contract is in the test module's docstring):

- **A blank says nothing**, so it cannot make two copies of a line different. One stated line in common
  fixes how two statements lie; the rest follows, because a statement leaves no line out.
- **With no stated line in common the balances decide, both ways.** Exactly one count may fit. This
  changes (j) with balances on one statement from unknown to settled: the refusal guarded against
  guessing, and here nothing is guessed. What the balances cannot tell stays unknown.
- **The advice has to work.** "Upload a statement with balances" used to turn a usable result into an
  unknown for good.

## ISS-0058 variants (added 2026-12-25, awaiting CPA sign-off)

`checked_by` stays null for these too. Single days whose order or copies the balances do not settle. "Line
n", "second fee", "card fee" and "Blank" are as in the sections above; the Xero organisation is unchanged.
Synthetic data. Every file named "31 July" has lines of that day only.

| Extra line | Date | Amount | Balance | So the balance before it was |
|---|---|---|---|---|
| refund | 31 Jul | +22.00 | 23,938.00 | 23,916.00 (the second fee's balance) |
| refund of line 5 | 31 Jul | +22.00 | 23,960.00 | 23,938.00 (line 5's balance) |
| refund after the card fee | 31 Jul | +22.00 | 23,933.00 | 23,911.00 = 23,916.00 - 5.00 |
| card fee after two fees | 31 Jul | -5.00 | 23,911.00 | 23,916.00 (the second fee's balance) |
| fee, refund and card fee of August | 3 Aug | -22.00, +22.00, -5.00 | 23,916.00; 23,938.00; 23,933.00 | 23,938.00 (line 5's balance) before the first |

| Variant | Statements | Expected |
|---|---|---|
| (v) both ways | 31 July: second fee, refund. Alone; with July (2-5); with August (6-7) | **ok**, net of the two 0.00. Alone: opening and closing null, `line_order_not_settled`: both lines. With July: 20,000.00 and 23,938.00; with August: 23,938.00 and 23,938.00; no finding |
| (w) two places | 31 July: second fee, refund; and second fee, then lines 6-10 after two fees. Or 31 July: line 5; and refund of line 5, line 5 again, lines 6-10. Each also with the days before | **unknown**, `repeat_not_settled`: the line on both. First pair: one fee 23,938.00 -> 23,916.00 on both, or two with the refund between. Second pair: line 5 again, or the first of two. Counted once or twice the net differs by 22.00. With a statement from 15 July to 12 August: 3,938.00 - 22.00 + 22.00 - 22.00 + 6,050.00 - 2,090.00 = **7,876.00**, `missing_in_feed` 3,300.00 - 22.00 + 22.00 - 22.00 = **3,278.00**; and 7,898.00 + 22.00 - 22.00 = **7,898.00**, 3,300.00 |
| (x) nets to nil | July (2-5), fee and refund of August; and the same two, with the card fee of August on either file or not at all, or listed newest first | to 3 August: closing 23,933.00, net **3,933.00**; without the card fee 23,938.00, **3,938.00**. `repeated_lines`: the two lines on the later upload |
| (y) a gap that is closed | three files of 31 July: second fee; card fee, blank; refund after the card fee. Alone, or with July | **ok**, closing 23,933.00, `placed_by_fit`: the card fee (since ISS-0093). Alone: 23,938.00 - 22.00 - 5.00 + 22.00, net **-5.00**. With July: 3,938.00 - 5.00 = **3,933.00**. With a card fee of 8.00, one of 30 July, or +5.00 instead: **unknown**, `balances_do_not_run_on` |
| (z) cell by cell | 31 July: fee and fee, blank, card fee after two fees; and fee, blank, card fee after two fees | **unknown**, `repeat_not_settled`: all five lines. Listed oldest first the second is the end of the first (net -49.00); newest first it goes on after it: -22.00 - 22.00 - 5.00 - 22.00 = -71.00, 23,960.00 to 23,889.00. The same with the days around it. Counted once, net **-49.00**, where dates or balances show how both run, where the files are the same, or where both readings leave the same lines (fee, card fee, fee) |

Rulings and reasons (the full contract is in the test module's docstring):

- **A balance stated alike on both is proof only while the balances rule out the other reading.** After a
  refund they do not. A wrong total in an ok run says nothing; an unknown says what to upload, and that
  statement settles it.
- **Lines that net to nil are counted once all the same**: an export made during a day and a later one are
  ordinary, and no total can be wrong.
- **(z) is the user's decision** of 2026-12-25 (ISS-0058, point 7).

## ISS-0061 variants (added 2026-12-26, awaiting CPA sign-off)

`checked_by` stays null for these too. A line that two files state alike, and a third file of that day. The
bank's own record of each, July 2026, amount and balance after it; (n) is its n-th line. Synthetic data; the
Xero organisation is unchanged, so its feed has none of these lines.

| Bank | Lines | Net |
|---|---|---|
| A, from 100.00 | 1 Jul +10.00 110.00; 2 Jul +10.00 120.00, -10.00 110.00, +10.00 120.00; 3 Jul +10.00 130.00, -10.00 120.00 | 4 x 10.00 - 2 x 10.00 = **20.00** |
| B, from 100.00 | 1 Jul -10.00 90.00; 2 Jul -10.00 80.00, +10.00 90.00, -10.00 80.00; 3 Jul +10.00 90.00, +10.00 100.00 | 3 x 10.00 - 3 x 10.00 = **0.00** |
| C, from 100.00 | 2 Jul -13.00 87.00, +2.00 89.00, +11.00 100.00, -13.00 87.00, +5.00 92.00 | -26.00 + 18.00 = **-8.00** |

| Variant | Statements | Expected |
|---|---|---|
| (aa) a line too many | A(1, 2); A(3-5); A(4-6), newest first | **unknown**, `repeat_not_settled`: A(2) and A(4), +10.00 to 120.00 on 2 July. Counted once, 3 July's +10.00 is there twice: 30.00, closing 130.00. With all of A: 100.00 to 120.00, net **20.00** |
| (ab) a false break | B(4-6); B(1, 2); B(3-5) | **unknown**, `repeat_not_settled`: B(2) and B(4), -10.00 to 80.00. No break of 20.00 between two lines of 3 July. With all of B: 100.00 to 100.00, net **0.00** |
| (ac) a line too few | C(2); C(4, 5); C(3), blank; C(1). Also with 1 Jul +5.00 100.00 | **unknown**, `repeat_not_settled`: C(1) and C(4), -13.00 to 87.00. Counted once: 5.00. With 1 July +5.00, all of C and 3 July +1.00 93.00: 95.00 to 93.00, net 5.00 - 8.00 + 1.00 = **-2.00** |
| (ad) thirty between | 1 Jul +5.00 100.00, 2 Jul -30.00 70.00; thirty files of 2 July, +1.00 each, 71.00 to 100.00; 2 Jul -30.00 70.00, 3 Jul +5.00 75.00 | **unknown**, `repeat_not_settled`: the two -30.00. 70.00 + 30 x 1.00 = 100.00, from where the second one starts |
| (ae) no other file fits | two files that share lines of 2 or 3 July, and a third: the rest of that day; that day without balances; a charge of 13.00 and its reversal; all of that day; lines that net to nil; the shared line's file uploaded twice | **ok**, each line once, `repeated_lines` only: 100.00 + 500.00 - 22.00 - 67.00 - 13.00 - 8.00 = **490.00** (twice); 95.00 + 30.00 - 5.00 - 13.00 + 13.00 = **120.00**; 95.00 + 5.00 - 10.00 + 10.00 - 10.00 - 10.00 = **80.00**; 100.00 - 22.00 - 22.00 + 22.00 + 5.00 = **83.00**; 95.00 + 5.00 - 10.00 + 10.00 = **100.00** |
| (af) three exports | lines 2-7; 5-8; 6-10 of the golden file | the golden totals, `repeated_lines` only |

Rulings and reasons (the full contract is in the test module's docstring):

- **A line stated alike is in doubt when lines of other files fit between its two copies** (the user's
  decision of 2026-12-26), whichever files these are and however many. An ok run with a wrong total says
  nothing; an unknown says what to upload, and that statement settles it.
- **A file stands there once.** A file with a charge and its reversal runs on in both directions. Read first
  the one way and then the other it would fill any gap, and every overlap beside it would be in doubt.
- **Lines that net to nil are still counted once.** That can leave a wrong total where a one-day file lies by
  chance in another; the contract says so under "Not detectable". Calling them all unknown would lose one right
  result in five on days that come back to a balance.

## ISS-0091 variants (added 2026-12-30, awaiting CPA sign-off)

`checked_by` stays null for these too. Several files of one day that state no balance. The bank's own record of
each, July 2026, from 100.00, amount and balance after it; (n) is its n-th line. A line in *italics* is alone in a file
that leaves its balance out; the others are in files with every balance. Synthetic data; the Xero
organisation is unchanged, so its feed has none of these lines.

| Bank | Lines | Net |
|---|---|---|
| D | *1 Jul -5.00* 95.00; 1 Jul -13.00 82.00; *1 Jul +45.00* 127.00; 2 Jul -7.00 120.00 | **20.00** |
| E | 2 Jul +30.00 130.00, -20.00 110.00 (one file), *+8.00* 118.00, *-4.00* 114.00, +9.00 123.00 | **23.00** |
| F | *1 Jul -5.00* 95.00; 1 Jul -13.00 82.00; *1 Jul +45.00* 127.00; 2 Jul -5.00 122.00; *2 Jul +5.00* 127.00 | **27.00** |
| G | 1 Jul +1.00 101.00; *2 Jul +2.50* 103.50; 2 Jul -20.00 83.50; *2 Jul +0.70* 84.20; *3 Jul +6.00* 90.20; *3 Jul -3.10* 87.10; *4 Jul +4.40* 91.50; 4 Jul +11.00 102.50, -12.00 90.50 (one file); *4 Jul +0.35* 90.85; 5 Jul +1.00 91.85 | **-8.15** |
| H | 1 Jul +1.00 101.00; 2 Jul *+1.10* 102.10, *+2.20* 104.30, *+3.30* 107.60, -20.00 87.60, *-5.05* 82.55, *-6.06* 76.49, *-7.07* 69.42; 3 Jul -1.00 68.42 | **-31.58** |
| I | 1 Jul +1.00 101.00; 2 Jul *+2.50* 103.50, -20.00 83.50, *+8.00* 91.50, *-4.00* 87.50, +9.00 96.50, *+0.70* 97.20; 3 Jul -1.00 96.20 | **-3.80** |
| J | 2 Jul +1.00 101.00, *+1.10* 102.10, *+2.20* 104.30, *+3.30* 107.60, *+4.40* 112.00, *+5.50* 117.50, *+6.60* 124.10, -1.00 123.10 | **23.10** |

| Variant | Statements | Expected |
|---|---|---|
| (ag) one before, one after | D | **ok**, opening null, closing 120.00; `balance_not_stated`: D(1). 82.00 + 45.00 - 7.00 = 120.00, so +45.00 is after the -13.00; -5.00 after it too would give 115.00. `placed_by_fit` (since ISS-0093): D(3). With all of D and 3 July +1.00: 100.00 to 121.00, net **21.00** |
| (ah) two in one gap | E | **ok**, 100.00 to 123.00, `placed_by_fit` (since ISS-0093): E(3), E(4). From 110.00 to 123.00 - 9.00 = 114.00 is 4.00 = 8.00 - 4.00. With 1 July +1.00 from 99.00, all of E and 3 July +1.00: 99.00 to 124.00, net **25.00** |
| (ai) more than one place | F | **ok**, net 27.00, opening and closing null, `line_order_not_settled`: all lines. From 82.00 to 122.00 + 5.00 = 127.00 is 45.00 = F(3), as the bank has it; or F(1) + F(3) + F(5) = -5.00 + 45.00 + 5.00, and then the files run from 95.00 to 122.00. The same with the +45.00 in 28 files. With all of F and 3 July +1.00: 100.00 to 128.00, net **28.00** |
| (aj) the day before settles it | F and 30 June +1.00 100.00 | **ok**, net 27.00, both null because the first and the last line state none; `balance_not_stated`: F(5) only |
| (ak) four days | G | **ok**, 100.00 to 91.85, no finding |
| (al) three before, three after | H | **ok**, 100.00 to 68.42, no finding |
| (am) in a gap and around it | I | **ok**, 100.00 to 96.20, no finding |
| (an) six in one gap | J | **ok**, 100.00 to 123.10, `placed_by_fit` (since ISS-0093): J(2) to J(7). From 101.00 to 123.10 + 1.00 = 124.10 is 23.10, the sum of the six |
| (ao) something is missing | E without -4.00; with -5.00, or -4.00 of 1 July, in its place; E with a gap of 8.00 and one file of +4.00 uploaded twice, or a file with +8.00 and +1.00; D with -6.00 for -5.00, after 30 June 100.00 | `balances_do_not_run_on`: **unknown**; the last one ok if the break is between 30 June and the period |
| (ap) a repeat in doubt | E and a file with 2 July +9.00, no balance | **unknown**, `repeat_not_settled` only: E(5) and that line |
| (aq) more than can be tried | thirty files of 2 July without a balance and one with; alone, or with 1 and 3 July; or the thirty between two with | the right totals, or null balances, or a break with `line_order_not_settled` beside it |

Rulings and reasons (the full contract is in the test module's docstring):

- **A break says that something is missing.** Where one order of the files runs on, nothing shows that. The advice to
  look for a statement that does not exist is worse than none.
- **The price: a missing file that the others hide.** The more places are tried, the more often files without balances
  fill by chance the gap of one that is missing. Measured in ISS-0091: one or two real breaks in a thousand. Since
  ISS-0093 `placed_by_fit` says where that may be.
- **A balance that depends on a guess is null**, as in (v).

## ISS-0093 variants (added 2026-12-30, awaiting CPA sign-off)

`checked_by` stays null for these too. Files without balances that stand where they do only because they fit there.
Written as in the section above: the bank's own record, July 2026, from 100.00 unless it says otherwise, amount and
balance after it; a line in *italics* leaves its balance out; a file for each line unless it says otherwise. Synthetic
data; the Xero organisation is unchanged, so its feed has none of these lines.

| Bank | Lines | Net |
|---|---|---|
| K | 2 Jul *+15.00* 115.00, -20.00 95.00 (one file), +30.00 125.00, +15.00 140.00, *+5.00* 145.00, *-30.00* 115.00 | **15.00** |
| L | 2 Jul +15.00 115.00, +30.00 145.00, *-5.00* 140.00, *-20.00* 120.00, +5.00 125.00 | **25.00** |
| M | 2 Jul +10.00 110.00, *+3.00* 113.00, *+1.50* 114.50, -2.00 112.50; 3 Jul +20.00 132.50, *-4.00* 128.50, *-1.25* 127.25, +6.00 133.25; 4 Jul -7.00 126.25, *+2.20* 128.45, *+0.40* 128.85, +1.00 129.85 | **29.85** |
| N | 2 Jul +10.00 110.00, *+4.00* 114.00, +9.00 123.00, *+8.00* 131.00, *-4.00* 127.00; 3 Jul +1.00 128.00 | **28.00** |
| O, from 9,999.00 | 1 Jul +1.00 10,000.00; 2 Jul -958.00 9,042.00, *-898.00* 8,144.00, -899.00 7,245.00, *-315.00* 6,930.00; 3 Jul *-971.00* 5,959.00, *-590.00* 5,369.00 | **-4,630.00** |
| P | 1 Jul +1.00 101.00; 2 Jul +5.00 106.00, -3.00 103.00, +7.00 110.00, *-3.00* 107.00 | **7.00** |
| Q | 2 Jul +5.00 105.00, *-3.00* 102.00, +7.00 109.00; 3 Jul +1.00 110.00 | **10.00** |
| R | 1 Jul +1.00 101.00; 2 Jul +5.00 106.00, *-3.00* 103.00, +7.00 110.00; 3 Jul +1.00 111.00 | **11.00** |
| S, from 104.00 | 1 Jul +1.00 105.00; 2 Jul *-5.00* 100.00, +5.00 105.00, +2.00 107.00, -2.00 105.00, +5.00 110.00 | **6.00** |

| Variant | Statements | Expected |
|---|---|---|
| (ar) a repeat was in doubt | K without the +30.00 | **ok**, net 15.00 + 5.00 - 30.00 - 20.00 + 15.00 = **-15.00**, which is wrong by the 30.00. The two that state none move 140.00 to 115.00, and the first file is read from its last line: opening 125.00, closing null. `balance_not_stated`: K(1); `placed_by_fit`: K(5), K(6) |
| (as) nothing was said | L without the +30.00; and L | **ok**, 120.00 + 5.00 - 5.00 - 20.00 + 15.00 = 115.00, net **-5.00**, wrong by the 30.00; `placed_by_fit`: L(3), L(4). With it net **25.00**, both balances null, `line_order_not_settled`: all lines; and the same note |
| (at) the same files, another bank | D is also what is left of: from 50.00, 1 Jul *+45.00* 95.00, -13.00 82.00, **+50.00** 132.00, *-5.00* 127.00; 2 Jul -7.00 120.00, without the +50.00. E of: 2 Jul +30.00, -20.00 110.00, **+4.00** 114.00, +9.00 123.00, *+8.00* 131.00, *-4.00* 127.00, without the +4.00. N(1-3) of: 2 Jul +10.00 110.00, **+4.00** 114.00, +9.00 123.00, *+4.00* 127.00, without the first +4.00 | what D, E and (ax) have: net 20.00 where the bank has **70.00**; 23.00 where it has **27.00**, twice. So the note is there whether or not a file is missing |
| (au) beside the other notes | I without 3 July; 1 Jul +1.00 101.00, 2 Jul *+2.50* 103.50, -20.00 83.50, *+0.70* 84.20; E and a file with 2 July *-7.00*; E with the +8.00 uploaded twice; E with +8.00, -3.00 (one file) and -1.00 for its two | **ok**. I: 100.00, closing null, net -3.80 + 1.00 = **-2.80**; `balance_not_stated`: I(7), `placed_by_fit`: I(2), I(4), I(5). Second: closing null, net 1.00 + 2.50 - 20.00 + 0.70 = **-15.80**; `balance_not_stated`: the +0.70, `placed_by_fit`: the +2.50. E: net 23.00 - 7.00 = **16.00**, both null; `balance_not_stated`: the -7.00, `line_order_not_settled`: all lines, `placed_by_fit`: E(3), E(4). Twice: `repeated_lines`: the later upload, `placed_by_fit`: the first one and E(4). One file of two lines: all three lines |
| (av) three days | M | **ok**, 100.00 to 129.85; `placed_by_fit`: M(2), M(3), M(10), M(11). Not 3 July, whose lines have to move 112.50 to 126.25 + 7.00 = 133.25 |
| (aw) a balance on one side only | E after 30 June +1.00 100.00; E before 3 July -1.00 122.00, period 1 to 2 July | **ok**, 100.00 to 123.00, `placed_by_fit`: E(3), E(4) |
| (ax) one alone | N(1-3); N | **ok**, `placed_by_fit`: N(2), as 114.00 - 110.00 = 4.00. All of N: 100.00 to 128.00; N(2), N(4), N(5), as +8.00 - 4.00 would close the gap as well |
| (ay) all on one side | K; 2 Jul +10.00 110.00, *+5.00* 115.00, *-5.00* 110.00, +3.00 113.00; 1 Jul +1.00 101.00, 2 Jul *+2.00* 103.00, *+3.00* 106.00, -4.00 102.00; 1 Jul +1.00 101.00, 2 Jul *-5.00* 96.00, +5.00 101.00; E with every balance | **ok**, no `placed_by_fit`. K: net **15.00**, both null, `balance_not_stated`: K(1), K(5), K(6), `line_order_not_settled`: all lines. Second: net **13.00**, both null, the same two notes: 110.00 is where the +3.00 starts without them. Third: 100.00 to 102.00, no finding; 101.00 + 5.00 = 106.00, both before the -4.00. Fourth: 100.00 to 101.00, no finding; the -5.00 leads from 101.00 to 96.00, so it is before the +5.00. Fifth: no finding |
| (az) two days around it, or outside | E, 30 June and 3 July as in (aw), period 1 to 2 July; E and 3 July, period from 3 July; I without one of I(2) to I(7) | **ok**, 100.00 to 123.00, no finding; **ok**, 123.00 to 122.00, no finding; **unknown**, `balances_do_not_run_on` |
| (ba) unknown | E, 4 July -1.00 120.00 and 5 July -1.00 119.00; E, two files of 4 July: *-1.00*, and *-1.00*, *-3.00* | **unknown**, only `balances_do_not_run_on` from 123.00 to 120.00 + 1.00 = 121.00, difference -2.00; only `repeat_not_settled`: the two -1.00 |
| (bb) the advice followed | (ar); L without the +30.00; I without 3 July; D; O; each with every line and balance of its bank and +1.00 on 30 June and on 1 August | the bank's totals: **15.00**, **25.00**, **-2.80**, **20.00**, **-4,630.00**; `repeated_lines` only |
| (bc) either of two gaps | 5 July, +10.00 each: 110.00, 125.00, 140.00; *+5.00* | **unknown**, `balances_do_not_run_on`, difference 5.00, and `line_order_not_settled`: all four lines |
| (bd) a gap outside the period | from 99.00: 2 Jul +1.00 100.00; 3 Jul +3.00 103.00 (missing); 4 Jul *-5.00* 98.00, -13.00 85.00, *+45.00* 130.00; 5 Jul -7.00 123.00; period from 5 July | **ok**, 130.00 to 123.00, no finding. Both without a balance before the -13.00: 85.00 to 130.00 would be a break at the edge |
| (be) beside a statement of several days | P(1-2) in one file, P(4), P(5), without P(3); Q(1), Q(2), Q(3-4) in one file | **ok**. P: 106.00 - 3.00 + 7.00 = 110.00, so 100.00 to 110.00, net **10.00** where the bank has 7.00; `placed_by_fit`: P(5). Q: 105.00 - 3.00 + 7.00 = 109.00, 100.00 to 110.00, right; `placed_by_fit`: Q(2) |
| (bf) not placed by fitting | R(1-2) in one file, R(3), R(4), R(5); R(1-2) and R(4-5) in one file each, with R(1) and R(5) in italics too, and R(3); S(4-5) in one file, the others alone | **ok**, no `placed_by_fit`. R: 100.00 to 111.00, no finding, as 1 and 3 July state a balance. Second: net **11.00**, both null, `balance_not_stated`: R(1), R(5); by its date R(3) has only the place between the two. S: 104.00 to 110.00, no finding: S(4-5) come back to 105.00, so they stand after S(3) or before S(2), and in the first case S(2) is the first of its day |

Rulings and reasons (the full contract is in the test module's docstring):

- **The user's decisions** of 2026-12-30: the run stays ok and a note is added; it covers one statement alone in a gap
  too. Not chosen: to keep such a run unknown.
- **The note cannot tell a right result from a wrong one**: (at). It says where nobody but the bank can.
- **None between two days that state a balance.** There the sum of the lines is known, so a missing statement shows. A
  note there would say something false. What it takes away stands beside right results.
- **A statement of several days is one of the others of the day it ends or begins on** ((be); raised by the fixer).
  The same lines have the same risk, wherever the bank or the client cut the files.
- **No line in two notes that say nothing checks it.** `balance_not_stated` has the lines without any check,
  `placed_by_fit` those checked by their fitting only.
- **It is no proof that nothing is missing elsewhere.** Measured in ISS-0093: most wrong totals with a file missing
  have other reasons, which the contract names under "Not detectable".

## ISS-0107 variants (added 2026-12-31, awaiting CPA sign-off)

`checked_by` stays null for these too. Statements with opening and closing balance rows: dated, Debit and Credit
blank or 0.00. That Australian exports have such rows is an assumption (banks publish no standard for this layout).
A line in *italics* leaves its balance out. Synthetic data; the Xero organisation is unchanged, so its feed has none
of the lines of (bd) to (bh).

| Variant | Statement | Expected |
|---|---|---|
| (bb) no lines | the quarter; August (lines 6, 7) after a row of 1 Aug 23,938.00 and before one of 31 Aug 29,988.00 | the golden result; `repeated_lines`: August's two lines on the later upload. The rows are named nowhere |
| (bc) nothing else in the month | July; for August only a row of 1 Aug 23,938.00, blank or 0.00; period August | **unknown**, `no_line_in_period` |
| (bd) lines missing | row of 1 Jul 1,000.00; 2 Jul *-50.00*; 3 Jul +20.00 900.00 | **unknown**: 900.00 - 20.00 + 50.00 = 930.00 after the row's 1,000.00, difference **-70.00**; `balances_do_not_run_on`: the row and the +20.00 |
| (be) blank balances | 2 Jul -50.00 950.00, 3 Jul +20.00 970.00, 6 Jul -5.00 965.00: only 970.00 stated, or none, with rows of 1 Jul 1,000.00 and 31 Jul 965.00; none stated, with the first row only; 950.00 blank, with a row of 0.00 whose own balance is blank | net **-35.00** each. The first two: **1,000.00** and **965.00**, no finding, as 1,000.00 - 50.00 + 20.00 = 970.00 and 970.00 - 5.00 = 965.00. One row, nothing to hold it against: both null, `balance_not_stated`: the three lines. The last: opening null, closing 965.00, `balance_not_stated`: the -50.00 |
| (bf) a row with nothing in it | row of 1 Jul 1,000.00; *-50.00*; 2 Jul, no amount, no balance; *+20.00*; *-5.00* | **unknown**, the document named as unreadable |
| (bg) the order of a day | 20 Jul +500.00 1,500.00, -500.00 1,000.00: with a row before them of 1,500.00, or after them of 1,000.00, or of 21 Jul 1,500.00 after them. 20 Jul *-20.00*, -30.00 950.00: with a row before them of 1,000.00, or of 980.00 | 1,500.00 and 1,500.00 (read from the bottom); 1,000.00 and 1,000.00; both null, `line_order_not_settled`. Net **-50.00**: 1,000.00 - 20.00 - 30.00 = 950.00 as listed, so **1,000.00** and **950.00**; or 980.00 - 30.00 = 950.00 first, then the -20.00, whose balance nothing states: **980.00** and null, `balance_not_stated`: the -20.00 |
| (bh) a copy without the rows | the three lines of (be), none with a balance, with both rows; and the same lines alone. 20 Jul *-30.00*, *-20.00* (newest first) between rows of 950.00 and 1,000.00; and the same lines alone | **1,000.00** to **965.00**, net **-35.00**, not -70.00; **1,000.00** to **950.00**, net **-50.00**, not -100.00; `repeated_lines`: the later upload |

Rulings and reasons (the full contract is in the test modules' docstrings, India's for the rows and for the order of a day):

- **As in India.** The rows are what the bank says of its own statement, so they are neither lines nor ignored. A
  month that was ok with such a row of 0.00 and nothing else becomes unknown.
- **They state what the first and last line leave blank.** Statements that print a balance once a day, or not at all, say
  where they begin and end only there. But a row alone, with nothing in its file to agree with, gives no balance: it
  may be the balance of another time.
- **A row with nothing in it stays unreadable**, as before: it may be a payment whose amount is lost.

## ISS-0157 variants (added 2027-01-02, awaiting CPA sign-off)

`checked_by` stays null for these too. A day that runs on in more than one order, beside a day of which a statement is missing or between
two that contradict each other. Written as in the ISS-0093 section: a line in *italics* leaves its balance out. Synthetic data; the Xero
organisation is unchanged, so its feed has none of these lines. Period July. India has the same in README section 5 of `in-reco-2026q2`, 5u to 5w.

| Variant | Statements | Expected |
|---|---|---|
| (bi) a day that lacks a statement | 31 July *-7.00*; +10.00 110.00; 1 August +10.00 120.00; +5.00 108.00; a file for each. Between the last two the bank has -17.00 103.00, which is on none | 1 August begins with 110.00 or, if the +5.00 is first, with 103.00. So the -7.00 is the first line of 31 July, 107.00 to 100.00 to 110.00, or the last one, 100.00 to 110.00 to 103.00: opening and closing **null**, net **3.00**, `line_order_not_settled`: both lines. `balance_not_stated` may name the -7.00 as well: if it is the first line, no balance before it is stated. Before: opening 100.00 |
| (bj) two days that contradict each other | 30 July -5.00 80.00; 31 July -20.00 80.00, +20.00 100.00; 1 August +10.00 110.00. And the same on 30 June, 1 July and 2 July | **ok**: opening 85.00, closing **null**, net **-5.00**. **unknown**: more days of the period follow 1 July. Both: `balances_do_not_run_on` after the day in the middle, 80.00 to 110.00 - 10.00 = 100.00, difference **20.00**, and `line_order_not_settled`: its two lines. Before: closing 80.00 in the first, and the break alone in the second |

Rulings and reasons:

- **Never a likely one.** In (bi) one missing statement is more likely than two, and then 31 July would end with 110.00. But that is a guess about
  files that nobody has, so the balance stays empty and the reason is named.
- **The price.** Counted by Team 1 in 30,000 made-up accounts of three days with a file missing beside the period: of 228 wrong balances 188 are
  gone, and of 58,344 right ones 262 (0.45 %) are null now too. All of them have amounts that come back; with amounts to the cent no balance
  changed. The statement that settles it is the one that `line_order_not_settled` asks for.
- **The outcome stays** where it was. (bj) is ok at the end of the period and unknown at its start, because the break is named after the day.

## ISS-0136 variants (added 2027-01-02, awaiting CPA sign-off)

`checked_by` stays null for these too. The balance rows of a file of one day against what other files make of that day. A line in *italics*
leaves its balance out. Synthetic data; the Xero organisation is unchanged, so its feed has none of these lines. Period July. More of
(bk) is in README section 5 of `in-reco-2026q2`, 5x.

| Variant | Statements | Expected |
|---|---|---|
| (bk) another file against a row | 6 Jul +500.00 2,800.00, -500.00 2,300.00, row of 6 Jul 2,300.00; row of 8 Jul 2,800.00, 10 Jul -500.00 2,300.00, +500.00 2,800.00 | 6 July ends with 2,300.00. From there 10 July ends with 2,300.00, by its own row with 2,800.00: opening **2,300.00**, closing **null**, net **0.00**, `line_order_not_settled`: the two lines of 10 July. Before: closing 2,300.00, no finding |
| (bl) rows at both ends, lines in either order | row of 1 Jul 1,000.00; 20 Jul *+500.00*, *-200.00*; row of 31 Jul 1,300.00. Alone; with the two lines in another file, the other way round; with -200.00 800.00, +500.00 1,300.00 in another file | 1,000.00 + 500.00 - 200.00 = 1,300.00 in either order: **1,000.00** and **1,300.00**, net **300.00** each time; alone no finding, else `repeated_lines`: the later upload. Before: alone both null with `balance_not_stated`, the other two **unknown**, `repeat_not_settled` |
| (bm) a gap beside them | row of 2 Jul 800.00; *+300.00*, *-200.00*; row of 2 Jul 900.00. Row of 5 Jul 800.00; +300.00 1,100.00 | **unknown**: 2 July ends with 900.00, 5 July begins with 1,100.00 - 300.00 = 800.00, difference **-100.00**; `balances_do_not_run_on`. Before: ok, net 400.00, closing 1,100.00, and only `balance_not_stated`: the two lines |

Rulings and reasons:

- **No balance that a file of the client contradicts.** The row may be the balance of another time, so it is no break; but then nobody knows that
  either. The statement that `line_order_not_settled` asks for settles it.
- **Rows at both ends agree with each other.** What they say of the beginning and the end of the day does not depend on the order of the lines
  between them. Before, a file listed newest first had both balances and the same file listed oldest first had none.
- **What it gives and costs.** Counted by Team 1 in 40,000 made-up accounts of files of one day, half of which state no balance on their lines: 1,752
  balances that were null are given now, all of them right, and 14 right ones are null. Of the 20,000 with a file missing 86 that were ok are
  unknown, with the gap named.

## ISS-0146 variants (added 2027-01-02, awaiting CPA sign-off)

`checked_by` stays null for these too. The golden statement with quotation marks in its descriptions; the Xero organisation is unchanged.
Lines are those of the file, the header is line 1.

| Variant | Statement | Expected |
|---|---|---|
| (bn) a stray mark | July, each alone: (1) the mark `"` as the description of lines 2 and 3; (2) no balances, the mark on lines 3 and 4; (3) dates of one digit, a mark before the description of line 2 and after that of line 5 | **unknown**, the document is named, and its line **2**, **3** and **2**. Before, all ok: (1) +5,500.00 is in the description, and -1,320.00 24,180.00 stands beside 1 July: opening 24,180.00 + 1,320.00 = 25,500.00, net 3,938.00 - 5,500.00 = -1,562.00. (2) -1,320.00 is gone: net 5,258.00, and only `balance_not_stated`. (3) one line, -22.00 23,938.00: opening 23,960.00 |
| (bo) a description over several lines | the quarter, each description of two or three lines with commas, dates and amounts, and marks written twice | the golden result, each line cited where it begins; no finding |

Ruling and reason: a description over several lines has a piece of a name, an address or a reference on each of them (reports of such exports, read 2027-01-02:
https://github.com/moneymanagerex/moneymanagerex/issues/1643, https://bugs.kde.org/show_bug.cgi?id=261084). Three columns of amounts, a line break and a date are only
there when the end of one line of the statement and the beginning of the next have come into the cell. The run then asks for the file again, and not for
payments that the bank has.

## ISS-0121 variants (added 2027-01-01)

Rules and cases: `tests/scenarios/test_reconciled_without_a_file.py`. No figure of this dataset is another one.

- A letter beside the golden statement: the reconciliation above, and it names the letter as a file that was not read.
- The golden statement with `275O.OO` for `2750.00` in line 7, uploaded twice: unknown, as before, and the list has both uploads.

## ISS-0055 variants (added 2026-12-22, awaiting CPA sign-off)

Feed lines of 25 September with no transaction and no statement line, added to `sim/xero.json` in the
test. The statement is the golden one.

| Feed-only lines | Feed net | `uncoded_total` | `unexplained_difference` |
|---|---|---|---|
| `sl-0009` -9.00 | 4,598.00 - 9.00 = 4,589.00 | 8,800.00 - 9.00 = 8,791.00 | 7,898.00 - 3,300.00 - 8,791.00 + 0.00 + 0.00 + 4,202.00 = **9.00** |
| `sl-0009` +1,234.56 | 5,832.56 | 10,034.56 | 7,898.00 - 3,300.00 - 10,034.56 + 4,202.00 = **-1,234.56** |
| `sl-0009` -9.00 and `sl-0010` +9.00 | 4,598.00 | 8,800.00 | **0.00**; both are listed |

Ruling: names, meanings and formula stay as the user confirmed them for ISS-0016. The line is
`uncoded` once. "Zero when every line is explained" holds, because a feed line that neither the
statement nor the ledger has is not explained. It is the only thing that moves the figure, so a
non-zero difference has one meaning: minus the sum of those lines. If they were taken out, the
figure would be 0.00 for every input. Such a line gets its own `suggested_fix`.
