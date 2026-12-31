"""A file of the client that Lodgr could not read is a red flag on the client's returns.

Decided by the user on 2026-12-31, asked what Lodgr should do with a register it does not recognise: "Read the register anyway
if all its columns are there, in any order. For any other file Lodgr can't read, show a red flag on the return that the
approver must acknowledge." They were told the cost: "a stray letter in the uploads also raises the flag until someone withdraws
it." The first sentence is tests/scenarios/in/test_register_columns_in.py, the second is here. The rules below are Team
1's; they hold for a GSTR-3B and a BAS alike. The user was shown them in short on 2027-01-01, one flag on the return and its
cost, that "one stray letter flags every new return of that client until it's withdrawn", was asked "Accept all nine rules as I
recommend them?", and answered: "Yes, accept all". (Files that can be read, but contradict each other, have a flag of their own:
tests/scenarios/in/test_documents_that_do_not_fit_in.py. So has a register that can be read although it was cut short:
tests/scenarios/in/test_register_totals_in.py.)
Other sources: CLAUDE.md non-negotiables 4 and 5, "Data protection". Golden: in-gstr3b-2026-09 (README "Files that do not fit") and
au-bas-2026q1 (README "A file Lodgr cannot read").

Rules (Team 1, 2026-12-31)
==========================

1. **Which files.** Every upload of the client that is not withdrawn and of which one of these is true:
   a. Its ``doc_type`` is ``unknown`` (Intake knows no format for it) or null (Intake has not looked at it yet, or could not
      finish). Not one whose bytes are also those of an upload that was recognised: then nothing in it is missing from the return.
   b. Intake did recognise it, but this draft had to read it and could not: a register or a GSTR-2B with a value that is none. Then
      ``missing`` names it (``document:<id>``) and its table has no figure, as before. But once the amounts are entered by hand
      ``missing`` is empty, and nothing else says that the client's register was never read.
   - Every return of that client that is made while the file is there has the flag, whatever its period: of such a file nobody can tell the
     month. No return of another client has it.
   - Not a file that Lodgr can read and this return has no use for: a bank statement beside a GSTR-3B, October's register beside
     September's draft.
   - An empty file (422) or one that is too large (413) is refused at the upload and not stored, so there is nothing to flag.
2. **The flag.** ``{"code": "document_not_read", "message", "lineage"}``, one for all these files together. ``lineage`` has
   each of them, ``{"document_id", "locator": "file"}``: the locator for a whole file. Two uploads of one unknown file are both
   there, since both have to be withdrawn. ``message`` says how many files there are, that nothing in them is in the return,
   and what to do: if a file belongs there, upload it in a form that Lodgr reads; have the one that cannot be read withdrawn;
   and draft again. It has at most 400 characters, and no file name nor anything else from the file: a name can be a
   person's, and who may read the return can open the file.
3. **Where.** On the **first figure of the return, and only there**: ``3.1(a).taxable_value`` of a GSTR-3B, ``G1`` of a BAS. It is about
   the return as a whole. An approver names every flagged field, so on all figures it would be 24 names for one stray
   letter: that teaches people to tick without reading, and it would hide the flags that are about one figure.
   - Whether that figure is known does not matter. The flag stays when it is changed or entered by hand, and when that
     is cleared again; it then stands beside ``differs_from_computation`` or ``untraced``.
4. **Nothing else changes.** No amount, status, outcome, ``missing`` or note is another one because of the flag. It is in the
   version (a new flag is new content), the dry run and the export, as every flag is.
5. **When.** A draft says what was so when it was made. A file uploaded later flags nothing until the return is drafted again:
   until then the return lists it (tests/scenarios/test_documents_after_the_draft.py). One that Intake recognises later, or that is
   withdrawn, is out of the next draft.
6. **A file that only this flag cites was not used** (tests/scenarios/test_document_withdrawal.py items 5 and 6): no figure rests
   on it and it is no reason for an unknown one. Withdrawing it does not stop a return in review or an approved one, and flags
   no past result. Otherwise clearing away one old letter would stop every return of the client that was approved
   while it lay there. The flag itself stays on those returns, acknowledged or to be acknowledged. A register that could
   not be read (1b) is a reason for the figures that are unknown, as before, and no longer once they are entered by hand.
7. **Files stored before an upgrade.** A register that an older Lodgr did not recognise, because of its columns, stays ``unknown``: nothing
   looks at it again by itself. Its returns are flagged as made by an older computation, and drafted again they have this flag.
   The firm then uploads the same file once more: it is recognised, and the old upload no longer counts (rule 1), so nobody has
   to withdraw it. ``document.received`` with the old document's id does the same without an upload.

NOT COVERED: a match on its own (``reconcile.requested``) says nothing of such files: the decision is about the return. A recognised
file that belongs to another client.
"""

