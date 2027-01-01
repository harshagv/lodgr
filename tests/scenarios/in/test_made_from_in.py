"""A GSTR-3B says which registers it was made from, and what was left out (ISS-0126).

Decided by the user on 2027-01-01. They were shown "Each return lists the registers it was made from", and what was left out, with the cost: a
few more lines on every return, also when all is well. Asked "Accept all ten open points as I recommend them?", they answered: "Yes, accept
all". The rules below are Team 1's.

What it is for. A branch whose register did not come, or came for another month, makes the tax too low, and no file shows it. Only somebody
who knows the branches can see it, if the return says in a few lines what it rests on: two registers and not three, or one that ends on the
18th. The same goes for purchases whose credit is not in Table 4(A)(5).
Other sources: CLAUDE.md "Human-in-the-loop and safety" (a qualified accountant reviews and signs), "Sign-off gates", non-negotiable 5.
Golden: in-gstr3b-2026-09, README "What a return was made from" (51 to 54), and au-bas-2026q1.

Rules (Team 1, 2027-01-01)
==========================

1. **Where.** ``made_from`` stands beside ``notes`` and ``later_documents`` in every answer that is a whole return. Like these it is not in
   ``content``: so it is in no version, dry run, approval or export, and nobody has to acknowledge it. If it were, a register of another month
   that came in the meantime would cost a new approval, though every figure is the same.
2. **When.** Each draft sets it, also one that gives the version the return had, and it is what that draft read: a register withdrawn while
   the draft ran is there, as the figures rest on it. Nothing else changes it: no edit or clear, no step of the workflow, no upload, no
   withdrawal, no redraft that is refused. ``null``: the last draft was made before this was kept. A BAS has ``{}``, as it takes no figure from
   an upload.
3. **What.** A GSTR-3B always has these three: ``sales_register`` for Table 3.1, ``purchase_register`` and ``gstr2b`` for Table 4(A)(5). Each is
   ``{"files": [...], "left_out": [...], "not_listed": 0}``, with the files in upload order. Every entry has

   | key | |
   |---|---|
   | ``document_id`` | the client's list of documents has its name |
   | ``uploaded_at`` | as in ``later_documents`` |
   | ``first_date``, ``last_date`` | ``2026-09-02``; of a GSTR-2B the first and the last day of its month |

4. **``files``** has each upload with something dated in the period of the return, but for copies (5). A GSTR-2B has the four keys above. A register has
   them for its lines in the period, and for these lines also the following. Amounts are written as in the figures, ``"295000.00"``, with a minus
   sign where the credit notes are more.

   | key | |
   |---|---|
   | ``documents``, ``lines`` | how many. A document is what it is when registers are compared (item 2 of test_sales_registers_in.py, and the ITC match): all lines of a sales register without a number are one |
   | ``taxable_value`` of a sales register, ``credit`` of a purchase register | what they come to, a credit note taking away. ``credit`` is IGST, CGST, SGST and cess together |
   | ``counted_on_another`` | null, or ``{"documents", "taxable_value"}`` (or ``"credit"``): what of it is on a register uploaded earlier too, and was counted there, as each document counts once |
   | ``outside_period`` | null, or ``{"lines", "taxable_value"}`` (or ``"credit"``): what the file has of other months, which is not in this return |

   So a register all of whose documents are on others is here, with all of them in ``counted_on_another``.
5. **``left_out``** has the uploads from which nothing could be counted. Beside the four keys, here for the whole file, each has ``reason`` and ``same_as``:
   - ``outside_period``: nothing in it is dated in the period. A register of the wrong month is seen by its two dates; one without any line has
     null for both;
   - ``other_gstin``: a GSTR-2B for the period that is not of the client's GSTIN;
   - ``same_file``: byte for byte the same as one in ``files``, whose id is in ``same_as`` (null for the other two reasons), and not counted
     again. Two copies that count as two registers (item 8 of test_sales_registers_in.py) are both in ``files``.
   **Only the ten uploaded last** are there, and ``not_listed`` is the number of the others: every month brings files that have nothing for the
   others, and after two years nobody would look through them.
6. **Two sums that whoever signs can check.** ``taxable_value`` of all sales registers, less what was counted on another, is the taxable value
   of the four rows of Table 3.1 together. ``credit`` of all purchase registers, less what was counted on another and what is held, is Table
   4(A)(5). For that there are two more keys, each ``{"documents", "credit"}``, or null while 4(A)(5) has no figure:
   - ``purchase_register.held``: documents of the registers whose credit, or a part of it, is not in the figure, whatever the match has against them;
   - ``gstr2b.not_booked``: invoices and debit notes of GSTR-2B with ``itcavl`` "Y" and tax on them that the match lists as
     ``missing_in_register``, but for those that the note ``booked_in_another_month`` names.
7. **A table without a figure** has its files in the list all the same, as they may be the reason: no register of the month but one of another; two that do
   not fit together; more than 200 (its case: item 13 of test_sales_registers_in.py). Nothing is ``counted_on_another`` then.
8. **Nothing private:** no name of a file, as it can be a person's, and no name, GSTIN or document number of a customer or supplier.
9. **Nothing is said twice.** Not here is a file that Lodgr cannot read (``missing``, and the flag ``document_not_read``), one that came after
   the draft (``later_documents``), and why registers do not fit together (``missing``, and the flag ``documents_do_not_fit``).
10. **How long.** One entry for each upload with something of the period, however many lines it has, and ten more of each kind at most.
11. **Nothing else changes:** no figure, outcome, ``missing``, flag, note, finding or version. ``app.computations.REVISIONS`` stays as it is.
12. A GSTR-1 is made from the sales registers of Table 3.1, so it has ``sales_register`` as the GSTR-3B of that month has, and no other key.

NOT COVERED: a period for which no rule is in effect. What the firm did with the list: an approval does not show that anybody looked at it.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

from app.orchestrator import Orchestrator
from tests.acceptance_support import Harness, golden, upgraded_from_before_made_from
from tests.m2_support import document_bytes
from tests.m3_support import (
    AU_DATASET,
    GSTR2B,
    IN_DATASET,
    PURCHASE_REGISTER,
    UTC_TS,
    September,
    approve,
    australia_draft,
    but_later,
    but_made_from,
    canonical_bytes,
    draft_payload,
    during,
    edit,
    export,
    exported_file,
    figures,
    get_return,
    in_document,
    nil_gstr2b,
    ok,
    reopen,
    request_draft,
    request_review,
    return_id_of,
    sha256_hex,
    submit_as,
    withdrawn_ids,
)
from tests.m3_support import dry_run as make_dry_run

SEPTEMBER = ("2026-09-01", "2026-09-30")


def _sales(name: str) -> bytes:
    return document_bytes(IN_DATASET, f"sales_register_2026-09_{name}.csv")


def _changed(gstr2b: bytes, **data: str) -> bytes:
    body = json.loads(gstr2b)
    body["data"] |= data
    return json.dumps(body).encode()


def _and_one_without_credit(gstr2b: bytes) -> bytes:
    """The golden GSTR-2B, and in it VL/889 a second time as VL/890, for which it gives no credit."""
    body = json.loads(gstr2b)
    (supplier,) = (s for s in body["data"]["docdata"]["b2b"] if s["inv"][0]["inum"] == "VL/889")
    supplier["inv"].append({**supplier["inv"][0], "inum": "VL/890", "itcavl": "N"})
    return json.dumps(body).encode()


HOSUR, PEENYA = _sales("hosur-road"), _sales("peenya")
# Peenya's month before: 2 to 30 August, and nothing of September.
AUGUST = b"".join(
    x.replace(b"-09-2026", b"-08-2026") for x in PEENYA.splitlines(True) if b"-10-2026" not in x
)
BOOKS = in_document(PURCHASE_REGISTER)
_HEADER, *_BOUGHT = BOOKS.splitlines(keepends=True)
# In GSTR-2B of September and in no golden register: booked in August.
_LATE = b"29ZZZPV5005E1Z2,ZZZ Vrishabhavathi Logistics,Invoice,VL/889,28-08-2026,29,8000.00,0.00,720.00,720.00,0.00,9440.00\n"
_SOLD = HOSUR.splitlines(keepends=True)[0]
_NOTE = b"29ZZZCT7007G1ZL,ZZZ Tungabhadra Builders,Credit Note,HSR/0101,28-09-2026,29,Taxable,5000.00,0.00,450.00,450.00,0.00,5900.00\n"


def _cash(number: int, day: str) -> bytes:
    """A register with one line of cash sales, 1,000.00 for each unit of its number."""
    amounts = f"{number}000.00,0.00,{90 * number}.00,{90 * number}.00,0.00,{1180 * number}.00"
    return _SOLD + f",Walk-in customers (cash sales),Invoice,{number},{day},29,Taxable,{amounts}\n".encode()


FILES = {
    "hosur.csv": HOSUR,
    "hosur (1).csv": HOSUR,
    "hosur-saved-again.csv": HOSUR.replace(b"\n", b"\r\n"),
    "hosur-with-a-note.csv": HOSUR + _NOTE,
    "hosur-zeros.csv": HOSUR.replace(b"100000.00", b"1OOOOO.OO"),
    "peenya.csv": PEENYA,
    "peenya-august.csv": AUGUST,
    "peenya-august (1).csv": AUGUST,
    "both.csv": _sales("both-branches"),
    "till.csv": _cash(20, "30-09-2026"),
    "till (1).csv": _cash(20, "30-09-2026"),
    "empty.csv": _SOLD,
    "books.csv": BOOKS,
    "books (1).csv": BOOKS,
    "books-1.csv": b"".join([_HEADER, *_BOUGHT[:3], _LATE]),
    "books-2.csv": b"".join([_HEADER, *_BOUGHT[3:]]),
    "books-without-the-note.csv": b"".join(x for x in [_HEADER, *_BOUGHT] if b"SS/CN/0032" not in x),
    "2b.json": in_document(GSTR2B),
    "2b-and-vl-890.json": _and_one_without_credit(in_document(GSTR2B)),
    "2b-august.json": _changed(nil_gstr2b(), rtnprd="082026"),
    "2b-delhi.json": _changed(nil_gstr2b(), gstin="07ZZZFN4321K1ZN"),
}


# -- what the list should say, a file by its name -------------------------------------------------


def _register(
    worth: str,
    file: str,
    documents: int,
    lines: int,
    first: str,
    last: str,
    value: str,
    on_another: tuple[int, str] | None = None,
    outside: tuple[int, str] | None = None,
) -> dict[str, Any]:
    return {
        "file": file,
        "documents": documents,
        "lines": lines,
        "first_date": first,
        "last_date": last,
        worth: value,
        "counted_on_another": on_another and {"documents": on_another[0], worth: on_another[1]},
        "outside_period": outside and {"lines": outside[0], worth: outside[1]},
    }


_sold, _bought = partial(_register, "taxable_value"), partial(_register, "credit")


def _statement(
    file: str, first: str | None = "2026-09-01", last: str | None = "2026-09-30"
) -> dict[str, Any]:
    return {"file": file, "first_date": first, "last_date": last}


def _left_out(
    file: str, reason: str, first: str | None, last: str | None, same_as: str | None = None
) -> dict[str, Any]:
    return {**_statement(file, first, last), "reason": reason, "same_as": same_as}


def _kind(*files: dict[str, Any], left_out: tuple[Any, ...] = (), **more: Any) -> dict[str, Any]:
    return {"files": list(files), "left_out": list(left_out), "not_listed": 0, **more}


def _documents(number: int, credit: str) -> dict[str, Any]:
    return {"documents": number, "credit": credit}


HOSUR_ROAD = _sold("hosur.csv", 4, 5, "2026-09-02", "2026-09-30", "295000.00", outside=(1, "10000.00"))
PEENYAS = _sold("peenya.csv", 6, 6, "2026-09-02", "2026-09-30", "104095.60", outside=(1, "7000.00"))
THE_BOOKS = _bought("books.csv", 7, 7, "2026-09-05", "2026-09-28", "82822.21")
TABLE = {"3.1(a)": "312345.60", "3.1(b)": "75000.00", "3.1(c)": "9500.00", "3.1(e)": "2250.00"}
HELD, NOT_BOOKED = _documents(3, "20222.21"), _documents(1, "1440.00")


def _made_from(september: September, ret: dict[str, Any]) -> dict[str, Any]:
    """``made_from`` with each file by its name and without the times. On the way: it has nothing private (rule 8)."""
    assert isinstance(ret.get("made_from"), dict), "the return does not say what it was made from (rule 1)"
    found = copy.deepcopy(ret["made_from"])
    said = json.dumps(found)
    assert not re.search(r"(?i)zzz|\.csv|\.json|hsr/|pny/|ss/|kp/|vl/|cash", said), said
    names = {document_id: name for name, document_id in september.ids.items()}
    uploaded = {}
    for kind in found.values():
        for entry in [*kind["files"], *kind["left_out"]]:
            entry["file"] = names[entry.pop("document_id")]
            uploaded[entry["file"]] = entry.pop("uploaded_at")
            if entry.get("same_as") is not None:
                entry["same_as"] = names[entry["same_as"]]
    assert all(UTC_TS.match(when) for when in uploaded.values()), uploaded
    times = [datetime.fromisoformat(uploaded[name]) for name in september.ids if name in uploaded]
    assert times == sorted(times), "the files were uploaded in this order"
    return found


def _taxable(ret: dict[str, Any]) -> dict[str, str | None]:
    return {field[:6]: f["amount"] for field, f in figures(ret).items() if field.endswith(".taxable_value")}


def test_a_return_lists_the_registers_it_was_made_from(harness: Harness) -> None:
    """Golden: README 51. Sources: the user's decision of 2027-01-01; rules 3 to 6 and 8. Uploaded are Hosur Road's register, Peenya's of August by
    mistake and then the one of September, Hosur Road's once more, byte for byte; the golden purchases twice; GSTR-2B of September,
    of August, and of the client's registration in Delhi. Table 3.1 is what it is without the list: 3,12,345.60, 75,000.00, 9,500.00 and
    2,250.00, together 3,99,095.60 = 2,95,000.00 + 1,04,095.60. Of the credit of 82,822.21 three documents with 20,222.21 are held, which leaves
    the 62,600.00 of Table 4(A)(5); one invoice of GSTR-2B, 1,440.00, is not booked."""
    sales = ["hosur.csv", "peenya-august.csv", "peenya.csv", "hosur (1).csv"]
    others = ["books.csv", "books (1).csv", "2b.json", "2b-august.json", "2b-delhi.json"]
    september = September(harness, FILES, [*sales, *others])
    all_uploaded = datetime.now(UTC)
    ret = september.draft([])
    assert _taxable(ret) == TABLE
    assert _made_from(september, ret) == {
        "sales_register": _kind(
            HOSUR_ROAD,
            PEENYAS,
            left_out=(
                _left_out("peenya-august.csv", "outside_period", "2026-08-02", "2026-08-30"),
                _left_out("hosur (1).csv", "same_file", "2026-08-31", "2026-09-30", "hosur.csv"),
            ),
        ),
        "purchase_register": _kind(
            THE_BOOKS,
            left_out=(_left_out("books (1).csv", "same_file", "2026-09-05", "2026-09-28", "books.csv"),),
            held=HELD,
        ),
        "gstr2b": _kind(
            _statement("2b.json"),
            left_out=(
                _left_out("2b-august.json", "outside_period", "2026-08-01", "2026-08-31"),
                _left_out("2b-delhi.json", "other_gstin", "2026-09-01", "2026-09-30"),
            ),
            not_booked=NOT_BOOKED,
        ),
    }
    entries = [x for kind in ret["made_from"].values() for x in [*kind["files"], *kind["left_out"]]]
    assert all(datetime.fromisoformat(x["uploaded_at"]) <= all_uploaded for x in entries), (
        "not the draft's time"
    )
    assert get_return(harness, september.firm.viewer, ret["return_id"]) == ret


def test_documents_on_two_registers_are_counted_on_the_first(harness: Harness) -> None:
    """Golden: README 52. Sources: rules 4 and 6. Hosur Road's register, then the month of both shops, Peenya's, and Hosur Road's saved by another
    program. Each says how much of it was counted on an earlier one: 10,93,191.20 in the four less 6,94,095.60 is Table 3.1, 3,99,095.60. So with
    the purchases, in two parts and as a whole: 1,65,644.42 less 82,822.21. The credit note in the second part takes 1,800.00 away. The first
    part has VL/889 in August, so that invoice is booked, and the note on the return says in which month. VL/890 is in no register, and
    GSTR-2B gives no credit for it, so none is missed."""
    sales = ["hosur.csv", "both.csv", "peenya.csv", "hosur-saved-again.csv"]
    others = ["books-1.csv", "books.csv", "books-2.csv", "2b-and-vl-890.json"]
    september = September(harness, FILES, [*sales, *others])
    ret = september.draft([])
    assert _taxable(ret) == TABLE
    assert "booked_in_another_month" in {note["code"] for note in ret["notes"]}
    whole_month = ("2026-09-02", "2026-09-30")
    hosur_road, peenyas = (4, "295000.00"), (6, "104095.60")
    assert _made_from(september, ret) == {
        "sales_register": _kind(
            HOSUR_ROAD,
            _sold("both.csv", 10, 11, *whole_month, "399095.60", hosur_road, (2, "17000.00")),
            _sold("peenya.csv", 6, 6, *whole_month, "104095.60", peenyas, (1, "7000.00")),
            _sold("hosur-saved-again.csv", 4, 5, *whole_month, "295000.00", hosur_road, (1, "10000.00")),
        ),
        "purchase_register": _kind(
            _bought("books-1.csv", 3, 3, "2026-09-05", "2026-09-12", "65222.21", None, (1, "1440.00")),
            {**THE_BOOKS, "counted_on_another": _documents(3, "65222.21")},
            _bought("books-2.csv", 4, 4, "2026-09-18", "2026-09-28", "17600.00", (4, "17600.00")),
            held=HELD,
        ),
        "gstr2b": _kind(_statement("2b-and-vl-890.json"), not_booked=_documents(0, "0.00")),
    }


def test_a_table_without_a_figure_has_its_files_in_the_list(harness: Harness) -> None:
    """Golden: README 53. Sources: rules 4, 5, 7 and 9; CLAUDE.md non-negotiable 5. First there are only Peenya's register of August, twice, and one
    without a line: that is why Table 3.1 is empty. Then the same file of one cash line for two shops, which are two registers, and the
    purchases without a GSTR-2B. Then Hosur Road's register with a credit note of 5,000.00, which has the number of its invoice and is a fifth
    document, 2,95,000.00 - 5,000.00 = 2,90,000.00, beside a register that cannot be read: the first is in the list, and of the other nothing is
    said, as ``missing`` names it. The purchases lack a supplier's credit note that GSTR-2B has, so there is no figure, and nothing is said
    of what is held or not booked."""
    september = September(harness, FILES, ["peenya-august.csv", "empty.csv", "peenya-august (1).csv"])
    of_no_use = (
        _left_out("peenya-august.csv", "outside_period", "2026-08-02", "2026-08-30"),
        _left_out("empty.csv", "outside_period", None, None),
        _left_out("peenya-august (1).csv", "outside_period", "2026-08-02", "2026-08-30"),
    )
    ret = september.draft(["document.sales_register", "document.purchase_register", "document.gstr2b"])
    assert _made_from(september, ret) == {
        "sales_register": _kind(left_out=of_no_use),
        "purchase_register": _kind(held=None),
        "gstr2b": _kind(not_booked=None),
    }

    september.upload(["till.csv", "till (1).csv", "books.csv"])
    ret = september.draft(["till.csv", "till (1).csv", "document.gstr2b"])
    tills = [
        _sold(file, 1, 1, "2026-09-30", "2026-09-30", "20000.00") for file in ("till.csv", "till (1).csv")
    ]
    assert _made_from(september, ret) == {
        "sales_register": _kind(*tills, left_out=of_no_use),
        "purchase_register": _kind(THE_BOOKS, held=None),
        "gstr2b": _kind(not_booked=None),
    }

    september.withdraw(["till.csv", "till (1).csv", "books.csv"])
    september.upload(["hosur-with-a-note.csv", "hosur-zeros.csv", "books-without-the-note.csv", "2b.json"])
    ret = september.draft(["hosur-zeros.csv", "match.gstr2b_credit_note:29ZZZCS1001A1ZG/SS/CN/0032"])
    with_a_note = {**HOSUR_ROAD, "file": "hosur-with-a-note.csv", "documents": 5, "lines": 6}
    books = _bought("books-without-the-note.csv", 6, 6, "2026-09-05", "2026-09-28", "84622.21")
    assert _made_from(september, ret) == {
        "sales_register": _kind({**with_a_note, "taxable_value": "290000.00"}, left_out=of_no_use),
        "purchase_register": _kind(books, held=None),
        "gstr2b": _kind(_statement("2b.json"), not_booked=None),
    }


def test_the_list_has_all_files_of_the_period_and_the_last_ten_others(harness: Harness) -> None:
    """Golden: README 54. Sources: rules 5 and 10. 61 shops with a register each for September, from a client that has uploaded registers and
    GSTR-2B files for a year: twelve registers and eleven GSTR-2B of other months. All 61 are in the list, as the firm has to see which
    they are, and of the others the ten that were uploaded last, with the number of those that are not."""
    shops = {f"shop-{n}.csv": _cash(n, f"{n % 30 + 1:02d}-09-2026") for n in range(1, 62)}
    months = [f"{year}-{month:02d}" for year in (2024, 2025) for month in range(1, 13)][6:18]
    registers = {f"{m}.csv": _cash(1, f"15-{m[5:]}-{m[:4]}") for m in months}
    statements = {f"{m}.json": _changed(nil_gstr2b(), rtnprd=f"{m[5:]}{m[:4]}") for m in months[1:]}
    september = September(harness, registers | statements | shops, [*registers, *statements, *shops])
    firm = september.firm
    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER)
    found = _made_from(september, get_return(harness, firm.preparer, return_id_of(task)))
    assert [entry["file"] for entry in found["sales_register"]["files"]] == list(shops)
    for kind, files, not_listed in (("sales_register", registers, 2), ("gstr2b", statements, 1)):
        others = found[kind]["left_out"]
        assert ([entry["file"] for entry in others], found[kind]["not_listed"]) == (
            list(files)[-10:],
            not_listed,
        )
        assert {entry["reason"] for entry in others} == {"outside_period"}


def test_only_a_draft_changes_the_list_and_nothing_that_is_signed_has_it(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README 51. Sources: rules 1, 2 and 11; CLAUDE.md "Sign-off gates" (an approval names the exact version) and
    "Redrafting over hand edits". The return goes the whole way: a figure is entered and a redraft refused for it, it is cleared, another
    register comes and one that was counted once is withdrawn, then review, approval, export and reopening. Every answer has the list of the
    draft. The version is the hash of ``content`` alone, and neither the dry run nor the exported file has the list. Drafted again the
    return is the very same version, with another list. Once more, and Peenya's register is withdrawn while the draft runs: the figures rest
    on it, so the list has it."""
    names = ["hosur.csv", "peenya.csv", "hosur-saved-again.csv", "books.csv", "2b.json"]
    september = September(harness, FILES, names)
    firm, ret = september.firm, september.draft([])
    made_from = ret.get("made_from")
    assert len(_made_from(september, ret)["sales_register"]["files"]) == 3
    assert ret["version"] == sha256_hex(canonical_bytes(ret["content"])) and "made_from" not in ret["content"]

    shown = [september.enter(["3.1(a).cess"])]
    refused = request_draft(harness, firm.preparer, firm, "GSTR-3B", *SEPTEMBER)
    assert refused["outcome"] == "refused"
    shown.append(september.clear(["3.1(a).cess"]))
    september.upload(["peenya-august.csv"])
    september.withdraw(["hosur-saved-again.csv"])
    assert but_later(september.now()) == but_later(shown[-1])

    return_id, version = ret["return_id"], ret["version"]
    run = make_dry_run(harness, firm.preparer, return_id, version)
    shown.append(request_review(harness, firm.preparer, return_id, version, run["dry_run_id"]))
    ok(approve(harness, firm.manager, return_id, version, []), 201, "approve with nothing to acknowledge")
    record = ok(export(harness, firm.manager, return_id, version, run["dry_run_id"]), 201, "export")
    file = exported_file(harness, firm, return_id, record["export_id"])
    assert "made_from" not in json.dumps(run) and b"made_from" not in file
    shown.append(get_return(harness, firm.partner, return_id))
    shown.append(ok(reopen(harness, firm.preparer, return_id), 200, "reopen"))
    assert [r["state"] for r in shown] == ["draft", "draft", "in_review", "exported", "draft"]
    assert [r.get("made_from") for r in shown] == [made_from] * len(shown)

    again = september.draft([])
    assert again["version"] == version
    sales = _made_from(september, again)["sales_register"]
    assert ([x["file"] for x in sales["files"]], [x["file"] for x in sales["left_out"]]) == (
        ["hosur.csv", "peenya.csv"],
        ["peenya-august.csv"],
    )

    submit_as(harness, firm.preparer, "return.draft_requested", draft_payload(firm, "GSTR-3B", *SEPTEMBER))
    agents = during("returns_prep", lambda: september.withdraw(["peenya.csv"]))
    Orchestrator(harness.factory, harness.settings, agents=agents).run_once()
    ret = september.now()
    assert (withdrawn_ids(ret), ret["made_from"]) == ([september.ids["peenya.csv"]], again["made_from"])


