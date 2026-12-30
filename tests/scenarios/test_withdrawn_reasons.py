"""Which withdrawn documents a return is still flagged for after figures were entered by hand (ISS-0065).

The rule is item 6 of tests/scenarios/test_document_withdrawal.py, "Figures the document had only made unknown" and
"Figure by figure". The source of every test here is the user's decision 7 of 2026-12-23 (ISS-0062): where the document
gave no figure and was only the reason some were unknown, entering those by hand lifts the refusal; where it gave any
figure, only a redraft does. Also CLAUDE.md non-negotiable 5 and "Redrafting over hand edits".
Golden: in-gstr3b-2026-09, in-reco-2026q2 (README section 3c: the reverse-charge invoice).

A BAS has no test here: no upload gives it a figure or is why one is unknown (item 6; that an upload does not block one is in
test_document_the_return_did_not_use_blocks_nothing, tests/scenarios/test_flagged_return_refusals.py).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any

import pytest

from tests.acceptance_support import Harness, upgraded_from_before_iss_0065
from tests.m2_support import document_bytes
from tests.m3_support import (
    GSTR2B,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    September,
    bring_to,
    but_notes,
    edit,
    export_again,
    exported_files,
    figures,
    finish,
    get_return,
    in_document,
    nil_gstr2b,
    ok,
    older_gstr2b,
    put_documents,
    request_draft,
    return_id_of,
    take_step,
    task_as,
    unknown_fields,
    withdraw_ok,
    withdrawn_ids,
)

_SALES, _BOOKS = in_document(SALES_REGISTER), in_document(PURCHASE_REGISTER)
_LINES = _SALES.splitlines(keepends=True)
assert b"-10-2026," in _LINES[-1]
_CREDIT_NOTE = _LINES[1].replace(b",Invoice,", b",Credit Note,")
FILES = {
    "sales.csv": _SALES,
    "wrong-sales.csv": _SALES.replace(b"240000.00", b"204000.00"),
    "books.csv": _BOOKS,
    # Purchase registers that disagree with the right one and with each other, by the amount of one invoice.
    "wrong-books.csv": _BOOKS.replace(b"250000.00,45000.00", b"25000.00,4500.00"),
    "wrong-books-again.csv": _BOOKS.replace(b"250000.00,45000.00", b"25000.00,4500.00"),
    "third-books.csv": _BOOKS.replace(b"250000.00,45000.00", b"260000.00,46800.00"),
    "fourth-books.csv": _BOOKS.replace(b"250000.00,45000.00", b"270000.00,48600.00"),
    "fourth-books-again.csv": _BOOKS.replace(b"250000.00,45000.00", b"270000.00,48600.00"),
    "2b.json": in_document(GSTR2B),
    "older-2b.json": older_gstr2b(),
    "nil-2b.json": nil_gstr2b(),
    "rcm-books.csv": document_bytes("in-reco-2026q2", "purchase_register_2026-09_reverse_charge.csv"),
    "rcm-2b.json": document_bytes("in-reco-2026q2", "gstr2b_092026_reverse_charge.json"),
    "only-a-credit-note.csv": _LINES[0] + _CREDIT_NOTE,
}
SALES, ITC = "3.1", "4(A)(5)"  # the tables, by how their fields begin
TWO_SALES, TWO_BOOKS = ["sales.csv", "wrong-sales.csv"], ["books.csv", "wrong-books.csv"]
TWICE = ["wrong-books.csv", "wrong-books-again.csv"]
RULING = "ruling.gstr2b_reverse_charge"


@dataclass(frozen=True)
class Case:
    """A draft of September from ``files``, some of which are withdrawn after it: what it lacks, and for each table that is
    unknown the withdrawn files that are why."""

    files: list[str]
    withdrawn: list[str]
    missing: list[str]
    reasons: dict[str, list[str]] = field(default_factory=dict)


def _twice(withdrawn: list[str]) -> Case:
    """Case a: the wrong purchase register was uploaded two times."""
    files = ["sales.csv", "books.csv", *TWICE, "2b.json"]
    return Case(files, withdrawn, TWO_BOOKS, {ITC: withdrawn})


def _ruling(withdrawn: list[str]) -> Case:
    """Case d: a reverse-charge invoice in the GSTR-2B awaits a CA's ruling."""
    return Case(["sales.csv", "rcm-books.csv", "rcm-2b.json"], withdrawn, [RULING], {ITC: withdrawn})


