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
The other way round, an invoice that is booked a month late, and a wrong date in the books: rules 7 to 12.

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
   - In several lines of one month on one register, say one for each tax rate, it is one document with their sum (ISS-0137):
     tests/scenarios/in/test_document_in_several_lines_in.py rule 8, which has the cases.
   - With **other amounts** it is not named in the note, as an invoice with other amounts in the same month is not either. Its entry in
     the match says so (rule 5).
   - Not one that another month has on both sides: its credit is in that month (rule 8, 2027-01-01).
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
   - of a document of rule 2: the month it is booked in, not to book it again, and the rest as in the note (and first the date,
     where rule 11 says so);
   - booked in another month with other amounts: the month, and that the amounts differ;
   - an invoice or debit note of GSTR-2B dated outside the period that no register has: booking it with its own date does not bring
     its credit into this figure; that is entered by hand;
   - an invoice or debit note that only the register has (``missing_in_gstr2b``, August's side): ask the supplier to report it; if
     they do so in a later month, Lodgr takes the credit by itself in neither. It said "it stays out of eligible ITC until it appears in
     GSTR-2B and agrees with the register", which is not so. This is said where no GSTR-2B has it; if another month's does, rule 10.
6. **A month without a GSTR-2B** is unknown as ever (``document.gstr2b``). It changes nothing for the other month.

Booked a month late (ISS-0149), and a wrong date in the books (ISS-0150)
=======================================================================

The supplier reports the invoice of 28 August on time, and the firm books it with September's papers under 3 September, the day of
booking. August's GSTR-2B has it and September's books have it, so its credit is in neither draft. September's return said nothing, and
its match said to ask the supplier to report what they had reported.

Decided by the user on 2027-01-01 (ISS-0149): asked "Accept all ten open points as I recommend them?", of which this is one, they answered:
"Yes, accept all". They had been shown: "the return of the month in which the invoice is booked names it and the missing credit; it
costs one more note for each case, which nobody has to acknowledge, and no figure changes." The details below are Team 1's (2027-01-01),
and so is all of ISS-0150. Golden: README "Files that do not fit" 50 to 59. Rule 1 holds here too, and the month in which
Table 4(A)(5) takes the credit is as open as above.

7. **Which documents.** An invoice or debit note of the period's books with tax on it, that the match lists as ``missing_in_gstr2b``,
   when a GSTR-2B for a month outside the period has the document by rule 2, with the same taxable value and taxes and ``itcavl`` "Y".
   - A GSTR-2B for an earlier month or a later one, any that Lodgr has of this client and that is not withdrawn. Rule 2 has the
     financial year, so nothing else says how far back. Of two that differ for one month each is looked into. One whose documents
     cannot be read is as if it were not there; the run is not unknown because of it.
   - Not one that is set aside for a ruling there, not one with ``itcavl`` "N", without tax or with other amounts, and not a credit
     note. Nor a second row of a document that the period's own GSTR-2B has. Rules 10 and 12 have what is said of these.
8. **A credit that one month has is not missing.** When any month has the document on both sides, in its GSTR-2B with ``itcavl`` "Y" and in
   the books with the same amounts, its credit is in that month's figure, and neither note names it in any other month. So it is with
   one that comes with September's register under its own date, 28 August; with one that is booked under both dates; and with one
   that the GSTR-2Bs of two months have. If that month has no figure for another reason, its own return says which.
   A month has on both sides what its own match pairs. That goes by supplier, type and number and not by the financial year, so an invoice
   of 28 March in April's GSTR-2B is paired with a row of 3 April. April's figure has the credit then, also if the books have the invoice
   under 28 March as well, and March's return does not call it missing.
   The entry of a document that GSTR-2B has for another month as well says which month has the credit, and that it is not entered here.
   Lodgr goes by the files it has now, and not by what was drafted, exported or filed. A month that was drafted before has the credit
   when it is drafted again. Until then its return lists the new register in ``later_documents``
   (tests/scenarios/test_documents_after_the_draft.py).
9. **The finding and the note** are ``reported_in_another_month``, in all else as in rules 3 and 4: one for the run, with every row and
   every GSTR-2B document cited. In ``documents`` it has ``reported_in``, the months of those GSTR-2Bs, in place of ``booked_in``. A
   document is there once with its credit once, however often it was booked or reported.
   A code of its own, because it says another thing: here the books of the period have the document, there its GSTR-2B. One return can
   have both, for different documents. **And two returns can name the same credit,** each from its side. They show it with the same
   number, as GSTR-2B writes it, and the same amounts, and each of the two messages says that the return for the other month can name
   it too and that it is claimed once.
   No figure rests on the GSTR-2B of another month. So when that is withdrawn, the return is not flagged
   (tests/scenarios/test_document_withdrawal.py item 5), and its next draft has no such note.

   | 18,000.00, reported in August, booked in September | September's return | August's, as it was drafted or exported before | August's, drafted again |
   |---|---|---|---|
   | under the day of booking, 3 September | the note: in August's GSTR-2B | nothing | the note of rule 4: booked in September |
   | under its own date, 28 August | nothing | nothing but ``later_documents`` | it is in the figure |

10. **What the entry advises** for a document that only the books have (``missing_in_gstr2b``). The first line that fits:

    | | the advice |
    |---|---|
    | another month has it on both sides, by another row (rule 8) | which month; that it is booked more than once, and nothing is to be claimed for this row |
    | the period's own GSTR-2B has it, and the books have it in more rows than this one | that, and to compare the rows with the supplier's document |
    | a document of rule 7 | which month, and whether it is an earlier or a later one; the rest as in the note |
    | another month's GSTR-2B has it, but set aside, with other amounts, with ``itcavl`` "N" or without tax | which month, and which of these it is |
    | another month's GSTR-2B has one like it, but of another financial year | which month, and to compare the date first. By rule 2 it is another document, so no note names it |
    | no GSTR-2B has it, and Lodgr has none for the month before the period, or cannot read it | that month, and to look there first; then the next line |
    | no GSTR-2B has it | ask the supplier to report it, as in rule 5 |

    **Nobody is sent to a supplier who has reported the document:** only the last two lines say to ask them to report it.
11. **The date first** (ISS-0150). Where GSTR-2B dates a document in the month that it reports it for, and the books date it in another, the
    right date in the books brings its credit by itself. So its entry, the finding and the note, each of the two, say first: compare the
    date with the supplier's document; if the books have another one, the day of booking for instance, correct it, upload the register
    again and only then withdraw the old one (as item 12 of tests/scenarios/in/test_sales_registers_in.py has it); then Lodgr takes the
    credit by itself in the month whose GSTR-2B has it, once that return is drafted again. Only after that come the CA and the entry by
    hand, for a date that is right and for a return that is filed already. An entry with other amounts says the same of date and amounts.
    It is not said where the right date would not help: of an invoice of 28 August in September's GSTR-2B (rule 2's own case). The finding
    and the note speak of all their documents at once. They say it if it goes for one of them, and for which ones it goes.
    A date whose day and month are exchanged (ISS-0145) is one such date, and nothing here looks for the reason.
