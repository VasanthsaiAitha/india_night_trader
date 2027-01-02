"""Local-dashboard views over the historical market-data pilot."""

from datetime import date
from pathlib import Path
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from backend.api.dependencies import require_dashboard
from backend.market_data.permissions import provider_permission_records
from backend.market_data.providers.pilot import MarketDataPilot
from backend.market_data.providers.request_budget import ProviderError
from backend.market_data.providers.tejhq_provider import PROVIDER_ID

def _dashboard(request: Request):
    require_dashboard(request)


router = APIRouter(prefix="/api/market-data", tags=["market-data"], dependencies=[Depends(_dashboard)])


def _response(data, *, status_code=200):
    return JSONResponse(data, status_code=status_code, headers={"Cache-Control": "no-store"})


def _pilot(request):
    path = getattr(request.app.state, "market_data_pilot_path", None)
    if not path or not Path(path).is_file():
        return None
    try:
        return MarketDataPilot(path)
    except (ProviderError, OSError, sqlite3.Error):
        raise HTTPException(503, "The configured market data pilot cannot be read.") from None


@router.get("/health")
def health(request: Request):
    pilot = _pilot(request)
    if not pilot:
        return _response({"status": "no_pilot", "current_market_evidence": False, "coverage": None})
    report = pilot.coverage()
    return _response({key: report[key] for key in (
        "status", "mode", "input_kind", "current_market_evidence", "coverage",
    )})


@router.get("/providers")
def providers():
    records = provider_permission_records()
    return _response({"providers": records, "total": len(records)})


@router.get("/coverage")
def coverage(request: Request, start_date: date | None = None, end_date: date | None = None,
             tokens: str | None = Query(None, max_length=250)):
    pilot = _pilot(request)
    if pilot is None:
        return _response({"status": "no_pilot", "current_market_evidence": False, "coverage": None})
    try:
        selected = [token.strip().upper() for token in tokens.split(",")] if tokens else None
        return _response(pilot.coverage(start=start_date, end=end_date, symbols=selected))
    except ProviderError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/providers/{provider_id}/health")
def provider_health(provider_id: str, request: Request):
    record = next((row for row in provider_permission_records() if row["provider_id"] == provider_id), None)
    if record is None:
        raise HTTPException(404, "Unknown market data provider.")
    if provider_id != PROVIDER_ID:
        return _response({"provider_id": provider_id, "status": "not_monitored"})
    provider = request.app.state.tejhq_provider
    snapshot = provider.budget.snapshot()["health"]
    return _response({"provider_id": provider_id, **snapshot,
                      "status": snapshot["status"] if provider.collection_enabled else "disabled"})


@router.get("/circuit-breakers")
def circuit_breakers(request: Request):
    provider = request.app.state.tejhq_provider
    return _response({"circuit_breakers": {PROVIDER_ID: {
        **provider.budget.snapshot()["circuit"], "active": provider.collection_enabled,
    }}, "total": 1})


@router.get("/budgets")
def budgets(request: Request):
    provider = request.app.state.tejhq_provider
    return _response({"budgets": {PROVIDER_ID: {
        **provider.budget.snapshot()["budget"], "active": provider.collection_enabled,
    }}, "total": 1})
