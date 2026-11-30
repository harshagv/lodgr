"""Returns Prep agent. M0: accepts its task types and returns not_implemented."""

from app.agents.base import Access, AgentInfo, NotImplementedAgent


class ReturnsPrepAgent(NotImplementedAgent):
    info = AgentInfo(
        name="returns_prep",
        title="Returns Prep",
        job=(
            "Drafts GSTR-1/3B, 24Q/26Q and ITR workings (India); BAS/IAS, tax-return workpapers, STP and super-guarantee checks (Australia). Never files."
        ),
        access=Access.READ_ONLY_BOOKS_AND_RULES,
        pricing="Per return",
        consumes=("return.draft_requested",),
        emits=(),
    )