CASES = {
    "uploaded-twice-first-withdrawn": _twice(TWICE[:1]),
    "uploaded-twice-second-withdrawn": _twice(TWICE[1:]),
    "uploaded-twice-both-withdrawn": _twice(TWICE),
    # Case c: something else is missing too.
    "no-gstr2b-either": Case(
        [*TWO_SALES, "books.csv"],
        ["wrong-sales.csv"],
        [*TWO_SALES, "document.gstr2b"],
        {SALES: ["wrong-sales.csv"], ITC: []},
    ),
    "a-document-for-each-table": Case(
        [*TWO_SALES, "books.csv", "older-2b.json", "2b.json"],
        ["wrong-sales.csv", "older-2b.json"],
        [*TWO_SALES, "older-2b.json", "2b.json"],
        {SALES: ["wrong-sales.csv"], ITC: ["older-2b.json"]},
    ),
    "ruling-gstr2b-withdrawn": _ruling(["rcm-2b.json"]),
    "ruling-register-withdrawn": _ruling(["rcm-books.csv"]),
    "ruling-both-withdrawn": _ruling(["rcm-books.csv", "rcm-2b.json"]),
    "ruling-and-no-register": Case(
        ["sales.csv", "rcm-2b.json"],
        ["rcm-2b.json"],
        ["document.purchase_register", RULING],
        {ITC: ["rcm-2b.json"]},
    ),
}


def _table(ret: dict[str, Any], table: str) -> list[str]:
    return [name for name in figures(ret) if name.startswith(table)]


def _review_is_refused(september: September, documents: list[str], unknown: list[str]) -> None:
    """409: for ``documents`` and no other file; when there are none for the ``unknown`` figures, naming no file."""
    ret = september.now()
    run_id = bring_to(september.h, september.firm, september.return_id, "draft")
    answer = take_step(september.h, september.firm.partner2, ret, run_id)
    assert answer.status_code == 409, answer.text[:300]
    assert [name for name, i in september.ids.items() if i in answer.text] == documents
    assert ("redraft" in answer.json()["detail"].lower()) == bool(documents)
    if not documents:
        assert [name for name in unknown if name not in answer.text] == []


# -- 1. each document counts for its own figures ---------------------------------------------------


