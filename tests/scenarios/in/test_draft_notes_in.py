"""A GSTR-3B draft says what the ITC match behind Table 4(A)(5) noted (ISS-0106).

The user on document numbers in upper and lower case, 2026-12-31: "Yes one document, but add a note in the findings
report <or other relevant place/section>" (ISS-0069). The findings report has the note; whoever reviews or approves the
return sees the return. CLAUDE.md "Human-in-the-loop and safety" (a qualified accountant reviews and signs) and
non-negotiable 5. The rule is ``notes`` in tests/m3_support.py, item 6. No figure, version or flag changes.
The drafts here have one sales register, so all their notes are about Table 4(A)(5); those about Table 3.1 have their case
in tests/scenarios/in/test_sales_registers_in.py (ISS-0105), and the notes on an invoice that the books and GSTR-2B have in different
months in tests/scenarios/in/test_late_invoice_in.py.
Golden: in-gstr3b-2026-09, in-reco-2026q2 (README sections 3c, 4a, 4d and 4l), au-bas-2026q1.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden, upgraded_from_before_iss_0106
from tests.m2_support import document_bytes
from tests.m3_support import (
    AU_DATASET,
    GSTR2B,
    IN_DATASET,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    September,
    approve,
    australia_draft,
    but_later,
    but_made_from,
    canonical_bytes,
    edit,
    expected,
    export,
    exported_file,
    figures,
    flagged_fields,
    get_return,
    in_document,
    lineage_name,
    ok,
    reconciled,
    reopen,
    request_draft,
    request_review,
    sha256_hex,
    sorted_refs,
)
from tests.m3_support import dry_run as make_dry_run

GOLDEN_FIGURES = {f["field"]: f["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
ITC = [f"4(A)(5).{column}" for column in ("integrated_tax", "central_tax", "state_ut_tax", "cess")]
BOOKS = in_document(PURCHASE_REGISTER)
assert BOOKS.count(b"SS/CN/0032") == 1 and BOOKS.count(b"YD/26/3344") == 1
FILES = {
    SALES_REGISTER: in_document(SALES_REGISTER),
    GSTR2B: in_document(GSTR2B),
    "reverse-charge.json": document_bytes("in-reco-2026q2", "gstr2b_092026_reverse_charge.json"),
    "books.csv": BOOKS,
    "books-again.csv": BOOKS.replace(b"\n", b"\r\n"),
    "small.csv": BOOKS.replace(b"SS/CN/0032", b"ss/cn/0032"),
    "small-again.csv": BOOKS.replace(b"SS/CN/0032", b"ss/cn/0032").replace(b"\n", b"\r\n"),
    "one-less.csv": b"".join(line for line in BOOKS.splitlines(keepends=True) if b"YD/26/3344" not in line),
}
SALES_AND_2B = [SALES_REGISTER, GSTR2B]
REPEATED, WRITTEN = "repeated_documents", "number_written_differently"


def _codes(ret: dict[str, Any]) -> list[str]:
    """The codes of the notes, each note checked to be complete and about Table 4(A)(5)."""
    assert "notes" in ret, "the return has no place for a note (tests/m3_support.py item 6, notes)"
    assert isinstance(ret["notes"], list), f"notes must be a list after a draft; got {ret['notes']!r}"
    for note in ret["notes"]:
        assert set(note) == {"code", "message", "fields", "lineage"}, note
        assert note["message"].strip() and note["fields"] == ITC and note["lineage"], note
    return sorted(note["code"] for note in ret["notes"])


def _matched(september: September) -> dict[str, Any]:
    return reconciled(september.h, september.firm, "gstr2b_itc", ("2026-09-01", "2026-09-30"))["result"][
        "data"
    ]


def test_draft_says_what_its_match_noted(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README sections 4a and 4l. The books have the credit note as ss/cn/0032, and the register
    was uploaded twice. The draft has the golden figures and no flag, and two notes: the match's own findings, with the
    lines and documents that they cite. The one on the number says how many documents and what was ignored. Whoever
    may read the return sees them. Source: the user's decision of 2026-12-31 (ISS-0069)."""
    september = September(harness, FILES, [*SALES_AND_2B, "small.csv", "small-again.csv"])
    ret = september.draft([])
    assert {field: f["amount"] for field, f in figures(ret).items()} == GOLDEN_FIGURES
    assert flagged_fields(ret) == []
    assert _codes(ret) == [WRITTEN, REPEATED]

    files = {document_id: name for name, document_id in september.ids.items()}
    cited = {n["code"]: sorted_refs([lineage_name(x, files) for x in n["lineage"]]) for n in ret["notes"]}
    lines = [{"file": "small-again.csv", "locator": f"line:{n}"} for n in range(2, 9)]
    written = [{"file": name, "locator": "line:6"} for name in ("small.csv", "small-again.csv")]
    written.append({"file": GSTR2B, "locator": "/data/docdata/cdnr/0/nt/0"})
    assert cited == {REPEATED: sorted_refs(lines), WRITTEN: sorted_refs(written)}
    assert {f["finding"] for f in _matched(september)["register_findings"]} == set(cited)

    [message] = [n["message"] for n in ret["notes"] if n["code"] == WRITTEN]
    assert "lower case" in message and "1" in message, message
    assert get_return(harness, september.firm.viewer, ret["return_id"]) == ret


