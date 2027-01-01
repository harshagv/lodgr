"""Returns Prep agent: drafts a return's content for ``return.draft_requested`` (ISS-0024).

The agent only reads (``TenantReader``) and computes; it never writes. The form's computation is
looked up in ``app.returns.drafting.COMPUTATIONS``; a form with none is not drafted at all. Figures
come from the computation and the rule pack, never from a model. The orchestrator records the
draft through ``app.returns.service``, which also decides who the preparer is (the authenticated
requester) and whether the return may be (re)drafted.

Summaries never quote document contents, names or identifiers.
"""

from __future__ import annotations

from typing import Any

from app.agents.base import Access, Agent, AgentContext, AgentInfo
from app.connectors import ConnectorNotVerified
from app.returns import drafting
from app.returns.content import period_text
from app.rules_engine import UnverifiedRule, load_pack
from app.schemas import AgentResult, Outcome
from app.task_types import Payload, ReturnDraftRequested


class ReturnsPrepAgent(Agent):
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
        today=(
            "India: drafts Tables 3.1(a), (b), (c), (e) and 4(A)(5) of GSTR-3B from the registers and GSTR-2B. "
            "Australia: drafts labels G1, 1A and 1B of the BAS from Xero. Each figure names its source lines, and "
            "each draft lists the tables or labels that are left for the preparer. Never files."
        ),
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        if not isinstance(payload, ReturnDraftRequested):
            raise TypeError(f"Returns Prep cannot handle {type(payload).__name__}")
        form, jurisdiction = payload.form, payload.jurisdiction.value
        client = ctx.data.client(payload.client_id)
        if client is None:
            return AgentResult(
                outcome=Outcome.UNKNOWN,
                summary="This firm has no client with that id, so no return was drafted.",
                missing=["client"],
            )
        if client.jurisdiction != jurisdiction:
            return AgentResult(
                outcome=Outcome.REFUSED,
                summary=f"The client is in the {client.jurisdiction} pack, not {jurisdiction}. Nothing was drafted.",
            )
        compute = drafting.COMPUTATIONS.get((jurisdiction, form))
        if compute is None:
            return AgentResult(
                outcome=Outcome.NOT_IMPLEMENTED,
                summary=f"Drafting {form} ({jurisdiction}) is not supported yet. Nothing was drafted.",
            )
        request = drafting.DraftRequest(
            data=ctx.data,
            settings=ctx.settings,
            client=client,
            form=form,
            period_start=payload.period_start,
            period_end=payload.period_end,
            pack=load_pack(ctx.settings.packs_dir, jurisdiction),
        )
        try:
            draft = drafting.draft(request, compute)
        except UnverifiedRule:
            return AgentResult(
                outcome=Outcome.REFUSED,
                summary=(
                    "Production refuses rule versions that no named practitioner has verified, and this "
                    "return needs one. Nothing was drafted."
                ),
            )
        except ConnectorNotVerified:
            return AgentResult(
                outcome=Outcome.REFUSED,
                summary=(
                    "This return reads the client's books through a connector that has not been "
                    "verified against a live account, so it refuses to act. Nothing was drafted."
                ),
            )
        unknown = sum(1 for f in draft.content.figures if f.amount is None)
        summary = (
            f"Drafted {form} for {period_text(payload.period_start, payload.period_end)}: "
            f"{len(draft.content.figures)} figures ({unknown} unknown); "
            f"{len(draft.content.not_prepared)} rows not prepared in this pass.{draft.remark}"
        )
        data: dict[str, Any] = {"content": draft.content.as_json()}
        if draft.register_findings:
            data["register_findings"] = list(draft.register_findings)
        return AgentResult(
            outcome=draft.outcome,
            summary=summary,
            data=data,
            missing=list(draft.missing),
            documents_used=draft.documents,
            documents_by_figure=draft.documents_by_figure,
            notes=draft.notes,
            documents_told=draft.documents_told,
            made_from=draft.made_from,
        )
