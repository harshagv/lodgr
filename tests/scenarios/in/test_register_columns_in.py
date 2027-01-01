"""A sales or purchase register whose columns stand in another order is read all the same.

Decided by the user on 2026-12-31, asked what Lodgr should do with a register it does not recognise: "Read the register anyway
if all its columns are there, in any order. For any other file Lodgr can't read, show a red flag on the return that the
approver must acknowledge." This is the first sentence; the second is tests/scenarios/test_documents_not_read.py. What
"all its columns are there" means is Team 1's ruling, in tests/m2_support.py item 4.
Other sources: CLAUDE.md non-negotiables 4 (every figure traces to a source line) and 5 (never guess).
Golden: in-gstr3b-2026-09 (README "Files that do not fit") and in-reco-2026q2.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from itertools import permutations
from typing import Any

from tests.acceptance_support import Harness, golden
from tests.m2_support import document_bytes, upload_ok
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
    golden_figure,
    in_document,
    project_figure,
    put_documents,
    request_draft,
    return_id_of,
    seed_firm,
    sorted_refs,
)

SEPTEMBER = ("2026-09-01", "2026-09-30")
GOLDEN = {f["field"]: golden_figure(f) for f in expected(IN_DATASET, "gstr3b_draft.json")["figures"]}
TABLES = expected(IN_DATASET, "table_3_1_several_registers.json")
Table = list[list[str]]


def _table(raw: bytes) -> Table:
    return list(csv.reader(io.StringIO(raw.decode())))


def _csv(table: Table) -> bytes:
    return "".join(",".join(row) + "\n" for row in table).encode()


def _columns(raw: bytes, order: Callable[[int], Sequence[int]]) -> bytes:
    """The register with the columns that ``order`` gives for their number, by their places in the file."""
    table = _table(raw)
    places = order(len(table[0]))
    return _csv([[row[i] for i in places] for row in table])


def _document_first(raw: bytes) -> bytes:
    """Document Type and Document Number before the GSTIN and the name."""
    return _columns(raw, lambda n: [2, 3, 0, 1, *range(4, n)])


def _turned(raw: bytes) -> bytes:
    """Every column in another place, those of the taxes in another order too: five places on, each two exchanged."""

    def order(n: int) -> list[int]:
        on = [(i + 5) % n for i in range(n)]
        return [i for two in range(0, n, 2) for i in reversed(on[two : two + 2])]

    return _columns(raw, order)


def _header(raw: bytes, change: Callable[[str], str]) -> bytes:
    first, _, rest = raw.partition(b"\n")
    return ",".join(change(name) for name in first.decode().split(",")).encode() + b"\n" + rest


def _another_hand(raw: bytes) -> bytes:
    """As :func:`_turned`, with a byte order mark and the names in small letters, spaces around them."""
    return b"\xef\xbb\xbf" + _header(_turned(raw), lambda name: f" {name.lower()} ")


SALES, BOOKS = in_document(SALES_REGISTER), in_document(PURCHASE_REGISTER)


class Clients:
    """Clients of the golden firm with their September, one for each set of files, in one app."""

    def __init__(self, h: Harness) -> None:
        self.h, self.firm, self.count = h, seed_firm(h, IN_DATASET, PEOPLE_IN), 0

    def client(self, files: dict[str, bytes]) -> Firm:
        self.count += 1
        client_id = f"in-ret-columns-{self.count}"
        self.h.seed_client(self.firm.tenant_id, client_id, "ZZZ Narmada", "in", "29ZZZFN4321K1ZH")
        firm = replace(self.firm, client_id=client_id, files={})
        put_documents(self.h, firm, files)
        return firm

    def draft(self, files: dict[str, bytes]) -> tuple[Firm, dict[str, Any]]:
        firm = self.client(files)
        task = request_draft(self.h, firm.preparer, firm, "GSTR-3B", *SEPTEMBER)
        return firm, get_return(self.h, firm.preparer, return_id_of(task))

    def doc_types(self, files: dict[str, bytes]) -> dict[str, str | None]:
        firm = self.client(files)
        listing = self.h.api.get(f"/api/clients/{firm.client_id}/documents", headers=firm.preparer.auth)
        assert listing.status_code == 200, listing.text[:300]
        return {d["filename"]: d["doc_type"] for d in listing.json()}


def test_registers_with_their_columns_in_another_order_give_the_golden_draft(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 (expected/gstr3b_draft.json), README "Files that do not fit" 1. Three clients with the golden
    documents, the columns of both registers moved: the type and number before the GSTIN; every column in another place; and
    the same with the header in small letters, spaces around the names and a byte order mark. Each draft is the golden one
    to the paisa, each figure cites the same lines, and nothing is missing or flagged. Source: the user's decision."""
    clients = Clients(harness)
    for moved in (_document_first, _turned, _another_hand):
        files = {
            SALES_REGISTER: moved(SALES),
            PURCHASE_REGISTER: moved(BOOKS),
            GSTR2B: in_document(GSTR2B),
        }
        firm, ret = clients.draft(files)
        got = {field: project_figure(f, firm.files) for field, f in figures(ret).items()}
        assert got == GOLDEN, moved.__name__
        assert (ret["outcome"], ret["missing"], flagged_fields(ret)) == ("ok", [], []), moved.__name__