@pytest.mark.parametrize("case", list(CASES))
def test_entering_what_a_document_left_unknown_lifts_the_flag(harness: Harness, case: str) -> None:
    """Golden: in-gstr3b-2026-09, in-reco-2026q2. Source: decision 7; item 6 ("Each withdrawn document counts for
    itself"). September is drafted and documents that gave none of its figures are withdrawn: the return is flagged for
    each. A document is named until the last figure it left unknown is entered, whatever else is unknown, and again
    once one of those is cleared, with no other document. While a figure is unknown the return lacks all that its draft
    lacked, and review is refused, for the documents if there are any. With all entered it goes through to export with
    those amounts, each red-flagged and acknowledged. The draft's task, a past result, still names every document."""
    said = CASES[case]
    september = September(harness, FILES, said.files)
    drafted = september.draft(said.missing)
    tables = {table: _table(drafted, table) for table in said.reasons}
    assert unknown_fields(drafted) == [name for fields in tables.values() for name in fields]
    september.withdraw(said.withdrawn)
    ret = september.now()
    september.says(ret, said.missing, said.withdrawn)
    assert ret | {"withdrawn_documents": []} == drafted, "a withdrawal changes nothing but the flag"

    left = list(said.withdrawn)
    for table, reasons in said.reasons.items():
        *some, last = tables[table]
        september.says(september.enter(some), said.missing, left)
        _review_is_refused(september, left, [last])
        left = [name for name in left if name not in reasons]
        entered = september.enter([last])
        unknown = unknown_fields(entered)
        september.says(entered, said.missing if unknown else [], left)
        if unknown:
            _review_is_refused(september, left, unknown)
    assert left == []

    for table, reasons in said.reasons.items():
        one = tables[table][1]
        september.says(september.clear([one]), said.missing, reasons)
        _review_is_refused(september, reasons, [one])
        september.says(september.enter([one]), [], [])
    by_hand = sorted(name for fields in tables.values() for name in fields)
    file, approval = finish(harness, september.firm, september.return_id)
    assert approval["acknowledged_flags"] == by_hand
    amounts = {f["field"]: f["amount"] for f in json.loads(file)["figures"]}
    assert amounts == {name: f["amount"] for name, f in figures(drafted).items()} | dict.fromkeys(
        by_hand, "1.00"
    )
    task = task_as(harness, september.firm.preparer, september.task_id)
    assert withdrawn_ids(task) == [september.ids[name] for name in said.withdrawn]


@pytest.mark.parametrize("case", ["uploaded-twice", "ruling"])
def test_an_export_is_not_flagged_for_what_was_only_a_reason(harness: Harness, case: str) -> None:
    """Golden: in-gstr3b-2026-09, in-reco-2026q2. Sources: decisions 6 and 7; items 5 and 6 of the contract (an export record
    is flagged for what the version exported used). The figures were entered by hand and the return was exported
    before the documents that had left them unknown are withdrawn. Neither the return nor the export is flagged,
    and it is exported again. The sales register gave Table 3.1: withdrawn too, it flags both, and stops the next
    export. The files stay as they were."""
    said = _twice(TWICE) if case == "uploaded-twice" else _ruling(["rcm-books.csv", "rcm-2b.json"])
    september = September(harness, FILES, said.files)
    september.enter(unknown_fields(september.draft(said.missing)))
    finish(harness, september.firm, september.return_id)
    before = september.now()
    september.withdraw(said.withdrawn)
    assert september.now() == before
    export_again(harness, september.firm, september.return_id)

    files = exported_files(harness, september.firm, september.now())
    september.withdraw(["sales.csv"])
    ret = september.now()
    gone = [september.ids["sales.csv"]]
    assert [withdrawn_ids(body) for body in (ret, *ret["exports"])] == [gone] * 4
    refused = take_step(harness, september.firm.partner2, ret, ret["dry_runs"][-1]["dry_run_id"])
    assert refused.status_code == 409 and gone[0] in refused.text
    assert [name for name in said.withdrawn if september.ids[name] in refused.text] == []
    assert exported_files(harness, september.firm, ret) == files


# -- 2. a document that gave a figure stays --------------------------------------------------------

