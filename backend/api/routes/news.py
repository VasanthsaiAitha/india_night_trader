"""Authenticated loopback API for Breaking News Intelligence.

All GET routes are read-only and never trigger provider network requests.
Refresh and operator-authorized import are explicit POST actions protected by
the dashboard loopback/origin/header checks. News data is research context
only and is never consumed by strategy or execution modules.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from backend.api.dependencies import dashboard_json, require_dashboard
from backend.news import NewsRecordNotFound
from backend.news.config import NewsSettings
from backend.news.scheduler import SchedulerStateError
from backend.news.service import (
    NewsAuthorizationError,
    NewsConflictError,
    NewsCooldownError,
    NewsNotFound,
    NewsService,
)

logger = logging.getLogger(__name__)
router = APIRouter()


def _service(request: Request) -> NewsService:
    service = getattr(request.app.state, "news_service", None)
    if service is not None:
        return service
    journal = getattr(request.app.state, "news_journal", None)
    if journal is None:
        raise HTTPException(status_code=503, detail="News intelligence is unavailable.")
    return NewsService(journal, NewsSettings.from_env())


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except NewsNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except NewsCooldownError as exc:
        raise HTTPException(
            status_code=429,
            detail=exc.message,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from None
    except NewsConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except SchedulerStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except NewsRecordNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except NewsAuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except HTTPException:
        raise
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (sqlite3.Error, OSError):
        raise HTTPException(
            status_code=503, detail="News storage is temporarily unavailable."
        ) from None
    except Exception:
        logger.exception("News intelligence request failed")
        raise HTTPException(
            status_code=503, detail="The news intelligence request could not be completed."
        ) from None


def _no_store_json(payload, *, headers: dict[str, str] | None = None) -> JSONResponse:
    merged = {"Cache-Control": "no-store"}
    if headers:
        merged.update(headers)
    return JSONResponse(payload, headers=merged)


# ------------------------------------------------------------------ status
@router.get("/api/news/status")
def news_status(request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.status))


# ------------------------------------------------------------------ feed
@router.get("/api/news/feed")
def news_feed(
    request: Request,
    symbol: Optional[str] = Query(default=None, max_length=32),
    category: Optional[str] = Query(default=None, max_length=40),
    sentiment: Optional[str] = Query(default=None, max_length=20),
    provider_id: Optional[str] = Query(default=None, max_length=80),
    scope: Optional[str] = Query(default=None, max_length=20),
    include_duplicates: bool = Query(default=False),
    since: Optional[str] = Query(default=None, max_length=64),
    until: Optional[str] = Query(default=None, max_length=64),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=100000),
):
    require_dashboard(request)
    service = _service(request)
    payload = _call(
        service.feed,
        symbol=symbol,
        category=category,
        sentiment=sentiment,
        provider_id=provider_id,
        scope=scope,
        include_duplicates=include_duplicates,
        since=since,
        until=until,
        limit=limit,
        offset=offset,
    )
    return _no_store_json(payload)


@router.get("/api/news/events/{event_id}")
def news_event_detail(event_id: str, request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.event_detail, event_id))


@router.get("/api/news/summary")
def news_summary(
    request: Request,
    symbol: Optional[str] = Query(default=None, max_length=32),
    window_hours: float = Query(default=72.0, ge=1.0, le=720.0),
    limit: int = Query(default=25, ge=1, le=100),
):
    require_dashboard(request)
    service = _service(request)
    payload = _call(
        service.summary,
        symbol=symbol,
        window_hours=window_hours,
        limit=limit,
    )
    return _no_store_json(payload)


# ------------------------------------------------------------------ refresh
@router.post("/api/news/refresh")
async def news_refresh(request: Request):
    require_dashboard(request)
    service = _service(request)
    result = await asyncio.to_thread(lambda: _call(service.refresh))
    return _no_store_json(result)


# ------------------------------------------------------------------ authorized import
@router.post("/api/news/import")
async def news_import(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=1_500_000)
    service = _service(request)
    result = await asyncio.to_thread(lambda: _call(service.import_records, raw))
    return _no_store_json(result)


# ------------------------------------------------------------------ research
@router.get("/api/news/research/events")
def news_research_events(
    request: Request,
    as_of: str = Query(..., min_length=1, max_length=64),
    symbol: Optional[str] = Query(default=None, max_length=32),
    category: Optional[str] = Query(default=None, max_length=40),
    horizon_hours: Optional[float] = Query(default=None, gt=0.0, le=8760.0),
    include_duplicates: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
):
    require_dashboard(request)
    service = _service(request)
    payload = _call(
        service.research.events,
        as_of=as_of,
        symbol=symbol,
        category=category,
        horizon_hours=horizon_hours,
        include_duplicates=include_duplicates,
        limit=limit,
    )
    return _no_store_json(payload)


@router.get("/api/news/research/symbols/{symbol}")
def news_research_symbol(
    symbol: str,
    request: Request,
    as_of: str = Query(..., min_length=1, max_length=64),
    window_hours: float = Query(default=72.0, ge=1.0, le=720.0),
    event_limit: int = Query(default=200, ge=1, le=500),
):
    require_dashboard(request)
    service = _service(request)
    payload = _call(
        service.research.symbol_summary,
        symbol,
        as_of=as_of,
        window_hours=window_hours,
        event_limit=event_limit,
    )
    return _no_store_json(payload)


# ------------------------------------------------------------------ permissions
@router.get("/api/news/permissions")
def news_permissions(request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.permissions))


# ------------------------------------------------------------------ scheduler
@router.get("/api/news/scheduler")
def news_scheduler_status(request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.scheduler_status))


@router.post("/api/news/scheduler/settings")
async def news_scheduler_settings(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=10_000)
    service = _service(request)
    return _no_store_json(_call(service.scheduler_update_settings, raw))


@router.post("/api/news/scheduler/activate")
async def news_scheduler_activate(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=10_000)
    service = _service(request)
    return _no_store_json(_call(service.scheduler_activate, raw))


@router.post("/api/news/scheduler/pause")
async def news_scheduler_pause(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=10_000)
    service = _service(request)
    return _no_store_json(_call(service.scheduler_pause, raw))


@router.post("/api/news/scheduler/resume")
async def news_scheduler_resume(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=10_000)
    service = _service(request)
    return _no_store_json(_call(service.scheduler_resume, raw))


@router.post("/api/news/scheduler/disable")
async def news_scheduler_disable(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=10_000)
    service = _service(request)
    return _no_store_json(_call(service.scheduler_disable, raw))


@router.post("/api/news/scheduler/tick")
async def news_scheduler_tick(request: Request):
    require_dashboard(request)
    service = _service(request)
    result = await asyncio.to_thread(lambda: _call(service.scheduler_tick))
    return _no_store_json(result)


# ------------------------------------------------------------------ alerts
@router.get("/api/news/alerts")
def news_alerts(
    request: Request,
    status: Optional[str] = Query(default=None, max_length=20),
    severity: Optional[str] = Query(default=None, max_length=20),
    alert_type: Optional[str] = Query(default=None, max_length=60),
    symbol: Optional[str] = Query(default=None, max_length=32),
    limit: int = Query(default=100, ge=1, le=500),
):
    require_dashboard(request)
    service = _service(request)
    payload = _call(
        service.list_alerts,
        status=status,
        severity=severity,
        alert_type=alert_type,
        symbol=symbol,
        limit=limit,
    )
    return _no_store_json(payload)


@router.get("/api/news/alerts/counts")
def news_alert_counts(request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.alert_counts))


@router.get("/api/news/alerts/preferences")
def news_alert_preferences(request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.alert_preferences))


@router.post("/api/news/alerts/preferences")
async def news_alert_preferences_update(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=20_000)
    service = _service(request)
    return _no_store_json(_call(service.update_alert_preferences, raw))


@router.post("/api/news/alerts/evaluate")
async def news_alerts_evaluate(request: Request):
    require_dashboard(request)
    service = _service(request)
    result = await asyncio.to_thread(lambda: _call(service.evaluate_alerts))
    return _no_store_json(result)


@router.post("/api/news/alerts/{alert_id}/ack")
def news_alert_ack(alert_id: str, request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.update_alert_status, alert_id, "acknowledged"))


@router.post("/api/news/alerts/{alert_id}/dismiss")
def news_alert_dismiss(alert_id: str, request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.update_alert_status, alert_id, "dismissed"))


@router.post("/api/news/alerts/{alert_id}/reopen")
def news_alert_reopen(alert_id: str, request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.update_alert_status, alert_id, "unread"))


# ------------------------------------------------------------------ reports
@router.get("/api/news/reports")
def news_reports(
    request: Request,
    report_type: Optional[str] = Query(default=None, max_length=20),
    session_date: Optional[str] = Query(default=None, max_length=20),
    limit: int = Query(default=20, ge=1, le=100),
):
    require_dashboard(request)
    service = _service(request)
    payload = _call(
        service.list_reports,
        report_type=report_type,
        session_date=session_date,
        limit=limit,
    )
    return _no_store_json(payload)


@router.post("/api/news/reports/generate")
async def news_report_generate(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=20_000)
    service = _service(request)
    result = await asyncio.to_thread(lambda: _call(service.generate_report, raw))
    return _no_store_json(result)


@router.get("/api/news/reports/latest")
def news_report_latest(
    request: Request,
    report_type: Optional[str] = Query(default=None, max_length=20),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.latest_report, report_type=report_type))


@router.get("/api/news/reports/{report_id}")
def news_report_detail(report_id: str, request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.get_report, report_id))


# ------------------------------------------------------------------ quality labeling
@router.get("/api/news/quality/queue")
def news_quality_queue(
    request: Request,
    labeler: str = Query(..., min_length=1, max_length=80),
    limit: int = Query(default=20, ge=1, le=100),
    include_duplicates: bool = Query(default=False),
):
    require_dashboard(request)
    service = _service(request)
    payload = _call(
        service.quality_queue,
        labeler=labeler,
        limit=limit,
        include_duplicates=include_duplicates,
    )
    return _no_store_json(payload)


@router.post("/api/news/quality/labels")
async def news_quality_label_submit(request: Request):
    require_dashboard(request)
    raw = await dashboard_json(request, limit=20_000)
    service = _service(request)
    return _no_store_json(_call(service.submit_quality_label, raw))


@router.get("/api/news/quality/evaluation")
def news_quality_evaluation(request: Request):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.quality_evaluation))


@router.get("/api/news/quality/labels")
def news_quality_labels(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
):
    require_dashboard(request)
    service = _service(request)
    return _no_store_json(_call(service.quality_labels, limit=limit))


# ------------------------------------------------------------------ isolated trading-research interface
@router.get("/api/news/trading-research/context")
def news_trading_research_context(
    request: Request,
    symbol: str = Query(..., min_length=1, max_length=32),
    decision_time: str = Query(..., min_length=1, max_length=64),
    phase: str = Query(default="pre_entry", max_length=20),
    window_hours: Optional[float] = Query(default=None, gt=0.0, le=720.0),
    pre_entry_hours: Optional[float] = Query(default=None, ge=0.5, le=720.0),
    during_position_hours: Optional[float] = Query(default=None, ge=0.5, le=720.0),
    pre_exit_hours: Optional[float] = Query(default=None, ge=0.5, le=720.0),
    limit: int = Query(default=50, ge=1, le=200),
):
    require_dashboard(request)
    service = _service(request)
    payload = _call(
        service.trading_research_context,
        symbol,
        decision_time=decision_time,
        phase=phase,
        window_hours=window_hours,
        pre_entry_hours=pre_entry_hours,
        during_position_hours=during_position_hours,
        pre_exit_hours=pre_exit_hours,
        limit=limit,
    )
    return _no_store_json(payload)
