"""Unit tests for app.rules_engine. The gate requires 100% branch coverage of the package."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from app.rules_engine import (
    HolidayCalendar,
    HolidayCalendarGap,
    MissingProfileData,
    Obligation,
    PackError,
    PeriodError,
    Rule,
    RuleNotFound,
    RulePack,
    UnverifiedRule,
    load_pack,
    mistyped_facts,
)
from app.rules_engine.lint import lint, main
from app.rules_engine.obligation import fact_types, known_fact, same_value
from app.rules_engine.schema import Due, EligibleItc, Round, SalesRegisterRows, XeroLabel, XeroLine


def rule(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "in.gst.gstr3b.monthly.due",
        "jurisdiction": "in",
        "form": "GSTR-3B",
        "frequency": "monthly",
        "due": {"months_after_period_end": 1, "day": 20},
        "effective_from": "2017-07-01",
        "effective_to": None,
        "source": "https://www.cbic.gov.in/",
        "fixtures": "tests/rules/in/gstr3b_due.yaml",
    }
    base.update(overrides)
    return base


def write(packs: Path, name: str, data: Any, jurisdiction: str = "in") -> None:
    folder = packs / jurisdiction
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(yaml.safe_dump(data), encoding="utf-8")


def test_schema_accepts_example() -> None:
    r = Rule.model_validate(rule())
    assert not r.verified
    assert r.in_effect(date(2017, 7, 1)) and not r.in_effect(date(2017, 6, 30))


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "au.gst.x"},  # wrong jurisdiction prefix
        {"id": "IN.GST"},  # malformed id
        {"effective_to": "2017-01-01"},  # ends before it starts
        {"verified_on": "2026-01-01"},  # verified without a named human
        {"verified_by": "A. Partner (ICAI 123456)"},  # name without a date
        {"source": "http://www.cbic.gov.in/"},  # not https
        {"fixtures": "app/x.yaml"},  # fixture outside tests/
        {"surprise": 1},  # unknown field
    ],
)
def test_schema_rejects(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Rule.model_validate(rule(**bad))


def test_load_and_query(tmp_path: Path) -> None:
    write(tmp_path, "v1.yaml", rule(effective_to="2024-12-31"))
    write(
        tmp_path,
        "v2.yaml",
        rule(
            effective_from="2025-01-01",
            due={"months_after_period_end": 1, "day": 22},
            verified_on="2026-11-01",
            verified_by="A. Partner (ICAI 123456)",
        ),
    )
    pack = load_pack(tmp_path, "in")
    assert len(pack.rules) == 2 and len(pack.version) == 64
    assert pack.active("in.gst.gstr3b.monthly.due", date(2020, 1, 1), production=False).due == {
        "months_after_period_end": 1,
        "day": 20,
    }
    assert pack.active("in.gst.gstr3b.monthly.due", date(2026, 1, 1), production=True).verified
    with pytest.raises(UnverifiedRule):
        pack.active("in.gst.gstr3b.monthly.due", date(2020, 1, 1), production=True)
    with pytest.raises(RuleNotFound):
        pack.active("in.gst.gstr3b.monthly.due", date(2017, 1, 1), production=False)
    with pytest.raises(RuleNotFound):
        pack.active("in.other.rule", date(2020, 1, 1), production=False)
    assert len(pack.in_effect(date(2020, 1, 1), production=False)) == 1
    assert pack.in_effect(date(2020, 1, 1), production=True) == []


def test_version_changes_with_content(tmp_path: Path) -> None:
    write(tmp_path, "r.yaml", rule())
    before = load_pack(tmp_path, "in").version
    write(tmp_path, "r.yaml", rule(due={"months_after_period_end": 1, "day": 21}))
    assert load_pack(tmp_path, "in").version != before


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"a.yaml": rule(), "b.yaml": rule(effective_from="2020-01-01")}, "overlap"),
        ({"a.yaml": rule(effective_to="2021-01-01"), "b.yaml": rule(effective_from="2020-01-01")}, "overlap"),
        ({"a.yaml": rule(id="au.x.y", jurisdiction="au")}, "jurisdiction"),
        ({"a.yaml": "id: [unclosed"}, "a.yaml"),
        ({"a.yaml": rule(form="")}, "a.yaml"),
    ],
)
def test_bad_packs_are_refused(tmp_path: Path, files: dict[str, Any], message: str) -> None:
    for name, data in files.items():
        folder = tmp_path / "in"
        folder.mkdir(exist_ok=True)
        text = data if isinstance(data, str) else yaml.safe_dump(data)
        (folder / name).write_text(text, encoding="utf-8")
    with pytest.raises(PackError, match=message):
        load_pack(tmp_path, "in")


@pytest.mark.parametrize("jurisdiction", ["in", "au"])
def test_a_pack_is_the_same_with_either_yaml_loader(
    monkeypatch: pytest.MonkeyPatch, jurisdiction: str
) -> None:
    """Every value of the real packs, with its type. Not every PyYAML comes with libyaml (ISS-0097)."""
    loaders: list[str] = []
    load = yaml.load

    def watched(raw: bytes, Loader: Any) -> Any:
        loaders.append(Loader.__name__)
        return load(raw, Loader=Loader)

    monkeypatch.setattr(yaml, "load", watched)
    packs = Path(__file__).parents[1] / "packs"
    pack = load_pack(packs, jurisdiction)
    monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    assert repr(load_pack(packs, jurisdiction)) == repr(pack)
    files = len(pack.rules) + len(pack.calendars)
    fast = "CSafeLoader" if yaml.__with_libyaml__ else "SafeLoader"
    assert files > 10 and loaders == [fast] * files + ["SafeLoader"] * files


@pytest.mark.parametrize("libyaml", [True, False], ids=["libyaml", "without"])
@pytest.mark.parametrize(
    "raw",
    [
        *(b"id: [unclosed", b"id: a\n---\nid: b\n", b"id: *nothing\n", b"id: \x07\n", b"id: \xff\n"),
        *(b"id: !unknown a\n", b"id: !!python/object/apply:os.getcwd []\n"),  # no file makes an object
    ],
)
def test_a_broken_file_is_refused_by_either_yaml_loader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: bytes, libyaml: bool
) -> None:
    if not libyaml:
        monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    (tmp_path / "in").mkdir()
    (tmp_path / "in/a.yaml").write_bytes(raw)
    with pytest.raises(PackError, match=r"^in/a\.yaml: ") as refused:
        load_pack(tmp_path, "in")
    assert isinstance(refused.value.__cause__, yaml.YAMLError)


def test_missing_pack_dir(tmp_path: Path) -> None:
    with pytest.raises(PackError, match="not found"):
        load_pack(tmp_path, "au")


def test_lint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    packs = tmp_path / "packs"
    write(packs, "r.yaml", rule())
    (packs / "au").mkdir()
    problems = lint(tmp_path, production=True)
    assert any("fixture" in p for p in problems) and any("not verified" in p for p in problems)

    fixture = tmp_path / "tests/rules/in/gstr3b_due.yaml"
    fixture.parent.mkdir(parents=True)
    fixture.write_text("cases: []\n", encoding="utf-8")
    assert lint(tmp_path, production=False) == []

    write(packs, "broken.yaml", "id: [", "au")
    assert any("broken.yaml" in p for p in lint(tmp_path, production=False))

    monkeypatch.setattr("app.rules_engine.lint.ROOT", tmp_path)
    assert main([]) == 1
    (packs / "au" / "broken.yaml").unlink()
    assert main([]) == 0
    assert "rules-check: ok" in capsys.readouterr().out


# --- obligation(): due dates, applies_if, holiday calendars -----------------------------------


def holidays(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "jurisdiction": "au",
        "covers_from": "2026-07-01",
        "covers_to": "2026-12-31",
        "holidays": {"2026-08-03": {"name": "Picnic Day", "regions": ["NT"]}},
        "source": "https://www.example.gov.au/holidays",
    }
    base.update(overrides)
    return base


def au_rule(**overrides: Any) -> dict[str, Any]:
    return rule(**{"id": "au.x.due", "jurisdiction": "au", "effective_from": "2025-07-01", **overrides})


def au_pack(tmp_path: Path, *rules: dict[str, Any], calendars: tuple[dict[str, Any], ...] = ()) -> RulePack:
    for i, data in enumerate(rules):
        write(tmp_path, f"r{i}.yaml", data, "au")
    for i, data in enumerate(calendars):
        write(tmp_path, f"c{i}.yaml", data, "au/calendars")
    return load_pack(tmp_path, "au")


def due_on(pack: RulePack, start: str, end: str, **kwargs: Any) -> date | None:
    found = pack.obligation(
        "au.x.due", period_start=date.fromisoformat(start), period_end=date.fromisoformat(end), **kwargs
    )
    return None if found is None else found.due_date


@pytest.mark.parametrize(
    "due",
    [
        {"day_of_following_month": 20},  # undocumented key
        {"months_after_period_end": 1},  # day missing
        {"day": 20},  # months_after_period_end missing
        {"months_after_period_end": 1, "day": 20, "fixed_dates": {"2026-06-30": "2026-08-25"}},
        {"exceptions": [{"period_end_month": 3, "months_after_period_end": 1, "day": 30}]},
        {"fixed_dates": {"2026-06-30": "2026-08-25"}, "days_after_event": 0},  # offset without event
        {"event": "payday"},  # event without offset
        {"event": "payday", "days_after_event": 0, "business_days_after_event": 7},
        {"months_after_period_end": 1, "day": 32},
        {"months_after_period_end": 1, "day": 20, "weekend_roll": "previous_day"},
    ],
)
def test_schema_rejects_bad_due(due: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Rule.model_validate(rule(due=due))


@pytest.mark.parametrize(
    ("frequency", "due"),
    [
        ("monthly", {"event": "payday", "days_after_event": 0}),  # event keys on a period rule
        ("event", {"months_after_period_end": 1, "day": 20}),  # event rule without event
        ("annual", {"months_after_period_end": 1, "day": 20}),  # annual rule without year_end_month
        ("monthly", {"year_end_month": 3, "months_after_period_end": 1, "day": 20}),
    ],
)
def test_schema_rejects_due_that_does_not_fit_frequency(frequency: str, due: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="event rules only"):
        Rule.model_validate(rule(frequency=frequency, due=due))


def test_schema_accepts_rule_without_due() -> None:
    assert Rule.model_validate(rule(frequency="annual", due={})).due_spec.day is None


# --- computes: the structured mapping of a computation rule (ISS-0040) --------------------------

SALES_ROWS = "{kind: sales_register_rows, document_types: {Invoice: add}, supply_types: [Taxable]}"
SALE_LABEL = """
kind: xero_label
counts: [{type: RECEIVE, tax_type: OUTPUT}, {type: RECEIVE, tax_type: EXEMPTOUTPUT}]
leaves_out: [{type: RECEIVE, tax_type: BASEXCLUDED}]
value: sale
gst_added: {Inclusive: false, Exclusive: true}
"""
TAX_LABEL = "{kind: xero_label, counts: [{type: SPEND, tax_type: INPUT}], value: tax_amount}"
ROUND = "{kind: round, quantum: 1, direction: down}"  # au.gst.bas.whole_dollars (ISS-0046)


def computation(computes: str | None, jurisdiction: str = "in") -> dict[str, Any]:
    """A computation rule (no due block) whose ``computes`` is ``computes`` written as YAML."""
    data = rule(id=f"{jurisdiction}.x.figure", jurisdiction=jurisdiction, due={})
    if computes is not None:
        data["computes"] = yaml.safe_load(computes)
    return data


def xero(counts: str, rest: str = "value: tax_amount") -> dict[str, Any]:
    """An au computation rule with a ``xero_label`` block: ``counts`` and the other keys as YAML."""
    return computation(f"{{kind: xero_label, counts: {counts}, {rest}}}", "au")


def test_computation_rule_accepts_a_computes_block() -> None:
    rows = Rule.model_validate(computation(SALES_ROWS)).computes
    assert isinstance(rows, SalesRegisterRows)
    assert rows.document_types == {"Invoice": "add"} and rows.supply_types == ("Taxable",)

    itc = Rule.model_validate(computation("{kind: eligible_itc}")).computes
    assert isinstance(itc, EligibleItc)

    sale = Rule.model_validate(computation(SALE_LABEL, "au")).computes
    assert isinstance(sale, XeroLabel) and sale.value == "sale"
    assert sale.counts == (
        XeroLine(type="RECEIVE", tax_type="OUTPUT"),
        XeroLine(type="RECEIVE", tax_type="EXEMPTOUTPUT"),
    )
    assert sale.leaves_out == (XeroLine(type="RECEIVE", tax_type="BASEXCLUDED"),)
    assert sale.gst_added == {"Inclusive": False, "Exclusive": True}

    tax = Rule.model_validate(computation(TAX_LABEL, "au")).computes
    assert isinstance(tax, XeroLabel) and tax.leaves_out == () and tax.gst_added == {}


def test_computation_rule_accepts_a_round_block() -> None:
    """``round`` (ISS-0046): an au computation rule's rounding step, a power-of-ten quantum from a
    cent up, rounded down. The quantum is kept as written; bas.rounding_quantum normalises it."""
    whole = Rule.model_validate(computation(ROUND, "au")).computes
    assert isinstance(whole, Round)
    assert (whole.kind, whole.quantum, whole.direction) == ("round", Decimal(1), "down")
    for written, quantum in (("0.01", "0.01"), ("1.00", "1"), ("'10'", "10"), ("1e2", "100")):
        block = ROUND.replace("quantum: 1", f"quantum: {written}")
        rounded = Rule.model_validate(computation(block, "au")).computes
        assert isinstance(rounded, Round) and rounded.quantum == Decimal(quantum), written


def test_rules_without_computes_load_as_before() -> None:
    assert Rule.model_validate(computation(None)).computes is None
    assert Rule.model_validate(rule()).computes is None


ONE_INPUT = "[{type: SPEND, tax_type: INPUT}]"
ONE_OUTPUT = "[{type: RECEIVE, tax_type: OUTPUT}]"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (rule(computes=yaml.safe_load(SALES_ROWS)), "computation rules only"),  # a deadline rule
        (computation(SALES_ROWS, "au"), "for the 'in' pack"),
        (computation("{kind: eligible_itc}", "au"), "for the 'in' pack"),
        (computation(TAX_LABEL), "for the 'au' pack"),
        (computation("{kind: gstr3b_row}"), "does not match any of the expected tags"),
        (computation("{document_types: {Invoice: add}, supply_types: [Taxable]}"), "kind"),
        (computation("{kind: eligible_itc, rows: all}"), "Extra inputs"),
        # sales_register_rows
        (computation("{kind: sales_register_rows, document_types: {Invoice: add}}"), "supply_types"),
        (computation("{kind: sales_register_rows, supply_types: [Taxable]}"), "document_types"),
        (computation(SALES_ROWS.replace("[Taxable]", "[Taxed]")), "Taxable"),
        (computation(SALES_ROWS.replace("[Taxable]", "[]")), "at least 1"),
        (computation(SALES_ROWS.replace("[Taxable]", "[Taxable, Taxable]")), "more than once"),
        (computation(SALES_ROWS.replace("{Invoice: add}", "{}")), "at least 1"),
        (computation(SALES_ROWS.replace("{Invoice: add}", "[Invoice]")), "valid dictionary"),
        (computation(SALES_ROWS.replace("Invoice", "Invoices")), "Invoice"),
        (computation(SALES_ROWS.replace("add", "plus")), "add"),
        (computation(SALES_ROWS.replace("Invoice: add", "Invoice: add, Credit Note: add")), "credit note"),
        (computation(SALES_ROWS.replace("}, supply", ", Credit Note: add}, supply")), "credit note"),
        # xero_label
        (xero("[]"), "at least 1"),
        (computation("{kind: xero_label, value: tax_amount}", "au"), "counts"),
        (xero(ONE_INPUT, "leaves_out: []"), "value"),
        (xero("[{type: SPEND, tax_type: INPUTS}]"), "INPUT"),
        (xero("[{type: SPENT, tax_type: INPUT}]"), "SPEND"),
        (xero("[{type: SPEND}]"), "tax_type"),
        (xero("[{type: SPEND, tax_type: INPUT, rate: 10}]"), "Extra inputs"),
        (xero("[[SPEND, INPUT]]"), "valid dictionary"),
        (xero(f"[{ONE_INPUT[1:-1]}, {ONE_INPUT[1:-1]}]"), "more than once"),
        (
            xero(ONE_INPUT, f"leaves_out: [{ONE_OUTPUT[1:-1]}, {ONE_OUTPUT[1:-1]}], value: tax_amount"),
            "more than once",
        ),
        (xero(ONE_INPUT, f"leaves_out: {ONE_INPUT}, value: tax_amount"), "both counts and leaves_out"),
        (xero(ONE_INPUT, "value: gst"), "tax_amount"),
        (xero(ONE_OUTPUT, "value: sale"), "required for value sale"),
        (xero(ONE_INPUT, "value: tax_amount, gst_added: {Inclusive: false}"), "refused for value tax_amount"),
        (xero(ONE_OUTPUT, "value: sale, gst_added: {Exclusive: 'yes'}"), "valid boolean"),
        (xero(ONE_OUTPUT, "value: sale, gst_added: {Exclusive: 1}"), "valid boolean"),
        (xero(ONE_OUTPUT, "value: sale, gst_added: {Excluded: true}"), "Exclusive"),
        # round (ISS-0046)
        (rule(jurisdiction="au", id="au.x.due", computes=yaml.safe_load(ROUND)), "computation rules only"),
        (computation(ROUND), "for the 'au' pack"),
        (computation(ROUND.replace("}", ", places: 0}"), "au"), "Extra inputs"),
        (computation("{kind: round, direction: down}", "au"), "quantum"),
        (computation("{kind: round, quantum: 1}", "au"), "direction"),
        (computation(ROUND.replace("quantum: 1", "quantum: 0"), "au"), "greater than or equal to 0.01"),
        (computation(ROUND.replace("quantum: 1", "quantum: -1"), "au"), "greater than or equal to 0.01"),
        (computation(ROUND.replace("quantum: 1", "quantum: 0.001"), "au"), "greater than or equal to 0.01"),
        (computation(ROUND.replace("quantum: 1", "quantum: 5"), "au"), "power of ten"),
        (computation(ROUND.replace("quantum: 1", "quantum: 0.25"), "au"), "power of ten"),
        (computation(ROUND.replace("quantum: 1", "quantum: .inf"), "au"), "finite"),
        (computation(ROUND.replace("quantum: 1", "quantum: true"), "au"), "Decimal input"),
        (computation(ROUND.replace("quantum: 1", "quantum: whole"), "au"), "valid decimal"),
        (computation(ROUND.replace("down", "up"), "au"), "'down'"),
        (computation(ROUND.replace("down", "half_up"), "au"), "'down'"),
    ],
)
def test_computes_block_is_refused(data: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Rule.model_validate(data)


def test_a_computes_typo_fails_the_pack_check(tmp_path: Path) -> None:
    fixture = tmp_path / "tests/rules/in/gstr3b_due.yaml"
    fixture.parent.mkdir(parents=True)
    fixture.write_text("cases: []\n", encoding="utf-8")
    packs = tmp_path / "packs"
    write(packs, "row.yaml", computation(SALES_ROWS))
    (packs / "au").mkdir()
    assert lint(tmp_path, production=False) == []
    assert isinstance(load_pack(packs, "in").rules[0].computes, SalesRegisterRows)

    write(packs, "row.yaml", computation(SALES_ROWS.replace("Taxable", "Taxble")))
    assert any("row.yaml" in p and "supply_types" in p for p in lint(tmp_path, production=False))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"covers_to": "2026-06-30"}, "before covers_from"),
        ({"holidays": {"2027-01-01": {"name": "New Year's Day", "regions": ["NSW"]}}}, "outside"),
        ({"verified_on": "2026-11-01"}, "set together"),
        ({"holidays": {"2026-08-03": {"name": "Picnic Day", "regions": []}}}, "at least 1"),
    ],
)
def test_holiday_calendar_schema_rejects(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        HolidayCalendar.model_validate(holidays(**overrides))


def test_period_rules(tmp_path: Path) -> None:
    pack = au_pack(
        tmp_path,
        au_rule(
            frequency="quarterly",
            due={
                "months_after_period_end": 1,
                "day": 28,
                "exceptions": [{"period_end_month": 12, "months_after_period_end": 2, "day": 28}],
                "weekend_roll": "next_business_day",
            },
        ),
    )
    assert due_on(pack, "2026-07-01", "2026-09-30") == date(2026, 10, 28)  # Wednesday
    assert due_on(pack, "2027-10-01", "2027-12-31") == date(2028, 2, 28)  # exception, Monday
    assert due_on(pack, "2028-07-01", "2028-09-30") == date(2028, 10, 30)  # Saturday -> Monday
    assert due_on(pack, "2029-04-01", "2029-06-30") == date(2029, 7, 30)  # Saturday 28 -> Monday 30
    assert due_on(pack, "2026-01-01", "2026-03-31") == date(2026, 4, 28)
    found = pack.obligation("au.x.due", period_start=date(2026, 7, 1), period_end=date(2026, 9, 30))
    assert found == Obligation(
        rule_id="au.x.due",
        form="GSTR-3B",
        due_date=date(2026, 10, 28),
        effective_from=date(2025, 7, 1),
        replaces=None,
        source="https://www.cbic.gov.in/",
        verified=False,
    )
    with pytest.raises(RuleNotFound):
        due_on(pack, "2025-01-01", "2025-03-31")


def test_weekend_roll_moves_sunday_and_only_when_set(tmp_path: Path) -> None:
    rolled = au_pack(
        tmp_path / "a",
        au_rule(due={"months_after_period_end": 1, "day": 21, "weekend_roll": "next_business_day"}),
    )
    plain = au_pack(tmp_path / "b", au_rule(due={"months_after_period_end": 1, "day": 21}))
    assert due_on(rolled, "2027-02-01", "2027-02-28") == date(2027, 3, 22)  # Sunday -> Monday
    assert due_on(plain, "2027-02-01", "2027-02-28") == date(2027, 3, 21)


def test_annual_period_months_and_fixed_dates(tmp_path: Path) -> None:
    pack = au_pack(
        tmp_path,
        au_rule(
            id="au.annual.due",
            frequency="annual",
            due={"year_end_month": 6, "months_after_period_end": 4, "day": 31},
        ),
        au_rule(id="au.pmt.due", due={"months_after_period_end": 1, "day": 25, "period_months": [1, 2]}),
        au_rule(
            id="au.fixed.due",
            frequency="quarterly",
            due={"fixed_dates": {"2026-09-30": "2026-11-25"}, "replaces": "au.x.due"},
        ),
    )
    annual = pack.obligation("au.annual.due", period_start=date(2025, 7, 1), period_end=date(2026, 6, 30))
    assert annual is not None and annual.due_date == date(2026, 10, 31)
    pmt = pack.obligation("au.pmt.due", period_start=date(2027, 2, 1), period_end=date(2027, 2, 28))
    assert pmt is not None and pmt.due_date == date(2027, 3, 25)
    assert pack.obligation("au.pmt.due", period_start=date(2027, 3, 1), period_end=date(2027, 3, 31)) is None
    fixed = pack.obligation("au.fixed.due", period_start=date(2026, 7, 1), period_end=date(2026, 9, 30))
    assert fixed is not None and fixed.due_date == date(2026, 11, 25) and fixed.replaces == "au.x.due"
    assert (
        pack.obligation("au.fixed.due", period_start=date(2026, 10, 1), period_end=date(2026, 12, 31)) is None
    )


@pytest.mark.parametrize(
    ("frequency", "start", "end"),
    [
        ("monthly", "2026-09-02", "2026-09-30"),  # does not start on the 1st
        ("monthly", "2026-09-01", "2026-10-31"),  # two months
        ("quarterly", "2026-08-01", "2026-10-31"),  # not a calendar quarter
        ("annual", "2025-04-01", "2026-03-31"),  # year ends in March, rule says June
        ("half_yearly", "2026-01-01", "2026-06-30"),  # no pinned period
    ],
)
def test_periods_that_do_not_fit_are_refused(tmp_path: Path, frequency: str, start: str, end: str) -> None:
    due: dict[str, Any] = {"months_after_period_end": 1, "day": 20}
    if frequency == "annual":
        due["year_end_month"] = 6
    pack = au_pack(tmp_path, au_rule(frequency=frequency, due=due))
    with pytest.raises(PeriodError, match="period"):
        due_on(pack, start, end)


def test_bad_calls_and_rules_without_due_are_refused(tmp_path: Path) -> None:
    pack = au_pack(
        tmp_path,
        au_rule(due={}),
        au_rule(id="au.day31.due", due={"months_after_period_end": 1, "day": 31}),
        au_rule(id="au.event.due", frequency="event", due={"event": "payday", "days_after_event": 0}),
        au_rule(id="au.event_nodue.due", frequency="event", due={}),
    )
    with pytest.raises(PeriodError, match="no period due date"):
        due_on(pack, "2026-09-01", "2026-09-30")
    with pytest.raises(PeriodError, match="does not exist"):
        pack.obligation("au.day31.due", period_start=date(2026, 8, 1), period_end=date(2026, 8, 31))
    with pytest.raises(PeriodError, match="either"):
        pack.obligation("au.x.due")
    with pytest.raises(PeriodError, match="either"):
        pack.obligation("au.event.due", event_date=date(2026, 9, 1), period_end=date(2026, 9, 30))
    with pytest.raises(PeriodError, match="pass event_date"):
        pack.obligation("au.event.due", period_start=date(2026, 9, 1), period_end=date(2026, 9, 30))
    with pytest.raises(PeriodError, match="pass period_start"):
        pack.obligation("au.x.due", event_date=date(2026, 9, 1))
    with pytest.raises(PeriodError, match="no event due date"):
        pack.obligation("au.event_nodue.due", event_date=date(2026, 9, 1))
    with pytest.raises(UnverifiedRule):
        due_on(pack, "2026-09-01", "2026-09-30", production=True)


def test_applies_if(tmp_path: Path) -> None:
    pack = au_pack(
        tmp_path,
        au_rule(applies_if={"gst_registered": True, "state": ["NSW", "VIC"], "cycle": "monthly"}),
    )
    full = {"gst_registered": True, "state": "VIC", "cycle": "monthly"}
    assert due_on(pack, "2026-09-01", "2026-09-30", profile=full) == date(2026, 10, 20)
    assert due_on(pack, "2026-09-01", "2026-09-30") == date(2026, 10, 20)  # profile=None skips it
    assert due_on(pack, "2026-09-01", "2026-09-30", profile={**full, "state": "QLD"}) is None
    assert due_on(pack, "2026-09-01", "2026-09-30", profile={**full, "cycle": "quarterly"}) is None
    # a mismatch beats missing facts, wherever the mismatch is
    assert due_on(pack, "2026-09-01", "2026-09-30", profile={"cycle": "quarterly"}) is None
    with pytest.raises(MissingProfileData) as missing:
        due_on(pack, "2026-09-01", "2026-09-30", profile={"gst_registered": True, "cycle": None})
    assert sorted(missing.value.fields) == ["cycle", "state"]
    assert "au.x.due" in str(missing.value)


def test_fact_types_come_from_applies_if_values_and_list_items() -> None:
    rules = [
        Rule.model_validate(rule(applies_if={"gst_registered": True, "state": ["NSW", "VIC"]})),
        Rule.model_validate(rule(applies_if={"gst_registered": False, "employees": 0, "band": [1, "large"]})),
        Rule.model_validate(rule()),  # no applies_if: types nothing
    ]
    assert fact_types(rules) == {
        "gst_registered": frozenset({bool}),
        "state": frozenset({str}),
        "employees": frozenset({int}),
        "band": frozenset({int, str}),
    }
    assert fact_types([]) == {}


def test_mistyped_facts_are_exact_type_mismatches_on_compared_keys_only() -> None:
    rules = [Rule.model_validate(rule(applies_if={"gst_registered": True, "state": ["NSW"], "employees": 0}))]
    good = {"gst_registered": False, "state": "QLD", "employees": 3, "note": "free text", "other": ["x"]}
    assert mistyped_facts(rules, good) == {}
    assert mistyped_facts(rules, {"gst_registered": None, "state": None}) == {}  # null is unknown
    bad = {"gst_registered": "true", "state": ["NSW"], "employees": False, "note": True}
    assert mistyped_facts(rules, bad) == {
        "gst_registered": frozenset({bool}),
        "state": frozenset({str}),
        "employees": frozenset({int}),  # a boolean is not a number here
    }
    assert mistyped_facts(rules, {"gst_registered": 1}) == {"gst_registered": frozenset({bool})}


def test_known_fact_and_same_value_are_exact_on_type() -> None:
    assert known_fact(True, frozenset({bool}))
    assert not known_fact(None, frozenset({bool}))  # null is unknown
    assert not known_fact("true", frozenset({bool}))
    assert not known_fact(1, frozenset({bool}))  # a number is not a boolean
    assert not known_fact(True, frozenset({int}))  # a boolean is not a number
    assert not known_fact(["NSW"], frozenset({str}))  # a list is not one of its items
    assert same_value(True, True)
    assert not same_value(1, True)  # although 1 == True in Python
    assert not same_value(0, False)
    assert not same_value("monthly", "quarterly")


def test_stored_mistyped_fact_is_unknown_never_does_not_apply(tmp_path: Path) -> None:
    """ISS-0043: a value of a type no applies_if in the pack compares the key with is unknown,
    exactly like an absent or null one, wherever it was stored."""
    pack = au_pack(tmp_path, au_rule(applies_if={"gst_registered": True, "state": ["NSW", "VIC"]}))
    good = {"gst_registered": True, "state": "VIC"}
    assert due_on(pack, "2026-09-01", "2026-09-30", profile=good) == date(2026, 10, 20)
    for key, value in [
        ("gst_registered", "true"),  # stored as a string before the PUT check
        ("gst_registered", 1),  # used to apply, because 1 == True
        ("gst_registered", 0),  # used to not apply, because 0 == False
        ("gst_registered", None),
        ("state", ["VIC"]),  # a list where the pack compares one string
        ("state", {"name": "VIC"}),
    ]:
        with pytest.raises(MissingProfileData) as missing:
            due_on(pack, "2026-09-01", "2026-09-30", profile={**good, key: value})
        assert missing.value.fields == (key,)
    # a known mismatching value still means the rule does not apply, even beside a mistyped one
    assert (
        due_on(pack, "2026-09-01", "2026-09-30", profile={"gst_registered": "true", "state": "QLD"}) is None
    )
    assert due_on(pack, "2026-09-01", "2026-09-30", profile={"gst_registered": False, "state": 7}) is None
    # keys no applies_if reads are not typed and never reported
    odd = {**good, "note": 1, "lodged": "x", "extra": None}
    assert due_on(pack, "2026-09-01", "2026-09-30", profile=odd) == date(2026, 10, 20)


def test_fact_types_span_the_whole_pack_not_one_rule(tmp_path: Path) -> None:
    pack = au_pack(
        tmp_path,
        au_rule(applies_if={"band": True}),
        au_rule(id="au.y.due", applies_if={"band": ["small", 1]}),
        au_rule(
            id="au.x.due", effective_from="2024-07-01", effective_to="2025-06-30", applies_if={"cycle": "m"}
        ),
    )
    assert pack.fact_types == {"band": frozenset({bool, str, int}), "cycle": frozenset({str})}
    # "small" and 1 are of types the pack compares "band" with, so they are known mismatches for
    # the rule that wants true (1 does not equal true), not unknowns
    assert due_on(pack, "2026-09-01", "2026-09-30", profile={"band": "small"}) is None
    assert due_on(pack, "2026-09-01", "2026-09-30", profile={"band": 1}) is None
    assert due_on(pack, "2026-09-01", "2026-09-30", profile={"band": True}) == date(2026, 10, 20)
    with pytest.raises(MissingProfileData):
        due_on(pack, "2026-09-01", "2026-09-30", profile={"band": 1.5})
    sept = {"period_start": date(2026, 9, 1), "period_end": date(2026, 9, 30)}
    assert pack.obligation("au.y.due", **sept, profile={"band": 1}) is not None
    assert pack.obligation("au.y.due", **sept, profile={"band": True}) is None


def test_event_rules_count_calendar_and_business_days(tmp_path: Path) -> None:
    pack = au_pack(
        tmp_path,
        au_rule(id="au.stp.due", frequency="event", due={"event": "payday", "days_after_event": 0}),
        au_rule(
            id="au.super.due",
            frequency="event",
            due={"event": "qe_day", "business_days_after_event": 7},
            verified_on="2026-11-01",
            verified_by="A. Partner (CPA 123456)",
        ),
        calendars=(holidays(),),  # not verified
    )
    stp = pack.obligation("au.stp.due", event_date=date(2026, 11, 27))
    assert stp is not None and stp.due_date == date(2026, 11, 27)

    def business(day: date, *, production: bool = False) -> Obligation | None:
        return pack.obligation("au.super.due", event_date=day, production=production)

    # Thursday 30 July 2026 -> Tuesday 11 August: two weekends and Monday 3 August skipped
    super_ = business(date(2026, 7, 30))
    assert super_ is not None and super_.due_date == date(2026, 8, 11) and not super_.verified
    later = business(date(2026, 12, 10))
    assert later is not None and later.due_date == date(2026, 12, 21)
    with pytest.raises(HolidayCalendarGap, match="2027-01-01"):
        business(date(2026, 12, 24))  # the count runs past covers_to: unknown, not assumed open
    with pytest.raises(UnverifiedRule, match="calendar"):
        business(date(2026, 7, 30), production=True)


def test_verified_calendar_keeps_obligation_verified(tmp_path: Path) -> None:
    signed = {"verified_on": "2026-11-01", "verified_by": "A. Partner (CPA 123456)"}
    pack = au_pack(
        tmp_path,
        au_rule(
            id="au.super.due",
            frequency="event",
            due={"event": "qe_day", "business_days_after_event": 1},
            **signed,
        ),
        calendars=(
            holidays(**signed),
            holidays(covers_from="2027-01-01", covers_to="2027-12-31", holidays={}),
        ),
    )
    found = pack.obligation("au.super.due", event_date=date(2026, 7, 31), production=True)  # Friday
    assert found is not None and found.due_date == date(2026, 8, 4) and found.verified  # Monday is a holiday
    assert len(pack.calendars) == 2


def test_no_calendar_means_business_days_are_unknown(tmp_path: Path) -> None:
    pack = au_pack(
        tmp_path, au_rule(frequency="event", due={"event": "qe_day", "business_days_after_event": 7})
    )
    with pytest.raises(HolidayCalendarGap):
        pack.obligation("au.x.due", event_date=date(2026, 9, 3))


@pytest.mark.parametrize(
    ("calendars", "message"),
    [
        ((holidays(), holidays(covers_from="2026-12-31", covers_to="2027-06-30", holidays={})), "overlap"),
        ((holidays(jurisdiction="in"),), "jurisdiction"),
        ((holidays(surprise=1),), "c0.yaml"),
    ],
)
def test_bad_calendars_are_refused(
    tmp_path: Path, calendars: tuple[dict[str, Any], ...], message: str
) -> None:
    with pytest.raises(PackError, match=message):
        au_pack(tmp_path, au_rule(), calendars=calendars)


def test_calendar_changes_pack_version(tmp_path: Path) -> None:
    before = au_pack(tmp_path, au_rule(), calendars=(holidays(),)).version
    write(tmp_path, "c0.yaml", holidays(holidays={}), "au/calendars")
    assert load_pack(tmp_path, "au").version != before


# --- whatever is wrong in a file, its name is said (ISS-0155) -----------------------------------


@pytest.mark.parametrize("libyaml", [True, False], ids=["libyaml", "without"])
def test_a_date_that_cannot_be_names_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, libyaml: bool
) -> None:
    """One of the real files has it. YAML makes a date of it by itself, and that ends in an error that says neither
    where nor in which of the 45 files. ``make rules-check`` names it, and goes on to the other country."""
    if not libyaml:
        monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    shutil.copytree(Path(__file__).parents[1] / "packs", tmp_path / "packs")
    file = tmp_path / "packs/in/gst/gstr3b_monthly.yaml"
    written = file.read_text(encoding="utf-8")
    file.write_text(written.replace("checked_on: 2026-11-30", "checked_on: 2026-13-45"), encoding="utf-8")
    fault = "in/gst/gstr3b_monthly.yaml: ValueError: month must be in 1..12"
    with pytest.raises(PackError) as refused:
        load_pack(tmp_path / "packs", "in")
    assert str(refused.value) == fault
    first, *others = lint(tmp_path, production=False)
    assert first == fault and others and all("fixture" in problem for problem in others)


HERE = "<here>"
MONTHLY = {
    "months_after_period_end": 1,
    "day": 20,
    "exceptions": [{"period_end_month": 3, "months_after_period_end": 1, "day": 30}],
    "period_months": [3, 6],
    "weekend_roll": "next_business_day",
    "replaces": "in.gst.other",
}
# Between them these files have every key that a file can have.
WHOLE_FILES: list[tuple[str, dict[str, Any]]] = [
    (
        "in/rule.yaml",
        rule(
            due=MONTHLY,
            title="t",
            threshold={"turnover": 1},
            applies_if={"gst_registered": True},
            effective_to="2030-01-01",
            source_excerpt="e",
            checked_on="2026-01-01",
            verified_on="2026-01-01",
            verified_by="A. Partner (ICAI 123456)",
            notes="n",
        ),
    ),
    ("in/rule.yaml", rule(frequency="once", due={"fixed_dates": {"2026-06-30": "2026-08-25"}})),
    ("in/rule.yaml", rule(frequency="event", due={"event": "payday", "days_after_event": 1})),
    ("in/rule.yaml", rule(frequency="event", due={"event": "payday", "business_days_after_event": 1})),
    (
        "in/rule.yaml",
        rule(frequency="annual", due={"year_end_month": 3, "months_after_period_end": 1, "day": 1}),
    ),
    ("in/rule.yaml", computation(SALES_ROWS)),
    ("au/rule.yaml", computation(SALE_LABEL, "au")),
    ("au/rule.yaml", computation(ROUND, "au")),
    (
        "au/calendars/days.yaml",
        holidays(
            title="t",
            source_excerpt="e",
            checked_on="2026-01-01",
            verified_on="2026-01-01",
            verified_by="A. Partner (CPA 123456)",
            notes="n",
        ),
    ),
]
NOWHERE = [  # what no field takes: YAML's own error, or one of Python's, each of another kind
    *("[unclosed", "2026-13-45", "0000-01-01", "2026-01-01 25:00:00", "9" * 5000, "0b_"),
    *("!!bool maybe", '!!int ""', "!!timestamp soon", "{a: " * 1100 + "1" + "}" * 1100),
]
ANYWHERE = [  # right in some field, wrong in most
    *("'1e1000000'", "9" * 4000, "-1", ".nan", ".inf", "null", "[2026-01-01, .nan]", "{.nan: 1}"),
    *("9999-12-31 23:59:59 -05:30", "!!binary YWJj", "&a [*a]", "{a: " * 200 + "1" + "}" * 200),
]


def _places(value: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], Any]]:
    """``value`` again and again, each time with ``HERE`` for one of the values or keys in it, and where that is."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield (*path, key, "key"), {HERE if k == key else k: v for k, v in value.items()}
            yield (*path, key), {**value, key: HERE}
            yield from ((at, {**value, key: inner}) for at, inner in _places(item, (*path, key)))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield (*path, i), [*value[:i], HERE, *value[i + 1 :]]
            yield from ((at, [*value[:i], inner, *value[i + 1 :]]) for at, inner in _places(item, (*path, i)))


