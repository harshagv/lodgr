"""A GSTR-1 from its draft to the exported file: nothing by hand, dry run, review, approval by another person, export.

Decided by the user on 2027-01-02, with the rules of test_gstr1_draft_in.py, which has what they were shown. Asked "Accept the twelve GSTR-1
rules and the seven points, with 200 registers as the limit?", they answered: "Yes, accept all". Here are the rules on typing in by hand
(1, 3), on what the approver sees (2, 4) and on the export (5). One of the seven points is about the export: "The ZIP for GSTN's Windows
offline tool waits until somebody has imported the six example files on a Windows computer." So there is none yet. What is written below
in more detail than they were shown is Team 1's.

Golden: in-gstr1-2026-09 with notes. Sources: CLAUDE.md non-negotiables 1, 2 and 6 and "Human-in-the-loop and safety".

The rules (Team 1, 2027-01-01)
==============================

Items 5 to 11 of tests/m3_support.py hold for a GSTR-1 as they are: one return for each client and month, versions, who may do what,
four eyes, reopening, withdrawn documents, older computations, the audit log. This is what its rows bring with them:

1. **Nothing is entered by hand.** ``PATCH /api/returns/{id}`` of a GSTR-1 is **409** for whoever may edit returns, whatever it asks for, and
   changes nothing. The answer says what to do: correct the sales register, upload it again, withdraw the old one, draft again (in full, as
   every text that tells to upload a register again). A total that somebody typed would no longer be that of the rows, and a row that
   somebody typed has no line behind it.
2. **Rows are part of the version.** Another customer GSTIN in one row changes no total, and still is another version, which needs its own
   dry run and its own approval.
3. **An empty table stops the return.** It is not sent for review while a figure is unknown, as always, and no one can fill it in.
4. **Dry run.** ``export`` is the JSON export, with the rows. ``report`` has one key more, only for a GSTR-1: ``rows`` = ``{"before", "after",
   "added", "removed"}``, against the version exported last. ``before`` and ``after`` are how many rows there are; before the first export
   ``before`` is null. ``added`` and ``removed`` are the rows that only the new and only the old version has, as the export has them, in
   its order; a row that changed is in both. Before the first export both are empty: every row is new then, and the export shows them.
5. **Export.** ``json``: as for every form, and ``rows`` as in ``content``, each without its ``lineage``. ``csv``: the totals, as for every
   form.
"""

from __future__ import annotations

import csv
import io
import json

from tests.acceptance_support import Harness
from tests.gstr1_support import (
    ALL_FIELDS,
    FIRM,
    FIRM_2,
    REGISTER,
    WITH_NOTES,
    Filers,
    golden_draft,
    golden_register,
    register,
    sale,
)
from tests.m3_support import (
    audit_rows,
    canonical_bytes,
    dry_run,
    edit,
    exported_file,
    finish,
    get_return,
    ok,
    post,
    put_documents,
    reopen,
    says_how_to_withdraw,
    sha256_hex,
    take_step,
    to_approved,
    unknown_fields,
    withdraw_ok,
)


