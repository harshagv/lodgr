"""Helpers for the GSTR-1 acceptance tests. The contract is in the docstrings of tests/scenarios/in/test_gstr1_draft_in.py
(what is drafted) and test_gstr1_sign_off_in.py (dry run, approval, export); tests/m3_support.py item 12 is the short form.

Golden: in-gstr1-2026-09 (README: every line, where it goes, and the sums worked out).
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from tests.acceptance_support import Harness, golden, load_json
from tests.m3_support import (
    IN_DATASET,
    PEOPLE_IN,
    Firm,
    canonical_bytes,
    figures,
    get_return,
    lineage_name,
    put_documents,
    request_draft,
    return_id_of,
    says_how_to_withdraw,
    seed_firm,
    sha256_hex,
)

DATASET = "in-gstr1-2026-09"  # its client is that of in-gstr3b-2026-09
REGISTER = "sales_register_2026-09.csv"
WITH_NOTES = (
    "sales_register_2026-09_notes.csv"  # the same with credit and debit notes to registered customers
)
SEPTEMBER = ("2026-09-01", "2026-09-30")
MONTHLY = {
    "gst_registered": True,
    "gst_scheme": "monthly",
    "principal_place_of_business_state": "Karnataka",
}

OWN = "29ZZZFN4321K1ZH"  # the client's own GSTIN: it is in Karnataka, 29
FIRM = "29ZZZCT7007G1ZL"  # customers, as in the golden registers
FIRM_2 = "29ZZZCB1010K1ZB"
FIRM_33 = "33ZZZCV8008H1ZP"
SEZ = "29ZZZFS9009J1Z3"

AMOUNTS = ("taxable_value", "integrated_tax", "central_tax", "state_ut_tax", "cess")
_ABROAD = ("taxable_value", "integrated_tax", "cess")
_HOME = ("taxable_value", "central_tax", "state_ut_tax", "cess")
# The figures of each table, in the order of the return.
FIELDS: dict[str, tuple[str, ...]] = {
    "4A": tuple(f"4A.{column}" for column in AMOUNTS),
    "5": tuple(f"5.{column}" for column in _ABROAD),
    "6A": tuple(f"6A.{column}" for column in _ABROAD),
    "6B": tuple(f"6B.{column}" for column in _ABROAD),
    "7A": tuple(f"7A.{column}" for column in _HOME),
    "7B": tuple(f"7B.{column}" for column in _ABROAD),
    "8": ("8.nil_rated", "8.exempted", "8.non_gst"),
    "9B": tuple(f"9B.{notes}.{column}" for notes in ("credit_notes", "debit_notes") for column in AMOUNTS),
}
ALL_FIELDS = [field for fields in FIELDS.values() for field in fields]
NOT_PREPARED = ["4B", "6C", "9A", "9C", "10", "11", "12", "13", "14", "14A", "15", "15A"]
NOTES = (  # the codes of item 9 of the contract, in their order
    "repeated_documents",
    "number_written_differently",
    "tax_rounded",
    "taken_as_one_invoice",
    "details_to_add",
    "lines_without_amounts",
    "dated_in_another_month",
)
ROW_KEYS = {
    "table",
    "customer_gstin",
    "document_type",
    "document_number",
    "document_date",
    "document_value",
    "place_of_supply",
    "supply_type",
    "rate",
    *AMOUNTS,
    "lineage",
}

# The red flags about a client's files, on the first figure of a GSTR-1 as on that of a GSTR-3B (item 11 of the contract). The
# flag of an empty Table 4(A)(5) is another matter.
ABOUT_REGISTERS = ("document_not_read", "documents_do_not_fit", "total_is_not_the_sum")
HEADER = (
    "Customer GSTIN,Customer Name,Document Type,Document Number,Document Date,Place of Supply,Supply Type,"
    "Taxable Value,IGST,CGST,SGST,Cess,Total"
)


def sale(
    customer: str,
    number: str,
    value: str,
    *,
    igst: str = "0.00",
    half: str = "0.00",
    sgst: str | None = None,
    cess: str = "0.00",
    place: str = "29",
    day: str = "05-09-2026",
    supply: str = "Taxable",
    kind: str = "Invoice",
    name: str = "ZZZ Customer",
) -> str:
    """One line of a register. ``half`` is the CGST, and the SGST too unless ``sgst`` is given."""
    amounts = [value, igst, half, half if sgst is None else sgst, cess]
    out = io.StringIO()
    total = f"{sum(map(Decimal, amounts)):.2f}"
    cells = [customer, name, kind, number, day, place, supply, *amounts, total]
    csv.writer(out, lineterminator="").writerow(cells)
    return out.getvalue()


def register(*lines: str) -> bytes:
    """A register of these lines; the first is line 2 of the file."""
    return "\n".join((HEADER, *lines, "")).encode()


def golden_register(name: str) -> bytes:
    return (golden(DATASET) / "documents" / name).read_bytes()


def golden_draft(name: str) -> dict[str, Any]:
    expected: dict[str, Any] = load_json(golden(DATASET) / "expected" / name)
    return expected


Rows = list[dict[str, Any]]


def project_rows(ret: dict[str, Any], files: dict[str, str]) -> Rows:
    """The rows of a GSTR-1 in their order, with exactly the keys of the contract; the lineage as ``<file>:<line>``."""
    rows = ret["content"].get("rows")
    assert isinstance(rows, list), f"content.rows of a GSTR-1 must be a list; got {type(rows).__name__}"
    projected = []
    for row in rows:
        assert set(row) == ROW_KEYS, sorted(set(row) ^ ROW_KEYS)
        lines = []
        for ref in row["lineage"]:
            assert set(ref) == {"document_id", "locator"}, ref
            found = re.fullmatch(r"line:(\d+)", ref["locator"])
            assert found, f"a row cites the lines of the register, not {ref['locator']!r}"
            lines.append((files[ref["document_id"]], int(found[1])))
        assert lines and len(set(lines)) == len(lines), f"a row rests on lines, each cited once: {lines}"
        projected.append({**row, "lineage": [f"{name}:{line}" for name, line in sorted(lines)]})
    return projected


@dataclass(frozen=True)
class Drafted:
    """A client's return as it was just drafted from ``files``."""

    firm: Firm
    files: dict[str, bytes]
    task: dict[str, Any]
    ret: dict[str, Any]

    @property
    def rows(self) -> Rows:
        return project_rows(self.ret, self.firm.files)

    def table(self, *tables: str) -> Rows:
        return [row for row in self.rows if row["table"] in tables]

    @property
    def amounts(self) -> dict[str, str | None]:
        return {field: figure["amount"] for field, figure in figures(self.ret).items()}

    @property
    def return_id(self) -> str:
        return str(self.ret["return_id"])

    @property
    def summary(self) -> str:
        return str(self.task["summary"])

    def named(self) -> list[str]:
        """What is missing, with each document by its file's name."""
        out = []
        for entry in self.ret["missing"]:
            for document_id, name in self.firm.files.items():
                entry = entry.replace(document_id, name)
            out.append(entry)
        return sorted(out)

    def empty_tables(self) -> list[str]:
        """The tables without figures. Of a table every figure is known or none is, and it has rows only if they are."""
        empty = []
        for table, fields in FIELDS.items():
            found = {(figures(self.ret)[f]["status"], self.amounts[f] is None) for f in fields}
            assert found in ({("computed", False)}, {("unknown", True)}), f"{table}: {found}"
            if found == {("unknown", True)}:
                empty.append(table)
                assert not [row for row in self.rows if row["table"][: len(table)] == table], table
        return empty

    @property
    def noted(self) -> list[str]:
        """Which of ``NOTES`` the return has, in the order in which it has them. A note that all forms get, such as the list of
        the registers used (ISS-0126), is none of these."""
        return [note["code"] for note in self.ret["notes"] if note["code"] in NOTES]

    def note(self, code: str) -> dict[str, Any] | None:
        """The note ``code`` of the return, if it has one; never more than one of a kind."""
        found = [note for note in self.ret["notes"] if note["code"] == code]
        assert len(found) <= 1, found
        return found[0] if found else None

    def cited(self, note: dict[str, Any]) -> list[str]:
        """The lines a note is about, as ``<file>:<line>``."""
        lines = [
            (self.firm.files[ref["document_id"]], int(ref["locator"].removeprefix("line:")))
            for ref in note["lineage"]
        ]
        return [f"{name}:{line}" for name, line in sorted(lines)]


