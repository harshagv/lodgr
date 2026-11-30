"""Practice Desk agent. M0: accepts its task types and returns not_implemented."""

from app.agents.base import Access, AgentInfo, NotImplementedAgent


class PracticeDeskAgent(NotImplementedAgent):
    info = AgentInfo(
        name="practice_desk",
        title="Practice Desk",
        job=(
            "Timesheets, WIP, engagement letters, KYC/AML checklists, fee invoices, client-wise profitability."
        ),
        access=Access.FIRM_DATA,
        pricing="Included",
        consumes=("practice.report_requested",),
        emits=(),
    )