from __future__ import annotations

import csv
import io
import json
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from app.orchestrator import Orchestrator
from tests.acceptance_support import Harness, golden, load_json
from tests.m2_support import document_bytes
from tests.m3_support import (
    AU_DATASET,
    GSTR2B,
    IN_DATASET,
    IN_DOCS,
    PEOPLE_AU,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Firm,
    bring_to,
    but_later,
    draft_payload,
    edit,
    expected,
    export_again,
    figures,
    finish,
    flagged_fields,
    get_return,
    in_document,
    ok,
    put_documents,
    request_draft,
    return_id_of,
    says_of_files,
    seed_firm,
    submit_as,
    take_step,
    task_as,
    upload_as,
    withdraw_ok,
    withdrawn_ids,
)

CODE = "document_not_read"
FORMS = {"in": ("GSTR-3B", "2026-09-01", "2026-09-30"), "au": ("BAS", "2026-07-01", "2026-09-30")}
FIRST = {"in": "3.1(a).taxable_value", "au": "G1"}
DRAFTS = {"in": (IN_DATASET, "gstr3b_draft.json"), "au": (AU_DATASET, "bas_draft.json")}
PAN = "ZZZPK1234Q"
LETTER_NAME = f"Letter from ZZZ Kaveri Rao {PAN}.csv"
LETTER = f"Dear Sir\nplease find the invoices of ZZZ Bhadra Interiors, PAN {PAN}\n".encode()


def _amounts(ret: dict[str, Any]) -> dict[str, str | None]:
    return {field: f["amount"] for field, f in figures(ret).items()}


def _golden_amounts(jurisdiction: str) -> dict[str, str | None]:
    return {f["field"]: f["amount"] for f in expected(*DRAFTS[jurisdiction])["figures"]}


def _codes(ret: dict[str, Any], field: str) -> list[str]:
    """The red flags of a figure, but for the one that says why it was unknown (tests/scenarios/test_drafted_without_figure.py)."""
    return sorted(
        code for code in (x["code"] for x in figures(ret)[field]["flags"]) if code != "drafted_without_figure"
    )


def _assert_flag(ret: dict[str, Any], field: str, files: list[str]) -> None:
    """The flag is on ``field`` and on no other figure, once, cites exactly ``files`` and says what to do (rules 2 and 3)."""
    for message in says_of_files(ret, CODE, {field: files} if files else {}):
        assert "upload" in message.lower() and "withdraw" in message.lower(), message


class Drafts:
    """One client's return, drafted while files come and go."""

    def __init__(self, h: Harness, firm: Firm, jurisdiction: str) -> None:
        self.h, self.firm, self.form, self.first = h, firm, FORMS[jurisdiction], FIRST[jurisdiction]
        self.task: dict[str, Any] = {}

    def upload(self, name: str, content: bytes) -> str:
        return put_documents(self.h, self.firm, {name: content})[name]

    def withdraw(self, document_id: str) -> None:
        withdraw_ok(self.h, self.firm.manager, self.firm.client_id, document_id, "Does not belong here")

    def draft(self, files: list[str]) -> dict[str, Any]:
        """The return drafted (again), whose flag cites ``files``."""
        self.task = request_draft(self.h, self.firm.preparer, self.firm, *self.form)
        ret = self.now()
        _assert_flag(ret, self.first, files)
        return ret

    def now(self) -> dict[str, Any]:
        return get_return(self.h, self.firm.preparer, return_id_of(self.task))


