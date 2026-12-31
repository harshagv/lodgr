"""Several sales registers for one month in the GSTR-3B draft (ISS-0105).

Decided by the user on 2026-12-31. Asked "Should several sales registers for one month be added up?", the user
answered: "Yes, add them up". They had been told: separate registers are added together, copies count once, and
registers that contradict each other still leave the table empty. The rest is Team 1's ruling, below; item 4b came
later the same day.
Golden: in-gstr3b-2026-09, README "Several sales registers for one month" (every figure worked out there).

Sources:
- CGST Rules rule 46(b), a tax invoice has "a consecutive serial number not exceeding sixteen characters, in one or
  multiple series, ... unique for a financial year"; rule 49(b), the same for a bill of supply; rule 53(1A)(c), the
  same for a credit or debit note (read 2026-12-31):
  https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter6/rule46_v1.00.html,
  .../chapter6/rule49_v1.00.html, .../chapter6/rule53_v1.00.html
- GSTN advisory of 4 April 2025 (numbers in upper and lower case): https://www.gst.gov.in/newsandupdates/read/592
- CLAUDE.md non-negotiables 4 and 5: every figure traces to a source line; unknown means unknown.

The rules (Team 1, 2026-12-31)
==============================

**What they guard against.** First a tax that is too low, because two different sales are taken for one. Then a tax
that is too high, because one sale is counted twice. Where the files do not show which it is, Table 3.1 has no
figure and the files are named.

1. **What is compared.** The client's sales registers that are not withdrawn and have a line dated in the period, and of
   those only the lines dated in the period. A register that cannot be read leaves the table unknown, as always. With one
   register nothing here applies: its lines are summed as they are, whatever is in the columns that only this comparison
   reads, and reading those never makes a file unreadable.
2. **A document** is Document Type and Document Number, trimmed and without regard to upper and lower case (ISS-0069). The
   customer is not part of it: the numbers are the client's own, and rule 46(b) allows each once in a financial year. (A
   return period never spans two of them, so the year needs no comparison.) An invoice and a note with one number are two
   documents. A blank number counts as a number here: "none".
3. **Two registers say the same of a document** when its lines on both agree in Document Date, Customer GSTIN (trimmed,
   case ignored), Place of Supply (``07`` is ``7``), Supply Type, Taxable Value, IGST, CGST, SGST and Cess, each line as
   often. The customer's name, the Total, line order, line endings, quotes and ``100000`` for ``100000.00`` do not matter.
4. **The documents in common prove one register** when they are said the same and either is true of them:
   a. one has a number and names a registered customer (a Customer GSTIN of 15 letters and digits). By rule 46(b) that is one
      sale wherever it stands;
   b. their lines, added up by Document Date, come to six or more different totals of Taxable Value. That is for shops that
      sell to consumers, and it needs neither GSTIN nor number.
   Anything less proves nothing. Two shops may both call their cash sales ``CASH/09``, and a month's total is not an invoice, so
   rule 46(b) says nothing of it. Two shops that both number their bills from 1 may have the same few bills by chance, or by
   nature: two buildings with the same rents, all on the 1st, are alike in every line. That is why the totals of days count
   and not the bills: such a list is one day, however long it is. And six, because a month has no more than five of any
   weekday, so what comes only once a week never proves anything.
5. **Every two registers must fit, in one of three ways.** The order in which they were uploaded never matters.

   | the two registers | then |
   |---|---|
   | **Separate:** no document in common, and none of the signs of item 6 | both count |
   | **The same:** all documents of both in common, each said the same, and they prove one register (item 4) | each document counts once |
   | **A part and the whole:** as "the same", but one lacks documents of the other, and each of those is on a third register that has no document in common with the one that lacks it (two branches and the month of both) | each document counts once |

   If any two do not fit, every figure of Table 3.1 is ``unknown``, and ``missing`` has ``document:<id>`` of each register
   that does not fit with another, in upload order, and of no other. Table 4(A)(5) does not depend on it.
   Two registers that **each** lack documents of the other never fit, also when all of these are on third registers: the
   month by branch and once more by half-month, in four files, where none of the four is the whole. The user was told that this
   is rare and that withdrawing either pair solves it, and answered on 2026-12-31: "Yes, keep the table empty in that case
   (with a flag?)".
6. **Signs that one sale stands under two numbers** on two registers without a common document. Each of them alone is enough:
   a. two numbers of one Document Type are the same without spaces and without the zeros a group of digits begins with
      (``0041`` and ``41``; a spreadsheet takes them off);
   b. two lines with a customer GSTIN agree in type and in all that item 3 compares;
   c. half or more of the lines of the register with fewer lines are on the other one, but for the number;
   d. the lines without a customer GSTIN come to the same totals on both, not all zero (the bills of a shop, and one line
      for its month).
7. **Why a shorter export beside the full one is unknown.** One register has all of the other and more. The shorter one may
   be an earlier export; or an invoice was cancelled and the longer one is out of date. The files look the same in both
   cases, and the upload order proves nothing, as files are often uploaded together. (For purchase registers the later upload
   counts: tests/scenarios/in/test_itc_match_in.py.) So no register is ever "the later one" here, and uploading an old one
   once more changes nothing.
8. **The same file twice,** byte for byte, is one register, as ever, and is not mentioned; ``missing`` names its first upload.
   Unless the whole file, of whatever dates, does not prove one register (item 4): two shops can have the same file of one
   cash line. Then each upload is a register, and they do not fit.
9. **Lines of one register are never merged,** not even equal ones: that register does book the document twice. This is also
   the way for a firm that really has given one number to two sales: one register with both.
10. **Credit and debit notes** are documents like invoices, and do in several registers what they do in one (ISS-0038 rules
    what that is).
11. **Figures and lineage.** As with one register, from the lines counted. Of a document on several registers the lines of the
    first uploaded one are counted and cited. A register gave the figures of Table 3.1 when a line of it was counted; one
    of which none was does not flag the return when it is withdrawn (tests/scenarios/test_document_withdrawal.py). When the
    table is unknown, the registers in ``missing`` are the reason, and no others.
12. **What a firm is told.** In the result of the draft's task, as the ITC match does for purchases:
    ``data.register_findings``, each ``{finding, lineage, suggested_fix, ...}``; the list is empty or absent when there is
    nothing to say, and has only the findings that are the reason when the table is unknown.

    | finding | table | when; lineage |
    |---|---|---|
    | ``repeated_documents`` | given | one finding: the lines that were not counted because their document was |
    | ``number_written_differently`` | given | one finding: documents that are one only as case is ignored; all their lines. ``documents``: for each ``{document_type, register}``, ``register`` being the ways it is written, the first uploaded register's first |
    | ``document_differs`` | unknown | one for each document that two registers do not say the same of; its lines on all registers. ``document_type``, ``document_number`` (as first uploaded) |
    | ``not_on_every_register`` | unknown | one finding: the lines of documents that one register lacks, of two whose documents in common prove one register |
    | ``perhaps_one_sale`` | unknown | one finding: of two registers whose documents in common do not prove one register, the lines of those said the same; and the lines that show a sign of item 6 |

    ``document_type`` is ``invoice``, ``credit_note`` or ``debit_note``. Each ``suggested_fix`` for an unknown table says that
    the wrong register can be withdrawn. The task's ``summary`` says it too, for whoever reads only that: from how many
    sales registers the table was put together and how many documents are on more than one and were counted once; or how many
    sales registers do not fit, and that one can be withdrawn. No customer's name or GSTIN stands in a finding or the
    summary. The two findings of a table that is given are ``notes`` of the return too, beside those of the ITC match
    (tests/m3_support.py item 6; ISS-0106): ``code`` the finding, ``fields`` the twenty of Table 3.1, ``lineage`` the finding's. The
    others are not, as ``missing`` says why a figure is unknown.

    **What is said of withdrawing.** "The wrong one can be withdrawn", followed to the letter, takes a shop's sales out of the return, and
    nothing says so. So every text that speaks of withdrawing a register, the ``summary`` and the notes too, has each of these
    in a sentence of its own:
    a. a register with a mistake is corrected and uploaded again **first**, and only then is the old one withdrawn;
    b. a register is withdrawn without a new one **only if every** sale on it that counts is also on a register that **stays**;
    c. a withdrawal takes out the file's lines of **every month**, not only those of this return.
    Where a text says to put sales into one register, it says that each of them is there **once**: item 9 counts all its lines.

NOT COVERED, because no file shows it:
- cash sales only, under two names and with two totals (the first half of the month in one file, the whole month in the
  other): counted twice;
- a document whose date moved over the end of the month, on an older and a newer register: counted in both months, as with
  one register for each;
- two shops whose bills to consumers have the same numbers and are alike in every line on six days or more: counted once;
- a register that Intake does not recognise, for example with its columns in another order: not used, and nothing on the
  return says so.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import permutations
from typing import Any

import pytest

from tests.acceptance_support import Harness, golden
from tests.m3_support import (
    GSTR2B,
    IN_DATASET,
    PEOPLE_IN,
    PURCHASE_REGISTER,
    SALES_REGISTER,
    Firm,
    September,
    bring_to,
    expected,
    figures,
    get_return,
    golden_figure,
    in_document,
    lineage_name,
    project_figure,
    put_documents,
    request_draft,
    return_id_of,
    says_how_to_withdraw,
    seed_firm,
    sorted_refs,
    take_step,
    task_as,
    withdraw_ok,
)

GOLDEN = {f["field"]: golden_figure(f) for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
TABLES = expected(IN_DATASET, "table_3_1_several_registers.json")
COLUMNS = TABLES["columns"]
ROW_OF = {
    "Taxable": "3.1(a)",
    "Zero Rated": "3.1(b)",
    "Nil Rated": "3.1(c)",
    "Exempted": "3.1(c)",
    "Non-GST": "3.1(e)",
}
NO_ITC = ["document.purchase_register", "document.gstr2b"]  # the drafts here have sales registers only
Lines = list[str]


def _read(name: str) -> Lines:
    path = golden(IN_DATASET) / "documents" / f"sales_register_2026-09_{name}.csv"
    header, *lines = path.read_text(encoding="utf-8").splitlines()
    assert header == HEADER
    return lines


HEADER, *GOLDEN_LINES = in_document(SALES_REGISTER).decode().splitlines()
HOSUR, PEENYA, BOTH = _read("hosur-road"), _read("peenya"), _read("both-branches")
CASH = ",Walk-in customers (cash sales),Invoice"


def _file(lines: Iterable[str], eol: str = "\n") -> bytes:
    return "".join(f"{line}{eol}" for line in [HEADER, *lines]).encode()


def _change(lines: Lines, *changes: tuple[str, str]) -> Lines:
    """The register with these texts replaced, each found on exactly one line."""
    for old, new in changes:
        assert sum(old in line for line in lines) == 1, old
        lines = [line.replace(old, new) for line in lines]
    return lines


def _numbers(lines: Lines, change: Any) -> Lines:
    cells = [line.split(",") for line in lines]
    return [",".join([*c[:3], change(c[3]), *c[4:]]) for c in cells]


def _saved_by_a_spreadsheet(lines: Lines) -> bytes:
    """Saved again: a byte order mark, every cell quoted, no trailing zeros, no leading zero of a State code, spaces around
    the numbers, the customers in other letters, the lines the other way round."""
    out = []
    for line in reversed(lines):
        gstin, name, kind, number, date, place, supply, *money = line.split(",")
        money = [f"{Decimal(v):f}".rstrip("0").rstrip(".") if Decimal(v) else "0" for v in money]
        cells = [
            f" {gstin.lower()}",
            name.upper(),
            kind,
            f" {number} ",
            date,
            place.lstrip("0"),
            supply,
            *money,
        ]
        out.append(",".join(f'"{cell}"' for cell in cells))
    return b"\xef\xbb\xbf" + _file(out, "\r\n")


@dataclass(frozen=True)
class Drafted:
    """September of one client of its own, drafted from ``files``, uploaded in this order."""

    files: dict[str, bytes]
    firm: Firm
    task: dict[str, Any]
    ret: dict[str, Any]

    def named(self) -> list[str]:
        """What Table 3.1 lacks, a register by its file name."""
        return [
            self.firm.files.get(m.removeprefix("document:"), m)
            for m in self.ret["missing"]
            if m not in NO_ITC
        ]

    def table(self) -> dict[str, Any]:
        return {field: f for field, f in figures(self.ret).items() if field.startswith("3.1")}

    def findings(self) -> list[dict[str, Any]]:
        """``register_findings`` with file names in the lineage. Each has a suggested fix, which is checked and left out."""
        found = self.task["result"]["data"].get("register_findings") or []
        private = [
            cell for raw in self.files.values() for cell in re.findall(rb"\b[0-9A-Z]{15}\b|ZZZ \w+", raw)
        ]
        said = json.dumps(found) + self.task["summary"]
        assert [p for p in private if p.decode() in said] == [], "a customer in a finding or the summary"
        for f in found:
            assert isinstance(f.get("suggested_fix"), str) and f["suggested_fix"].strip(), f
        out = [{k: v for k, v in f.items() if k != "suggested_fix"} for f in found]
        refs = [sorted_refs([lineage_name(r, self.firm.files) for r in f["lineage"]]) for f in found]
        return sorted(({**f, "lineage": r} for f, r in zip(out, refs, strict=True)), key=json.dumps)

    def sentence(self, *words: str) -> str:
        """The part of the task's summary with all these words, or nothing."""
        parts = re.split(r"(?<=[.;:])\s+", self.task["summary"])
        return " ".join(p for p in parts if all(w in p.lower() for w in words))