12. **Debit notes** are like invoices. **A credit note** is not named: nothing is missing, as it lowers the credit, and the month whose GSTR-2B
    has it says so and has no figure until it is settled (ISS-0104). Its entry in the month of the books says which month that is and
    that its match says what to do. It does not say to ask the supplier to report it, nor to enter anything by hand here.

NOT COVERED: a document that the books date in another financial year than GSTR-2B does, but for the advice in rule 10. One that is booked in
another month and under another supplier's GSTIN or number as well. A credit that was claimed by hand in the month it is booked in: the
note is there all the same, which is why it says to check. One number twice in the GSTR-2B of one month: in one financial year a supplier
uses it once (CGST Rules rule 46(b)), and of two years they are two documents.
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
    bring_to,
    expected,
    figures,
    flagged_fields,
    get_return,
    in_document,
    lineage_name,
    ok,
    older_gstr2b,
    put_documents,
    reconciled,
    reopen,
    request_draft,
    return_id_of,
    says_how_to_withdraw,
    seed_firm,
    sorted_refs,
    withdraw_ok,
    withdrawn_ids,
)

CODE = "booked_in_another_month"
EARLY = "reported_in_another_month"  # the same from the side of the books: rule 9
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


def _on_time(change: Callable[[Docdata], object] = lambda docdata: None, month: str = "082026") -> bytes:
    """August's GSTR-2B with SS/26-27/0451 of 28 August after MT-7000, changed by ``change``. Or another ``month``'s."""
    body, steel = json.loads(_of_august()), json.loads(_reported())["data"]["docdata"]["b2b"][0]
    body["data"]["docdata"]["b2b"].append(steel | {"supprd": month})
    change(body["data"]["docdata"])
    body["data"]["rtnprd"] = month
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


def _said(found: list[dict[str, Any]] | None, key: str, code: str = CODE) -> list[dict[str, Any]]:
    """The findings of a match (``key`` "finding") or the notes of a return ("code") of this kind."""
    return [x for x in found or [] if x[key] == code]


def _note(ret: dict[str, Any], code: str = CODE) -> dict[str, Any]:
    notes = _said(ret["notes"], "code", code)
    assert len(notes) == 1, f"the draft does not say that an invoice is {code.replace('_', ' ')}"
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


