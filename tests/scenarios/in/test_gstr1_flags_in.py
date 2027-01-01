"""A GSTR-1 says of the client's files what the GSTR-3B of the same month says: which could not be read, which do not fit
together, which lines have a Total that is not their sum or a date that looks wrong, and which came after the draft.

Decided by the user on 2027-01-02, with the rules of test_gstr1_draft_in.py, which has what they were shown; one of them is that a GSTR-1 has
the red flags that they accepted for the GSTR-3B. Asked "Accept the twelve GSTR-1 rules and the seven points, with 200 registers as the
limit?", they answered: "Yes, accept all".

The user accepted these rules for the GSTR-3B on 2027-01-01. They are in tests/scenarios/test_documents_not_read.py and
test_documents_after_the_draft.py, and in test_documents_that_do_not_fit_in.py, test_register_totals_in.py and
test_register_dates_in.py beside this file, with the cases for the form of each flag and of the list. Here are only the cases
for what is a GSTR-1's own: item 11 of test_gstr1_draft_in.py (Team 1, 2027-01-01 and 2027-01-02). All its tables come from the sales
registers, so a flag stands once, on the first figure, and purchases are in none.

Golden: in-gstr1-2026-09 with notes. Sources: CLAUDE.md non-negotiables 4 and 5, "Model guardrails", "Sign-off gates".
"""

from __future__ import annotations

import json
import re

from tests.acceptance_support import Harness
from tests.gstr1_support import (
    ALL_FIELDS,
    FIRM,
    FIRM_2,
    WITH_NOTES,
    Filers,
    golden_register,
    register,
    register_flags,
    sale,
)
from tests.m3_support import (
    GSTR2B,
    PURCHASE_REGISTER,
    figures,
    finish,
    flagged_fields,
    get_return,
    in_document,
    put_documents,
    says_of_files,
    withdraw_ok,
)

FIRST = "4A.taxable_value"
LETTER = b"Dear Sir\nplease find our sales of September enclosed\n"
ONE = [sale(FIRM, "A/1", "100.00", half="9.00"), sale("", "A/2", "200.00", half="18.00")]


def test_a_file_that_could_not_be_read_is_a_red_flag(harness: Harness) -> None:
    """Golden: in-gstr1-2026-09 with notes. A letter among the client's files is a red flag on the first figure, which the approver
    has to acknowledge and which the exported file has. No row, figure, note or missing entry changes. A purchase register that
    cannot be read is none: a GSTR-1 has no use for it. Source: item 11."""
    filers = Filers(harness)
    firm = filers.client({WITH_NOTES: golden_register(WITH_NOTES)})
    before = filers.drafted(firm, {})
    assert flagged_fields(before.ret) == []
    unreadable = in_document(PURCHASE_REGISTER).replace(b"250000.00", b"25OOOO.OO")
    assert unreadable != in_document(PURCHASE_REGISTER)
    ids = put_documents(harness, firm, {"books.csv": unreadable, "letter.txt": LETTER})
    got = filers.drafted(firm, {})
    (message,) = says_of_files(got.ret, "document_not_read", {FIRST: [ids["letter.txt"]]})
    assert "upload" in message.lower() and "withdraw" in message.lower()
    assert flagged_fields(got.ret) == [FIRST] and got.ret["version"] != before.ret["version"]
    assert (got.rows, got.amounts) == (before.rows, before.amounts)
    assert (got.ret["missing"], got.ret["notes"]) == ([], before.ret["notes"])

    exported, approval = finish(harness, firm, got.return_id)
    assert approval["acknowledged_flags"] == [FIRST]
    flags = {f["field"]: f["flags"] for f in json.loads(exported)["figures"] if f["flags"]}
    assert flags == {FIRST: ["document_not_read"]}


def test_sales_registers_that_left_the_return_empty_are_a_red_flag(harness: Harness) -> None:
    """A sales register with letters for digits, and two that do not say the same of invoice A/2: no row and no figure, ``missing``
    names the files, and the flag on the first figure has the same, as on the GSTR-3B of the month. It goes with the first
    draft in which the files fit. Source: items 2 and 11."""
    filers = Filers(harness)
    other = [ONE[0], sale("", "A/2", "250.00", half="22.50")]
    for code, second, named in (
        ("document_not_read", register(*ONE).replace(b"200.00", b"2OO.OO"), ["two.csv"]),
        ("documents_do_not_fit", register(*other), ["one.csv", "two.csv"]),
    ):
        firm = filers.client({"one.csv": register(*ONE), "two.csv": second})
        ids = {name: document_id for document_id, name in firm.files.items()}
        got = filers.drafted(firm, {})
        assert got.named() == [f"document:{name}" for name in named]
        assert got.rows == [] and set(got.amounts.values()) == {None}
        says_of_files(got.ret, code, {FIRST: [ids[name] for name in named]})
        assert [x["code"] for f in figures(got.ret).values() for x in f["flags"]] == [code]
        assert register_flags(got) == register_flags(filers.drafted(firm, {}, form="GSTR-3B"))
        withdraw_ok(harness, firm.manager, firm.client_id, ids["two.csv"], "Not the register")
        again = filers.drafted(firm, {})
        assert (again.ret["missing"], flagged_fields(again.ret), len(again.rows)) == ([], [], 2)


