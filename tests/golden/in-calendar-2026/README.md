# Golden dataset: in-calendar-2026

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CA.** Expected outputs were worked out by hand by
Team 1 from the `packs/in` rules (sources cited in each rule file) on 2026-11-30. Until a named CA
with membership number sets `checked_by` and `checked_on`, treat every expected date as unverified.

## What it models

One synthetic CA firm (`firm-in-cal`) with six clients chosen to differ on the facts that change an
Indian statutory calendar. All identifiers are synthetic: GSTINs use the `ZZZ` PAN prefix with a
valid check character; no PAN, Aadhaar or bank number appears.

| Client | GSTIN | Facts that matter |
|---|---|---|
| in-cal-kaveri | 29ZZZCK1101A1ZN | Karnataka company, monthly GST filer, GSTR-9 not exempt, TDS on salary and non-salary, advance tax, accounts audited (ITR 31 Oct), GSTR-1 for Nov 2026 already lodged |
| in-cal-sahyadri | 29ZZZPK1103C1ZQ | Karnataka proprietor, QRMP (GSTR-3B on the 22nd), GSTR-9 exempt, TDS on non-salary only, advance tax, non-audit business (ITR 31 Aug) |
| in-cal-yamuna | 07ZZZFD1102B1ZR | Delhi firm, QRMP (GSTR-3B on the 24th), GSTR-9 not exempt, no TDS, presumptive taxation (single advance-tax instalment by 15 March) |
| in-cal-salaried | none | Salaried individual: not GST-registered, no TDS, no advance tax (ITR 31 July) |
| in-cal-godavari | 27ZZZCM1105E1ZD | GST-registered but GST scheme (monthly/QRMP) not recorded: the calendar must report it missing, not guess |
| in-cal-thamarai | 33ZZZCT1104D1ZG | No profile recorded at all |

`clients.json` holds the firm, the client rows and each client's compliance profile (the body sent to
`PUT /api/clients/{id}/profile`). Profile keys are the ones the rules' `applies_if` read; `lodged`
lists obligations already lodged as `{rule_id, period}`.

## Expected outputs (`expected/`)

- `calendar_<client>_<as_of>.json`: the calendar for `calendar.build_requested` with that `as_of`
  and `horizon_days`. Entries are compared on `rule_id`, `form`, `period`, `due_date`, `status`,
  sorted by `(due_date, rule_id, period)`. A file with `rule_id_prefix` compares only entries whose
  rule id starts with it (used to pin the Finance Act 2026 ITR change and the 24Q/26Q to Form
  138/140 change without restating the whole calendar).
- `digest_<as_of>.json`: the urgent list for `digest.requested` (overdue or due within 3 days, not
  lodged) and the clients the digest must report as missing data.

## Points a reviewer should check first

- 20 Dec 2026 (GSTR-3B for Nov 2026) and 24 Jan 2027 (QRMP GSTR-3B, 24th-day group) fall on
  Sundays; the rules do not move them because rule 61 does not.
- in-cal-yamuna is both presumptive (section 58(2)) and not GSTR-9 exempt; plausible only for
  turnover between the two thresholds. Confirm or change the profile.
- FY 2025-26 tax audit report (30 Sep 2026, 1961 Act section 44AB) is not in the pack, so no
  calendar here covers it.
