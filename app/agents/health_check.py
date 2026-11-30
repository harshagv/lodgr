"""Health Check agent. M0: accepts its task types and returns not_implemented."""

from app.agents.base import Access, AgentInfo, NotImplementedAgent


class HealthCheckAgent(NotImplementedAgent):
    info = AgentInfo(
        name="health_check",
        title="Health Check",
        job=(
            "Bulk-checks up to 1,000 GSTINs or ABNs using public lookups; flags inactive registrations and late filings; one-page report per client."
        ),
        access=Access.NONE,
        pricing="Free; lead generation",
        consumes=("health_check.requested",),
        emits=(),
    )