def test_a_total_that_is_not_the_sum_is_a_red_flag(harness: Harness) -> None:
    """Line 3 is a sale to a consumer of 236.00, and its Total says 241.00. Line 4 is of October and the last of the file, with a
    Total that is off as well. One flag on the first figure has both lines, whatever their table; the figures are those of the
    amounts. A purchase register with such a line is in no flag. Source: item 11."""
    october = sale(FIRM_2, "A/3", "300.00", half="27.00", day="01-10-2026")
    content = register(*ONE, october)
    off = content.replace(b",236.00\n", b",241.00\n").replace(b",354.00\n", b",35\n")
    books = in_document(PURCHASE_REGISTER)
    last = books.rstrip().rsplit(b",", 1)[-1]
    filers = Filers(harness)
    right = filers.draft({"sales.csv": content, "books.csv": books})
    got = filers.draft({"sales.csv": off, "books.csv": books.rstrip()[: -len(last)] + b"1.00\n"})
    assert flagged_fields(right.ret) == []
    assert (got.rows, got.amounts, got.ret["missing"]) == (right.rows, right.amounts, [])
    assert flagged_fields(got.ret) == [FIRST]
    (flag,) = figures(got.ret)[FIRST]["flags"]
    assert flag["code"] == "total_is_not_the_sum" and re.search(r"\b2\b", flag["message"])
    (sales,) = [document_id for document_id, name in got.firm.files.items() if name == "sales.csv"]
    assert flag["lineage"] == [{"document_id": sales, "locator": f"line:{line}"} for line in (3, 4)]


def test_dates_that_look_wrong_are_a_red_flag(harness: Harness) -> None:
    """Sales on the 18th, 21st and 28th of September; one of the 2nd, which a spreadsheet took for 9 February; and one of 24 September
    with the year before. One flag on the first figure has the last two lines, which are in no row, as on the GSTR-3B of the month. A
    purchase register in which day and month are exchanged is in no flag. Source: item 11."""
    days = ("18-09-2026", "21-09-2026", "28-09-2026", "09-02-2026", "24-09-2025")
    lines = [sale(FIRM, f"A/{n}", "100.00", half="9.00", day=day) for n, day in enumerate(days, start=1)]
    exchanged = re.sub(rb",(0\d|1[0-2])-(0\d|1[0-2])-2026,", rb",\2-\1-2026,", in_document(PURCHASE_REGISTER))
    assert exchanged != in_document(PURCHASE_REGISTER)
    filers = Filers(harness)
    got = filers.draft({"sales.csv": register(*lines), "books.csv": exchanged})
    assert [r["document_number"] for r in got.rows] == ["A/1", "A/2", "A/3"]
    assert (got.ret["missing"], flagged_fields(got.ret)) == ([], [FIRST])
    (sales,) = [document_id for document_id, name in got.firm.files.items() if name == "sales.csv"]
    (flag,) = figures(got.ret)[FIRST]["flags"]
    assert flag["code"] == "dates_look_wrong"
    assert flag["lineage"] == [{"document_id": sales, "locator": f"line:{line}"} for line in (5, 6)]
    assert register_flags(got) == register_flags(filers.drafted(got.firm, {}, form="GSTR-3B"))


def test_files_that_came_after_the_draft_are_listed(harness: Harness) -> None:
    """A second shop's register and a letter come after the draft: both are in ``later_documents``, and the return is what it was.
    Registers of October, purchases and the GSTR-2B are not in the list, as a new draft would say nothing of them.
    Drafted again, the return has both shops, and the list is empty. Source: item 11."""
    filers = Filers(harness)
    firm = filers.client({"one.csv": register(*ONE)})
    before = filers.drafted(firm, {})
    assert before.ret["later_documents"] == []
    later = {
        "two.csv": register(sale(FIRM_2, "B/1", "300.00", half="27.00")),
        "october.csv": register(sale(FIRM_2, "B/2", "300.00", half="27.00", day="01-10-2026")),
        PURCHASE_REGISTER: in_document(PURCHASE_REGISTER),
        GSTR2B: in_document(GSTR2B),
        "letter.txt": LETTER,
    }
    put_documents(harness, firm, later)
    now = get_return(harness, firm.manager, before.return_id)
    listed = [(firm.files[x["document_id"]], x["doc_type"]) for x in now["later_documents"]]
    assert listed == [("two.csv", "sales_register"), ("letter.txt", "unknown")]
    assert all(re.search(r"\bdraft\w*\b.*\bagain\b", x["message"].lower()) for x in now["later_documents"])
    assert {k: v for k, v in now.items() if k != "later_documents"} == {
        k: v for k, v in before.ret.items() if k != "later_documents"
    }
    again = filers.drafted(firm, {})
    assert again.ret["later_documents"] == [] and again.amounts["4A.taxable_value"] == "400.00"
    assert list(again.amounts) == ALL_FIELDS


def test_a_return_from_before_the_flags_is_an_older_one() -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0086: "a fix that adds a red flag to a figure raises the number of its
    computation too"), as ``FLAG_CODES`` in tests/scenarios/test_results_of_older_logic.py has it for the other forms. 1 is the
    first GSTR-1 that is drafted at all. Without 2 a GSTR-1 from before the flags goes on, and nobody sees what they say."""
    from app.computations import REVISIONS

    assert REVISIONS.get("GSTR-1", 0) >= 2