@pytest.mark.parametrize("libyaml", [True, False], ids=["libyaml", "without"])
def test_a_fault_of_any_kind_at_any_place_names_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, libyaml: bool
) -> None:
    """Dates, numbers and nesting that cannot be, in the place of every value and every key. Each is refused with the
    name of the file, or it is right there and the pack is loaded: no other error gets out."""
    if not libyaml:
        monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    tried: set[Any] = set()
    wrong = []
    for name, whole in WHOLE_FILES:
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(yaml.safe_dump(whole), encoding="utf-8")
        assert load_pack(tmp_path, name[:2])
        for place, changed in _places(whole):
            if (name, place) in tried:
                continue
            tried.add((name, place))
            written = yaml.safe_dump(changed, default_flow_style=True, width=10_000)
            for fault in (*NOWHERE, *ANYWHERE):
                file.write_text(written.replace(HERE, fault), encoding="utf-8")
                try:
                    load_pack(tmp_path, name[:2])
                    said = "" if fault in ANYWHERE else "nothing"
                except Exception as exc:  # noqa: BLE001 - which one it is, is the question
                    named = isinstance(exc, PackError) and str(exc).startswith(f"{name}: ")
                    said = "" if named else repr(exc)[:80]
                if said:
                    wrong.append((name, place, fault[:30], said))
        file.unlink()
    assert wrong == []
    fields = {place[0] for _, place in tried}
    assert fields >= {*Rule.model_fields, *HolidayCalendar.model_fields}
    assert {place[1] for _, place in tried if place[0] == "due" and len(place) > 1} >= set(Due.model_fields)


