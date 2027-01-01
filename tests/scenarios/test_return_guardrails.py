"""Model guardrails for return drafts: any number that does not match the deterministic computation
is flagged red, a figure nobody can trace is flagged and never silent, and a reviewer approves only
after acknowledging every flag.

Sources: CLAUDE.md "Model guardrails" ("any number in a draft must match a deterministic
computation or it is flagged red"), non-negotiables 3 (LLMs never decide a tax number), 4 (every
figure traces to a source) and 5 (unknown means unknown). Golden: in-gstr3b-2026-09.

Interfaces: tests/m3_support.py items 6-7 (figure statuses, flags, edits, acknowledged_flags).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from tests.acceptance_support import Harness, upgraded_from_before_iss_0066
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    MONEY,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    approve,
    audit_rows,
    but_why,
    dry_run,
    edit,
    expected,
    figures,
    get_return,
    in_document,
    india_draft,
    ok,
    post,
    request_draft,
    request_review,
    return_id_of,
    task_as,
    upload_as,
)

EXPECTED = expected(IN_DATASET, "gstr3b_draft.json")


def assert_never_silent(ret: dict[str, Any]) -> None:
    """Every figure: an amount is a money string or null; null only when unknown; an amount that
    differs from the computation, or has none, carries a flag; a computed figure has a rule and,
    unless it is a zero, a source line."""
    for field, fig in figures(ret).items():
        amount, computed = fig["amount"], fig["computed_amount"]
        assert amount is None or MONEY.match(amount), field
        assert (amount is None) == (fig["status"] == "unknown"), field
        assert fig["rules"], f"{field}: no rule cited"
        if fig["status"] == "computed":
            assert amount == computed and (fig["lineage"] or Decimal(amount) == 0), field
        if amount is not None and amount != computed:
            assert fig["flags"], (
                f"{field}: {amount} differs from the computation {computed} but is not flagged"
            )


def test_golden_draft_has_no_silent_number(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Every drafted figure is computed, cites its rule, lists its
    source lines and carries no flag."""
    firm, return_id = india_draft(harness)
    ret = get_return(harness, firm.preparer, return_id)
    assert_never_silent(ret)
    assert all(f["status"] == "computed" and f["flags"] == [] for f in figures(ret).values())


def test_an_edited_figure_keeps_the_computation_and_is_flagged(harness: Harness) -> None:
    """Source: CLAUDE.md "Model guardrails". The preparer overwrites 3.1(a) taxable value (a
    model-suggested or typed number): the figure becomes ``edited``, keeps ``computed_amount``
    4,89,237.68, gains a ``differs_from_computation`` flag and the user's note in its lineage."""
    firm, return_id = india_draft(harness)
    version = get_return(harness, firm.preparer, return_id)["version"]
    change = [{"field": "3.1(a).taxable_value", "amount": "489000.00", "note": "rounded per client"}]
    ret = ok(edit(harness, firm.preparer, return_id, version, change), 200, "edit")
    fig = figures(ret)["3.1(a).taxable_value"]
    assert (fig["status"], fig["amount"], fig["computed_amount"]) == ("edited", "489000.00", "489237.68")
    assert [f["code"] for f in fig["flags"]] == ["differs_from_computation"]
    assert_never_silent(ret)


def test_flags_must_be_acknowledged_by_the_approver(harness: Harness) -> None:
    """Source: CLAUDE.md "Model guardrails" (flagged red) and "Sign-off gates". With one edited
    figure, approval without acknowledging it (or acknowledging a different field) is 409; with
    the exact list it is recorded in the approval and the export keeps the flag."""
    firm, return_id = india_draft(harness)
    version = get_return(harness, firm.preparer, return_id)["version"]
    change = [{"field": "3.1(c).taxable_value", "amount": "16000.00", "note": "sales return"}]
    version = ok(edit(harness, firm.preparer, return_id, version, change), 200, "edit")["version"]
    run = dry_run(harness, firm.preparer, return_id, version)
    request_review(harness, firm.preparer, return_id, version, run["dry_run_id"])
    assert approve(harness, firm.manager, return_id, version, []).status_code == 409
    assert approve(harness, firm.manager, return_id, version, ["3.1(e).taxable_value"]).status_code == 409
    approval = ok(
        approve(harness, firm.manager, return_id, version, ["3.1(c).taxable_value"]), 201, "approve"
    )
    assert approval["acknowledged_flags"] == ["3.1(c).taxable_value"]
    exported = {f["field"]: f for f in run["export"]["figures"]}
    assert exported["3.1(c).taxable_value"]["flags"] == ["differs_from_computation"]
    assert exported["3.1(c).taxable_value"]["amount"] == "16000.00"