class Clients:
    """Clients of the golden firm, one for each set of files, in one app."""

    def __init__(self, h: Harness) -> None:
        self.h, self.firm, self.count = h, seed_firm(h, IN_DATASET, PEOPLE_IN), 0

    def draft(self, files: dict[str, bytes]) -> Drafted:
        self.count += 1
        client_id = f"in-ret-branches-{self.count}"
        self.h.seed_client(self.firm.tenant_id, client_id, "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        firm = replace(self.firm, client_id=client_id, files={})
        put_documents(self.h, firm, files)
        return self._drafted(files, firm)

    def _drafted(self, files: dict[str, bytes], firm: Firm) -> Drafted:
        task = request_draft(self.h, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
        return Drafted(files, firm, task, get_return(self.h, firm.preparer, return_id_of(task)))

    def without(self, d: Drafted, names: Iterable[str]) -> Drafted:
        """The return of ``d``, drafted again after these of its files were withdrawn."""
        for document_id, name in d.firm.files.items():
            if name in names:
                withdraw_ok(
                    self.h, d.firm.manager, d.firm.client_id, document_id, "These sales are on others too"
                )
        return self._drafted({name: raw for name, raw in d.files.items() if name not in names}, d.firm)

    def also(self, d: Drafted, files: dict[str, bytes]) -> Drafted:
        """The return of ``d``, drafted again after these files were uploaded as well."""
        put_documents(self.h, d.firm, files)
        return self._drafted({**d.files, **files}, d.firm)

    def every_order(self, files: dict[str, bytes]) -> list[Drafted]:
        return [self.draft({name: files[name] for name in order}) for order in permutations(files)]


@pytest.fixture
def clients(harness: Harness) -> Clients:
    return Clients(harness)


def _at(name: str, *lines: int) -> list[dict[str, str]]:
    return [{"file": name, "locator": f"line:{n}"} for n in lines]


def _finding(name: str, *lineage: list[dict[str, str]], **extra: Any) -> dict[str, Any]:
    return {"finding": name, **extra, "lineage": sorted_refs([ref for refs in lineage for ref in refs])}


def _differs(number: str, *lineage: list[dict[str, str]]) -> dict[str, Any]:
    return _finding("document_differs", *lineage, document_type="invoice", document_number=number)


def _of_september(files: dict[str, bytes]) -> list[tuple[str, int, list[str]]]:
    return [
        (name, n, row)
        for name, raw in files.items()
        for n, row in enumerate(csv.reader(raw.decode("utf-8-sig").splitlines()), start=1)
        if n > 1 and row[4].endswith("-09-2026")
    ]


def _by_field(table: dict[str, list[str]]) -> dict[str, str]:
    return {f"{row}.{c}": a for row, amounts in table.items() for c, a in zip(COLUMNS, amounts, strict=True)}


def _amounts(ret: dict[str, Any]) -> dict[str, list[str]]:
    figs = figures(ret)
    return {row: [figs[f"{row}.{column}"]["amount"] for column in COLUMNS] for row in TABLES["peenya"]}


def _is_table(d: Drafted, table: dict[str, list[str]]) -> None:
    """Exactly this Table 3.1, each document's lines cited once, from the first upload that has it, and nothing missing."""
    assert d.named() == [], f"Table 3.1 is unknown: {d.task['summary']}"
    first: dict[tuple[str, str], str] = {}
    cited: dict[str, list[dict[str, str]]] = {row: [] for row in table}
    for name, n, row in _of_september(d.files):
        if first.setdefault((row[2], row[3].strip().upper()), name) == name:
            cited[ROW_OF[row[6]]] += _at(name, n)
    got = {field: project_figure(f, d.firm.files) for field, f in d.table().items()}
    want = {}
    for field, amount in _by_field(table).items():
        same = dict.fromkeys(("amount", "computed_amount", "exact_amount"), amount)
        want[field] = {**GOLDEN[field], **same, "lineage": sorted_refs(cited[field[:6]])}
    assert got == want


def _is_unknown(d: Drafted, names: Iterable[str]) -> None:
    """No figure in Table 3.1, these registers named, and the one who reads only the summary knows what to do."""
    assert {(f["status"], f["amount"], f["computed_amount"]) for f in d.table().values()} == {
        ("unknown", None, None)
    }, f"Table 3.1 has a figure: {[f['amount'] for f in d.table().values()]}"
    names = list(names)
    assert d.named() == [name for name in d.files if name in names]
    assert d.ret["outcome"] == "unknown"
    assert re.search(rf"\b{len(names)}\b", d.sentence("sales register")), d.task["summary"]
    assert "withdraw" in d.task["summary"].lower()
    fixes = [f["suggested_fix"].lower() for f in d.task["result"]["data"]["register_findings"]]
    assert fixes and all("withdraw" in fix for fix in fixes)


# -- separate registers, copies, and a part beside the whole --------------------------------------


def test_separate_sales_registers_add_up(clients: Clients) -> None:
    """Golden: README 1. Two branches with invoice series of their own: 3.1(a) taxable 2,20,000.00 + 92,345.60 = 3,12,345.60,
    IGST 20,000.00, CGST = SGST 7,200.00 + 8,311.10 = 15,511.10; 3.1(b) 75,000.00 from one branch; 3.1(c) 9,500.00 and
    3.1(e) 2,250.00 from the other. August's and October's lines stay out. In either order, each figure citing the lines of
    both; the summary says that there were two registers, and there is nothing to report. Source: the user's decision."""
    for d in clients.every_order({"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA)}):
        _is_table(d, TABLES["both-branches"])
        assert d.findings() == []
        assert re.search(r"\b2\b", d.sentence("sales registers")), d.task["summary"]


def test_golden_register_in_two_parts_gives_the_golden_draft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (expected/gstr3b_draft.json). Lines 2 to 5 of the golden register in one file and lines 6 to 11
    in another, with the golden purchase register and GSTR-2B: every figure of the draft is the golden one, 4(A)(5) too,
    and nothing is missing. Source: the user's decision."""
    parts = {"sales-1.csv": _file(GOLDEN_LINES[:4]), "sales-2.csv": _file(GOLDEN_LINES[4:])}
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    put_documents(harness, firm, parts | {n: in_document(n) for n in (PURCHASE_REGISTER, GSTR2B)})
    task = request_draft(harness, firm.preparer, firm, "GSTR-3B", "2026-09-01", "2026-09-30")
    ret = get_return(harness, firm.preparer, return_id_of(task))
    assert (ret["outcome"], ret["missing"]) == ("ok", [])
    place = {
        f"line:{n}": _at("sales-1.csv", n)[0] if n < 6 else _at("sales-2.csv", n - 4)[0] for n in range(2, 12)
    }
    for field, f in figures(ret).items():
        cited = [place[r["locator"]] if r["file"] == SALES_REGISTER else r for r in GOLDEN[field]["lineage"]]
        assert project_figure(f, firm.files) == GOLDEN[field] | {"lineage": sorted_refs(cited)}


@pytest.mark.parametrize(
    "again",
    [_file(HOSUR, "\r\n"), _saved_by_a_spreadsheet(HOSUR), _file(HOSUR)],
    ids=["line-endings", "saved-by-a-spreadsheet", "same-bytes"],
)
def test_sales_register_saved_again_counts_once(clients: Clients, again: bytes) -> None:
    """Golden: README 2. Hosur Road's register, a copy of it, and Peenya's, in each order: the sum of the two branches, not
    3.1(a) 5,32,345.60 with the first counted twice. The lines set aside are reported and the summary says that 4 documents
    were counted once; a copy that is the same byte for byte is not mentioned. Sources: the user's decision; CGST Rules rule
    46(b)."""
    for d in clients.every_order(
        {"hosur.csv": _file(HOSUR), "again.csv": again, "peenya.csv": _file(PEENYA)}
    ):
        _is_table(d, TABLES["both-branches"])
        second = max(("hosur.csv", "again.csv"), key=list(d.files).index)
        aside = [n for name, n, _ in _of_september(d.files) if name == second]
        if again == _file(HOSUR):
            assert d.findings() == []
        else:
            assert d.findings() == [_finding("repeated_documents", _at(second, *aside))]
            assert re.search(r"\b4\b", d.sentence("once")), d.task["summary"]


def test_branches_and_the_whole_month_count_once(clients: Clients) -> None:
    """Golden: README 3. The registers of both branches and the head office's of the whole month, in each order. The month has
    exactly what the two have together, so whichever is right the figures are the same. Sources: as above."""
    files = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA), "month.csv": _file(BOTH)}
    for d in clients.every_order(files):
        _is_table(d, TABLES["both-branches"])
        [repeated] = d.findings()
        assert (repeated["finding"], len(repeated["lineage"])) == ("repeated_documents", 11)


def test_numbers_in_small_letters_are_the_same_documents(clients: Clients) -> None:
    """Golden: README 2. A copy of Hosur Road's register with every number in small letters: counted once, as the user decided for
    purchases (ISS-0069), with the note that says so for each of the 4 documents. Source: GSTN advisory of 4 April 2025."""
    for d in clients.every_order({"hosur.csv": _file(HOSUR), "small.csv": _file(_numbers(HOSUR, str.lower))}):
        _is_table(d, TABLES["hosur-road"])
        change = 1 if next(iter(d.files)) == "hosur.csv" else -1
        [written, repeated] = d.findings()
        assert repeated == _finding("repeated_documents", _at(list(d.files)[1], *range(2, 7)))
        documents = [
            {"document_type": "invoice", "register": [n, n.lower()][::change]}
            for n in ("HSR/0101", "HSR/0102", "HSR/0103", "HSR/CASH/09")
        ]
        assert sorted(written.pop("documents"), key=json.dumps) == sorted(documents, key=json.dumps)
        both = [*_at("hosur.csv", *range(2, 7)), *_at("small.csv", *range(2, 7))]
        assert written == _finding("number_written_differently", both)


def test_only_lines_of_the_month_are_compared(clients: Clients) -> None:
    """Golden: README 2. Hosur Road's September again on a register of the quarter, where its August invoice has another amount
    and August and October have one more each: September is the same on both and counts once. A register with October's
    lines only is neither used nor named. Source: CLAUDE.md non-negotiable 4."""
    other = _change(
        HOSUR, ("10000.00,0.00,900.00,900.00,0.00,11800.00", "9000.00,0.00,810.00,810.00,0.00,10620.00")
    )
    more = [HOSUR[-1].replace("HSR/0099", "HSR/0098"), HOSUR[0].replace("02-09-2026", "02-10-2026")]
    october = [line for line in PEENYA if "-10-2026" in line]
    files = {"hosur.csv": _file(HOSUR), "quarter.csv": _file([*more, *other]), "october.csv": _file(october)}
    _is_table(clients.draft(files), TABLES["hosur-road"])


# -- registers that contradict each other ----------------------------------------------------------

_YAMUNA = "07ZZZCY4040N1ZC,ZZZ Yamuna Fittings,Invoice,HSR/0102,04-09-2026,07,Taxable"
CLASHES: dict[str, tuple[str, str]] = {
    "customer": ("29ZZZCT7007G1ZL,ZZZ Tungabhadra Builders,Invoice,HSR/0101", "29ZZZCB1010K1ZB,ZZZ Bhadra Interiors,Invoice,HSR/0101"),
    "date": ("HSR/0101,02-09-2026", "HSR/0101,03-09-2026"),
    "place-of-supply": ("HSR/0101,02-09-2026,29", "HSR/0101,02-09-2026,33"),
    "supply-type": ("29,Zero Rated,75000.00", "29,Exempted,75000.00"),
    "taxable-value": ("Taxable,60000.00", "Taxable,60000.01"),
    "igst": ("40000.00,2000.00,", "40000.00,2000.01,"),
    "cgst": ("60000.00,0.00,5400.00,5400.00,0.00", "60000.00,0.00,5400.01,5400.00,0.00"),
    "sgst": ("60000.00,0.00,5400.00,5400.00,0.00", "60000.00,0.00,5400.00,5400.01,0.00"),
    "cess": ("60000.00,0.00,5400.00,5400.00,0.00", "60000.00,0.00,5400.00,5400.00,0.01"),
}  # fmt: skip


def test_sales_registers_that_disagree_are_unknown(clients: Clients) -> None:
    """Golden: README 4. Hosur Road's register and one that differs in one cell of one invoice, for each column that is
    compared: which one is right is for the firm to say, so there is no figure and both are named, but not Peenya's, which
    fits with either. The finding shows the invoice's lines on both. Sources: rule 46(b); non-negotiable 5."""
    for column, change in CLASHES.items():
        files = {
            "hosur.csv": _file(HOSUR),
            "peenya.csv": _file(PEENYA),
            "other.csv": _file(_change(HOSUR, change)),
        }
        d = clients.draft(files if len(column) % 2 else dict(reversed(files.items())))
        _is_unknown(d, ["hosur.csv", "other.csv"])
        [n] = [n for n, line in enumerate(HOSUR, start=2) if change[0] in line]
        number, lines = HOSUR[n - 2].split(",")[3], (3, 4) if n in (3, 4) else (n,)
        assert d.findings() == [_differs(number, _at("hosur.csv", *lines), _at("other.csv", *lines))], column


def test_an_invoice_on_more_lines_of_one_register_is_a_disagreement(clients: Clients) -> None:
    """Golden: README 4. HSR/0102 has two lines, for two rates. A register that has only the first of them, or one that has
    HSR/0101 twice, says something else of that invoice: no figure. Sources: as above."""
    for lines, number, here, there in (
        ([line for line in HOSUR if "40000.00,2000.00" not in line], "HSR/0102", (3, 4), (3,)),
        ([*HOSUR, HOSUR[0]], "HSR/0101", (2,), (2, 8)),
    ):
        for d in clients.every_order({"hosur.csv": _file(HOSUR), "other.csv": _file(lines)}):
            _is_unknown(d, d.files)
            assert d.findings() == [_differs(number, _at("hosur.csv", *here), _at("other.csv", *there))]


def test_two_branches_that_use_the_same_numbers_are_unknown(clients: Clients) -> None:
    """Golden: README 5. Both branches number their invoices from HSR/0101 on. Rule 46(b): a number is "unique for a financial
    year", so one number for two sales is a mistake in one of the registers, or in the books, and nothing tells which. Taking
    them for one sale would leave out Peenya's CGST and SGST of 5,611.10 each. No figure, both named, and a finding for each
    of the two numbers."""
    clash = _change(PEENYA, ("PNY/0101", "HSR/0101"), ("PNY/0102", "HSR/0102"))
    for d in clients.every_order({"hosur.csv": _file(HOSUR), "peenya.csv": _file(clash)}):
        _is_unknown(d, d.files)
        assert d.findings() == [
            _differs("HSR/0101", _at("hosur.csv", 2), _at("peenya.csv", 2)),
            _differs("HSR/0102", _at("hosur.csv", 3, 4), _at("peenya.csv", 3)),
        ]


# -- one register lacks documents of the other ------------------------------------------------------


def test_shorter_register_beside_the_full_one_is_unknown(clients: Clients) -> None:
    """Golden: README 6. Hosur Road's register with and without HSR/0103 of 18 September, in either order: the invoice was
    booked after the first export, or it was cancelled and the older export still has it. 3.1(b) is 75,000.00 or 0.00, and
    the files do not say which. Source: CLAUDE.md non-negotiable 5."""
    without = [line for line in HOSUR if "HSR/0103" not in line]
    for d in clients.every_order({"full.csv": _file(HOSUR), "shorter.csv": _file(without)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_finding("not_on_every_register", _at("full.csv", 5))]


def test_part_beside_the_whole_needs_the_other_parts(clients: Clients) -> None:
    """Golden: README 6. The month of both branches with one or both of the branches' registers. With Hosur Road's only,
    Peenya's 6 lines are on one file and not on the other: unknown. With both, but PNY/0102 cancelled and gone from the
    month, whichever comes first: unknown, naming Peenya's and the month's, which do not fit, and not Hosur Road's, whose
    documents the month has. Source: as above."""
    for d in clients.every_order({"hosur.csv": _file(HOSUR), "month.csv": _file(BOTH)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_finding("not_on_every_register", _at("month.csv", 4, 8, 10, 11, 12, 13))]
    month = [line for line in BOTH if "PNY/0102" not in line]
    files = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA), "month.csv": _file(month)}
    for d in clients.every_order(files):
        _is_unknown(d, ["peenya.csv", "month.csv"])
        assert d.findings() == [_finding("not_on_every_register", _at("peenya.csv", 3))]


def test_two_shorter_registers_do_not_prove_the_full_one(clients: Clients) -> None:
    """Golden: README 6. The month of both branches, once without HSR/0103 and once without PNY/0102, and the full one. Each missing
    document is on two of the three; but the two shorter ones have the rest in common, so they are not parts of a month
    but states of it, and either document may have been cancelled. All three are named. Source: as above."""
    full = {"no-hsr.csv": "HSR/0103", "no-pny.csv": "PNY/0102", "full.csv": "none"}
    d = clients.draft({name: _file(x for x in BOTH if number not in x) for name, number in full.items()})
    _is_unknown(d, d.files)
    lines = [_at("no-hsr.csv", 7), _at("no-pny.csv", 7), _at("full.csv", 7, 8)]
    assert d.findings() == [_finding("not_on_every_register", *lines)]


def test_month_in_two_sets_of_registers_is_unknown(clients: Clients) -> None:
    """Golden: README 6. The month by branch, Hosur Road and Peenya, and once more by half, to the 15th and from the 16th. Every
    sale is on two of the four files, but none of them has all that another has: no figure, all four named, with all their
    lines of September. When the two halves are withdrawn, or the two branches, the return has both branches: 3.1(a)
    3,12,345.60 / 20,000.00 / 15,511.10 / 15,511.10 / 0.00. Source: the user's decision of 2026-12-31 (item 5)."""
    month = [line for line in BOTH if "-09-2026" in line]
    early = [line for line in month if line.split(",")[4] <= "15-09-2026"]
    halves = {"to-15.csv": _file(early), "from-16.csv": _file(month[len(early) :])}
    branches = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(PEENYA)}
    for kept, withdrawn in ((branches, halves), (halves, branches)):
        d = clients.draft(kept | withdrawn)
        _is_unknown(d, d.files)
        lines = [_at(name, n) for name, n, _ in _of_september(d.files)]
        assert d.findings() == [_finding("not_on_every_register", *lines)]
        _is_table(clients.without(d, withdrawn), TABLES["both-branches"])


# -- registers that have only cash sales in common ------------------------------------------------


@pytest.mark.parametrize("label", ["CASH/09", ""], ids=["same-name", "no-number"])
def test_cash_sales_under_one_name_are_unknown(clients: Clients, label: str) -> None:
    """Golden: README 7. Both branches write their cash sales of the month as CASH/09, or without a number, and have nothing else in
    common. 20,000.00 and 30,000.00 may be two shops, or one total and its correction. And 20,000.00 on both may be one
    amount or two: counted once the tax could be 3,600.00 too low, counted twice as much too high. No figure either way.
    Sources: rule 46(b), which is about invoices and not about a total; non-negotiable 5."""
    hosur = _change(HOSUR, ("HSR/CASH/09", label))
    peenya = _change(PEENYA, ("PNY/CASH/09", label))
    for d in clients.every_order({"hosur.csv": _file(hosur), "peenya.csv": _file(peenya)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_differs(label, _at("hosur.csv", 6), _at("peenya.csv", 4))]
    alike = _change(
        peenya, ("30000.00,0.00,2700.00,2700.00,0.00,35400.00", "20000.00,0.00,1800.00,1800.00,0.00,23600.00")
    )
    d = clients.draft({"hosur.csv": _file(hosur), "peenya.csv": _file(alike)})
    _is_unknown(d, d.files)
    assert d.findings() == [_finding("perhaps_one_sale", _at("hosur.csv", 6), _at("peenya.csv", 4))]


def test_register_of_cash_sales_uploaded_again_is_unknown(clients: Clients) -> None:
    """Golden: README 7. A register with nothing but a line of rent, and the same again: saved with other line endings, with
    ``URP`` for the unregistered customer on both, or the same byte for byte. Two shops let at one rent give the same two files as one
    register uploaded twice: no figure, both uploads named. Beside it, a branch with a file of its own is not named.
    With an invoice of October to a registered customer in it, the same file twice can only be one register: 15,000.00
    and 1,350.00 count once. Sources: as above."""
    rent = [f"{CASH},RENT/09,30-09-2026,29,Taxable,15000.00,0.00,1350.00,1350.00,0.00,17700.00"]
    urp = [f"URP{rent[0]}"]
    for first, again in (
        (_file(rent), _file(rent, "\r\n")),
        (_file(urp), _file(urp, "\r\n")),
        (_file(rent), _file(rent)),
    ):
        d = clients.draft({"shop-1.csv": first, "peenya.csv": _file(PEENYA), "shop-2.csv": again})
        _is_unknown(d, ["shop-1.csv", "shop-2.csv"])
        assert d.findings() == [_finding("perhaps_one_sale", _at("shop-1.csv", 2), _at("shop-2.csv", 2))]
    same = _file([*rent, HOSUR[0].replace("02-09-2026", "02-10-2026")])
    d = clients.draft({"shop-1.csv": same, "shop-2.csv": same})
    zero = ["0.00"] * 5
    a = ["15000.00", "0.00", "1350.00", "1350.00", "0.00"]
    _is_table(d, {"3.1(a)": a, "3.1(b)": zero, "3.1(c)": zero, "3.1(e)": zero})


# -- shops that sell to consumers: bills with numbers, but without a customer GSTIN ------------------


def _cash(number: str, day: int, taxable: int) -> str:
    tax = Decimal(taxable) * 9 / 100
    return f"{CASH},{number},{day:02d}-09-2026,29,Taxable,{taxable}.00,0.00,{tax:.2f},{tax:.2f},0.00,{taxable + 2 * tax:.2f}"


# Nine bills at three prices. By day: 250, 400, 1,000, 650, 800 and 1,250, together 4,350.00.
_SOLD = [(3, 250), (5, 400), (9, 1000), (12, 250), (12, 400), (18, 400), (18, 400), (23, 1000), (23, 250)]
SHOP = [_cash(f"{n}", day, taxable) for n, (day, taxable) in enumerate(_SOLD, start=1)]


def test_consumer_bills_on_six_days_prove_one_register(clients: Clients) -> None:
    """Golden: README 11. A shop that sells to consumers only: nine bills at three prices, whose days come to six different totals.
    The register and a copy of it count once, in each order and beside Hosur Road's; the same file twice as well, without a
    word; and so do the shop's, Hosur Road's and the month of both. 3.1(a) taxable 2,20,000.00 + 4,350.00 = 2,24,350.00, CGST
    = SGST 7,200.00 + 391.50 = 7,591.50. The bills need no numbers for it. Source: item 4b above."""
    table = TABLES["hosur-road"] | {"3.1(a)": ["224350.00", "20000.00", "7591.50", "7591.50", "0.00"]}
    shop, hosur = _file(SHOP), _file(HOSUR)
    for d in clients.every_order(
        {"shop.csv": shop, "again.csv": _saved_by_a_spreadsheet(SHOP), "hosur.csv": hosur}
    ):
        _is_table(d, table)
        second = max(("shop.csv", "again.csv"), key=list(d.files).index)
        assert d.findings() == [_finding("repeated_documents", _at(second, *range(2, 11)))]
        assert re.search(r"\b9\b", d.sentence("once")), d.task["summary"]
    d = clients.draft({"shop.csv": shop, "hosur.csv": hosur, "shop-2.csv": shop})
    _is_table(d, table)
    assert d.findings() == []
    _is_table(
        clients.draft({"month.csv": _file([*SHOP, *HOSUR]), "shop.csv": shop, "hosur.csv": hosur}), table
    )
    blank = _numbers(SHOP, lambda _: "")
    d = clients.draft({"hosur.csv": hosur, "shop.csv": _file(blank), "again.csv": _file(blank, "\r\n")})
    assert (d.named(), _amounts(d.ret)) == ([], table)


def test_fewer_different_days_of_consumer_bills_prove_nothing(clients: Clients) -> None:
    """Golden: README 12. Not enough to tell a copy from a second shop that numbers its bills alike: the nine bills, but with
    1,000.00 on the 23rd as on the 9th, so five different totals on six days; and the rents of a building with seven flats,
    seven amounts on one day. Counted once, the tax of a second building could be missing. The rents are unknown also when
    the same file comes twice. With a bill of October in it, 700.00, a sixth total, the shop's same file twice is one
    file, but a copy of it is not proved by September. Source: CLAUDE.md non-negotiable 5."""
    five = SHOP[:-1]
    rents = [_cash(f"{flat}", 1, 4000 + 1000 * flat) for flat in range(1, 8)]
    for lines, again in ((five, _file(five, "\r\n")), (rents, _file(rents, "\r\n")), (rents, _file(rents))):
        d = clients.draft({"one.csv": _file(lines), "hosur.csv": _file(HOSUR), "two.csv": again})
        _is_unknown(d, ["one.csv", "two.csv"])
        both = [_at(name, *range(2, len(lines) + 2)) for name in ("one.csv", "two.csv")]
        assert d.findings() == [_finding("perhaps_one_sale", *both)]
    longer = [*five, _cash("9", 2, 700).replace("02-09-2026", "02-10-2026")]
    _is_unknown(
        clients.draft({"one.csv": _file(longer), "two.csv": _file(longer, "\r\n")}), ["one.csv", "two.csv"]
    )
    d = clients.draft({"one.csv": _file(longer), "two.csv": _file(longer)})
    assert (d.named(), _amounts(d.ret)["3.1(a)"]) == ([], ["4100.00", "0.00", "369.00", "369.00", "0.00"])


def test_only_the_bills_in_common_prove_one_register(clients: Clients) -> None:
    """Golden: README 12. Two shops with bills of their own on more than six days, and one line ``CASH/09`` of 20,000.00 on both:
    that line is all they have in common, and it proves nothing. And the nine bills beside the same and a tenth: one register, but
    in two states, so the tenth is named and there is no figure. Source: as above."""
    line = _cash("CASH/09", 30, 20000)
    other = [_cash(f"M-{n}", day + 1, taxable + 70) for n, (day, taxable) in enumerate(_SOLD, start=1)]
    d = clients.draft({"one.csv": _file([*SHOP, line]), "two.csv": _file([*other, line])})
    _is_unknown(d, d.files)
    assert d.findings() == [_finding("perhaps_one_sale", _at("one.csv", 11), _at("two.csv", 11))]
    more = [*SHOP, _cash("10", 26, 400)]
    for d in clients.every_order({"nine.csv": _file(SHOP), "ten.csv": _file(more)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_finding("not_on_every_register", _at("ten.csv", 11))]


# -- one sale under two numbers ---------------------------------------------------------------------


BILLS = [_cash("0041", 5, 1000), _cash("0042", 12, 2000), _cash("0043", 19, 3000), _cash("0044", 26, 4000)]
_SAME_SALE = HOSUR[0].replace("HSR/0101", "PNY/0103")
SIGNS: dict[str, tuple[Lines, Lines, list[int], list[int]]] = {
    # the two registers, and the lines of each that show the sign
    "zeros-gone": (
        BILLS,
        [_cash("41", 5, 1000), _cash("43", 19, 3300), _cash("45", 27, 500)],
        [2, 4],
        [2, 3],
    ),
    "spaces": (
        [*HOSUR, _cash("HSR/BILL/7", 8, 700)],
        [*PEENYA, _cash("HSR / BILL / 07", 9, 900)],
        [8],
        [9],
    ),
    "same-customer-and-amounts": (HOSUR, [*PEENYA, _SAME_SALE], [2], [9]),
    "half-of-the-lines": (
        BILLS,
        [_cash("X-1", 5, 1000), _cash("X-2", 12, 2000), _cash("X-3", 19, 3500), _cash("X-4", 26, 4500), _cash("X-5", 27, 100)],
        [2, 3],
        [2, 3],
    ),
    "bills-and-their-total": (
        [HOSUR[0], *BILLS],
        [PEENYA[0], _cash("COUNTER/09", 30, 10000)],
        [3, 4, 5, 6],
        [3],
    ),
}  # fmt: skip


@pytest.mark.parametrize("sign", list(SIGNS))
def test_one_sale_under_two_numbers_is_unknown(clients: Clients, sign: str) -> None:
    """Golden: README 8. Two registers without a common number, and something that shows that they may have sales in common all the
    same: 0041 and 41, as a spreadsheet makes of it; a number with spaces; one customer, day and amount under two numbers;
    2 of the 4 cash bills of one also on the other; the bills of a counter and their total of 10,000.00 in one line. Added up,
    the tax could be too high. Source: CLAUDE.md non-negotiable 5."""
    one, other, here, there = SIGNS[sign]
    for d in clients.every_order({"one.csv": _file(one), "other.csv": _file(other)}):
        _is_unknown(d, d.files)
        assert d.findings() == [_finding("perhaps_one_sale", _at("one.csv", *here), _at("other.csv", *there))]


def test_sales_that_only_look_alike_are_added(clients: Clients) -> None:
    """Golden: README 9. The branches' registers with sales that have something in common, but not enough for a sign: a cash bill of
    1,000.00 on the same day in both, and Hosur Road has it twice in its one register; Tungabhadra Builders again for
    60,000.00, but on the 3rd; and on the 2nd, but for 60,000.01. Added: 3.1(a) taxable 3,12,345.60 + 3 x 1,000.00 + 60,000.00 +
    60,000.01 = 4,35,345.61, CGST = SGST 15,511.10 + 3 x 90.00 + 2 x 5,400.00 = 26,581.10. And two branches whose cash sales
    are 10,000.00 each at different rates, or 0.00 each: added as well. Source: the user's decision."""
    another_day = _SAME_SALE.replace("02-09-2026", "03-09-2026")
    another_amount = _SAME_SALE.replace("PNY/0103", "PNY/0104").replace(
        "Taxable,60000.00", "Taxable,60000.01"
    )
    hosur = [*HOSUR, _cash("HSR/BILL/1", 8, 1000), _cash("HSR/BILL/1", 8, 1000)]
    peenya = [*PEENYA, _cash("PNY/BILL/1", 8, 1000), another_day, another_amount]
    table = TABLES["both-branches"] | {"3.1(a)": ["435345.61", "20000.00", "26581.10", "26581.10", "0.00"]}
    for d in clients.every_order({"hosur.csv": _file(hosur), "peenya.csv": _file(peenya)}):
        _is_table(d, table)
        assert d.findings() == []
    at_5 = f"{CASH},PNY/CASH,30-09-2026,29,Taxable,10000.00,0.00,250.00,250.00,0.00,10500.00"
    for one, other, taxable, tax in (
        (_cash("HSR/CASH", 30, 10000), at_5, "142345.60", "12161.10"),
        (_cash("HSR/CASH", 30, 0), _cash("PNY/CASH", 30, 0), "122345.60", "11011.10"),
    ):
        d = clients.draft(
            {"hosur.csv": _file([HOSUR[0], HOSUR[3], one]), "peenya.csv": _file([*PEENYA[:2], other])}
        )
        assert (d.named(), d.findings()) == ([], [])
        assert _amounts(d.ret)["3.1(a)"] == [taxable, "0.00", tax, tax, "0.00"]


# -- one register, and credit notes ----------------------------------------------------------------


def test_one_register_is_summed_as_it_is(clients: Clients) -> None:
    """Golden: README 10. Nothing changes for a client with one register, whatever stands in the columns that only the comparison
    reads: an invoice booked twice, numbers used for two sales, no number, no State, and ``URP`` or something else for a
    GSTIN. Every line counts: 1,000.00 + 1,000.00 + 2,000.00 + 3,000.00 + 4,000.00 = 11,000.00, CGST = SGST 990.00. A
    register of October beside it changes nothing. Source: tests/m3_support.py item 5."""
    lines = [
        BILLS[0],
        BILLS[0],
        _cash("0041", 12, 2000),
        "URP" + _cash("", 19, 3000),
        "not a GSTIN" + _cash("", 26, 4000),
    ]
    lines[-1] = lines[-1].replace(",29,Taxable", ",,Taxable")
    zero = ["0.00"] * 5
    table = {
        "3.1(a)": ["11000.00", "0.00", "990.00", "990.00", "0.00"],
        "3.1(b)": zero,
        "3.1(c)": zero,
        "3.1(e)": zero,
    }
    october = _file([line for line in PEENYA if "-10-2026" in line])
    for d in clients.every_order({"one.csv": _file(lines), "october.csv": october}):
        assert {f: v["amount"] for f, v in d.table().items()} == _by_field(table)
        assert all(f["lineage"] == [] or len(f["lineage"]) == 5 for f in d.table().values())
        assert (d.named(), d.findings()) == ([], [])


def test_notes_do_in_two_registers_what_they_do_in_one(clients: Clients) -> None:
    """Golden: README "ISS-0038 variants" (credit and debit notes; what they do to a row is that issue's to settle). The register
    with notes in one file, and with its invoices in one and its notes in another: the same status and amount of every
    figure, and the same missing. And a credit note for all of HSR/0101, with the same number, on another register is another
    document: rows 3.1(b), (c) and (e) are given and no register is named. Source: rule 53(1A)(c)."""
    lines = (golden(IN_DATASET) / "documents/sales_register_2026-09_notes.csv").read_text().splitlines()[1:]
    invoices, notes = lines[:10], lines[10:]
    assert {line.split(",")[2] for line in notes} == {"Credit Note", "Debit Note"}
    whole = clients.draft({"all.csv": _file(lines)})
    for d in clients.every_order({"invoices.csv": _file(invoices), "notes.csv": _file(notes)}):
        assert (d.named(), d.findings()) == (whole.named(), [])
        assert [(f["status"], f["amount"]) for f in d.table().values()] == [
            (f["status"], f["amount"]) for f in whole.table().values()
        ]
    note = HOSUR[0].replace(",Invoice,", ",Credit Note,")
    d = clients.draft({"hosur.csv": _file(HOSUR), "note.csv": _file([note])})
    assert [name for name in d.named() if name in d.files] == []
    given = {f: v["amount"] for f, v in d.table().items() if not f.startswith("3.1(a)")}
    assert given == _by_field({row: v for row, v in TABLES["hosur-road"].items() if row != "3.1(a)"})


# -- withdrawing, and drafts from before --------------------------------------------------------------


def test_withdrawing_one_of_several_registers(harness: Harness) -> None:
    """Golden: README 1, 2 and 5. Sources: tests/scenarios/test_document_withdrawal.py items 5 and 6; ISS-0062. A copy that gave no
    line is withdrawn: the return is not flagged. The register that gave the lines is withdrawn: flagged, no review,
    until a redraft, which has the figures of what is left. A register with Hosur Road's numbers on other sales arrives:
    unknown, both named and both a reason; with the wrong one withdrawn and the right one there, both branches again,
    and each of the two is a reason when it is withdrawn."""
    clash = _change(PEENYA, ("PNY/0101", "HSR/0101"), ("PNY/0102", "HSR/0102"))
    files = {
        "peenya.csv": _file(PEENYA),
        "hosur.csv": _file(HOSUR),
        "copy.csv": _file(HOSUR, "\r\n"),
        "wrong.csv": _file(clash),
        "peenya-again.csv": _file(PEENYA, "\r\n"),
        PURCHASE_REGISTER: in_document(PURCHASE_REGISTER),
        GSTR2B: in_document(GSTR2B),
    }
    september = September(harness, files, [PURCHASE_REGISTER, GSTR2B, "peenya.csv", "hosur.csv", "copy.csv"])
    assert _amounts(september.draft([])) == TABLES["both-branches"]
    september.withdraw(["copy.csv"])
    september.says(september.now(), [], [])
    september.withdraw(["peenya.csv"])
    september.says(september.now(), [], ["peenya.csv"])
    run_id = bring_to(harness, september.firm, september.return_id, "draft")
    refused = take_step(harness, september.firm.partner2, september.now(), run_id)
    assert refused.status_code == 409 and september.ids["peenya.csv"] in refused.text
    assert _amounts(september.draft([])) == TABLES["hosur-road"]

    september.upload(["wrong.csv"])
    two = ["hosur.csv", "wrong.csv"]
    itc = {
        field: f["amount"]
        for field, f in figures(september.draft(two)).items()
        if field.startswith("4(A)(5)")
    }
    assert itc == {field: f["amount"] for field, f in GOLDEN.items() if field.startswith("4(A)(5)")}
    september.withdraw(["wrong.csv"])
    september.says(september.now(), two, ["wrong.csv"])
    september.upload(["peenya-again.csv"])
    assert _amounts(september.draft([])) == TABLES["both-branches"]
    task = task_as(harness, september.firm.preparer, september.task_id)
    assert not task["result"]["data"].get("register_findings")
    september.withdraw(["hosur.csv", "peenya-again.csv"])
    september.says(september.now(), [], ["hosur.csv", "peenya-again.csv"])


def test_return_notes_what_was_counted_once(harness: Harness) -> None:
    """Golden: README 2; in-reco-2026q2 README sections 4a and 4l. Hosur Road's register, a copy with the numbers in small
    letters, and Peenya's; and the purchase register, uploaded twice with a credit note in small letters. Who signs sees
    the return and not the task: it has both notes about the twenty figures of Table 3.1, with the lines of the task's
    findings, beside the two about 4(A)(5) and not in their place. With a register that contradicts Hosur Road's there is
    no figure, so Table 3.1 has no note, and those of the match stay. Sources: tests/m3_support.py item 6; the user's
    decision of 2026-12-31 on numbers in upper and lower case (ISS-0069)."""
    books = in_document(PURCHASE_REGISTER).replace(b"SS/CN/0032", b"ss/cn/0032")
    files = {
        "hosur.csv": _file(HOSUR),
        "small.csv": _file(_numbers(HOSUR, str.lower)),
        "peenya.csv": _file(PEENYA),
        "books.csv": books,
        "books-again.csv": books.replace(b"\n", b"\r\n"),
        GSTR2B: in_document(GSTR2B),
        "wrong.csv": _file(_change(HOSUR, CLASHES["taxable-value"])),
    }
    september = September(harness, files, [name for name in files if name != "wrong.csv"])
    ret = september.draft([])
    assert _amounts(ret) == TABLES["both-branches"]
    assert "notes" in ret, "the return has no place for a note (tests/m3_support.py item 6, notes; ISS-0106)"
    codes = ["number_written_differently", "repeated_documents"]
    table_3_1, itc = ([f for f in GOLDEN if f.startswith(row)] for row in ("3.1", "4(A)(5)"))
    assert (len(table_3_1), len(itc)) == (20, 4)
    about = sorted((sorted(note["fields"]), note["code"]) for note in ret["notes"])
    assert about == [(sorted(fields), code) for fields in (table_3_1, itc) for code in codes]

    notes = {n["code"]: n for n in ret["notes"] if sorted(n["fields"]) == sorted(table_3_1)}
    task = task_as(harness, september.firm.preparer, september.task_id)
    found = {f["finding"]: sorted_refs(f["lineage"]) for f in task["result"]["data"]["register_findings"]}
    assert {code: sorted_refs(note["lineage"]) for code, note in notes.items()} == found
    names = {document_id: name for name, document_id in september.ids.items()}
    copy = sorted_refs([lineage_name(ref, names) for ref in notes["repeated_documents"]["lineage"]])
    assert copy == sorted_refs(_at("small.csv", *range(2, 7)))
    assert all(set(note) == {"code", "message", "fields", "lineage"} for note in notes.values())
    assert notes["repeated_documents"]["message"].strip()
    written = notes["number_written_differently"]["message"]
    assert "lower case" in written and re.search(r"\b4\b", written), written

    september.upload(["wrong.csv"])
    unknown = september.draft(["hosur.csv", "small.csv", "wrong.csv"])
    assert sorted((n["fields"], n["code"]) for n in unknown["notes"]) == [(itc, code) for code in codes]


def test_one_register_with_both_sales_settles_a_number_used_twice(harness: Harness) -> None:
    """Golden: README 5. Both branches did issue an HSR/0101 and an HSR/0102, so neither register is wrong. The way on: one
    register with all lines of both, and the two withdrawn. Lines of one register are never merged, so both sales count:
    the sum of the branches. Source: rule 9 above."""
    clash = _change(PEENYA, ("PNY/0101", "HSR/0101"), ("PNY/0102", "HSR/0102"))
    files = {"hosur.csv": _file(HOSUR), "peenya.csv": _file(clash), "joined.csv": _file([*HOSUR, *clash])}
    september = September(harness, files, ["hosur.csv", "peenya.csv"])
    september.draft(["hosur.csv", "peenya.csv", *NO_ITC])
    september.withdraw(["hosur.csv", "peenya.csv"])
    september.upload(["joined.csv"])
    assert _amounts(september.draft(NO_ITC)) == TABLES["both-branches"]


def test_drafts_from_before_registers_were_added_up_are_older() -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0081: a result made by an older computation is flagged);
    tests/scenarios/test_results_of_older_logic.py item 1: whether there is a figure changes, so the number of GSTR-3B goes up.
    It is 2 with this change. The flag of ISS-0038 comes after it, with 3 (``FLAG_CODES`` there)."""
    from app.computations import REVISIONS

    assert REVISIONS["GSTR-3B"] >= 2, "raise it in app.computations, in the commit that adds registers up"


# -- what the advice says, done to its end (item 12) -------------------------------------------------


@dataclass(frozen=True)
class WayOut:
    """What a firm has uploaded, and what the advice makes of it."""

    files: dict[str, Lines]
    withdrawn: list[str]
    table: dict[str, list[str]]  # of the sales that there really are
    first: dict[str, Lines] | None = None  # uploaded before anything is withdrawn (item 12 a)


def _table(row_a: str, **others: list[str]) -> dict[str, list[str]]:
    """Table 3.1 with these amounts in 3.1(a), and 0.00 in the other rows."""
    zero = ["0.00"] * 5
    return {"3.1(a)": row_a.split(), "3.1(b)": zero, "3.1(c)": zero, "3.1(e)": zero, **others}


_IN_SEPTEMBER = [line for line in BOTH if "-09-2026" in line]
_CASH_09 = (_change(HOSUR, ("HSR/CASH/09", "CASH/09")), _change(PEENYA, ("PNY/CASH/09", "CASH/09")))
_BOTH, _HOSUR = TABLES["both-branches"], TABLES["hosur-road"]
WAYS_OUT = {
    "document_differs": [
        # Peenya's PNY/0101 was typed as HSR/0101; its register has a line of October too
        WayOut(
            {"hosur.csv": HOSUR, "peenya.csv": _change(PEENYA, ("PNY/0101", "HSR/0101"))},
            ["peenya.csv"],
            _BOTH,
            {"peenya-corrected.csv": PEENYA},
        ),
        # an old export with another amount: all of its sales are on the new one
        WayOut(
            {"old.csv": _change(HOSUR, CLASHES["taxable-value"]), "hosur.csv": HOSUR},
            ["old.csv"],
            _HOSUR,
        ),
        # two shops that both write CASH/09: different sales, so one register with each of them once
        WayOut(
            {"hosur.csv": _CASH_09[0], "peenya.csv": _CASH_09[1]},
            ["hosur.csv", "peenya.csv"],
            _BOTH,
            {"both.csv": [*_CASH_09[0], *_CASH_09[1]]},
        ),
    ],
    "not_on_every_register": [
        # Hosur Road's HSR/0101 was booked in Peenya's register as well
        WayOut(
            {"hosur.csv": HOSUR, "peenya.csv": [*PEENYA, HOSUR[0]]},
            ["peenya.csv"],
            _BOTH,
            {"peenya-corrected.csv": PEENYA},
        ),
        # two parts of the month that both have the 18th
        WayOut(
            {
                "to-18.csv": [x for x in _IN_SEPTEMBER if x.split(",")[4] <= "18-09-2026"],
                "from-18.csv": [x for x in _IN_SEPTEMBER if x.split(",")[4] >= "18-09-2026"],
            },
            ["from-18.csv"],
            _BOTH,
            {"from-19.csv": [x for x in _IN_SEPTEMBER if x.split(",")[4] > "18-09-2026"]},
        ),
        # a part beside the whole: all of its sales are on the whole
        WayOut({"hosur.csv": HOSUR, "month.csv": BOTH}, ["hosur.csv"], _BOTH),
        # HSR/0103 was cancelled after the first export, so it does not count
        WayOut(
            {"before.csv": HOSUR, "since.csv": [x for x in HOSUR if "HSR/0103" not in x]},
            ["before.csv"],
            {**_HOSUR, "3.1(b)": ["0.00"] * 5},
        ),
    ],
    "perhaps_one_sale": [
        # Hosur Road's HSR/0101 was booked in Peenya's register as PNY/0103
        WayOut(
            {"hosur.csv": HOSUR, "peenya.csv": [*PEENYA, _SAME_SALE]},
            ["peenya.csv"],
            _BOTH,
            {"peenya-corrected.csv": PEENYA},
        ),
        # four bills on one register, their total on the other, each beside an invoice of its own
        WayOut(
            {"one.csv": [HOSUR[0], *BILLS], "other.csv": [PEENYA[0], _cash("COUNTER/09", 30, 10000)]},
            ["other.csv"],
            _table("120000.00 0.00 10800.00 10800.00 0.00"),
            {"other-corrected.csv": [PEENYA[0]]},
        ),
        # the same four bills alone: all of them are in the other register's line
        WayOut(
            {"bills.csv": BILLS, "books.csv": [PEENYA[0], _cash("COUNTER/09", 30, 10000)]},
            ["bills.csv"],
            _table("60000.00 0.00 5400.00 5400.00 0.00"),
        ),
    ],
}


@pytest.mark.parametrize("finding", list(WAYS_OUT))
def test_the_advice_followed_to_its_end_gives_the_right_table(clients: Clients, finding: str) -> None:
    """Golden: README "What the firm does then". For each finding that leaves Table 3.1 without a figure, some ways in which a firm
    comes to it. The advice and the summary say the three things of item 12, and the firm does them: it uploads the corrected
    register first, and there is no figure as long as the wrong one is there too; then it withdraws the wrong one. Or it withdraws
    one whose sales are all on another. Each time the table has the sales that there really are. Peenya's register has a
    line of October as well, 7,000.00 and 630.00 each: the corrected one has it too, so October is right. Sources: item 12 a
    to c; CLAUDE.md non-negotiable 5."""
    for way in WAYS_OUT[finding]:
        d = clients.draft({name: _file(lines) for name, lines in way.files.items()})
        _is_unknown(d, d.files)
        assert {f["finding"] for f in d.findings()} == {finding}
        for said in (
            d.task["summary"],
            *(f["suggested_fix"] for f in d.task["result"]["data"]["register_findings"]),
        ):
            says_how_to_withdraw(said)
        if way.first:
            d = clients.also(d, {name: _file(lines) for name, lines in way.first.items()})
            assert {f["amount"] for f in d.table().values()} == {None}, "the wrong register is still there"
        d = clients.without(d, way.withdrawn)
        _is_table(d, way.table)
        if "peenya-corrected.csv" in d.files:
            task = request_draft(clients.h, d.firm.preparer, d.firm, "GSTR-3B", "2026-10-01", "2026-10-31")
            october = get_return(clients.h, d.firm.preparer, return_id_of(task))
            assert _amounts(october)["3.1(a)"] == ["7000.00", "0.00", "630.00", "630.00", "0.00"]


def test_two_sales_that_were_counted_once_both_count_when_the_advice_is_followed(clients: Clients) -> None:
    """Golden: README "What the firm does then". HSR/0101 on one register and hsr/0101 on another are taken for one invoice, with two
    findings and two notes (ISS-0069). Here they are two sales of 60,000.00 to one customer on one day. What the texts say of
    withdrawing is what item 12 says, also in the notes, which whoever signs the return reads. The firm gives the second sale a
    number of its own, HSR/0104, uploads one register that has each sale once, and then withdraws the two: 3.1(a)
    2,20,000.00 + 60,000.00 = 2,80,000.00, CGST = SGST 7,200.00 + 5,400.00 = 12,600.00. (To correct the number on its own
    register is not enough: the two are then one register in two states.) Sources: items 9 and 12."""
    d = clients.draft({"one.csv": _file(HOSUR), "other.csv": _file(_change(HOSUR, ("HSR/0101", "hsr/0101")))})
    _is_table(d, _HOSUR)
    found = d.task["result"]["data"]["register_findings"]
    assert sorted(f["finding"] for f in found) == ["number_written_differently", "repeated_documents"]
    assert len(d.ret["notes"]) == 2
    said = [*(f["suggested_fix"] for f in found), *(note["message"] for note in d.ret["notes"])]
    assert all("withdraw" in text.lower() for text in said)
    for text in said:
        says_how_to_withdraw(text)
    both = [*HOSUR, HOSUR[0].replace("HSR/0101", "HSR/0104")]
    d = clients.without(clients.also(d, {"both.csv": _file(both)}), ["one.csv", "other.csv"])
    _is_table(d, {**_HOSUR, "3.1(a)": ["280000.00", "20000.00", "12600.00", "12600.00", "0.00"]})
