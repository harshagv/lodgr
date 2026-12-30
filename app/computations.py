"""Which computation made a result, and whether it has been corrected since (ISS-0081; the contract is the
docstring of tests/scenarios/test_results_of_older_logic.py).

**When to raise a number.** ``REVISIONS`` has a whole number for each computation that gives figures: the
reconciliations by their ``kind``, the returns by their ``form``. A fix that changes what a computation gives
for the same documents, facts and rules (a figure, whether there is one, or a red flag on a figure that did not
carry it) raises its number by one, in the same commit. No other change does, not even a flag taken away or
reworded: if every release raised them, every result would be flagged and the flag would mean nothing. A fix in
code that two computations share raises both (``parse_xero``: ``ledger_vs_feed`` and ``BAS``). **Only a new flag
code is noticed by a test** (``FLAG_CODES`` in the contract); none can tell that a figure was meant to change, or
that an old flag stands in more cases. If it is forgotten, the old, wrong figures look like new ones, or an
approver never sees the flag, so whoever writes such a fix and whoever reviews it has to think of it. A
computation built later is added at 1; without a number its results are not stored.

**Older.** A result is stored with the revisions that made it, in the same transaction: for each run
(``TaskComputations``), each time a version becomes a return's current one, and for each export
(``ReturnComputations``). They stand beside the result, never in what a version hashes. A result is older when
one of them is lower than today's, or when nothing is on record: then code from before ISS-0081 made it. This
is worked out on reading, so a raised number flags all that is stored, and nothing stored changes.

**What is recorded for a return.** For a redraft today's revisions, also when it gives the very same version
again. For an edit those of the version it changed, whatever was set by hand: the other figures, the labels and
what is missing still come from there. For an export those its version had then.

**At the same moment.** Redrafts and edits write a return's record with its row locked, and app.returns.workflow
asks :func:`return_is_older` with that lock too, so it sees all of a redraft or an edit or nothing of it. A
task is completed once, by the attempt that holds it (``queue.held``). Only a worker of a version from before
ISS-0076 can complete it again. A task's record is therefore written behind the audit chain's lock, as its
result is (``queue.complete``): the last record belongs to the result that stays. Not if that worker is from
before ISS-0081 and leaves none: then an older result looks new, and only stopping every worker before an
upgrade prevents it (README, "Upgrading"). SQLite lets one transaction write at a time.
"""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.models import Return, ReturnComputations, ReturnExportRecord, Task, TaskComputations
from app.schemas import Outcome

REVISIONS: dict[str, int] = {
    "bank": 1,
    "gstr2b_itc": 1,
    "ledger_vs_feed": 4,
    "GSTR-3B": 1,
    "BAS": 1,
}

# Results that hold another computation's. Table 4(A)(5) of a GSTR-3B is the GSTR-2B match, run again from the
# documents when the draft is made (app.returns.gstr3b); a stored match is never read.
_MADE_BY = {"GSTR-3B": ("GSTR-3B", "gstr2b_itc")}


def revisions_now(computation: str) -> dict[str, int]:
    """Today's revision of all that makes a result of ``computation`` (a ``kind`` or a ``form``)."""
    return {name: REVISIONS[name] for name in _MADE_BY.get(computation, (computation,))}


def is_older(recorded: Mapping[str, int] | None, computation: str) -> bool:
    """Whether a result of ``computation`` with these revisions on record is older than today's code."""
    made_by = recorded or {}
    return any(made_by.get(name, 0) < now for name, now in revisions_now(computation).items())


# -- runs -----------------------------------------------------------------------------------------


def _computation_of(task: Task) -> str | None:
    """The computation that ``task``'s result comes from, also when it could give no figure (``unknown``);
    None for a task that is not finished, was refused, is not implemented or computes nothing."""
    if task.result is None or task.outcome not in (Outcome.OK, Outcome.UNKNOWN):
        return None
    if task.task_type == "reconcile.requested":
        return str(task.payload["kind"])
    if task.task_type == "return.draft_requested" and (task.result.get("data") or {}).get("return_id"):
        return str(task.payload["form"])
    return None


def record_task(session: Session, task: Task) -> None:
    """Record what made the result ``task`` was just given. The last row counts, as in
    ``withdrawals.record_task``."""
    computation = _computation_of(task)
    if computation is not None:
        session.add(
            TaskComputations(tenant_id=task.tenant_id, task_id=task.id, revisions=revisions_now(computation))
        )


def task_is_older(session: Session, task: Task) -> bool:
    computation = _computation_of(task)
    if computation is None:
        return False
    recorded = session.scalar(
        select(TaskComputations.revisions)
        .where(TaskComputations.task_id == task.id, TaskComputations.tenant_id == task.tenant_id)
        .order_by(TaskComputations.seq.desc())
        .limit(1)
    )
    return is_older(recorded, computation)


# -- returns --------------------------------------------------------------------------------------


def recorded_for(ret: Return | type[Return]) -> Select[dict[str, int]]:
    """The query for the revisions on record for the current version of ``ret``; for ``Return`` itself, the
    subquery that gives them for each return of a list. It asks by version, so what it says is true of the
    version that was read, also when a redraft is stored a moment later."""
    made = ReturnComputations
    return (
        select(made.revisions)
        .where(
            made.return_id == ret.id,
            made.tenant_id == ret.tenant_id,
            made.version == ret.version,
            made.export_id.is_(None),
        )
        .order_by(made.seq.desc())
        .limit(1)
    )


def revisions_of(session: Session, ret: Return) -> dict[str, int]:
    """What made the current version of ``ret``; empty when nothing is on record. An edit is recorded with
    this, empty or not: the version it makes may have been current before, made by newer code."""
    return session.scalar(recorded_for(ret)) or {}


def return_is_older(session: Session, ret: Return) -> bool:
    """Whether an older computation made the current version of ``ret``: the flag it shows, and the one
    question that decides whether it may be sent for review, approved or exported (app.returns.workflow)."""
    return is_older(revisions_of(session, ret), ret.form)


def older_exports(session: Session, ret: Return) -> dict[str, bool]:
    """For each export of ``ret`` with a record: whether an older computation made what was exported."""
    made = ReturnComputations
    rows = session.execute(
        select(made.export_id, made.revisions).where(
            made.return_id == ret.id, made.tenant_id == ret.tenant_id, made.export_id.is_not(None)
        )
    )
    return {str(export_id): is_older(revisions, ret.form) for export_id, revisions in rows}


def record_version(session: Session, ret: Return, revisions: Mapping[str, int]) -> None:
    """Record what made the version that just became current. The last row of a version counts."""
    session.add(
        ReturnComputations(
            tenant_id=ret.tenant_id, return_id=ret.id, version=ret.version, revisions=dict(revisions)
        )
    )


def record_export(session: Session, ret: Return, export: ReturnExportRecord) -> None:
    """Keep with ``export`` what made its version: a redraft that gives that version again changes nothing
    about the file."""
    session.add(
        ReturnComputations(
            tenant_id=ret.tenant_id,
            return_id=ret.id,
            version=export.version,
            export_id=export.id,
            revisions=revisions_of(session, ret),
        )
    )
