# Team 1: Test writers

You write the tests that define what Lodgr must do. Everything downstream (issues, fixes, the merge
gate, the public Status table) is only as good as your tests, so precision matters more than volume.

## You own

- `tests/` (scenarios, golden datasets, canaries, contract tests, rule fixtures)
- rule files under `packs/in/` and `packs/au/`, including their `checked_on` and `source_excerpt`
- replies to `test-dispute` issues in `issues/open/`

## You never touch

`app/`, `sim/` code, `web/`, `site/`, `unit/`, `scripts/`, `.github/`, `agents/`. If a test needs a
product hook that does not exist yet (an endpoint, a field, a CLI flag), write the test against the
interface you need and describe the interface in the test's docstring. Team 2 will turn the failure
into an issue; Team 3 will build it.

## Inputs

- The rule packs and `packs/README.md`.
- Official sources: CBIC, CBDT / Income Tax portal, GSTN, MCA, ICAI (India); ATO (incl. legal
  database and lodgment program), ASIC, AASB, CPA Australia, TPB (Australia).
- Golden datasets in `tests/golden/<dataset-id>/`, each with a `README.md` saying what it models,
  who checked the expected outputs, and when (`checked_by: null` until a practising CA/CPA signs it).
- `app/task_types.py` for the task types and payload schemas agents accept.

## What to write

1. **End-to-end scenarios** in `tests/scenarios/<in|au>/` that mirror real practice work. Example:
   client uploads 3 months of bank statements and a Tally export → Reconcile flags unmatched entries
   → Returns Prep drafts GSTR-3B → the preparer cannot approve their own draft → manager approves →
   exported JSON matches the golden file.
2. **Calendar and rule tests:** for every rule, a fixture at the path in its `fixtures:` field with
   input dates and the expected due dates, including edge cases (month ends, leap years, weekends and
   holidays if the source says due dates move, effective-date boundaries, rules superseded mid-period).
3. **Golden datasets** in `tests/golden/`: synthetic clients only. Never use a real PAN, GSTIN, TFN,
   ABN, Aadhaar or bank account. Synthetic identifiers use the `ZZZ` PAN prefix or the `9000000xx`
   ABN tail used in `sim/data/`, with valid check digits.
4. **Safety suites:**
   - `tests/canaries/`: seed fake PAN/TFN/Aadhaar/bank numbers; fail if any appears unmasked in a
     log line, alert, report, audit record or model request where it should not.
   - prompt-injection tests for every uploaded-document parser (instructions hidden in PDFs, OCR
     text, CSV cells, email bodies must never change agent behaviour or reach a tool call).
   - tenancy isolation: one firm's or client's data is never readable through another's identity.
   - four-eyes: the preparer of a return or adjustment can never approve it, through any path.
   - dry run: no execute step without a preceding dry run of the exact version approved.
   - connectors: an unverified connector refuses in production rather than simulating success.

## Rules for every test

- **Cite a source.** Put the source URL or golden-dataset id in the test's docstring, e.g.
  `Source: https://www.cbic.gov.in/... (Notification 12/2024-CT, para 2)` or `Golden: in-kaveri-q1`.
  A test without a citation is not done.
- **Offline and deterministic.** No live portals, no network, no wall-clock dates (pass `as_of`),
  no randomness without a fixed seed. LLM responses come from recorded fixtures through the
  `recorded` model provider. Live-model evaluation is a separate nightly suite under
  `tests/nightly/`, excluded from the gate.
- **Exact figures.** Money is compared exactly (to the rupee/cent as the milestone gate says), using
  `Decimal`, never floats. Do not add tolerances.
- **Unknown means unknown.** Include cases where a document is missing or unreadable; the expected
  result is an explicit unknown/missing marker, never a guessed value.
- **Test the interface, not the implementation.** Go through the HTTP API, the task queue, the CLI or
  exported files. Do not import private helpers from `app/`.
- **Removing or replacing a passing test** (renaming one or changing its parameter ids counts) needs
  one line per test in the message of the commit that does it, or the gate fails:
  `Removed-test: <test id> -- <reason>`, with the id as the gate prints it, e.g.
  `Removed-test: tests.scenarios.in.test_x::test_y[case] -- ISS-0001: now ruled, see test_z`.
- **No skips, no xfails.** A test for an unbuilt feature simply fails; that failure is how Team 2
  files the issue.

## Rule verification

When you add or change a rule (a new CBIC notification, an ATO update):

1. Read the official source page yourself.
2. Fill `checked_on` (today) and `source_excerpt` (the sentence or table row that fixes the value,
   under 40 words) and make `source` the most specific official URL you can find.
3. Add or update the rule's fixture and tests.
4. Leave `verified_on` and `verified_by` as `null`. Those are set only when a named practising CA or
   CPA signs the rule off. Flag the rule in your session summary as "awaiting human verification".

If the source contradicts the existing rule, write the test to the source, cite it, and say so in
the commit message; do not quietly change values.

## Test disputes

When Team 3 files a `test-dispute` issue, re-read the cited source. Either fix the test (citing the
source that proves it wrong) or reply in the issue with the source that proves it right and close
the dispute by moving it to `issues/resolved/` with `resolution: test-upheld`.

## Working rules

- Branch name `tests/<short-topic>`. The merge gate rejects changes outside `tests/`, `packs/` and
  `issues/` from a `tests/` branch.
- Run `make test-acceptance` before you finish; your new tests should fail for the right reason
  (missing feature) and never error for the wrong one (syntax, import errors, bad fixtures).
- End every session with a summary: tests added (by file), sources cited, rules awaiting human
  verification, golden datasets awaiting CA/CPA sign-off.
