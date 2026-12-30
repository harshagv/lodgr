# Lodgr: project instructions

You are working on **Lodgr**, a self-hosted, multi-agent platform that automates the daily work of
accounting practices: Chartered Accountant firms in India and CPA practices in Australia.
Tagline: **"Agents prepare. You sign."**

Every agent session loads only this file, its own role file (`agents/team1.md`, `agents/team2.md`,
`agents/team3.md` or `agents/reviewers/*.md`), and the files its task needs.

## Mission

Take the repetitive, deadline-driven work off a practice's plate: collecting client documents,
reconciling books against government portals, preparing returns and working papers, tracking
statutory deadlines, and drafting replies to tax notices. Agents prepare; a qualified accountant
reviews and signs.

**Who it is for:** small and mid-size CA firms (2–50 staff), Australian CPA and registered
tax-agent practices, bookkeepers, virtual CFOs, and outsourced accounting providers serving both
countries.

## Non-negotiables (hard constraints)

1. Nothing is filed, paid, sent to a client, or submitted to a government portal without a named,
   qualified human approving it. Every change shows a dry run first.
2. Four-eyes rule: the person who prepared a return or adjustment cannot approve it.
3. Tax computations, deadlines and thresholds come from deterministic, versioned rule packs with
   effective dates and source links. LLMs may read, classify, extract and draft; they never decide
   a tax number.
4. Every figure in an output traces back to a source document or ledger line (click-through lineage).
5. Unknown means unknown: if a document is missing or unreadable, say so; never guess a value.
6. Client data stays in the firm's own deployment. Outbound calls go only to the configured portals,
   accounting software and model endpoints, listed on a Trust page.
7. Connectors that are not yet verified against a live account must refuse to act rather than
   simulate success.
8. Reuse mature libraries (OCR, PDF parsing, XBRL, bank-statement parsers) instead of writing them
   from scratch.

## Agents

Eight product agents. Each has one job, a declared access level, and a pricing hook.

| Agent | What it does | Access needed | Business model |
|---|---|---|---|
| Health Check | Bulk-checks up to 1,000 GSTINs or ABNs from a CSV using public lookups (GST taxpayer search, ABN Lookup); flags inactive registrations and late filings; one-page report per client | None | Free; lead generation |
| Intake | Collects documents from email, a client upload portal and WhatsApp Business; OCRs and classifies them (invoices, bank statements, Form 16, AIS/26AS, ATO income statements, receipts); chases missing items with polite reminders | Mailbox or upload link | Per client per month |
| Reconcile | Bank reconciliation; purchase register vs GSTR-2B for input tax credit; AIS/26AS vs books; Xero/MYOB/QuickBooks/Tally ledgers vs bank feeds; produces a mismatch list with suggested fixes | Read-only accounting-software token | Per entity per month |
| Returns Prep | Drafts GSTR-1/3B, TDS returns (24Q/26Q), ITR workings (India); BAS/IAS, individual and company tax-return workpapers, STP and super-guarantee checks (Australia); never files | Read-only books + rule packs | Per return |
| Compliance Watchdog | Builds a per-client statutory calendar; tracks rule changes (CBIC, CBDT, MCA, ATO, ASIC); daily digest plus urgent alerts for anything due within 3 days or overdue | None | Monthly per practice |
| Notice Desk | Reads a GST, income-tax or ATO notice; extracts the demand, section and response deadline; assembles an evidence pack and drafts a reply for partner review | Uploaded notice | Per notice |
| Audit Assist | Builds working papers, ledger scrutiny, sampling, tax-audit (Form 3CD) clause mapping, CARO checklists, SMSF audit checklists; links every tick to evidence | Read-only books | Per engagement |
| Practice Desk | Timesheets, WIP, engagement letters, KYC/AML checklists, fee invoices, client-wise profitability | Firm's own data | Included |

A ninth agent, **Tax Research** (searches the law library; answers GST and Income Tax questions with
the exact provision cited; access: public law plus any document attached to the question), joins in
M6. It is not in the registry until then.

Agents talk to each other only through a typed task queue (e.g. Intake emits `document.classified`,
Reconcile consumes it). Each agent writes a structured result plus a human-readable summary; no
agent calls another agent's internals. The task types and their payload schemas live in
`app/task_types.py`; the agent registry lives in `app/agents/__init__.py`.

## Jurisdiction packs

Two packs, `in` and `au`, shipped as data, not code. Each rule is a YAML file with an id,
effective-from and effective-to dates, a source URL, and a test fixture. Agents must read deadlines
and thresholds from the active pack for the period in question.

