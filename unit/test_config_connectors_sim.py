from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from conftest import make_settings
from fastapi.testclient import TestClient

from app import __main__ as command_line
from app.api import StartupRefused, create_app
from app.config import ROOT, ConfigError, Mode, check, load_settings, read_env_file
from app.connectors import CONNECTORS, Connector, ConnectorNotVerified
from app.model_adapter import ModelRequest, ModelResponse, ModelUnavailable, get_adapter
from app.rules_engine import load_pack
from sim.server import create_sim_app


def test_demo_needs_no_configuration() -> None:
    settings = load_settings({})
    assert settings.mode is Mode.DEMO
    assert settings.host == "127.0.0.1" and settings.port == 8000
    assert len(settings.secret_key) >= 32
    assert check(settings) == []


def test_production_is_refused_at_m0(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path, LODGR_MODE="production", LODGR_HOST="0.0.0.0", LODGR_MODEL_PROVIDER="recorded"
    )
    problems = " ".join(check(settings))
    for expected in ("PostgreSQL", "LODGR_SECRET_KEY", "loopback", "recorded", "not available yet"):
        assert expected in problems
    with pytest.raises(StartupRefused):
        create_app(settings)


def test_the_refusal_of_production_mode_names_what_is_missing(tmp_path: Path) -> None:
    """ISS-0176: it still named sign-in and sign-off when they were built. Where one of these fails, the sentence in
    ``check`` and the docstring of app/config.py are not true any more and change with it."""
    production = make_settings(tmp_path, LODGR_MODE="production")
    refusal = check(production)[-1]
    assert "the rules in packs/ still have to be verified" in refusal
    packs = [load_pack(production.packs_dir, country) for country in RULE_FILES]
    assert not all(item.verified for pack in packs for item in (*pack.rules, *pack.calendars))
    assert "no connector works outside the simulator" in refusal
    for name in CONNECTORS:
        with pytest.raises(ConnectorNotVerified):
            Connector(name, production).base_url()
    assert "there is no way to add a firm or a client" in refusal
    makes_one = re.compile(r"(?<!class )(?<![\w.])(Tenant|Client)\(")
    made_in = [path for path in (ROOT / "app").rglob("*.py") if makes_one.search(path.read_text("utf-8"))]
    assert made_in == [ROOT / "app" / "seed.py"]  # which only demo mode runs


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"LODGR_MODEL_PROVIDER": "openai"}, "LODGR_MODEL_PROVIDER"),
        ({"LODGR_MODEL_PROVIDER": "anthropic"}, "not available yet"),
        ({"LODGR_PORT": "0"}, "LODGR_PORT"),
        ({"LODGR_PACKS_DIR": "/nonexistent/packs"}, "LODGR_PACKS_DIR"),
    ],
)
def test_config_problems(tmp_path: Path, env: dict[str, str], message: str) -> None:
    assert message in " ".join(check(make_settings(tmp_path, **env)))


