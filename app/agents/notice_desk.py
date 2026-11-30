"""Notice Desk agent. M0: accepts its task types and returns not_implemented."""

from app.agents.base import Access, AgentInfo, NotImplementedAgent


class NoticeDeskAgent(NotImplementedAgent):
    info = AgentInfo(
        name="notice_desk",
        title="Notice Desk",
        job=(
            "Reads a GST, income-tax or ATO notice; extracts the demand, section and response deadline; assembles an evidence pack and drafts a reply for partner review."
        ),
        access=Access.UPLOADED_NOTICE,
        pricing="Per notice",
        consumes=("notice.received",),
        emits=(),
    )
