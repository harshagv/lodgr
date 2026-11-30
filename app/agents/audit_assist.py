"""Audit Assist agent. M0: accepts its task types and returns not_implemented."""

from app.agents.base import Access, AgentInfo, NotImplementedAgent


class AuditAssistAgent(NotImplementedAgent):
    info = AgentInfo(
        name="audit_assist",
        title="Audit Assist",
        job=(
            "Builds working papers, ledger scrutiny, sampling, Form 3CD clause mapping, CARO and SMSF audit checklists; links every tick to evidence."
        ),
        access=Access.READ_ONLY_BOOKS,
        pricing="Per engagement",
        consumes=("engagement.prepare_requested",),
        emits=(),
    )
