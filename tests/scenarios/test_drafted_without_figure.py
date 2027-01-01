"""A table that a draft left without a figure is a red flag that says why, also once somebody has entered the amounts by hand.

Decided by the user on 2027-01-01. They were shown: "Other empty tables filled in by hand. They get a flag like rule 6, for example after
an unmatched credit note. It means one more flag in those months." Rule 6 was: "Flag for files that don't fit together. It says how many
files there are, which ones and what to do. It stays when amounts are typed by hand, and goes once the files fit and the return is
drafted again." They were asked "Accept all nine rules as I recommend them?", and answered: "Yes, accept all". The rules below are Team 1's.
They go further than these words in one point: a BAS has the flag as well, though it has no tables (1b). That point was put to the user by
itself the same day ("A BAS gets the flag of rule 9"): "Yes, accept all".

What it is for: while a figure is unknown, ``missing`` says why, and the return cannot be sent for review. As soon as the amounts are
entered by hand ``missing`` is empty, and each of them only says ``untraced``. Whoever approves 64,400.00 of credit cannot see that Lodgr had
found a supplier's credit note of 1,800.00 that is not in the books.
Other sources: CLAUDE.md "Model guardrails", "Sign-off gates", non-negotiable 5; the user's decision of 2026-12-31 on credit notes that are
not matched ("No figure, with reason": tests/scenarios/in/test_itc_match_in.py). Golden: in-gstr3b-2026-09 (README "Files that do not fit" 28
and 29) and au-bas-2026q1 (README "Labels without a figure").

Rules (Team 1, 2027-01-01)
==========================

1. **When.** A draft leaves figures unknown, for any reason but a file that could not be read or files that do not fit together. Those
   have flags of their own (tests/scenarios/test_documents_not_read.py, tests/scenarios/in/test_documents_that_do_not_fit_in.py), and
   ``missing`` names them as ``document:<id>``. The reasons are
   a. of a GSTR-3B, for Table 3.1 and for Table 4(A)(5): no register or no GSTR-2B of the period, no GSTIN of the client on record, a
      supplier's credit note in GSTR-2B that is not matched, a document that awaits a CA's ruling, no rule version in effect; more than
      60 sales registers for the period (the user's decision of 2027-01-01, tests/scenarios/in/test_sales_registers_in.py item 13);
   b. of a BAS, for its labels: no Xero organisation on record, or not whether G1 includes GST; no answer from Xero; an entry in Xero,
      or a total below zero, that no rule covers; no rule version in effect;
   c. and whatever else ``missing`` may come to say.
2. **The flag.** ``{"code": "drafted_without_figure", "message", "lineage"}``, one for each table and one for a BAS. Not one for each reason:
   who approves names the field once in any case, and reads all of them in one place. ``message`` has each reason that ``missing`` gives for
   the table, in words, and how many credit notes or registers it is; and what to do: settle it and draft again. ``lineage`` has the lines that a reason
   is about: of a credit note that is not matched and of a document that awaits a ruling the line in GSTR-2B and, where the books have
   it too, the line in the register. Otherwise it is empty. ``message`` has at most 400 characters, and no number of a document, no
   GSTIN, no name of anybody and no file name: who wants to know which credit note it is finds it by the line.
3. **Where.** On the first figure of the table, or label of the BAS, that is unknown for such a reason, and only there.
4. **From the draft on, until a draft that gives the figures.** As ``documents_do_not_fit``: the figure has it while it is unknown, beside
   ``untraced`` when an amount was entered by hand, and alone again when that is cleared. So it is in the version, in what the approver
   acknowledges, in the dry run and in the export. No draft is made while a figure is set by hand (ISS-0027): the way out is
   to clear the amounts, settle the reason, and draft again.
5. **Nothing else changes.** No amount, status, outcome, ``missing``, note or finding is another one because of the flag. Two drafts that
   lack different things have different versions now. Before, unknown figures looked the same whatever was missing.
6. **A file that only this flag cites was not used**, as with ``document_not_read`` (tests/scenarios/test_documents_not_read.py rule 6).
   While a figure is unknown for it, it is a reason, as before (ISS-0065); once all of them are entered by hand it is none.

NOT COVERED: a figure that is given though the match has findings, as an invoice that only one side has: the match says so. A match on its own has
no flags. A credit or debit note in a sales register, which leaves Table 3.1 without a figure only until ISS-0038 is built.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from tests.acceptance_support import Harness, golden, load_json
from tests.m2_support import document_bytes
from tests.m3_support import (
    AU_DATASET,
    GSTR2B,
    IN_DATASET,
    PEOPLE_AU,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Firm,
    September,
    edit,
    expected,
    export_again,
    figures,
    finish,
    flagged_fields,
    get_return,
    in_document,
    ok,
    older_gstr2b,
    put_documents,
    reopen,
    request_draft,
    return_id_of,
    says_how_to_withdraw,
    seed_firm,
)

CODE = "drafted_without_figure"
SALES, ITC = "3.1(a).taxable_value", "4(A)(5).integrated_tax"  # the first figure of each table
GOLDEN = {f["field"]: f["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
CREDIT_NOTE = "/data/docdata/cdnr/0/nt/0"  # SS/CN/0032 in the golden GSTR-2B
_BOOKS = in_document(PURCHASE_REGISTER)
_NOTE = b"10000.00,0.00,900.00,900.00,0.00,11800.00"  # its amounts in the books, line 6
FILES = {
    "sales.csv": in_document(SALES_REGISTER),
    "books.csv": _BOOKS,
    "books-without-the-note.csv": b"".join(x for x in _BOOKS.splitlines(keepends=True) if _NOTE not in x),
    "books-with-another-note.csv": _BOOKS.replace(_NOTE, b"9000.00,0.00,810.00,810.00,0.00,10620.00"),
    "zeros.csv": _BOOKS.replace(b"250000.00", b"25OOOO.OO"),
    "2b.json": in_document(GSTR2B),
    "2b (1).json": in_document(GSTR2B),
    "older-2b.json": older_gstr2b(),
    "isd.json": document_bytes("in-reco-2026q2", "gstr2b_092026_isd.json"),
}


def _amounts(ret: dict[str, Any]) -> dict[str, str | None]:
    return {field: f["amount"] for field, f in figures(ret).items()}


def _codes(ret: dict[str, Any]) -> dict[str, list[str]]:
    return {field: sorted(x["code"] for x in f["flags"]) for field, f in figures(ret).items() if f["flags"]}


# What a flag says and cites: words it has to have, and the lines by the name of the file.
Said = tuple[list[str], dict[str, list[str]]]


def _says(ret: dict[str, Any], names: dict[str, str], at: dict[str, Said]) -> list[str]:
    """The messages of the flag, which is on the figures in ``at`` and on no other, once on each, and says nothing of another table (rules 2
    and 3). ``names`` has the name of each document."""
    found = {field: [x for x in f["flags"] if x["code"] == CODE] for field, f in figures(ret).items()}
    assert [field for field, flags in found.items() if flags] == list(at)
    messages = []
    for field, (words, lines) in at.items():
        (flag,) = found[field]
        cited: dict[str, list[str]] = {}
        for ref in flag.get("lineage", []):
            assert set(ref) == {"document_id", "locator"}
            cited.setdefault(names[ref["document_id"]], []).append(ref["locator"])
        assert cited == lines
        said = flag["message"].lower()
        assert [w for w in [*words, r"\bdraft\w*\b.*\bagain\b|\bredraft"] if not re.search(w, said)] == [], (
            said
        )
        assert len(said) <= 400 and not re.search(r"zzz|ss/cn/0032|\.csv|\.json", said), said
        assert not re.search({SALES: r"purchase|gstr-2b", ITC: r"sales"}.get(field, r"gstr"), said), said
        messages.append(said)
    return messages


def _names(ids: dict[str, str]) -> dict[str, str]:
    return {document_id: name for name, document_id in ids.items()}


def test_a_credit_note_that_is_not_matched_is_still_told_once_the_amounts_are_entered(
    harness: Harness,
) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 28. Sources: the user's decision of 2027-01-01; rules 1 to 6. The books do not
    have the supplier's credit note SS/CN/0032, CGST and SGST 900.00 each, so Table 4(A)(5) has no figure. The preparer enters what
    the invoices come to, 46,400.00 / 9,000.00 / 9,000.00, 1,800.00 too much. Nothing is missing any more, but the first of the four still says that
    a credit note is not matched and leads to it: in what is approved and in the exported file. The GSTR-2B that only the flag
    cites is withdrawn then, and the return can still be exported. With the amounts cleared the draft is what it was. With the credit note
    booked and the return drafted again the figures are golden, 62,600.00, without a flag."""
    before = ["sales.csv", "books-without-the-note.csv", "2b.json"]
    september = September(harness, FILES, before)
    firm = september.firm
    drafted = september.draft(["match.gstr2b_credit_note:29ZZZCS1001A1ZG/SS/CN/0032"])
    four = [field for field in GOLDEN if field.startswith("4(A)(5)")]
    assert _amounts(drafted) == GOLDEN | dict.fromkeys(four)
    said: dict[str, Said] = {ITC: ([r"credit note", r"\b1\b"], {"2b.json": [CREDIT_NOTE]})}
    _says(drafted, _names(september.ids), said)
    assert _codes(drafted) == {ITC: [CODE]}

    by_hand = dict(zip(four, ("46400.00", "9000.00", "9000.00", "0.00"), strict=True))
    entries = [
        {"field": field, "amount": amount, "note": "As per books"} for field, amount in by_hand.items()
    ]
    entered = ok(edit(harness, firm.preparer, drafted["return_id"], drafted["version"], entries), 200, "edit")
    september.says(entered, [], [])
    _says(entered, _names(september.ids), said)
    codes = {field: ["untraced"] for field in four} | {ITC: [CODE, "untraced"]}
    assert _codes(entered) == codes
    file, approval = finish(harness, firm, drafted["return_id"])
    assert approval["acknowledged_flags"] == sorted(four)
    exported = {f["field"]: f for f in json.loads(file)["figures"]}
    assert {field: f["amount"] for field, f in exported.items()} == GOLDEN | by_hand
    assert {field: sorted(f["flags"]) for field, f in exported.items() if f["flags"]} == codes
    september.withdraw(["2b.json"])
    export_again(harness, firm, drafted["return_id"])

    ok(reopen(harness, firm.manager, drafted["return_id"]), 200, "reopen")
    cleared = september.clear(four)
    assert (cleared["version"], cleared["content"]) == (drafted["version"], drafted["content"])
    september.upload(["2b (1).json", "books.csv"])
    september.withdraw(["books-without-the-note.csv"])
    again = september.draft([])
    assert (_amounts(again), flagged_fields(again)) == (GOLDEN, [])


