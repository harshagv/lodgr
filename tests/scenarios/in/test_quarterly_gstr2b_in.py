"""A client that files GSTR-3B by the quarter needs one GSTR-2B for Table 4(A)(5), not three (ISS-0138).

**Decided by the user on 2027-01-02**, as the first of ten rules. They were shown:
"Quarterly filers: the GSTR-2B of the quarter's last month is enough for the credit table if it covers at least half of the first two
 months' purchases. Today the table stays empty. If a client's profile is wrong, the credit comes out too low, never too high." Asked
"Accept the ten rules, from one GSTR-2B per quarter to twelve-digit invoice numbers?",
they answered: "Yes, accept all". What is written below in more detail is Team 1's.

A client under QRMP files one GSTR-3B for July to September. Lodgr asks for a GSTR-2B of each of the three months, and the portal makes only one.
So Table 4(A)(5) stays empty, and somebody types the credit in, each quarter and for each such client.

**What the firm would see.** It uploads the one GSTR-2B, and the table has its figure, with a note: it rests on one GSTR-2B, that of 09/2026,
which has 5 documents of July and August where the books have 6. Where it has fewer than half as many as the books, the table stays empty as
it does now, and Lodgr says why and what to do.

**What it costs.**
- One more note on each quarterly return.
- No figure, as now, where the suppliers have reported fewer than half of the purchases of the first two months.
- Lodgr goes by the client's profile. If that says "by the quarter" and the client files by the month, the one GSTR-2B is September's alone, and the
  credit in July's and August's is missing. Mostly rule 2 finds that, and there is no figure. It does not where half of the purchases of these two
  months or more are from suppliers who report by the quarter themselves, as they report their sales of July in October, and so September's
  GSTR-2B has them. Nor does it where there are hardly any purchases. Then there is a figure that is too low, never one that is too high for this. The
  signs are the note with its two numbers, and the match, which lists each purchase that GSTR-2B does not have.

**Why it is worth it.** Now a person copies the credit from the portal, and nothing checks it. It should be a note and not a red flag: a flag on every
quarterly return would soon be acknowledged unread, and where the GSTR-2B looks like that of one month there is no figure at all.

Sources (read 2027-01-01 and 2027-01-02)
- GSTN, FAQs on the invoice management system, question 27: a quarterly filer gets no GSTR-2B for the first two months, and for the quarter one
  that covers all three, on the 14th of the month after it: https://tutorial.gst.gov.in/userguide/returns/FAQ_IMS_Dashboard.htm
- GSTN, FAQs on GSTR-2B, questions 4 and 10: what is in it goes by the day on which the supplier files, not by the date of the invoice. September's has
  what was filed from 12 September to 11 October, and of a supplier who files by the quarter from 14 September to 13 October:
  https://tutorial.gst.gov.in/userguide/returns/FAQ_gstr2b.htm
- GSTN's advisory of 16 November 2024, as republished: for October to December 2024 such a taxpayer gets the GSTR-2B of December 2024 only:
  https://taxguru.in/?p=938284
- CLAUDE.md non-negotiables 4 and 5.
CGST Rules rule 60(7) and (8) still speaks of a statement for every month: https://www.cggst.com/uploads/document/1754040820-rule-60.pdf

**Not found: what the file of a quarter calls its period** (``data.rtnprd``). No page that Team 1 could read shows such a file, and the name that the
FAQs have for it, GSTR-2BQ, leads to none. GSTN's notice of 13 April 2021 has the statement of a quarter opened by choosing its last month, so these
rules take it to be ``092026``:
https://taxguru.in/goods-and-service-tax/features-form-gstr-2b-gstr-3b-taxpayers-qrmp-scheme.html. If it is something else, no figure is wrong: a
period that Lodgr cannot read is a file that it cannot read, and with the first month's the last one is missing. Both have no figure, as now.
**One real file settles it,** and should be looked at before this is built: its ``rtnprd``, whether invoices of the first month are in it, and the day on
which their suppliers filed (``supfildt``). If that is a day in August, the file itself shows that it is the quarter's, as nothing in September's alone
was filed before 12 September. Rule 2 could then ask for that instead of a count. What an invoice shows that the client kept pending for a
month, no page says.

Golden: in-gstr3b-2026q2 (README; the numbers Q1 to Q17 are its own), and the September of in-reco-2026q2.

Rules (Team 1, 2027-01-02)
==========================

1. **When one is enough.** A match (``gstr2b_itc``) and a GSTR-3B for April to June, July to September, October to December or January to March
   take the GSTR-2B of the last month as that of the whole quarter when
   a. the client's profile has ``gst_scheme`` ``qrmp``,
   b. it is there, and is the client's own (its GSTIN),
   c. none of the client's own is there for the first or the second month. The portal makes none for a client that files by the quarter, so one
      of these shows that this client files by the month, and
   d. it has enough of the first two months (rule 2).
   In all other cases it is as before: one for each month, or ``unknown`` with ``missing`` ``document.gstr2b``. So it is for a client whose
   profile says ``monthly`` or nothing, for a period that is no quarter, also a longer one, and for a single month of a client that files by the
   quarter. With one for each month all three are read, as before. One that was withdrawn, or is of another GSTIN, is not there. Two different
   ones for the last month do not fit together, as ever.
2. **Is it the whole quarter's?** Its period does not say so: September's is ``092026`` as well. So Lodgr counts the documents dated in the
   first two months of the quarter, in GSTR-2B and in the purchase registers. GSTR-2B has to have at least half as many as the books. One that
   is September's only has few: what was reported late, and the sales of suppliers who report by the quarter themselves ("What it costs").
   - Counted are documents with tax on them that the match compares: not one that is set aside for a ruling, but also one with ``itcavl`` "N". Each
     counts once, on however many lines or registers it is.
   - With none in the books there is no credit to lose, and one GSTR-2B is enough.
3. **What the reader sees** where one was enough: ``register_findings`` of the match has ``one_gstr2b_for_the_quarter``, as ``{"finding", "in_gstr2b",
   "in_books", "lineage", "suggested_fix"}``, with the two numbers of rule 2 and the ``/data/rtnprd`` of that GSTR-2B. The summary names its month
   (``09/2026``) and points at ``register_findings``. The GSTR-3B has the note of the same code (tests/m3_support.py item 6, ``notes``). Its
   message has the month and both numbers, and says what to do if the client files by the month after all: correct the profile, upload
   the GSTR-2B of the other months and draft again. No red flag, and nothing to acknowledge.
4. **Where there is no figure,** the summary of the match and that of the draft's task say why and what to do:

   | | both say |
   |---|---|
   | only the last month's is there, and the profile does not have ``qrmp`` | the months that lack one, and that one is enough for a client that files by the quarter, once its profile has ``gst_scheme`` ``qrmp`` |
   | the profile has it, and none is there | that the one of the last month is needed. They name no other month: the firm would look for files that the portal does not have |
   | the profile has it, and one of the first two months is there | which one that is, and the months that lack one |
   | it has fewer than half as many as the books | both numbers; to correct the profile and upload the other months if the client files by the month, and if not to enter Table 4(A)(5) by hand |

   The red flag ``drafted_without_figure`` on the empty table (tests/scenarios/test_drafted_without_figure.py) stays once the amounts are entered by
   hand, and the approver reads it. Today it says "no GSTR-2B for the period". Where one was uploaded for a part of it, it says
   that none covers the whole period.
5. **A quarter in place of a month.** In a match or a return for a quarter of a client whose profile has ``qrmp``, what other rules say of a month
   goes for the quarter:
   - an invoice of July that the supplier reported in August or September is matched, and no note names it. ``booked_in_another_month`` is for
     one that the books have outside the quarter (tests/scenarios/in/test_late_invoice_in.py);
   - rule 8 there: a credit that another quarter has on both sides, in a GSTR-2B for any of its months and in the books under any date in it, is not
     missing, and this return does not name it. Otherwise an invoice of July that is booked once more in October would be noted there as credit
     that no return has, and claimed twice;
   - rule 11 there: of an invoice of August that the GSTR-2B of ``2026-09`` has and the books have in October only, the note says to compare the
     date first. The right one brings its credit into the quarter's figure;
   - ``later_documents`` has a GSTR-2B for any of the three months (tests/scenarios/test_documents_after_the_draft.py rule 1b). One for either of
     the first two takes the figure away (1c);
   - in ``made_from`` the GSTR-2B that was enough has the first and the last date of the quarter (tests/scenarios/in/test_made_from_in.py rule 3).

   **A match or a return for a single month is as before in this too.** Where the profile is wrong and the client files by the month, September's
   return still names an invoice of July that September's GSTR-2B has.
6. **No figure that Lodgr gives today changes.** Where it gives none there can be one, so ``gstr2b_itc`` goes up in ``app.computations.REVISIONS``
   (RULED_CHANGES in tests/scenarios/test_results_of_older_logic.py).

There is no first quarter for this, as it would be a date of law in the code. Before October 2024 the portal made one for each month as well.
Nobody is misled: no rule for a GSTR-3B is in effect before April 2026, and a match for an older quarter has rule 2.

NOT COVERED: a client that changed from one way of filing to the other. The profile has one value without dates, so a quarter before the change
goes by today's. Whether this client may file by the quarter. The payments for the first two months (PMT-06). A match or a return for one month of
such a client, which the portal does not ask for: it is as before, so for July it still asks for a GSTR-2B that the portal does not make.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any

from tests.acceptance_support import Harness
from tests.m2_support import (
    as_sorted,
    bad_money,
    document_bytes,
    expected,
    expected_entry,
    normalise,
    result_data,
)
from tests.m3_support import (
    GSTR2B,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Firm,
    figures,
    get_return,
    golden_figure,
    in_document,
    lineage_name,
    project_figure,
    put_documents,
    reconciled,
    request_draft,
    return_id_of,
    says_how_to_withdraw,
    seed_firm,
    withdraw_ok,
)

DATASET = "in-gstr3b-2026q2"
BOOKS, QUARTERS = "purchase_register_2026q2.csv", "gstr2b_092026_quarter.json"
MATCH, DRAFT = expected(DATASET, "gstr2b_itc.json"), expected(DATASET, "gstr3b_draft.json")
CODE = "one_gstr2b_for_the_quarter"
QUARTER = ("2026-07-01", "2026-09-30")
ITC = [f"4(A)(5).{column}" for column in ("integrated_tax", "central_tax", "state_ut_tax", "cess")]
STEEL, TOOLS, HOSUR = "29ZZZCS1001A1ZG", "27ZZZCM2002B1ZL", "29ZZZCH4004D1ZC"
_BOOKS, _QUARTERS = document_bytes(DATASET, BOOKS), document_bytes(DATASET, QUARTERS)
JULY, AUGUST = ("SS/26-27/0211", "MT-7412"), ("HF-2026-061", "SS/26-27/0302", "SS/CN/0021")
KEYS = (
    "category",
    "document_type",
    "document_number",
    "document_date",
    "register",
    "gstr2b",
    "amount",
    "lineage",
)

Docdata = dict[str, Any]


def _documents(docdata: Docdata) -> Iterable[tuple[list[dict[str, Any]], dict[str, Any], str]]:
    """Each invoice and note: the list that it is in, itself and its number."""
    for section, many, number in (("b2b", "inv", "inum"), ("cdnr", "nt", "ntnum")):
        for supplier in docdata[section]:
            for document in list(supplier[many]):
                yield supplier[many], document, document[number]


def _gstr2b(
    numbers: Iterable[str] = (*JULY, *AUGUST),
    period: str = "092026",
    gstin: str = "29ZZZFN4321K1ZH",
    of: str = "09-2026",
    change: Callable[[Docdata], object] = lambda docdata: None,
) -> bytes:
    """A GSTR-2B for ``period`` with these of the five documents that the quarter's has of July and August, and with all
    that are dated in the month ``of``, changed by ``change``."""
    body = json.loads(_QUARTERS)
    docdata = body["data"]["docdata"]
    for among, document, number in _documents(docdata):
        if number not in numbers and document["dt"][3:] != of:
            among.remove(document)
    change(docdata)
    body["data"] |= {"rtnprd": period, "gstin": gstin}
    return json.dumps(body).encode()


def _invoice(
    supplier: str, number: str, day: str, taxable: int, igst: int = 0, half: int = 0
) -> Callable[[Docdata], object]:
    """Adds an invoice of ``supplier`` to a GSTR-2B."""

    def change(docdata: Docdata) -> None:
        entry = copy.deepcopy(
            next(s for s in json.loads(_QUARTERS)["data"]["docdata"]["b2b"] if s["ctin"] == supplier)
        )
        entry["inv"][0] |= {
            "inum": number,
            "dt": day,
            "txval": taxable,
            "igst": igst,
            "cgst": half,
            "sgst": half,
        }
        entry["inv"] = [entry["inv"][0] | {"val": taxable + igst + 2 * half}]
        docdata["b2b"].append(entry)

    return change


def _line(supplier: str, number: str, day: str, taxable: int, igst: int = 0, half: int = 0) -> bytes:
    """The same invoice as a line of the purchase register."""
    money = ",".join(f"{n}.00" for n in (taxable, igst, half, half, 0, taxable + igst + 2 * half))
    return f"{supplier},ZZZ Supplier,Invoice,{number},{day},29,{money}\n".encode()


def _moved(content: bytes, *months: str) -> bytes:
    """A document of the quarter with the dates of three other months of 2026."""
    for old, new in zip(("07", "08", "09"), months, strict=True):
        content = content.replace(f"-{old}-2026".encode(), f"-{new}-2026".encode())
    return content.replace(b'"rtnprd": "092026"', f'"rtnprd": "{months[2]}2026"'.encode())


class Clients:
    """Clients of the golden firm in one app, each with a profile and files of its own."""

    def __init__(self, h: Harness) -> None:
        self.h, self.firm, self.count = h, seed_firm(h, DATASET, PEOPLE_IN), 0

    def client(self, files: dict[str, bytes], scheme: str | None = "qrmp") -> tuple[Firm, dict[str, str]]:
        """With ``scheme`` None it has no profile."""
        self.count += 1
        client_id = f"in-qrmp-{self.count}"
        self.h.seed_client(self.firm.tenant_id, client_id, "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        firm = replace(self.firm, client_id=client_id, files={})
        if scheme:
            self.files_by(firm, scheme)
        return firm, put_documents(self.h, firm, files)

    def files_by(self, firm: Firm, scheme: str) -> None:
        profile = {"gst_registered": True, "gst_scheme": scheme}
        answer = self.h.put_profile(firm.tenant_id, firm.client_id, profile)
        assert answer.status_code == 200, answer.text[:300]

    def match(self, firm: Firm, period: tuple[str, str] = QUARTER) -> dict[str, Any]:
        return reconciled(self.h, firm, "gstr2b_itc", period)

    def draft(self, firm: Firm, period: tuple[str, str] = QUARTER) -> tuple[dict[str, Any], dict[str, Any]]:
        """The return, and the task that drafted it."""
        task = request_draft(self.h, firm.preparer, firm, "GSTR-3B", *period)
        return get_return(self.h, firm.preparer, return_id_of(task)), task


def _said(found: list[dict[str, Any]] | None, key: str, code: str = CODE) -> list[dict[str, Any]]:
    """The findings of a match (``key`` "finding") or the notes of a return ("code") of this kind."""
    return [x for x in found or [] if x[key] == code]


def _numbers(match: dict[str, Any]) -> tuple[int, int] | None:
    """Of a match with a figure: how many documents of the first two months GSTR-2B and the books have, by the finding, or None
    if it does not rest on one GSTR-2B."""
    assert (match["outcome"], match["result"]["missing"]) == ("ok", []), match["summary"]
    found = _said(result_data(match)["register_findings"], "finding")
    assert len(found) <= 1, found
    return (found[0]["in_gstr2b"], found[0]["in_books"]) if found else None


def _eligible(match: dict[str, Any]) -> str:
    total: str = result_data(match)["totals"]["eligible_itc"]["total"]
    return total


def _no_figure(match: dict[str, Any]) -> str:
    """The summary of a match that has no figure for want of a GSTR-2B."""
    assert (match["outcome"], match["result"]["missing"]) == ("unknown", ["document.gstr2b"]), match[
        "summary"
    ]
    assert "totals" not in result_data(match)
    return str(match["summary"])


def _both_say(clients: Clients, firm: Firm, *words: str, there: bool = True) -> list[str]:
    """The summaries of the match and of the draft, neither with a figure, each of them with ``words``. If a GSTR-2B is ``there`` for a
    part of the period, the flag on the empty table does not say that there is none."""
    ret, task = clients.draft(firm)
    assert [figures(ret)[field]["amount"] for field in ITC] == [None] * 4
    assert "document.gstr2b" in ret["missing"] and _said(ret["notes"], "code") == []
    summaries = [_no_figure(clients.match(firm)), str(task["summary"])]
    for said in summaries:
        text = said.replace("4(A)(5)", "")
        assert [
            w for w in words if not re.search(rf"(?<![\w/]){re.escape(w)}(?![\w/])", text, re.IGNORECASE)
        ] == [], said
    (flag,) = [x["message"] for x in figures(ret)[ITC[0]]["flags"] if x["code"] == "drafted_without_figure"]
    assert not there or re.search(r"\b(whole|entire|full|all|each|every)\b", flag), flag
    return summaries


def test_a_quarters_return_rests_on_the_one_gstr2b_that_the_portal_makes(harness: Harness) -> None:
    """Golden: in-gstr3b-2026q2 (Q1; expected/gstr2b_itc.json, expected/gstr3b_draft.json). Sources: the module docstring; rules 1, 3 and 5. The
    quarter's GSTR-2B has five documents of July and August, and the books have these and KP/0788, which its supplier has not reported.
    Eligible 68,000.00 / 21,150.00 / 21,150.00, which is 1,10,300.00; 27,422.21 on hold. HF-2026-061 of 30 July, which the supplier
    reported for August, is matched without a word. One finding and one note say that it rests on one GSTR-2B, with both numbers; no flag."""
    firm = seed_firm(harness, DATASET, PEOPLE_IN)
    files = {SALES_REGISTER: in_document(SALES_REGISTER), BOOKS: _BOOKS, QUARTERS: _QUARTERS}
    put_documents(harness, firm, files)
    match = reconciled(harness, firm, "gstr2b_itc", QUARTER)
    assert (match["outcome"], match["result"]["missing"]) == ("ok", []), match["summary"]
    data = result_data(match)
    for group in ("matched", "mismatches"):
        got = as_sorted([normalise(m, KEYS, firm.files) for m in data[group]])
        assert got == as_sorted([expected_entry(m, KEYS) for m in MATCH[group]])
    assert (data["totals"], bad_money(data)) == (MATCH["totals"], [])
    (finding,) = data["register_findings"]
    assert finding.pop("suggested_fix").strip()
    finding["lineage"] = [lineage_name(x, firm.files) for x in finding["lineage"]]
    assert [finding] == MATCH["register_findings"]
    assert "09/2026" in match["summary"] and "register_findings" in match["summary"]

    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", *QUARTER)
    ret = get_return(harness, firm.preparer, return_id_of(task))
    assert (ret["outcome"], ret["missing"]) == ("ok", [])
    got_figures = {field: project_figure(f, firm.files) for field, f in figures(ret).items()}
    assert got_figures == {f["field"]: golden_figure(f) for f in DRAFT["figures"]}
    (note,) = ret["notes"]
    assert set(note) == {"code", "message", "fields", "lineage"} and (note["code"], note["fields"]) == (
        CODE,
        ITC,
    )
    assert [lineage_name(x, firm.files) for x in note["lineage"]] == finding["lineage"]
    message = note["message"].replace("4(A)(5)", "")
    assert [
        n for n in ("5", "6", "09/2026", "profile") if not re.search(rf"(?<!\w){n}(?!\w)", message)
    ] == [], note["message"]


def test_it_is_enough_for_a_quarter_of_a_client_that_files_by_the_quarter_and_for_nothing_else(
    harness: Harness,
) -> None:
    """Golden: in-gstr3b-2026q2 (Q2 to Q7). Rules 1 and 4. The same papers dated in another quarter give the same 1,10,300.00. There is no figure
    for two months, for six, or for three that are no quarter; none from the quarter's GSTR-2B of another GSTIN, or with the period of the
    first month; and none while the client has no profile or one that says ``monthly``. Then both summaries name July and August and say what the
    profile has to have, and once it has it there is a figure. With no GSTR-2B at all they ask for September's alone."""
    clients = Clients(harness)
    for months, period in (
        (("04", "05", "06"), ("2026-04-01", "2026-06-30")),
        (("10", "11", "12"), ("2026-10-01", "2026-12-31")),
        (("01", "02", "03"), ("2026-01-01", "2026-03-31")),
    ):
        firm, _ = clients.client({BOOKS: _moved(_BOOKS, *months), QUARTERS: _moved(_QUARTERS, *months)})
        match = clients.match(firm, period)
        assert (_numbers(match), _eligible(match)) == ((5, 6), "110300.00"), period
    files = {BOOKS: _BOOKS, QUARTERS: _QUARTERS}
    firm, _ = clients.client(files)
    for first in ("2026-08-01", "2026-04-01"):
        _no_figure(clients.match(firm, (first, "2026-09-30")))
    no_quarter = ("05", "06", "07")
    firm, _ = clients.client({BOOKS: _moved(_BOOKS, *no_quarter), QUARTERS: _moved(_QUARTERS, *no_quarter)})
    _no_figure(clients.match(firm, ("2026-05-01", "2026-07-31")))
    for other in (_gstr2b(gstin="29ZZZCT7007G1ZL"), _gstr2b(period="072026")):
        firm, _ = clients.client(files | {QUARTERS: other})
        _no_figure(clients.match(firm))

    firm, _ = clients.client(files, scheme=None)
    _both_say(clients, firm, "07/2026", "08/2026", "qrmp")
    clients.files_by(firm, "monthly")
    _both_say(clients, firm, "07/2026", "08/2026", "qrmp")
    clients.files_by(firm, "qrmp")
    assert _eligible(clients.match(firm)) == "110300.00"
    firm, _ = clients.client({BOOKS: _BOOKS})
    for said in _both_say(clients, firm, "09/2026", there=False):
        assert "07/2026" not in said and "08/2026" not in said, said