class Filers:
    """Clients of the golden firm, one for each set of files, in one app. All have the GSTIN of the golden client, and file
    monthly unless a case says otherwise."""

    def __init__(self, h: Harness) -> None:
        self.h, self.firm, self.count = h, seed_firm(h, IN_DATASET, PEOPLE_IN), 0

    def client(
        self, files: dict[str, bytes], profile: dict[str, Any] | None = None, gstin: str | None = OWN
    ) -> Firm:
        """A new client with these files uploaded in this order."""
        self.count += 1
        client_id = f"in-gstr1-{self.count}"
        self.h.seed_client(self.firm.tenant_id, client_id, "ZZZ Narmada", "in", gstin)
        facts = MONTHLY if profile is None else profile
        r = self.h.api.put(
            f"/api/clients/{client_id}/profile", headers=self.firm.partner.auth, json={"profile": facts}
        )
        assert r.status_code == 200, r.text[:300]
        firm = replace(self.firm, client_id=client_id, files={})
        put_documents(self.h, firm, files)
        return firm

    def request(
        self, firm: Firm, form: str = "GSTR-1", period: tuple[str, str] = SEPTEMBER
    ) -> dict[str, Any]:
        return request_draft(self.h, firm.preparer, firm, form, *period)

    def drafted(
        self,
        firm: Firm,
        files: dict[str, bytes],
        form: str = "GSTR-1",
        period: tuple[str, str] = SEPTEMBER,
    ) -> Drafted:
        task = self.request(firm, form, period)
        ret = get_return(self.h, firm.preparer, return_id_of(task))
        assert ret["version"] == sha256_hex(canonical_bytes(ret["content"]))
        assert task["outcome"] == ret["outcome"] == ("unknown" if ret["missing"] else "ok")
        assert task["result"]["missing"] == ret["missing"]
        if form == "GSTR-1":
            findings = task["result"]["data"].get("register_findings") or []
            texts = [
                task["summary"],
                *(x["message"] for x in ret["notes"]),
                *(x["suggested_fix"] for x in findings),
            ]
            for text in texts:
                if re.search(r"\b(upload|withdr)", text, re.IGNORECASE):
                    says_how_to_withdraw(text)
                assert "3.1" not in text, "a GSTR-1 has no Table 3.1"
        return Drafted(firm, files, task, ret)

    def draft(self, files: dict[str, bytes], profile: dict[str, Any] | None = None) -> Drafted:
        return self.drafted(self.client(files, profile), files)

    def lines(self, *lines: str) -> Drafted:
        """The draft of a client with one register, of these lines."""
        return self.draft({REGISTER: register(*lines)})