def test_from_the_draft_to_the_export_with_four_eyes(harness: Harness) -> None:
    """Golden: in-gstr1-2026-09 with notes. Items 4 and 5. The preparer drafts, runs a dry run and asks for review, cannot approve, a
    manager approves, and the file has every total and every row of the golden return, as the dry run showed it, byte for byte.
    It says that Lodgr submitted nothing. The CSV has the totals."""
    filers = Filers(harness)
    got = filers.draft({WITH_NOTES: golden_register(WITH_NOTES)})
    firm, return_id = got.firm, got.return_id
    shown = dry_run(harness, firm.preparer, return_id, got.ret["version"])
    rows = [
        {k: v for k, v in r.items() if k != "lineage"} for r in golden_draft("gstr1_draft_notes.json")["rows"]
    ]
    assert shown["report"]["rows"] == {"before": None, "after": len(rows), "added": [], "removed": []}
    assert shown["report"]["before"] == {"exported_version": None, "figures": None}

    content, approval = finish(harness, firm, return_id)
    exported = json.loads(content)
    assert content == canonical_bytes(shown["export"]) and sha256_hex(content) == shown["export_sha256"]
    assert approval["approved_by"]["user_id"] == firm.manager.user_id and approval["acknowledged_flags"] == []
    assert exported["rows"] == rows
    assert {f["field"]: f["amount"] for f in exported["figures"]} == {
        f["field"]: f["amount"] for f in golden_draft("gstr1_draft_notes.json")["figures"]
    }
    assert set(exported) == {
        "lodgr_export",
        "return_id",
        "version",
        "form",
        "jurisdiction",
        "registration_id",
        "period",
        "currency",
        "figures",
        "not_prepared",
        "rows",
        "submitted_to_portal",
        "notice",
    }
    assert (exported["form"], exported["version"], exported["submitted_to_portal"]) == (
        "GSTR-1",
        got.ret["version"],
        False,
    )
    assert exported["not_prepared"] == got.ret["content"]["not_prepared"]

    ret = get_return(harness, firm.manager, return_id)
    record = ok(
        take_step(harness, firm.manager, ret, ret["dry_runs"][-1]["dry_run_id"], format="csv"), 201, "CSV"
    )
    lines = list(
        csv.DictReader(io.StringIO(exported_file(harness, firm, return_id, record["export_id"]).decode()))
    )
    assert [(x["field"], x["amount"], x["status"]) for x in lines] == [
        (field, got.amounts[field], "computed") for field in ALL_FIELDS
    ]


def test_nothing_is_entered_by_hand(harness: Harness) -> None:
    """Item 1. Neither a known nor an unknown total can be set, and nothing can be cleared, by whoever may edit a return. The
    answer says how to correct it, and nothing has changed."""
    filers = Filers(harness)
    got = filers.lines(sale(FIRM, "A 1", "100.00", half="9.00"), sale("", "", "50.00", supply="Nil Rated"))
    assert got.empty_tables() == ["4A"]
    log = audit_rows(harness)
    typed = {"amount": "1.00", "note": "As per books"}
    for entry in (
        {"field": "4A.taxable_value", **typed},
        {"field": "8.nil_rated", **typed},
        {"field": "8.nil_rated", "clear": True},
        {"field": "rows", **typed},
    ):
        for actor in (got.firm.preparer, got.firm.partner):
            r = edit(harness, actor, got.return_id, got.ret["version"], [entry])
            assert r.status_code == 409, (entry, r.status_code, r.text)
            assert "draft" in r.json()["detail"]
            says_how_to_withdraw(r.json()["detail"])
    assert (
        edit(
            harness, got.firm.viewer, got.return_id, got.ret["version"], [{"field": "4A.cess", **typed}]
        ).status_code
        == 403
    )
    assert get_return(harness, got.firm.preparer, got.return_id) == got.ret
    assert audit_rows(harness) == log


def test_an_empty_table_stops_the_return_until_the_register_is_corrected(harness: Harness) -> None:
    """Items 1 and 3. A number with a space in it: 4A is empty, and the return is not sent for review. The register is corrected
    and uploaded, the old one withdrawn, the return drafted again; then it goes the whole way, and every sale is in it."""
    filers = Filers(harness)
    wrong = register(sale(FIRM, "A 1", "100.00", half="9.00"), sale(FIRM_2, "A/2", "200.00", half="18.00"))
    firm = filers.client({REGISTER: wrong})
    got = filers.drafted(firm, {})
    run = dry_run(harness, firm.preparer, got.return_id, got.ret["version"])
    asked = {"version": got.ret["version"], "dry_run_id": run["dry_run_id"]}
    refused = post(harness, firm.preparer, got.return_id, "request-review", asked)
    assert refused.status_code == 409 and "4A.taxable_value" in refused.json()["detail"]
    assert run["export"]["rows"] == [] and got.amounts["4A.taxable_value"] is None

    (old,) = firm.files
    put_documents(harness, firm, {"corrected.csv": wrong.replace(b"A 1", b"A/1")})
    withdraw_ok(harness, firm.manager, firm.client_id, old, "A number with a space")
    again = filers.drafted(firm, {})
    assert (again.return_id, unknown_fields(again.ret)) == (got.return_id, [])
    exported = json.loads(finish(harness, firm, got.return_id)[0])
    assert [r["document_number"] for r in exported["rows"]] == ["A/1", "A/2"]


