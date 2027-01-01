# Acceptance suite (owned by Team 1)

Only Team 1 changes files here; see `agents/team1.md`. Fixers who think a test is wrong file a
`test-dispute` issue instead.

```
tests/
  golden/<dataset-id>/   synthetic client data + expected outputs + README (who checked it, when)
  scenarios/in/, au/     end-to-end workflows through the API, queue and exports
  canaries/              secret-leak, prompt-injection, tenancy, four-eyes, dry-run tests
  rules/in/, au/         rule fixtures referenced by packs/*/ `fixtures:` fields
  fixtures/model/        recorded model responses (<request fingerprint>.json)
  nightly/               live-model evaluation (marker `nightly`; excluded from the gate)
```

Every test cites a source URL or golden-dataset id in its docstring, runs offline and
deterministically, and never skips. `make test-acceptance` runs the suite; the merge gate runs it on
the base and on the change and fails on any regression.

Product entry points tests may use: the HTTP API (`app.api.create_app(settings)` with
`fastapi.testclient.TestClient`), the queue worker (`app.orchestrator.Orchestrator(...).run_once()`),
the simulators (`sim.server.create_sim_app(data_dir)`), and the CLI (`python -m app ...`). Settings for
a test run: `app.config.load_settings({"LODGR_MODE": "test", "DATABASE_URL": "sqlite:///<tmp>/x.db"})`.

## Harness (added for M1)

- `tests/` is a package (`tests/__init__.py`) so `tests/conftest.py` never shadows
  `unit/conftest.py` when both trees run in one `pytest` call. Shared helpers live in
  `tests/acceptance_support.py` (`from tests.acceptance_support import ...`).
- Firms and bare client rows are seeded with the ORM (no API for them at M0). Client facts go
  through the interface the tests define: `PUT /api/clients/{client_id}/profile` with body
  `{"profile": {...}}` -> 200 `{"client_id", "profile"}`; 404 for another firm's or an unknown
  client.
- Health Check tests start `sim.server.create_sim_app(tests/golden/health-check-2026/sim)` on a free
  loopback port (`start_simulator` fixture) and point `LODGR_SIM_URL` at it. Every other test uses
  an unreachable simulator URL, so nothing silently depends on `make dev`.
- Result interfaces for `calendar.build_requested`, `digest.requested` and `health_check.requested`
  are written in the docstrings of `tests/scenarios/{in,au}/test_*.py`; the rules-engine interface
  (`RulePack.obligation`) is in `tests/rules/test_rule_fixtures.py`; due-key semantics are in
  `packs/README.md`.

## Harness (added for M2)

- Interfaces for document upload, document read-back, encryption at rest, Intake classification and
  the three reconciliation kinds (`bank`, `gstr2b_itc`, `ledger_vs_feed`), including the lineage
  format and the money format, are written in the docstring of `tests/m2_support.py`; kind-specific
  result shapes are in `tests/scenarios/in/test_bank_reco_in.py`, `test_itc_match_in.py` and
  `tests/scenarios/au/test_ledger_vs_feed_au.py`.
- `make_settings` sets `LODGR_DOCUMENTS_DIR` inside each test's tmp_path, so uploaded documents never
  land in the repository.
- Golden datasets `in-reco-2026q2` (bank CSVs, Tally XML, purchase register, GSTR-2B JSON, Tally
  simulator data) and `au-reco-2026q1` (bank CSV, Xero simulator data) hold the documents under
  `documents/` and the expected outputs under `expected/`; expected lineage names files
  (`{"file", "locator"}`) and the tests swap in the uploaded document ids.
- No test needs a recorded model response: machine-readable formats are classified without a model
  (classification tests run with `LODGR_MODEL_PROVIDER=none`).

## Harness (added for M3, first pass)

- **Scope of this pass:** GSTR-3B (India: Tables 3.1(a), (b), (c), (e) and 4(A)(5)) and BAS
  (Australia: G1, 1A, 1B) plus the whole sign-off workflow. **24Q/26Q and IAS come in a later
  pass** (GSTR-1: see its own section below), as do GSTR-3B 3.1(d), 3.2, 4(B)-(D), 5, 5.1 and 6.1 (ITC set-off and payment), BAS
  full reporting (G2, G3, G10, G11), PAYG labels and Xero invoices/bills. Drafts list what they do
  not prepare in `content.not_prepared`, never as zeros.
- Interfaces for users and roles, API tokens, the bootstrap CLI, the compatibility rule, drafting,
  the return/figure/lineage shape, the workflow (dry run, review, approve, reopen, export), the
  approval record, the export formats and the audit actions are written in the docstring of
  `tests/m3_support.py`.
- **Identity in tests:** each M3 test seeds the firm and client with the ORM (as at M0), then runs
  `python -m app bootstrap-partner` in-process (`run_cli`, settings from the harness) to get the
  first partner's token, and creates every other user and token through the API. Every M3 call
  sends `Authorization: Bearer <token>`.
- **Compatibility rule (no M0-M2 test changes):** in demo and test modes, a request to the
  pre-M3 endpoints with no `Authorization` header keeps using `X-Lodgr-Tenant` exactly as before;
  with `Authorization`, the token alone decides (a bad token is 401, never a fallback). M3
  endpoints accept only tokens. A header-only `return.draft_requested` is still accepted (202) but
  finishes `refused` with no return (a draft needs a named preparer). Production stays refused
  through M3, so the M0 production tests stand.
