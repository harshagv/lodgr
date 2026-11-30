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