# -- booked a month late, and a wrong date in the books (ISS-0149, ISS-0150) ------------------------

OF_AUGUST = f"{TOOLS},ZZZ Tools and Moulds,Invoice,MT-7000,10-08-2026,29,100.00,18.00,0.00,0.00,0.00,118.00\n".encode()
DAY_OF_BOOKING = "03-09-2026"
SEPTEMBERS_ITC = ["46400.00", "-900.00", "-900.00", "0.00"]  # without SS/26-27/0451
TWICE = re.compile(r"\btwice\b|\bmore than (once|one row)\b|\bsecond time\b")


def _itc(ret: dict[str, Any]) -> list[str | None]:
    return [figures(ret)[field]["amount"] for field in ITC]


def _early(**change: object) -> dict[str, Any]:
    """SS/26-27/0451 as the month of the books names it."""
    entry = {k: v for k, v in _late().items() if k != "booked_in"}
    return entry | {"reported_in": ["2026-08"]} | change


ASK = r"\bask\b.*\bto report\b"  # the supplier, for a document that no GSTR-2B has
BY_HAND = r"\bby hand\b"


def _tells(advice: str, what: str) -> bool:
    """Whether a part of a sentence says to do ``what``. "Nothing is to be entered by hand" does not."""
    parts = re.split(r"[.,:;]\s+", advice)
    unless = r"\b(not|no|never|nothing|nor)\b"
    return any(re.search(what, x, re.I) and not re.search(unless, x, re.I) for x in parts)


def _says_it_is_one_credit(message: str) -> None:
    """``message`` says that the return for the other month can name this credit too, and that it is claimed once (rule 9)."""
    sentences = re.split(r"(?<=\.)\s+", message)
    other = r"(?=.*\breturns?\b)(?=.*\b(other|another|both|two)\b).*\b(same|too|also|both|as well)\b"
    claimed = r"\b(claim|add|enter)\w*\b.*\b(once|only one|one of the two|not (in )?both|not twice)\b"
    for words in (other, claimed):
        assert any(re.search(words, x) for x in sentences), message


def _says_the_date_first(text: str) -> None:
    """``text`` says how a wrong date is found and put right, and what comes of it, before it speaks of a CA (rule 11)."""
    before, _, after = text.partition("CA")
    assert after and re.search(r"\bdate\b", before), f"no word on the date before the CA: {text}"
    says_how_to_withdraw(before)
    assert re.search(r"\bby itself\b|\bautomatically\b", before), text


def _not_of_the_date(text: str) -> None:
    assert not re.search(r"\bwithdr", text), f"the right date would not bring this credit: {text}"


