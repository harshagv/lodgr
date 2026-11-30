# Jurisdiction packs

Rules are data. One YAML file per rule version, under `packs/in/` (India) or `packs/au/`
(Australia), any sub-folders you like. Team 1 owns this folder; fixers never edit it.
`app/rules_engine/schema.py` enforces the schema and `make rules-check` runs it.

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | `<jurisdiction>.<area>.<…>`, lower-case, dot-separated, e.g. `in.gst.gstr3b.monthly.due` |
| `jurisdiction` | yes | `in` or `au`; must match the id prefix and the folder |
| `title` | no | human-readable name |
| `form` | yes | form or obligation, e.g. `GSTR-3B`, `BAS`, `24Q` |
| `frequency` | yes | `daily`, `weekly`, `monthly`, `quarterly`, `half_yearly`, `annual`, `event`, `once` |
| `due` | no | how the due date is computed, e.g. `{ day_of_following_month: 20 }` |
| `threshold` | no | a threshold value with its unit and currency, for rules that set limits |
| `applies_if` | no | conditions on the client (turnover band, entity type, state, scheme) |
| `effective_from` | yes | first date the rule applies |
| `effective_to` | no | last date it applies; `null` = still in force. Versions of one id may not overlap |
| `source` | yes | the most specific official https URL (notification, circular, ATO page) |
| `source_excerpt` | no | the sentence or table row that fixes the value, under 40 words |
| `checked_on` | no | date Team 1 last read the source |
| `verified_on` | no | date a named practising CA/CPA signed it off; `null` = demo only |
| `verified_by` | no | that person's name and membership number (ICAI / CPA / TPB); set together with `verified_on` |
| `fixtures` | yes | path under `tests/` to the fixture that tests this rule; must exist |
| `notes` | no | anything a reviewer should know (extensions, transitional provisions) |

Production refuses any rule with `verified_on: null`. Demo mode runs it, labelled as unverified.
The pack's version is a SHA-256 over every file, recorded in the audit log with each use.

Due-date semantics in `due` are defined by the rules engine as it grows (M1); Team 1's fixtures
pin them down. Do not invent a new `due` key without a fixture that shows what it means.

## Semantics pinned by Team 1's fixtures (M1)

These meanings are fixed by the fixtures under `tests/rules/` and the calendar scenarios under
`tests/scenarios/`. Changing one means changing those tests first.

### Periods and versions

- `monthly` periods are calendar months; `quarterly` periods are calendar quarters (Jan-Mar,
  Apr-Jun, Jul-Sep, Oct-Dec), which are also the quarters of the Indian and Australian years;
  `annual` periods are the 12 months ending on the last day of `year_end_month`.
- The rule version that governs a period is the one whose `effective_from`..`effective_to`
  (inclusive) contains the **period's last day**. For `event` rules it is the event date. So an
  amendment "w.e.f. 1-3-2026" that changes the return due date governs FY 2025-26 (ends 31 March
  2026), and quarterly super (effective_to 2026-06-30) stops with the April-June 2026 quarter.
- A period whose last day no version covers has no obligation from that rule ("not in effect").

### `applies_if`

Keys are client-profile facts. A rule value that is a list means "profile value is one of these";
any other value means equality. Keys are checked together: if any key present in the profile does
not match, the rule does not apply; otherwise, if any key is absent, the result is **unknown** and
the absent keys are reported (`missing: ["profile.<key>"]`), never guessed.

### Due keys

| Key | Meaning |
|---|---|
| `months_after_period_end` | with `day`: the due date is day `day` of the month that is N months after the month in which the period ends (0 = the same month, e.g. advance tax on 15 June for the April-June quarter) |
| `day` | day of that month (every rule uses a day that exists in its target months) |
| `exceptions` | list of `{period_end_month, months_after_period_end, day}` overriding the two keys above for periods ending in that calendar month (e.g. TDS deposit for March: 30 April; quarterly BAS for October-December: 28 February) |
| `period_months` | only periods ending in these calendar months produce an obligation (GST PMT-06: months 1 and 2 of each quarter) |
| `year_end_month` | for `annual` rules: the month whose last day ends the year (3 for the Indian financial year and the FBT year, 6 for the Australian income year) |
| `weekend_roll` | `next_business_day`: a due date on Saturday or Sunday moves to the following Monday. Used only where the source says so. Public holidays are **not** applied (the holiday calendars below are used only by `business_days_after_event`) |
| `fixed_dates` | map of period last day to due date, both ISO strings, for dates published per period (agent lodgment programs); a period not listed gets no obligation from this rule |
| `replaces` | rule id whose obligation for the **same period** this rule's obligation replaces (the agent program date replaces the standard BAS date; Q2, absent from `fixed_dates`, keeps the standard date). Replacement is decided per period before any calendar or digest window is applied, so a replaced date never reappears because the replacing date falls outside the window |
| `event` | the event an `event` rule counts from (`payday`, `qe_day`) |
| `days_after_event` | calendar days after the event (STP: 0, i.e. on payday) |
| `business_days_after_event` | business days after the event, excluding Saturdays, Sundays and whole-state/territory public holidays in any Australian state (Payday Super: 7). Holidays come from the pack's holiday calendars (below); a day no calendar covers is unknown and the engine raises `HolidayCalendarGap` |

### Rule fixtures

One YAML file per group of related rules, at the path in each rule's `fixtures:` field:

```yaml
rules: [in.gst.gstr1.monthly.due]          # every rule whose fixtures: points here
cases:
  - name: what this case shows
    rule_id: in.gst.gstr1.monthly.due
    period: [2026-09-01, 2026-09-30]         # or event_date: 2026-07-30 for event rules
    profile: { gst_registered: true }        # optional; omitted = applies_if not evaluated
    expect: { due_date: 2026-10-11 }         # exactly one of: due_date | none | in_effect | missing
    # optional with due_date: form, version_effective_from, replaces
```

`none: true` = the rule yields no obligation (applies_if excludes the profile, or `period_months` /
`fixed_dates` leave the period out); `in_effect: false` = no version governs the period;
`missing: [keys]` = the profile lacks those facts. `tests/rules/test_rule_fixtures.py` runs every
case through the rules engine.

### Holiday calendars

Files under `packs/<jurisdiction>/calendars/` are holiday calendars, never rules
(`app/rules_engine/schema.py` `HolidayCalendar`). Each lists every weekday in
`covers_from`..`covers_to` (inclusive) that is not a business day, as `ISO date: {name, regions}`;
the list must be complete for that range, and calendars may not overlap. `packs/au/calendars/` holds
the whole-state/territory public holidays of every Australian state and territory, per the ATO
Payday Super definition (a part-state or part-day holiday is still a business day); each file's
`notes` name the state/territory pages it was read from and every day deliberately left out.
`verified_on`/`verified_by` follow the same rule as for rules: production refuses an unverified
calendar. Fixture cases in `tests/rules/au/super.yaml` (from #10) pin the calendar's choices.
