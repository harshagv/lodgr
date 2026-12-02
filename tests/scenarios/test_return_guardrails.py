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

from tests.acceptance_support import Harness
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    MONEY,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    approve,
    dry_run,
    edit,
    expected,
    figures,
    get_return,
    india_draft,
    ok,
    post,
    request_review,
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
    assert [f["code"] for f in fig["flags"]] == ["untraced"]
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