def _india(h: Harness, files: dict[str, bytes]) -> Drafts:
    firm = seed_firm(h, IN_DATASET, PEOPLE_IN)
    put_documents(h, firm, files)
    return Drafts(h, firm, "in")


def _golden_files() -> dict[str, bytes]:
    return {name: in_document(name) for name in IN_DOCS}


def _with_a_column_more(raw: bytes) -> bytes:
    header, *rows = csv.reader(io.StringIO(raw.decode()))
    return "".join(",".join(r) + "\n" for r in ([*header, "Cancelled"], *([*r, "no"] for r in rows))).encode()


def _books_in_two() -> tuple[bytes, bytes]:
    """The golden purchase register in two files: lines 2, 3, 4 and 6, and lines 5, 7 and 8."""
    lines = in_document(PURCHASE_REGISTER).splitlines(keepends=True)
    return b"".join(lines[i] for i in (0, 1, 2, 3, 5)), b"".join(lines[i] for i in (0, 4, 6, 7))


@pytest.mark.parametrize("jurisdiction", ["in", "au"])
def test_unknown_file_is_a_red_flag_the_approver_acknowledges(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str], jurisdiction: str
) -> None:
    """Golden: in-gstr3b-2026-09 and au-bas-2026q1, README examples 5. Source: the user's decision; rules 1 to 6. A letter comes after
    the draft: the draft stays as it is until it is made again. Then the letter is a red flag on the first figure, every amount
    is the golden one, and nothing is missing or noted. Neither the letter's name nor its text is anywhere in the
    return. Withdrawn and drafted again, the return is the version it was before the letter. With the letter there once
    more it is approved only by naming that field, and exported with the flag. The letter is withdrawn after
    that: the return did not use it, so it is still approved and is exported again."""
    if jurisdiction == "in":
        drafts = _india(harness_factory(), _golden_files())
    else:
        h = harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_DATASET) / "sim"))
        drafts = Drafts(h, seed_firm(h, AU_DATASET, PEOPLE_AU), "au")
    want = _golden_amounts(jurisdiction)
    before = drafts.draft([])
    assert _amounts(before) == want

    letter = drafts.upload(LETTER_NAME, LETTER)
    assert but_later(drafts.now()) == but_later(before)
    flagged = drafts.draft([letter])
    assert _amounts(flagged) == want
    assert flagged_fields(flagged) == sorted({*flagged_fields(before), drafts.first})
    assert flagged["version"] != before["version"]
    for key in ("outcome", "missing", "notes"):
        assert flagged[key] == before[key]
    said = json.dumps([flagged, drafts.task["result"]], ensure_ascii=False)
    assert [word for word in (PAN, "Kaveri", "Bhadra", "Letter", ".csv", "Dear") if word in said] == []

    drafts.withdraw(letter)
    assert (withdrawn_ids(drafts.now()), withdrawn_ids(task_as(drafts.h, drafts.firm.preparer, drafts.task["id"]))) == ([], [])  # fmt: skip
    again = drafts.draft([])
    assert (again["version"], again["content"]) == (before["version"], before["content"])

    letter = drafts.upload(LETTER_NAME, LETTER)
    drafts.draft([letter])
    return_id = return_id_of(drafts.task)
    file, approval = finish(drafts.h, drafts.firm, return_id)
    assert drafts.first in approval["acknowledged_flags"]
    exported = {f["field"]: f for f in json.loads(file)["figures"]}
    assert CODE in exported[drafts.first]["flags"]
    assert {field: f["amount"] for field, f in exported.items()} == want
    drafts.withdraw(letter)
    export_again(drafts.h, drafts.firm, return_id)