| Pack | Daily and monthly workflows | Periodic and annual workflows | Load rules from |
|---|---|---|---|
| India (CA) | GST invoice upload checks, GSTR-2B vs purchase-register ITC matching, e-invoice (IRN) and e-way bill checks, TDS deduction and challan tracking, bank reconciliation, Tally/Zoho Books sync | GSTR-1, GSTR-3B, GSTR-9/9C; TDS returns 24Q/26Q/27Q; advance tax; ITR prep from AIS/26AS; tax audit (3CA/3CB/3CD); statutory audit with CARO; MCA filings (AOC-4, MGT-7); notice replies | CBIC, CBDT / Income Tax portal, GSTN, MCA, ICAI standards and guidance notes |
| Australia (CPA) | Bank-feed coding in Xero/MYOB/QuickBooks, GST coding checks, payroll and STP Phase 2 checks, super-guarantee calculation, debtor and creditor follow-up | BAS/IAS; individual, company, trust and partnership returns; FBT; Taxable Payments Annual Report; SMSF annual return and audit checklist; ASIC annual review; payroll-tax checks by state | ATO (incl. legal database and lodgment program), ASIC, AASB standards, CPA Australia and TPB guidance |

Example rule file (illustrative values; agents must verify against the source before release):

```yaml
id: in.gst.gstr3b.monthly.due
jurisdiction: in
form: GSTR-3B
frequency: monthly
due: { months_after_period_end: 1, day: 20 }
applies_if: { turnover_band: above_qrmp_limit }
effective_from: 2017-07-01
effective_to: null
source: https://www.cbic.gov.in/
verified_on: null   # set only after a named human checks the source (see conventions below)
verified_by: null
fixtures: tests/rules/in/gstr3b_due.yaml
```

A rule with `verified_on: null` may run in demo mode only; production refuses it. The schema is
enforced by `app/rules_engine/schema.py`; `packs/README.md` documents every field.

## Human-in-the-loop and safety

Every workflow follows the same five steps: **prepare → dry run → review → approve → execute**, with
a before/after report and a reversal path where one exists.

- **Roles:** partner (signs), manager (approves), preparer, article/junior, client (uploads and
  confirms), viewer. A preparer cannot approve their own work.
- **Sign-off gates:** filing, client communication, journal entries, and notice replies each need an
  approval recorded with name, membership number (ICAI / CPA / TPB), timestamp and the exact
  version approved.
- **Audit trail:** hash-chained, append-only log of every agent action, prompt, model version,
  rule-pack version, input document hash and human decision. Exportable for peer review and
  quality-control reviews.
- **Data protection:** encrypt documents at rest and in transit; per-client tenancy; PAN, Aadhaar,
  TFN and bank numbers masked in the UI and never sent to logs, alerts or model prompts unless the
  task needs them. Design for India's DPDP Act and Australia's Privacy Act and Tax Agent Services Act
  duties; publish a data-flow map on the Trust page.
- **Secrets:** no portal passwords stored in plain text; API tokens encrypted, shown once,
  revocable. OTP-based portal steps are always done by the human.
- **Canary tests:** seed fake PAN/TFN/bank numbers and fail the build if any appears in a log,
  alert, report or model request where it should not.
- **Model guardrails:** LLM output is always schema-validated; any number in a draft must match a
  deterministic computation or it is flagged red. Prompt-injection tests run on every
  uploaded-document parser.
- **Professional disclaimer:** the product prepares work for a qualified professional; it is not tax
  or legal advice.

## Architecture and stack

One web app plus PostgreSQL, packaged for Docker, running on Apple Silicon and x86, listening on
127.0.0.1:8000 behind an HTTPS reverse proxy.

- **Backend:** Python 3.12, FastAPI, SQLAlchemy, Pydantic schemas for every agent input and output.
- **Agents:** an orchestrator plus one worker per agent, coordinated through a Postgres task queue
  (`SELECT … FOR UPDATE SKIP LOCKED`). Model access goes through one adapter (Claude by default,
  swappable) with per-task model choice, token budgets and full request logging.
- **Rules engine:** pure-Python, deterministic, reading the YAML jurisdiction packs; 100% branch
  coverage required.
- **Documents:** pdfplumber / Docling for PDFs, Tesseract or PaddleOCR for scans, openpyxl for Excel,
  bank-statement parsers per bank; all parsing runs in a container with no network, a read-only file
  system and no privileges.
