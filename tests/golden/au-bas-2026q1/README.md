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

Not prepared in this pass: every other label of the BAS, listed exactly in `not_prepared` of
`expected/bas_draft.json` (section "Labels of the BAS" below). Xero invoices and bills are not
read in this pass (the organisation has none).

## Labels of the BAS (ISS-0039, added 2026-12-07; awaiting a practising CPA's confirmation)

`not_prepared` must list every label a BAS can carry other than the three drafted (G1, 1A, 1B),
whichever reporting option the client uses (a label not on the client's personalised form costs
nothing in `not_prepared`; a label missing from both the figures and the list is the bug):

| Section | Labels |
|---|---|
| GST (options 1-2) | G2 export sales, G3 other GST-free sales, G10 capital purchases, G11 non-capital purchases |
| GST instalment (option 3) | G21 ATO instalment amount, G22 estimated net GST for the year, G23 varied amount, G24 reason code for variation |
| PAYG tax withheld | W1, W2, W4, W3, W5 |
| PAYG income tax instalment | T1, T2, T3, T11 (option 2), T7, T8, T9 (option 1), T4 reason code |
| FBT instalment | F1, F2, F3, F4 |
| Summary, owed to the ATO | 1C WET, 1E LCT, 4, 5A, 6A, 7 deferred company/fund instalment, 7A deferred GST, 7C fuel tax credit over claim, 8A |
| Summary, owed to you | 1D WET refundable, 1F LCT refundable, 5B, 6B, 7D fuel tax credit, 8B |
| Summary | 9 |

The calculation-worksheet labels (G4-G9, G12-G20) are not reported on the BAS and are not listed.

**Provenance, read this before relying on it:** the ATO pages cited in the test (Instructions for
completing your BAS, Step 5: Summary, the deferred GST scheme page for 7A) refused Team 1's
automated fetch (HTTP 403) on 2026-12-07. The list was compiled from the ATO page titles and
search excerpts that were readable and from Team 1's knowledge of the form; it was **not** read
off the official instructions. A practising CPA must confirm it (and the reporting-option
question) before it is treated as the spec; until then the test pins this list so that no label
can silently disappear.

## ISS-0039 variant: lines on accounts missing from the chart

The test copies `sim/xero.json` and adds two September transactions whose AccountCode is not in
`Accounts`: a SPEND of 110.00 Inclusive (10.00 GST, INPUT) on account 469 and a RECEIVE of 330.00
Inclusive (30.00 GST, OUTPUT) on account 205. Their GST coding cannot be checked against an
account default, so each label they are counted in (1B; G1 and 1A) carries `gst_coding_unchecked`
with the line in its lineage. **CPA ruling needed:** whether such a line stays counted with the
flag (as `gst_coding_mismatch` lines are) or makes its labels unknown; the test pins only the flag.

## Expected export (`expected/bas_export.json`)

As for in-gstr3b-2026-09: placeholders for `return_id`/`version`, labels, notice and
`not_prepared` left out; 1B keeps its flag code.

## A file Lodgr cannot read (added 2026-12-31)

Decided by the user on 2026-12-31: "For any other file Lodgr can't read, show a red flag on the return that the approver must
acknowledge." The rules and the case are in `tests/scenarios/test_documents_not_read.py`. Example 5: a letter is uploaded for
the client of this data set. The BAS keeps every amount of `expected/bas_draft.json`; G1, its first figure, carries the red flag
`document_not_read`, which names the file, beside the flag on 1B that is there anyway. An approver acknowledges G1 and 1B.
A BAS takes no figure from an uploaded file, so the flag never means that one of its three figures lacks something that
was uploaded. It says that the client sent a file nobody has looked at.

## Labels without a figure (added 2027-01-01)

Decided by the user on 2027-01-01 for tables that are filled in by hand; Team 1 ruled that it holds for the labels of a BAS too. The
rules and the case are in `tests/scenarios/test_drafted_without_figure.py`. Example 6: the client's Xero organisation is not on record, so G1, 1A
and 1B have no figure. G1, the first of them, carries the red flag `drafted_without_figure`, which says so. The amounts of
`expected/bas_draft.json` are entered by hand (21,450.00, 1,800.00, 532.00): the flag is still there, beside `untraced`, although the amounts
are right, because Lodgr never saw where they come from. With the organisation on record and the amounts cleared the BAS is
drafted again, and it is `expected/bas_draft.json`, with the flag on 1B that is there anyway.

Example 7: the first purchase (1,320.00, GST 120.00) is a refund of 13,200.00 with GST 1,200.00 instead. 1B would be 532.05 - 120.00 -
1,200.00 = -787.95, and no rule says how to report a total below zero, so 1B has no figure, as before, and now the flag. G1 and 1A
have theirs and no flag.

## Judgements a CPA must confirm

1. The bank fee (#4) coded INPUT on an input-taxed account: whether 2.00 is claimable is the
   CPA's call (the flag says so; Lodgr counts it as coded).
2. #11 is coded GST-free by the client; whether that sale is in fact GST-free is the CPA's call.
   Lodgr takes the coding as given (the data only needs one GST-free sale in G1).
3. Rounding: each label is rounded down to whole dollars after summing, per the ATO instruction.
