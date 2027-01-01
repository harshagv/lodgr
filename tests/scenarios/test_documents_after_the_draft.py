"""A return lists the files of the client that came after it was drafted.

Decided by the user on 2027-01-01. They were shown: "Register that arrives after the draft. The return lists it. Today it goes through
without a word. Late files that don't matter would be listed too."; were asked "Accept all nine rules as I recommend them?", and
answered: "Yes, accept all". The rules below are Team 1's. They go further than these words, as other files than registers are listed too
(1a, 1b), and less far in one point: what has nothing of the return's period is left out (1d). That point was put to the user by itself the
same day ("Late files with nothing for the return's month are not listed"): "Yes, accept all".

What it is for: a draft says what was so when it was made (tests/scenarios/test_documents_not_read.py rule 5). The sales of a second shop
that arrive a day later are in no figure, and the return goes through review, approval and export without a word of them.
Other sources: CLAUDE.md non-negotiable 5, "Sign-off gates". Golden: in-gstr3b-2026-09 (README "Files that do not fit" 25 to 27) and
au-bas-2026q1.

Rules (Team 1, 2027-01-01)
==========================

1. **Which files.** Every upload of the client that is not withdrawn, that came after the last draft of the return (2), and that is one
   of these:
   a. for every form, one whose ``doc_type`` is ``unknown`` or null (Intake has not looked at it yet): nobody can tell what is in it;
   b. for a GSTR-3B, a sales or a purchase register with a line dated in the return's period, or a GSTR-2B of its month;
   c. for a GSTR-3B, a register or a GSTR-2B that is recognised but cannot be read, and a register with lines of several other months whose
      last line has a Total that is off: it may have been cut short before the lines of this period, and a new draft would flag it
      (tests/scenarios/in/test_register_totals_in.py rule 2).
      Also a register whose own dates look exchanged or as if they had another year, and that has lines of this period only with the
      other date (tests/scenarios/in/test_register_dates_in.py rule 8; the user's decision of 2027-01-01).
   d. **Not one that has nothing for this return:** any other register whose lines are all of other months, a GSTR-2B of another month, a bank
      statement, a ledger export; for a BAS no register and no GSTR-2B either, as it takes no figure from an upload. With them an
      exported return would list three files more every month, for years, and a late register of its own month would be
      somewhere among them.
   - A copy of a file that was there is listed like any other. Two shops can have the same file of cash sales, and then a new draft
     has no figure (tests/scenarios/in/test_sales_registers_in.py item 8).
   - Whether a file would change a figure is not worked out. That is what a new draft is for.
2. **What came after.** A draft takes one list of the client's files before it reads the first of them, and works from that list alone.
   What was not on it came after. So each file that rule 1 names is in one place and never in two: the draft read it, or it has a red flag
   that names it (``document_not_read``), or it is listed.
   - Uploaded after the draft was asked for and before it runs: read. If Intake has not looked at it yet: flagged. It is not listed once
     Intake has looked at it either, as the flag already says to draft again.
   - Not looked at yet, but a copy of a file that was: it has no flag (tests/scenarios/test_documents_not_read.py rule 1a) and was not read
     either, so it is listed, although it was there.
   - Uploaded while the draft runs, also after its last file was read and before its result is recorded: listed. So times
     cannot be compared, neither with the request nor with the version's.
3. **An entry** is ``{"document_id", "doc_type", "uploaded_at", "message"}``, in upload order. No file name: it can be a person's, and who
   may read the return can open the file. ``doc_type`` is the document's own, null until Intake has looked at it; ``uploaded_at`` is ISO
   8601 in UTC. ``message`` says that nothing of the file is in the return and that the return has to be drafted again. In review, approved
   and exported it also says that the return has to be reopened first, and while a figure is set by hand that this has to be cleared
   first, since no draft is made until then (ISS-0027). It may always say all of it.
4. **Where.** ``later_documents``, beside ``missing`` and ``notes`` in every answer that is a whole return, in every state: it matters most
   when somebody has approved or exported the return. It is in no version, dry run, approval or export. It is not a flag: nobody has to
   acknowledge it, and it stops no step. A client's own user reads no return (tests/m3_support.py item 1), so not this list either.
5. **How long.** Until the file is withdrawn or the return is drafted again, also when that gives the very same version. Nothing else takes a
   file off the list: no edit or clear, no step of the workflow, no redraft that is refused, no draft of another return.
6. ``null``: the last draft was made before this was kept, and nobody knows what it was told of. An empty list says that nothing came.

NOT COVERED: what to do once the return was filed on the portal, which is for a CA. A purchase register of other months only, which could
add a note to this return (``booked_in_another_month``, tests/scenarios/in/test_late_invoice_in.py), and a GSTR-2B of another month, which
could add ``reported_in_another_month`` (there too). What else can change after a draft: the client's profile, Xero, the rules.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from app.agents import AGENTS
from app.orchestrator import Orchestrator
from tests.acceptance_support import Harness, upgraded_from_before_later_documents
from tests.m2_support import document_bytes
from tests.m3_support import (
    AU_DATASET,
    GSTR2B,
    IN_DATASET,
    PEOPLE_AU,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    UTC_TS,
    Firm,
    September,
    but_later,
    but_made_from,
    draft_payload,
    during,
    edit,
    export_again,
    exported_file,
    figures,
    get_return,
    in_document,
    ok,
    older_gstr2b,
    put_documents,
    reopen,
    request_draft,
    return_id_of,
    seed_firm,
    submit_as,
    take_step,
    task_as,
    upload_as,
    withdraw_ok,
)

SEPTEMBER = ("2026-09-01", "2026-09-30")
_SALES, _BOOKS = in_document(SALES_REGISTER), in_document(PURCHASE_REGISTER)
_LINES = _BOOKS.splitlines(keepends=True)


def _of_august(gstr2b: bytes) -> bytes:
    body = json.loads(gstr2b)
    body["data"]["rtnprd"] = "082026"
    return json.dumps(body).encode()


_AUGUST_OCTOBER = b"".join(_SALES.splitlines(keepends=True)[i] for i in (0, 9, 10))
FILES = {
    "hosur.csv": document_bytes(IN_DATASET, "sales_register_2026-09_hosur-road.csv"),
    "peenya.csv": document_bytes(IN_DATASET, "sales_register_2026-09_peenya.csv"),
    SALES_REGISTER: _SALES,
    "sales (1).csv": _SALES,  # a copy, byte for byte
    "hosur (1).csv": document_bytes(IN_DATASET, "sales_register_2026-09_hosur-road.csv"),
    PURCHASE_REGISTER: _BOOKS,
    "books-1.csv": b"".join(_LINES[i] for i in (0, 1, 2, 3, 5)),  # all purchases but YD/26/3344, MT-7802 and HF-2026-118
    "books-2.csv": b"".join(_LINES[i] for i in (0, 4, 6, 7)),
    GSTR2B: in_document(GSTR2B),
    "older-2b.json": older_gstr2b(),
    "zeros.csv": _BOOKS.replace(b"250000.00", b"25OOOO.OO"),
    "letter.csv": b"Dear Sir\nplease find our invoices\n",
    "another letter.csv": b"Dear Madam\nplease find our invoices\n",
    # Nothing of September in any of these.
    "sales-october.csv": b"".join(_SALES.splitlines(keepends=True)[i] for i in (0, 10)),
    "books-august.csv": _BOOKS.replace(b"-09-2026,", b"-08-2026,"),
    "2b-august.json": _of_august(in_document(GSTR2B)),
    "sales-august-october.csv": _AUGUST_OCTOBER,
    "sales-august-october-cut.csv": _AUGUST_OCTOBER.removesuffix(b"0\n"),  # its last Total is 23600.0
    "bank.csv": document_bytes("in-reco-2026q2", "bank_2026-09.csv"),
    "tally.xml": document_bytes("in-reco-2026q2", "tally_daybook_2026q2.xml"),
}  # fmt: skip


def _listed(ret: dict[str, Any]) -> list[str]:
    """The files in ``later_documents``, by their ids, each entry checked (rule 3)."""
    found = ret.get("later_documents")
    assert isinstance(found, list), f"later_documents must be a list here; got {found!r}"
    by_hand = [f for f in figures(ret).values() if f["status"] in ("edited", "preparer_entered")]
    say = [r"\bnot in\b|\bno figure\b|\bnothing\b", r"\bdraft\w*\b.*\bagain\b|\bredraft"]
    say += [r"\breopen"] * (ret["state"] != "draft") + [r"\bclear"] * bool(by_hand)
    for entry in found:
        assert set(entry) == {"document_id", "doc_type", "uploaded_at", "message"}, entry
        assert UTC_TS.match(entry["uploaded_at"]), entry
        said = " ".join(entry["message"].lower().split())
        assert [words for words in say if not re.search(words, said)] == [], entry["message"]
        assert not re.search(r"\.(csv|json)\b", said), entry["message"]
    return [entry["document_id"] for entry in found]


def _amounts(ret: dict[str, Any], row: str) -> list[str | None]:
    return [f["amount"] for field, f in figures(ret).items() if field.startswith(row)]


def _flagged_as_not_read(ret: dict[str, Any]) -> list[str]:
    flags = [x for f in figures(ret).values() for x in f["flags"] if x["code"] == "document_not_read"]
    return [ref["document_id"] for flag in flags for ref in flag["lineage"]]


def _ids(september: September, names: list[str]) -> list[str]:
    return [september.ids[name] for name in names]


def test_a_register_that_came_after_the_draft_is_listed_until_the_return_is_drafted_again(
    harness: Harness,
) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 25. Sources: the user's decision of 2027-01-01; rules 1 to 5. The client
    has two shops. September is drafted from Hosur Road's register alone, and Peenya's arrives after that. The return stays what it is,
    16,622.20 of tax too low, but in every state, from draft to exported, it says that a sales register came later, when, and
    what to do. No step is stopped, and no dry run, approval or exported file has anything of it. Reopened and drafted again
    the return has both shops, and the list is empty."""
    september = September(harness, FILES, ["hosur.csv", PURCHASE_REGISTER, GSTR2B])
    firm, drafted = september.firm, september.draft([])
    assert _amounts(drafted, "3.1(a)") == ["220000.00", "20000.00", "7200.00", "7200.00", "0.00"]
    assert _listed(drafted) == []

    begun = datetime.now(UTC)
    september.upload(["peenya.csv"])
    ended = datetime.now(UTC)
    late = _ids(september, ["peenya.csv"])
    ret = september.now()
    assert (but_later(ret), _listed(ret)) == (but_later(drafted), late)
    [entry] = ret["later_documents"]
    assert entry["doc_type"] == "sales_register"
    assert begun <= datetime.fromisoformat(entry["uploaded_at"]) <= ended

    run = harness.api.post(
        f"/api/returns/{ret['return_id']}/dry-run",
        headers=firm.preparer.auth,
        json={"version": ret["version"]},
    )
    run_id = ok(run, 201, "dry run")["dry_run_id"]
    answers = [run.json()]
    for actor, state in (
        (firm.preparer, "in_review"),
        (firm.manager, "approved"),
        (firm.preparer, "exported"),
    ):
        r = take_step(harness, actor, september.now(), run_id)
        assert r.status_code in (200, 201), f"stopped on the way to {state}: {r.text[:300]}"
        answers.append(r.json())
        ret = september.now()
        assert (ret["state"], ret["version"], _listed(ret)) == (state, drafted["version"], late)
        assert late[0] not in json.dumps(but_later(ret)), "it stands in later_documents and nowhere else"
    assert ret["later_documents"][0]["uploaded_at"] == entry["uploaded_at"]
    assert late[0] not in json.dumps([but_later(answer) for answer in answers])
    file = exported_file(harness, firm, ret["return_id"], ret["exports"][0]["export_id"])
    assert late[0].encode() not in file and b"later_documents" not in file
    export_again(harness, firm, ret["return_id"])

    ok(reopen(harness, firm.manager, ret["return_id"]), 200, "reopen")
    assert _listed(september.now()) == late
    again = september.draft([])
    assert _amounts(again, "3.1(a)") == ["312345.60", "20000.00", "15511.10", "15511.10", "0.00"]
    assert _listed(again) == []


