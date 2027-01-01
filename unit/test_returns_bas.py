"""BAS draft (ISS-0026): each label's mapping from its rule version's ``computes:`` block (ISS-0045),
the rounding quantum from the whole_dollars version's ``round`` block (ISS-0046), whole-dollar
round-down, each label's sum, the GST-coding flag, unknown paths (rules, profile, connector, mapping,
rounding, currency, bank account, negative sums) and the production refusal."""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import make_settings
from sqlalchemy.orm import Session, sessionmaker

from app.agents import AGENTS, AgentContext
from app.config import ROOT, Settings
from app.connectors import Connector, ConnectorNotVerified
from app.reconcile.ledger_vs_feed_sources import TaxLine, parse_xero
from app.returns import bas, drafting
from app.returns.content import ConnectorLine, FigureStatus
from app.returns.red_flags import drafted_without_figure
from app.rules_engine import Rule, RulePack, load_pack, schema
from app.schemas import Outcome
from app.task_types import ReturnDraftRequested
from app.tenant_data import ClientFacts, TenantReader

PACK = load_pack(ROOT / "packs", "au")
START, END = date(2026, 7, 1), date(2026, 9, 30)
BANK = {"AccountID": "acc-bank", "Code": "090", "Name": "Cheque"}
PROFILE = {"xero_organisation": "an-org", "bas_g1_includes_gst": True}
LABEL_RULES = {"G1": bas.LABEL_G1, "1A": bas.LABEL_1A, "1B": bas.LABEL_1B}


def item(code: str | None, tax_type: str | None, line_amount: float | None, tax: float) -> dict[str, Any]:
    line: dict[str, Any] = {"AccountCode": code, "TaxType": tax_type, "TaxAmount": tax}
    if line_amount is not None:
        line["LineAmount"] = line_amount
    return line