def test_a_gstr2b_with_next_to_nothing_of_the_first_two_months_gives_no_figure(harness: Harness) -> None:
    """Golden: in-gstr3b-2026q2 (Q8 to Q13). Source: CLAUDE.md non-negotiable 5; rules 2 and 4. The client files by the month and its profile
    says otherwise, so 092026 is September's only. It would give 62,600.00 in place of 1,10,300.00; there is no figure, and both
    summaries say why, with the numbers. So it is with 2 of 6, beside which an invoice of July without tax and one of June do not count.
    3 of 6 is enough: also where the sixth is on two lines, the register was saved twice and has a purchase without tax, and where
    GSTR-2B gives no credit for one of the three. With none of these months in the books one GSTR-2B is enough."""
    clients = Clients(harness)
    firm, _ = clients.client({BOOKS: _BOOKS, GSTR2B: in_document(GSTR2B)})
    _both_say(clients, firm, "6", "by hand", "profile")

    def two_more(docdata: Docdata) -> None:
        _invoice(STEEL, "SS/26-27/0212", "07-07-2026", 1000)(docdata)
        _invoice(TOOLS, "MT-7399", "28-06-2026", 1000, igst=180)(docdata)

    firm, _ = clients.client(
        {BOOKS: _BOOKS, "two.json": _gstr2b(["SS/26-27/0211", "SS/CN/0021"], change=two_more)}
    )
    _both_say(clients, firm, "2", "6", "by hand", "profile")

    three = ["SS/26-27/0211", "SS/26-27/0302", "SS/CN/0021"]
    firm, _ = clients.client({BOOKS: _BOOKS, "three.json": _gstr2b(three)})
    match = clients.match(firm)
    assert (_numbers(match), _eligible(match)) == ((3, 6), "85100.00")

    on_one_line = b"25-08-2026,29,40000.00,7200.00,0.00,0.00,0.00,47200.00\n"
    assert _BOOKS.count(on_one_line) == 1
    start = next(
        line for line in _BOOKS.splitlines(keepends=True) if line.endswith(on_one_line)
    ).removesuffix(on_one_line)
    two_lines = _BOOKS.replace(
        on_one_line,
        b"25-08-2026,29,25000.00,4500.00,0.00,0.00,0.00,29500.00\n"
        + start
        + b"25-08-2026,29,15000.00,2700.00,0.00,0.00,0.00,17700.00\n",
    ) + _line(STEEL, "SS/26-27/0303", "12-08-2026", 1000)
    again = two_lines.replace(b"\n", b"\r\n")
    firm, _ = clients.client({BOOKS: two_lines, "again.csv": again, "three.json": _gstr2b(three)})
    match = clients.match(firm)
    assert (_numbers(match), _eligible(match)) == ((3, 6), "85100.00")

    def no_credit(docdata: Docdata) -> None:
        for _, document, number in _documents(docdata):
            document["itcavl"] = "N" if number == "SS/26-27/0302" else document["itcavl"]

    firm, _ = clients.client({BOOKS: _BOOKS, "no credit.json": _gstr2b(three, change=no_credit)})
    match = clients.match(firm)
    assert (_numbers(match), _eligible(match)) == ((3, 6), "76100.00")

    firm, _ = clients.client({PURCHASE_REGISTER: in_document(PURCHASE_REGISTER), GSTR2B: in_document(GSTR2B)})
    match = clients.match(firm)
    assert (_numbers(match), _eligible(match)) == ((0, 0), "62600.00")