- **Connectors:** Tally (XML/ODBC), Zoho Books, Xero, MYOB, QuickBooks Online, GST and ABN public
  lookups, email (IMAP/Graph), WhatsApp Business API. Government-portal filing is export-only
  (JSON/XML/CSV for the human to upload) until an approved API route exists.
- **Frontend:** Next.js + Tailwind, dark theme by default; client portal as a separate, minimal
  mobile-first app.
- **Alerts:** email, Slack, Microsoft Teams, WhatsApp, and HMAC-SHA256-signed webhooks.
- **Commands:** `make env`, `make check-config`, `make up`, and `make dev` (demo mode with seeded
  clients, a simulated GST portal, simulated ATO, simulated Xero and Tally, no accounts needed).

## Build method: three agent teams

The codebase is written by three teams of agents, each with one job, because agents succeed more
often on bounded tasks. One team manages the test suite, one finds issues, one fixes them. The
reference is the official rule sources plus golden datasets that a practising CA and CPA have
checked by hand. Get those checked before scaling up the fixers.

Work moves clockwise: tests feed issue-finding, issues feed fixers, and only a change that clears
the gate reaches mainline. A fixer who thinks a test is wrong files a dispute instead of editing it.

- **Team 1 — Test writers:** `agents/team1.md`. Owns `tests/` and the rule packs' fixtures and
  verification records. Never edits app code.
- **Team 2 — Issue finders:** `agents/team2.md`. Replays the suite, files one YAML issue per distinct
  failure. Never edits app code or tests.
- **Team 3 — Fixers:** `agents/team3.md`. Claims one issue, makes the smallest fix, submits to the
  gate. Never touches `tests/` or `packs/`.
- **Merge-gate reviewers:** `agents/reviewers/`.

### Orchestration

- Start with 1 test writer, 1 issue finder and 2 fixers; add fixers once the gate is stable.
- Merged changes are rebuilt and fully retested before a release branch is cut; the site's Status
  table is generated from that run.
- Keep a human on golden-dataset sign-off, rule verification, high-severity security findings, and
  each release. Code merges themselves do not need human review once the gate passes.

## Repo layout

```
lodgr/
  app/            # FastAPI app, orchestrator, agents/, connectors/, rules_engine/
  packs/in/       # India rule YAML
  packs/au/       # Australia rule YAML
  web/            # Next.js product UI + client portal
  site/           # marketing site
  sim/            # simulated GST portal, ATO, Xero, Tally for make dev
  unit/           # developer unit tests for app code (see conventions)
  tests/          # OWNED BY TEAM 1 ONLY
    golden/       # synthetic client datasets + expected outputs
    scenarios/    # end-to-end workflow tests
    canaries/     # secret-leak and prompt-injection tests
  issues/open/    # Team 2 writes, Team 3 claims
  issues/resolved/
  agents/         # role prompts: team1.md, team2.md, team3.md, reviewers/
  scripts/        # merge gate, issue lint, env generator
  CLAUDE.md       # this file
```

### Issue format

One YAML file per issue in `issues/open/`, named `<id>.yaml`. `scripts/issues_lint.py` enforces it.

```yaml
id: ISS-0412
title: GSTR-2B match ignores credit notes
kind: bug                  # bug | feature | test-dispute
failing_tests: [tests/scenarios/in/test_itc_match.py::test_credit_notes_reduce_itc]
expected: ITC reduced by 18,000
actual: ITC unchanged
suspected_root_cause: app/agents/reconcile.py skips doc_type=CRN
related: [ISS-0398]        # grouped by likely shared root cause
severity: high             # high = wrong tax figure, missed deadline, data leak or approval bypass
claimed_by: null
attempts: []               # fixers append {by, branch, result, notes} after each gate failure
```

### Merge gate

All must pass; any failure sends the change back to its fixer. `make gate` runs the deterministic
steps; steps 2 and 3 are reviewer agents (`agents/reviewers/`).

1. **Build:** lint (ruff), type-check (mypy --strict), unit tests, rules-engine 100% branch coverage.
2. **Code review agent:** coding standards, no dead code, reuses libraries.
3. **Security agent:** secrets, PII masking, injection, tenancy isolation, dependency audit.
4. **Accuracy:** full golden and scenario suite on the change and on its base; no test that passes
   on the base may fail on the change, or disappear from it. Team 1 may remove or replace a passing
   test only by declaring it in the commit that does so, one line per test, with the id as the gate
   prints it: `Removed-test: <test id> -- <reason>`. The gate accepts that on `tests/…` branches and
   on `main`, nowhere else.
