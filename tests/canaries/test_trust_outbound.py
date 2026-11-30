"""Trust page: the outbound hosts it lists match the configuration, and no unverified connector's
production host is listed.

Source: CLAUDE.md non-negotiable 6 (outbound calls go only to configured portals, accounting
software and model endpoints, listed on a Trust page) and "Done means" (Trust page matches actual
outbound hosts, checked by a test).
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable

from app.connectors import CONNECTORS
from tests.acceptance_support import ROOT, Harness

SIM = "http://127.0.0.1:8123"


def test_trust_lists_only_the_configured_simulator_in_test_mode(
    harness_factory: Callable[..., Harness],
) -> None:
    """Source: CLAUDE.md non-negotiable 6. In demo/test mode with the recorded model provider the
    only outbound host is the configured simulator."""
    h = harness_factory(LODGR_SIM_URL=SIM)
    trust = h.api.get("/api/trust").json()
    assert trust["mode"] == "test"
    assert trust["outbound_hosts"] == ["127.0.0.1:8123"]
    assert trust["model_provider"] == "recorded"


def test_unverified_connectors_are_labelled_and_their_hosts_not_listed(
    harness_factory: Callable[..., Harness],
) -> None:
    """Source: CLAUDE.md non-negotiables 6-7 and M5 Status ("unverified connectors are labelled as
    such"). Every connector appears with verified_live false and none of its production hosts is
    an outbound host."""
    h = harness_factory(LODGR_SIM_URL=SIM)
    trust = h.api.get("/api/trust").json()
    assert {c["name"] for c in trust["connectors"]} == set(CONNECTORS)
    for c in trust["connectors"]:
        assert c["verified_live"] is False, c["name"]
        assert not set(c["production_hosts"]) & set(trust["outbound_hosts"]), c["name"]
    assert trust["disclaimer"]


def test_trust_page_and_check_config_agree_on_outbound_hosts(harness_factory: Callable[..., Harness]) -> None:
    """Source: CLAUDE.md "Done means" (Trust page matches actual outbound hosts). The CLI's
    check-config and the API's /api/trust report the same hosts for the same configuration."""
    h = harness_factory(LODGR_SIM_URL=SIM)
    api_hosts = h.api.get("/api/trust").json()["outbound_hosts"]
    env = {k: v for k, v in os.environ.items() if not k.startswith("LODGR_") and k != "DATABASE_URL"}
    env.update(
        {
            "LODGR_MODE": "test",
            "LODGR_SIM_URL": SIM,
            "LODGR_MODEL_PROVIDER": "recorded",
            "LODGR_PACKS_DIR": str(ROOT / "packs"),
            "DATABASE_URL": h.settings.database_url,
        }
    )
    proc = subprocess.run(
        [sys.executable, "-m", "app", "check-config"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("outbound hosts:"))
    assert line == f"outbound hosts: {', '.join(api_hosts)}"