def test_a_gstr2b_of_a_first_month_shows_that_the_client_files_by_the_month(harness: Harness) -> None:
    """Golden: in-gstr3b-2026q2 (Q14 and Q15). Rules 1c and 4. Beside the quarter's GSTR-2B there is one of July, and the portal makes none
    for a client that files by the quarter. So there is no figure, and both summaries name July's and say that August's lacks.
    Withdrawn, or with another GSTIN, it says nothing. With one for each month the figure is made of the three, as for any client, and
    nothing says that it rests on one."""
    clients = Clients(harness)
    july = _gstr2b(JULY, period="072026", of="")
    files = {BOOKS: _BOOKS, QUARTERS: _QUARTERS}
    firm, ids = clients.client(files | {"july.json": july})
    _both_say(clients, firm, "07/2026", "08/2026")
    withdraw_ok(harness, firm.manager, firm.client_id, ids["july.json"], "Of another client")
    match = clients.match(firm)
    assert (_numbers(match), _eligible(match)) == ((5, 6), "110300.00")

    firm, _ = clients.client(
        files | {"july.json": _gstr2b(JULY, period="072026", gstin="29ZZZCT7007G1ZL", of="")}
    )
    assert _numbers(clients.match(firm)) == (5, 6)

    each = {
        "july.json": july,
        "august.json": _gstr2b(AUGUST, period="082026", of=""),
        GSTR2B: in_document(GSTR2B),
    }
    firm, _ = clients.client({BOOKS: _BOOKS} | each)
    match = clients.match(firm)
    assert (_numbers(match), result_data(match)["totals"]) == (None, MATCH["totals"])
    ret, _ = clients.draft(firm)
    amounts = {f["field"]: f["amount"] for f in DRAFT["figures"]}
    assert {field: figures(ret)[field]["amount"] for field in ITC} == {field: amounts[field] for field in ITC}
    assert _said(ret["notes"], "code") == []


