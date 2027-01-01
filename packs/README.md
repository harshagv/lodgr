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
any other value means equality.

A profile value is **known** for a key only when it is not null and its JSON type (boolean, string,
number, array, object; a boolean is not a number) is one that some `applies_if` in the client's
jurisdiction pack (any rule, any version) compares that key with; for a rule value that is a list,
the type of its items. Any other value is **unknown**, exactly like an absent one: absent, null, or
of another type (the string `"true"` for a key the pack compares with `true`/`false`), wherever it
was stored (before the `PUT /api/clients/{id}/profile` type check of ISS-0022, or before a pack
change altered the type a key is compared with). Keys no `applies_if` reads are not typed and
never reported.

Keys are checked together: if any key with a known value does not match, the rule does not apply;
otherwise, if any key is unknown, the result is **unknown** and those keys are reported (`missing:
["profile.<key>"]`, the same marker for absent, null and mistyped facts), never guessed and never
treated as "does not apply" (ISS-0043).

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
`missing: [keys]` = those facts are unknown (absent, null or mistyped; see `applies_if`).
`tests/rules/test_rule_fixtures.py` runs every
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

## Computation rules (M3)

A rule with **no `due` block** is a computation rule: it fixes how one return figure is computed
(a GSTR-3B table row, a BAS label, a rounding step), so the calendar never lists it. The schema is
the same; `form` names the return and `frequency` its usual period (it does not restrict which
periods the rule governs). The version that governs a figure is the one in effect on the period's
last day; a period no version covers makes the figure unknown (`missing: ["rule.<id>"]`), never
guessed. Every drafted figure cites `{id, effective_from}` of each rule it used, and the draft
records the pack version.

The mapping a computation rule applies (which register rows or Xero lines feed its figure) is the
rule's `computes:` block, validated by `app/rules_engine/schema.py`. It is allowed only on a
computation rule (no `due` block) of the jurisdiction its `kind` belongs to. Every value comes from
a closed list and no other keys are accepted, so a typo fails `make rules-check` instead of
computing a wrong figure. The block is the data: the engines read the block of the rule version
in effect on the period's last day, `app/returns/gstr3b.py` for each row (`gstr3b.from_computes`)
and `app/returns/bas.py` for each label (`bas.label_mapping`). `unit/test_rules_computes.py` pins
the blocks of the versions in effect on the golden periods to the mappings they convert to. A
version in effect without a block, or with a block of another kind than its row or label takes,
makes its figure unknown (`mapping.<id>:<date>` for GSTR-3B, `mapping.<id>@<date>` for BAS), never
computed with another version's mapping; for BAS that makes G1, 1A and 1B all unknown, because the
label rules classify the Xero lines together. `notes` keeps the prose and the source reasoning,
and golden datasets `in-gstr3b-2026-09` and `au-bas-2026q1` pin the figures.

Tables 3.1(a) and 3.1(b) count invoices only (`document_types: {Invoice: add}`) until ISS-0038.
Their `notes` already describe ISS-0038's target (invoices and debit notes add, credit notes
subtract), but until it lands a debit or credit note on those rows makes the row unknown
(`mapping.sales_register:<Document Type>/<Supply Type>`). ISS-0038's fix adds the schema's
`subtract` effect and changes both blocks. `au.gst.bas.whole_dollars` carries a `round` block
(ISS-0046): the BAS engine rounds every label down to the quantum of the block of the whole_dollars
version in effect, as `bas.rounding_quantum` converts it, and `unit/test_rules_computes.py` pins
the pack's block to whole dollars. A whole_dollars version in effect without a `round` block makes
every label unknown (`mapping.au.gst.bas.whole_dollars@<effective_from>`), never rounded with
another version's quantum.