def test_a_return_drafted_before_the_list_was_kept_says_so(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09. Sources: rule 2; CLAUDE.md non-negotiable 5. An older installation kept no record of what a return was made from.
    After the upgrade the key is null, also after an edit, and all else is as it was. Drafted again, the return has its list."""
    september = September(harness, FILES, ["hosur.csv", "books.csv", "2b.json"])
    before = september.draft([])
    files = _made_from(september, before)
    upgraded_from_before_made_from(harness)
    after = september.now()
    assert after["made_from"] is None
    assert but_later(but_made_from(after)) == but_later(but_made_from(before))
    entry = [{"field": "3.1(a).cess", "amount": "1.00", "note": "As per books"}]
    answer = edit(harness, september.firm.preparer, after["return_id"], after["version"], entry)
    assert ok(answer, 200, "edit")["made_from"] is None
    september.clear(["3.1(a).cess"])
    assert _made_from(september, september.draft([])) == files


def test_a_bas_is_made_from_no_files(
    harness_factory: Callable[..., Harness], start_simulator: Callable[..., str]
) -> None:
    """Golden: au-bas-2026q1. Source: rule 2. The key is there for every form. A BAS takes its figures from Xero: an empty object, not null."""
    h = harness_factory(LODGR_SIM_URL=start_simulator(golden(AU_DATASET) / "sim"))
    firm, return_id = australia_draft(h)
    ret = get_return(h, firm.preparer, return_id)
    assert ret.get("made_from", "no such key") == {}
