"""A purchase that the books have in several lines, one for each tax rate, is one document for the match with GSTR-2B (ISS-0137).

Goods at 5 % and goods at 18 % on one invoice are two lines in many a purchase register. GSTR-2B has one set of amounts for the
invoice, so neither line is what GSTR-2B has. Nothing was matched, the credit was in no return, and the firm was told to ask the
supplier for what the supplier had reported. With the three invoices of September in three lines each, 64,400.00 of credit was
missing from the return, which said nothing of it.

Golden: in-reco-2026q2 README section 7 (documents/purchase_register_2026-09_by_rate.csv is the September register with a line for each
rate), in-gstr3b-2026-09 README "Purchases in several lines". Sources:

- GSTR-2B has no amounts for each rate since October 2024, and GSTN's own tool compares the total taxable value and the taxes of a
  document: Matching Offline Tool, manual, section G.2 step 16 and question 23, https://tutorial.gst.gov.in/downloads/matchingtool.pdf
- A supplier gives a number to one invoice in a financial year: CGST Rules rule 46(b),
  https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule46_v1.00.html
- No credit on what is not in GSTR-2B: CGST Rules rule 36(4)(b),
  https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html
- Exempt goods are reported in total, in Table 8 of GSTR-1: https://tutorial.gst.gov.in/userguide/returns/Creation_of_Outward_Supplies_Return_in_GSTR-1.htm.
  The help of TallyPrime says that the total value of an invoice goes into its B2B section if it has exempt goods too:
  https://help.tallysolutions.com/tally-prime/gstr-1/india-gst-data-capturing-in-gstr-1-e-return-tally/. So GSTR-2B may have the taxable value
  with them or without, and both are taken. For a CA to confirm.

Rules (Team 1, 2027-01-01; the user's decision of that day)
===========================================================

The user was told the rule, an example (an invoice of 1,00,000.00 in two lines, 12,800.00 of credit that was missing) and the cost: the credit is too
high only if the books have an invoice split or entered twice by mistake and GSTR-2B has exactly the sum; lines with rounded tax can miss the sum by
a few paise, and the credit then stays out; a credit note in several lines that does not match leaves the table empty; earlier matches and drafts are
older ones. Asked "Accept all three: split invoices, swapped-date flag, second look at approvals?", they answered: "Yes, accept all three".

They raise Table 4(A)(5), and only where the books and GSTR-2B then agree to the paisa. One kind of figure goes: rule 10.

1. **One document** in the books are the lines of one register that are dated in the period and have the same supplier GSTIN, Document
   Type, Document Number (upper and lower case do not matter) and financial year. Their dates may differ within the period: the match
   compares no dates.
2. **Which of its lines are GSTR-2B's document.** The first of these that has the same taxable value, IGST, CGST, SGST and cess:

   a. all lines together;
   b. one line by itself, as before, so that nothing that was matched is lost;
   c. all lines with tax together, without those that have none;
   d. one set of several: all lines, or those with tax, come to the document twice, three times and so on, and can be dealt into so
      many equal sets. The document is booked more than once.

   These lines are ``matched`` with it. No other choice of lines is tried: if two of three lines would come to it, the amounts differ.
   So thousands of lines take no search, and their order decides no amount. Of equal lines those are taken that write the number as
   GSTR-2B does, and of these the first: the order decides which of them is cited and which is left, and so the date of an entry.
3. **What is left of a matched document** is one entry, ``missing_in_gstr2b``, and on hold: a second booking, a line with a wrong number,
   exempt goods. Lines of it that are what GSTR-2B has under the supplier's other GSTIN are a ``gstin_mismatch`` by rule 4, as a row that is
   left is today, and on hold too.
4. **If no lines come to it,** there is one entry for the document, with the sums of all its lines, in the category it would have in one
   line: ``amount_mismatch``; ``gstin_mismatch``, for which number, date and taxable value are compared, in the order a, b, c; or
   ``missing_in_gstr2b``. A document that is set aside for a ruling (``not_matched``) cites all its lines, as before.
5. **An entry is a document.** ``register`` has the sums of its lines, and ``amount`` follows from them. ``document_number`` is as its first
   line writes it, ``document_date`` the earliest. ``lineage`` cites every line, as Table 4(A)(5) of the draft does. ``matched_count`` and the
   summary count documents. ``totals`` are sums of lines, as before.
6. **What the firm is told** in ``suggested_fix``:

   - of an entry with several lines: how many, as "3 lines", and that the amounts are their sum;
   - of what is left (rule 3): that GSTR-2B has the document and it is matched with other lines. Not that the supplier has not reported it,
     and not to ask them. If there is tax on it, that the document may be booked "twice";
   - of an ``amount_mismatch``, if a register has the same document in another month too: that month.

   No note on the return and no flag: a firm with such invoices would see it every month, and nothing is in doubt.
7. **Several registers:** as before (tests/scenarios/in/test_itc_match_in.py). The lines of a document on one register are compared with those on
   the other. A line on each of them, or one line here and three there, are different values, also if the sum is the same:
   ``document_differs``, no figure, and each register is named. The ``suggested_fix`` then says too that all lines of a document
   have to be on "one register".
8. **Another month.** Its lines are not added. An invoice with no line in the period is named in ``booked_in_another_month``
   (tests/scenarios/in/test_late_invoice_in.py) if its lines are GSTR-2B's document by rule 2, on each register and in each month by itself.
   If it is booked there more than once, each booking is cited and each month is named, as before.
9. **Upper and lower case.** ``number_written_differently`` has a document if any of the lines taken writes the number otherwise than GSTR-2B.
10. **Credit and debit notes** are documents like invoices. A credit note whose lines do not come to GSTR-2B's leaves Table 4(A)(5) without
    a figure, as one in one line does (ISS-0104). That is new where GSTR-2B has the note without tax and the books have it with tax: the
    return had a figure, and it was silent about the credit that the books take off.
11. **Matches and returns from before** are older (tests/scenarios/test_results_of_older_logic.py, ``RULED_CHANGES``).

**The cost.** The credit is too high only if the books have an invoice in two parts, or twice, by mistake, and GSTR-2B has just the sum. The match
cites the lines. The firm corrects the register, uploads it and has the old one withdrawn, or enters the figure by hand.

NOT COVERED: tax that was rounded for each line, so that the sum is a paisa off. That is an ``amount_mismatch``, as for one line. A GSTR-2B from
before October 2024, with amounts for each rate and none for the document: it cannot be read, and the match says so.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from tests.acceptance_support import Harness
from tests.m2_support import as_sorted, document_bytes, normalise, require_list, result_data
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

RECO = "in-reco-2026q2"
MONTH = ("2026-09-01", "2026-09-30")
STEEL, TOOLS, TOOLS_KARNATAKA = "29ZZZCS1001A1ZG", "27ZZZCM2002B1ZL", "29ZZZCM2002B1ZH"
DIGITAL = "07ZZZCD6006F1ZC"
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
GOLDEN_MATCH = expected(RECO, "gstr2b_itc.json")
GOLDEN_DRAFT = {f["field"]: f for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
ITC = [field for field in GOLDEN_DRAFT if field.startswith("4(A)(5)")]
HEADER, *_ROWS = in_document(PURCHASE_REGISTER).decode().splitlines()
ROW = dict(enumerate(_ROWS, start=2))  # line of the golden register -> its text
BY_RATE = document_bytes(RECO, "purchase_register_2026-09_by_rate.csv").decode().splitlines()[1:]
IN_LINES = {n: BY_RATE[3 * i : 3 * i + 3] for i, n in enumerate(ROW)}  # the same at 5, 18 and 40 %


def _register(rows: list[str], eol: str = "\n") -> bytes:
    return "".join(f"{row}{eol}" for row in [HEADER, *rows]).encode()


def _at(name: str, *lines: int) -> list[dict[str, str]]:
    return [{"file": name, "locator": f"line:{n}"} for n in lines]


class Clients:
    """Clients of the golden firm in one app, each with the golden sales register and files of its own."""

    def __init__(self, h: Harness) -> None:
        self.h, self.firm, self.count = h, seed_firm(h, IN_DATASET, PEOPLE_IN), 0

    def client(self, files: dict[str, bytes]) -> Firm:
        self.count += 1
        client_id = f"in-ret-lines-{self.count}"
        self.h.seed_client(self.firm.tenant_id, client_id, "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        firm = replace(self.firm, client_id=client_id, files={})
        put_documents(self.h, firm, {SALES_REGISTER: in_document(SALES_REGISTER)} | files)
        return firm

    def match(self, firm: Firm, period: tuple[str, str] = MONTH) -> dict[str, Any]:
        return reconciled(self.h, firm, "gstr2b_itc", period)

    def draft(self, firm: Firm) -> dict[str, Any]:
        task = request_draft(self.h, firm.preparer, firm, "GSTR-3B", *MONTH)
        return get_return(self.h, firm.preparer, return_id_of(task))

    def withdraw(self, firm: Firm, *names: str) -> None:
        for document_id, name in firm.files.items():
            if name in names:
                withdraw_ok(self.h, firm.manager, firm.client_id, document_id, "All of it is on another one")


def _entries(match: dict[str, Any], key: str, firm: Firm) -> list[dict[str, Any]]:
    return as_sorted([normalise(m, KEYS, firm.files) for m in require_list(result_data(match), key, match)])


def _refs(found: dict[str, Any], firm: Firm) -> list[dict[str, Any]]:
    return sorted_refs([lineage_name(ref, firm.files) for ref in found["lineage"]])


def _of(match: dict[str, Any], number: str) -> list[dict[str, Any]]:
    """The entries of a match under this number, those that are matched first."""
    data = result_data(match)
    return [m for key in ("matched", "mismatches") for m in data[key] if m["document_number"] == number]


def _the_one_of(match: dict[str, Any], number: str) -> dict[str, Any]:
    found = _of(match, number)
    said = [(m["category"], m["amount"]) for m in found]
    assert len(found) == 1, f"one document has {len(found)} entries: {said}"
    return found[0]


def _findings(match: dict[str, Any], code: str) -> list[dict[str, Any]]:
    return [f for f in result_data(match).get("register_findings") or [] if f["finding"] == code]


def _speaks_of_lines(entry: dict[str, Any], lines: int) -> None:
    text = entry["suggested_fix"]
    assert lines == 1 or re.search(rf"\b{lines} lines\b", text), text


def _is_golden(match: dict[str, Any], firm: Firm, place: dict[int, list[dict[str, str]]]) -> None:
    """The golden match, with the golden register's line ``n`` cited at ``place[n]``."""
    assert match["outcome"] == "ok", match["summary"]
    assert result_data(match)["totals"] == GOLDEN_MATCH["totals"]
    for key in ("matched", "mismatches"):
        want = []
        for m in GOLDEN_MATCH[key]:
            refs = [ref for r in m["lineage"] for ref in _placed(r, place)]
            want.append({**{k: m[k] for k in KEYS}, "lineage": sorted_refs(refs)})
        got = [{**m, "lineage": sorted_refs(m["lineage"])} for m in _entries(match, key, firm)]
        assert as_sorted(got) == as_sorted(want), key