- **Computation rules** (rules with no `due`) have `kind: computation` fixtures checked by
  `tests/rules/test_computation_rules.py`; `tests/rules/test_rule_fixtures.py` now applies its
  due-date checks to obligation rules only (see packs/README.md).
- Golden datasets `in-gstr3b-2026-09` (new sales register; the purchase register and GSTR-2B are
  reused from `in-reco-2026q2`) and `au-bas-2026q1` (the `au-reco-2026q1` Xero organisation after
  reconciliation plus synthetic sales, served by the simulator) hold expected drafts and exports.
- AU tests that need Xero start the simulator against `tests/golden/au-bas-2026q1/sim` (or a
  modified copy under the test's tmp_path for canary and injection cases).

## Harness (added for M3: client users, ISS-0032)

- **Per-client tenancy inside a firm.** A `client`-role user has a `client_id` naming one client
  of the same firm, and staff roles have none: `POST /api/users` / `PATCH /api/users/{id}` to role
  `client` without a `client_id` is 422, with an unknown or another firm's client 404; a staff
  role with a `client_id` is 422; a change to a staff role clears it. Nothing is written on a
  refusal. The full rules are in `tests/m3_support.py` item 1 ("Client users").
- With a client user's token: upload to, list, read and download **their own client's**
  documents only; read only tasks whose payload names their client; never `POST /api/tasks`
  (403; an upload queues Intake itself); `GET /api/users` is 403 (`GET /api/me` shows their
  `client_id`). Another client of the firm, and a task of another client or of no client (e.g.
  the digest), answer **exactly as an unknown id** (404, same body), never 403, so a client user
  cannot enumerate the firm's clients. Returns, profile writes, user management and other users'
  tokens stay 403. Staff roles and the M0 header path are unchanged.
- `seed_firm` creates its client user with the dataset's client as `client_id`; tests are in
  `tests/canaries/test_client_scoping.py`.

## Running on PostgreSQL (ISS-0037)

- By default every test has its own SQLite file in its tmp_path. With `LODGR_TEST_DATABASE_URL`
  set (e.g. `postgresql+psycopg://lodgr@localhost:5432/lodgr_test`), `make_settings` points the
  app at that database instead and `harness_factory` empties it (the whole schema is dropped, then
  `init_db`) before each test's first app, because a shared database outlives tmp_path. Use a
  scratch database: the run drops everything in it, also what another branch left there.
- Tests read the database only through SQLAlchemy (`acceptance_support.read_only_connection`):
  `m3_support.audit_rows` on either database; `m3_support.database_bytes` (the at-rest canaries)
  is the SQLite file and its WAL byte for byte, or on PostgreSQL the live value of every column of
  every table (bytea raw, everything else as text). PostgreSQL's version does not see dead row
  versions or the WAL, so a secret written and then overwritten in one test is caught only on
  SQLite. No test is SQLite-only.
- `tests/scenarios/test_harness_database.py` checks the app really ran on the database it was
  given, started empty, and that the readers see what was stored.
- Command (as CI's PostgreSQL acceptance job):
  `LODGR_MODE=test LODGR_TEST_DATABASE_URL=postgresql+psycopg://... python -m pytest tests -q -p no:cacheprovider`

## Harness (added for ISS-0068: what the processes write)

- `tests/canaries/test_server_log.py` starts `python -m app serve` and `python -m app worker` as processes of
  their own (free loopback port, stopped with SIGTERM) and reads all they wrote, because `TestClient` has
  no server and so no server log. The rule for logs is in its docstring.
- `tests/log_probe.py` is the same command line plus routes and an agent that fail on purpose:
  `python -m tests.log_probe serve|worker`. It is not a test, and nothing in the product knows it.

## Harness (added for the GSTR-1 of monthly filers, 2027-01-01)

- The contract is in the docstrings of `tests/scenarios/in/test_gstr1_draft_in.py` (which line goes into which table, what stays
  empty, what is named) and `test_gstr1_sign_off_in.py` (dry run, approval, export);
  `tests/m3_support.py` item 12 is the short form. Quarterly filers, amendments, GSTR-1A and Tables 12
  and 13 are not in it. `test_gstr1_flags_in.py` has the red flags about a client's files, which a GSTR-3B has too.
  `test_forms_from_april_2027_in.py` is about both forms: no figures for a period after March 2027, until the new forms are in the rules.
- `tests/gstr1_support.py` makes registers line by line (`sale`, `register`), and clients of one firm in one app (`Filers`), so that a
  case costs a client and not a server. Every draft that it makes is checked on the way: the version is the hash of the content, a table
  is known as a whole or not at all, a row has its keys and cites lines, a text that tells to upload a register again says how the old one is
  withdrawn.
- Golden dataset `in-gstr1-2026-09`: the client and the register of `in-gstr3b-2026-09`, with nine lines more.
- `tests/canaries/test_task_details.py` came with it and is for every agent: a document number that is an identity number is masked in the
  details of a task. It compares a run with one on the same files with harmless numbers.
- `tests/scenarios/in/test_gstr1_made_up_firms_in.py` draws firms with a fixed seed. Each sale is drawn with the table it belongs to, so
  nothing is worked out from the register twice.
