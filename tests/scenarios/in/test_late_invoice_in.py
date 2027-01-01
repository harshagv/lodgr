"""An invoice that the supplier reports a month late is named, with the credit that no month has.

An invoice of 28 August is in the August books. The supplier reports it in September, so it is in September's GSTR-2B. August's
match has no GSTR-2B document for it, and September's has no register row, as only rows dated in the month are compared. So its
credit is in neither draft.

Decided by the user on 2026-12-31, for the time until a practising CA has answered: "asking a CA before changing any figure. Until
then: the September return names the invoice and the missing credit; the August advice is corrected." They were told the cost: the
figure stays too low until the CA answers. The rules below are Team 1's. The user was shown them in short on 2027-01-01, with the
cost: "It's a note, not a flag, so it can be overlooked." Asked "Accept all nine rules as I recommend them?", they answered: "Yes,
accept all".
Other sources: CLAUDE.md non-negotiables 1, 4 and 5; CGST Rules rule 36(4)(b) (no credit before the invoice is in GSTR-2B),
https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html
Golden: in-gstr3b-2026-09, README "Files that do not fit" 12 to 15.

**Open, for a practising CA:** in which month Table 4(A)(5) takes this credit. Nothing here rules it. The amounts below are what
Lodgr gives today; when the CA has answered, the rule and these cases change together.

Rules (Team 1, 2026-12-31)
==========================

1. **No figure changes,** in no month and in neither the match nor the draft, nor does an outcome, a category, an amount or ``missing``.
   No red flag, and nothing for the approver to acknowledge.
2. **Which documents.** An invoice or debit note of the period's GSTR-2B with ``itcavl`` "Y" and tax on it, that the match lists as
   ``missing_in_register``, when a purchase register of the client has the same document dated outside the period, in an earlier
   month or a later one, with the same taxable value and taxes.
   - The same document: supplier GSTIN, type, number without regard to upper and lower case, and financial year, as everywhere in the
     match. The two dates may differ.
   - Not one with ``itcavl`` "N", without tax or set aside for a ruling: no credit is missing because of the month. Not one that
     only a withdrawn register has. Not a credit note: its rule is ISS-0104's, and the month has no figure.
   - In several lines of one month on one register, say one for each tax rate, it is one document with their sum (ISS-0137, a proposal of 2027-01-01):
     tests/scenarios/in/test_document_in_several_lines_in.py rule 8, which has the cases.
   - With **other amounts** it is not named in the note, as an invoice with other amounts in the same month is not either. Its entry in
     the match says so (rule 5).
3. **The match** has one more finding in ``register_findings``, ``booked_in_another_month``: one for the run. ``lineage``: the register rows
   and the GSTR-2B documents. ``documents``: for each ``{"gstin", "document_type", "document_number", "booked_in", "credit"}``.
   ``document_number`` is as GSTR-2B writes it, ``booked_in`` the months of the rows as ``["2026-08"]``, each once and in order, and
   ``credit`` its tax as ``{igst, cgst, sgst, cess, total}``. The ``summary`` says how many there are and points at
   ``register_findings``.
4. **The GSTR-3B draft of that period** has the note of the same code (tests/scenarios/in/test_draft_notes_in.py): ``fields`` are the four of
   4(A)(5), and beside the usual keys it has ``documents``, as in the finding. A number can hold an identifier, so it is masked in the
   note as in ``missing`` (ISS-0094). ``message`` says how many there are, the credit in total that is not in the figure, that a
   person should check first that it was not claimed already, that the month is a question for a CA, and that until then it is
   entered by hand. It does not say that no month has the credit: Lodgr has not looked at what was filed.
5. **What the entries advise** (``suggested_fix``):
   - of a document of rule 2: the month it is booked in, not to book it again, and the rest as in the note;
   - booked in another month with other amounts: the month, and that the amounts differ;
   - an invoice or debit note of GSTR-2B dated outside the period that no register has: booking it with its own date does not bring
     its credit into this figure; that is entered by hand;
   - an invoice or debit note that only the register has (``missing_in_gstr2b``, August's side): ask the supplier to report it; if
     they do so in a later month, Lodgr takes the credit by itself in neither. It said "it stays out of eligible ITC until it appears in
     GSTR-2B and agrees with the register", which is not so. This is said of all of them, as Lodgr does not look into the
     GSTR-2B of other months.
6. **A month without a GSTR-2B** is unknown as ever (``document.gstr2b``). It changes nothing for the other month.

NOT COVERED: a document that the books date in another financial year than GSTR-2B does. A credit that was claimed by hand in the month
it is booked in: the note is there all the same, which is why it says to check.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from tests.acceptance_support import Harness
from tests.m2_support import document_bytes, result_data
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Firm,
    expected,
    figures,
    flagged_fields,
    get_return,
    in_document,
    lineage_name,
    put_documents,
    reconciled,
    request_draft,
    return_id_of,
    seed_firm,
    sorted_refs,
    withdraw_ok,
)

CODE = "booked_in_another_month"
AUGUST, SEPTEMBER = ("2026-08-01", "2026-08-31"), ("2026-09-01", "2026-09-30")
ITC = [f"4(A)(5).{column}" for column in ("integrated_tax", "central_tax", "state_ut_tax", "cess")]
GOLDEN = {f["field"]: f["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
HEADER, *ROWS = in_document(PURCHASE_REGISTER).decode().splitlines()
STEEL, TOOLS = "29ZZZCS1001A1ZG", "27ZZZCM2002B1ZL"
LATE = "SS/26-27/0451"  # line 2 of the register, CGST 9,000.00 and SGST 9,000.00
assert LATE in ROWS[0]
NINE_THOUSAND_EACH = {
    "igst": "0.00",
    "cgst": "9000.00",
    "sgst": "9000.00",
    "cess": "0.00",
    "total": "18000.00",
}
Docdata = dict[str, Any]


def _books(change: Callable[[str], str] = lambda row: row, day: str = "28-08-2026") -> bytes:
    """The golden register with SS/26-27/0451 dated ``day`` and its row changed by ``change``."""
    late = change(ROWS[0].replace("05-09-2026", day))
    return "".join(f"{row}\n" for row in [HEADER, late, *ROWS[1:]]).encode()


def _invoice(docdata: Docdata, number: str = LATE) -> dict[str, Any]:
    (found,) = [inv for supplier in docdata["b2b"] for inv in supplier["inv"] if inv["inum"] == number]
    invoice: dict[str, Any] = found
    return invoice


def _reported(change: Callable[[Docdata], object] = lambda docdata: None) -> bytes:
    """September's GSTR-2B with SS/26-27/0451 of 28 August, changed by ``change``."""
    body = json.loads(in_document(GSTR2B))
    _invoice(body["data"]["docdata"])["dt"] = "28-08-2026"
    change(body["data"]["docdata"])
    return json.dumps(body).encode()