def test_a_file_that_cannot_be_read_is_named(tmp_path: Path) -> None:
    """Such as a folder with the name of a file."""
    write(tmp_path, "rule.yaml", rule())
    (tmp_path / "in/old.yaml").mkdir()
    with pytest.raises(PackError, match=r"^in/old\.yaml: IsADirectoryError: "):
        load_pack(tmp_path, "in")


def test_files_that_do_not_go_together_are_both_named(tmp_path: Path) -> None:
    write(tmp_path, "new.yaml", rule(effective_from="2020-01-01"))
    write(tmp_path, "old.yaml", rule())
    with pytest.raises(PackError, match=r"^in/old\.yaml and in/new\.yaml: in\.gst\.gstr3b\.monthly\.due: "):
        load_pack(tmp_path, "in")
    write(tmp_path, "b.yaml", holidays(), "au/calendars")
    write(tmp_path, "a.yaml", holidays(covers_from="2026-12-31", holidays={}), "au/calendars")
    with pytest.raises(PackError, match=r"^au/calendars/b\.yaml and au/calendars/a\.yaml: holiday calendars"):
        load_pack(tmp_path, "au")


# --- nor is a folder passed over that cannot be read (ISS-0173) -----------------------------------


def test_which_files_a_pack_has_and_in_which_order(tmp_path: Path) -> None:
    """Its version depends on both, and every result records the version. A folder comes before what is named like it, a
    link to a file is that file, and what is no YAML does not count."""
    names = ["in/a/z.yml", "in/a-b/y.yaml", "in/a.yaml", "in/b/.hidden.yaml", "in/b/c/d.yaml"]
    for n, name in enumerate(reversed(names)):
        folder, _, file = name.rpartition("/")
        write(tmp_path, file, rule(id=f"in.gst.rule{n}"), folder)
    (tmp_path / "in/a.yaml").rename(tmp_path / "elsewhere")
    (tmp_path / "in/a.yaml").symlink_to(tmp_path / "elsewhere")
    (tmp_path / "in/empty").mkdir()
    for other in ("README.md", ".gitkeep", "c.YAML", "d.yaml~", "b/yaml"):
        (tmp_path / "in" / other).write_text("no rule")
    pack = load_pack(tmp_path, "in")
    content = b"".join(name.encode() + b"\0" + (tmp_path / name).read_bytes() + b"\0" for name in names)
    assert (len(pack.rules), pack.version) == (5, hashlib.sha256(content).hexdigest())


