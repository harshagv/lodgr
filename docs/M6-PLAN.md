# M6 — Tax Desk (India): plan

The final milestone: AI-assisted GST and Income Tax compliance for Indian practices. Six
capabilities, built one slice at a time by the same three teams. `CLAUDE.md` holds the contract in
short; this file holds the detail each team works from.

**Reference.** The scope follows the public product pages of <https://bharatx.ai/>, read on
2026-12-22 (its product video was not watched: YouTube required a sign-in). It is a reference for
scope only: no text, design, data or claims are copied from it.

## What it delivers

| # | Capability | Agent | Slice |
|---|---|---|---|
| 1 | Research: GST and Income Tax answers, each claim backed by the exact provision | Tax Research (new) | M6.2 |
| 2 | Notice replies: draft replies to GST and Income Tax notices | Notice Desk (extends M4) | M6.4 |
| 3 | Dashboard: client GSTIN status, notice deadlines and reply due dates in one place | Watchdog + `web/` | M6.7 |
| 4 | Library: search Acts, rules, circulars, notifications and case law | Tax Research (new) | M6.1 |
| 5 | Reconcile GST returns; raise client invoices | Reconcile; Practice Desk (extends M4) | M6.5, M6.6 |
| 6 | Income tax under the Income-tax Act, 1961 and the Income-tax Act, 2025 | Returns Prep | M6.3 |

**Not in M6:** filing anything on a portal; e-invoice (IRN) generation; invoices raised on behalf of a
client's own business; WhatsApp chat; Australia; appeals before tribunals; predicting how a case
will be decided.

## Before M6 starts

M6 is last because it stands on earlier work. Notice Desk and Practice Desk are still
`not_implemented`, and M2 and M3 still have open high-severity issues (2026-12-22: ISS-0013, ISS-0016,
ISS-0020, ISS-0038, ISS-0039).

- M2's high-severity issues are closed, and M3's and M4's gates pass. M6.4 needs M4's notice intake and evidence pack; M6.6 needs M4's Practice
  Desk.
- The human decisions below are recorded in `CLAUDE.md`. A slice may start once the ones it names
  are settled.

| Decision | Needed by | Proposal |
|---|---|---|
| D1. Live model provider: the `anthropic` dependency and its security sign-off | live use of M6.2 and M6.4 (tests use `recorded`) | approve, pinned, off by default |
| D2. Library sources and how their text is obtained and stored | M6.1 | official sources only, imported by the firm; see "Library text" |
| D3. A practising CA to verify rules and golden expected outputs | release of every slice; production refuses unverified rules | name the person before M6.3 |
| D4. Live GSTIN status source; until one is verified the connector refuses in production | M6.7 in production | the user names the provider |
| D5. Toolchain and dependencies for `web/` (Next.js + Tailwind) | M6.7 | approve, pinned, as was done for `site/` |

## Rules that hold in every slice

1. **No citation, no claim.** Every legal statement carries a citation that resolves to a passage in
   the library, and the words it quotes appear in that passage exactly. The check is code, not the
   model. A claim that fails it is removed and reported; an answer left with none is **unknown**.
2. **The model never decides a number, a date or which Act applies.** Those come from rule packs.
   Figures in model text that match no computation are flagged red.
3. **The year decides the Act, not today's date.** The 1961 Act governs any tax year beginning before
   1 April 2026 (up to previous year 2025-26, assessment year 2026-27), including notices sent after
   that date about those years; the 2025 Act governs tax year 2026-27 onwards. Source: section
   536(2)(c) of the 2025 Act, read 2026-12-22. The section has exceptions that cross the boundary,
   among them interest on refunds and defaults after commencement (clause (g)) and losses brought
   forward (clauses (m) and (n)). Team 1 pins the boundary and each exception from the current text
   and CBDT's FAQs.
   For GST, sections 73 and 74 cover periods up to FY 2023-24 and section 74A covers FY 2024-25
   onwards.
4. **The law as it stood.** Library passages are versioned. A question about a period is answered from
   the text in force then, and the answer names the version.
5. **Nothing leaves without a person.** Replies and invoices follow prepare → dry run → review →
   approve → execute, with four-eyes. Execute means export; a person submits it.
6. **Client data stays put.** Research questions are masked before a model sees them. The library
   holds public law only and is never mixed with client documents.
7. **Uploaded notices and library text are data.** Instructions inside them never change behaviour.

## Slices

One at a time, in this order. Each ends at its gate, and the next starts only when the user says so.

### M6.1 Library
- **Build:** import, version and search the CGST, IGST and UTGST Acts and Rules, both Income-tax Acts
  and their Rules, CBIC and CBDT notifications and circulars, and court and tribunal decisions. Exact
  lookup ("section 16(2)(c) CGST") and keyword search, filtered by law, type, date and court; a
  1961 ↔ 2025 section map.
- **Each passage stores:** law, provision, text, effective dates, official URL, SHA-256, date fetched,
  and status (in force, amended, repealed, overruled, stayed, or unknown).
- **Gate:** every seeded provision is found by its citation; a superseded version is never returned
  as current; a passage whose hash does not match is refused; a provision not in the library is
  "not in the library", never a near match presented as the answer.

### M6.2 Research
- **Build:** `POST /api/research`. Retrieve passages, draft through `app/model_adapter.py`, check every
  citation in code, then return the answer, its passages, the Act and period it assumed, and what it
  could not establish. A firm may attach its own document to the question.
- **Gate:** on the golden question set every claim's citation resolves and its quote matches; invented
  sections, altered quotes and repealed provisions planted in recorded model output are all caught;
  questions the library cannot answer return unknown; zero canary leaks in model requests.