def _of_august() -> bytes:
    """August's GSTR-2B: MT-7000 of 10 August (100.00, IGST 18.00), and not SS/26-27/0451."""
    body = json.loads(in_document(GSTR2B))
    supplier = copy.deepcopy(next(s for s in body["data"]["docdata"]["b2b"] if s["ctin"] == TOOLS))
    supplier["supprd"] = "082026"
    supplier["inv"] = [
        supplier["inv"][0] | {"inum": "MT-7000", "dt": "10-08-2026", "txval": 100, "igst": 18, "val": 118}
    ]
    body["data"] |= {"rtnprd": "082026", "gendt": "14-09-2026", "docdata": {"b2b": [supplier]}}
    return json.dumps(body).encode()


class Clients:
    """Clients of the golden firm in one app, each with the golden sales register and files of its own."""

    def __init__(self, h: Harness) -> None:
        self.h, self.firm, self.count = h, seed_firm(h, IN_DATASET, PEOPLE_IN), 0

    def client(self, files: dict[str, bytes]) -> tuple[Firm, dict[str, str]]:
        self.count += 1
        client_id = f"in-ret-late-{self.count}"
        self.h.seed_client(self.firm.tenant_id, client_id, "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        firm = replace(self.firm, client_id=client_id, files={})
        return firm, put_documents(self.h, firm, {SALES_REGISTER: in_document(SALES_REGISTER)} | files)

    def match(self, firm: Firm, period: tuple[str, str] = SEPTEMBER) -> dict[str, Any]:
        return reconciled(self.h, firm, "gstr2b_itc", period)

    def draft(self, firm: Firm, period: tuple[str, str] = SEPTEMBER) -> dict[str, Any]:
        task = request_draft(self.h, firm.preparer, firm, "GSTR-3B", *period)
        return get_return(self.h, firm.preparer, return_id_of(task))


def _said(found: list[dict[str, Any]] | None, key: str) -> list[dict[str, Any]]:
    """The findings of a match (``key`` "finding") or the notes of a return ("code") of this kind."""
    return [x for x in found or [] if x[key] == CODE]


def _note(ret: dict[str, Any]) -> dict[str, Any]:
    notes = _said(ret["notes"], "code")
    assert len(notes) == 1, "the draft does not say that an invoice is booked in another month"
    return notes[0]


def _count_and_credit(note: dict[str, Any], count: int, credit: str) -> None:
    message = note["message"].replace(",", "")
    assert re.search(rf"\b{count}\b", message) and credit in message, message
    assert [w for w in ("CA", "by hand", "already") if w not in message] == [], message


def _entry(match: dict[str, Any], number: str) -> dict[str, Any]:
    (entry,) = [m for m in result_data(match)["mismatches"] if m["document_number"] == number]
    found: dict[str, Any] = entry
    return found


def _late(**change: object) -> dict[str, Any]:
    return {
        "gstin": STEEL,
        "document_type": "invoice",
        "document_number": LATE,
        "booked_in": ["2026-08"],
        "credit": NINE_THOUSAND_EACH,
    } | change


def test_september_names_the_invoice_and_the_credit_that_is_not_in_its_figure(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 12. Source: the user's decision; rules 1 to 5. SS/26-27/0451 of 28 August
    (CGST 9,000.00, SGST 9,000.00) is in the August books and in September's GSTR-2B. The draft notes it with its month and
    its credit of 18,000.00, and cites both places. The match says the same, in a finding and in its summary; its entry
    names August. Nothing is flagged or missing. The amounts are today's, not a ruling: CGST and SGST -900.00, which is the
    credit note SS/CN/0032 without the invoice."""
    clients = Clients(harness)
    firm, _ = clients.client({"books.csv": _books(), "september.json": _reported()})
    ret = clients.draft(firm)
    amounts = {field: f["amount"] for field, f in figures(ret).items()}
    assert amounts == GOLDEN | {"4(A)(5).central_tax": "-900.00", "4(A)(5).state_ut_tax": "-900.00"}
    assert (ret["outcome"], ret["missing"], flagged_fields(ret)) == ("ok", [], [])

    cited = sorted_refs(
        [
            {"file": "books.csv", "locator": "line:2"},
            {"file": "september.json", "locator": "/data/docdata/b2b/0/inv/0"},
        ]
    )
    note = _note(ret)
    assert set(note) == {"code", "message", "fields", "lineage", "documents"}
    assert (note["fields"], note["documents"]) == (ITC, [_late()])
    assert sorted_refs([lineage_name(x, firm.files) for x in note["lineage"]]) == cited
    _count_and_credit(note, 1, "18000.00")

    match = clients.match(firm)
    (finding,) = _said(result_data(match)["register_findings"], "finding")
    assert finding["documents"] == [_late()] and finding["suggested_fix"].strip()
    assert sorted_refs([lineage_name(x, firm.files) for x in finding["lineage"]]) == cited
    assert "another month" in match["summary"] and "register_findings" in match["summary"]
    entry = _entry(match, LATE)
    assert (entry["category"], entry["amount"]) == ("missing_in_register", "18000.00")
    advice = entry["suggested_fix"]
    assert [w for w in ("August", "CA", "by hand", "again") if w not in advice] == [], advice


def test_august_does_not_promise_the_credit(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 13. Source: the user's decision ("the August advice is corrected"); rules 5 and
    6. August's match holds the invoice as before. Its advice no longer says that the credit comes when the supplier reports
    the invoice, but that a later month does not take it by itself, and what a person does. August's draft has no such note.
    With no GSTR-2B for August that month is unknown, and September names the invoice all the same."""
    clients = Clients(harness)
    files = {"books.csv": _books(), "september.json": _reported()}
    firm, _ = clients.client(files | {"august.json": _of_august()})
    match = clients.match(firm, AUGUST)
    assert match["outcome"] == "ok", match["summary"]
    entry = _entry(match, LATE)
    assert (entry["category"], entry["amount"]) == ("missing_in_gstr2b", "18000.00")
    advice = entry["suggested_fix"]
    assert "until it appears" not in advice, advice
    assert [w for w in ("later month", "4(A)(5)", "CA", "by hand") if w not in advice] == [], advice
    assert _said(clients.draft(firm, AUGUST)["notes"], "code") == []

    firm, _ = clients.client(files)
    assert "document.gstr2b" in clients.draft(firm, AUGUST)["missing"]
    note = _note(clients.draft(firm))
    assert note["documents"] == [_late()]


def test_which_documents_are_named(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 14. Source: rules 2 to 4. Named, each in September: an invoice booked in
    October; one whose dates differ; one that the books write in small letters, shown as GSTR-2B writes it; one that two registers have,
    once; a debit note; and two documents, each by itself, with what they come to together. A number with a PAN in it is
    masked in the note."""
    pan = "ZZZPK1234Q"

    def debit_note(docdata: Docdata) -> None:
        invoice = _invoice(docdata)
        docdata["b2b"][0]["inv"].remove(invoice)
        note = {k: v for k, v in invoice.items() if k not in ("inum", "typ")}
        docdata["cdnr"][0]["nt"].append(note | {"ntnum": LATE, "typ": "D", "suptyp": "R"})
        docdata["b2b"] = [supplier for supplier in docdata["b2b"] if supplier["inv"]]

    def second(docdata: Docdata) -> None:
        _invoice(docdata, "MT-7781").update(inum=f"{pan}/7", dt="29-08-2026")

    two = _books().replace(b"MT-7781,08-09-2026", f"{pan}/7,29-08-2026".encode())
    other_register = f"{HEADER}\n{ROWS[0].replace('05-09-2026', '28-08-2026')}\n".encode() + (
        f"{STEEL},ZZZ Steel Traders,Invoice,SS/26-27/0398,11-08-2026,29,100.00,0.00,9.00,9.00,0.00,118.00\n".encode()
    )
    cases: dict[str, tuple[list[bytes], bytes, list[dict[str, Any]]]] = {
        "booked in October": ([_books(day="03-10-2026")], _reported(), [_late(booked_in=["2026-10"])]),
        "another date in GSTR-2B": (
            [_books()],
            _reported(lambda docdata: _invoice(docdata).update(dt="02-09-2026")),
            [_late()],
        ),
        "small letters": ([_books(lambda row: row.replace(LATE, LATE.lower()))], _reported(), [_late()]),
        "two registers": ([_books(), other_register], _reported(), [_late()]),
        "debit note": (
            [_books(lambda row: row.replace(",Invoice,", ",Debit Note,"))],
            _reported(debit_note),
            [_late(document_type="debit_note")],
        ),
    }
    clients = Clients(harness)
    for name, (books, statement, want) in cases.items():
        registers = {f"books-{n}.csv": raw for n, raw in enumerate(books)}
        firm, _ = clients.client(registers | {"september.json": statement})
        found = [x["documents"] for x in _said(clients.draft(firm)["notes"], "code")]
        assert found == [want], name

    firm, _ = clients.client({"books.csv": two, "september.json": _reported(second)})
    note = _note(clients.draft(firm))
    named = {d["gstin"]: d for d in note["documents"]}
    assert len(note["documents"]) == 2 and named[STEEL] == _late()
    tools = {"igst": "45000.00", "cgst": "0.00", "sgst": "0.00", "cess": "0.00", "total": "45000.00"}
    assert (named[TOOLS]["credit"], named[TOOLS]["booked_in"]) == (tools, ["2026-08"])
    assert pan not in json.dumps(note) and named[TOOLS]["document_number"].endswith("/7")
    _count_and_credit(note, 2, "63000.00")


def test_documents_whose_credit_is_not_missing_for_the_month_are_not_named(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, in-reco-2026q2 README sections 2a and 3c. Source: rule 2. Booked in August and in September's GSTR-2B, and
    not named: with ``itcavl`` "N"; without tax; under reverse charge, which awaits a ruling; under another supplier, as
    another type or dated a year earlier, which is another document; on a register that was withdrawn; with other amounts; and a
    credit note, for which the month has no figure (ISS-0104). So it is today, and it stays so."""
    zero = ROWS[0].replace("9000.00,9000.00,0.00,118000.00", "0.00,0.00,0.00,100000.00")
    assert zero != ROWS[0]
    cases: dict[str, tuple[bytes, bytes]] = {
        "not available": (_books(), _reported(lambda docdata: _invoice(docdata).update(itcavl="N"))),
        "no tax": (
            _books(lambda _: zero.replace("05-09-2026", "28-08-2026")),
            _reported(lambda docdata: _invoice(docdata).update(cgst=0, sgst=0, val=100000)),
        ),
        "reverse charge": (_books(), _reported(lambda docdata: _invoice(docdata).update(rev="Y"))),
        "another supplier": (_books(lambda row: row.replace(STEEL, TOOLS)), _reported()),
        "another type": (_books(lambda row: row.replace(",Invoice,", ",Debit Note,")), _reported()),
        "another financial year": (_books(day="28-08-2025"), _reported()),
        "other amounts": (
            _books(
                lambda row: row.replace("100000.00,0.00,9000.00,9000.00", "90000.00,0.00,8100.00,8100.00")
            ),
            _reported(),
        ),
        "credit note": (
            in_document(PURCHASE_REGISTER).replace(b"SS/CN/0032,20-09-2026", b"SS/CN/0032,28-08-2026"),
            in_document(GSTR2B),
        ),
    }
    clients = Clients(harness)
    for name, (books, statement) in cases.items():
        firm, _ = clients.client({"books.csv": books, "september.json": statement})
        found, ret = result_data(clients.match(firm)).get("register_findings"), clients.draft(firm)
        assert (_said(found, "finding"), _said(ret["notes"], "code")) == ([], []), name
        missing = [f"match.gstr2b_credit_note:{STEEL}/SS/CN/0032"] if name == "credit note" else []
        missing = ["ruling.gstr2b_reverse_charge"] if name == "reverse charge" else missing
        assert ret["missing"] == missing, name

    firm, ids = clients.client({"books.csv": _books(), "september.json": _reported()})
    withdraw_ok(harness, firm.manager, firm.client_id, ids["books.csv"], "Not the right one")
    put_documents(harness, firm, {"without.csv": "".join(f"{row}\n" for row in [HEADER, *ROWS[1:]]).encode()})
    assert _said(clients.draft(firm)["notes"], "code") == []


def test_advice_where_booking_does_not_bring_the_credit(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 15. Source: rule 5. SS/26-27/0451 of 28 August is in September's GSTR-2B. Booked in
    August at 90,000.00 in place of 1,00,000.00: the advice names August and says that the amounts differ. Not booked at all: it says that the
    figure takes it only by hand, as a row of August is not compared in September. VL/889 of 15 September, not booked either, has the
    advice it always had: that one can be booked."""
    clients = Clients(harness)
    other = _books(lambda row: row.replace("100000.00,0.00,9000.00,9000.00", "90000.00,0.00,8100.00,8100.00"))
    firm, _ = clients.client({"books.csv": other, "september.json": _reported()})
    advice = _entry(clients.match(firm), LATE)["suggested_fix"]
    assert [w for w in ("August", "amounts") if w not in advice] == [], advice

    without = "".join(f"{row}\n" for row in [HEADER, *ROWS[1:]]).encode()
    firm, _ = clients.client({"books.csv": without, "september.json": _reported()})
    match = clients.match(firm)
    advice = _entry(match, LATE)["suggested_fix"]
    assert [w for w in ("outside", "4(A)(5)", "by hand") if w not in advice] == [], advice
    assert _entry(match, "VL/889")["suggested_fix"] not in ("", advice)
    assert _said(result_data(match).get("register_findings"), "finding") == []


def test_golden_month_has_no_such_note(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, in-reco-2026q2 README section 4g. Source: rule 2. Rows of August that September's GSTR-2B does not have
    are no reason for a note."""
    august = f"{STEEL},ZZZ Steel Traders,Invoice,SS/26-27/0398,11-08-2026,29,5000.00,0.00,450.00,450.00,0.00,5900.00\n"
    clients = Clients(harness)
    books = in_document(PURCHASE_REGISTER) + august.encode()
    firm, _ = clients.client({"books.csv": books, GSTR2B: document_bytes("in-reco-2026q2", GSTR2B)})
    ret = clients.draft(firm)
    assert {field: f["amount"] for field, f in figures(ret).items()} == GOLDEN
    assert ret["notes"] == []