FOLDERS = ["in", "in/gst", "in/gst/tables"]


@pytest.mark.parametrize("name", FOLDERS)
def test_a_folder_that_cannot_be_listed_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Before, its rules were missing and nothing said so, and with them the deadlines of a client. What the system
    answers is put in its place here, because no folder is closed to root."""
    for folder in FOLDERS:
        write(tmp_path, "rule.yaml", rule(id=f"in.gst.rule{len(folder)}"), folder)
    assert len(load_pack(tmp_path, "in").rules) == 3
    closed = tmp_path / name

    def unless_closed(ask: Callable[..., Any]) -> Callable[..., Any]:
        def answer(path: Any = ".") -> Any:
            if Path(path) == closed:
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return ask(path)

        return answer

    monkeypatch.setattr(os, "listdir", unless_closed(os.listdir))
    monkeypatch.setattr(os, "scandir", unless_closed(os.scandir))
    with pytest.raises(PackError) as refused:
        load_pack(tmp_path, "in")
    assert str(refused.value) == f"{name}: PermissionError: [Errno 13] Permission denied: '{closed}'"


@pytest.mark.parametrize("mode", [0o000, 0o300, 0o400], ids=["closed", "not listed", "not entered"])
def test_a_pack_is_loaded_whole_or_not_at_all(tmp_path: Path, mode: int) -> None:
    """Each folder of the real packs in turn, and the one they are in. If it cannot be read, it is named. Root can."""
    packs = tmp_path / "packs"
    shutil.copytree(Path(__file__).parents[1] / "packs", packs)
    for country in ("in", "au"):
        whole = load_pack(packs, country)
        for folder in [packs, packs / country, *(f for f in (packs / country).rglob("*") if f.is_dir())]:
            name = country if folder == packs else folder.relative_to(packs).as_posix()
            folder.chmod(mode)
            try:
                assert load_pack(packs, country) == whole
            except PackError as exc:
                assert str(exc).startswith(name)
            finally:
                folder.chmod(0o755)


@pytest.mark.parametrize(
    ("link", "to"),
    [("in/gst", "elsewhere"), ("in/gst/again", "in"), ("in/b", "in/a"), ("in/rules.yaml", "in/a")],
    ids=["elsewhere", "in a circle", "the same rules twice", "named like a file"],
)
def test_a_link_to_a_folder_is_refused_and_not_followed(tmp_path: Path, link: str, to: str) -> None:
    """Passed over, it is the same as a folder that cannot be read."""
    write(tmp_path, "rule.yaml", rule(), "in/a")
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / link).parent.mkdir(exist_ok=True)
    (tmp_path / link).symlink_to(tmp_path / to)
    with pytest.raises(PackError) as refused:
        load_pack(tmp_path, "in")
    why = "a link to a folder is not followed; put the folder itself in its place"
    assert str(refused.value) == f"{link}: {why}"


@pytest.mark.parametrize("to", ["nowhere", "in/gst"])
def test_a_link_that_leads_to_nothing_is_named(tmp_path: Path, to: str) -> None:
    """The folder that it led to may have been moved, or is on a disk that is not there. ``to`` itself: no end."""
    write(tmp_path, "rule.yaml", rule())
    (tmp_path / "in/gst").symlink_to(tmp_path / to)
    with pytest.raises(PackError, match=r"^in/gst: (FileNotFound|OS)Error: "):
        load_pack(tmp_path, "in")


def test_the_folder_of_a_country_may_be_a_link(tmp_path: Path) -> None:
    """So may the one that LODGR_PACKS_DIR names. Kubernetes mounts a ConfigMap this way. The version is that of the same
    files without a link."""
    write(tmp_path / "plain", "rule.yaml", rule(), "in/gst")
    write(tmp_path / "packs/..2027_01_02", "rule.yaml", rule(), "in/gst")
    (tmp_path / "packs/..data").symlink_to("..2027_01_02")
    (tmp_path / "packs/in").symlink_to("..data/in")
    (tmp_path / "link").symlink_to("packs")
    plain, packs, link = (load_pack(tmp_path / folder, "in") for folder in ("plain", "packs", "link"))
    assert packs == plain and link == plain