def txn(tid: str, day: str, kind: str, *items: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return {
        "BankTransactionID": tid,
        "Type": kind,
        "Status": kw.get("status", "AUTHORISED"),
        "Date": day,
        "BankAccount": kw.get("account", BANK),
        "CurrencyCode": kw.get("currency", "AUD"),
        "LineAmountTypes": kw.get("amounts", "Inclusive"),
        "LineItems": list(items),
        "Total": kw.get("total", 0),
    }


def body(*transactions: dict[str, Any]) -> dict[str, Any]:
    return {
        "simulated": True,
        "BankAccount": BANK,
        "Accounts": [
            {"Code": "200", "TaxType": "OUTPUT"},
            {"Code": "210", "TaxType": "EXEMPTOUTPUT"},
            {"Code": "310", "TaxType": "INPUT"},
            {"Code": "404", "TaxType": "INPUTTAXED"},
            {"Code": "820", "TaxType": "BASEXCLUDED"},
        ],
        "StatementLines": [],
        "BankTransactions": list(transactions),
    }


SALES_AND_PURCHASES = (
    txn("r1", "2026-07-01", "RECEIVE", item("200", "OUTPUT", 1100, 100)),
    txn("r2", "2026-07-02", "RECEIVE", item("210", "EXEMPTOUTPUT", 50.4, 0)),
    txn("r3", "2026-07-03", "RECEIVE", item("200", "OUTPUT", 1000, 100), amounts="Exclusive"),
    txn("r4", "2026-07-04", "RECEIVE", item("820", "BASEXCLUDED", 9000, 0)),
    txn("r5", "2026-10-01", "RECEIVE", item("200", "OUTPUT", 1100, 100)),
    txn("r6", "2026-07-05", "RECEIVE", item("200", "OUTPUT", 1100, 100), status="DELETED"),
    txn("s1", "2026-07-06", "SPEND", item("310", "INPUT", 220, 20), item("310", "INPUT", 110.55, 10.05)),
    txn("s2", "2026-07-07", "SPEND", item("404", "INPUT", 22, 2)),
    txn("s3", "2026-07-08", "SPEND", item("820", "BASEXCLUDED", 500, 0)),
    txn("s4", "2026-07-09", "SPEND", item("404", "INPUTTAXED", 11, 0)),
)


def pack_mapping(rule_id: str, on: date = END) -> bas.LabelMapping:
    """The mapping of ``rule_id``'s version in effect on ``on``, from its pack ``computes:`` block."""
    computes = PACK.active(rule_id, on, production=False).computes
    assert isinstance(computes, schema.XeroLabel), rule_id
    return bas.label_mapping(computes)


def mappings() -> dict[str, bas.LabelMapping]:
    return {f: pack_mapping(rule) for f, rule in LABEL_RULES.items()}


def refs(*locators: str) -> list[str]:
    return [f"BankTransactions/{x}" for x in locators]


# -- The tables --------------------------------------------------------------------------------------


def test_every_label_and_rounding_rule_version_in_the_pack_has_a_block() -> None:
    labels = [r for r in PACK.rules if r.id in LABEL_RULES.values()]
    assert {r.id for r in labels} == set(LABEL_RULES.values())
    assert all(isinstance(r.computes, schema.XeroLabel) for r in labels)
    rounding = [r for r in PACK.rules if r.id == bas.WHOLE_DOLLARS]
    # The rounding versions the old code table listed: exactly whole_dollars@2026-07-01.
    assert {(r.id, r.effective_from) for r in rounding} == {(bas.WHOLE_DOLLARS, date(2026, 7, 1))}
    # Each rounds to whole dollars, exponent included (round_down rounds to the quantum's exponent).
    for r in rounding:
        assert isinstance(r.computes, schema.Round), r.effective_from
        assert bas.rounding_quantum(r.computes).as_tuple() == Decimal("1").as_tuple(), r.effective_from


def test_the_mapping_counts_each_side_only_and_never_both_ways() -> None:
    g1, a1, b1 = (pack_mapping(rule) for rule in LABEL_RULES.values())
    assert g1.counts == {("RECEIVE", "OUTPUT"), ("RECEIVE", "EXEMPTOUTPUT"), ("RECEIVE", "INPUTTAXED")}
    assert a1.counts == {("RECEIVE", "OUTPUT")}
    assert b1.counts == {("SPEND", "INPUT")}
    for m in (g1, a1, b1):
        assert not m.counts & m.leaves_out
    known = set().union(*(m.counts | m.leaves_out for m in (g1, a1, b1)))
    assert ("RECEIVE", "INPUT") not in known and ("SPEND", "OUTPUT") not in known
    assert ("RECEIVE", "EXEMPTEXPORT") not in known


@pytest.mark.parametrize(
    ("exact", "shown"),
    [("532.05", "532"), ("21450.40", "21450"), ("7.99", "7"), ("0.00", "0"), ("10.00", "10")],
)
def test_whole_dollars_round_down_never_up(exact: str, shown: str) -> None:
    assert bas.round_down(Decimal(exact), Decimal(1)) == Decimal(shown)


def test_a_negative_sum_is_not_rounded_either_way() -> None:
    assert bas.round_down(Decimal("-0.01"), Decimal(1)) is None


@pytest.mark.parametrize(
    ("amounts", "includes_gst", "expected"),
    [
        ("Inclusive", True, Decimal("110.00")),
        ("Inclusive", False, Decimal("100.00")),
        ("Exclusive", True, Decimal("120.00")),
        ("Exclusive", False, Decimal("110.00")),
        ("NoTax", True, Decimal("110.00")),
        ("Unheard", True, "mapping.xero:LineAmountTypes/Unheard"),
        (None, True, "mapping.xero:LineAmountTypes/(none)"),
    ],
)
def test_g1_line_value_by_line_amount_types(
    amounts: str | None, includes_gst: bool, expected: object
) -> None:
    line = TaxLine(0, "200", "OUTPUT", Decimal("10.00"), Decimal("110.00"))
    g1 = pack_mapping(bas.LABEL_G1)
    assert bas.sale_value(line, amounts, g1.gst_added, includes_gst) == expected


def test_a_sale_line_without_a_line_amount_is_not_guessed() -> None:
    line = TaxLine(0, "200", "OUTPUT", Decimal("10.00"), None)
    g1 = pack_mapping(bas.LABEL_G1)
    assert bas.sale_value(line, "Inclusive", g1.gst_added, True) == "mapping.xero:LineAmount/(none)"


# -- Each label --------------------------------------------------------------------------------------


def test_each_label_sums_its_lines_in_the_period() -> None:
    sums, gaps = bas.tally(parse_xero(body(*SALES_AND_PURCHASES)), START, END, mappings(), True)
    assert gaps == []
    # G1: 1100 + 50.40 + (1000 + 100); 1A: 100 + 100; 1B: 20 + 10.05 + 2.
    assert {f: t.exact for f, t in sums.items()} == {
        "G1": Decimal("2250.40"),
        "1A": Decimal("200.00"),
        "1B": Decimal("32.05"),
    }
    assert [x.locator for x in sums["G1"].lineage] == refs(
        "r1/LineItems/0", "r2/LineItems/0", "r3/LineItems/0"
    )
    assert [x.locator for x in sums["1A"].lineage] == refs("r1/LineItems/0", "r3/LineItems/0")
    assert [x.locator for x in sums["1B"].lineage] == refs(
        "s1/LineItems/0", "s1/LineItems/1", "s2/LineItems/0"
    )


def test_g1_without_gst_takes_each_lines_tax_off() -> None:
    sums, _ = bas.tally(parse_xero(body(*SALES_AND_PURCHASES)), START, END, mappings(), False)
    assert sums["G1"].exact == Decimal("2050.40")
    assert sums["1A"].exact == Decimal("200.00")


def test_a_coding_override_flags_the_labels_it_affects_and_is_counted_as_coded() -> None:
    sums, _ = bas.tally(parse_xero(body(*SALES_AND_PURCHASES)), START, END, mappings(), True)
    assert [x.locator for x in sums["1B"].miscoded] == refs("s2/LineItems/0")
    assert sums["G1"].miscoded == sums["1A"].miscoded == []
    # Coded INPUTTAXED on an INPUT account: left out of 1B, but 1B is flagged for it.
    under = txn("s9", "2026-07-10", "SPEND", item("310", "INPUTTAXED", 330, 0))
    sums, _ = bas.tally(parse_xero(body(under)), START, END, mappings(), True)
    assert (sums["1B"].exact, sums["1B"].lineage) == (Decimal("0.00"), [])
    assert [x.locator for x in sums["1B"].miscoded] == refs("s9/LineItems/0")


NOT_IN_THE_CHART = (
    txn("u1", "2026-07-11", "RECEIVE", item("205", "OUTPUT", 330, 30)),
    txn("u2", "2026-07-12", "SPEND", item("469", "INPUT", 110, 10), item("310", "INPUT", 11, 1)),
    txn("u3", "2026-07-13", "SPEND", item(None, "INPUT", 55, 5)),
    txn("u4", "2026-07-14", "RECEIVE", item("206", "EXEMPTOUTPUT", 70, 0)),
    txn("u5", "2026-07-15", "SPEND", item("469", "BASEXCLUDED", 900, 0)),
    txn("u6", "2026-10-01", "SPEND", item("469", "INPUT", 110, 10)),
)


def test_a_line_whose_account_is_not_in_the_chart_is_counted_and_flags_the_labels_it_is_counted_in() -> None:
    """ISS-0039: also a line that names no account; not a line no label counts, or of another period."""
    alone, _ = bas.tally(parse_xero(body(*SALES_AND_PURCHASES)), START, END, mappings(), True)
    assert all(t.unchecked == [] for t in alone.values())
    xero = parse_xero(body(*SALES_AND_PURCHASES, *NOT_IN_THE_CHART))
    sums, gaps = bas.tally(xero, START, END, mappings(), True)
    assert gaps == []
    assert {f: [x.locator for x in t.unchecked] for f, t in sums.items()} == {
        "G1": refs("u1/LineItems/0", "u4/LineItems/0"),
        "1A": refs("u1/LineItems/0"),
        "1B": refs("u2/LineItems/0", "u3/LineItems/0"),
    }
    # Counted as coded: G1 + 330 + 70, 1A + 30, 1B + 10 + 1 + 5; and never called miscoded.
    assert {f: sums[f].exact - alone[f].exact for f in sums} == {
        "G1": Decimal("400.00"),
        "1A": Decimal("30.00"),
        "1B": Decimal("16.00"),
    }
    assert all(set(t.unchecked) <= set(t.lineage) for t in sums.values())
    assert {f: t.miscoded for f, t in sums.items()} == {f: t.miscoded for f, t in alone.items()}


@pytest.mark.parametrize(
    ("extra", "gap"),
    [
        (
            txn("x", "2026-08-01", "RECEIVE", item("200", "EXEMPTEXPORT", 10, 0)),
            "mapping.xero:RECEIVE/EXEMPTEXPORT",
        ),
        (txn("x", "2026-08-01", "RECEIVE", item("310", "INPUT", 10, 1)), "mapping.xero:RECEIVE/INPUT"),
        (txn("x", "2026-08-01", "SPEND", item("200", "OUTPUT", 10, 1)), "mapping.xero:SPEND/OUTPUT"),
        (txn("x", "2026-08-01", "RECEIVE", item("200", None, 10, 0)), "mapping.xero:RECEIVE/(none)"),
        (
            txn("x", "2026-08-01", "RECEIVE-OVERPAYMENT", item("200", "OUTPUT", 10, 1)),
            "mapping.xero:RECEIVE-OVERPAYMENT/OUTPUT",
        ),
        (
            txn("x", "2026-08-01", "RECEIVE", item("200", "OUTPUT", 11, 1), currency="NZD"),
            "mapping.xero:CurrencyCode/NZD",
        ),
        (
            txn("x", "2026-08-01", "SPEND", item("310", "INPUT", 11, 1), account={"AccountID": "acc-2"}),
            "mapping.xero:BankAccount/other",
        ),
        (
            txn("x", "2026-08-01", "RECEIVE", item("200", "OUTPUT", 11, 1), amounts="Unheard"),
            "mapping.xero:LineAmountTypes/Unheard",
        ),
    ],
)
def test_what_the_mapping_does_not_cover_is_a_gap_never_a_guess(extra: dict[str, Any], gap: str) -> None:
    _, gaps = bas.tally(parse_xero(body(*SALES_AND_PURCHASES, extra)), START, END, mappings(), True)
    assert gaps == [gap]


@pytest.mark.parametrize(
    ("extra", "gap"),
    [
        (txn("x", "2026-08-01", "RECEIVE", item("200", "A\0B", 10, 0)), "mapping.xero:RECEIVE/A\ufffdB"),
        (
            txn("x", "2026-08-01", "RECEIVE\0", item("200", "INPUT", 10, 1)),
            "mapping.xero:RECEIVE\ufffd/INPUT",
        ),
        (
            txn("x", "2026-08-01", "RECEIVE", item("200", "OUTPUT", 11, 1), currency="AU\0"),
            "mapping.xero:CurrencyCode/AU\ufffd",
        ),
        (
            txn("x", "2026-08-01", "RECEIVE", item("200", "OUTPUT", 11, 1), amounts="\0"),
            "mapping.xero:LineAmountTypes/\ufffd",
        ),
    ],
)
def test_a_gap_is_named_without_the_nul_that_xero_sent(extra: dict[str, Any], gap: str) -> None:
    """``missing`` gets into the audit log for good, where a NUL breaks every query by hand on PostgreSQL (ISS-0127)."""
    _, gaps = bas.tally(parse_xero(body(*SALES_AND_PURCHASES, extra)), START, END, mappings(), True)
    assert gaps == [gap]


def test_lines_outside_the_period_are_not_read() -> None:
    late = txn("x", "2026-10-01", "RECEIVE", item("200", "EXEMPTEXPORT", 10, 0), currency="NZD")
    elsewhere = txn("y", "2026-06-30", "SPEND", item("310", "INPUT", 11, 1), account={"AccountID": "acc-2"})
    _, gaps = bas.tally(parse_xero(body(*SALES_AND_PURCHASES, late, elsewhere)), START, END, mappings(), True)
    assert gaps == []


# -- compute() ---------------------------------------------------------------------------------------


def request(
    factory: sessionmaker[Session],
    settings: Settings,
    profile: dict[str, Any] | None = None,
    start: date = START,
    end: date = END,
    pack: RulePack = PACK,
) -> drafting.DraftRequest:
    return drafting.DraftRequest(
        data=TenantReader(factory, "firm-a"),
        settings=settings,
        client=ClientFacts(id="c", jurisdiction="au", profile=PROFILE if profile is None else profile),
        form="BAS",
        period_start=start,
        period_end=end,
        pack=pack,
    )


@pytest.fixture
def xero(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """What the connector answers (a body, or an exception to raise); records the paths asked."""
    answer: list[Any] = [body(*SALES_AND_PURCHASES)]

    def get_json(self: Connector, path: str, *, timeout: float = 10.0) -> dict[str, Any]:
        answer.append(path)
        if isinstance(answer[0], Exception):
            raise answer[0]
        result: dict[str, Any] = answer[0]
        return result

    monkeypatch.setattr(Connector, "get_json", get_json)
    return answer


def figures(draft: drafting.FormDraft) -> dict[str, tuple[str, str | None, str | None]]:
    return {f.field: (f.status.value, f.amount, f.exact_amount) for f in draft.figures}


def test_compute_rounds_each_label_down_and_cites_its_rules(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    draft = bas.compute(request(factory, settings, {**PROFILE, "xero_organisation": "an org/x"}))
    assert xero[1:] == ["/organisations/an%20org%2Fx/bank-transactions"]
    assert draft.missing == ()
    assert figures(draft) == {
        "G1": ("computed", "2250.00", "2250.40"),
        "1A": ("computed", "200.00", "200.00"),
        "1B": ("computed", "32.00", "32.05"),
    }
    for fig in draft.figures:
        assert [(r.id, r.effective_from) for r in fig.rules] == [
            (LABEL_RULES[fig.field], date(2026, 7, 1)),
            (bas.WHOLE_DOLLARS, date(2026, 7, 1)),
        ]
    flags = {
        f.field: [(x.code.value, [r.locator for r in x.lineage]) for x in f.flags] for f in draft.figures
    }
    assert flags == {"G1": [], "1A": [], "1B": [("gst_coding_mismatch", refs("s2/LineItems/0"))]}
    assert {"G2", "G3", "G10", "G11"} <= set(draft.not_prepared)
    assert not {f.field for f in draft.figures} & set(draft.not_prepared)


def test_the_two_coding_flags_stand_side_by_side_each_with_its_own_lines(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    xero[0] = body(*SALES_AND_PURCHASES, *NOT_IN_THE_CHART)
    draft = bas.compute(request(factory, settings))
    assert draft.missing == ()
    flags = {
        f.field: [(x.code.value, [r.locator for r in x.lineage]) for x in f.flags] for f in draft.figures
    }
    assert flags == {
        "G1": [("gst_coding_unchecked", refs("u1/LineItems/0", "u4/LineItems/0"))],
        "1A": [("gst_coding_unchecked", refs("u1/LineItems/0"))],
        "1B": [
            ("gst_coding_mismatch", refs("s2/LineItems/0")),
            ("gst_coding_unchecked", refs("u2/LineItems/0", "u3/LineItems/0")),
        ],
    }
    messages = [x.message for f in draft.figures if f.field == "1B" for x in f.flags]
    assert [m.split()[0] for m in messages] == ["1", "2"]  # each counts its own lines
    assert "could not be checked" in messages[1]


def test_every_label_is_drafted_or_not_prepared_once() -> None:
    drafted = [label.field for label in bas.LABELS]
    assert len(set(bas.NOT_PREPARED)) == len(bas.NOT_PREPARED)
    assert set(drafted).isdisjoint(bas.NOT_PREPARED)


def test_g1_is_unknown_without_the_gst_inclusive_choice(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    for choice in ({}, {"bas_g1_includes_gst": "yes"}):
        draft = bas.compute(request(factory, settings, {"xero_organisation": "an-org", **choice}))
        assert draft.missing == ("profile.bas_g1_includes_gst",)
        assert figures(draft) == {
            "G1": ("unknown", None, None),
            "1A": ("computed", "200.00", "200.00"),
            "1B": ("computed", "32.00", "32.05"),
        }
        assert [r.id for r in draft.figures[0].rules] == [bas.LABEL_G1, bas.WHOLE_DOLLARS]


def test_no_organisation_is_unknown_without_asking_xero(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    draft = bas.compute(request(factory, settings, {"bas_g1_includes_gst": True, "xero_organisation": " "}))
    assert draft.missing == ("profile.xero_organisation",)
    assert {s for s, _, _ in figures(draft).values()} == {"unknown"}
    assert xero[1:] == []


@pytest.mark.parametrize(
    "answer",
    [httpx.ConnectError("refused"), ConnectorNotVerified("not the simulator"), {"simulated": True}],
)
def test_xero_that_cannot_be_read_is_unknown(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any], answer: Any
) -> None:
    xero[0] = answer
    draft = bas.compute(request(factory, settings))
    assert draft.missing == ("connector.xero",)
    assert all(f.amount is None and f.status is FigureStatus.UNKNOWN for f in draft.figures)


def test_an_organisation_with_several_bank_accounts_is_unknown_even_when_one_is_named(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    # ISS-0016: xero_bank_account chooses what ledger_vs_feed reconciles; a BAS covers every account.
    several = body(*SALES_AND_PURCHASES)
    several["BankAccounts"] = [several.pop("BankAccount"), {"AccountID": "acc-2", "Code": "091"}]
    xero[0] = several
    draft = bas.compute(request(factory, settings, {**PROFILE, "xero_bank_account": "090"}))
    assert draft.missing == ("connector.xero",)
    assert {s for s, _, _ in figures(draft).values()} == {"unknown"}


def test_an_unmapped_line_makes_every_label_unknown(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    xero[0] = body(
        *SALES_AND_PURCHASES, txn("x", "2026-08-01", "RECEIVE", item("200", "EXEMPTEXPORT", 10, 0))
    )
    draft = bas.compute(request(factory, settings))
    assert draft.missing == ("mapping.xero:RECEIVE/EXEMPTEXPORT",)
    assert figures(draft) == {f: ("unknown", None, None) for f in ("G1", "1A", "1B")}
    assert all(len(f.rules) == 2 for f in draft.figures)


def test_a_negative_sum_is_unknown(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    xero[0] = body(txn("r", "2026-07-01", "SPEND", item("310", "INPUT", -11, -1)))
    draft = bas.compute(request(factory, settings))
    assert draft.missing == ("rule.au.gst.bas.whole_dollars:negative",)
    assert figures(draft)["1B"] == ("unknown", None, None)
    assert figures(draft)["1A"] == ("computed", "0.00", "0.00")


def test_a_period_no_rule_version_covers_is_unknown(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    draft = bas.compute(request(factory, settings, start=date(2026, 4, 1), end=date(2026, 6, 30)))
    assert set(draft.missing) == {f"rule.{r}" for r in (*LABEL_RULES.values(), bas.WHOLE_DOLLARS)}
    assert all(f.rules == () and f.amount is None for f in draft.figures)
    assert xero[1:] == []


NO_CHOICE = {"xero_organisation": "an-org"}
REFUND = body(txn("r", "2026-07-01", "SPEND", item("310", "INPUT", -11, -1)))  # 1B below zero
NEGATIVE = "rule.au.gst.bas.whole_dollars:negative"


@pytest.mark.parametrize(
    ("profile", "answer", "label", "missing"),
    [
        (PROFILE, body(*SALES_AND_PURCHASES), None, ()),
        (NO_CHOICE, body(*SALES_AND_PURCHASES), "G1", ("profile.bas_g1_includes_gst",)),
        ({}, None, "G1", ("profile.bas_g1_includes_gst", "profile.xero_organisation")),
        (PROFILE, httpx.ConnectError("refused"), "G1", ("connector.xero",)),
        (PROFILE, REFUND, "1B", (NEGATIVE,)),
        (NO_CHOICE, REFUND, "G1", ("profile.bas_g1_includes_gst", NEGATIVE)),
    ],
    ids=[
        "all-known",
        "no-choice",
        "nothing-on-record",
        "no-answer",
        "below-zero",
        "no-choice-and-below-zero",
    ],
)
def test_the_first_label_without_a_figure_says_why(
    factory: sessionmaker[Session],
    settings: Settings,
    xero: list[Any],
    profile: dict[str, Any],
    answer: Any,
    label: str | None,
    missing: tuple[str, ...],
) -> None:
    """ISS-0144. One flag for the BAS, with every reason."""
    xero[0] = answer
    draft = bas.compute(request(factory, settings, profile))
    assert draft.missing == missing
    flags = {f.field: f.flags for f in draft.figures if f.amount is None}
    others = {name: () for name in flags if name != label}
    assert flags == others | ({label: (drafted_without_figure("this BAS", missing),)} if label else {})
    assert all(
        x.code == "gst_coding_mismatch" for f in draft.figures if f.amount is not None for x in f.flags
    )


def with_versions(*versions: Rule) -> RulePack:
    """The Australia pack with each of ``versions`` replacing the version of the same id and
    effective_from, or added when the pack has none."""
    keys = {(v.id, v.effective_from) for v in versions}
    kept = tuple(r for r in PACK.rules if (r.id, r.effective_from) not in keys)
    return dataclasses.replace(PACK, rules=(*kept, *versions))


def label_version(rule_id: str) -> Rule:
    return PACK.active(rule_id, END, production=False)


def revalidated(rule: Rule, **changes: Any) -> Rule:
    """``rule`` with ``changes``, validated afresh by the schema (as a pack file would be)."""
    return Rule.model_validate({**rule.model_dump(), **changes})


def test_a_rule_version_without_a_mapping_is_unknown(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    """1B's version in effect has no computes: block, and neither has whole_dollars's (pack data
    only)."""
    pack = with_versions(
        revalidated(label_version(bas.LABEL_1B), computes=None),
        revalidated(label_version(bas.WHOLE_DOLLARS), computes=None),
    )
    draft = bas.compute(request(factory, settings, pack=pack))
    assert draft.missing == (
        "mapping.au.gst.bas.label_1b@2026-07-01",
        "mapping.au.gst.bas.whole_dollars@2026-07-01",
    )
    assert all(f.amount is None and len(f.rules) == 2 for f in draft.figures)
    assert xero[1:] == []


def test_a_label_version_without_a_block_is_unknown_not_an_older_mapping(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    """An older 1A version that has a block (G1's, so it would compute) is never used in place of
    the version in effect, which has none."""
    a1 = label_version(bas.LABEL_1A)
    older = revalidated(
        a1,
        effective_from=date(2026, 1, 1),
        effective_to=date(2026, 6, 30),
        computes=label_version(bas.LABEL_G1).computes,
    )
    pack = with_versions(revalidated(a1, computes=None), older)
    draft = bas.compute(request(factory, settings, pack=pack))
    assert draft.missing == ("mapping.au.gst.bas.label_1a@2026-07-01",)
    assert figures(draft) == {f: ("unknown", None, None) for f in ("G1", "1A", "1B")}
    assert {(r.id, r.effective_from) for f in draft.figures if f.field == "1A" for r in f.rules} == {
        (bas.LABEL_1A, date(2026, 7, 1)),
        (bas.WHOLE_DOLLARS, date(2026, 7, 1)),
    }
    assert xero[1:] == []


def test_a_label_block_of_another_kind_is_unknown(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    """The schema refuses an India kind in the au pack; were one to get through, it is no mapping."""
    wrong = label_version(bas.LABEL_1B).model_copy(
        update={"computes": schema.EligibleItc(kind="eligible_itc")}
    )
    draft = bas.compute(request(factory, settings, pack=with_versions(wrong)))
    assert draft.missing == ("mapping.au.gst.bas.label_1b@2026-07-01",)
    assert figures(draft) == {f: ("unknown", None, None) for f in ("G1", "1A", "1B")}
    assert xero[1:] == []


NOT_A_ROUND_BLOCK = (
    pytest.param(lambda v: revalidated(v, computes=None), id="no-block"),
    pytest.param(
        lambda v: revalidated(v, computes=label_version(bas.LABEL_1A).computes), id="xero_label-block"
    ),
    pytest.param(
        # The schema refuses an India kind in the au pack; were one to get through, it is no quantum.
        lambda v: v.model_copy(update={"computes": schema.EligibleItc(kind="eligible_itc")}),
        id="eligible_itc-block",
    ),
)


@pytest.mark.parametrize("change", NOT_A_ROUND_BLOCK)
def test_a_rounding_version_without_a_round_block_is_unknown(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any], change: Any
) -> None:
    """whole_dollars's version in effect has no block, or a block of another kind: every label is
    unknown with exactly its marker, still citing its label rule and whole_dollars@2026-07-01, never
    rounded with a quantum from anywhere else."""
    changed = change(label_version(bas.WHOLE_DOLLARS))
    assert not isinstance(changed.computes, schema.Round)
    draft = bas.compute(request(factory, settings, pack=with_versions(changed)))
    assert draft.missing == ("mapping.au.gst.bas.whole_dollars@2026-07-01",)
    assert figures(draft) == {f: ("unknown", None, None) for f in ("G1", "1A", "1B")}
    for fig in draft.figures:
        assert [(r.id, r.effective_from) for r in fig.rules] == [
            (LABEL_RULES[fig.field], date(2026, 7, 1)),
            (bas.WHOLE_DOLLARS, date(2026, 7, 1)),
        ]
    assert xero[1:] == []


def rounded_by(quantum: str) -> Rule:
    """whole_dollars's version in effect with its round block's quantum set to ``quantum``."""
    rounding = label_version(bas.WHOLE_DOLLARS)
    assert isinstance(rounding.computes, schema.Round)
    return revalidated(rounding, computes={**rounding.computes.model_dump(), "quantum": Decimal(quantum)})


@pytest.mark.parametrize(
    ("quantum", "shown"),
    [
        ("0.01", {"G1": "2250.40", "1A": "200.00", "1B": "32.05"}),
        ("1", {"G1": "2250.00", "1A": "200.00", "1B": "32.00"}),
        ("10", {"G1": "2250.00", "1A": "200.00", "1B": "30.00"}),
        ("100", {"G1": "2200.00", "1A": "200.00", "1B": "0.00"}),
    ],
)
def test_rounding_follows_the_round_block_of_the_version_in_effect(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any], quantum: str, shown: dict[str, str]
) -> None:
    """Each label is its exact sum rounded down to the block's quantum (the pack's is 1, so every
    case but quantum-1 differs from it); exact_amount keeps the cents and the cited rules are
    unchanged."""
    draft = bas.compute(request(factory, settings, pack=with_versions(rounded_by(quantum))))
    assert draft.missing == ()
    exact = {"G1": "2250.40", "1A": "200.00", "1B": "32.05"}
    assert figures(draft) == {f: ("computed", shown[f], exact[f]) for f in ("G1", "1A", "1B")}
    assert all(len(f.rules) == 2 for f in draft.figures)


def test_an_older_rounding_versions_block_is_never_used(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    """An older whole_dollars version's round block is never used in place of the version in
    effect: with none in effect the labels are unknown, and with one in effect its quantum wins."""
    current = label_version(bas.WHOLE_DOLLARS)
    older = revalidated(rounded_by("0.01"), effective_from=date(2026, 1, 1), effective_to=date(2026, 6, 30))
    without = bas.compute(
        request(factory, settings, pack=with_versions(revalidated(current, computes=None), older))
    )
    assert without.missing == ("mapping.au.gst.bas.whole_dollars@2026-07-01",)
    assert figures(without) == {f: ("unknown", None, None) for f in ("G1", "1A", "1B")}
    assert xero[1:] == []
    with_100 = bas.compute(request(factory, settings, pack=with_versions(rounded_by("100"), older)))
    assert with_100.missing == ()
    assert figures(with_100) == {
        "G1": ("computed", "2200.00", "2250.40"),
        "1A": ("computed", "200.00", "200.00"),
        "1B": ("computed", "0.00", "32.05"),
    }
    assert {r.effective_from for f in with_100.figures for r in f.rules} == {date(2026, 7, 1)}


def test_a_label_follows_the_block_of_the_version_in_effect(
    factory: sessionmaker[Session], settings: Settings, xero: list[Any]
) -> None:
    """1B with SPEND INPUTTAXED counted instead of left out: the s4 line (TaxAmount 0.00) joins its
    lineage, so the label is read from the block, not from code."""
    b1 = label_version(bas.LABEL_1B)
    assert isinstance(b1.computes, schema.XeroLabel)
    block = b1.computes.model_dump()
    moved = {"type": "SPEND", "tax_type": "INPUTTAXED"}
    block["counts"] = [*block["counts"], moved]
    block["leaves_out"] = [x for x in block["leaves_out"] if x != moved]
    before = bas.compute(request(factory, settings))
    after = bas.compute(request(factory, settings, pack=with_versions(revalidated(b1, computes=block))))
    (b1_before,) = [f for f in before.figures if f.field == "1B"]
    (b1_after,) = [f for f in after.figures if f.field == "1B"]
    s4 = ConnectorLine(connector=bas.XERO, locator="BankTransactions/s4/LineItems/0")
    assert s4 not in b1_before.lineage
    assert b1_after.lineage == (*b1_before.lineage, s4)


def test_the_unverified_connector_refuses_in_production(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    prod = make_settings(tmp_path, LODGR_MODE="production", LODGR_SECRET_KEY="k" * 64, LODGR_DOCUMENT_KEY="")
    with pytest.raises(ConnectorNotVerified):
        bas._read_xero(request(factory, prod), "an-org")


def test_the_agent_refuses_a_draft_whose_connector_refuses(
    factory: sessionmaker[Session], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuses(_request: drafting.DraftRequest) -> drafting.FormDraft:
        raise ConnectorNotVerified("not verified")

    monkeypatch.setitem(drafting.COMPUTATIONS, ("au", "BAS"), refuses)
    ctx = AgentContext(
        tenant_id="firm-a", task_id="t", settings=settings, data=TenantReader(factory, "firm-a")
    )
    payload = {
        "client_id": "a-au-client",
        "jurisdiction": "au",
        "form": "BAS",
        "period_start": "2026-07-01",
        "period_end": "2026-09-30",
    }
    monkeypatch.setattr(
        TenantReader, "client", lambda self, cid: ClientFacts(id=cid, jurisdiction="au", profile=PROFILE)
    )
    result = AGENTS["returns_prep"].handle(ctx, ReturnDraftRequested.model_validate(payload))
    assert result.outcome is Outcome.REFUSED and "content" not in result.data
    assert "verified" in result.summary


def test_bas_is_registered() -> None:
    assert drafting.COMPUTATIONS[("au", "BAS")] is bas.compute
