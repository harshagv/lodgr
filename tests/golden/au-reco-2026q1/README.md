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