def test_a_corrected_customer_is_another_version(harness: Harness) -> None:
    """Items 2 and 4. An exported GSTR-1 had a sale under the wrong firm, which would get the credit. Its register is corrected:
    no total of Table 4A changes, and still the approval counts no longer, and the dry run shows the one row that was and the
    one that is. A third version is compared with the exported one too, and not with the second, which never left Lodgr."""
    filers = Filers(harness)
    lines = [sale(FIRM, "A/1", "100.00", half="9.00"), sale(FIRM, "A/2", "200.00", half="18.00")]
    firm = filers.client({REGISTER: register(*lines)})
    first = filers.drafted(firm, {})
    finish(harness, firm, first.return_id)
    same = dry_run(harness, firm.preparer, first.return_id, first.ret["version"])["report"]
    assert (same["changes"], same["rows"]) == ([], {"before": 2, "after": 2, "added": [], "removed": []})

    (old,) = firm.files
    withdraw_ok(harness, firm.manager, firm.client_id, old, "A/2 was sold to another firm")
    ok(reopen(harness, firm.manager, first.return_id), 200, "reopen")
    corrected = register(
        lines[0],
        sale(FIRM_2, "A/2", "200.00", half="18.00"),
        sale(FIRM_2, "A/3", "1.00", half="0.00", supply="Exempted"),
    )
    put_documents(harness, firm, {"corrected.csv": corrected})
    second = filers.drafted(firm, {})
    assert second.return_id == first.return_id and second.ret["version"] != first.ret["version"]
    assert [a["status"] for a in second.ret["approvals"]] == ["invalidated"]
    assert {f: a for f, a in second.amounts.items() if a != first.amounts[f]} == {"8.exempted": "1.00"}

    report = dry_run(harness, firm.preparer, second.return_id, second.ret["version"])["report"]
    assert report["changes"] == [{"field": "8.exempted", "before": "0.00", "after": "1.00"}]
    one, two = report["rows"]["removed"], report["rows"]["added"]
    assert (report["rows"]["before"], report["rows"]["after"]) == (2, 3)
    assert [(r["document_number"], r["customer_gstin"]) for r in one] == [("A/2", FIRM)]
    assert [(r["table"], r["document_number"], r["customer_gstin"]) for r in two] == [
        ("4A", "A/2", FIRM_2),
        ("8B", None, None),
    ]
    assert all("lineage" not in r for r in (*one, *two))

    put_documents(harness, firm, {"more.csv": register(sale(FIRM, "A/4", "10.00", half="0.90"))})
    third = filers.drafted(firm, {})
    rows = dry_run(harness, firm.preparer, third.return_id, third.ret["version"])["report"]["rows"]
    assert (rows["before"], rows["after"], len(rows["removed"]), len(rows["added"])) == (2, 4, 1, 3)


def test_an_approved_return_whose_register_is_withdrawn(harness: Harness) -> None:
    """tests/m3_support.py item 10 holds for a GSTR-1: once the register behind it is withdrawn, an approved return is not exported, as
    JSON or as CSV."""
    got = Filers(harness).draft({REGISTER: golden_register(REGISTER)})
    firm = got.firm
    _, run_id, _ = to_approved(harness, firm, got.return_id)
    (used,) = firm.files
    withdraw_ok(harness, firm.manager, firm.client_id, used, "Not the final register")
    ret = get_return(harness, firm.manager, got.return_id)
    for fmt in ("json", "csv"):
        r = take_step(harness, firm.manager, ret, run_id, format=fmt)
        assert r.status_code == 409 and used in r.json()["detail"], (fmt, r.status_code, r.text)
    assert get_return(harness, firm.manager, got.return_id)["exports"] == []