def test_credit_that_the_quarter_has_is_not_named_as_missing_in_the_next_one(harness: Harness) -> None:
    """Golden: in-gstr3b-2026q2 (Q16, Q16a). Rule 5; rules 7 to 9 of tests/scenarios/in/test_late_invoice_in.py. SS/26-27/0211 of 6 July is in the
    quarter's figure, and the books have it once more on 5 October. MT-7830 of 28 August is in the same GSTR-2B and was booked on 3
    October only. The return for October to December names MT-7830, with its credit of 1,800.00 and ``2026-09``, says to look at its
    date first, and does not name SS/26-27/0211: added by hand there, its 14,400.00 would be claimed twice. The return for July to
    September names MT-7830 as well, and nothing else. A return for one month is as before. This client files by the month and its profile says
    otherwise: September's GSTR-2B has HF-2026-061 of 30 July, and September's return names it with its 3,600.00. Needs ISS-0149 as well."""
    clients = Clients(harness)
    october = b"".join(
        [
            _BOOKS.splitlines(keepends=True)[0],
            _line(TOOLS, "MT-7830", "03-10-2026", 10000, igst=1800),
            _line(STEEL, "SS/26-27/0211", "05-10-2026", 80000, half=7200),
            _line(STEEL, "SS/26-27/0533", "12-10-2026", 1000, half=90),
            _line(TOOLS, "MT-7901", "10-11-2026", 1000, igst=180),
        ]
    )

    def of_october(docdata: Docdata) -> None:
        docdata |= {"b2b": [], "cdnr": []}
        _invoice(STEEL, "SS/26-27/0533", "12-10-2026", 1000, half=90)(docdata)
        _invoice(TOOLS, "MT-7901", "10-11-2026", 1000, igst=180)(docdata)

    firm, _ = clients.client(
        {
            BOOKS: _BOOKS,
            "october.csv": october,
            "092026.json": _gstr2b(change=_invoice(TOOLS, "MT-7830", "28-08-2026", 10000, igst=1800)),
            "122026.json": _gstr2b(period="122026", change=of_october),
        }
    )
    late = {
        "gstin": TOOLS,
        "document_type": "invoice",
        "document_number": "MT-7830",
        "credit": {"igst": "1800.00", "cgst": "0.00", "sgst": "0.00", "cess": "0.00", "total": "1800.00"},
    }
    ret, _ = clients.draft(firm)
    notes = _said(ret["notes"], "code", "booked_in_another_month")
    assert [n["documents"] for n in notes] == [[late | {"booked_in": ["2026-10"]}]], ret["missing"]
    ret, _ = clients.draft(firm, ("2026-10-01", "2026-12-31"))
    assert [figures(ret)[field]["amount"] for field in ITC] == ["180.00", "90.00", "90.00", "0.00"], ret[
        "missing"
    ]
    notes = _said(ret["notes"], "code", "reported_in_another_month")
    assert [n["documents"] for n in notes] == [[late | {"reported_in": ["2026-09"]}]]
    says_how_to_withdraw(notes[0]["message"])  # of a register with a wrong date

    firm, _ = clients.client({BOOKS: _BOOKS, "092026.json": _gstr2b(["HF-2026-061"])})
    ret, _ = clients.draft(firm, ("2026-09-01", "2026-09-30"))
    notes = _said(ret["notes"], "code", "booked_in_another_month")
    named = [
        (d["document_number"], d["booked_in"], d["credit"]["total"]) for n in notes for d in n["documents"]
    ]
    assert named == [("HF-2026-061", ["2026-07"], "3600.00")]