def sentence(text: str, *words: str) -> str:
    """The one sentence of ``text`` that has all of ``words``, in any case; fails where there is none."""
    sentences = re.split(r"(?<=\.)\s+", " ".join(text.split()))
    found = [x for x in sentences if all(re.search(word, x, re.IGNORECASE) for word in words)]
    assert found, f"no sentence of {text!r} has {words}"
    return found[0]


def row(table: str, lines: Sequence[int], name: str = REGISTER, **cells: str | None) -> dict[str, Any]:
    """A row as :func:`project_rows` gives it: ``cells`` are those that are not empty or 0.00."""
    empty: dict[str, Any] = (
        dict.fromkeys(ROW_KEYS) | dict.fromkeys(AMOUNTS, "0.00") | {"supply_type": "Taxable"}
    )
    return {**empty, "table": table, **cells, "lineage": [f"{name}:{line}" for line in lines]}


def totals(rows: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Every figure of a return with these rows."""
    sums = dict.fromkeys(ALL_FIELDS, Decimal("0.00"))
    for r in rows:
        if r["table"][0] == "8":
            sums["8." + r["supply_type"].lower().replace("-", "_").replace(" ", "_")] += Decimal(
                r["taxable_value"]
            )
            continue
        prefix = f"9B.{r['document_type'].lower().replace(' ', '_')}s" if r["table"] == "9B" else r["table"]
        for column in AMOUNTS:
            if f"{prefix}.{column}" in sums:
                sums[f"{prefix}.{column}"] += Decimal(r[column])
            else:
                assert Decimal(r[column]) == 0, f"{prefix} has no {column}"
    return {field: f"{amount:.2f}" for field, amount in sums.items()}


def register_flags(got: Drafted) -> list[tuple[str, list[str]]]:
    """The red flags about the client's files on the first figure of a return, each with the files or lines it cites."""
    return sorted(
        (x["code"], sorted(str(lineage_name(ref, got.firm.files)) for ref in x["lineage"]))
        for x in next(iter(figures(got.ret).values()))["flags"]
        if x["code"] in ABOUT_REGISTERS
    )


def same_as_gstr3b(one: Drafted, three: Drafted) -> dict[str, Any]:
    """What the GSTR-1 and the GSTR-3B of a client do not say alike (items 2 and 10 of the contract). Their red flags
    are compared by :func:`register_flags`: on a GSTR-3B they can be built before there is a GSTR-1."""
    sums = {"3.1(a)": ("4A", "5", "7A", "7B"), "3.1(b)": ("6A", "6B")}
    mine: dict[str, list[str | None]] = {
        f"{group}.{column}": [one.amounts[f] for t in tables for f in FIELDS[t] if f == f"{t}.{column}"]
        for group, tables in sums.items()
        for column in ("taxable_value", "integrated_tax", "central_tax", "state_ut_tax", "cess")
    }
    mine["3.1(c).taxable_value"] = [one.amounts["8.nil_rated"], one.amounts["8.exempted"]]
    mine["3.1(e).taxable_value"] = [one.amounts["8.non_gst"]]
    differing: dict[str, Any] = {}
    for field, parts in mine.items():
        added = None if None in parts else f"{sum(Decimal(str(p)) for p in parts):.2f}"
        if added != three.amounts[field] and (
            parts or three.amounts[field] is not None
        ):  # no CGST in 6A and 6B
            differing[field] = (added, three.amounts[field])

    def about_sales(got: Drafted) -> tuple[Any, ...]:
        files = [x for x in got.named() if x.startswith("document:") or x == "document.sales_register"]
        found = [
            (x["finding"], [lineage_name(ref, got.firm.files) for ref in x["lineage"]])
            for x in got.task["result"]["data"].get("register_findings", [])
        ]
        notes = [
            (x["code"], [lineage_name(ref, got.firm.files) for ref in x["lineage"]])
            for x in got.ret["notes"]
            if x["code"] in ("repeated_documents", "number_written_differently")
        ]
        return files, found, notes

    if about_sales(one) != about_sales(three):
        differing["registers"] = (about_sales(one), about_sales(three))
    return differing