def _placed(ref: dict[str, str], place: dict[int, list[dict[str, str]]]) -> list[dict[str, str]]:
    if ref["file"] != PURCHASE_REGISTER:
        return [ref]
    return place[int(ref["locator"].removeprefix("line:"))]


def test_credit_of_purchases_in_several_lines_is_in_the_return(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Purchases in several lines" 30 and 31. Source: rules 2 and 5. MT-7781 with goods at 5, 18 and 40 % in three
    lines, IGST 2,750.00 + 29,250.00 + 13,000.00 = 45,000.00: Table 4(A)(5) is the golden one, IGST 46,400.00. It was 1,400.00, and nothing in
    the return said why. Then every purchase and the credit note in three lines: the golden figures again, where there was none for
    want of the credit note. Each of the four figures cites every line. No flag, no note."""
    clients = Clients(harness)
    for several in ([3], list(ROW)):
        rows: list[str] = []
        place: dict[int, list[dict[str, str]]] = {}
        for n, row in ROW.items():
            held = IN_LINES[n] if n in several else [row]
            place[n] = _at("books.csv", *range(len(rows) + 2, len(rows) + len(held) + 2))
            rows += held
        firm = clients.client({"books.csv": _register(rows), GSTR2B: in_document(GSTR2B)})
        ret = clients.draft(firm)
        amounts = {field: f["amount"] for field, f in figures(ret).items()}
        assert amounts == {field: f["amount"] for field, f in GOLDEN_DRAFT.items()}, several
        for field in ITC:
            want = [ref for r in GOLDEN_DRAFT[field]["lineage"] for ref in _placed(r, place)]
            assert _refs(figures(ret)[field], firm) == sorted_refs(want), field
        assert (ret["outcome"], ret["missing"], flagged_fields(ret), ret["notes"]) == ("ok", [], [], [])


# A line in the books, by hand: taxable value, IGST, cess. "5", "18" and "40" are goods at these rates; "whole" is 5 and 18 in one line;
# "part" and "rest" are 18 in two; "half" is half of 900.00 at 18 %; "cess" is 40 with cess on it.
LINE = {
    "5": ("400.00", "20.00", "0.00"),
    "18": ("500.00", "90.00", "0.00"),
    "40": ("100.00", "40.00", "0.00"),
    "exempt": ("300.00", "0.00", "0.00"),
    "free": ("0.00", "0.00", "0.00"),
    "whole": ("900.00", "110.00", "0.00"),
    "part": ("200.00", "36.00", "0.00"),
    "rest": ("300.00", "54.00", "0.00"),
    "half": ("450.00", "81.00", "0.00"),
    "cess": ("100.00", "40.00", "12.00"),
}
Amounts = tuple[str, str, str, str, str]  # taxable value, IGST, CGST, SGST, cess


def _igst(taxable: str, igst: str, cess: str = "0.00") -> Amounts:
    return (taxable, igst, "0.00", "0.00", cess)


FIVE_AND_18, HALVES = _igst("900.00", "110.00"), _igst("900.00", "162.00")
IN_KARNATAKA: Amounts = ("900.00", "0.00", "55.00", "55.00", "0.00")
TEN_AND_TEN: Amounts = ("400.00", "0.00", "10.00", "10.00", "0.00")


@dataclass(frozen=True)
class Purchase:
    """A document in the books and in GSTR-2B, by hand (golden README section 7b). ``taken``: which of its lines make the entry with GSTR-2B's
    document, or without one; ``amount``: of that entry. The other lines are what is left."""

    number: str
    lines: str
    reported: Amounts | None
    taken: str
    amount: str
    category: str = "matched"
    supplier: str = TOOLS
    reported_by: str = TOOLS
    document_type: str = "Invoice"
    itcavl: str = "Y"
    days: str = ""  # of each line; the 9th unless given
    written: str = ""  # how each line writes the number


PURCHASES = [
    # one line by itself, where all together are not the document: what was matched before
    Purchase("L/01", "18 5", _igst("500.00", "90.00"), "18", "90.00"),
    Purchase("L/02", "18 exempt", _igst("500.00", "90.00"), "18", "90.00"),
    Purchase("L/03", "whole whole", FIVE_AND_18, "whole", "110.00"),
    Purchase("L/04", "whole 5 18", FIVE_AND_18, "whole", "110.00"),
    # all lines together
    Purchase("L/05", "5 18", FIVE_AND_18, "5 18", "110.00"),
    Purchase("L/06", "5 18 40", _igst("1000.00", "150.00"), "5 18 40", "150.00"),
    Purchase("L/07", "5 18 exempt", _igst("1200.00", "110.00"), "5 18 exempt", "110.00"),
    Purchase("L/08", "18 exempt", _igst("800.00", "90.00"), "18 exempt", "90.00"),
    Purchase("L/09", "half half", HALVES, "half half", "162.00"),
    Purchase("L/10", "18 free", _igst("500.00", "90.00"), "18 free", "90.00"),
    Purchase("L/11", "5 cess", _igst("500.00", "60.00", "12.00"), "5 cess", "72.00"),
    Purchase("L/12", "5 18", FIVE_AND_18, "5 18", "110.00", days="12 10"),
    Purchase("L/13", "5 18", FIVE_AND_18, "5 18", "110.00", written="l/13 L/13"),
    Purchase("L/14", "5 18", FIVE_AND_18, "5 18", "110.00"),
    Purchase("L/14", "40 5", _igst("500.00", "60.00"), "40 5", "60.00", document_type="Debit Note"),
    Purchase("L/15", "5 18", FIVE_AND_18, "5 18", "110.00", itcavl="N"),
    # those with tax
    Purchase("L/16", "5 18 exempt", FIVE_AND_18, "5 18", "110.00"),
    # one set of several
    Purchase("L/17", "5 18 5 18", FIVE_AND_18, "5 18", "110.00", written="l/17 l/17 L/17 L/17"),
    Purchase("L/18", "half half half half half half", HALVES, "half half", "162.00"),
    Purchase("L/19", "5 18 exempt 5 18 exempt", _igst("1200.00", "110.00"), "5 18 exempt", "110.00"),
    Purchase("L/20", "5 18 exempt 5 18 exempt", FIVE_AND_18, "5 18", "110.00"),
    # none: the amounts differ
    Purchase("L/21", "5 18 40", FIVE_AND_18, "5 18 40", "-40.00", "amount_mismatch"),
    Purchase("L/22", "5 18 5", FIVE_AND_18, "5 18 5", "-20.00", "amount_mismatch"),
    Purchase("L/23", "half half half", HALVES, "half half half", "-81.00", "amount_mismatch"),
    Purchase("L/24", "5 18 5 part rest", FIVE_AND_18, "5 18 5 part rest", "-110.00", "amount_mismatch"),
    Purchase("L/25", "5 18", _igst("900.00", "110.01"), "5 18", "0.01", "amount_mismatch"),
    Purchase("L/26", "5 18", _igst("900.01", "110.00"), "5 18", "0.00", "amount_mismatch"),
    Purchase("L/27", "5 18", IN_KARNATAKA, "5 18", "0.00", "amount_mismatch"),
    Purchase("L/28", "5 cess", _igst("500.00", "60.00", "11.00"), "5 cess", "-1.00", "amount_mismatch"),
    # two suppliers with one number; not in GSTR-2B; under the supplier's other GSTIN
    Purchase("L/29", "5", FIVE_AND_18, "5", "90.00", "amount_mismatch"),
    Purchase("L/29", "18", None, "18", "90.00", "missing_in_gstr2b", supplier=DIGITAL),
    Purchase("L/30", "5 18", None, "5 18", "110.00", "missing_in_gstr2b"),
    Purchase("L/31", "5 18", IN_KARNATAKA, "5 18", "110.00", "gstin_mismatch", reported_by=TOOLS_KARNATAKA),
    Purchase(
        "L/32", "5 18 exempt", IN_KARNATAKA, "5 18", "110.00", "gstin_mismatch", reported_by=TOOLS_KARNATAKA
    ),
    # two invoices of the supplier's two registrations with one number, both booked under the first: what is left is the other one
    Purchase("L/33", "18", _igst("500.00", "90.00"), "18", "90.00"),
    Purchase("L/33", "5", TEN_AND_TEN, "5", "20.00", "gstin_mismatch", reported_by=TOOLS_KARNATAKA),
]


def _view(gstin: str, amounts: Amounts) -> dict[str, str]:
    return dict(
        zip(("gstin", "taxable_value", "igst", "cgst", "sgst", "cess"), (gstin, *amounts), strict=True)
    )


def _together(lines: list[str]) -> Amounts:
    taxable, igst, cess = (f"{sum(Decimal(LINE[x][i]) for x in lines):.2f}" for i in range(3))
    return _igst(taxable, igst, cess)


def _rows_of(purchase: Purchase) -> list[tuple[Purchase, str, str, str]]:
    """Its lines in the books: the purchase, the key in ``LINE``, the number as written there, the date."""
    lines = purchase.lines.split()
    written = purchase.written.split() or [purchase.number] * len(lines)
    days = purchase.days.split() or ["09"] * len(lines)
    return [(purchase, x, n, f"2026-09-{d}") for x, n, d in zip(lines, written, days, strict=True)]


def _csv(row: tuple[Purchase, str, str, str]) -> str:
    purchase, line, number, day = row
    year, month, date = day.split("-")
    taxable, igst, cess = LINE[line]
    total = f"{sum(map(Decimal, LINE[line])):.2f}"
    cells = [
        purchase.supplier,
        "ZZZ Supplier",
        purchase.document_type,
        number,
        f"{date}-{month}-{year}",
        "29",
    ]
    return ",".join([*cells, taxable, igst, "0.00", "0.00", cess, total])


def _statement(purchases: list[Purchase], month: str = "092026") -> tuple[bytes, dict[int, str]]:
    """A GSTR-2B with these documents and no other, and where it has each: position in ``purchases`` -> JSON Pointer."""
    body = json.loads(in_document(GSTR2B))
    docdata = body["data"]["docdata"]
    shapes = {"b2b": (docdata["b2b"][0], "inv"), "cdnr": (docdata["cdnr"][0], "nt")}
    out: dict[str, list[dict[str, Any]]] = {"b2b": [], "cdnr": []}
    at: dict[int, str] = {}
    for i, purchase in enumerate(purchases):
        if purchase.reported is None:
            continue
        section = "b2b" if purchase.document_type == "Invoice" else "cdnr"
        shape, key = shapes[section]
        suppliers = [supplier["ctin"] for supplier in out[section]]
        if purchase.reported_by not in suppliers:
            suppliers.append(purchase.reported_by)
            out[section].append({**copy.deepcopy(shape), "ctin": purchase.reported_by, key: []})
        place = suppliers.index(purchase.reported_by)
        taxes = [float(x) for x in purchase.reported]
        document = {
            **shape[key][0],
            "dt": f"09-{month[:2]}-{month[2:]}",
            "val": round(sum(taxes), 2),
            "itcavl": purchase.itcavl,
            **dict(zip(("txval", "igst", "cgst", "sgst", "cess"), taxes, strict=True)),
        }
        document |= {"inum": purchase.number} if section == "b2b" else {"ntnum": purchase.number, "typ": "D"}
        out[section][place][key].append(document)
        at[i] = f"/data/docdata/{section}/{place}/{key}/{len(out[section][place][key]) - 1}"
    body["data"] |= {"rtnprd": month, "docdata": {name: held for name, held in out.items() if held}}
    return json.dumps(body).encode(), at


def _entry_of(
    purchase: Purchase, rows: list[tuple[int, str, str, str]], pointer: str | None, category: str, amount: str
) -> dict[str, Any]:
    """The entry of these lines of a purchase, each ``(line number, key in LINE, number, date)``, in the order of the file."""
    lineage = _at("books.csv", *(n for n, *_ in rows))
    if pointer:
        lineage.append({"file": "statement.json", "locator": pointer})
    reported = purchase.reported if pointer else None
    return {
        "category": category,
        "document_type": purchase.document_type.lower().replace(" ", "_"),
        "document_number": rows[0][2],
        "document_date": min(day for *_, day in rows),
        "register": _view(purchase.supplier, _together([x for _, x, _, _ in rows])),
        "gstr2b": _view(purchase.reported_by, reported) if reported else None,
        "amount": amount,
        "lineage": sorted_refs(lineage),
    }


def test_which_lines_are_the_document(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 7b, with the amounts by hand. Source: rules 1 to 6, 9 and 10. One register with 35 purchases in 93 lines, of
    which 22 are matched: by all lines, by one, by those with tax, or by one set of several. Each document has one entry with the sum of its
    lines, and one more for what is left. Register ITC 4,875.00, GSTR-2B 3,509.01, eligible 2,266.00 (it was 580.00, from the six with a line
    that is the document), on hold 2,609.00. The same with the lines in reverse, and with those of a document far apart."""
    statement, at = _statement(PURCHASES)
    listed = [row for purchase in PURCHASES for row in _rows_of(purchase)]
    assert len(listed) == 93
    clients = Clients(harness)
    for order in (listed, listed[::-1], [row for i in range(7) for row in listed[i::7]]):
        books = _register([_csv(row) for row in order])
        firm = clients.client({"books.csv": books, "statement.json": statement})
        match = clients.match(firm)
        assert match["outcome"] == "ok", match["summary"]
        data = result_data(match)
        assert data["totals"] == {
            "register_itc": _heads("4851.00", "0.00", "24.00", "4875.00"),
            "gstr2b_itc": _heads("3136.01", "175.00", "23.00", "3509.01"),
            "eligible_itc": _heads("2254.00", "0.00", "12.00", "2266.00"),
            "itc_on_hold": _heads("2597.00", "0.00", "12.00", "2609.00"),
        }

        want: dict[str, list[dict[str, Any]]] = {"matched": [], "mismatches": []}
        left_over: dict[int, bool] = {}  # first line of what is left of a document -> whether it has tax
        unreported: set[int] = set()  # first line of a document that GSTR-2B does not have
        for i, purchase in enumerate(PURCHASES):
            rows = [(n, *row[1:]) for n, row in enumerate(order, 2) if row[0] is purchase]
            taken: list[tuple[int, str, str, str]] = []
            for line in purchase.taken.split():
                equal = [row for row in rows if row[1] == line and row not in taken]
                taken.append(min(equal, key=lambda row: (row[2] != purchase.number, row[0])))
            entry = _entry_of(purchase, sorted(taken), at.get(i), purchase.category, purchase.amount)
            want["matched" if purchase.category == "matched" else "mismatches"].append(entry)
            if left := [row for row in rows if row not in taken]:
                amounts = _together([x for _, x, _, _ in left])
                itc = f"{Decimal(amounts[1]) + Decimal(amounts[4]):.2f}"
                want["mismatches"].append(_entry_of(purchase, left, None, "missing_in_gstr2b", itc))
                left_over[left[0][0]] = itc != "0.00"
            elif purchase.category == "missing_in_gstr2b":
                unreported.add(rows[0][0])
        for key, entries in want.items():
            got = [{**m, "lineage": sorted_refs(m["lineage"])} for m in _entries(match, key, firm)]
            assert as_sorted(got) == as_sorted(entries), key
        assert data["matched_count"] == len(want["matched"]) == 22

        for m in data["mismatches"]:
            cited = [int(r["locator"][5:]) for r in m["lineage"] if r["locator"].startswith("line:")]
            _speaks_of_lines(m, len(cited))
            text = m["suggested_fix"].lower()
            if m["category"] == "missing_in_gstr2b" and min(cited) in left_over:
                assert "not reported" not in text and "ask the supplier" not in text, text
                assert "twice" in text or not left_over[min(cited)], text
            assert min(cited) not in unreported or "supplier" in text, text

        # L/13, and not L/17, of which the lines are taken that write the number as GSTR-2B does
        (note,) = data["register_findings"]
        spelt = [(n, number) for n, (p, _, number, _) in enumerate(order, 2) if p.number == "L/13"]
        thirteenth = next(i for i, purchase in enumerate(PURCHASES) if purchase.number == "L/13")
        assert note["finding"] == "number_written_differently"
        written = [number for _, number in spelt]
        named = {"gstin": TOOLS, "document_type": "invoice", "register": written, "gstr2b": "L/13"}
        assert note["documents"] == [named]
        pointer = {"file": "statement.json", "locator": at[thirteenth]}
        assert _refs(note, firm) == sorted_refs([*_at("books.csv", *(n for n, _ in spelt)), pointer])


def _heads(igst: str, half: str, cess: str, total: str) -> dict[str, str]:
    return {"igst": igst, "cgst": half, "sgst": half, "cess": cess, "total": total}


def test_lines_of_one_number_in_two_financial_years(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 7c. Source: rule 1; CGST Rules rule 46(b), a number is "unique for a financial year". Y/1 of 31 March
    2026 in two lines (900.00, IGST 110.00) and Y/1 of 1 April 2026 in two others (500.00, IGST 60.00 and cess 12.00) are two invoices,
    each in the GSTR-2B of its month. Matched for March and April together: both, eligible 182.00."""
    march = Purchase("Y/1", "5 18", FIVE_AND_18, "5 18", "110.00")
    april = Purchase("Y/1", "5 cess", _igst("500.00", "60.00", "12.00"), "5 cess", "72.00")
    rows = [_csv(row).replace("09-09-2026", "31-03-2026") for row in _rows_of(march)]
    rows += [_csv(row).replace("09-09-2026", "01-04-2026") for row in _rows_of(april)]
    clients = Clients(harness)
    firm = clients.client(
        {
            "books.csv": _register([rows[0], rows[2], rows[1], rows[3]]),
            "march.json": _statement([march], "032026")[0],
            "april.json": _statement([april], "042026")[0],
        }
    )
    match = clients.match(firm, ("2026-03-01", "2026-04-30"))
    assert match["outcome"] == "ok", match["summary"]
    found = [(m["category"], m["document_date"], m["amount"], _refs(m, firm)) for m in _of(match, "Y/1")]
    pointer = "/data/docdata/b2b/0/inv/0"
    assert sorted(found, key=lambda m: m[1]) == [
        ("matched", day, amount, sorted_refs([*_at("books.csv", *lines), {"file": file, "locator": pointer}]))
        for day, amount, lines, file in (
            ("2026-03-31", "110.00", (2, 4), "march.json"),
            ("2026-04-01", "72.00", (3, 5), "april.json"),
        )
    ]
    assert result_data(match)["totals"]["eligible_itc"] == _heads("170.00", "0.00", "12.00", "182.00")


def test_lines_on_several_registers(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 7d. Source: rule 7; the user's decision of 2026-12-31 (if two registers differ, the figure stays empty
    until the wrong one is withdrawn, whatever the upload order). The register with a line for each rate, and the same saved again: the golden
    match, each document counted once. A register for each rate, or one register with a line for each document and one with three, in either
    order: no figure, every register named, a finding for each of the seven documents, and the advice that all lines of a document have to be on
    one register. The firm does that and withdraws the others: the golden match."""
    clients = Clients(harness)
    statement = {GSTR2B: in_document(GSTR2B)}
    in_threes = {n: _at("by-rate.csv", *range(3 * i + 2, 3 * i + 5)) for i, n in enumerate(ROW)}

    firm = clients.client(
        {"by-rate.csv": _register(BY_RATE), "again.csv": _register(BY_RATE[::-1], "\r\n")} | statement
    )
    match = clients.match(firm)
    _is_golden(match, firm, in_threes)
    (repeated,) = _findings(match, "repeated_documents")
    assert _refs(repeated, firm) == sorted_refs(_at("again.csv", *range(2, 23)))

    each_rate = {f"{rate}-per-cent.csv": BY_RATE[i::3] for i, rate in enumerate((5, 18, 40))}
    one_line = {"one-line.csv": list(ROW.values())}
    by_rate = {"by-rate.csv": BY_RATE}
    for registers in (each_rate, one_line | by_rate, by_rate | one_line):
        firm = clients.client({name: _register(rows) for name, rows in registers.items()} | statement)
        match = clients.match(firm)
        assert match["outcome"] == "unknown", f"decided without a person: {match['summary']}"
        named = [firm.files[entry.removeprefix("document:")] for entry in match["result"]["missing"]]
        assert named == list(registers)
        differing = _findings(match, "document_differs")
        want = [
            [
                ref
                for name, rows in registers.items()
                for ref in _at(name, *(n for n, row in enumerate(rows, 2) if row in (ROW[k], *IN_LINES[k])))
            ]
            for k in ROW
        ]
        assert sorted(map(str, (_refs(f, firm) for f in differing))) == sorted(
            map(str, map(sorted_refs, want))
        )
        for finding in differing:
            assert "one register" in finding["suggested_fix"], finding["suggested_fix"]
        if "by-rate.csv" not in registers:
            put_documents(harness, firm, {"by-rate.csv": _register(BY_RATE)})
        clients.withdraw(firm, *(name for name in registers if name != "by-rate.csv"))
        _is_golden(clients.match(firm), firm, in_threes)


def test_lines_in_another_month(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Purchases in several lines" 32 to 34. Source: rule 8; tests/scenarios/in/test_late_invoice_in.py rules 2, 3
    and 5. SS/26-27/0451 in three lines, CGST = SGST 550.00, 5,850.00 and 2,600.00.

    - The third line is dated 28 August, the others and GSTR-2B 5 September: the amounts differ, 12,800.00 in the books against 18,000.00,
      and the advice names August. No credit, as before.
    - All three and GSTR-2B are of 28 August. The register has the invoice twice more, in one line each of 3 October, and another register has
      the three lines twice. September's match and draft name the invoice once, with its credit of 18,000.00 and both months, and cite every line.
    - The three lines of August once, with one paisa less in the third, or with the third on another register: not named, as no register has what
      GSTR-2B has, and the advice says that the amounts differ."""
    clients = Clients(harness)
    others = [ROW[n] for n in ROW if n != 2]
    september, august = IN_LINES[2], [row.replace("05-09-2026", "28-08-2026") for row in IN_LINES[2]]
    of_august = in_document(GSTR2B).replace(b'"dt": "05-09-2026"', b'"dt": "28-08-2026"')
    assert of_august != in_document(GSTR2B)
    number = "SS/26-27/0451"
    low = {"4(A)(5).central_tax": "-900.00", "4(A)(5).state_ut_tax": "-900.00"}
    without = {field: f["amount"] for field, f in GOLDEN_DRAFT.items()} | low

    rows = [*others, *september[:2], august[2]]
    firm = clients.client({"books.csv": _register(rows), GSTR2B: in_document(GSTR2B)})
    match = clients.match(firm)
    entry = _the_one_of(match, number)
    assert (entry["category"], entry["amount"]) == ("amount_mismatch", "5200.00")
    assert entry["register"] == _view(STEEL, ("87000.00", "0.00", "6400.00", "6400.00", "0.00"))
    _speaks_of_lines(entry, 2)
    assert "August" in entry["suggested_fix"], entry["suggested_fix"]
    assert _findings(match, "booked_in_another_month") == []
    assert {field: f["amount"] for field, f in figures(clients.draft(firm)).items()} == without

    october = ROW[2].replace("05-09-2026", "03-10-2026")
    books = {
        "books.csv": _register([*others, *august, october, october]),
        "august.csv": _register([*august[::-1], *august]),
    }
    firm = clients.client(books | {GSTR2B: of_august})
    match, ret = clients.match(firm), clients.draft(firm)
    credit = {"igst": "0.00", "cgst": "9000.00", "sgst": "9000.00", "cess": "0.00", "total": "18000.00"}
    named = [
        {
            "gstin": STEEL,
            "document_type": "invoice",
            "document_number": number,
            "booked_in": ["2026-08", "2026-10"],
            "credit": credit,
        }
    ]
    notes = [note for note in ret["notes"] if note["code"] == "booked_in_another_month"]
    pointer = {"file": GSTR2B, "locator": "/data/docdata/b2b/0/inv/0"}
    cited = sorted_refs([*_at("books.csv", *range(8, 13)), *_at("august.csv", *range(2, 8)), pointer])
    for said in (_findings(match, "booked_in_another_month"), notes):
        assert [(x["documents"], _refs(x, firm)) for x in said] == [(named, cited)]
    assert {field: f["amount"] for field, f in figures(ret).items()} == without

    less = august[2].replace("2600.00,2600.00,0.00,18200.00", "2600.00,2599.99,0.00,18199.99")
    assert less != august[2]
    two = [*others, *august[:2]]
    for books in (
        {"books.csv": _register([*two, less])},
        {"books.csv": _register(two), "august.csv": _register(august[2:])},
    ):
        match = clients.match(clients.client(books | {GSTR2B: of_august}))
        assert _findings(match, "booked_in_another_month") == [], list(books)
        entry = _the_one_of(match, number)
        assert entry["category"] == "missing_in_register"
        advice = entry["suggested_fix"]
        assert [w for w in ("August", "amounts") if w not in advice] == [], advice


def test_documents_in_lines_that_await_a_person_or_a_ruling(harness: Harness) -> None:
    """Golden: in-reco-2026q2 README section 7e. Source: rules 4 and 10; ISS-0104. The credit note SS/CN/0032 leaves the match and the draft without
    a figure, as in one line, and is one entry with the sum of its lines:

    - without its line at 5 % it is 7,800.00 with CGST = SGST 845.00, where GSTR-2B has 10,000.00 and 900.00: -1,800.00 - (-1,690.00) = -110.00;
    - in all three lines, where GSTR-2B has it without tax: 0.00 - (-1,800.00) = 1,800.00. CGST and SGST were 9,000.00 each in the return, which
      did not say that the books take 900.00 off each.

    And VL/889 in two lines, under reverse charge in GSTR-2B: set aside with both lines, which count in no total, as before."""
    clients = Clients(harness)
    without_tax = json.loads(in_document(GSTR2B))
    without_tax["data"]["docdata"]["cdnr"][0]["nt"][0] |= {"val": 10000, "cgst": 0, "sgst": 0}
    for lines, reported, taxable, half, amount in (
        (IN_LINES[6][1:], in_document(GSTR2B), "7800.00", "845.00", "-110.00"),
        (IN_LINES[6], json.dumps(without_tax).encode(), "10000.00", "900.00", "1800.00"),
    ):
        rows = [*(ROW[n] for n in ROW if n != 6), *lines]
        firm = clients.client({"books.csv": _register(rows), GSTR2B: reported})
        match, ret = clients.match(firm), clients.draft(firm)
        doubt = [f"match.gstr2b_credit_note:{STEEL}/SS/CN/0032"]
        assert (match["result"]["missing"], ret["missing"]) == (doubt, doubt), amount
        assert [figures(ret)[field]["amount"] for field in ITC] == [None] * 4
        entry = _the_one_of(match, "SS/CN/0032")
        assert (entry["category"], entry["amount"]) == ("amount_mismatch", amount)
        assert entry["register"] == _view(STEEL, (taxable, "0.00", half, half, "0.00"))
        pointer = {"file": GSTR2B, "locator": "/data/docdata/cdnr/0/nt/0"}
        assert _refs(entry, firm) == sorted_refs([*_at("books.csv", *range(8, 8 + len(lines))), pointer])
        _speaks_of_lines(entry, len(lines))

    set_aside = "gstr2b_092026_reverse_charge.json"
    freight = "29ZZZPV5005E1Z2,ZZZ Vrishabhavathi Logistics,Invoice,VL/889,15-09-2026,29"
    halves = [f"{freight},{x}" for x in ("5000.00,0.00,450.00,450.00,0.00,5900.00", "3000.00,0.00,270.00,270.00,0.00,3540.00")]  # fmt: skip
    firm = clients.client(
        {"books.csv": _register([*ROW.values(), *halves]), set_aside: document_bytes(RECO, set_aside)}
    )
    match = clients.match(firm)
    assert match["result"]["missing"] == ["ruling.gstr2b_reverse_charge"]
    (aside,) = result_data(match)["not_matched"]
    pointer = {"file": set_aside, "locator": "/data/docdata/b2b/3/inv/0"}
    assert _refs(aside, firm) == sorted_refs([*_at("books.csv", 9, 10), pointer])
    assert _of(match, "VL/889") == []
    assert {k: v["total"] for k, v in result_data(match)["totals"].items() if k != "gstr2b_itc"} == {
        "register_itc": "82822.21",
        "eligible_itc": "62600.00",
        "itc_on_hold": "20222.21",
    }