def test_a_gstr2b_of_a_first_month_that_comes_after_the_draft_is_listed(harness: Harness) -> None:
    """Golden: in-gstr3b-2026q2 (Q17). Rule 5; tests/scenarios/test_documents_after_the_draft.py rules 1b and 1d. The quarter is drafted from its one
    GSTR-2B. Then one of July comes, and one of October, which has nothing for this return. Only July's is listed: the return as it
    stands rests on "one is enough", and drafted again it has no figure in Table 4(A)(5). Needs ISS-0143 as well."""
    clients = Clients(harness)
    firm, _ = clients.client({BOOKS: _BOOKS, QUARTERS: _QUARTERS})
    ret, _ = clients.draft(firm)
    assert figures(ret)[ITC[0]]["amount"] == "68000.00", ret["missing"]
    late = {"july.json": _gstr2b(JULY, period="072026", of=""), "october.json": _gstr2b(period="102026")}
    ids = put_documents(harness, firm, late)
    listed = get_return(harness, firm.preparer, ret["return_id"]).get("later_documents")
    assert [x["document_id"] for x in listed or []] == [ids["july.json"]]
    ret, _ = clients.draft(firm)
    assert figures(ret)[ITC[0]]["amount"] is None and "document.gstr2b" in ret["missing"]


def test_the_files_of_a_quarters_return_have_its_dates(harness: Harness) -> None:
    """Golden: in-gstr3b-2026q2 (Q1). Rule 5; tests/scenarios/in/test_made_from_in.py rule 3. Whoever reviews the return reads in ``made_from`` that
    it rests on one GSTR-2B from 1 July to 30 September, beside a purchase register from 6 July to 28 September. With the dates of September
    it would look as if two months were missing. Needs ISS-0126 as well."""
    clients = Clients(harness)
    firm, _ = clients.client({BOOKS: _BOOKS, QUARTERS: _QUARTERS})
    ret, _ = clients.draft(firm)
    assert figures(ret)[ITC[0]]["amount"] == "68000.00", ret["missing"]
    made_from = ret.get("made_from") or {}
    dates = {
        kind: [(f["first_date"], f["last_date"]) for f in made_from.get(kind, {}).get("files", [])]
        for kind in ("purchase_register", "gstr2b")
    }
    assert dates == {"purchase_register": [("2026-07-06", "2026-09-28")], "gstr2b": [QUARTER]}