BESIDE = {
    # the draft, with the file that gave a figure withdrawn as well
    "uploaded-twice": (_twice(TWICE), "sales.csv"),
    "ruling": (_ruling(["rcm-books.csv", "rcm-2b.json"]), "sales.csv"),
    "nothing-to-cite": (
        Case([*TWO_SALES, "books.csv", "nil-2b.json"], ["wrong-sales.csv"], TWO_SALES, {SALES: ["wrong-sales.csv"]}),
        "nil-2b.json",
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", list(BESIDE))
def test_a_document_that_gave_a_figure_stays_beside_those_that_gave_none(harness: Harness, case: str) -> None:
    """Golden: in-gstr3b-2026-09, in-reco-2026q2. Source: decision 7 ("When the document gave any figure, only a
    redraft lifts it"). One more document is withdrawn, which gave the other table: the sales register, or a GSTR-2B with
    nothing in it, whose 0.00 cites no line. With all unknown figures entered it alone is named, also after its own
    figures were set by hand. With one of its figures cleared nothing changes; with an unknown one cleared, what left that unknown is
    back beside it. A redraft from what is there then uses none of them."""
    said, source = BESIDE[case]
    september = September(harness, FILES, said.files)
    drafted = september.draft(said.missing)
    [reasons] = said.reasons.values()
    gone = [name for name in said.files if name in (*reasons, source)]
    september.withdraw(gone)
    september.says(september.now(), said.missing, gone)
    unknown = unknown_fields(drafted)
    given = [name for name in figures(drafted) if name not in unknown]  # the other table, all of it
    if source == "nil-2b.json":
        assert [(figures(drafted)[name]["amount"], figures(drafted)[name]["lineage"]) for name in given] == [("0.00", [])] * 4  # fmt: skip

    september.says(september.enter(unknown), [], [source])
    _review_is_refused(september, [source], [])
    september.says(september.enter(given), [], [source])
    _review_is_refused(september, [source], [])
    september.says(september.clear(given[:1]), [], [source])
    september.says(september.clear(unknown[:1]), said.missing, gone)
    cleared = september.clear([*given[1:], *unknown[1:]])
    september.says(cleared, said.missing, gone)
    assert cleared["version"] == drafted["version"]

    september.upload([source])
    request_draft(harness, september.firm.preparer, september.firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    assert withdrawn_ids(september.now()) == []


def test_a_document_that_gave_one_figure_and_left_another_unknown_stays(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: decision 7. A sales register with nothing but a credit note: why Table 3.1(a) is unknown
    (until ISS-0038 is built, when that entry becomes an edit), while 3.1(b), (c) and (e) are 0.00 because of it, with
    no line to cite. Two GSTR-2Bs leave 4(A)(5) unknown as well. The register and the older GSTR-2B are withdrawn.
    With 4(A)(5) entered the GSTR-2B is no longer named, whatever else is unknown. The register is, also after every
    figure of the return was set by hand."""
    files = ["only-a-credit-note.csv", "books.csv", "older-2b.json", "2b.json"]
    september = September(harness, FILES, files)
    period = ("2026-09-01", "2026-09-30")
    task = request_draft(harness, september.firm.preparer, september.firm, "GSTR-3B", *period)
    september.return_id = return_id_of(task)
    ret = september.now()
    zero = [name for name in figures(ret) if name.startswith(("3.1(b)", "3.1(c)", "3.1(e)"))]
    assert [(figures(ret)[name]["amount"], figures(ret)[name]["lineage"]) for name in zero] == [
        ("0.00", [])
    ] * 15
    register, older = (september.ids[name] for name in (files[0], files[2]))
    september.withdraw([files[0], files[2]])
    assert withdrawn_ids(september.now()) == [register, older]
    itc = _table(ret, ITC)
    assert withdrawn_ids(september.enter(itc)) == [register]
    assert withdrawn_ids(september.enter([name for name in figures(ret) if name not in itc])) == [register]
    _review_is_refused(september, [files[0]], [])
    assert withdrawn_ids(september.clear(itc[:1])) == [register, older]


# -- 3. the last draft of this return decides ------------------------------------------------------


def test_a_redraft_in_between_has_reasons_of_its_own(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decision 7; item 6 (the last draft decides). Two purchase registers disagree and
    figures are entered and cleared. All uploads are withdrawn, two others disagree, and the redraft gives the very same
    version. From then on only those two can flag it: the one withdrawn is named until all four figures are entered,
    and again once one is cleared."""
    september = September(harness, FILES, ["sales.csv", "books.csv", *TWICE, "2b.json"])
    first = september.draft(TWO_BOOKS)
    unknown = unknown_fields(first)
    september.enter(unknown)
    september.clear(unknown)
    september.withdraw(["books.csv", *TWICE])
    september.upload(["third-books.csv", "fourth-books.csv"])
    two = ["third-books.csv", "fourth-books.csv"]
    assert september.draft(two)["version"] == first["version"]
    gone = ["fourth-books.csv"]
    september.withdraw(gone)
    september.says(september.now(), two, gone)
    september.says(september.enter(unknown[:3]), two, gone)
    september.says(september.enter(unknown[3:]), [], [])
    september.says(september.clear(unknown[1:2]), two, gone)


def test_a_reason_that_became_a_source_stays(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: decision 7. Two GSTR-2Bs of September differ, one with nothing in it, and both are only a
    reason. The other one is withdrawn and the redraft takes Table 4(A)(5) from the empty one: 0.00, with no line to cite.
    That one is withdrawn as well. It gave figures now, so entering all of them by hand does not lift it."""
    two = ["2b.json", "nil-2b.json"]
    september = September(harness, FILES, ["sales.csv", "books.csv", *two])
    unknown = unknown_fields(september.draft(two))
    september.withdraw(["2b.json"])
    september.says(september.now(), two, ["2b.json"])
    given = figures(september.draft([]))
    assert [(given[name]["amount"], given[name]["lineage"]) for name in unknown] == [("0.00", [])] * 4
    september.withdraw(["nil-2b.json"])
    for fields in (unknown[:1], unknown[1:]):
        september.says(september.enter(fields), [], ["nil-2b.json"])
    _review_is_refused(september, ["nil-2b.json"], [])


@pytest.mark.parametrize("other", ["another-month", "another-client"])
def test_what_lifts_it_for_one_return_does_not_for_another(harness: Harness, other: str) -> None:
    """Golden: in-gstr3b-2026-09. Sources: decision 7; item 6 (each return's own version). A purchase register disagrees with
    the right one for September, so there it is only a reason. It is also the only one with an invoice of October; or another
    client has the same file as its only one. That other GSTR-2B has nothing in it: Table 4(A)(5) is 0.00 because of both
    files, and cites neither. The register is withdrawn and every figure of both returns set by hand. September is not
    flagged any more, the other return is."""
    wrong = FILES["wrong-books.csv"] + _BOOKS.splitlines(keepends=True)[1].replace(
        b"SS/26-27/0451,05-09-2026", b"SS/26-27/0502,05-10-2026"
    )
    september = September(harness, FILES | {"wrong-books.csv": wrong}, ["sales.csv", *TWO_BOOKS, "2b.json"])
    september.draft(TWO_BOOKS)
    firm, period = september.firm, ("2026-10-01", "2026-10-31")
    here = theirs = september.ids["wrong-books.csv"]
    nil = json.loads(nil_gstr2b())
    nil["data"]["rtnprd"] = "102026"
    if other == "another-client":
        gstin = "29ZZZCT7007G1ZL"  # synthetic: a customer in the golden sales register
        harness.seed_client(firm.tenant_id, "in-ret-tunga", "ZZZ Tungabhadra Builders", "in", gstin)
        firm, period = replace(firm, client_id="in-ret-tunga"), ("2026-09-01", "2026-09-30")
        [theirs] = put_documents(harness, firm, {"wrong-books.csv": wrong}).values()
        nil["data"] |= {"rtnprd": "092026", "gstin": gstin}
    put_documents(harness, firm, {"nil.json": json.dumps(nil).encode()})
    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", *period)
    drafted = get_return(harness, firm.preparer, return_id_of(task))
    assert drafted["return_id"] != september.return_id
    given = [f for name, f in figures(drafted).items() if name.startswith(ITC)]
    assert [(f["amount"], f["lineage"]) for f in given] == [("0.00", [])] * 4
    for client_id, document_id in {september.firm.client_id: here, firm.client_id: theirs}.items():
        withdraw_ok(harness, firm.manager, client_id, document_id, "Not the right one")

    def enter_all(return_id: str) -> dict[str, Any]:
        ret = get_return(harness, firm.preparer, return_id)
        entries = [{"field": name, "amount": "1.00", "note": "As per books"} for name in figures(ret)]
        return ok(edit(harness, firm.preparer, return_id, ret["version"], entries), 200, "enter by hand")

    assert withdrawn_ids(enter_all(september.return_id)) == []
    assert withdrawn_ids(enter_all(drafted["return_id"])) == [theirs]
    assert withdrawn_ids(september.now()) == []


# -- 4. drafted before this was recorded -----------------------------------------------------------


def _drafted_before(
    h: Harness, files: list[str], missing: list[str], gone: list[str]
) -> tuple[September, list[str]]:
    """An older installation drafted September from ``files``, lacking ``missing``, and ``gone`` were withdrawn; then the
    upgrade, which changes nothing about it. The return and its unknown fields."""
    september = September(h, FILES, files)
    unknown = unknown_fields(september.draft(missing))
    september.withdraw(gone)
    before = september.now()
    upgraded_from_before_iss_0065(h)
    assert but_notes(september.now()) == but_notes(before)
    september.says(before, missing, gone)
    return september, unknown


def test_a_return_drafted_before_the_record_keeps_its_flag(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: item 6 (too long in doubt, never too short). An older installation did not record
    which figures a document was a reason for. After the upgrade its return is flagged as it always was: with every figure
    entered it still names the upload that ``missing`` does not, with one cleared both, and the sales register, withdrawn
    later, whatever is set by hand."""
    files = ["sales.csv", "books.csv", *TWICE, "2b.json"]
    september, unknown = _drafted_before(harness, files, TWO_BOOKS, TWICE)
    september.says(september.enter(unknown[:3]), TWO_BOOKS, TWICE)
    september.says(september.enter(unknown[3:]), [], TWICE[1:])
    september.withdraw(["sales.csv"])
    september.says(september.now(), [], ["sales.csv", *TWICE[1:]])
    september.says(september.enter(_table(september.now(), SALES)), [], ["sales.csv", *TWICE[1:]])
    _review_is_refused(september, ["sales.csv", *TWICE[1:]], [])
    september.says(september.clear(unknown[:1]), TWO_BOOKS, ["sales.csv", *TWICE])


def test_an_uncited_source_from_before_the_record_stays(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: item 6 (too long in doubt, never too short). As above, where the withdrawn documents are
    one of two sales registers that disagree and the empty GSTR-2B that gave 4(A)(5) its 0.00. With every figure set by
    hand the first is lifted, because ``missing`` names it; the second never is, though nothing cites it."""
    files, gone = [*TWO_SALES, "books.csv", "nil-2b.json"], ["wrong-sales.csv", "nil-2b.json"]
    september, unknown = _drafted_before(harness, files, TWO_SALES, gone)
    itc = _table(september.now(), ITC)
    september.says(september.enter(itc), TWO_SALES, gone)
    september.says(september.enter(unknown), [], gone[1:])
    _review_is_refused(september, gone[1:], [])
    september.says(september.clear(itc), [], gone[1:])


def test_a_redraft_after_the_upgrade_has_the_record(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: decision 7. The return of an older installation is drafted again after the upgrade, from
    a pair of purchase registers of which the wrong one was again uploaded two times. It gives the same version. Now
    both uploads are only a reason, and entering the four figures lifts them."""
    september, unknown = _drafted_before(
        harness, ["sales.csv", "books.csv", *TWICE, "2b.json"], TWO_BOOKS, TWICE
    )
    fourth = ["fourth-books.csv", "fourth-books-again.csv"]
    september.upload(fourth)
    september.draft(["books.csv", "fourth-books.csv"])
    september.withdraw(fourth)
    september.says(september.now(), ["books.csv", "fourth-books.csv"], fourth)
    september.says(september.enter(unknown), [], [])
    september.says(september.clear(unknown[:1]), ["books.csv", "fourth-books.csv"], fourth)
    september.enter(unknown[:1])
    finish(harness, september.firm, september.return_id)