def test_which_files_are_listed(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 26. Source: rule 1. After a golden draft all these files arrive. Listed are, in
    upload order, a copy of the sales register, a register with lines of September and October, purchases of September, another GSTR-2B
    of September, a register that cannot be read, a letter, and October's register as long as Intake has not looked at it. Not listed
    are what has nothing of September and another client's register. A file that is withdrawn is off the list."""
    september = September(harness, FILES, [SALES_REGISTER, PURCHASE_REGISTER, GSTR2B])
    firm = september.firm
    september.draft([])
    harness.seed_client(firm.tenant_id, "in-ret-other", "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
    listed = ["sales (1).csv", "peenya.csv", "books-2.csv", "older-2b.json", "zeros.csv", "letter.csv"]
    left_out = ["sales-october.csv", "books-august.csv", "2b-august.json", "bank.csv", "tally.xml"]
    september.upload([listed[0], *left_out[:3], *listed[1:], *left_out[3:]])
    put_documents(
        harness, replace(firm, client_id="in-ret-other", files={}), {"theirs.csv": FILES["hosur.csv"]}
    )
    late = _ids(september, listed)
    ret = september.now()
    assert _listed(ret) == late
    kinds = [
        "sales_register",
        "sales_register",
        "purchase_register",
        "gstr2b",
        "purchase_register",
        "unknown",
    ]
    assert [entry["doc_type"] for entry in ret["later_documents"]] == kinds

    waiting = upload_as(
        harness, firm.preparer, firm.client_id, "october.csv", FILES["sales-october.csv"] + b"\n"
    )
    ret = september.now()
    assert (_listed(ret), ret["later_documents"][-1]["doc_type"]) == ([*late, waiting], None)
    harness.drain()
    assert _listed(september.now()) == late
    september.withdraw([listed[1], listed[5]])
    assert _listed(september.now()) == [late[0], *late[2:5]]


def test_a_late_register_of_other_months_is_listed_if_it_may_have_been_cut_short(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: rule 1c and d; tests/scenarios/in/test_register_totals_in.py rule 2. After a golden draft comes a register with
    one line of August and one of October: nothing of September, so it is not listed. The same one broken off inside its last Total is
    listed. A new draft flags it, and then it is listed no more."""
    september = September(harness, FILES, [SALES_REGISTER, PURCHASE_REGISTER, GSTR2B])
    september.draft([])
    september.upload(["sales-august-october.csv"])
    assert _listed(september.now()) == []
    september.upload(["sales-august-october-cut.csv"])
    late = _ids(september, ["sales-august-october-cut.csv"])
    assert _listed(september.now()) == late
    again = september.draft([])
    assert _listed(again) == []
    (flag,) = figures(again)["3.1(a).taxable_value"]["flags"]
    assert (flag["code"], [ref["document_id"] for ref in flag["lineage"]]) == ("total_is_not_the_sum", late)


def test_a_bas_lists_only_files_nobody_can_read(harness: Harness) -> None:
    """Golden: au-bas-2026q1. Source: rule 1a and d. A BAS takes no figure from an upload. After its draft come a bank statement and a sales
    register, which it has no use for, and a letter and a file that Intake has not looked at yet, which are listed."""
    firm = seed_firm(harness, AU_DATASET, PEOPLE_AU)
    task = request_draft(harness, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
    bank = document_bytes("au-reco-2026q1", "bank_statement_2026q1.csv")
    ids = put_documents(
        harness, firm, {"bank.csv": bank, "sales.csv": _SALES, "letter.csv": FILES["letter.csv"]}
    )
    waiting = upload_as(harness, firm.preparer, firm.client_id, "bank (1).csv", bank)
    ret = get_return(harness, firm.preparer, return_id_of(task))
    assert _listed(ret) == [ids["letter.csv"], waiting]


def _while_it_reads(act: Callable[[], object]) -> dict[str, Any]:
    """The registered agents, with ``act`` done once, when the draft is given the content of its first file
    (``app.tenant_data.TenantReader``, the only way an agent has to it): somebody uploads while the draft runs."""
    real = AGENTS["returns_prep"]
    waiting = [act]

    class Reader:
        def __init__(self, data: Any) -> None:
            self._data = data

        def __getattr__(self, name: str) -> Any:
            return getattr(self._data, name)

        def document_content(self, *args: Any) -> Any:
            content = self._data.document_content(*args)
            while waiting:
                waiting.pop()()
            return content

    class Interrupted:
        info = real.info

        def handle(self, ctx: Any, payload: Any) -> Any:
            result = real.handle(replace(ctx, data=Reader(ctx.data)), payload)
            assert waiting == [], "the draft read no file"
            return result

    return {**AGENTS, "returns_prep": Interrupted()}


def test_a_file_is_read_or_flagged_or_listed_and_never_two_of_these(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 27. Source: rule 2. Three drafts, with files uploaded at every point.
    First between the request and the run: Peenya's register, which Intake has looked at, is read; a letter, which it has not, is flagged and
    not listed, then or later; a copy of Hosur Road's register, which it has not looked at either, is not flagged, so it is listed. Next while the draft reads its first file: the second part of the purchases, YD/26/3344 with IGST 1,400.00 in
    it, is in the figure or on the list, and another letter flagged or on the list. Last between the end of the work and the record of
    it: a copy is on the list."""
    september = September(harness, FILES, ["hosur.csv", "books-1.csv", GSTR2B])
    firm = september.firm

    def intake() -> None:
        while Orchestrator(harness.factory, harness.settings, only_agents=frozenset({"intake"})).run_once():
            pass

    def upload(name: str) -> str:
        september.ids[name] = upload_as(harness, firm.preparer, firm.client_id, name, FILES[name])
        return september.ids[name]

    def draft(before: Callable[[], object], agents: dict[str, Any] | None = None) -> dict[str, Any]:
        """The return drafted (again), with ``before`` done between the request and the run."""
        queued = submit_as(
            harness, firm.preparer, "return.draft_requested", draft_payload(firm, "GSTR-3B", *SEPTEMBER)
        )
        before()
        worker = Orchestrator(
            harness.factory, harness.settings, agents=agents, only_agents=frozenset({"returns_prep"})
        )
        assert worker.run_once() == queued.json()["id"]
        task = task_as(harness, firm.preparer, queued.json()["id"])
        assert (task["status"], task["outcome"]) == ("done", "ok"), task["error"] or task["summary"]
        return get_return(harness, firm.preparer, return_id_of(task))

    def three_files() -> None:
        upload("peenya.csv")
        intake()
        upload("letter.csv")
        upload("hosur (1).csv")

    ret = draft(before=three_files)
    letter, copy = september.ids["letter.csv"], september.ids["hosur (1).csv"]
    assert _amounts(ret, "3.1(a)")[0] == "312345.60"
    assert (_flagged_as_not_read(ret), _listed(ret)) == ([letter], [copy])
    intake()
    assert _listed(get_return(harness, firm.preparer, ret["return_id"])) == [copy]

    def two_more() -> None:
        upload("books-2.csv")
        intake()
        upload("another letter.csv")

    ret = draft(before=lambda: None, agents=_while_it_reads(two_more))
    read = _amounts(ret, "4(A)(5)")[0]
    assert read in ("45000.00", "46400.00")
    second, other = september.ids["books-2.csv"], september.ids["another letter.csv"]
    assert (second in _listed(ret)) == (read == "45000.00"), "it is in the figure or on the list"
    assert (other in _listed(ret)) != (other in _flagged_as_not_read(ret)), "it is flagged or on the list"

    intake()
    ret = draft(before=lambda: None, agents=during("returns_prep", lambda: upload(SALES_REGISTER)))
    assert _amounts(ret, "4(A)(5)")[0] == "46400.00"
    assert _listed(ret) == [september.ids[SALES_REGISTER]]


def test_what_takes_a_file_off_the_list_and_what_does_not(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: rule 5; CLAUDE.md "Redrafting over hand edits". A copy of the sales register comes after a golden
    draft. A figure is changed by hand, a redraft is refused for it, the figure is cleared, and the return of August is drafted: the copy is
    listed as before, and on August's return, which was drafted after it came, it is not. Drafted again September is the very same
    version, as the copy counts once, and the list is empty."""
    september = September(harness, FILES, [SALES_REGISTER, PURCHASE_REGISTER, GSTR2B])
    firm, golden = september.firm, september.draft([])
    september.upload(["sales (1).csv"])
    late = _ids(september, ["sales (1).csv"])
    ret = september.enter(["3.1(a).taxable_value"])
    assert _listed(ret) == late
    refused = request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER)
    assert refused["outcome"] == "refused"
    assert _listed(september.now()) == late
    assert _listed(september.clear(["3.1(a).taxable_value"])) == late
    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-08-01", "2026-08-31")
    assert _listed(get_return(harness, firm.preparer, return_id_of(task))) == []
    assert _listed(september.now()) == late
    again = september.draft([])
    assert (again["version"], _listed(again)) == (golden["version"], [])


@pytest.mark.parametrize("state", ["draft", "exported"])
def test_a_return_drafted_before_the_list_was_kept_says_so(harness: Harness, state: str) -> None:
    """Golden: in-gstr3b-2026-09. Sources: rule 6; CLAUDE.md non-negotiable 5. An older installation drafted the return and kept no record of
    the files its draft was told of. After the upgrade the key is null, also once another file has come and, for a draft, after an edit: an
    empty list would claim that nothing came. All else is as it was. Drafted again, the return has a list."""
    september = September(harness, FILES, ["hosur.csv", PURCHASE_REGISTER, GSTR2B])
    firm: Firm = september.firm
    before = september.draft([])
    if state == "exported":
        run = harness.api.post(
            f"/api/returns/{before['return_id']}/dry-run",
            headers=firm.preparer.auth,
            json={"version": before["version"]},
        )
        for actor in (firm.preparer, firm.manager, firm.preparer):
            r = take_step(harness, actor, september.now(), run.json()["dry_run_id"])
            assert r.status_code in (200, 201), r.text[:300]
        before = september.now()
    upgraded_from_before_later_documents(harness)
    assert but_made_from(september.now()) == but_made_from(before) | {"later_documents": None}
    september.upload(["peenya.csv"])
    assert but_made_from(september.now()) == but_made_from(before) | {"later_documents": None}
    if state == "exported":
        ok(reopen(harness, firm.manager, before["return_id"]), 200, "reopen")
    else:
        entry = [{"field": "3.1(b).taxable_value", "amount": "1.00", "note": "As per books"}]
        answer = edit(harness, firm.preparer, before["return_id"], before["version"], entry)
        assert ok(answer, 200, "edit")["later_documents"] is None
        september.clear(["3.1(b).taxable_value"])
    assert _listed(september.draft([])) == []
    september.upload(["letter.csv"])
    assert _listed(september.now()) == _ids(september, ["letter.csv"])
    withdraw_ok(harness, firm.manager, firm.client_id, september.ids["letter.csv"], "Does not belong here")
    assert _listed(september.now()) == []
