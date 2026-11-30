"""Simulated GST portal, ABN Lookup, ATO, Xero and Tally for demo mode and offline tests.

Every response carries ``"simulated": true`` and an ``X-Lodgr-Simulator: 1`` header, so nothing
from here can be mistaken for live data. Tests start it against their own dataset:
``create_sim_app(data_dir=Path("tests/golden/<dataset>/sim"))``.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response

DEFAULT_DATA = Path(__file__).resolve().parent / "data"


def _load(data_dir: Path, name: str) -> dict[str, Any]:
    path = data_dir / name
    if not path.is_file():
        return {}
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _sim(body: dict[str, Any]) -> dict[str, Any]:
    return {"simulated": True, **body}


def create_sim_app(data_dir: Path = DEFAULT_DATA) -> FastAPI:
    gst = _load(data_dir, "gst_taxpayers.json")
    abn = _load(data_dir, "abn_records.json")
    ato = _load(data_dir, "ato_lodgments.json")
    xero = _load(data_dir, "xero.json")
    tally = _load(data_dir, "tally.json")

    app = FastAPI(title="Lodgr simulators", description="Synthetic data only. Not a real portal.")

    @app.middleware("http")
    async def _mark(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        response.headers["X-Lodgr-Simulator"] = "1"
        return response

    def _get(store: dict[str, Any], key: str, what: str) -> Any:
        if key not in store:
            raise HTTPException(404, {"simulated": True, "error": f"{what} not found"})
        return store[key]

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return _sim({"status": "ok", "data_dir": data_dir.name})

    @app.get("/gst/taxpayers/{gstin}")
    def gst_taxpayer(gstin: str) -> dict[str, Any]:
        return _sim({"gstin": gstin, **_get(gst, gstin.upper(), "GSTIN")})

    @app.get("/abn/{abn_number}")
    def abn_record(abn_number: str) -> dict[str, Any]:
        key = abn_number.replace(" ", "")
        return _sim({"abn": key, **_get(abn, key, "ABN")})

    @app.get("/ato/clients/{client_ref}/lodgments")
    def ato_lodgments(client_ref: str) -> dict[str, Any]:
        return _sim({"client_ref": client_ref, "lodgments": _get(ato, client_ref, "client")})

    @app.get("/xero/organisations/{org}/bank-transactions")
    def xero_bank_transactions(org: str) -> dict[str, Any]:
        return _sim({"organisation": org, **_get(xero, org, "organisation")})

    @app.get("/tally/companies/{company}/ledgers")
    def tally_ledgers(company: str) -> dict[str, Any]:
        return _sim({"company": company, **_get(tally, company, "company")})

    return app


app = create_sim_app()