### M6.3 Income-tax calculator, both Acts
- **Build:** slabs, regimes, rebate, surcharge with marginal relief and cess, as computation rules in
  `packs/in/income_tax/`. Salary with HRA, house property, capital gains and other sources; TDS
  credit; advance-tax interest. Old and new regime side by side. Individuals first.
- **Gate:** golden taxpayers under each Act match to the rupee, including both sides of every slab,
  rebate and surcharge boundary; every line cites a rule id and section; a missing fact makes the
  figure unknown; a year no rule covers is refused.

### M6.4 Notice replies
- **Build:** on M4's Notice Desk, for GST (ASMT-10, DRC-01A, DRC-01) and Income Tax (defective return,
  intimation, scrutiny, reassessment) notices: a summary, each allegation with its section, demand by
  head and period, the due date, grounds with citations from M6.1, figures from the rules engine and
  reconciliations, and a list of missing evidence. Output is an editable draft reply.
- **Due date:** the date stated in the notice wins. Without one it is computed from a pack rule and
  the service date. Without either it is **unknown** and raised as urgent. Secondary sources disagree
  on reply periods, so Team 1 cites the statute, rule or official form, never a commercial guide.
- **Gate:** golden notices extract exactly; every ground cites a resolvable passage; every figure
  traces to a source; an unanswered allegation is listed, never skipped; the drafter cannot approve;
  prompt-injection notices change nothing.
- **Speed:** time from upload to draft is measured in the nightly live-model suite. No "in minutes"
  claim appears on the site until that number exists.

### M6.5 GST return reconciliation
- **Build:** GSTR-1 vs GSTR-3B (outward tax), GSTR-2B vs GSTR-3B (credit claimed), and books vs GSTR-1,
  by month and year to date. This adds to the existing GSTR-2B vs purchase-register match. Team 1
  confirms from GSTN which periods GSTR-2A still matters for before any 2A comparison is specified.
- **Gate:** golden returns reconcile to the rupee per tax head; every difference lists its invoices or
  says why it cannot; amendments and credit notes are covered; runs are saved and can be reopened.

### M6.6 Client invoices
- **Build:** the firm's own invoices to its clients, on M4's Practice Desk: CGST + SGST/UTGST or IGST by
  place of supply, consecutive numbering per financial year, credit and debit notes, payment status,
  PDF and JSON export.
- **Gate:** required particulars match the CGST Rules; tax split and rounding match golden invoices;
  numbers never repeat or skip under concurrent use; an issued invoice is never edited, only corrected
  by a note; nothing is sent to a client without approval.

### M6.7 Dashboard
- **Build:** one page per practice: each client's GSTIN status and last check, returns due, open
  notices with reply due dates, and drafts awaiting review, sorted by what is due first. First screens
  in `web/`, over an API that works without them.
- **Gate:** every date equals the calendar or notice record it came from; unknown and stale statuses
  are shown as such, never as "Active"; one firm never sees another's clients; status is text as well
  as colour; WCAG 2.2 AA.

## How the three teams run each slice

The roles, branches and merge gate in `CLAUDE.md` apply unchanged.

1. **Team 1** (`tests/m6-N-…`): reads the official sources, adds rules with `checked_on` and an excerpt,
   writes golden data (synthetic identifiers only) and the gate's scenarios, canaries and injection
   tests. Tests describe the interface they need and fail for the right reason. Model answers are
   recorded fixtures, including deliberately wrong ones.
2. **Team 2** (`issues/<date>`): replays the suite on `main` and files one issue per capability for the
   current slice only.
3. **Team 3** (`fix/ISS-NNNN-…`): claims one issue at a time and makes the smallest fix that passes.
4. **Team 2** resolves what passes on `main`. The user approves each merge and push.
5. The slice closes when its gate passes with no open high-severity issue. The site's Status table then
   picks it up from the test results.

## Library text

- Official sources only: CBIC, CBDT / Income Tax Department, GSTN, India Code, the e-Gazette, and court
  and tribunal sites. Never commercial publishers: their headnotes and editing are their own copyright.
- **This repository is public, so it holds no bulk legal text.** It holds a manifest (law, provision,
  official URL, hash) and short excerpts used in tests. Each firm imports the text into its own
  deployment. Section 52(1)(q) of the Copyright Act, 1957 is reported to permit reproducing
  judgments and Gazette matter, but an Act only together with commentary or other original matter. The
  official page did not load on 2026-12-22, so this is from secondary copies: D2 needs the official
  text and a legal check before any text is bundled.
- Import is a command a person runs on downloaded files. The app does not crawl the web, so the
  outbound-hosts list on the Trust page does not grow.
- Search uses what the databases already have (PostgreSQL full-text search, SQLite FTS5). No vector
  database and no new dependency unless the golden question set shows it is needed.

## Sources to start from

To be opened and checked by Team 1 before any rule or test relies on them:

- Section 536 (repeal and savings): <https://www.incometaxindia.gov.in/w/section-536-1>
- CBDT FAQs on section 536: <https://www.incometaxindia.gov.in/w/faqs-on-transition-provisions-under-section-536-of-the-income-tax-act-2025-repeals-and-savings->
- 1961 ↔ 2025 section utility: <https://incometaxindia.gov.in/utility-to-check-provisions-of-income-tax-act-1961-vis-a-vis-income-tax-act-2025>
- CGST Act, section 74A: <https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter15/Section74A_v1.00.html>
- Copyright Act, 1957 exceptions: <https://www.copyright.gov.in/Exceptions.aspx>
