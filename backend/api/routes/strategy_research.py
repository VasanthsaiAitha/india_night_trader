"""Strategy Research API routes.

Read-only analytics, PAPER session status/configuration and local morning
report exports. These routes never import a broker SDK or submit real orders;
configuration changes are forwarded to the existing supervised dashboard
PAPER setup.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from backend.api.dependencies import dashboard_json, require_dashboard
from backend.api.routes.paper import paper_controller
from backend.execution.paper.session import SessionConflict
from backend.research.models import (
    ComparisonResponse,
    EquityHistoryResponse,
    ExportListResponse,
    ExportResultResponse,
    MarketDataHealthResponse,
    MetricsResponse,
    PortfolioDetailResponse,
    PortfolioListResponse,
    RejectionAnalysisResponse,
    ReportExportRequest,
    ResearchConfigResponse,
    ResearchStatusResponse,
    SessionDetailResponse,
    SessionListResponse,
    SignalListResponse,
    StrategyConfigUpdateRequest,
    TradeExplanationResponse,
    TradeListResponse,
)
from backend.research.service import ResearchNotFound, ResearchService

logger = logging.getLogger(__name__)
router = APIRouter()


def _service(request: Request) -> ResearchService:
    state = request.app.state
    workspace = getattr(state, "dashboard_paper", None)
    journal = getattr(state, "research_journal", None)
    if journal is None and workspace is not None:
        journal = getattr(workspace, "research_journal", None)
    return ResearchService(journal=journal)


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ResearchNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except SessionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (sqlite3.Error, OSError):
        raise HTTPException(
            status_code=503, detail="Research journal is temporarily unavailable."
        ) from None
    except Exception:
        logger.exception("Strategy research request failed")
        raise HTTPException(
            status_code=503, detail="The strategy research request could not be completed."
        ) from None


def _no_store_json(payload) -> JSONResponse:
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ config
@router.get("/api/strategy-research/config", response_model=ResearchConfigResponse)
def strategy_research_config(request: Request):
    require_dashboard(request)
    service = _service(request)
    workspaces = getattr(request.app.state, "dashboard_paper", None)
    payload = _call(service.configuration, workspaces)
    return _no_store_json(payload)


@router.post("/api/strategy-research/config", response_model=ResearchConfigResponse)
async def update_strategy_research_config(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=65536)
    try:
        update = StrategyConfigUpdateRequest.model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422, detail="Invalid strategy research configuration."
        ) from None
    update = update.model_dump(exclude_none=True)
    worksheet = getattr(request.app.state, "dashboard_paper", None)
    if worksheet is None:
        raise HTTPException(status_code=503, detail="Dashboard PAPER setup is unavailable.")
    service = _service(request)
    return await asyncio.to_thread(
        lambda: _no_store_json(
            _call(service.update_configuration, worksheet, update)
        )
    )


# ------------------------------------------------------------------ status
@router.get("/api/strategy-research/status", response_model=ResearchStatusResponse)
def strategy_research_status(request: Request):
    require_dashboard(request)
    service = _service(request)
    worksheet = getattr(request.app.state, "dashboard_paper", None)
    controller = paper_controller(request.app)
    payload = _call(service.status, worksheet, controller=controller)
    return _no_store_json(payload)


# ------------------------------------------------------------------ portfolios
@router.get("/api/strategy-research/portfolios", response_model=PortfolioListResponse)
def strategy_research_portfolios(
    request: Request, session_id: Optional[str] = Query(default=None, max_length=160)
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.portfolios, session_id))


@router.get(
    "/api/strategy-research/portfolios/{strategy}",
    response_model=PortfolioDetailResponse,
)
def strategy_research_portfolio(
    strategy: str,
    request: Request,
    session_id: Optional[str] = Query(default=None, max_length=160),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.portfolio, strategy, session_id))


# ------------------------------------------------------------------ analytics
@router.get("/api/strategy-research/metrics", response_model=MetricsResponse)
def strategy_research_metrics(
    request: Request, session_id: Optional[str] = Query(default=None, max_length=160)
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.metrics, session_id))


@router.get("/api/strategy-research/comparison", response_model=ComparisonResponse)
def strategy_research_comparison(
    request: Request, session_id: Optional[str] = Query(default=None, max_length=160)
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.comparison, session_id))


@router.get("/api/strategy-research/equity-history", response_model=EquityHistoryResponse)
def strategy_research_equity_history(
    request: Request, session_id: Optional[str] = Query(default=None, max_length=160)
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.equity_history, session_id))


# ------------------------------------------------------------------ trades etc.
@router.get("/api/strategy-research/trades", response_model=TradeListResponse)
def strategy_research_trades(
    request: Request,
    session_id: Optional[str] = Query(default=None, max_length=160),
    strategy: Optional[str] = Query(default=None, max_length=80),
    symbol: Optional[str] = Query(default=None, max_length=40),
    exit_reason: Optional[str] = Query(default=None, max_length=80),
    limit: int = Query(default=500, ge=1, le=5000),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(
        _call(
            service.trades, session_id,
            strategy=strategy, symbol=symbol,
            exit_reason=exit_reason, limit=limit,
        )
    )


@router.get(
    "/api/strategy-research/trades/{trade_key}/explain",
    response_model=TradeExplanationResponse,
)
def strategy_research_trade_explain(
    trade_key: str,
    request: Request,
    session_id: Optional[str] = Query(default=None, max_length=160),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(
        _call(service.explain_trade, trade_key, session_id=session_id)
    )


@router.get("/api/strategy-research/signals", response_model=SignalListResponse)
def strategy_research_signals(
    request: Request,
    session_id: Optional[str] = Query(default=None, max_length=160),
    strategy: Optional[str] = Query(default=None, max_length=80),
    symbol: Optional[str] = Query(default=None, max_length=40),
    side: Optional[str] = Query(default=None, max_length=16),
    limit: int = Query(default=1000, ge=1, le=5000),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(
        _call(
            service.signals, session_id,
            strategy=strategy, symbol=symbol, side=side, limit=limit,
        )
    )


@router.get(
    "/api/strategy-research/rejections",
    response_model=RejectionAnalysisResponse,
)
def strategy_research_rejections(
    request: Request,
    session_id: Optional[str] = Query(default=None, max_length=160),
    category: Optional[str] = Query(default=None, max_length=80),
    strategy: Optional[str] = Query(default=None, max_length=80),
    symbol: Optional[str] = Query(default=None, max_length=40),
    limit: int = Query(default=1000, ge=1, le=5000),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(
        _call(
            service.rejections, session_id,
            category=category, strategy=strategy,
            symbol=symbol, limit=limit,
        )
    )


# ------------------------------------------------------------------ sessions
@router.get("/api/strategy-research/sessions", response_model=SessionListResponse)
def strategy_research_sessions(
    request: Request,
    limit: int = Query(default=100, ge=1, le=1000),
    classification: Optional[str] = Query(default=None, max_length=80),
    completion_status: Optional[str] = Query(default=None, max_length=40),
    is_live_paper: Optional[bool] = Query(default=None),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(
        _call(
            service.sessions, limit=limit,
            classification=classification,
            completion_status=completion_status,
            is_live_paper=is_live_paper,
        )
    )


@router.get(
    "/api/strategy-research/sessions/{session_id}",
    response_model=SessionDetailResponse,
)
def strategy_research_session_detail(
    session_id: str,
    request: Request,
    include_report: bool = Query(default=False),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(
        _call(service.session_detail, session_id, include_report=include_report)
    )


# ------------------------------------------------------------------ market data
@router.get(
    "/api/strategy-research/market-data",
    response_model=MarketDataHealthResponse,
)
def strategy_research_market_data(
    request: Request, session_id: Optional[str] = Query(default=None, max_length=160)
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.market_data, session_id))


@router.get("/api/strategy-research/entry-validation-shadow")
def strategy_research_entry_validation_shadow(
    request: Request, session_id: Optional[str] = Query(default=None, max_length=160)
):
    require_dashboard(request)
    return _no_store_json(_call(_service(request).entry_validation_shadow, session_id))


# ------------------------------------------------------------------ reports
@router.post("/api/strategy-research/reports/export", response_model=ExportResultResponse)
async def strategy_research_export_report(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=65536)
    try:
        payload = ReportExportRequest.model_validate(raw)
    except ValidationError:
        raise HTTPException(
            status_code=422, detail="Invalid report export request."
        ) from None
    service = _service(request)
    return await asyncio.to_thread(
        lambda: _no_store_json(
            _call(
                service.export_report,
                payload.session_id,
                include_report=payload.include_report,
            )
        )
    )


@router.get("/api/strategy-research/reports", response_model=ExportListResponse)
def strategy_research_exports(
    request: Request,
    session_id: Optional[str] = Query(default=None, max_length=160),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.exports, session_id))


@router.get("/api/strategy-research/reports/{export_id}", response_model=ExportResultResponse)
def strategy_research_export_record(export_id: str, request: Request):
    require_dashboard(request)
    service = _service(request)
    record = _call(service.export_record, export_id)
    return _no_store_json({
        "export": record,
        "section_count": int(record.get("sections") or 0),
        "sections": [],
        "downloads": {
            fmt: f"/api/strategy-research/reports/{record['export_id']}/download/{fmt}"
            for fmt in ("json", "csv", "html")
        },
    })


@router.get("/api/strategy-research/reports/{export_id}/download/{fmt}")
def strategy_research_export_download(export_id: str, fmt: str, request: Request):
    require_dashboard(request)
    service = _service(request)
    result = _call(service.download_export, export_id, fmt)
    return Response(
        result["content"],
        media_type=result["media_type"],
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{result["filename"]}"',
        },
    )