def test_notes_are_no_part_of_what_is_signed_and_stay_until_a_redraft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: CLAUDE.md "Sign-off gates" (an approval names the exact version) and "Redrafting
    over hand edits". A return with a note goes the whole way. The note is in every answer and always the same: after an
    edit of a figure it is about, a clear, the request for review, the export and the reopening. The version hashes
    ``content`` alone, the approver has nothing to acknowledge, and neither the dry run nor the exported file has the
    note."""
    september = September(harness, FILES, [*SALES_AND_2B, "small.csv"])
    firm, ret = september.firm, september.draft([])
    note = ret["notes"] if _codes(ret) == [WRITTEN] else None
    assert note
    shown = [ret, september.enter(ITC[:1]), september.clear(ITC[:1])]
    assert shown[-1]["version"] == ret["version"] == sha256_hex(canonical_bytes(ret["content"]))
    assert note[0]["message"] not in canonical_bytes(ret["content"]).decode()

    return_id, version = ret["return_id"], ret["version"]
    run = make_dry_run(harness, firm.preparer, return_id, version)
    assert "notes" not in run["export"] and WRITTEN not in str(run)
    shown.append(request_review(harness, firm.preparer, return_id, version, run["dry_run_id"]))
    ok(approve(harness, firm.manager, return_id, version, []), 201, "approve with nothing to acknowledge")
    record = ok(export(harness, firm.manager, return_id, version, run["dry_run_id"]), 201, "export")
    assert WRITTEN.encode() not in exported_file(harness, firm, return_id, record["export_id"])
    shown.append(get_return(harness, firm.partner, return_id))
    shown.append(ok(reopen(harness, firm.preparer, return_id), 200, "reopen"))
    assert [r["state"] for r in shown] == ["draft"] * 3 + ["in_review", "exported", "draft"]
    assert [r.get("notes") for r in shown] == [note] * len(shown)


def test_notes_are_those_of_the_last_draft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, in-reco-2026q2 README section 4a. The register is uploaded again, and later that upload
    is withdrawn. All three drafts are the very same version, because the first upload is the one that is cited. Only the
    second has the note. Neither the upload nor the withdrawal changes it before the return is drafted again, and a
    redraft that is refused (a figure is set by hand) does not either. Source: tests/m3_support.py item 6."""
    september = September(harness, FILES, [*SALES_AND_2B, "books.csv"])
    first = september.draft([])
    assert _codes(first) == []
    september.upload(["books-again.csv"])
    assert _codes(september.now()) == []
    second = september.draft([])
    assert (second["version"], _codes(second)) == (first["version"], [REPEATED])

    september.withdraw(["books-again.csv"])
    september.enter(ITC[:1])
    task = request_draft(
        harness, september.firm.preparer, september.firm, "GSTR-3B", "2026-09-01", "2026-09-30"
    )
    assert task["outcome"] == "refused"
    assert _codes(september.clear(ITC[:1])) == [REPEATED]
    third = september.draft([])
    assert (third["version"], _codes(third)) == (first["version"], [])


@pytest.mark.parametrize(
    ("files", "missing", "codes"),
    [
        (["reverse-charge.json", "books.csv", "books-again.csv"], ["ruling.gstr2b_reverse_charge"], [REPEATED]),
        ([GSTR2B, "books.csv", "one-less.csv"], ["books.csv", "one-less.csv"], []),
    ],
    ids=["awaiting-a-ruling", "registers-disagree"],
)  # fmt: skip
def test_a_note_is_never_why_a_figure_is_unknown(
    harness: Harness, files: list[str], missing: list[str], codes: list[str]
) -> None:
    """Golden: in-reco-2026q2 README sections 3c, 4a and 4d. Table 4(A)(5) is unknown both times. With a reverse-charge
    invoice in GSTR-2B the match is made all the same, and the preparer works from it: its note is there, and
    ``missing`` has the ruling. Where two registers disagree there is no match and no note, and ``missing`` names them.
    Source: CLAUDE.md non-negotiable 5."""
    ret = September(harness, FILES, [SALES_REGISTER, *files]).draft(missing)
    assert _codes(ret) == codes


def test_a_draft_from_before_notes_were_kept_says_so(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: CLAUDE.md non-negotiable 5. An older installation counted a register once and kept
    no note. After the upgrade ``notes`` is null, also after an edit: whether there was something to say is not known. An
    empty list would claim that there was nothing. Drafted again, the return is the same version and has its note."""
    september = September(harness, FILES, [*SALES_AND_2B, "books.csv", "books-again.csv"])
    before = september.draft([])
    assert _codes(before) == [REPEATED]
    upgraded_from_before_iss_0106(harness)
    after = september.now()
    assert but_made_from(but_later(after)) == but_made_from(but_later(before)) | {"notes": None}
    entry = [{"field": ITC[0], "amount": "1.00", "note": "As per books"}]
    answer = edit(harness, september.firm.preparer, after["return_id"], after["version"], entry)
    assert ok(answer, 200, "edit")["notes"] is None
    september.clear(ITC[:1])
    again = september.draft([])
    assert (again["version"], again["notes"]) == (before["version"], before["notes"])


def test_a_bas_has_no_notes(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-bas-2026q1. Source: tests/m3_support.py item 6. The key is there for every form: a BAS has nothing to
    note today, and its list is empty, not null."""
    h = harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_DATASET) / "sim"))
    firm, return_id = australia_draft(h)
    assert _codes(get_return(h, firm.preparer, return_id)) == []
