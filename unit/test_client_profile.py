from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import audit
from app.models import AuditEvent, ClientProfile

A = {"X-Lodgr-Tenant": "firm-a"}
B = {"X-Lodgr-Tenant": "firm-b"}
LODGED = [{"rule_id": "in.gst.gstr1.monthly.due", "period": "2026-11-01/2026-11-30"}]


def put(api: TestClient, headers: dict[str, str], client_id: str, profile: Any) -> Any:
    return api.put(f"/api/clients/{client_id}/profile", headers=headers, json={"profile": profile})


def test_own_client_profile_is_stored_with_types_as_sent(
    api: TestClient, factory: sessionmaker[Session]
) -> None:
    profile = {
        "gst_registered": True,
        "gst_scheme": "qrmp",
        "employees": 0,
        "state": None,
        "states": ["NSW", "VIC"],
        "lodged": LODGED,
    }
    r = put(api, A, "a-client", profile)
    assert r.status_code == 200, r.text
    assert r.json() == {"client_id": "a-client", "profile": profile}
    with factory() as s:
        row = s.get(ClientProfile, "a-client")
        assert row is not None
        assert row.tenant_id == "firm-a"
        assert row.facts == profile
        assert row.facts["gst_registered"] is True
        assert row.facts["employees"] == 0 and row.facts["employees"] is not False


def test_values_are_never_coerced(api: TestClient, factory: sessionmaker[Session]) -> None:
    # ISS-0022: a fact the pack's applies_if compares is typed by it, and a mistyped value is
    # refused (never coerced: "true" does not become true), so no deadline is silently dropped.
    assert put(api, A, "a-client", {"gst_registered": True}).status_code == 200
    r = put(api, A, "a-client", {"gst_registered": "true", "employees": "0"})
    assert r.status_code == 422
    assert "profile.gst_registered: expected boolean" in r.json()["detail"]
    assert "employees" not in r.json()["detail"]
    with factory() as s:
        row = s.get(ClientProfile, "a-client")
        assert row is not None and row.facts == {"gst_registered": True}  # nothing stored
        assert len(s.scalars(select(AuditEvent).where(AuditEvent.action == "client.profile_set")).all()) == 1
    # A key no rule compares keeps the JSON type it was sent with.
    r = put(api, A, "a-client", {"gst_registered": True, "employees": "0"})
    assert r.status_code == 200
    assert r.json()["profile"] == {"gst_registered": True, "employees": "0"}


@pytest.mark.parametrize(
    ("client_id", "headers", "profile", "named"),
    [
        ("a-client", A, {"gst_scheme": True, "tds_deductor": 1}, ["gst_scheme", "tds_deductor"]),
        (
            "a-client",
            A,
            {"principal_place_of_business_state": ["Karnataka"]},
            ["principal_place_of_business_state"],
        ),
        ("b-client", B, {"employer": "yes", "bas_cycle": "quarterly"}, ["employer"]),
    ],
)
def test_facts_are_typed_by_the_clients_own_pack(
    api: TestClient, client_id: str, headers: dict[str, str], profile: dict[str, Any], named: list[str]
) -> None:
    r = put(api, headers, client_id, profile)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert [key for key in profile if f"profile.{key}:" in detail] == named


def test_put_replaces_the_whole_profile(api: TestClient, factory: sessionmaker[Session]) -> None:
    assert put(api, A, "a-client", {"gst_registered": True, "gst_scheme": "monthly"}).status_code == 200
    assert put(api, A, "a-client", {"gst_registered": False}).status_code == 200
    with factory() as s:
        row = s.get(ClientProfile, "a-client")
        assert row is not None and row.facts == {"gst_registered": False}
        assert len(s.scalars(select(ClientProfile)).all()) == 1


def test_another_firms_client_is_404_and_untouched(api: TestClient, factory: sessionmaker[Session]) -> None:
    assert put(api, B, "b-client", {"gst_registered": True}).status_code == 200
    r = put(api, A, "b-client", {"gst_registered": False})
    assert r.status_code == 404
    assert r.json() == {"detail": "unknown client"}
    assert put(api, A, "no-such-client", {}).status_code == 404
    with factory() as s:
        row = s.get(ClientProfile, "b-client")
        assert row is not None and row.tenant_id == "firm-b" and row.facts == {"gst_registered": True}


def test_unknown_tenant_and_missing_header(api: TestClient) -> None:
    assert put(api, {"X-Lodgr-Tenant": "nobody"}, "a-client", {}).status_code == 404
    assert api.put("/api/clients/a-client/profile", json={"profile": {}}).status_code == 422


@pytest.mark.parametrize(
    "profile",
    [
        {"employer": 1.0},
        {"address": {"state": "NSW"}},
        {"states": [["NSW"]]},
        {"states": [{"state": "NSW"}]},
        {"other": LODGED},
        {"lodged": True},
        {"lodged": ["in.gst.gstr1.monthly.due"]},
        {"lodged": [{"rule_id": "x", "period": "2026-11-30/2026-11-01"}]},
        {"lodged": [{"rule_id": "x", "period": "2026-11"}]},
        {"lodged": [{"rule_id": "x", "period": "2026-11-01/2026-11-30", "extra": 1}]},
        {"Bad-Key": True},
        {"note": "x" * 201},
        {f"k{i}": True for i in range(101)},
    ],
)
def test_invalid_profiles_are_rejected(api: TestClient, profile: dict[str, Any]) -> None:
    assert put(api, A, "a-client", profile).status_code == 422


def test_body_must_be_wrapped_in_profile(api: TestClient) -> None:
    r = api.put("/api/clients/a-client/profile", headers=A, json={"gst_registered": True})
    assert r.status_code == 422
    r = api.put("/api/clients/a-client/profile", headers=A, json={"profile": {}, "surprise": 1})
    assert r.status_code == 422


def test_profile_change_is_audited_and_masked(api: TestClient, factory: sessionmaker[Session]) -> None:
    # Synthetic PAN-shaped value (not a real identifier) in a free-text fact.
    r = put(api, A, "a-client", {"gst_registered": True, "note": "PAN ABCPE1234F on file"})
    assert r.status_code == 200
    with factory() as s:
        event = s.scalars(select(AuditEvent).where(AuditEvent.action == "client.profile_set")).one()
        assert (event.tenant_id, event.actor, event.subject) == ("firm-a", "api", "a-client")
        assert event.data["profile"]["gst_registered"] is True
        assert "ABCPE1234F" not in event.data["profile"]["note"]
        assert audit.verify(s).ok
