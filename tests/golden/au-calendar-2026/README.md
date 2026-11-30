# Golden dataset: au-calendar-2026

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CPA / registered tax agent.** Expected outputs were
worked out by hand by Team 1 from the `packs/au` rules (sources cited in each rule file) on
2026-11-30. Until a named CPA with membership number sets `checked_by` and `checked_on`, treat every
expected date as unverified.

## What it models

One synthetic CPA practice (`firm-au-cal`) with six clients. ABNs are synthetic (`9000000xx` tail,
valid checksum). No TFN or bank number appears.

| Client | ABN | Facts that matter |
|---|---|---|
| au-cal-banksia | 36900000011 | NSW company, quarterly BAS lodged by a registered agent (2026-27 program dates replace the standard ones), employer (quarterly super up to June 2026, Payday Super after), FBT registered via agent |
| au-cal-wattle | 17900000012 | VIC trust, quarterly BAS self-lodged, not an employer, must lodge TPAR |
| au-cal-jarrah | 87900000013 | WA company, monthly BAS via agent, employer |
| au-cal-ironbark | none | NSW individual who lodges their own return |
| au-cal-mallee | 68900000014 | SA company not registered for GST, monthly PAYG instalments (IAS) |
| au-cal-waratah | 49900000015 | GST-registered but BAS cycle not recorded: must be reported missing, not guessed |

## Expected outputs (`expected/`)

Same format as `in-calendar-2026` (see that README).

## Points a reviewer should check first

- Monthly BAS for Oct 2026: 21 Nov 2026 is a Saturday; the calendar shows Monday 23 Nov (ATO: next
  business day). Individual return: 31 Oct 2026 is a Saturday; shown as Monday 2 Nov.
- Public holidays are not applied by the pack yet; no expected date here lands on one.
- au-cal-banksia as of 26 Oct 2026 has **no** super entry: quarterly super ended with the April-June
  2026 quarter (due 28 July 2026) and Payday Super dates depend on paydays, which the calendar does
  not list yet.
- au-cal-mallee's IAS uses a 20-day horizon so that no expected date falls on a weekend (the IAS
  source does not state a weekend rule).
