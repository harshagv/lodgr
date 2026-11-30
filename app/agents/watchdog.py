"""Compliance Watchdog agent. M0: accepts its task types and returns not_implemented."""

from app.agents.base import Access, AgentInfo, NotImplementedAgent


class WatchdogAgent(NotImplementedAgent):
    info = AgentInfo(
        name="watchdog",
        title="Compliance Watchdog",
        job=(
            "Builds a per-client statutory calendar from the rule packs; tracks rule changes; daily digest plus urgent alerts for anything due within 3 days or overdue."
        ),
        access=Access.NONE,
        pricing="Monthly per practice",
        consumes=("calendar.build_requested", "digest.requested"),
        emits=(),
    )
