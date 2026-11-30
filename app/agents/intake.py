"""Intake agent. M0: accepts its task types and returns not_implemented."""

from app.agents.base import Access, AgentInfo, NotImplementedAgent


class IntakeAgent(NotImplementedAgent):
    info = AgentInfo(
        name="intake",
        title="Intake",
        job=(
            "Collects documents from email, the client upload portal and WhatsApp Business; OCRs and classifies them; chases missing items."
        ),
        access=Access.MAILBOX_OR_UPLOAD,
        pricing="Per client per month",
        consumes=("document.received",),
        emits=("document.classified", "notice.received"),
    )
