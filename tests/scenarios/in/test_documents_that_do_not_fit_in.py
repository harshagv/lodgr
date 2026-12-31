"""Files of a client that contradict each other are a red flag on the table they leave without figures, also once somebody has entered its
amounts by hand.

Where registers do not fit together the table has no figure, and only the firm can say which of them is right (the user's decisions of
2026-12-31: tests/scenarios/in/test_sales_registers_in.py, tests/scenarios/in/test_itc_match_in.py). About a month that is there in two sets
of sales registers they said the same day: "Yes, keep the table empty in that case (with a flag?)". What the flag does is ruled here by
Team 1. The user was shown it in short on 2027-01-01, that it stays when amounts are typed by hand and also covers two different
GSTR-2Bs for one month, with its cost, one more flag to read; was asked "Accept all nine rules as I recommend them?", and answered:
"Yes, accept all".

What it is for: while a figure is unknown the return cannot be sent for review, and ``missing`` names the files. As soon as the amounts
are entered by hand ``missing`` is empty, and each of them only says ``untraced``. The approver then acknowledges twenty amounts, and nothing
on the return says that the client's own registers contradict each other.
Other sources: CLAUDE.md "Model guardrails", "Sign-off gates", non-negotiable 5. Golden: in-gstr3b-2026-09 (README "Files that do not fit"
16 to 20).

Rules (Team 1, 2026-12-31)
==========================

1. **When.** A GSTR-3B draft leaves a table without figures because files of the client do not fit together, whatever the reason they do
   not (two amounts for one document, one that a register lacks, perhaps one sale under two numbers, or any other):
   - Table 3.1: sales registers (tests/scenarios/in/test_sales_registers_in.py);
   - Table 4(A)(5): purchase registers (tests/scenarios/in/test_itc_match_in.py, "Several purchase registers"), or different GSTR-2Bs for one
     month. The portal makes one, so at least one of them is not it, and an approver has to know that as well.
   - Not where a table is empty for another reason: a file that cannot be read (``document_not_read``), or nothing uploaded, a credit note
     that is not matched, a document that awaits a ruling (``drafted_without_figure``, decided on 2027-01-01:
     tests/scenarios/test_drafted_without_figure.py). A BAS takes no figure from an upload, so it never has this flag.
2. **The flag.** ``{"code": "documents_do_not_fit", "message", "lineage"}``, one for each table. ``lineage`` has exactly the files that
   ``missing`` names for the table, each ``{"document_id", "locator": "file"}``. ``message`` says how many they are and what to do: of
   registers what tests/scenarios/in/test_sales_registers_in.py item 12 a to c says, since who approves can also withdraw; of GSTR-2Bs that those
   are withdrawn that are not the portal's. It has at most 400 characters, and no file name, number of a document or name of
   anybody: which lines do not fit is in the draft's task and in the match (``register_findings``).
3. **Where.** On the first figure of the table that is unknown for it, and only there: ``3.1(a).taxable_value``, ``4(A)(5).integrated_tax``. On
   all of them one sentence would be there twenty times, and that teaches people to skip it. Who approves names every figure that was entered
   by hand, so also this one. Where a file could not be read as well, it stands beside ``document_not_read``; each has its own files.
4. **From the draft on, until a draft in which they fit.** The figure has it while it is unknown, so that whoever is about to enter amounts sees
   it too. It is there beside ``untraced`` when the amount was entered by hand, and alone again when that is cleared. So it is in the
   version, in what the approver acknowledges, in the dry run and in the export. No draft is made while a figure is set by hand
   (ISS-0027): the way out is to clear the amounts, put the files right, and draft again.
5. **Nothing else changes.** No amount, status, outcome, ``missing``, note or finding is another one because of the flag.
6. **A file that only this flag cites was not used**, as with ``document_not_read`` (tests/scenarios/test_documents_not_read.py rule 6). While a
   figure is unknown for a file, that is a reason for it, as before (ISS-0065). Withdrawn after all of them were entered by hand, it stops no
   step, and the flag stays, because it says what the draft found. Cases: tests/scenarios/test_flagged_return_refusals.py,
   ``test_figures_the_document_only_made_unknown_can_be_entered_by_hand``.

NOT COVERED: a match on its own has no flags. Its outcome is ``unknown``, and ``missing`` and ``register_findings`` say why.
"""

from __future__ import annotations

import json
from typing import Any