| `kind` | Pack | Keys |
|---|---|---|
| `sales_register_rows` | `in` | `document_types`: map of sales-register Document Type (`Invoice`, `Debit Note`; `Credit Note` is refused until its effect exists, ISS-0038) to its effect (`add`); at least one. `supply_types`: list of Supply Type (`Taxable`, `Zero Rated`, `Nil Rated`, `Exempted`, `Non-GST`), at least one, no repeats. The row sums every column over sales-register lines dated in the period with one of `supply_types`; such a line of a Document Type not listed makes the row unknown. |
| `eligible_itc` | `in` | none. The row is the eligible ITC of the period's GSTR-2B ITC match, invoices less credit notes, per tax head. |
| `xero_label` | `au` | `counts`: list of `{type, tax_type}` (Xero `Type` `RECEIVE`/`SPEND`; `TaxType` `OUTPUT`, `INPUT`, `EXEMPTOUTPUT`, `INPUTTAXED`, `BASEXCLUDED`, `EXEMPTEXPENSES`), at least one, no repeats: the lines summed into the label. `leaves_out`: same shape, optional: lines the rule names and leaves out (not also in `counts`). A line no label rule in effect names, in `counts` or `leaves_out`, makes every label unknown. `value`: `tax_amount` (the line's TaxAmount) or `sale` (its value as a sale). `gst_added`: required for `sale`, refused for `tax_amount`: map of `LineAmountTypes` (`Inclusive`, `Exclusive`, `NoTax`) to `true`/`false`, whether TaxAmount is added to LineAmount to make the GST-inclusive value; any other LineAmountTypes is unmapped. |
| `round` | `au` | `quantum`: a power of ten from `0.01` up (`0.01`, `0.1`, `1`, `10`, ...), the multiple each BAS label's exact sum is rounded to; `1` is whole dollars. `direction`: `down`, the only value: towards zero, applied to a sum that is not negative; a negative sum has no rounding rule and makes its label unknown (`rule.au.gst.bas.whole_dollars:negative`). Both keys required. The label's `exact_amount` keeps the cents. Converted by `bas.rounding_quantum`. |

```yaml
# packs/in/gst/gstr3b_tables/table_3_1_c.yaml
computes:
  kind: sales_register_rows
  document_types: {Invoice: add}
  supply_types: [Nil Rated, Exempted]
```
```yaml
# packs/in/gst/gstr3b_tables/table_4_a_5.yaml
computes:
  kind: eligible_itc
```
```yaml
# packs/au/gst/bas_labels/label_g1.yaml
computes:
  kind: xero_label
  counts:
    - {type: RECEIVE, tax_type: OUTPUT}
    - {type: RECEIVE, tax_type: EXEMPTOUTPUT}
    - {type: RECEIVE, tax_type: INPUTTAXED}
  leaves_out:
    - {type: RECEIVE, tax_type: BASEXCLUDED}
  value: sale
  gst_added: {Inclusive: false, Exclusive: true, NoTax: false}
```
```yaml
# packs/au/gst/bas_labels/whole_dollars.yaml
computes:
  kind: round
  quantum: 1
  direction: down
```

The Xero value sets are deliberately narrow (the six TaxTypes the bas_labels rules name); any
other Xero type needs a schema change backed by a source (ISS-0040).

Computation fixtures carry `kind: computation` and cases with `expect: { in_effect: true |
false, version_effective_from?, form? }`; `tests/rules/test_computation_rules.py` runs them through
`RulePack.active`, and checks that every GSTR-3B table rule, BAS label rule and the BAS rounding
rule the drafts use carries a `computes:` block of the right kind. The first pass added (all `verified_on: null`): `in.gst.gstr3b.table_3_1_a`,
`table_3_1_b`, `table_3_1_c`, `table_3_1_e`, `table_4_a_5` (effective 2026-04-01 to 2027-03-31) and
`au.gst.bas.label_g1`, `label_1a`, `label_1b`, `whole_dollars` (effective 2026-07-01). Earlier
periods were not checked, so they are not encoded.

## GSTR-1 tables (2027-01-01)

`packs/in/gst/gstr1_tables/` has a computation rule for each table that a GSTR-1 draft fills (4A, 5, 6A, 6B, 7, 8, 9B) and one for the
rates, all `verified_on: null` and effective 2026-04-01 to 2027-03-31; earlier periods were not checked. A GSTR-1 has rows and not a fixed list of
figures, so none of them has a `computes:` block: which line goes into which table is in `notes`, with its source, and in the docstring of
`tests/scenarios/in/test_gstr1_draft_in.py`. The numbers among these rules are data, in `threshold`, and the code has none of them:

| Rule | Key | Meaning |
|---|---|---|
| `in.gst.gstr1.table_5` | `invoice_value_above` | an invoice to a consumer in another State is in Table 5 if its value is above this, else in Table 7 |
| `in.gst.gstr1.rates` | `rates_percent` | the rates that a line can have: IGST, or CGST and SGST together |
| | `off_by_at_most` | how far the tax of a line may be from that of its rate, if it fits none to the paisa |
| | `others_off_by_at_least_times` | and how many times as far it must then be from every other rate |

Amounts and rates are in quotation marks, so that YAML makes no binary fractions of them. Both rules are read for the period's last day,
as every rule is.

## GSTR-1 and GSTR-3B from April 2027

The table rules of both forms (`gstr1_tables/`, `gstr3b_tables/`) end on 2027-03-31: new forms are planned from the return period of April
2027. The GST Council recommended them on 8 October 2026. [CBIC's draft](https://static.mygov.in/static/resources/s3fs-public/2026-10/mygov_1793130975_58d46cae.pdf)
was open for comments until 30 November 2026, and no notification was found on 2027-01-02. Until the forms are notified and encoded as new versions
(`effective_from: 2027-04-01`), a draft for a later period has no figures and says so
(`tests/scenarios/in/test_forms_from_april_2027_in.py`; the user's decision of 2027-01-02). The due dates go on: these returns have to be
filed all the same.
