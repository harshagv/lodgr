# Golden dataset: au-bas-2026q1

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CPA.** Team 1 built the data and worked out every
expected figure by hand on 2026-12-02 (arithmetic below). Until a named CPA or registered tax agent
with membership number sets `checked_by` and `checked_on`, treat every expected figure as
unverified.

## What it models

One synthetic CPA practice (`firm-returns-au`) and the same synthetic client as `au-reco-2026q1`,
**Karri Joinery Pty Ltd** (`au-bas-karri`, ABN `45900000029`), drafting the **BAS for the September
2026 quarter** (`return.draft_requested`, form `BAS`, 2026-07-01..2026-09-30) from its Xero records
under the **accounts method**, then dry run, review, approval and export. Interfaces:
`tests/m3_support.py`. Users are synthetic (`PEOPLE_AU`; CPA/TPB numbers starting 99 are invented).

Profile (`clients.json`): `xero_organisation: karri-joinery` and `bas_g1_includes_gst: true` (the
client reports G1 including GST; ATO Step 1 lets an accounts-method business choose).

`sim/xero.json` is the M2 organisation **after reconciliation**: the eight M2 bank transactions
(au-reco-2026q1, carried over byte-for-byte; a test checks this) plus synthetic ones:

| # | Date | Type | Account / TaxType | LineAmount (GST) | In the quarter |
|---|---|---|---|---|---|
| 1 | 1 Jul | RECEIVE | 200 OUTPUT | 5,500.00 (500.00) | yes |
| 2 | 8 Jul | SPEND | 310 INPUT | 1,320.00 (120.00) | yes |
| 3 | 15 Jul | SPEND | 461 INPUT | 220.00 (20.00) | yes |
| 4 | 31 Jul | SPEND | 404 Bank Fees, default INPUTTAXED, **coded INPUT** | 22.00 (2.00) | yes |
| 5 | 20 Aug | SPEND | 310 INPUT | 2,750.00 (250.00) | yes |
| 6 | 20 Aug | SPEND | DELETED copy of #5 | - | ignored |
| 7 | 5 Sep | SPEND | 445 INPUT | 990.00 (90.00) | yes |
| 8 | 30 Sep | SPEND | 820 GST BASEXCLUDED (ATO payment) | 4,400.00 (0) | excluded |
| 9 | 12 Aug | RECEIVE | 200 OUTPUT (the M2 "uncoded" receipt, now coded) | 8,800.00 (800.00) | yes |
| 10 | 18 Sep | RECEIVE | 200 OUTPUT (the M2 "missing in feed" receipt) | 3,300.00 (300.00) | yes |
| 11 | 22 Sep | RECEIVE | 210 GST-free Sales, EXEMPTOUTPUT | 1,650.40 (0) | yes |
| 12 | 2 Oct | RECEIVE | 200 OUTPUT | 1,100.00 (100.00) | no (next quarter) |
| 13 | 10 Sep | SPEND | 310 INPUT + 461 INPUT (two lines) | 440.55 (40.05) + 110.00 (10.00) | yes |
| 14 | 1 Aug | RECEIVE | 881 Owner Funds Introduced, BASEXCLUDED | 10,000.00 (0) | excluded (a loan) |
| 15 | 25 Sep | RECEIVE | 200 OUTPUT, **LineAmountTypes Exclusive** | 2,000.00 + 200.00 GST | yes |

All transactions are `Inclusive` except #15. Accounts 210 and 881 are this dataset's own chart.

## Expected draft (`expected/bas_draft.json`)

Mapping and sources: rules `au.gst.bas.label_g1`, `label_1a`, `label_1b`, `whole_dollars`
(packs/au/gst/bas_labels; ATO "Instructions for completing your BAS", Step 1 and Step 5).

- **G1** (GST-free, input-taxed and taxable sales, GST included by the client's choice):
  5,500.00 + 8,800.00 + 3,300.00 + 1,650.40 + (2,000.00 + 200.00) = **21,450.40**, rounded down
  to **21,450.00**. Lineage: #1, #9, #10, #11, #15 line 0. #14 (owner's loan, "business loans you
  receive" are not reported at G1) and #12 are out.
- **1A** (GST on sales, from the records): 500 + 800 + 300 + 200 = **1,800.00**. Lineage: #1,
  #9, #10, #15.
- **1B** (GST credits, from the records): 120 + 20 + 2 + 250 + 90 + 40.05 + 10.00 = **532.05**,
  rounded down to **532.00**. Lineage: #2, #3, #4, #5, #7, #13 lines 0 and 1. **Flagged**
  `gst_coding_mismatch` on #4 line 0 (account default INPUTTAXED, coded INPUT): counted as coded,
  never recoded; the approver must acknowledge the flag.

`expected/bas_draft_g1_excluding_gst.json` is the same with `bas_g1_includes_gst: false`: G1 =
21,450.40 - 1,800.00 (the GST on the four taxable lines) = **19,650.40** -> **19,650.00**; 1A and
1B unchanged.

Not prepared in this pass: G2, G3, G10, G11 (full reporting), PAYG withholding and instalments, the
summary labels. Xero invoices and bills are not read in this pass (the organisation has none).

## Expected export (`expected/bas_export.json`)

As for in-gstr3b-2026-09: placeholders for `return_id`/`version`, labels, notice and
`not_prepared` left out; 1B keeps its flag code.

## Judgements a CPA must confirm

1. The bank fee (#4) coded INPUT on an input-taxed account: whether 2.00 is claimable is the
   CPA's call (the flag says so; Lodgr counts it as coded).
2. #11 is coded GST-free by the client; whether that sale is in fact GST-free is the CPA's call.
   Lodgr takes the coding as given (the data only needs one GST-free sale in G1).
3. Rounding: each label is rounded down to whole dollars after summing, per the ATO instruction.
