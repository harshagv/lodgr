"""GSTR-1 drafts of made-up firms: every sale of the month is in exactly one table and one row, whatever the order of lines and files;
the totals are those of the sales; and where a line is wrong, nothing is wrong without a word.

Synthetic firms, drawn with a fixed seed. A sale is drawn *with* the table, row and rate it belongs to, and only then written as lines of
a register, so what is expected here is not worked out from the lines again. Contract and sources: tests/scenarios/in/test_gstr1_draft_in.py.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from tests.acceptance_support import Harness
from tests.gstr1_support import (
    ALL_FIELDS,
    AMOUNTS,
    FIELDS,
    FIRM,
    FIRM_2,
    FIRM_33,
    SEZ,
    Drafted,
    Filers,
    register,
    same_as_gstr3b,
    totals,
)

CENT = Decimal("0.01")
RATES = ("0.25", "1.50", "3.00", "5.00", "18.00", "40.00")
AWAY = ("07", "32", "33")  # other States; the client is in 29
ORDER = ["4A", "5", "6A", "6B", "7A", "7B", "8A", "8B", "8C", "8D", "9B"]
SUPPLIES = ["Nil Rated", "Exempted", "Non-GST"]


@dataclass(frozen=True)
class Line:
    """One line of a register, and where it belongs."""

    table: str
    customer: str
    kind: str
    number: str
    day: int
    place: str
    supply: str
    rate: str | None
    amounts: tuple[Decimal, ...]  # as AMOUNTS
    rounded: bool = False  # the tax is not that of the rate to the paisa
    wrong: str = ""  # what is wrong with it: then it is in no row
    leaves: tuple[str, ...] = ()  # the tables that stay empty for it

    def written(self) -> str:
        cells = [
            self.customer,
            "ZZZ",
            self.kind,
            self.number,
            f"{self.day:02}-09-2026",
            self.place,
            self.supply,
        ]
        return ",".join([*cells, *(f"{a:.2f}" for a in self.amounts), f"{sum(self.amounts):.2f}"])


@dataclass
class MadeUp:
    """The sales of a firm with a register for each of its shops. Two shops never use the same number, nor do both leave it out:
    such registers do not fit (test_sales_registers_in.py item 2)."""

    rng: random.Random
    several: bool
    shops: dict[str, list[Line]] = field(default_factory=dict)

    def amounts(self, value: Decimal, rate: str | None, home: bool) -> tuple[tuple[Decimal, ...], bool]:
        zero = Decimal("0.00")
        if rate is None:
            return (value, zero, zero, zero, zero), False
        exact = value * Decimal(rate) / (200 if home else 100)
        step = Decimal(1) if value > 5000 and self.rng.random() < 0.15 else CENT
        tax = exact.quantize(step, ROUND_HALF_UP).quantize(CENT)
        cess = self.value(1, 90) if self.rng.random() < 0.1 else zero
        taxes = (zero, tax, tax) if home else (tax, zero, zero)
        return (value, *taxes, cess), abs(tax - exact) >= CENT

    def value(self, low: int, high: int) -> Decimal:
        return Decimal(self.rng.randint(low * 100, high * 100)) / 100

    def document(self, number: str, notes: bool) -> list[Line]:
        """The lines of one document: of several rates and with a line without tax, if its table has room for that."""
        rng = self.rng
        table = rng.choice(
            ["4A", "4A", "4A", "5", "6A", "6B", "7A", "7A", "7B", "7B", "8", *(["9B"] if notes else [])]
        )
        day, kind, supply, low, high = rng.randint(1, 30), "Invoice", "Taxable", 50, 60000
        customer, place = rng.choice([(FIRM, "29"), (FIRM_2, "29"), (FIRM_33, "33"), (FIRM, "32")])
        if table == "5":
            customer, place, low, high = rng.choice(["", "URP"]), rng.choice(AWAY), 100000, 900000
        elif table == "6A" or (table == "9B" and rng.random() < 0.2):
            customer, place, supply = "", rng.choice(["96", "", "Singapore"]), "Zero Rated"
        elif table == "6B":
            customer, place, supply = SEZ, "29", "Zero Rated"
        elif table in ("7A", "7B"):
            customer, place = "", "29" if table == "7A" else rng.choice(AWAY)
            cash = f"{number[:3]}/CASH" if self.several else rng.choice(["", "CASH"])
            number, high = rng.choice([number, cash]), 30000
        elif table == "8":
            customer, place, supply = (
                rng.choice(["", customer]),
                rng.choice(["29", "33"]),
                rng.choice(SUPPLIES),
            )
        if table == "9B":
            kind = rng.choice(["Credit Note", "Debit Note"])
        if (supply == "Zero Rated" and rng.random() < 0.6) or supply in SUPPLIES:
            rates: list[str | None] = [None]
        else:
            rates = list(
                rng.choices(RATES, k=rng.choice([1, 1, 1, 2, 3]) if number[-4:] not in ("", "CASH") else 1)
            )
        lines = []
        for rate in rates:
            amounts, rounded = self.amounts(
                self.value(low, high), rate, place == "29" and supply == "Taxable"
            )
            lines.append(Line(table, customer, kind, number, day, place, supply, rate, amounts, rounded))
        if table == "4A" and rng.random() < 0.2:
            value = (self.value(1, 500), *[Decimal("0.00")] * 4)
            lines.append(Line("8", customer, kind, number, day, place, rng.choice(SUPPLIES), None, value))
        if table == "7B" and sum(sum(x.amounts) for x in lines) > 100000:
            lines = lines[:1]
        return lines

    def spoil(self, line: Line) -> Line:
        """``line`` with one mistake, and what that leaves empty."""
        consumers = ("5", "7A", "7B")
        own = (line.table,)
        ways = []
        if line.table in ("4A", "6B", "8", "9B") and line.customer:
            leaves = {"4A": ("4A", *consumers), "6B": ("6A", "6B"), "8": ("8",), "9B": ("7A", "7B", "9B")}[
                line.table
            ]
            if line.supply == "Zero Rated" and line.table == "9B":
                leaves = own
            ways.append(
                replace(line, customer=line.customer[:-1] + "#", wrong="customer_gstin", leaves=leaves)
            )
        if line.table not in ("6A",) and not (line.table == "9B" and not line.customer):
            leaves = consumers if line.table in consumers else own
            ways.append(replace(line, place="Goa", wrong="place_of_supply", leaves=leaves))
            value, igst, cgst, sgst, cess = line.amounts
            if line.supply == "Taxable":
                ways.append(
                    replace(line, amounts=(value, cgst + sgst, igst, igst, cess), wrong="tax", leaves=leaves)
                )
                off = tuple(a + 7 * (a > 0) for a in (igst, cgst, sgst))
                ways.append(replace(line, amounts=(value + 2000, *off, cess), wrong="rate", leaves=own))
        if line.table in ("4A", "5", "6A", "6B", "9B"):
            number = self.rng.choice(
                [
                    f"{line.number} A",
                    f"{line.number}/2026-27/A",
                    "" if not self.several else f"{line.number}#",
                ]
            )
            ways.append(replace(line, number=number, wrong="document_number", leaves=own))
        return self.rng.choice(ways)


def made_up(seed: int) -> MadeUp:
    """Firm number ``seed``. One in two has notes, one in three has lines that are wrong."""
    rng = random.Random(seed)  # noqa: S311 - a sample, the same each time
    shops = ("HSR", "PNY", "JAY")[: rng.choice([1, 1, 2, 3])]
    firm = MadeUp(rng, len(shops) > 1)
    for shop in shops:
        documents = [firm.document(f"{shop}/{i:03}", seed % 2 == 1) for i in range(rng.randint(8, 16))]
        if seed % 3 == 0:
            for i in rng.sample(range(len(documents)), 2):
                if len(documents[i]) == 1:
                    documents[i] = [firm.spoil(documents[i][0])]
        firm.shops[f"{shop}.csv"] = [line for document in documents for line in document]
    return firm


def expected_rows(shops: dict[str, list[Line]]) -> list[dict[str, Any]]:
    """The rows that these sales are, in the order of the contract."""
    empty = {table for lines in shops.values() for line in lines for table in line.leaves}
    values: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
    for lines in shops.values():
        for line in lines:
            values[line.kind, line.number, line.customer] += sum(line.amounts)
    rows: dict[tuple[Any, ...], dict[str, Any]] = {}
    for name, lines in shops.items():
        for at, line in enumerate(lines, 2):
            if line.table in empty or line.wrong:
                continue
            table, rate = line.table, Decimal(line.rate or 0)
            listed: dict[str, Any] = dict.fromkeys(
                ("customer_gstin", "document_type", "document_number", "document_date")
            )
            listed |= {"document_value": None, "place_of_supply": line.place}
            if table == "8":
                table = {(True, False): "8A", (True, True): "8B", (False, False): "8C", (False, True): "8D"}[
                    bool(line.customer), line.place == "29"
                ]
                listed["place_of_supply"] = None
                key: tuple[Any, ...] = (ORDER.index(table), SUPPLIES.index(line.supply))
            elif table in ("7A", "7B"):
                key = (ORDER.index(table), line.place, rate)
            else:
                key = (ORDER.index(table), line.day, line.number, line.kind, rate)
                listed |= {
                    "customer_gstin": line.customer if line.customer not in ("", "URP") else None,
                    "document_type": line.kind,
                    "document_number": line.number,
                    "document_date": f"2026-09-{line.day:02}",
                    "document_value": f"{values[line.kind, line.number, line.customer]:.2f}",
                }
                if line.supply == "Zero Rated" and not line.customer:
                    listed["place_of_supply"] = None
            row = rows.setdefault(
                key,
                {"table": table, **listed, "supply_type": line.supply, "rate": line.rate}
                | dict.fromkeys(AMOUNTS, Decimal("0.00"))
                | {"lineage": []},
            )
            for column, amount in zip(AMOUNTS, line.amounts, strict=True):
                row[column] += amount
            row["lineage"].append(f"{name}:{at}")
    return [
        {
            **rows[key],
            **{c: f"{rows[key][c]:.2f}" for c in AMOUNTS},
            "lineage": sorted(rows[key]["lineage"], key=_at),
        }
        for key in sorted(rows)
    ]


def _at(place: str) -> tuple[str, int]:
    name, line = place.split(":")
    return name, int(line)


def wrong_with(got: Drafted, shops: dict[str, list[Line]]) -> dict[str, Any]:
    """What the draft of these sales says wrongly; empty if nothing."""
    found: dict[str, Any] = {}
    rows = expected_rows(shops)
    if got.rows != rows:
        found["rows"] = ([r for r in got.rows if r not in rows], [r for r in rows if r not in got.rows])
    faulty: dict[str, list[int]] = defaultdict(list)
    for name, lines in shops.items():
        for at, line in enumerate(lines, 2):
            if line.wrong:
                faulty[f"line.{line.wrong}:{name}"].append(at)
    named = sorted(f"{what}:{','.join(map(str, lines))}" for what, lines in faulty.items())
    empty = {table for lines in shops.values() for line in lines for table in line.leaves}
    if (got.named(), got.empty_tables()) != (named, [t for t in FIELDS if t in empty]):
        found["missing"] = (got.named(), got.empty_tables(), named, empty)
    amounts = {f: None if any(f in FIELDS[t] for t in empty) else a for f, a in totals(rows).items()}
    if got.amounts != amounts:
        found["totals"] = {
            f: (got.amounts[f], amounts[f]) for f in ALL_FIELDS if got.amounts[f] != amounts[f]
        }
    note = got.note("tax_rounded")
    placed = {place for row in rows for place in row["lineage"]}
    off = {f"{n}:{at}" for n, lines in shops.items() for at, x in enumerate(lines, 2) if x.rounded}
    if set(got.cited(note) if note else []) != off & placed:
        found["tax_rounded"] = (note and got.cited(note), sorted(off & placed))
    return found


def check(filers: Filers, seed: int, orders: int = 2) -> dict[str, Any]:
    """What is wrong with the drafts of firm ``seed``, its lines and files in several orders, and beside its GSTR-3B."""
    firm = made_up(seed)
    found: dict[str, Any] = {}
    versions = set()
    for order in range(orders):
        shops = dict(firm.rng.sample(list(firm.shops.items()), len(firm.shops)))
        if order:
            shops = {name: firm.rng.sample(lines, len(lines)) for name, lines in shops.items()}
        files = {name: register(*(line.written() for line in lines)) for name, lines in shops.items()}
        client = filers.client(files)
        got = filers.drafted(client, files)
        if wrong := wrong_with(got, shops):
            found[f"order {order}"] = wrong
        rows = [{k: v for k, v in row.items() if k != "lineage"} for row in got.rows]
        versions.add(str((rows, sorted(got.amounts.items()))))
    if len(versions) > 1:
        found["orders"] = "what the return says depends on the order of lines or files"
    lines = [line for shop in firm.shops.values() for line in shop]
    if not any(line.wrong or line.kind != "Invoice" for line in lines) and (
        differing := same_as_gstr3b(got, filers.drafted(client, files, form="GSTR-3B"))
    ):
        found["GSTR-3B"] = differing
    return found


def test_every_sale_is_in_one_row_whatever_the_order(harness: Harness) -> None:
    """Twelve made-up firms with one to three shops, each in two orders of files and lines. Every total and every row is as it was
    drawn, with its lines; wrong lines are named and leave just their tables empty; and the GSTR-3B says the same.

    Contract: tests/scenarios/in/test_gstr1_draft_in.py items 3 to 10; CLAUDE.md non-negotiables 4 and 5."""
    filers = Filers(harness)
    firms = [made_up(seed) for seed in range(12)]
    drawn = [line for firm in firms for lines in firm.shops.values() for line in lines]
    assert {line.table for line in drawn} == set(FIELDS), "a table without a sale shows nothing"
    assert len({line.wrong for line in drawn}) > 4, "nor do firms without mistakes"
    assert {seed: wrong for seed in range(12) if (wrong := check(filers, seed))} == {}
