"""Dates of a register that look as if day and month were exchanged, or as if they had another year, are a red flag on the return.

Decided by the user on 2027-01-01. They were told that the flag names the lines, that the approver has to acknowledge it, that no figure
changes and that Lodgr turns no date back; and the cost: some right registers have the flag and some exchanged ones do not, mainly those of
very small firms ("How often" below). Asked "Accept all three: split invoices, swapped-date flag, second look at approvals?", they answered:
"Yes, accept all three". The rules below are Team 1's.

What it is for: a spreadsheet that reads dates month first takes ``02-09-2026`` for 9 February. Made to write DD-MM-YYYY, which is all that Lodgr
reads, it writes ``09-02-2026``. ``18-09-2026`` is no date for it, and it leaves that as it is. So the sales from the 1st to the 12th leave
September's return, all but those of the 9th, and a sale of 9 May comes into it as ``05-09-2026``. The rest is summed, and nothing says so.
Sources: CLAUDE.md "Model guardrails", non-negotiables 4 and 5. Microsoft (read 2027-01-01) says that Excel reads the columns of a .csv file by
its own default settings, and that these may expect day, month and year in another order than the file has:
https://support.microsoft.com/en-us/office/import-or-export-text-txt-or-csv-files-5250ac4c-663c-47ce-937b-339e391393ba; that it takes the order
from the computer's regional settings, and that a date typed without a year gets the current one:
https://learn.microsoft.com/en-us/troubleshoot/microsoft-365-apps/excel/two-digit-year-numbers.
Golden: in-gstr3b-2026-09 (README "Dates that look wrong" 41 to 49).

Rules (Team 1, 2027-01-01)
==========================

1. **Day and month look exchanged.** A date after the 12th reads one way only. One up to the 12th reads two ways, but for 01-01, 02-02 and so
   on to 12-12. Only the dates are looked at, and each different date of a file once, however many lines have it.
   a. A date that reads two ways **speaks for** the exchange if the month it would then be in has more than three times as many dates after
      the 12th as the month it is in now, and as each of the two months next to that. It **speaks against** the exchange the other way round:
      if the month it is in now has more than three times as many as the month it would then be in, and as each of the two next to that.
   b. The dates of a file look exchanged if more of them speak for it than against it: of all in the file; or of those that the exchange
      would bring into the return's period or take out of it. The second finds a register that is kept from April on and of which
      only this month's lines went through such a spreadsheet.
   c. A file without any date after the 12th is compared with the client's other registers for the same table: their dates after the 12th
      count in place of its own. If they have none either, nothing looks exchanged.
   So one date is enough if none speaks against it, and as many for as against are not enough.
2. **The year looks wrong.** A date looks as if it had another year if the register has more different dates in the same month of another
   year, and none at all in the month before its own and the month after. In a purchase register only if its own year is the later
   one: a bill can come a year late, but not a year early.
3. **Which lines.** Of the client's sales registers for Table 3.1 and of its purchase registers for Table 4(A)(5), those that are not withdrawn
   and can be read: each line whose date looks exchanged or as if it had another year, if with the other date it would come into
   the return's period or leave it.
   - Each register is looked at by itself, also one of which no line counts because another one has the same, and also when the table has no
     figure: where a right register and an exchanged one do not fit together, the flag says which of the two it is.
   - Not a line that is in the period either way, or in it neither way. The return of its own month has the flag for it.
   - Where only a part of a file was exchanged, right lines are named too: those of the 9th of another month, for September. Nothing in
     the file tells them from the exchanged ones.
   - A file that was uploaded twice is looked at once.
4. **The flag.** ``{"code": "dates_look_wrong", "message", "lineage"}``, one for each table, on its first figure (``3.1(a).taxable_value``,
   ``4(A)(5).integrated_tax``). ``lineage`` has each of these lines, ``{"document_id", "locator": "line:<n>"}``, however many they are.
   ``message`` says how many they are; that day and month look exchanged, or that the year looks wrong, or both; and to check the
   dates in the file and to upload it again if they are wrong. It does not say that they are wrong: see "How often". It has at most 400
   characters, and no file name, number of a document or name of anybody. If it speaks of withdrawing a register, then as
   tests/scenarios/in/test_sales_registers_in.py item 12 has it.
5. **From the draft on, until a draft without such a line.** It stays when the figure is changed or entered by hand and when that is
   cleared, and it is in the version, in what the approver acknowledges, in the dry run and in the export.
6. **Nothing else changes.** No amount, status, outcome, ``missing``, note or finding is another one because of the flag, and Lodgr turns no
   date back: the register is the firm's, and the firm corrects it.
7. **A file that only this flag cites was not used**, as with ``document_not_read`` (tests/scenarios/test_documents_not_read.py rule 6).
8. **What others say of it.** A match on its own (``reconcile.requested``) says nothing of these dates. The note ``booked_in_another_month``
   (tests/scenarios/in/test_late_invoice_in.py) names the invoices of GSTR-2B whose credit an exchanged purchase register takes away. But nobody
   has to acknowledge a note, and it does not say why. A register that came after the draft and has lines of this return only with the
   other date is in ``later_documents`` (tests/scenarios/test_documents_after_the_draft.py rule 1c), if its own dates show it.

Why a flag and not an empty table: the user wants no figure where files contradict each other, and a flag where something looks wrong. Here
one file is looked at, and a firm with one or two invoices a month sometimes has a right register that looks exchanged. With an empty
table it could only enter every figure by hand.

How often, on average over the firms of a kind. Made-up registers of twelve kinds of firms, for one month, from April on, for a quarter and from
April to March, 144,000 returns:
- **A right register with the flag:** none of a shop that is open every day or six days a week, or that opened on the 13th; none with 20
  invoices a month, or with bills once a week. With five invoices a month up to 1 return in 400, with two 1 in 50, with one 1 in 15.
  Purchases with bills that come late: up to 1 in 50.
- **A wrong return without it,** the whole register exchanged: none of the shops. With 20 invoices a month 1 in 750, with five up to 8 in 100,
  with two 25, with one 55. Purchases: ten a month up to 3 in 100, three a month 17.
- **Only the last month of a register from April on exchanged:** none of the shops' is missed, 7 in 100 with 20 invoices a month, 29 with five,
  24 of purchases with ten bills a month.
- **Another year:** no right register of up to a year has the flag. One line of a shop with the next year is always found; with five invoices a
  month 95 in 100 are.

NOT COVERED, because the dates do not show it:
- a register with sales in all twelve months from January to December. Each month has dates after the 12th, so none is out of place. From April
  to March it shows, as January 2027 is another month than January 2026;
- bills on one day up to the 12th of each month and nothing else, such as rent: rent of the 5th from April to September, exchanged, is 4 to
  9 May. If rent is due on the 9th and another register has only September, then the right one has the flag in September;
- a mistyped month, 18-06 for 18-09. In general a date of another month is no sign: a register that is kept from April on has them in every
  return. How many lines a return leaves out, and what they are worth, is a matter for ISS-0126 (each return lists its registers);
- other months' returns where only September was exchanged: a sale of 4 September counts in April's as 09-04-2026.
Not settled: which copy of a file that was uploaded twice is cited.
"""

