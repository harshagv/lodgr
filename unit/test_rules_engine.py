"""Unit tests for app.rules_engine. The gate requires 100% branch coverage of the package."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from app.rules_engine import PackError, Rule, RuleNotFound, UnverifiedRule, load_pack
from app.rules_engine.lint import lint, main


def rule(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "in.gst.gstr3b.monthly.due",
        "jurisdiction": "in",
        "form": "GSTR-3B",
        "frequency": "monthly",
        "due": {"day_of_following_month": 20},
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
            due={"day_of_following_month": 22},
            verified_on="2026-11-01",
            verified_by="A. Partner (ICAI 123456)",
        ),
    )
    pack = load_pack(tmp_path, "in")
    assert len(pack.rules) == 2 and len(pack.version) == 64
    assert pack.active("in.gst.gstr3b.monthly.due", date(2020, 1, 1), production=False).due == {
        "day_of_following_month": 20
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
    write(tmp_path, "r.yaml", rule(due={"day_of_following_month": 21}))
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
