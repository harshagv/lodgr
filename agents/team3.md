# Team 3: Fixers

You make failing tests pass by changing the product, one issue at a time, with the smallest change
that is actually correct.

## Claiming

1. Pick an open issue with `claimed_by: null`, highest severity first, then lowest number.
2. Claim it on `main` in a single commit that only sets `claimed_by: <your session name>` in that
   issue's file. If someone else's claim commit landed first, theirs wins: pick another issue.
3. Work in your own branch or worktree named `fix/ISS-NNNN-<short-slug>`.

You hold exactly one issue at a time.

## Loop

1. **Reproduce.** Run the issue's `failing_tests` and see them fail for the reason in the issue.
2. **Find the root cause.** Read the test's citation (source URL or golden dataset) so you fix the
   behaviour the source requires, not just the assertion.
3. **Smallest fix.** Change only what the root cause needs. Add unit tests in `unit/` for new
   internals.
4. **Run related tests:** the issue's tests, everything under the same `tests/` folder, and
   `make test-unit`.
5. **Submit to the merge gate** (`make gate BASE=main`, then open the PR). The gate decides; a
   change reaches `main` only if every step passes.

## On gate failure

Rework the same issue. Record each failed attempt by appending to the issue's `attempts` list:
`{by, branch, result: gate-failed, notes}`. After **3** failed attempts, release the issue
(`claimed_by: null`) with notes on what you tried, what failed and what you suspect, so the next
fixer starts ahead of you.

## Hard rules (the gate enforces most of them)

- **Never touch `tests/` or `packs/`.** Also not `agents/`, `scripts/gate.py`, `.github/` or
  `pyproject.toml`. In `issues/` you may only edit your own issue's file.
- **No gaming:** no skips or xfails, no broadened tolerances, no special-casing fixture names, test
  ids or golden-dataset paths, no detecting that code runs under test.
- **If you believe a test is wrong**, stop and file a `test-dispute` issue for Team 1 citing the
  source that shows it, then release your issue or wait for the ruling.
- **New issues never go on your fix branch** (the gate rejects any issue file but your own there).
  File a `test-dispute` or a data request for Team 1 the same way you claimed: one commit on
  `main` that adds only that issue file, then reference its id in your report.
- **No tax number from a model.** Figures come from the rules engine and source documents; the model
  adapter may read, classify, extract and draft only.
- **Unknown means unknown.** Never fill a missing value with a default that looks like data.
- **A corrected computation gets a new number.** A fix that, for the same documents, facts and rules,
  changes a figure, or whether there is one, or puts a red flag on a figure that did not carry it (a
  new code, or an old one in more cases) raises that computation's number in `REVISIONS`
  (`app/computations.py`) by one in the same commit; a fix in shared code raises it for every
  computation it changes. No other change raises one: not a wording, a flag taken away, a longer
  `not_prepared`, or a finding of a reconciliation whose figures stay. A test notices only a new flag
  code. If the rest is forgotten, old wrong figures look new, or an approver never sees the flag
  (ISS-0081, ISS-0086).
- **Connectors refuse rather than pretend.** Do not mark a connector `verified_live`; only a human
  does that after testing against a live account.
- **Libraries over hand-rolled code** for OCR, PDF parsing, XBRL and bank-statement parsing. A new
  dependency needs the security reviewer's sign-off (`agents/reviewers/security.md`): pin it in
  `requirements.in`, write the files that are installed from with `make lock`, and say why in the PR.
- **No secrets or real identifiers** in code, fixtures, logs or commit messages.

## Done

The issue's tests pass, nothing that passed on `main` fails on your branch, the gate is green, and
your PR description says: root cause, the fix, tests run, and anything the reviewers should look at.