from __future__ import annotations

import json
import re
from calendar import monthrange
from typing import Any

from tests.acceptance_support import Harness
from tests.m2_support import document_bytes
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    September,
    expected,
    export_again,
    figures,
    finish,
    flagged_fields,
    get_return,
    in_document,
    ok,
    reopen,
    request_draft,
    return_id_of,
    says_how_to_withdraw,
)

CODE = "dates_look_wrong"
SALES, ITC = "3.1(a).taxable_value", "4(A)(5).integrated_tax"  # the first figure of each table
GOLDEN = {f["field"]: f["amount"] for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
_SALES, _BOOKS = in_document(SALES_REGISTER), in_document(PURCHASE_REGISTER)
_HOSUR = document_bytes(IN_DATASET, "sales_register_2026-09_hosur-road.csv")
_SALE = (
    "29ZZZCB1010K1ZB,ZZZ Bhadra Interiors,Invoice,ZQ/{},{},29,Taxable,1000.00,0.00,90.00,90.00,0.00,1180.00"
)
_BILL = "29ZZZCS1001A1ZG,ZZZ Steel Traders,Invoice,ZQ/{},{},29,1000.00,0.00,90.00,90.00,0.00,1180.00"
# What the message says, of which there can be both (rule 4).
_EXCHANGED, _YEAR = r"\bday\b.*\bmonth\b|\bmonth\b.*\bday\b", r"\byears?\b"


def _exchanged(register: bytes) -> bytes:
    """``register`` as a spreadsheet leaves it that reads dates month first: 02-09-2026 becomes 09-02-2026, 18-09-2026 stays."""
    return re.sub(rb",(0\d|1[0-2])-(0\d|1[0-2])-(\d{4}),", rb",\2-\1-\3,", register)


def _dated(line: str, dates: str) -> bytes:
    """A register with ``line`` on each of these days, DD-MM of 2026 or with another year, in this order: the first is line 2."""
    header = (_SALES if line is _SALE else _BOOKS).decode().splitlines()[0]
    days = [day if len(day) > 5 else f"{day}-2026" for day in dates.split()]
    return "\n".join([header, *(line.format(n, day) for n, day in enumerate(days, start=1)), ""]).encode()


def _sold(dates: str) -> bytes:
    return _dated(_SALE, dates)


def _bought(dates: str) -> bytes:
    return _dated(_BILL, dates)


def _amounts(ret: dict[str, Any]) -> dict[str, str | None]:
    return {field: f["amount"] for field, f in figures(ret).items()}


def _says(
    ret: dict[str, Any],
    names: dict[str, str],
    at: dict[str, dict[str, list[int]]],
    words: tuple[str, ...] = (_EXCHANGED,),
) -> None:
    """The flag is on the figures in ``at`` and on no other, once on each, cites exactly the lines given there by file, and says how many
    they are, what looks wrong (``words``) and what to do (rules 3 and 4). ``names`` has the name of each document."""
    found = {field: [x for x in f["flags"] if x["code"] == CODE] for field, f in figures(ret).items()}
    assert [field for field, flags in found.items() if flags] == list(at)
    for field, lines in at.items():
        (flag,) = found[field]
        cited: dict[str, list[int]] = {}
        for ref in flag["lineage"]:
            assert set(ref) == {"document_id", "locator"}
            cited.setdefault(names[ref["document_id"]], []).append(int(ref["locator"].removeprefix("line:")))
        assert {name: sorted(numbers) for name, numbers in cited.items()} == lines
        message = flag["message"]
        assert re.search(rf"\b{sum(map(len, lines.values()))}\b", message) and len(message) <= 400, message
        for word in (
            *words,
            r"\bdates?\b",
            r"\bcheck|\bwhether\b|\bis it\b|\bare they\b|\bmake sure\b|\bsee if\b",
            r"\bupload",
        ):
            assert re.search(word, message.lower()), f"{message!r} does not say {word}"
        assert [x for x in ("NHS/", "MT-7781", "ZQ/", "ZZZ", ".csv") if x in message] == []
        if "withdr" in message.lower():
            says_how_to_withdraw(message)


FILES = {
    "sales-exchanged.csv": _exchanged(_SALES),
    "books-exchanged.csv": _exchanged(_BOOKS),
    SALES_REGISTER: _SALES,
    PURCHASE_REGISTER: _BOOKS,
    GSTR2B: in_document(GSTR2B),
}


def test_exchanged_dates_are_a_red_flag_the_approver_acknowledges(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Dates that look wrong" 41. Sources: CLAUDE.md "Model guardrails"; rules 1 and 3 to 6. Both
    registers went through a spreadsheet that reads dates month first. As before, the figures are the sums of what is left: 76,590.09 of
    tax too little, and 63,000.00 of credit. The first figure of each table now has a flag that cites the lines. It is there when the
    figure is changed by hand, in what the approver acknowledges and in the exported file. With the right files uploaded, the two others
    withdrawn and the return drafted again it is the golden draft, without a flag."""
    september = September(harness, FILES, ["sales-exchanged.csv", "books-exchanged.csv", GSTR2B])
    drafted = september.draft([])
    columns = ("taxable_value", "integrated_tax", "central_tax", "state_ut_tax", "cess")
    table = dict.fromkeys(GOLDEN, "0.00") | {
        "3.1(c).taxable_value": "16500.00",
        "3.1(e).taxable_value": "7250.00",
    }
    row = ("63737.18", "0.00", "5736.35", "5736.35", "0.00")
    table |= {f"3.1(a).{column}": amount for column, amount in zip(columns, row, strict=True)}
    credit = ("1400.00", "-900.00", "-900.00", "0.00")
    table |= {f"4(A)(5).{column}": amount for column, amount in zip(columns[1:], credit, strict=True)}
    names = {document_id: name for name, document_id in september.ids.items()}
    at = {SALES: {"sales-exchanged.csv": [2, 3, 5]}, ITC: {"books-exchanged.csv": [2, 3, 4]}}
    assert (_amounts(drafted), flagged_fields(drafted)) == (table, [SALES, ITC])
    _says(drafted, names, at)

    entered = september.enter([SALES, ITC])
    _says(entered, names, at)
    file, approval = finish(harness, september.firm, september.return_id)
    assert approval["acknowledged_flags"] == [SALES, ITC]
    exported = {f["field"]: sorted(f["flags"]) for f in json.loads(file)["figures"] if f["flags"]}
    assert exported == {field: [CODE, "differs_from_computation"] for field in (SALES, ITC)}
    ok(reopen(harness, september.firm.manager, september.return_id), 200, "reopen")
    cleared = september.clear([SALES, ITC])
    assert (cleared["version"], cleared["content"]) == (drafted["version"], drafted["content"])

    september.upload([SALES_REGISTER, PURCHASE_REGISTER])
    september.withdraw(["sales-exchanged.csv", "books-exchanged.csv"])
    again = september.draft([])
    assert (_amounts(again), flagged_fields(again)) == (GOLDEN, [])


_MONTHS = range(4, 11)
# A shop that is open every day, from 1 April to 9 October. Line 2 is 1 April, and each month's 1st is line 2, 32, 63, 93, 124, 155, 185.
_EVERY_DAY = [f"{day:02d}-{m:02d}" for m in _MONTHS for day in range(1, monthrange(2026, m)[1] + 1)][:192]
_SHOP = _sold(" ".join(_EVERY_DAY))
_SHOP_LINES = _SHOP.splitlines(keepends=True)
# The 1st to 12th of September but the 9th, which come in again, and the 9th of each other month, which goes.
_OF_SEPTEMBER = [10, 40, 71, 101, 132, *range(155, 163), 164, 165, 166, 193]
# Each a register of its own: the file, and the lines whose dates look wrong in September's return. "For" and "against": rule 1a.
SALES_CASES: dict[str, tuple[bytes, list[int]]] = {
    "as-it-is": (_SALES, []),
    "every-day": (_SHOP, []),
    "every-day-exchanged": (_exchanged(_SHOP), _OF_SEPTEMBER),
    "only-september-exchanged": (
        b"".join([*_SHOP_LINES[:154], _exchanged(b"".join(_SHOP_LINES[154:184])), *_SHOP_LINES[184:]]),
        _OF_SEPTEMBER,
    ),
    # 1a: how many dates after the 12th
    "three-times-as-many": (_sold("16-09 18-09 25-09 20-05 09-05"), []),
    "four-times-as-many": (_sold("16-09 18-09 21-09 25-09 20-05 09-05"), [7]),
    "four-sales-of-one-day": (_sold("18-09 18-09 18-09 18-09 20-05 09-05"), []),
    "the-months-next-to-it": (_sold("18-09 25-09 09-08 09-10"), []),
    "december-is-next-to-january": (_sold("20-12-2025 18-09 09-01"), []),
    # 1b: for and against
    "one-for": (_sold("18-09 09-02"), [3]),
    "one-for-one-against": (_sold("18-09 09-02 09-02 05-09"), []),  # two sales of one day
    "one-for-two-against": (_sold("18-09 25-09 09-03 03-09 05-09"), []),
    "two-for-one-against": (_sold("18-09 09-02 09-04 05-09"), [3, 4, 5]),
    "one-for-and-one-next-to-it": (_sold("18-09 25-09 09-02 08-09"), [4, 5]),
    "one-more-for-it-in-july": (_sold("20-07 18-09 09-02 05-09 07-02"), [4, 5]),
    "the-same-both-ways": (_sold("18-09 09-09"), []),
    # 1c: there are others beside it
    "nothing-after-the-12th": (_sold("03-09 08-09"), []),
    "rent-on-the-9th": (_sold("09-04 09-05 09-06 09-07 09-08 09-09"), []),
    # 3: sales of 2 and 3 July, and of 2 September a year ago, which this return has neither way
    "july-exchanged": (_sold("16-07 20-07 07-02 07-03"), []),
    "a-year-ago-exchanged": (_sold("18-09-2025 25-09-2025 09-02-2025"), []),
}
PURCHASE_CASES: dict[str, tuple[bytes, list[int]]] = {
    "books-as-they-are": (_BOOKS, []),
    "books-exchanged": (_exchanged(_BOOKS), [2, 3, 4]),
    "books-with-old-bills": (_bought("18-09 25-09 09-03 03-09 05-09 12-08"), []),
    "books-three-times-as-many": (_bought("16-09 18-09 25-09 20-05 09-05"), []),
    # 1c: the other purchases are of September
    "books-with-nothing-after-the-12th": (_bought("09-05 09-06"), [2, 3]),
}


def _drafted_twice(
    harness: Harness, tables: dict[str, dict[str, tuple[bytes, list[int]]]], words: tuple[str, ...]
) -> None:
    """Every register of ``tables`` by itself, all of them one client's. The right ones are uploaded, and the draft has no flag. Then come the
    others, one of them twice, and the next draft has exactly their lines. No table has a figure: the registers contradict each other
    and there is no GSTR-2B. Whatever other flags say of that they say in both drafts."""
    cases = {name: case for table in tables.values() for name, case in table.items()}
    wrong = [name for name, (_, lines) in cases.items() if lines]
    files = {name: raw for name, (raw, _) in cases.items()} | {"again": cases[wrong[0]][0]}
    september = September(harness, files, [name for name in cases if name not in wrong])
    preparer = september.firm.preparer

    def drafted(at: dict[str, dict[str, list[int]]], words: tuple[str, ...] = ()) -> dict[str, list[str]]:
        """The other flags of the return drafted (again), which has this one as in ``at``."""
        task = request_draft(harness, preparer, september.firm, "GSTR-3B", "2026-09-01", "2026-09-30")
        ret = get_return(harness, preparer, return_id_of(task))
        assert _amounts(ret) == dict.fromkeys(GOLDEN)
        names = {
            document_id: wrong[0] if name == "again" else name for name, document_id in september.ids.items()
        }
        _says(ret, names, at, words)
        return {
            field: [x["code"] for x in f["flags"] if x["code"] != CODE] for field, f in figures(ret).items()
        }

    others = drafted({})
    september.upload([*wrong, "again"])
    off = {
        field: {name: lines for name, (_, lines) in table.items() if lines} for field, table in tables.items()
    }
    assert drafted(off, words) == others


def test_which_dates_look_exchanged(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Dates that look wrong" 42 to 44. Sources: CLAUDE.md "Model guardrails"; rules 1, 3, 4 and 6. The
    register of a shop that is open every day, from April to the first days of October: no flag. The same exchanged, all of it or only
    September: the eleven lines of September that are gone, and the six that are on the 9th of another month. Then small ones, where it
    hangs on a single date."""
    _drafted_twice(harness, {SALES: SALES_CASES, ITC: PURCHASE_CASES}, (_EXCHANGED,))


# From September 2025 to September 2026: one sale a month, and two in the last.
_OVER_A_YEAR = " ".join([*(f"20-{m:02d}-2025" for m in range(9, 13)), *(f"20-{m:02d}" for m in range(1, 10))])
SALES_YEARS: dict[str, tuple[bytes, list[int]]] = {
    "two-other-years": (_sold("05-09 18-09 25-09 02-09-2062 18-09-2025"), [5, 6]),
    "three-sales-of-one-day": (_sold("05-09 18-09 28-09-2027 28-09-2027 28-09-2027"), [4, 5, 6]),
    "half-of-them": (_sold("05-09 18-09 28-09-2027 29-09-2027"), []),
    "a-line-of-september-2025": (_sold("05-09-2025 18-09-2025 25-09-2025 18-09"), [5]),
    "over-a-year": (_sold(f"{_OVER_A_YEAR} 25-09"), []),
    "of-another-month": (_sold("18-09 18-08 25-08 15-08-2025"), []),  # August's return has the flag
    "exchanged-as-well": (_sold("18-09 25-09 09-02 21-09-2027"), [4, 5]),
}
PURCHASE_YEARS: dict[str, tuple[bytes, list[int]]] = {
    "a-bill-of-the-year-after": (_bought("05-09 18-09 25-09 18-09-2027"), [5]),
    "a-bill-a-year-late": (_bought("05-09 18-09 25-09 15-09-2025"), []),
    "two-bills-a-year-late": (_bought("18-09 25-09 15-09-2025 16-09-2025"), []),
    "books-exchanged-as-well": (_bought("18-09 25-09 09-02 21-09-2027"), [4, 5]),
}


def test_which_dates_look_as_if_they_had_another_year(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Dates that look wrong" 47. Sources: CLAUDE.md "Model guardrails"; rules 2 to 4 and 6. A sale of
    September whose year was mistyped is in no return of this year, and nothing says so. Where a table has lines of both kinds, its one flag
    says both."""
    _drafted_twice(harness, {SALES: SALES_YEARS, ITC: PURCHASE_YEARS}, (_EXCHANGED, _YEAR))


def test_sales_that_the_exchange_brings_into_the_month(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Dates that look wrong" 45. Sources: CLAUDE.md "Model guardrails"; rules 1, 3 and 6. A register
    that is kept from April on, with a sale of 1,000.00 on the 2nd, the 9th and the 20th of each month, exchanged. September has seven
    sales in place of three, those of 9 April to 9 August among them, and lacks that of the 2nd; August has one in place of three. The flag
    names the lines of the return that is drafted. For July to September the total is right, but three sales are not of these months and
    three are missing."""
    days = " ".join(f"{day}-{m:02d}" for m in range(4, 10) for day in ("02", "09", "20"))
    september = September(harness, {"register": _exchanged(_sold(days))}, ["register"])
    preparer = september.firm.preparer
    names = {september.ids["register"]: "register"}
    for start, end, sales, lines in (
        ("2026-09-01", "2026-09-30", 7, [3, 6, 9, 12, 15, 17]),
        ("2026-08-01", "2026-08-31", 1, [14, 15]),
        ("2026-07-01", "2026-09-30", 9, [3, 6, 9, 11, 14, 17]),
    ):
        task = request_draft(harness, preparer, september.firm, "GSTR-3B", start, end)
        ret = get_return(harness, preparer, return_id_of(task))
        assert _amounts(ret)[SALES] == f"{sales}000.00"
        _says(ret, names, {SALES: {"register": lines}})


def test_the_flag_says_which_of_two_registers_is_exchanged(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Dates that look wrong" 46. Sources: the user's decision of 2026-12-31
    (tests/scenarios/in/test_sales_registers_in.py item 4); rules 3 and 6. Hosur Road's register is there as it is and exchanged. The two do not
    fit together, so Table 3.1 has no figure and both are named, as before. The flag cites the lines of the one. Once that is withdrawn the
    figures are the other's, without a flag."""
    files = {"hosur.csv": _HOSUR, "hosur (1).csv": _exchanged(_HOSUR)}
    september = September(harness, files, [*files])
    no_itc = ["document.purchase_register", "document.gstr2b"]
    drafted = september.draft([*files, *no_itc])
    assert [_amounts(drafted)[field] for field in GOLDEN] == [None] * len(GOLDEN)
    names = {document_id: name for name, document_id in september.ids.items()}
    _says(drafted, names, {SALES: {"hosur (1).csv": [2, 3, 4]}})
    september.withdraw(["hosur (1).csv"])
    alone = september.draft(no_itc)
    assert _amounts(alone)[SALES] == "220000.00"
    _says(alone, names, {})


def test_a_small_register_is_compared_with_the_others(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Dates that look wrong" 48. Sources: the user's decision of 2026-12-23
    (tests/scenarios/test_document_withdrawal.py item 5); rules 1c, 3 and 7. A small branch sold twice, on 3 and 5 September, so its register
    has no date after the 12th. Exchanged it has no line of September, and the return is Hosur Road's alone. Hosur Road's dates show that the
    two belong to September: the flag cites them. The return is approved and exported. Withdrawn after that, the small register stops
    nothing: no figure rests on it. As it should be it is added, without a flag."""
    files = {
        "hosur.csv": _HOSUR,
        "small-exchanged.csv": _sold("09-03 09-05"),
        "small.csv": _sold("03-09 05-09"),
    }
    september = September(
        harness,
        files | {PURCHASE_REGISTER: _BOOKS, GSTR2B: in_document(GSTR2B)},
        ["hosur.csv", "small-exchanged.csv", PURCHASE_REGISTER, GSTR2B],
    )
    ret = september.draft([])
    assert _amounts(ret)[SALES] == "220000.00"
    names = {document_id: name for name, document_id in september.ids.items()}
    _says(ret, names, {SALES: {"small-exchanged.csv": [2, 3]}})
    _, approval = finish(harness, september.firm, september.return_id)
    assert approval["acknowledged_flags"] == [SALES]
    september.withdraw(["small-exchanged.csv"])
    export_again(harness, september.firm, september.return_id)
    ok(reopen(harness, september.firm.manager, september.return_id), 200, "reopen")
    september.upload(["small.csv"])
    again = september.draft([])
    assert (_amounts(again)[SALES], flagged_fields(again)) == ("222000.00", [])


def test_an_exchanged_register_that_came_after_the_draft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Dates that look wrong" 49. Sources: the user's decision of 2027-01-01
    (tests/scenarios/test_documents_after_the_draft.py rule 1c); rule 8. After the draft come two registers of August. The second was
    exchanged and has a sale of 3 September in it, as 09-03-2026. So neither has a line of September, but the second is listed: a new draft
    has the flag for it."""
    files = {
        SALES_REGISTER: _SALES,
        PURCHASE_REGISTER: _BOOKS,
        GSTR2B: in_document(GSTR2B),
        "august": _sold("20-08 24-08 05-08 09-08"),
        "august-exchanged": _sold("20-08 24-08 08-05 09-03"),
    }
    september = September(harness, files, [SALES_REGISTER, PURCHASE_REGISTER, GSTR2B])
    assert flagged_fields(september.draft([])) == []
    september.upload(["august", "august-exchanged"])
    harness.drain()
    listed = [entry["document_id"] for entry in september.now().get("later_documents") or []]
    assert listed == [september.ids["august-exchanged"]]
    names = {document_id: name for name, document_id in september.ids.items()}
    _says(september.draft([]), names, {SALES: {"august-exchanged": [5]}})
