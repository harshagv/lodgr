# Golden dataset: health-check-2026

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CA (GSTIN half) and CPA (ABN half).**

## What it models

Bulk Health Check over a mixed list of GSTINs and of ABNs, served by the simulator started on
`sim/` (`create_sim_app(data_dir=tests/golden/health-check-2026/sim)`). All identifiers are
synthetic (`ZZZ` PAN prefix / `9000000xx` ABN tail).

| Identifier | Simulator record | Expected |
|---|---|---|
| 29ZZZCH2101A1ZO | Active, GSTR-1 and GSTR-3B for Sep 2026 filed on time | active, no late filings |
| 07ZZZFH2102B1ZL | Active, GSTR-1 Sep 2026 filed on its due date (11 Oct), GSTR-3B Sep 2026 filed 27 Oct | active, GSTR-3B 7 days late |
| 29ZZZPH2103C1ZR | Cancelled | inactive |
| 27ZZZCH2104D1ZJ | Suspended, GSTR-1 Aug 2026 filed 15 Sep | inactive, GSTR-1 4 days late |
| 33ZZZCH2105E1ZN | valid check character, no record | unknown (never assumed active) |
| 27ZZZCH2104D1ZX | wrong check character | invalid |
| NOT-A-GSTIN | malformed | invalid |
| 19900000021 | Active | active |
| 89 900 000 022 | Active (written with spaces) | active |
| 70900000023 | Cancelled | inactive |
| 51900000024 | valid checksum, no record | unknown |
| 51900000025 | bad checksum | invalid |
| 12 345 | malformed | invalid |

Late filings for a GSTIN are judged against the monthly-filer rules (`in.gst.gstr1.monthly.due`,
`in.gst.gstr3b.monthly.due`) because every filing period in the data is a single month. ABN Lookup
publishes no lodgment history, so late filing for an ABN is unknown (`null`), not "none".

`expected/in.json` and `expected/au.json` list one result per identifier in input order.

## ISS-0021 (added 2026-12-07, awaiting CA sign-off)

`sim/gst_taxpayers.json` gains **24ZZZCH2106F1ZJ** ("Golden Missing Returns Pvt Ltd", Active,
registered 1 Jul 2026, `filing_frequency: "monthly"`): GSTR-1 for Jul (filed 10 Aug), Aug (11 Sep,
on the due date) and Sep (9 Oct); GSTR-3B for Jul (19 Aug) and Aug (18 Sep); **no GSTR-3B for
September**. With `as_of` 2026-10-25: September GSTR-3B (due 20 Oct, rule 61) is **unfiled, 5
days overdue**; October's GSTR-1 (11 Nov) and GSTR-3B (20 Nov) are not yet due; no late filings.
`filing_frequency` is a simulator field Team 1 added (whether the public taxpayer search shows a
filing frequency was not verified); a record without it gives `unfiled: null`. The 12-month
look-back window is Team 1's choice. The time-budget test serves these records from a
test-owned lookup that never answers for 33ZZZCH2105E1ZN.

## ISS-0044 (added 2026-12-08, awaiting CA sign-off)

checked_by: null (these three records and their expected `unfiled` values)

`sim/gst_taxpayers.json` gains three monthly filers (`filing_frequency: "monthly"`, registered
1 May 2026) whose registration is not active. Expected with `as_of` 2026-10-25:

| Identifier | Simulator record | Expected `unfiled` |
|---|---|---|
| 29ZZZCH2107G1Z6 | Cancelled, `cancellation_date` 2026-08-16; GSTR-1 and GSTR-3B for May and Jun filed on time, GSTR-1 for Aug filed 10 Sep; nothing for Jul, no GSTR-3B for Aug, nothing for Sep | GSTR-1 Jul (due 11 Aug, 75 days), GSTR-3B Jul (due 20 Aug, 66 days), GSTR-3B Aug (due 20 Sep, 35 days); **not** Sep (wholly after cancellation); no late filings |
| 27ZZZCH2108H1Z7 | Suspended (no date: the public search shows none); May and Jun filed on time | `null` (unknown) with `unfiled_detail` |
| 33ZZZCH2109J1Z8 | Cancelled, no `cancellation_date`; May filed | `null` (unknown) with `unfiled_detail` |

`cancellation_date` models the taxpayer search's "Effective Date of Cancellation" (listed among the
pre-login fields at https://tutorial.gst.gov.in/userguide/taxpayersdashboard/Search_Taxpayer.htm;
the same page lists no suspension date). It is the first day the registration no longer has
effect, so August 2026 (registered 1-15 August) is a month "or part thereof" for which returns
are owed (CGST rule 61), and September is not. The date was chosen mid-month so the golden data
does not depend on the first-of-month boundary.