def test_an_unknown_figure_blocks_review_until_entered_and_flagged(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 without the GSTR-2B. Source: non-negotiable 5. 4(A)(5) is
    unknown, so review is refused (409). The preparer enters the ITC by hand: the figure is
    ``preparer_entered``, flagged ``untraced``, with the user and note as its lineage; review is
    then allowed and approval must acknowledge all four entered figures."""
    firm, return_id = india_draft(harness, [SALES_REGISTER, PURCHASE_REGISTER])
    ret = get_return(harness, firm.preparer, return_id)
    run = dry_run(harness, firm.preparer, return_id, ret["version"])
    r = post(
        harness,
        firm.preparer,
        return_id,
        "request-review",
        {"version": ret["version"], "dry_run_id": run["dry_run_id"]},
    )
    assert r.status_code == 409
    entered = [
        {"field": f"4(A)(5).{col}", "amount": amt, "note": "from the GSTR-2B PDF the client emailed"}
        for col, amt in (
            ("integrated_tax", "46400.00"),
            ("central_tax", "8100.00"),
            ("state_ut_tax", "8100.00"),
            ("cess", "0.00"),
        )
    ]
    ret = ok(edit(harness, firm.preparer, return_id, ret["version"], entered), 200, "enter ITC")
    fig = figures(ret)["4(A)(5).integrated_tax"]
    assert (fig["status"], fig["amount"], fig["computed_amount"]) == ("preparer_entered", "46400.00", None)
    # Beside it, once built, the flag that says why there was no figure (tests/scenarios/test_drafted_without_figure.py).
    assert [f["code"] for f in fig["flags"] if f["code"] != "drafted_without_figure"] == ["untraced"]
    assert fig["lineage"] == [
        {"user_id": firm.preparer.user_id, "note": "from the GSTR-2B PDF the client emailed"}
    ]
    assert_never_silent(ret)
    run = dry_run(harness, firm.preparer, return_id, ret["version"])
    request_review(harness, firm.preparer, return_id, ret["version"], run["dry_run_id"])
    ack = sorted(e["field"] for e in entered)
    assert approve(harness, firm.manager, return_id, ret["version"], ack[:2]).status_code == 409
    assert (
        ok(approve(harness, firm.manager, return_id, ret["version"], ack), 201, "approve")[
            "acknowledged_flags"
        ]
        == ack
    )


def test_edits_are_validated(harness: Harness) -> None:
    """Source: CLAUDE.md "Model guardrails" (output is schema-validated). An edit to a field the
    draft does not have (6.1 is not prepared in this pass), a float-looking or three-decimal
    amount, or a missing note is 422 and changes nothing."""
    firm, return_id = india_draft(harness)
    version = get_return(harness, firm.preparer, return_id)["version"]
    bad = [
        [{"field": "6.1.integrated_tax", "amount": "1.00", "note": "x"}],
        [{"field": "3.1(e).taxable_value", "amount": "7250.5", "note": "x"}],
        [{"field": "3.1(e).taxable_value", "amount": "7250.001", "note": "x"}],
        [{"field": "3.1(e).taxable_value", "amount": "7000.00"}],
    ]
    for change in bad:
        assert edit(harness, firm.preparer, return_id, version, change).status_code == 422, change
    assert get_return(harness, firm.preparer, return_id)["version"] == version


def test_the_draft_names_its_inputs(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: non-negotiable 4 (click-through lineage). Every lineage
    entry of every figure points at a document uploaded for this client (the three golden files)
    with an M2 locator; none points elsewhere."""
    firm, return_id = india_draft(harness)
    ret = get_return(harness, firm.preparer, return_id)
    names = {firm.files[ref["document_id"]] for f in figures(ret).values() for ref in f["lineage"]}
    assert names == {SALES_REGISTER, PURCHASE_REGISTER, GSTR2B}
    for f in figures(ret).values():
        for ref in f["lineage"]:
            assert ref["locator"].startswith(("line:", "/data/docdata/")), ref


# -- ISS-0031: a preparer clears hand-set figures with PATCH, then may redraft ---------------------

ITC_FIELDS = [f"4(A)(5).{col}" for col in ("integrated_tax", "central_tax", "state_ut_tax", "cess")]


def _clear(fields: list[str]) -> list[dict[str, Any]]:
    return [{"field": field, "clear": True} for field in fields]


def test_clearing_a_hand_set_figure_allows_a_redraft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (expected/gstr3b_draft.json). Sources: CLAUDE.md "Conventions
    decided": "Redrafting over hand edits (human decision, 2026-12-04) ... A preparer clears a
    hand-set figure with PATCH (ISS-0031) to allow the redraft; a redraft never carries hand-set
    figures forward", and non-negotiable 5. Interface: tests/m3_support.py item 7 ("Clear a
    hand-set figure").

    Drafted without the GSTR-2B, the preparer types in 4(A)(5) (``preparer_entered``) and edits
    3.1(c) (``edited``); the GSTR-2B then arrives, and a redraft is refused while those hand-set
    figures stand. The article clears all five figures in one PATCH: a new version, the article
    joins prepared_by, 3.1(c) is computed again at 16,500.00, 4(A)(5) is unknown again with
    ``document.gstr2b`` back in missing (the draft was made without it). The redraft is then
    allowed and recomputes 4(A)(5) from the uploaded GSTR-2B: every figure equals the golden
    draft."""
    firm, return_id = india_draft(harness, [SALES_REGISTER, PURCHASE_REGISTER])
    ret = get_return(harness, firm.preparer, return_id)
    entered = [
        {"field": field, "amount": amount, "note": "from the GSTR-2B PDF the client emailed"}
        for field, amount in zip(ITC_FIELDS, ("46400.00", "8100.00", "8100.00", "0.00"), strict=True)
    ]
    edited = [{"field": "3.1(c).taxable_value", "amount": "16000.00", "note": "sales return"}]
    ret = ok(edit(harness, firm.preparer, return_id, ret["version"], entered + edited), 200, "hand-set")
    assert figures(ret)["3.1(c).taxable_value"]["status"] == "edited"

    # The GSTR-2B arrives; a redraft over the hand-set figures stays refused (ISS-0027).
    firm.files[upload_as(harness, firm.preparer, firm.client_id, GSTR2B, in_document(GSTR2B))] = GSTR2B
    harness.drain()
    refused = request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    assert refused["outcome"] == "refused", refused["summary"]
    assert get_return(harness, firm.preparer, return_id)["version"] == ret["version"]

    cleared = ok(
        edit(harness, firm.article, return_id, ret["version"], _clear([*ITC_FIELDS, "3.1(c).taxable_value"])),
        200,
        "clear hand-set figures",
    )
    assert cleared["version"] != ret["version"] and cleared["state"] == "draft"
    assert cleared["prepared_by"] == [firm.preparer.user_id, firm.article.user_id]
    figs = figures({"content": but_why(cleared["content"])})
    golden_31c = next(f for f in EXPECTED["figures"] if f["field"] == "3.1(c).taxable_value")
    assert (figs["3.1(c).taxable_value"]["status"], figs["3.1(c).taxable_value"]["amount"]) == (
        "computed",
        "16500.00",
    )
    assert figs["3.1(c).taxable_value"]["flags"] == [] and len(
        figs["3.1(c).taxable_value"]["lineage"]
    ) == len(golden_31c["lineage"])
    for field in ITC_FIELDS:
        fig = figs[field]
        assert (fig["status"], fig["amount"], fig["computed_amount"], fig["flags"], fig["lineage"]) == (
            "unknown",
            None,
            None,
            [],
            [],
        ), field
    assert cleared["outcome"] == "unknown" and "document.gstr2b" in cleared["missing"]
    assert_never_silent(cleared)
    last_edit = [row for row in audit_rows(harness) if row[1] == "return.edited"][-1]
    assert last_edit[0] == firm.article.user_id
    assert "client emailed" not in last_edit[3] and "sales return" not in last_edit[3]

    redraft = request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    assert redraft["outcome"] == "ok", redraft["summary"]
    final = get_return(harness, firm.preparer, return_id)
    assert {field: f["amount"] for field, f in figures(final).items()} == {
        f["field"]: f["amount"] for f in EXPECTED["figures"]
    }
    assert all(f["status"] == "computed" and f["flags"] == [] for f in figures(final).values())


def test_clearing_is_refused_outside_draft_and_for_a_computed_figure(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: CLAUDE.md "Sign-off gates" (the version in review is
    immutable) and tests/m3_support.py item 7. Clearing a figure that is already computed is 422;
    once the return is in review, clearing an edited figure is 409; neither changes the version."""
    firm, return_id = india_draft(harness)
    version = get_return(harness, firm.preparer, return_id)["version"]
    r = edit(harness, firm.preparer, return_id, version, _clear(["3.1(e).taxable_value"]))
    assert r.status_code == 422, r.text[:300]
    both = [{"field": "3.1(e).taxable_value", "clear": True, "amount": "7000.00", "note": "x"}]
    assert edit(harness, firm.preparer, return_id, version, both).status_code == 422
    assert get_return(harness, firm.preparer, return_id)["version"] == version
    change = [{"field": "3.1(e).taxable_value", "amount": "7000.00", "note": "client correction"}]
    version = ok(edit(harness, firm.preparer, return_id, version, change), 200, "edit")["version"]
    run = dry_run(harness, firm.preparer, return_id, version)
    request_review(harness, firm.preparer, return_id, version, run["dry_run_id"])
    r = edit(harness, firm.preparer, return_id, version, _clear(["3.1(e).taxable_value"]))
    assert r.status_code == 409, r.text[:300]
    assert get_return(harness, firm.preparer, return_id)["version"] == version


# -- ISS-0135: the task that drafted the return ----------------------------------------------------


def test_a_return_names_the_task_that_drafted_it(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, with a second sales register that has another amount for one document. Source: tests/m3_support.py item 6,
    ``draft_task_id`` (ISS-0135); CLAUDE.md non-negotiable 4. Table 3.1 has no figure. The manager, who did not ask for the
    draft, opens the return and from it the task, which says what the registers disagree on. A second draft changes nothing, and the
    return names its task. An amount entered by hand leaves it, and so does the draft that is refused because of that
    amount. A return that an older Lodgr drafted, which did not keep the task, says null."""
    september = ("GSTR-3B", "2026-09-01", "2026-09-30")
    firm, _ = india_draft(harness)
    line = (
        b"240000.00,0.00,21600.00,21600.00,0.00,283200.00",
        b"250000.00,0.00,22500.00,22500.00,0.00,295000.00",
    )
    wrong = in_document(SALES_REGISTER).replace(*line)
    assert wrong != in_document(SALES_REGISTER)
    firm.files[upload_as(harness, firm.preparer, firm.client_id, "sales-again.csv", wrong)] = (
        "sales-again.csv"
    )
    harness.drain()

    first = request_draft(harness, firm.preparer, firm, *september)
    ret = get_return(harness, firm.manager, return_id_of(first))
    assert ret.get("draft_task_id") == first["id"]
    opened = task_as(harness, firm.manager, ret["draft_task_id"])
    cited = {
        firm.files[ref["document_id"]]
        for finding in opened["result"]["data"]["register_findings"]
        for ref in finding["lineage"]
    }
    assert cited == {SALES_REGISTER, "sales-again.csv"}

    second = request_draft(harness, firm.preparer, firm, *september)
    again = get_return(harness, firm.manager, ret["return_id"])
    assert (again["version"], again["draft_task_id"]) == (ret["version"], second["id"])
    by_hand = [{"field": "3.1(a).taxable_value", "amount": "1.00", "note": "As per books"}]
    edited = ok(edit(harness, firm.preparer, ret["return_id"], again["version"], by_hand), 200, "edit")
    refused = request_draft(harness, firm.preparer, firm, *september)
    assert refused["outcome"] == "refused", refused["summary"]
    now = get_return(harness, firm.manager, ret["return_id"])
    assert (edited["draft_task_id"], now["draft_task_id"]) == (second["id"], second["id"])

    upgraded_from_before_iss_0066(harness)
    assert get_return(harness, firm.manager, ret["return_id"]).get("draft_task_id", "no key") is None