def test_registers_in_parts_count_whatever_the_order_of_their_columns(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 2 and 3. Hosur Road's sales register as ever, and Peenya's with
    the type and number first: 3.1(a) taxable 2,20,000.00 + 92,345.60 = 3,12,345.60, IGST 20,000.00, CGST = SGST 7,200.00 +
    8,311.10 = 15,511.10, whichever was uploaded first. Peenya's part of it, 16,622.20 of tax, was missing before, and
    nothing said so. The purchases come in two files as well, the second with its columns turned: Table 4(A)(5) is the golden
    46,400.00 / 8,100.00 / 8,100.00. A copy of Peenya's register in the ordinary order is the same register and counts once.
    Sources: the user's decision; ISS-0105 (several sales registers)."""
    hosur, peenya = (
        (golden(IN_DATASET) / "documents" / f"sales_register_2026-09_{name}.csv").read_bytes()
        for name in ("hosur-road", "peenya")
    )
    header, *rows = _table(BOOKS)
    purchases = {"books-1.csv": _csv([header, *rows[:3]]), "books-2.csv": _turned(_csv([header, *rows[3:]]))}
    sales = {"hosur.csv": hosur, "peenya.csv": _document_first(peenya)}
    want = {
        f"{row}.{column}": amount
        for row, amounts in TABLES["both-branches"].items()
        for column, amount in zip(TABLES["columns"], amounts, strict=True)
    } | {field: f["amount"] for field, f in GOLDEN.items() if field.startswith("4(A)(5)")}
    clients = Clients(harness)
    orders = [dict(order) for order in permutations(sales.items())]
    for files in (*orders, sales | {"peenya-again.csv": peenya}):
        firm, ret = clients.draft(files | purchases | {GSTR2B: in_document(GSTR2B)})
        assert {field: f["amount"] for field, f in figures(ret).items()} == want, list(files)
        assert ret["missing"] == []
        cited = project_figure(figures(ret)["3.1(a).central_tax"], firm.files)["lineage"]
        lines = {"hosur.csv": (2, 3, 4, 6), "peenya.csv": (2, 3, 4)}
        assert cited == sorted_refs(
            [{"file": name, "locator": f"line:{n}"} for name, numbers in lines.items() for n in numbers]
        )


def _with(raw: bytes, name: str, value: str) -> bytes:
    header, *rows = _table(raw)
    return _csv([[*header, name], *([*row, value] for row in rows)])


def _without(raw: bytes, name: str) -> bytes:
    place = _table(raw)[0].index(name)
    return _columns(raw, lambda n: [i for i in range(n) if i != place])


def test_file_without_exactly_the_columns_of_a_register_is_not_read_as_one(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 4; tests/m2_support.py item 4 (Team 1's ruling). One column
    more, with a meaning ("Cancelled") or without name and content; one missing; one twice, beside all the others or in
    place of another; a column under another name; the columns of both registers; a line that is one cell short; and a
    bank statement in another order, for which nothing changes. None is taken for a register or for a statement, because what
    its lines mean would be a guess. Source: CLAUDE.md non-negotiable 5."""
    header, *rows = _table(BOOKS)
    both = [
        ["Customer GSTIN", "Customer Name", "Supply Type", *header],
        *(["", "", "Taxable", *r] for r in rows),
    ]
    files = {
        "cancelled.csv": _with(BOOKS, "Cancelled", "no"),
        "sales-cancelled.csv": _with(SALES, "Cancelled", "no"),
        "empty-column.csv": _with(SALES, "", ""),
        "no-cess.csv": _without(BOOKS, "Cess"),
        "sales-no-supply-type.csv": _without(SALES, "Supply Type"),
        "igst-twice.csv": _with(BOOKS, "IGST", "0.00"),
        "igst-for-cess.csv": _header(BOOKS, lambda name: "IGST" if name == "Cess" else name),
        "other-name.csv": _header(BOOKS, lambda name: "Taxable Amount" if name == "Taxable Value" else name),
        "both-registers.csv": _csv(both),
        "short-line.csv": _csv([header, *rows[:-1], rows[-1][:-1]]),
        "bank.csv": _columns(document_bytes("in-reco-2026q2", "bank_2026-09.csv"), lambda n: range(n)[::-1]),
    }
    assert Clients(harness).doc_types(files) == dict.fromkeys(files, "unknown")


NAMES = {name for raw in (SALES, BOOKS) for name in _table(raw)[0]}


def _told(summary: str) -> tuple[set[str], set[str], set[int]]:
    """Which registers, which of Lodgr's columns and which numbers a summary names."""
    registers = {kind for kind in ("purchase", "sales") if re.search(rf"\b{kind}s?\b", summary.lower())}
    names = {name for name in NAMES if re.search(rf"\b{name}\b", summary)}
    return registers, names, {int(number) for number in re.findall(r"\d+", summary)}


def test_intake_says_which_column_keeps_a_file_from_being_a_register(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09 README "Files that do not fit" 4. Source: tests/m2_support.py item 4, "A file that is nearly a register" (ISS-0141);
    CLAUDE.md non-negotiable 5. The golden registers, changed: each summary names the register, the columns that are not there and the places of
    those that are none of it, and nothing from the file. With "Party GSTIN" and "Party Name" nobody can tell sales from purchases, so
    both are named; so they are for a file with the columns of both. Where the columns are right it is the line, here the last, that is a
    cell short. Seven columns of a register are enough, the six of the amounts in a price list are not. That one, a register with as many
    columns of its own beside it, and a bank statement in another order are told what they are told today."""
    header, *rows = _table(BOOKS)
    amounts = "Taxable Value,IGST,CGST,SGST,Cess,Total"
    party = {"Customer GSTIN": "Party GSTIN", "Customer Name": "Party Name"}
    others = [f"ZZZ Own {n}" for n in range(1, 14)]
    sales_header, *sales = _table(SALES)
    files = {
        "a-column-more.csv": _with(SALES, "Remarks", "paid"),
        "another-name.csv": _header(SALES, lambda name: {"Taxable Value": "Taxable Amount"}.get(name, name)),
        "no-cess.csv": _without(BOOKS, "Cess"),
        "igst-for-cess.csv": _header(BOOKS, lambda name: "IGST" if name == "Cess" else name),
        "igst-twice.csv": _with(BOOKS, "IGST", "0.00"),
        "party.csv": _header(_without(SALES, "Supply Type"), lambda name: party.get(name, name)),
        "both-registers.csv": _csv(
            [
                ["Customer GSTIN", "Customer Name", "Supply Type", *header],
                *(["", "", "Taxable", *r] for r in rows),
            ]
        ),
        "a-cell-short.csv": _csv([header, *rows[:-1], rows[-1][:-1]]),
        "seven.csv": f"Supplier GSTIN,Bill,{amounts}\n".encode(),
        "price-list.csv": f"Item,HSN,{amounts}\n".encode(),
        "as-many-others.csv": _csv([[*sales_header, *others], *([*row, *others] for row in sales)]),
        "bank.csv": _columns(document_bytes("in-reco-2026q2", "bank_2026-09.csv"), lambda n: range(n)[::-1]),
    }
    nobody_knows = {"Supplier GSTIN", "Supplier Name", "Customer GSTIN", "Customer Name", "Supply Type"}
    seven = {"Supplier Name", "Document Type", "Document Number", "Document Date", "Place of Supply"}
    want: dict[str, tuple[set[str], set[str], set[int]]] = {
        "a-column-more.csv": ({"sales"}, set(), {14}),
        "another-name.csv": ({"sales"}, {"Taxable Value"}, {8}),
        "no-cess.csv": ({"purchase"}, {"Cess"}, set()),
        "igst-for-cess.csv": ({"purchase"}, {"Cess"}, {11}),
        "igst-twice.csv": ({"purchase"}, set(), {13}),
        "party.csv": ({"purchase", "sales"}, nobody_knows, {1, 2}),
        "both-registers.csv": ({"purchase", "sales"}, set(), {1, 2, 3, 4, 5}),
        "a-cell-short.csv": ({"purchase"}, set(), {8}),
        "seven.csv": ({"purchase"}, seven, {2}),
    }
    firm = Clients(harness).client({})
    uploads = {
        name: upload_ok(harness, firm.tenant_id, firm.client_id, name, raw) for name, raw in files.items()
    }
    harness.drain()
    tasks = {name: harness.task(firm.tenant_id, str(body["task_id"])) for name, body in uploads.items()}
    assert {name: _told(task["summary"]) for name, task in tasks.items()} == {
        name: want.get(name, (set(), set(), set())) for name in files
    }
    for name, task in tasks.items():
        document_id = uploads[name]["document_id"]
        result = task["result"] or {}
        assert (task["outcome"], result["missing"]) == ("unknown", [f"document:{document_id}"]), name
        assert result["data"] == {"document_id": document_id, "doc_type": "unknown", "format": None}, name
        found = {
            word for word in ("Remarks", "Amount", "Party", "Bill", "HSN", "ZZZ") if word in task["summary"]
        }
        assert found == set(), name
