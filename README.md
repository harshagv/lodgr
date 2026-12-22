# Lodgr

**Agents prepare. You sign.** Self-hosted agents for Chartered Accountant firms in India and CPA
practices in Australia: document intake, reconciliations, return drafts, statutory calendars and
notice replies, always reviewed and signed by a qualified human.

> **Status: M3 in progress.** Health Check and Compliance Watchdog (M1), Intake and Reconcile (M2)
> and Returns Prep drafts with lineage, bearer-token users and four-eyes sign-off (M3) are built
> and tested against synthetic data only. Notice Desk, Audit Assist and Practice Desk still reply
> `not_implemented`. Several tax treatments await a practising CA's or CPA's ruling (`issues/open/`),
> and no rule in `packs/` has been verified by a human yet. Nothing is filed or sent, and production
> mode is still refused. Lodgr prepares work for a qualified professional; it is not tax or legal
> advice.

## Run it

```bash
make dev            # demo: API on 127.0.0.1:8000 (/api/docs), simulators on :8100, one worker
make test           # unit + acceptance tests, offline
make gate BASE=main # the deterministic merge gate
make env && make up # Docker + PostgreSQL (demo data)
```

Needs Python 3.12. `make dev` needs no accounts, keys or Docker: it uses SQLite under `var/`,
seeds a demo firm with six synthetic clients, and points every connector at the local simulators.

**Users and API tokens.** The first partner of a firm is created only from the command line, which
prints their API token once:

```bash
python -m app bootstrap-partner --tenant <firm id> --name "<name>" \
  --membership-body ICAI|CPA|TPB --membership-number <n>
```

Send it as `Authorization: Bearer <token>`. Partners then add users (`POST /api/users`); tokens are
issued with `POST /api/users/{id}/tokens` (shown once, stored only as a SHA-256 hash) and revoked
with `DELETE /api/tokens/{id}`. Demo and test modes still accept the M0 `X-Lodgr-Tenant` header on
the pre-M3 endpoints when no `Authorization` header is sent.

**Capacity.** The API serves at most `LODGR_API_MAX_REQUESTS` (20) requests at once, at most
`LODGR_API_MAX_REQUESTS_PER_USER` (8) of them one user's. A user's request beyond their share gets
`429` with `Retry-After`, and nothing is done; beyond the total, a request waits up to
`LODGR_API_ADMISSION_WAIT_SECONDS` (5) for a turn, then gets `503` with `Retry-After`, as does a
request that finds no database connection within `LODGR_DB_POOL_TIMEOUT_SECONDS` (10). The total
must not exceed `LODGR_DB_POOL_SIZE` (20) and must stay below `LODGR_API_THREADS` (40); startup and
`make check-config` refuse anything else. A request takes its turn only once its body has arrived; a
body not received within `LODGR_API_BODY_TIMEOUT_SECONDS` (10) gets `408` with `Retry-After` and
`Connection: close`, and nothing is done (a document upload is timed per part instead: it is refused
only if no part arrives for that long, so a large document on a slow link is not cut). Callers not
yet identified as a user (a token this API process has not yet seen succeed, the `X-Lodgr-Tenant`
header, no credentials) together hold at most `LODGR_API_MAX_UNIDENTIFIED_REQUESTS` (half the total)
of the turns, at least 1 and fewer than the total, so a known user's request always finds a turn;
beyond that they wait for a turn and then get `503` like any other. After a restart every token is
unidentified until its first request succeeds. Clients should send a refused request again after
`Retry-After` seconds. Counts are per API process.

**Request size.** A request body may have at most `LODGR_API_MAX_BODY_BYTES` (1048576, 1 MiB) bytes,
on every route but the document upload, which keeps its own cap (a 25 MB document plus 64 KiB of
multipart, `413` as before). A larger body gets `413` with `Connection: close` and nothing is done: a
declared `Content-Length` over the limit is refused without reading the body, a chunked body as soon
as it passes the limit, so the API never holds much more than the limit; do not send it again
unchanged. Startup and `make check-config` refuse a value that is not a whole number above 0. A
reverse proxy in front must allow at least this limit and the upload's 25 MB + 64 KiB (for nginx,
`client_max_body_size 26m`; its default, 1m, would refuse large documents before Lodgr sees them).

**Xero bank reconciliation (Australia).** `reconcile.requested` with kind `ledger_vs_feed` reads these
facts from the client's profile (`PUT /api/clients/{client_id}/profile`, body `{"profile": {...}}`,
which replaces the whole profile):

- `xero_organisation`: the client's Xero organisation. Required.
- `xero_bank_account`: the Xero account code, as text (`"090"`), of the bank account the uploaded
  statements belong to. Required when the organisation has more than one bank account, because a
  statement does not say which account it is for; without it, or if it is not one of the
  organisation's bank accounts, the run is `unknown` and reports `profile.xero_bank_account`. Only
  that account is reconciled, so upload only its statements. With one bank account it is optional.

Figures are in the bank account's own currency (`data.currency`), never converted. If Xero states no
currency for the account or its transactions in the period, or states different ones, the run is
`unknown`.

## How it is built

Three agent teams with one job each (see `CLAUDE.md` and `agents/`): Team 1 writes tests from
official sources and hand-checked golden datasets, Team 2 turns failures into issues, Team 3 fixes
one issue at a time. A change reaches `main` only through the merge gate.

| Milestone | Scope | Status |
|---|---|---|
| M0 | Skeleton: typed task queue, 8 agents (`not_implemented`), audit chain, simulators, gate | built |
| M1 | Health Check + Compliance Watchdog | built |
| M2 | Intake + Reconcile | built; open issues await CA rulings |
| M3 | Returns Prep with lineage and approvals | in progress |
| M4 | Notice Desk, Audit Assist, Practice Desk | not yet |
| M5 | Marketing site, docs, generated status page | site live at lodgr.harshagv.me; docs not yet |
| M6 | Tax Desk (India), final phase: law library, cited research, both Income-tax Acts, notice replies, GST return reconciliation, invoices, dashboard ([plan](docs/M6-PLAN.md)) | planned |

No connector has been verified against a live account; in production every connector refuses.