def _silent(
    clients: Clients, firm: Firm, itc: list[str], period: tuple[str, str] = SEPTEMBER
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The draft of ``period``, with this ``itc`` and neither note, and its match, which has no such finding."""
    ret, match = clients.draft(firm, period), clients.match(firm, period)
    found = result_data(match).get("register_findings")
    for code in (CODE, EARLY):
        assert (_said(ret["notes"], "code", code), _said(found, "finding", code)) == ([], []), period
    assert (ret["outcome"], ret["missing"], flagged_fields(ret), _itc(ret)) == ("ok", [], [], itc), period
    return ret, match


def test_an_invoice_booked_a_month_after_it_was_reported_is_named(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 50. Source: the user's decision of 2027-01-01; rules 7, 9 and 10.
    SS/26-27/0451 of 28 August (CGST 9,000.00, SGST 9,000.00) is in August's GSTR-2B. August is drafted and exported without it, as the books
    do not have it yet. It comes with September's register under 3 September. September's draft notes it with the month that has it and its
    credit of 18,000.00, and cites both places; no figure changes and nothing is flagged or missing. The match says the same, and its
    entry no longer says to ask the supplier to report it. August's return stays as it is. Reopened and drafted again, it names
    the same credit from its side, and both say that it is claimed once."""
    clients = Clients(harness)
    august = {"august.csv": f"{HEADER}\n".encode() + OF_AUGUST, "august.json": _on_time()}
    firm, _ = clients.client(august)
    first, _ = _silent(clients, firm, ["18.00", "0.00", "0.00", "0.00"], AUGUST)
    bring_to(harness, firm, first["return_id"], "exported")

    put_documents(harness, firm, {"books.csv": _books(day=DAY_OF_BOOKING), "september.json": older_gstr2b()})
    ret = clients.draft(firm)
    amounts = {field: f["amount"] for field, f in figures(ret).items()}
    assert amounts == GOLDEN | {"4(A)(5).central_tax": "-900.00", "4(A)(5).state_ut_tax": "-900.00"}
    assert (ret["outcome"], ret["missing"], flagged_fields(ret)) == ("ok", [], [])

    cited = sorted_refs(
        [
            {"file": "books.csv", "locator": "line:2"},
            {"file": "august.json", "locator": "/data/docdata/b2b/1/inv/0"},
        ]
    )
    note = _note(ret, EARLY)
    assert set(note) == {"code", "message", "fields", "lineage", "documents"}
    assert (note["fields"], note["documents"]) == (ITC, [_early()])
    assert sorted_refs([lineage_name(x, firm.files) for x in note["lineage"]]) == cited
    _count_and_credit(note, 1, "18000.00")

    match = clients.match(firm)
    (finding,) = _said(result_data(match)["register_findings"], "finding", EARLY)
    assert finding["documents"] == [_early()] and finding["suggested_fix"].strip()
    assert sorted_refs([lineage_name(x, firm.files) for x in finding["lineage"]]) == cited
    assert "another month" in match["summary"] and "register_findings" in match["summary"]
    entry = _entry(match, LATE)
    assert (entry["category"], entry["amount"]) == ("missing_in_gstr2b", "18000.00")
    advice = entry["suggested_fix"]
    assert [w for w in ("August", "earlier", "CA", "by hand") if w not in advice] == [], advice
    assert not _tells(advice, ASK), advice

    exported = get_return(harness, firm.preparer, first["return_id"])
    assert (exported["state"], exported["notes"], exported["content"]) == ("exported", [], first["content"])
    ok(reopen(harness, firm.manager, first["return_id"]), 200, "reopen")
    again = clients.draft(firm, AUGUST)
    assert _itc(again) == _itc(first) and _said(again["notes"], "code", EARLY) == []
    other = _note(again)
    assert other["documents"] == [_late(booked_in=["2026-09"])]
    for message in (note["message"], other["message"]):
        _says_it_is_one_credit(message)


def test_a_credit_that_one_month_has_is_not_named_as_missing(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 51. Source: rules 8 and 10. SS/26-27/0451 is in August's GSTR-2B and
    in the books under 28 August, so August's figure has its 9,000.00 + 9,000.00, and neither return names it: when it came with
    September's register under that date; when September's books have it a second time under 3 September; when September's GSTR-2B has it a
    second time. The entry of the second booking says that it is one, and asks nobody for anything. The entry of the second report names
    August. Neither says to enter it. So it is for a second row in the month whose GSTR-2B has it, and nobody is asked to report it either
    when there are two rows and neither has GSTR-2B's amounts."""
    second = ROWS[0].replace("05-09-2026", DAY_OF_BOOKING).encode() + b"\n"
    clients = Clients(harness)
    cases = {
        "own date": (_books(), older_gstr2b()),
        "booked twice": (_books() + second, older_gstr2b()),
        "reported twice": (_books(), _reported()),
    }
    for name, (books, statement) in cases.items():
        firm, _ = clients.client({"books.csv": books, "august.json": _on_time(), "september.json": statement})
        _silent(clients, firm, ["0.00", "9000.00", "9000.00", "0.00"], AUGUST)
        _, match = _silent(clients, firm, SEPTEMBERS_ITC)
        if name != "own date":
            advice = _entry(match, LATE)["suggested_fix"]
            assert "August" in advice and not _tells(advice, BY_HAND) and not _tells(advice, ASK), advice
            assert name == "reported twice" or TWICE.search(advice), advice

    firm, _ = clients.client(
        {"books.csv": in_document(PURCHASE_REGISTER) + second, GSTR2B: in_document(GSTR2B)}
    )
    _, match = _silent(clients, firm, [GOLDEN[field] for field in ITC])
    advice = _entry(match, LATE)["suggested_fix"]
    assert TWICE.search(advice) and not _tells(advice, ASK), advice

    sixty = ROWS[0].replace(
        "100000.00,0.00,9000.00,9000.00,0.00,118000.00", "60000.00,0.00,5400.00,5400.00,0.00,70800.00"
    )
    thirty = ROWS[0].replace(
        "100000.00,0.00,9000.00,9000.00,0.00,118000.00", "30000.00,0.00,2700.00,2700.00,0.00,35400.00"
    )
    books = "".join(f"{row}\n" for row in [HEADER, sixty, thirty, *ROWS[1:]]).encode()
    firm, _ = clients.client({"books.csv": books, GSTR2B: in_document(GSTR2B)})
    _, match = _silent(clients, firm, SEPTEMBERS_ITC)
    entries = [m for m in result_data(match)["mismatches"] if m["document_number"] == LATE]
    assert entries and not any(_tells(m["suggested_fix"], ASK) for m in entries), entries


def test_a_month_has_a_credit_also_by_a_row_of_the_next_financial_year(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 59. Source: rules 8 and 10. April's GSTR-2B has SS/26-27/0451 of 28 March, and
    the books have it under 28 March and under 3 April. April's match takes the row of 3 April, so April's figure has the 9,000.00 + 9,000.00.
    March's match does not name the other row as missing. Its entry says that April has the credit and that the invoice is booked more than
    once; it asks nobody for anything and says to enter nothing by hand, as that would be the same credit twice."""
    march, april = ("2026-03-01", "2026-03-31"), ("2026-04-01", "2026-04-30")
    lacks_it = json.loads(_of_august())
    lacks_it["data"]["rtnprd"] = "032026"
    rows = [ROWS[0].replace("05-09-2026", day) for day in ("28-03-2026", "03-04-2026")]
    files = {
        "books.csv": "".join(f"{row}\n" for row in [HEADER, *rows]).encode(),
        "march.json": json.dumps(lacks_it).encode(),
        "april.json": _on_time(lambda docdata: _invoice(docdata).update(dt="28-03-2026"), "042026"),
    }
    clients = Clients(harness)
    firm, _ = clients.client(files)
    of_march, of_april = clients.match(firm, march), clients.match(firm, april)
    assert result_data(of_april)["totals"]["eligible_itc"]["total"] == "18000.00"
    for match in (of_march, of_april):
        assert (result_data(match).get("register_findings") or []) == []
    advice = _entry(of_march, LATE)["suggested_fix"]
    assert "April" in advice and TWICE.search(advice), advice
    assert not _tells(advice, BY_HAND) and not _tells(advice, ASK), advice


def test_which_documents_of_the_books_are_named(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 52. Source: rules 7 and 9. Named in the month of the books, each with
    its credit once: an invoice that a later month's GSTR-2B has; one that June's and October's have; one that is booked twice in the month; a debit
    note; one that the books write in small letters, shown as GSTR-2B writes it; one that only the second of two GSTR-2Bs for August has. And on
    one return both notes, each with its own document and credit: 18,000.00 reported in August, 45,000.00 booked in August, here with a PAN
    in its number, which is masked."""
    pan = "ZZZPK1234Q"

    def debit_note(docdata: Docdata) -> None:
        invoice = docdata["b2b"].pop()["inv"][0]
        note = {k: v for k, v in invoice.items() if k not in ("inum", "typ")} | {"ntnum": LATE, "typ": "D"}
        steel = json.loads(in_document(GSTR2B))["data"]["docdata"]["cdnr"][0]
        docdata["cdnr"] = [steel | {"supprd": "082026", "nt": [note | {"suptyp": "R"}]}]

    booked = _books(day=DAY_OF_BOOKING)
    twice = booked + ROWS[0].replace("05-09-2026", "04-09-2026").encode() + b"\n"
    june = _on_time(lambda docdata: _invoice(docdata).update(dt="28-06-2026"), "062026")
    october = _on_time(month="102026")
    september, august = older_gstr2b(), _on_time()
    cases: dict[str, tuple[tuple[str, str], bytes, list[bytes], dict[str, Any], int]] = {
        "a later month": (AUGUST, _books(), [_of_august(), _reported()], _early(reported_in=["2026-09"]), 2),
        "two months": (
            SEPTEMBER,
            booked,
            [october, september, june],
            _early(reported_in=["2026-06", "2026-10"]),
            3,
        ),
        "booked twice": (SEPTEMBER, twice, [august, september], _early(), 3),
        "debit note": (
            SEPTEMBER,
            _books(lambda row: row.replace(",Invoice,", ",Debit Note,"), DAY_OF_BOOKING),
            [_on_time(debit_note), september],
            _early(document_type="debit_note"),
            2,
        ),
        "small letters": (
            SEPTEMBER,
            _books(lambda row: row.replace(LATE, LATE.lower()), DAY_OF_BOOKING),
            [august, september],
            _early(),
            2,
        ),
        "two for August": (SEPTEMBER, booked, [_of_august(), august, september], _early(), 2),
    }
    clients = Clients(harness)
    for name, (period, books, statements, want, cited) in cases.items():
        files = {f"gstr2b-{n}.json": raw for n, raw in enumerate(statements)}
        firm, _ = clients.client({"books.csv": books} | files)
        note = _note(clients.draft(firm, period), EARLY)
        assert (note["documents"], len(note["lineage"])) == ([want], cited), name
        _count_and_credit(note, 1, "18000.00")

    books = booked.replace(b"MT-7781,08-09-2026", f"{pan}/7,29-08-2026".encode())
    statement = json.loads(september)
    _invoice(statement["data"]["docdata"], "MT-7781")["inum"] = f"{pan}/7"
    files = {"books.csv": books, "august.json": august, "september.json": json.dumps(statement).encode()}
    firm, _ = clients.client(files)
    ret = clients.draft(firm)
    early, late = _note(ret, EARLY), _note(ret)
    assert early["documents"] == [_early()]
    _count_and_credit(early, 1, "18000.00")
    assert [d["credit"]["total"] for d in late["documents"]] == ["45000.00"]
    _count_and_credit(late, 1, "45000.00")
    (named,) = _note(clients.draft(firm, AUGUST), EARLY)["documents"]
    assert named["document_number"].endswith("/7") and pan not in named["document_number"]
    assert (named["reported_in"], named["credit"]["total"]) == (["2026-09"], "45000.00")


def test_what_is_reported_in_another_month_without_a_credit_to_claim_is_not_named(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 53. Source: rules 7, 10 and 12. SS/26-27/0451 is booked under 3 September,
    and August's GSTR-2B has it with ``itcavl`` "N"; without tax, as in the books; under reverse charge; or at other amounts than the books: no
    note, and the advice names August, says which of these it is, and does not ask the supplier to report it. So too the credit note SS/CN/0032 if
    August's GSTR-2B has it: September has its figures, and August has none until the note is settled (ISS-0104). Under another
    supplier or as another type it is another document: no note, and the supplier is asked. So they are when that GSTR-2B is withdrawn, which
    does not flag the return that was drafted with it, or is of another GSTIN."""
    booked = _books(day=DAY_OF_BOOKING)
    untaxed = _books(
        lambda row: row.replace("9000.00,9000.00,0.00,118000.00", "0.00,0.00,0.00,100000.00"), DAY_OF_BOOKING
    )
    less = _books(
        lambda row: row.replace(
            "100000.00,0.00,9000.00,9000.00,0.00,118000.00", "90000.00,0.00,8100.00,8100.00,0.00,106200.00"
        ),
        DAY_OF_BOOKING,
    )
    no_itc = "no ITC|no tax|without tax|not available|itcavl"
    cases: dict[str, tuple[bytes, bytes, str | None]] = {
        "not available": (booked, _on_time(lambda docdata: _invoice(docdata).update(itcavl="N")), no_itc),
        "no tax": (
            untaxed,
            _on_time(lambda docdata: _invoice(docdata).update(cgst=0, sgst=0, val=100000)),
            no_itc,
        ),
        "reverse charge": (
            booked,
            _on_time(lambda docdata: _invoice(docdata).update(rev="Y")),
            "not_matched|reverse charge|set aside",
        ),
        "other amounts": (less, _on_time(), "amounts"),
        "another supplier": (_books(lambda row: row.replace(STEEL, TOOLS), DAY_OF_BOOKING), _on_time(), None),
        "another type": (
            _books(lambda row: row.replace(",Invoice,", ",Debit Note,"), DAY_OF_BOOKING),
            _on_time(),
            None,
        ),
    }
    clients = Clients(harness)
    for name, (books, statement, word) in cases.items():
        firm, _ = clients.client(
            {"books.csv": books, "august.json": statement, "september.json": older_gstr2b()}
        )
        _, match = _silent(clients, firm, SEPTEMBERS_ITC)
        advice = _entry(match, LATE)["suggested_fix"]
        assert _tells(advice, ASK) == (word is None), (name, advice)
        assert word is None or ("August" in advice and re.search(word, advice)), (name, advice)

    def credit_note(docdata: Docdata) -> None:
        docdata["cdnr"] = copy.deepcopy(json.loads(in_document(GSTR2B))["data"]["docdata"]["cdnr"])

    later = json.loads(in_document(GSTR2B))
    del later["data"]["docdata"]["cdnr"]
    firm, _ = clients.client(
        {
            "books.csv": in_document(PURCHASE_REGISTER) + OF_AUGUST,
            "august.json": _on_time(credit_note),
            "september.json": json.dumps(later).encode(),
        }
    )
    _, match = _silent(clients, firm, ["46400.00", "9000.00", "9000.00", "0.00"])
    advice = _entry(match, "SS/CN/0032")["suggested_fix"]
    assert "August" in advice and not _tells(advice, BY_HAND) and not _tells(advice, ASK), advice
    assert clients.draft(firm, AUGUST)["missing"] == [f"match.gstr2b_credit_note:{STEEL}/SS/CN/0032"]

    firm, ids = clients.client(
        {"books.csv": booked, "august.json": _on_time(), "september.json": older_gstr2b()}
    )
    drafted = clients.draft(firm)["return_id"]
    withdraw_ok(harness, firm.manager, firm.client_id, ids["august.json"], "Not the right one")
    assert withdrawn_ids(get_return(harness, firm.preparer, drafted)) == []
    others = json.loads(_on_time())
    others["data"]["gstin"] = "27ZZZFN4321K1ZL"
    put_documents(harness, firm, {"another-gstin.json": json.dumps(others).encode()})
    _, match = _silent(clients, firm, SEPTEMBERS_ITC)
    assert _tells(_entry(match, LATE)["suggested_fix"], ASK)


def test_the_supplier_is_asked_only_for_what_no_gstr2b_has(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 54 and 55. Source: rule 10. SS/26-27/0451 is booked under 3
    September, and no GSTR-2B that Lodgr can read has it. With August's there: ask the supplier to report it, and what comes of that (rule 5).
    With none for August, or one with letters in an amount: the same, but first to look for it in August's; September's run is no less
    complete for it. An invoice of 28 March in March's GSTR-2B that is booked under 3 April is another document by rule 2, so April names
    nothing; its advice names March and says to compare the date first."""
    clients = Clients(harness)
    files = {"books.csv": _books(day=DAY_OF_BOOKING), "september.json": older_gstr2b()}
    unreadable = _on_time(lambda docdata: _invoice(docdata, "MT-7000").update(txval="1OO"))
    said = []
    for august in (_of_august(), None, unreadable):
        firm, _ = clients.client(files | ({"august.json": august} if august else {}))
        _, match = _silent(clients, firm, SEPTEMBERS_ITC)
        advice = _entry(match, LATE)["suggested_fix"]
        assert _tells(advice, ASK) and _tells(advice, BY_HAND), advice
        assert [w for w in ("later month", "4(A)(5)", "CA") if w not in advice] == [], advice
        said.append(advice)
    for advice in said[1:]:  # without one for August that can be read
        assert advice != said[0] and re.search(r"August.*\bask\b", advice, re.I), advice

    march = json.loads(_on_time(lambda docdata: _invoice(docdata).update(dt="28-03-2026"), "032026"))
    april = json.loads(_of_august())
    april["data"]["rtnprd"] = "042026"
    books = f"{HEADER}\n{ROWS[0].replace('05-09-2026', '03-04-2026')}\n".encode()
    statements = {"march.json": json.dumps(march).encode(), "april.json": json.dumps(april).encode()}
    firm, _ = clients.client({"books.csv": books} | statements)
    match = clients.match(firm, ("2026-04-01", "2026-04-30"))
    assert _said(result_data(match).get("register_findings"), "finding", EARLY) == []
    advice = _entry(match, LATE)["suggested_fix"]
    assert re.search(r"March.*\bdate\b", advice), advice
    says_how_to_withdraw(advice)


def _texts(clients: Clients, firm: Firm, period: tuple[str, str], code: str) -> list[str]:
    """What the note, the finding and the entry of SS/26-27/0451 say in ``period``."""
    note = _note(clients.draft(firm, period), code)
    match = clients.match(firm, period)
    (finding,) = _said(result_data(match)["register_findings"], "finding", code)
    return [note["message"], finding["suggested_fix"], _entry(match, LATE)["suggested_fix"]]


def _put_right(clients: Clients, firm: Firm, old: str, books: bytes) -> None:
    """As the advice has it: the right register first, and then the ``old`` one withdrawn."""
    put_documents(clients.h, firm, {"right.csv": books})
    withdraw_ok(clients.h, firm.manager, firm.client_id, old, "A wrong date")


def _a_rupee_more(day: str) -> bytes:
    """The books with 1,00,001.00 for the 1,00,000.00 of SS/26-27/0451, dated ``day``, and MT-7000."""
    return (
        _books(lambda row: row.replace("100000.00,0.00,9000.00", "100001.00,0.00,9000.00"), day) + OF_AUGUST
    )


def test_a_wrong_date_in_the_books_is_to_be_corrected(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 56 and 58. Source: rule 11 (ISS-0150); item 12 of
    tests/scenarios/in/test_sales_registers_in.py on withdrawing. GSTR-2B is the golden one, with SS/26-27/0451 of 5 September, and the books
    have 5 August by a typing mistake. The note, the finding and the entry say first to compare the date, how a wrong one is put right, and
    that Lodgr then takes the credit by itself; only then comes the CA. Who does so has the golden figures and no note. August's three
    texts say it of the invoice of 28 August that is booked under 3 September, and its entry also when the amounts differ. None of them
    says it where the right date would not bring the credit: GSTR-2B has the invoice of 28 August a month late. A note on two invoices says
    it if it goes for one."""
    clients = Clients(harness)
    firm, ids = clients.client({"books.csv": _books(day="05-08-2026"), GSTR2B: in_document(GSTR2B)})
    for text in _texts(clients, firm, SEPTEMBER, CODE):
        _says_the_date_first(text)
    _put_right(clients, firm, ids["books.csv"], in_document(PURCHASE_REGISTER))
    _silent(clients, firm, [GOLDEN[field] for field in ITC])

    firm, _ = clients.client({"books.csv": _books(day=DAY_OF_BOOKING) + OF_AUGUST, "august.json": _on_time()})
    for text in _texts(clients, firm, AUGUST, CODE):
        _says_the_date_first(text)
    firm, _ = clients.client({"books.csv": _a_rupee_more(DAY_OF_BOOKING), "august.json": _on_time()})
    advice = _entry(clients.match(firm, AUGUST), LATE)["suggested_fix"]
    assert "amounts" in advice, advice
    _says_the_date_first(advice)

    firm, _ = clients.client({"books.csv": _books(), "september.json": _reported()})
    for text in _texts(clients, firm, SEPTEMBER, CODE):
        _not_of_the_date(text)
    both = _books().replace(b"MT-7781,08-09-2026", b"MT-7781,08-08-2026")
    firm, _ = clients.client({"books.csv": both, "september.json": _reported()})
    _not_of_the_date(_entry(clients.match(firm), LATE)["suggested_fix"])
    _says_the_date_first(_note(clients.draft(firm))["message"])


def test_the_day_of_booking_in_the_books_is_to_be_corrected(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 57 and 58. Source: rule 11, from the side of the books (ISS-0149).
    SS/26-27/0451 of 28 August is in August's GSTR-2B and booked under 3 September. September's note, finding and entry say first to compare the
    date. With the right one in the books August's figure has the credit, and neither return has a note. The entry says it of other amounts too.
    None of them says it of an invoice of 28 July that August's GSTR-2B has: July would not bring its credit either."""
    clients = Clients(harness)
    files = {"books.csv": _books(day=DAY_OF_BOOKING) + OF_AUGUST, "september.json": older_gstr2b()}
    firm, ids = clients.client(files | {"august.json": _on_time()})
    for text in _texts(clients, firm, SEPTEMBER, EARLY):
        _says_the_date_first(text)
    _put_right(clients, firm, ids["books.csv"], _books() + OF_AUGUST)
    _silent(clients, firm, SEPTEMBERS_ITC)
    _silent(clients, firm, ["18.00", "9000.00", "9000.00", "0.00"], AUGUST)

    firm, _ = clients.client(files | {"books.csv": _a_rupee_more(DAY_OF_BOOKING), "august.json": _on_time()})
    advice = _entry(clients.match(firm), LATE)["suggested_fix"]
    assert "amounts" in advice, advice
    _says_the_date_first(advice)

    july = _on_time(lambda docdata: _invoice(docdata).update(dt="28-07-2026"))
    firm, _ = clients.client(files | {"august.json": july})
    for text in _texts(clients, firm, SEPTEMBER, EARLY):
        _not_of_the_date(text)


def test_an_invoice_in_several_lines_that_is_booked_a_month_late_is_named(harness: Harness) -> None:
    """**Needs ISS-0137 as well,** the rule on a purchase in several lines, and has no other reason to fail once the cases above pass.
    Source: rule 7, "the document by rule 2", with what ISS-0137 adds to rule 2. SS/26-27/0451 is in August's GSTR-2B with 1,00,000.00 and
    9,000.00 + 9,000.00. September's books have it under 3 September in three lines, for goods at 5, 18 and 40 %: 22,000.00 + 65,000.00 +
    13,000.00, with 550.00 + 5,850.00 + 2,600.00 of CGST and of SGST. It is named once, with its credit of 18,000.00 and all its lines."""
    one = ROWS[0].replace("05-09-2026", DAY_OF_BOOKING)
    amounts = "100000.00,0.00,9000.00,9000.00,0.00,118000.00"
    assert amounts in one
    lines = [
        one.replace(amounts, f"{taxable},0.00,{half},{half},0.00,{total}")
        for taxable, half, total in (
            ("22000.00", "550.00", "23100.00"),
            ("65000.00", "5850.00", "76700.00"),
            ("13000.00", "2600.00", "18200.00"),
        )
    ]
    books = "".join(f"{row}\n" for row in [HEADER, *lines, *ROWS[1:]]).encode()
    clients = Clients(harness)
    firm, _ = clients.client(
        {"books.csv": books, "august.json": _on_time(), "september.json": older_gstr2b()}
    )
    note = _note(clients.draft(firm), EARLY)
    assert (note["documents"], len(note["lineage"])) == ([_early()], 4)
    _count_and_credit(note, 1, "18000.00")