def test_config_parse_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_settings({"LODGR_MODE": "staging"})
    with pytest.raises(ConfigError):
        load_settings({"LODGR_PORT": "eighty"})
    env = tmp_path / ".env"
    env.write_text("# comment\n\nA=1\nB='two'\n", encoding="utf-8")
    assert read_env_file(env) == {"A": "1", "B": "two"}
    assert read_env_file(tmp_path / "missing") == {}
    env.write_text("not a pair\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        read_env_file(env)


RULE_FILES = {"in": "in/gst/gstr1_monthly.yaml", "au": "au/gst/bas_quarterly.yaml"}


def _packs(tmp_path: Path, *countries: str) -> Path:
    """A folder with the rule files of these countries."""
    packs = tmp_path / "packs"
    packs.mkdir()
    for country in countries:
        shutil.copytree(ROOT / "packs" / country, packs / country)
    return packs


def _spoil(packs: Path, name: str) -> str:
    """Write a date that cannot be into one of the files. What is to be said of it then."""
    file, dated = packs / name, re.compile(r"^effective_from: .*$", re.MULTILINE)
    spoiled, count = dated.subn("effective_from: 2026-02-30", file.read_text("utf-8"))
    assert count == 1
    file.write_text(spoiled, "utf-8")
    return f"LODGR_PACKS_DIR {packs} cannot be used: {name}: ValueError: day is out of range for month"


def test_a_broken_rule_file_is_a_problem_of_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """ISS-0162: before, Lodgr started, no profile could be saved, and only the error of a task named the file. Every way
    to start names it now, in both countries, and does nothing else: no process, no work, no table."""
    packs = _packs(tmp_path, "in", "au")
    shutil.copy(packs / RULE_FILES["in"], packs / "au")
    problems = [
        _spoil(packs, RULE_FILES["in"]),
        f"LODGR_PACKS_DIR {packs} cannot be used: au/gstr1_monthly.yaml: jurisdiction 'in' in the 'au' pack",
    ]
    settings = make_settings(tmp_path, LODGR_MODE="demo", LODGR_PACKS_DIR=str(packs))
    assert check(settings) == problems
    with pytest.raises(StartupRefused) as refused:
        create_app(settings)
    assert str(refused.value) == "; ".join(problems)
    command_line._set_up_tables(settings)

    def started(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("it starts")

    monkeypatch.setattr(command_line, "load_settings", lambda: settings)
    monkeypatch.setattr(command_line, "_until_stopped", started)
    monkeypatch.setattr(subprocess, "Popen", started)
    printed = [f"PROBLEM: {problem}" for problem in problems]
    for command in ("check-config", "worker", "dev"):
        assert (command_line.main([command]), capsys.readouterr().err.splitlines()) == (1, printed), command
    assert not (tmp_path / "lodgr.db").exists()


@pytest.mark.parametrize("country", RULE_FILES)
def test_a_deployment_for_one_country_needs_no_folder_of_the_other(tmp_path: Path, country: str) -> None:
    """It starts if its own files are right. They are read at every start, and without any there is nothing to start."""
    packs = _packs(tmp_path, country)
    settings = make_settings(tmp_path, LODGR_PACKS_DIR=str(packs))
    assert check(settings) == []
    create_app(settings)
    problem = _spoil(packs, RULE_FILES[country])
    assert check(settings) == [problem]
    shutil.rmtree(packs / country)
    assert check(settings) == [f"LODGR_PACKS_DIR has no folder of a country (in, au): {packs}"]


@pytest.mark.parametrize(
    ("closed", "name", "asked"),
    [
        ("private", None, "private/lodgr/packs/in"),
        ("private/lodgr/packs", None, "private/lodgr/packs/in"),
        ("private/lodgr/packs/in", "in", "private/lodgr/packs/in"),
        ("private/lodgr/packs/in/gst", "in/gst", "private/lodgr/packs/in/gst"),
    ],
    ids=["above", "the one it names", "a country", "in a country"],
)
def test_a_closed_folder_of_rule_files_is_a_problem_of_the_start(
    tmp_path: Path, closed: str, name: str | None, asked: str
) -> None:
    """ISS-0173: it is named, so that somebody can open it. Before, one above the rules ended the start with a traceback,
    and one with rules was the same as an empty one. Root starts: no folder is closed to it."""
    (tmp_path / "private/lodgr").mkdir(parents=True)
    packs = _packs(tmp_path / "private/lodgr", "in", "au")
    settings = make_settings(tmp_path, LODGR_PACKS_DIR=str(packs))
    folder = tmp_path / closed
    folder.chmod(0)
    try:
        problems, is_closed = check(settings), not os.access(folder, os.X_OK)
    finally:
        folder.chmod(0o700)
    error = f"PermissionError: [Errno 13] Permission denied: '{tmp_path / asked}'"
    assert problems == [f"LODGR_PACKS_DIR {packs} cannot be used: {name or folder}: {error}"] * is_closed
    assert check(settings) == []


def test_a_country_whose_folder_is_a_link_to_nothing_is_a_problem_of_the_start(tmp_path: Path) -> None:
    """Somebody wants that country: it is not the same as no folder."""
    packs = _packs(tmp_path, "in")
    (packs / "au").symlink_to(tmp_path / "nowhere")
    settings = make_settings(tmp_path, LODGR_PACKS_DIR=str(packs))
    problem = f"LODGR_PACKS_DIR {packs} cannot be used: pack directory not found: {packs / 'au'}"
    assert check(settings) == [problem]


def test_settings_repr_hides_the_secret_key(tmp_path: Path) -> None:
    secret_key = "canary-secret-key-0123456789abcdefghijklmnop"
    db_password = "canary-db-password-9876"
    settings = make_settings(
        tmp_path,
        LODGR_SECRET_KEY=secret_key,
        DATABASE_URL=f"postgresql+psycopg://lodgr:{db_password}@db.internal:5432/lodgr",
    )
    # The values are still there for the code that needs them; only the repr leaves them out.
    assert settings.secret_key == secret_key
    assert db_password in settings.database_url
    for shown in (repr(settings), str(settings)):
        assert secret_key not in shown
        assert db_password not in shown
        assert settings.document_key not in shown
        assert "secret_key" not in shown and "database_url" not in shown
    # The generated throwaway key of a demo/test run is kept out as well.
    generated = make_settings(tmp_path)
    assert generated.secret_key not in repr(generated)


def test_outbound_hosts_follow_configuration(tmp_path: Path) -> None:
    assert make_settings(tmp_path).outbound_hosts() == ["127.0.0.1:8100"]
    prod = make_settings(tmp_path, LODGR_MODE="production", LODGR_MODEL_PROVIDER="anthropic")
    # No connector is verified, so production may only reach the model endpoint.
    assert prod.outbound_hosts() == ["api.anthropic.com"]


def test_connectors_refuse_in_production(tmp_path: Path) -> None:
    prod = make_settings(tmp_path, LODGR_MODE="production")
    for name in CONNECTORS:
        assert not CONNECTORS[name].verified_live
        with pytest.raises(ConnectorNotVerified):
            Connector(name, prod).base_url()


def test_connector_uses_simulator_in_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sim = TestClient(create_sim_app())
    monkeypatch.setattr(httpx, "get", lambda url, **_: sim.get(url.replace("http://127.0.0.1:8100", "")))
    gst = Connector("gst_lookup", make_settings(tmp_path))
    body = gst.get_json("/taxpayers/29ZZZCK0001A1ZQ")
    assert body["simulated"] is True and body["status"] == "Active"


def test_connector_rejects_non_simulator_in_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = httpx.Response(200, json={"status": "Active"}, request=httpx.Request("GET", "http://x"))
    monkeypatch.setattr(httpx, "get", lambda url, **_: fake)
    with pytest.raises(ConnectorNotVerified, match="simulator"):
        Connector("abn_lookup", make_settings(tmp_path)).get_json("/53900000001")


def test_simulator_endpoints() -> None:
    sim = TestClient(create_sim_app())
    for path in (
        "/healthz",
        "/gst/taxpayers/29zzzck0001a1zq",
        "/abn/53 900 000 001",
        "/ato/clients/au-wattle/lodgments",
        "/xero/organisations/au-banksia/bank-transactions",
        "/tally/companies/in-kaveri/ledgers",
    ):
        r = sim.get(path)
        assert r.status_code == 200, path
        assert r.json()["simulated"] is True and r.headers["X-Lodgr-Simulator"] == "1"
    assert sim.get("/gst/taxpayers/09ZZZPG0003C1ZZ").json()["status"] == "Cancelled"
    missing = sim.get("/abn/11111111111")
    assert missing.status_code == 404 and missing.headers["X-Lodgr-Simulator"] == "1"


def test_simulator_takes_a_dataset(tmp_path: Path) -> None:
    (tmp_path / "abn_records.json").write_text('{"85900000004": {"abn_status": "Cancelled"}}')
    sim = TestClient(create_sim_app(tmp_path))
    assert sim.get("/abn/85900000004").json()["abn_status"] == "Cancelled"
    assert sim.get("/abn/53900000001").status_code == 404


def test_model_adapters(tmp_path: Path) -> None:
    request = ModelRequest(task="intake.classify", system="s", prompt="p")
    with pytest.raises(ModelUnavailable, match="none"):
        get_adapter(make_settings(tmp_path)).complete(request)

    recorded = get_adapter(
        make_settings(tmp_path, LODGR_MODEL_PROVIDER="recorded", LODGR_MODEL_FIXTURES=str(tmp_path))
    )
    with pytest.raises(ModelUnavailable, match="no recorded response"):
        recorded.complete(request)
    reply = ModelResponse(text="bank_statement", model="claude-opus-5-5", input_tokens=10, output_tokens=2)
    (tmp_path / f"{request.fingerprint()}.json").write_text(reply.model_dump_json())
    assert recorded.complete(request) == reply

    with pytest.raises(ModelUnavailable):
        get_adapter(make_settings(tmp_path, LODGR_MODEL_PROVIDER="anthropic"))


def test_health_check_budget_setting(tmp_path: Path) -> None:
    from app.agents.health_check import LOOKUP_TIMEOUT
    from app.config import HEALTH_CHECK_BUDGET_DEFAULT, HEALTH_CHECK_BUDGET_MAX
    from app.orchestrator import LEASE

    # The whole check plus one lookup in flight must end well before the task lease runs out.
    assert LEASE.total_seconds() > HEALTH_CHECK_BUDGET_MAX + LOOKUP_TIMEOUT
    assert make_settings(tmp_path).health_check_budget_seconds == HEALTH_CHECK_BUDGET_DEFAULT
    assert make_settings(tmp_path, LODGR_HEALTH_CHECK_BUDGET_SECONDS="").health_check_budget_seconds == (
        HEALTH_CHECK_BUDGET_DEFAULT
    )
    ok = make_settings(tmp_path, LODGR_HEALTH_CHECK_BUDGET_SECONDS=" 1.5 ")
    assert ok.health_check_budget_seconds == 1.5 and check(ok) == []
    with pytest.raises(ConfigError, match="LODGR_HEALTH_CHECK_BUDGET_SECONDS"):
        make_settings(tmp_path, LODGR_HEALTH_CHECK_BUDGET_SECONDS="ten minutes")
    for bad in ("0", "-5", "nan", "inf", str(HEALTH_CHECK_BUDGET_MAX + 1)):
        settings = make_settings(tmp_path, LODGR_HEALTH_CHECK_BUDGET_SECONDS=bad)
        assert any("LODGR_HEALTH_CHECK_BUDGET_SECONDS" in p for p in check(settings)), bad
