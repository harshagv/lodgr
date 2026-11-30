"""Agent registry: one instance per agent, keyed by name."""

from app.agents.audit_assist import AuditAssistAgent
from app.agents.base import Agent, AgentContext, AgentInfo
from app.agents.health_check import HealthCheckAgent
from app.agents.intake import IntakeAgent
from app.agents.notice_desk import NoticeDeskAgent
from app.agents.practice_desk import PracticeDeskAgent
from app.agents.reconcile import ReconcileAgent
from app.agents.returns_prep import ReturnsPrepAgent
from app.agents.watchdog import WatchdogAgent

AGENTS: dict[str, Agent] = {
    agent.info.name: agent
    for agent in (
        HealthCheckAgent(),
        IntakeAgent(),
        ReconcileAgent(),
        ReturnsPrepAgent(),
        WatchdogAgent(),
        NoticeDeskAgent(),
        AuditAssistAgent(),
        PracticeDeskAgent(),
    )
}

__all__ = ["AGENTS", "Agent", "AgentContext", "AgentInfo"]