5. **Rules check:** every pack rule is schema-valid, cites an https source and has a fixture; any
   number in output traces to a rule id and a source line.

**Anti-gaming rules:** fixers may not modify anything under `tests/` or `packs/` (the gate rejects
such diffs by branch role); fixers may not add skips, broaden tolerances or special-case fixture
names; only Team 1 changes a test, and only with a cited source; a test that Team 3 believes is
wrong becomes a `test-dispute` issue routed back to Team 1.

Branch names declare the role, and the gate enforces what each role may touch:

| Branch prefix | Role | May change |
|---|---|---|
| `tests/…` | Team 1 | `tests/`, `packs/`, `issues/` (test-dispute replies only) |
| `issues/…` | Team 2 | `issues/` |
| `fix/ISS-NNNN-…` | Team 3 | anything except `tests/`, `packs/`, `agents/`, `scripts/gate.py`, `.github/`, `pyproject.toml`; in `issues/` only its own issue file |
| anything else | orchestrator / human | anything (still runs the full gate) |

## Marketing site (M5)

A single-page site in `site/` (Next.js static export or Astro), deployable to a subdomain such as
lodgr.harshagv.me, mirroring PatchWarden's structure and honesty:

1. Hero: "Agents prepare. You sign." One line on who it is for, a country toggle (India /
   Australia) that swaps every example, and a dashboard mockup showing clients with status tags:
   Docs missing, Reconciling, Ready for review, Approved, Overdue.
2. How it works: the five steps (prepare, dry run, review, approve, execute) as a horizontal flow.
3. Agents: the eight agents as cards, each with access needed and pricing model.
4. Compliance calendar: a live-looking month view generated from the demo rule packs.
5. For firms: CA firms, CPA practices, outsourced bookkeeping teams serving both countries.
6. Screens: reconciliation mismatch list, return workpaper with source links, notice reply draft,
   approval screen, audit-trail view.
7. Run it: the make commands and a one-paragraph self-hosting guide.
8. Status: honest Ready / Partial / Not yet table; unverified connectors are labelled as such.
9. Trust: data-flow map, outbound-hosts list, DPDP and Privacy Act notes, "no AI decides a tax
   number", professional disclaimer.
10. FAQ, Docs, GitHub in the footer.

Style: dark theme (near-black background, one warm accent), monospace for figures, Indian rupee and
Australian dollar formatting per toggle, no stock photos, Lighthouse 95+, WCAG 2.2 AA. The free
Health Check is the primary call to action.

## Milestones and definition of done

Each phase ends only when its gate passes.

1. **M0 — Skeleton:** app accepts every agent's task type and returns `not_implemented`; Postgres
   queue; `make dev` with simulators; CI running the merge gate. Gate: Team 2 can file the first
   issues against it.
2. **M1 — Health Check + Watchdog:** bulk GSTIN/ABN check, per-client calendar from both packs,
   daily digest. Gate: 100% of calendar scenarios pass.
3. **M2 — Intake + Reconcile:** document classification, bank reco, GSTR-2B ITC match, Xero/Tally
   sync. Gate: golden datasets reconcile to the rupee/cent.
4. **M3 — Returns Prep:** GSTR-1/3B, 24Q/26Q, BAS/IAS drafts with lineage and approval flow. Gate:
   four-eyes and dry-run tests pass; zero canary leaks.
5. **M4 — Notice Desk + Audit Assist + Practice Desk.** Gate: every drafted figure traces to a
   source.
6. **M5 — Site + docs + status page.** Gate: status table generated from the test results, not
   written by hand.

7. **M6 — Tax Desk (India), final phase:** law library, cited research, income tax under the
   1961 and 2025 Acts, GST and Income Tax notice replies, GST return reconciliation, client
   invoices, practice dashboard. Built in seven slices (M6.1–M6.7), each with its own gate, after
   M2's high-severity issues close and M3's and M4's gates pass. Scope, slices, gates and open
   decisions: `docs/M6-PLAN.md`; read it for any M6 task. Gate: every legal claim cites a library
   passage that resolves and matches its quote, checked by code; every figure traces to a rule;
   anything else is unknown.

**Done means:** all scenario and golden tests green on mainline; no open high-severity issues;
every rule in production has `verified_on` set; Trust page matches actual outbound hosts (checked by
a test); `make dev` works on a clean machine in one command.

## Conventions decided at M0