def test_the_flag_says_each_reason(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 29, in-reco-2026q2. Source: rules 1a, 2 and 3. September is drafted while files
    come and go, then March 2026, before any rule is in effect, and September of a client without a GSTIN. Each time the flag is on the first
    figure of each table that has none, says what is missing for that table and cites the lines it is about. A table that files leave
    empty which could not be read or do not fit together does not have it."""
    isd = {"isd.json": ["/data/docdata/isd/0/doclist/0"]}
    differs = {"books-with-another-note.csv": ["line:6"], "2b.json": [CREDIT_NOTE]}
    sales, books, statement = r"sales register", r"purchase register", r"gstr-2b"
    # Files uploaded and files withdrawn before a draft, and what its flags say.
    steps: list[tuple[list[str], list[str], dict[str, Said]]] = [
        ([], [], {SALES: ([sales], {}), ITC: ([books, statement], {})}),
        (["books.csv"], [], {SALES: ([sales], {}), ITC: ([statement], {})}),
        (["isd.json"], [], {SALES: ([sales], {}), ITC: ([r"\bruling"], isd)}),
        (["sales.csv"], ["books.csv"], {ITC: ([books, r"\bruling"], isd)}),
        (["2b.json"], ["isd.json"], {ITC: ([books], {})}),
        (["books-with-another-note.csv"], [], {ITC: ([r"credit note", r"\b1\b"], differs)}),
        (["older-2b.json"], [], {}),
        (
            ["zeros.csv"],
            ["older-2b.json", "books-with-another-note.csv", "sales.csv"],
            {SALES: ([sales], {})},
        ),
    ]
    september = September(harness, FILES, [])
    firm = september.firm

    def drafted(who: Firm, month: str = "2026-09-30") -> dict[str, Any]:
        task = request_draft(harness, firm.preparer, who, "GSTR-3B", f"{month[:8]}01", month)
        return get_return(harness, firm.preparer, return_id_of(task))

    messages = set()
    for uploaded, withdrawn, at in steps:
        september.upload(uploaded)
        september.withdraw(withdrawn)
        messages.add(tuple(_says(drafted(firm), _names(september.ids), at)))
    rule = [r"\brule\b"]
    messages.add(tuple(_says(drafted(firm, "2026-03-31"), {}, {SALES: (rule, {}), ITC: (rule, {})})))
    harness.seed_client(firm.tenant_id, "in-ret-other", "ZZZ Narmada", "in", None)
    other = replace(firm, client_id="in-ret-other", files={})
    put_documents(harness, other, {name: FILES[name] for name in ("sales.csv", "books.csv", "2b.json")})
    messages.add(tuple(_says(drafted(other), {}, {ITC: ([r"\bgstin\b"], {})})))
    assert len(messages) == len(steps) + 2, "each says what is so for that draft, not all there could be"


def test_the_flag_says_that_there_are_too_many_registers(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README 50. Sources: rules 1a and 2; the user's decision of 2027-01-01 (item 13 of
    tests/scenarios/in/test_sales_registers_in.py). 61 shops with a register each for September, and the golden purchases. The flag says how
    many there are, that 60 is the most and what to do, each sale being in one file only, with what every text says of withdrawing a
    register. It cites no line, as not one of them is the reason more than another."""
    header = FILES["sales.csv"].decode().splitlines()[0]
    sold = ",Walk-in customers (cash sales),Invoice,S{0},30-09-2026,29,Taxable,{0}00.00,0.00,{1}.00,{1}.00,0.00,{2}.00"
    shops = {f"shop-{n}.csv": f"{header}\n{sold.format(n, 9 * n, 118 * n)}\n".encode() for n in range(1, 62)}
    september = September(harness, FILES | shops, ["books.csv", "2b.json", *shops])
    drafted = september.draft(["limit.sales_registers"])
    said: dict[str, Said] = {SALES: ([r"\b61\b", r"\b60\b", r"\b(each|every)\b[^.]*\bonce\b"], {})}
    (message,) = _says(drafted, _names(september.ids), said)
    says_how_to_withdraw(message)
    assert _codes(drafted) == {SALES: [CODE]}


def test_a_bas_without_figures_says_why(
    tmp_path: Path, harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-bas-2026q1 README "Labels without a figure". Source: rules 1b, 2, 3 and 4. The client's Xero organisation is not on record,
    then it is one that Xero does not know, then one with a sale coded EXEMPTEXPORT, which no rule covers; then all is right but
    whether G1 includes GST. Each time G1 is the first label without a figure and says why. With refunds that make 1B less than zero only
    1B has no figure, so it is 1B that says why. The three amounts are entered by hand after the first of these drafts: the flag is
    still there, in what is approved and exported. With everything on record the BAS is golden, with the flag on 1B that it always
    has and no other."""
    sim = tmp_path / "sim"
    sim.mkdir()
    organisations = load_json(golden(AU_DATASET) / "sim" / "xero.json")
    unmapped = copy.deepcopy(organisations["karri-joinery"])
    sale = next(line["LineItems"][0] for line in unmapped["BankTransactions"] if line["Type"] == "RECEIVE")
    sale["TaxType"] = "EXEMPTEXPORT"
    refunds = copy.deepcopy(organisations["karri-joinery"])
    spent = next(line["LineItems"][0] for line in refunds["BankTransactions"] if line["Type"] == "SPEND")
    spent |= {
        "LineAmount": -13200,
        "TaxAmount": -1200,
    }  # 1,320.00 and 120.00: 1B is 1,320.00 less, below zero
    changed = {"karri-exports": unmapped, "karri-refunds": refunds}
    (sim / "xero.json").write_text(json.dumps(organisations | changed), encoding="utf-8")
    h = harness_factory(LODGR_SIM_URL=start_simulator(sim))
    firm = seed_firm(h, AU_DATASET, PEOPLE_AU)
    facts = load_json(golden(AU_DATASET) / "clients.json")["clients"][0]["profile"]

    def draft(**change: object) -> dict[str, Any]:
        """The BAS drafted (again) with the client's profile changed like this; None takes a fact away."""
        profile = {k: v for k, v in (facts | change).items() if v is not None}
        r = h.put_profile(firm.tenant_id, firm.client_id, profile)
        assert r.status_code == 200, r.text[:300]
        task = request_draft(h, firm.preparer, firm, "BAS", "2026-07-01", "2026-09-30")
        return get_return(h, firm.preparer, return_id_of(task))

    nowhere = draft(xero_organisation=None)
    messages = _says(nowhere, {}, {"G1": ([r"\bxero\b", r"\borganisation\b"], {})})
    assert _amounts(nowhere) == dict.fromkeys(("G1", "1A", "1B"))
    want = {f["field"]: f["amount"] for f in expected(AU_DATASET, "bas_draft.json")["figures"]}
    entries = [{"field": field, "amount": amount, "note": "As per books"} for field, amount in want.items()]
    entered = ok(edit(h, firm.preparer, nowhere["return_id"], nowhere["version"], entries), 200, "edit")
    codes = {"G1": [CODE, "untraced"], "1A": ["untraced"], "1B": ["untraced"]}
    assert (_codes(entered), entered["missing"]) == (codes, [])
    file, approval = finish(h, firm, nowhere["return_id"])
    assert approval["acknowledged_flags"] == sorted(want)
    assert {f["field"]: sorted(f["flags"]) for f in json.loads(file)["figures"]} == codes
    ok(reopen(h, firm.manager, nowhere["return_id"]), 200, "reopen")
    clear = [{"field": field, "clear": True} for field in want]
    cleared = ok(edit(h, firm.preparer, nowhere["return_id"], entered["version"], clear), 200, "clear")
    assert (cleared["version"], cleared["content"]) == (nowhere["version"], nowhere["content"])

    messages += _says(draft(xero_organisation="no-such-organisation"), {}, {"G1": ([r"\bxero\b"], {})})
    messages += _says(draft(xero_organisation="karri-exports"), {}, {"G1": ([r"\bxero\b", r"\brule\b"], {})})
    only_g1 = draft(bas_g1_includes_gst=None)
    assert _amounts(only_g1) == want | {"G1": None}
    messages += _says(only_g1, {}, {"G1": ([r"\bg1\b", r"\bgst\b"], {})})
    below_zero = draft(xero_organisation="karri-refunds")
    assert _amounts(below_zero) == want | {"1B": None}
    messages += _says(below_zero, {}, {"1B": ([r"\brule\b"], {})})
    assert len(set(messages)) == 5
    complete = draft()
    assert (_amounts(complete), _codes(complete)) == (want, {"1B": ["gst_coding_mismatch"]})
