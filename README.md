# Lodgr

**Agents prepare. You sign.** Self-hosted agents for Chartered Accountant firms in India and CPA
practices in Australia: document intake, reconciliations, return drafts, statutory calendars and
notice replies, always reviewed and signed by a qualified human.

> **Status: M0 skeleton.** Every agent accepts its task types and replies `not_implemented`. Nothing
> is prepared, filed or sent. Production mode is refused until authentication, roles and sign-off
> gates exist. Lodgr prepares work for a qualified professional; it is not tax or legal advice.

## Run it

```bash
make dev            # demo: API on 127.0.0.1:8000 (/api/docs), simulators on :8100, one worker
make test           # unit + acceptance tests, offline
make gate BASE=main # the deterministic merge gate
make env && make up # Docker + PostgreSQL (demo data)
```

Needs Python 3.12. `make dev` needs no accounts, keys or Docker: it uses SQLite under `var/`,
seeds a demo firm with six synthetic clients, and points every connector at the local simulators.

## How it is built

Three agent teams with one job each (see `CLAUDE.md` and `agents/`): Team 1 writes tests from
official sources and hand-checked golden datasets, Team 2 turns failures into issues, Team 3 fixes
one issue at a time. A change reaches `main` only through the merge gate.

| Milestone | Scope | Status |
|---|---|---|
| M0 | Skeleton: typed task queue, 8 agents (`not_implemented`), audit chain, simulators, gate | built |
| M1 | Health Check + Compliance Watchdog | not yet |
| M2 | Intake + Reconcile | not yet |
| M3 | Returns Prep with lineage and approvals | not yet |
| M4 | Notice Desk, Audit Assist, Practice Desk | not yet |
| M5 | Marketing site, docs, generated status page | not yet |

No connector has been verified against a live account; in production every connector refuses.