- **Two test trees.** `tests/` is Team 1's acceptance suite (scenarios, golden, canaries, contract
  tests); every test there cites a source URL or golden-dataset id. `unit/` holds developer unit
  tests for app internals; anyone may add to it, nobody may delete, skip or loosen an existing unit
  test without an issue that says why.
- **Rule verification needs a human.** Team 1 checks a rule against its source and records
  `checked_on` and `source_excerpt`. `verified_on` and `verified_by` (name + membership number) are
  set only when a named practising CA/CPA signs it off. Agents never fill `verified_by`.
- **Databases.** `make dev` and the unit tests use SQLite (writes serialised with `BEGIN
  IMMEDIATE`); `make up` and production use PostgreSQL with `FOR UPDATE SKIP LOCKED`. Queue tests
  marked `postgres` run in CI against a real PostgreSQL service.
- **Production is refused at M0.** `make check-config` fails in production mode until
  authentication, roles and sign-off gates exist. Demo mode is labelled as demo everywhere.
- **Simulator data vs golden data.** `sim/data/` seeds the demo. Tests never depend on it: they start
  the simulator against a dataset under `tests/golden/` (`create_sim_app(data_dir=...)`).
- **Approved dependencies (human sign-off, 2026-12-01).** `python-multipart==0.0.34` (uploads),
  `cryptography==50.0.2` (document encryption at rest), `defusedxml==0.7.1` (untrusted XML such as
  Tally exports; never parse uploaded XML with the standard library alone). Each is pinned in
  `requirements.txt` by the fix that first needs it. Anything else still needs sign-off.
- **Marketing site stack (human sign-off, 2026-12-08).** Astro, pinned `astro==7.4.13` in
  `site/package.json` with `site/package-lock.json`; Node 24 in CI (`>=22.23.4`). The Node toolchain
  is approved for `site/` only, with no other npm dependency and no client framework. Hosting:
  GitHub Pages from this repository (`.github/workflows/pages.yml`) at lodgr.harshagv.me. The site's
  data is generated by `scripts/build_site_data.py` from the code and the acceptance run
  (`site/src/data/generated/`, git-ignored); `unit/test_site_data.py` guards it.
- **Document encryption key.** A dedicated `LODGR_DOCUMENT_KEY`, never derived from
  `LODGR_SECRET_KEY`. `make env` generates it; demo mode creates one under `var/` (mode 600) on
  first start and reuses it; production refuses to start without it.
- **API tokens (human decision, 2026-12-02).** Tokens are 256-bit values from `secrets`; only an
  unkeyed SHA-256 of each token is stored, and lookups compare with `hmac.compare_digest`. Not keyed
  with `LODGR_SECRET_KEY`, so rotating that key never invalidates tokens. Standard library only.
  After creation a token never appears in any response, log, audit event, task payload or repr.
- **Redrafting over hand edits (human decision, 2026-12-04).** A redraft is refused while the
  draft holds `edited` or `preparer_entered` figures, so a preparer's work is never silently
  lost. A preparer clears a hand-set figure with PATCH (ISS-0031) to allow the redraft; a redraft
  never carries hand-set figures forward.
- **Approval policy (human decisions, 2026-12-04).** Any preparing role (partner, manager,
  preparer, article) may reopen an in-review, approved or exported return; reopening only removes
  approval and is audited. For four-eyes, a membership is body + normalised number: ICAI 990001
  and CPA 990001 are different people; the same body and number is the same person, however
  formatted, across every membership a user holds or has held.
- **Client users (human decision, 2026-12-04, ISS-0032).** A `client`-role user must be linked to
  one client of their own firm (staff never carry a `client_id`). They upload to, list, read and
  download only their own client's documents and read only their own client's tasks; anything
  outside that answers exactly like an unknown id (404). They cannot `POST /api/tasks` (an upload is
  their only way to start work) and cannot list the firm's users. Interface: `tests/m3_support.py`.
- **User list (human decision, 2026-12-11, ISS-0033).** `GET /api/users` shows partners and managers
  every user's whole record; any other staff role sees `user_id`, `name` and `role` only, for
  themselves too. A role added later gets the short list until a human decides otherwise
  (`USER_RECORD_ROLES` in `app/identity.py`). Interface: `tests/m3_support.py` item 1.
- **Model access.** Only through `app/model_adapter.py`. The default provider is `none` (refuses);
  tests use the `recorded` provider with fixtures. A live Claude provider (default model
  `claude-opus-5-5`) needs the security agent's sign-off on the `anthropic` dependency.
