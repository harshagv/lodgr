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