def test_flag_stands_beside_another_flag_of_the_first_figure(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-bas-2026q1, with the sale of its transaction 9 on account 205, which is not in the chart of accounts, so G1 carries
    ``gst_coding_unchecked`` (ISS-0039). Source: rules 2 and 3. With a letter uploaded G1 has both flags: neither takes the
    place of the other."""
    sim = tmp_path / "sim"
    shutil.copytree(golden(AU_DATASET) / "sim", sim)
    data = load_json(sim / "xero.json")
    sale = data["karri-joinery"]["BankTransactions"][8]
    assert (sale["Type"], sale["LineItems"][0]["AccountCode"]) == ("RECEIVE", "200")
    sale["LineItems"][0]["AccountCode"] = "205"
    (sim / "xero.json").write_text(json.dumps(data), encoding="utf-8")
    h = harness_factory(LODGR_SIM_URL=start_simulator(sim))
    drafts = Drafts(h, seed_firm(h, AU_DATASET, PEOPLE_AU), "au")
    assert _codes(drafts.draft([]), "G1") == ["gst_coding_unchecked"]
    letter = drafts.upload("letter.csv", LETTER)
    assert _codes(drafts.draft([letter]), "G1") == [CODE, "gst_coding_unchecked"]


def test_purchases_in_a_file_lodgr_cannot_read_are_not_missing_in_silence(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 6. Source: the user's decision. The purchases come in two files, and the
    second (YD/26/3344 with IGST 1,400.00, MT-7802, HF-2026-118) has a column "Cancelled". Table 4(A)(5) has IGST 45,000.00 in
    place of 46,400.00, as before: the flag changes no figure, but now it says that a file is not in the return. Without
    the flag nothing did."""
    first, second = _books_in_two()
    files = {
        SALES_REGISTER: in_document(SALES_REGISTER),
        GSTR2B: in_document(GSTR2B),
        "books-1.csv": first,
    }
    drafts = _india(harness, files)
    unread = drafts.upload("books-2.csv", _with_a_column_more(second))
    ret = drafts.draft([unread])
    assert _amounts(ret) == _golden_amounts("in") | {"4(A)(5).integrated_tax": "45000.00"}
    assert (ret["outcome"], ret["missing"]) == ("ok", [])
    drafts.upload("books-2-corrected.csv", second)
    drafts.withdraw(unread)
    assert _amounts(drafts.draft([])) == _golden_amounts("in")


def test_flag_stands_on_a_figure_that_is_unknown_or_set_by_hand(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Source: rule 3; ISS-0031 (clearing a figure set by hand). The only sales register has a column more,
    so Table 3.1 has no figure, and the flag is on the first one all the same. It is there beside ``untraced`` when the
    amount was entered by hand, and alone again when that is cleared. With the register as it should be the figure is
    computed, and the flag is beside ``differs_from_computation`` when it is changed, and there still when it is not."""
    files = _golden_files() | {SALES_REGISTER: _with_a_column_more(in_document(SALES_REGISTER))}
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    ids = put_documents(harness, firm, files)
    drafts = Drafts(harness, firm, "in")
    unread, field = [ids[SALES_REGISTER]], drafts.first

    def by_hand(**entry: object) -> dict[str, Any]:
        now = drafts.now()
        answer = edit(harness, firm.preparer, now["return_id"], now["version"], [{"field": field, **entry}])
        ret = ok(answer, 200, "edit")
        _assert_flag(ret, field, unread)
        return ret

    ret = drafts.draft(unread)
    assert (ret["outcome"], ret["missing"], flagged_fields(ret)) == (
        "unknown",
        ["document.sales_register"],
        [field],
    )
    entered = by_hand(amount="489237.68", note="As per books")
    assert _codes(entered, field) == [CODE, "untraced"]
    cleared = by_hand(clear=True)
    assert (figures(cleared)[field]["status"], _codes(cleared, field)) == ("unknown", [CODE])

    put_documents(harness, firm, {"sales-corrected.csv": in_document(SALES_REGISTER)})
    assert _amounts(drafts.draft(unread)) == _golden_amounts("in")
    changed = by_hand(amount="489000.00", note="As per books")
    assert _codes(changed, field) == ["differs_from_computation", CODE]
    assert _codes(by_hand(clear=True), field) == [CODE]


@pytest.mark.parametrize(
    ("name", "amount", "letters"),
    [(PURCHASE_REGISTER, b"250000.00", b"25OOOO.OO"), (GSTR2B, b'"txval": 250000,', b'"txval": "25OOOO",')],
    ids=["purchase-register", "gstr2b"],
)
def test_file_that_is_recognised_but_cannot_be_read_is_flagged_too(
    harness: Harness, name: str, amount: bytes, letters: bytes
) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 10. Source: the user's decision ("any other file Lodgr can't read");
    rule 1b. An amount of the purchase register, or of the GSTR-2B, has letters for zeros. Table 4(A)(5) has no figure and
    ``missing`` names the file, as before; Table 3.1 is the golden one, with the flag on its first figure. With the four
    amounts entered by hand nothing is missing any more, and the flag is still there."""
    raw = in_document(name)
    assert raw.count(amount) == 1
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    ids = put_documents(harness, firm, _golden_files() | {name: raw.replace(amount, letters)})
    drafts = Drafts(harness, firm, "in")
    unread = [ids[name]]
    ret = drafts.draft(unread)
    itc = [field for field in figures(ret) if field.startswith("4(A)(5)")]
    assert _amounts(ret) == _golden_amounts("in") | dict.fromkeys(itc)
    assert (ret["missing"], flagged_fields(ret)) == ([f"document:{unread[0]}"], [drafts.first])
    typed = [{"field": field, "amount": "1.00", "note": "As per books"} for field in itc]
    ret = ok(edit(harness, firm.preparer, ret["return_id"], ret["version"], typed), 200, "edit")
    assert (ret["outcome"], ret["missing"]) == ("ok", [])
    _assert_flag(ret, drafts.first, unread)
    codes = {field: _codes(ret, field) for field in flagged_fields(ret)}
    assert codes == {drafts.first: [CODE]} | {field: ["untraced"] for field in itc}


def test_file_intake_has_not_looked_at_yet_is_flagged_too(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 7. Source: rule 1a; CLAUDE.md non-negotiable 5. The second part of
    the purchases is uploaded and the return is drafted before Intake has run: IGST 45,000.00, and the flag names the
    file, whose ``doc_type`` is null. Once Intake has run, a new draft has the golden figures and no flag."""
    first, second = _books_in_two()
    drafts = _india(
        harness,
        {SALES_REGISTER: in_document(SALES_REGISTER), GSTR2B: in_document(GSTR2B), "books-1.csv": first},
    )
    firm = drafts.firm
    waiting = upload_as(harness, firm.preparer, firm.client_id, "books-2.csv", second)
    queued = submit_as(harness, firm.preparer, "return.draft_requested", draft_payload(firm, *FORMS["in"]))
    worker = Orchestrator(harness.factory, harness.settings, only_agents=frozenset({"returns_prep"}))
    assert worker.run_once() == queued.json()["id"]
    drafts.task = task_as(harness, firm.preparer, queued.json()["id"])
    ret = drafts.now()
    _assert_flag(ret, drafts.first, [waiting])
    assert _amounts(ret) == _golden_amounts("in") | {"4(A)(5).integrated_tax": "45000.00"}
    harness.drain()
    assert _amounts(drafts.draft([])) == _golden_amounts("in")


def _known_no_longer(h: Harness, document_id: str) -> None:
    """The document as an older Lodgr stored it that did not recognise it."""
    with h.factory.begin() as session:
        session.execute(text("UPDATE documents SET doc_type = 'unknown' WHERE id = :id"), {"id": document_id})


def test_which_uploads_the_flag_is_about(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 8. Source: rules 1 and 5. An unknown file uploaded twice is
    cited twice, and once when one of the two is withdrawn. A bank statement and a Tally export are there as well: Lodgr can read
    them, and a GSTR-3B has no use for them, so they are not cited. August's return has the flag as September's does; another
    client's has not. An empty file is refused and leaves nothing."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    of_no_use = {
        n: document_bytes("in-reco-2026q2", n) for n in ("bank_2026-09.csv", "tally_daybook_2026q2.xml")
    }
    put_documents(harness, firm, _golden_files() | of_no_use)
    drafts = Drafts(harness, firm, "in")
    letters = [drafts.upload(name, LETTER) for name in ("letter.csv", "letter (1).csv")]
    drafts.draft(letters)
    drafts.withdraw(letters[0])
    drafts.draft(letters[1:])
    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-08-01", "2026-08-31")
    _assert_flag(get_return(harness, firm.preparer, return_id_of(task)), drafts.first, letters[1:])

    harness.seed_client(firm.tenant_id, "in-ret-other", "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
    other = Drafts(harness, replace(firm, client_id="in-ret-other", files={}), "in")
    for name, content in _golden_files().items():
        other.upload(name, content)
    assert flagged_fields(other.draft([])) == []

    drafts.withdraw(letters[1])
    empty = harness.api.post(
        f"/api/clients/{firm.client_id}/documents",
        headers=firm.preparer.auth,
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert empty.status_code == 422
    drafts.draft([])


def test_register_stored_as_unknown_by_an_older_lodgr(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 9. Source: rule 7. The sales register was stored as unknown. Table 3.1
    has no figure and the flag names the file. With the same file uploaded again the figures are golden, and the first upload
    is not flagged though nobody withdrew it. The same when Intake looks at the first upload once more."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    ids = put_documents(harness, firm, _golden_files())
    drafts = Drafts(harness, firm, "in")
    clean = drafts.draft([])
    old = ids[SALES_REGISTER]
    _known_no_longer(harness, old)
    assert drafts.draft([old])["missing"] == ["document.sales_register"]
    again = drafts.upload("the same file again.csv", in_document(SALES_REGISTER))
    ret = drafts.draft([])
    assert (_amounts(ret), ret["missing"]) == (_golden_amounts("in"), [])
    drafts.withdraw(again)
    drafts.draft([old])
    stored = harness.api.get(
        f"/api/clients/{firm.client_id}/documents/{old}", headers=firm.preparer.auth
    ).json()
    received = {key: stored[key] for key in ("document_id", "filename", "content_type", "sha256")}
    payload = {"client_id": firm.client_id, "source": "portal", **received}
    looked_at = submit_as(harness, firm.preparer, "document.received", payload)
    assert looked_at.status_code == 202, looked_at.text[:300]
    assert drafts.draft([])["version"] == clean["version"]


@pytest.mark.parametrize("state", ["in_review", "approved"])
def test_unknown_file_withdrawn_during_the_sign_off_stops_nothing(harness: Harness, state: str) -> None:
    """Golden: in-gstr3b-2026-09. Sources: rule 6; ISS-0062, the user's decision 1 ("whose current version used a withdrawn
    document"). The approver opens the letter and has it withdrawn, before or after they approve. The return goes on as it
    is, with its flag."""
    drafts = _india(harness, _golden_files() | {"letter.csv": LETTER})
    (letter,) = [document_id for document_id, name in drafts.firm.files.items() if name == "letter.csv"]
    ret = drafts.draft([letter])
    run_id = bring_to(harness, drafts.firm, ret["return_id"], state)
    drafts.withdraw(letter)
    now = drafts.now()
    assert (now["state"], now["version"], withdrawn_ids(now)) == (state, ret["version"], [])
    _assert_flag(now, drafts.first, [letter])
    ok(take_step(harness, drafts.firm.partner2, now, run_id), 201, "the next step")
