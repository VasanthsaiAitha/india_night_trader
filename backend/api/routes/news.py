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
from backend.news.config import NewsSettings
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
