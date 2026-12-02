"""Reconciliation kinds. Each kind lives in its own module and owns nothing else.

``HANDLERS`` maps the ``reconcile.requested`` payload's ``kind`` to the function that runs it. The
Reconcile agent only dispatches; it never reconciles anything itself.
"""

from __future__ import annotations

from collections.abc import Callable

from app.agents.base import AgentContext
from app.reconcile import bank, gstr2b_itc, ledger_vs_feed
from app.schemas import AgentResult
from app.task_types import ReconcileRequested

Handler = Callable[[AgentContext, ReconcileRequested], AgentResult]

HANDLERS: dict[str, Handler] = {
    "bank": bank.reconcile,
    "gstr2b_itc": gstr2b_itc.reconcile,
    "ledger_vs_feed": ledger_vs_feed.reconcile,
}
