from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.api import create_app
from app.config import ROOT, Settings, load_settings
from app.db import init_db, make_engine, make_session_factory
from app.models import Client, Tenant


def make_settings(tmp_path: Path, **overrides: str) -> Settings:
    env = {
        "LODGR_MODE": "test",
        "DATABASE_URL": f"sqlite:///{tmp_path / 'lodgr.db'}",
        "LODGR_PACKS_DIR": str(ROOT / "packs"),
        "LODGR_DOCUMENTS_DIR": str(tmp_path / "documents"),
        **overrides,
    }
    return load_settings(env)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    engine = make_engine(settings.database_url)
    init_db(engine)
    factory = make_session_factory(engine)
    with factory.begin() as s:
        s.add_all([Tenant(id="firm-a", name="Firm A"), Tenant(id="firm-b", name="Firm B")])
        s.flush()
        s.add_all(
            [
                Client(id="a-client", tenant_id="firm-a", name="A Client", jurisdiction="in"),
                Client(id="b-client", tenant_id="firm-b", name="B Client", jurisdiction="au"),
            ]
        )
    return factory


@pytest.fixture
def api(settings: Settings, factory: sessionmaker[Session]) -> Iterator[TestClient]:
    del factory  # requested only so the two test firms exist in the app's database first
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def pg_url() -> str:
    url = os.environ.get("LODGR_TEST_DATABASE_URL", "")
    if not url:
        raise RuntimeError("postgres-marked tests need LODGR_TEST_DATABASE_URL (make test-postgres)")
    return url