from tests.acceptance_support import Harness
from tests.m2_support import document_bytes
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    September,
    but_later,
    expected,
    figures,
    finish,
    flagged_fields,
    in_document,
    ok,
    older_gstr2b,
    reopen,
    says_how_to_withdraw,
    says_of_files,
)

CODE, NOT_READ = "documents_do_not_fit", "document_not_read"
SALES, ITC = "3.1(a).taxable_value", "4(A)(5).integrated_tax"  # the first figure of each table
GOLDEN = {f["field"]: f["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}

_SALES, _BOOKS = in_document(SALES_REGISTER), in_document(PURCHASE_REGISTER).splitlines(keepends=True)
_1ST = b"".join(_BOOKS[:4])  # the golden purchase register in two parts
_2ND = b"".join([_BOOKS[0], *_BOOKS[4:]])


def _changed(register: bytes, old: bytes, new: bytes) -> bytes:
    assert register.count(old) == 1
    return register.replace(old, new)


_MT = b"250000.00,45000.00,0.00,0.00,0.00,295000.00"  # MT-7781
_PEENYA = document_bytes(IN_DATASET, "sales_register_2026-09_peenya.csv")
[_BHADRA] = [line for line in _SALES.splitlines(keepends=True) if b",NHS/26-27/0304," in line]
OTHER_SALES = "Sales of ZZZ Kaveri Rao ZZZPK1234Q.csv"  # a file's name can have a person's in it
FILES = {
    "sales.csv": _SALES,
    OTHER_SALES: _changed(_SALES, b"240000.00,0.00,21600.00,21600.00,0.00,283200.00", b"204000.00,0.00,18360.00,18360.00,0.00,240720.00"),
    "sales-one-less.csv": _changed(_SALES, _BHADRA, b""),
    "peenya.csv": _PEENYA,
    "peenya-one-more.csv": _PEENYA + _changed(_BHADRA, b"NHS/26-27/0304", b"PNY/0103"),
    "books-1.csv": _1ST,
    "books-2.csv": _2ND,
    "books-1-b.csv": _changed(_1ST, _MT, b"25000.00,4500.00,0.00,0.00,0.00,29500.00"),
    "books-1-c.csv": _changed(_1ST, _MT, b"260000.00,46800.00,0.00,0.00,0.00,306800.00"),
    "books-1-one-less.csv": b"".join(_BOOKS[:3]),
    "books-1-letters-for-zeros.csv": _changed(_1ST, _MT, b"25OOOO.OO,45000.00,0.00,0.00,0.00,295000.00"),
    GSTR2B: in_document(GSTR2B),
    "older-2b.json": older_gstr2b(),
    "letter.csv": b"Dear Sir\nplease find our invoices\n",
}  # fmt: skip


def _amounts(ret: dict[str, Any]) -> dict[str, str | None]:
    return {field: f["amount"] for field, f in figures(ret).items()}


def test_registers_that_do_not_fit_are_a_red_flag_the_approver_acknowledges(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 16 and 17. Sources: the user's decisions of 2026-12-31; rules 1 to 5.
    The purchases come in two parts that fit, and the draft is golden, with no flag. Then come another sales register, with
    2,04,000.00 for 2,40,000.00, and the first part of the purchases twice more, each with another amount for MT-7781. The next draft
    has no figure, and the first figure of each table has the flag: for the two sales registers, and for three purchase registers,
    not for the second part, which fits. All 24 amounts are entered by hand and nothing is missing any more, but both flags are still
    there, in what is approved and in the exported file. With the amounts cleared, the wrong files withdrawn and the return drafted
    again it is the version it was."""
    september = September(harness, FILES, ["sales.csv", "books-1.csv", "books-2.csv", GSTR2B])
    golden = september.draft([])
    assert (_amounts(golden), flagged_fields(golden)) == (GOLDEN, [])

    sales, books = ["sales.csv", OTHER_SALES], ["books-1.csv", "books-1-b.csv", "books-1-c.csv"]
    september.upload([OTHER_SALES, *books[1:]])
    assert but_later(september.now()) == but_later(golden), "a draft says what was so when it was made"
    drafted = september.draft([*sales, *books])
    at = {SALES: [september.ids[x] for x in sales], ITC: [september.ids[x] for x in books]}
    for message in says_of_files(drafted, CODE, at):
        says_how_to_withdraw(message)
    assert (_amounts(drafted), flagged_fields(drafted)) == (dict.fromkeys(GOLDEN), [SALES, ITC])
    said = json.dumps(drafted, ensure_ascii=False)
    assert [x for x in ("Kaveri", "ZZZPK1234Q", ".csv", "NHS/26-27/0301", "MT-7781") if x in said] == []

    entered = september.enter(list(GOLDEN))
    september.says(entered, [], [])
    says_of_files(entered, CODE, at)
    file, approval = finish(harness, september.firm, september.return_id)
    assert approval["acknowledged_flags"] == sorted(GOLDEN)
    want = {field: [CODE, "untraced"] if field in at else ["untraced"] for field in GOLDEN}
    assert {f["field"]: sorted(f["flags"]) for f in json.loads(file)["figures"]} == want

    ok(reopen(harness, september.firm.manager, september.return_id), 200, "reopen")
    cleared = september.clear(list(GOLDEN))
    assert (cleared["version"], cleared["content"]) == (drafted["version"], drafted["content"])
    september.withdraw([OTHER_SALES, *books[1:]])
    again = september.draft([])
    assert (again["version"], again["content"]) == (golden["version"], golden["content"])


def test_the_flag_is_about_files_that_contradict_each_other_and_no_others(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 18 and 19. Rules 1 to 3. Two sales registers do not fit, a letter is there
    and a purchase register has letters for zeros. One figure has both flags, each for its own files, and Table 4(A)(5) has neither,
    though it is empty. Then the purchase registers are right, and an older GSTR-2B is beside September's: the table is empty
    because these two do not fit, and the flag says so. Peenya's sales register has come as well; it fits with both others and is not
    named. With both GSTR-2Bs withdrawn 4(A)(5) is empty because there is none, so its flag is another one
    (tests/scenarios/test_drafted_without_figure.py); and Table 3.1 has none once there is one sales register."""
    sales, statements = ["sales.csv", OTHER_SALES], [GSTR2B, "older-2b.json"]
    unread = ["books-1-letters-for-zeros.csv", "letter.csv"]
    september = September(harness, FILES, [*sales, *unread, "books-2.csv", GSTR2B])

    def ids(names: list[str]) -> list[str]:
        return [september.ids[name] for name in names]

    ret = september.draft([*sales, unread[0]])
    says_of_files(ret, CODE, {SALES: ids(sales)})
    says_of_files(ret, NOT_READ, {SALES: ids(unread)})

    september.withdraw(unread)
    september.upload(["books-1.csv", "older-2b.json", "peenya.csv"])
    ret = september.draft([*sales, *statements])
    _, about_statements = says_of_files(ret, CODE, {SALES: ids(sales), ITC: ids(statements)})
    assert "gstr-2b" in about_statements.lower() and "withdraw" in about_statements.lower()
    assert flagged_fields(ret) == [SALES, ITC]

    september.withdraw([OTHER_SALES, "peenya.csv", *statements])
    ret = september.draft(["document.gstr2b"])
    says_of_files(ret, CODE, {})
    assert SALES not in flagged_fields(ret)
    assert _amounts(ret) == {f: None if f.startswith("4(A)(5)") else a for f, a in GOLDEN.items()}


def test_the_flag_does_not_depend_on_why_files_do_not_fit(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 20. Rule 1, "whatever the reason". Above, registers have two amounts for one
    document. Here the sales register and the first part of the purchases are there once more, each with a line less. Then, in place of
    these, there is Peenya's sales register with a sale of the first one in it under a number of its own; the purchases fit
    again. Each time the flag is on the table without figures, names the two files and says what to do."""
    september = September(harness, FILES, ["sales.csv", "books-1.csv", "books-2.csv", GSTR2B])
    for at in (
        {SALES: ["sales.csv", "sales-one-less.csv"], ITC: ["books-1.csv", "books-1-one-less.csv"]},
        {SALES: ["sales.csv", "peenya-one-more.csv"]},
    ):
        others = [other for _, other in at.values()]
        september.upload(others)
        ret = september.draft([name for names in at.values() for name in names])
        cited = {field: [september.ids[x] for x in names] for field, names in at.items()}
        for message in says_of_files(ret, CODE, cited):
            says_how_to_withdraw(message)
        assert flagged_fields(ret) == list(at)
        september.withdraw(others)
    assert _amounts(ret) == {f: a if f.startswith("4(A)(5)") else None for f, a in GOLDEN.items()}
