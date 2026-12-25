"""Local API for paper report reads and optional watcher controls."""

import asyncio
import logging
from contextlib import suppress
from datetime import datetime, timedelta

import dashboard_orders
from backend.execution.live.recovery import reconcile_exit
from backend.accounting.charges import reconcile_cnc, reconcile_mis, record_statement_charges
import json
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from dashboard_backend import DashboardKotak, DashboardPaper
from backend.market_data.historical import HistoricalJob, SOURCE as HISTORY_SOURCE, expected_bars
from kotak_live import LiveCheckError
from kotak_quote_check import QuoteCheckError
from kotak_session import session_process_alive
from backend.core.market_time import IST
from backend.persistence.live_journal import Journal
from backend.risk.policy import mis_risk
from backend.execution.paper.session import PaperSession, SessionConflict

from backend.core.paths import ROOT
DEFAULT_REPORT = ROOT / "output" / "report.json"
CONTROL_ROOT = Path(os.environ.get("NIGHT_TRADER_DASHBOARD_ROOT", ROOT / "output" / "dashboard"))
LIVE_POLICY = Path(os.environ.get("NIGHT_TRADER_LIVE_ROOT", ROOT / "output" / "live-test")) / "policy.json"


def live_journal():
    return Journal(LIVE_POLICY.with_name("journal.sqlite3")) if "NIGHT_TRADER_LIVE_ROOT" in os.environ else Journal()
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


async def monitor_orders(service):
    while True:
        await asyncio.sleep(20)
        try:
            await asyncio.to_thread(service.monitor)
        except Exception:
            logging.getLogger(__name__).error("Broker monitoring unavailable. Check open orders directly in Kotak.")


@asynccontextmanager
async def lifespan(app):
    values = [os.environ.get(f"NIGHT_TRADER_SESSION_{name}") for name in ("CONFIG", "FEED", "OUTPUT")]
    if any(values) and not all(values):
        raise ValueError("Set all three NIGHT_TRADER_SESSION paths to enable paper controls.")
    app.state.paper_session = PaperSession(*(Path(value).resolve() for value in values)) if all(values) else None
    app.state.dashboard_kotak = DashboardKotak(live_journal(), LIVE_POLICY)
    app.state.dashboard_paper = DashboardPaper(CONTROL_ROOT, Journal(CONTROL_ROOT / "settings.sqlite3"),
                                              app.state.dashboard_kotak.paper_quotes)
    monitor = asyncio.create_task(monitor_orders(app.state.dashboard_kotak))
    try:
        yield
    finally:
        monitor.cancel()
        with suppress(asyncio.CancelledError):
            await monitor
        if app.state.paper_session is not None:
            await asyncio.to_thread(app.state.paper_session.close)
        if app.state.dashboard_paper.controller is not None:
            await asyncio.to_thread(app.state.dashboard_paper.controller.close)
        await asyncio.to_thread(app.state.dashboard_kotak.close)


app = FastAPI(title="India Night Trader Paper API", lifespan=lifespan)


def paper_controller(app):
    configured = getattr(app.state, "paper_session", None)
    dashboard = getattr(app.state, "dashboard_paper", None)
    return configured or (dashboard.controller if dashboard else None)


@app.get("/api/report")
def get_report(request: Request) -> Response:
    session = paper_controller(request.app)
    report_path = session.report if session else Path(os.environ.get("NIGHT_TRADER_REPORT", DEFAULT_REPORT))
    try:
        report = report_path.read_bytes()
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503, detail="No paper report available yet. Run a replay or paper session."
        ) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=503, detail="Paper report is temporarily unavailable.") from exc
    return Response(report, media_type="application/json", headers={"Cache-Control": "no-store"})


@app.get("/api/session")
def session_status(request: Request):
    session = paper_controller(request.app)
    if session is None:
        return {"enabled": False, "state": "idle", "paused": False, "error": None}
    return session.status()


@app.post("/api/session/{action}")
def session_action(action: Literal["start", "pause", "resume", "stop"], request: Request):
    require_local_control(request)
    try:
        session = getattr(request.app.state, "paper_session", None)
        if session is None:
            dashboard = getattr(request.app.state, "dashboard_paper", None)
            if dashboard is None:
                raise SessionConflict("Paper session controls are disabled.")
            return dashboard.action(action)
        if action == "start":
            return session.start()
        if action == "stop":
            return session.stop()
        return session.set_paused(action == "pause")
    except SessionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail="Check the local paper config and session paths.") from exc


def require_local_control(request, *, header="x-paper-control"):
    origin = request.headers.get("origin")
    if (request.client is None or request.client.host not in LOCAL_HOSTS
            or request.url.hostname not in LOCAL_HOSTS
            or request.headers.get(header) != "1"
            or (origin and urlsplit(origin).hostname not in LOCAL_HOSTS)):
        raise HTTPException(status_code=403, detail="Session controls are local only.")


def require_dashboard(request):
    require_local_control(request, header="x-night-trader-dashboard")
    origin = request.headers.get("origin")
    if (request.method == "POST" and not origin) or (origin and
            (urlsplit(origin).netloc != request.url.netloc or urlsplit(origin).scheme != request.url.scheme)):
        raise HTTPException(status_code=403, detail="Use the dashboard from the same local origin.")


async def dashboard_json(request, *, limit):
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
        raise HTTPException(status_code=415, detail="Send a JSON request.")
    try:
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > limit:
                raise HTTPException(status_code=413, detail="Dashboard request is too large.")
        payload = json.loads(body)
    except (UnicodeError, ValueError):
        raise HTTPException(status_code=422, detail="Invalid dashboard request.") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Invalid dashboard request.")
    return payload


def dashboard_result(call, *args):
    try:
        return JSONResponse(call(*args), headers={"Cache-Control": "no-store"})
    except (LiveCheckError, QuoteCheckError, SessionConflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error):
        raise HTTPException(status_code=422, detail="The local session or settings could not be verified.") from None
    except Exception:
        raise HTTPException(status_code=503, detail="The broker request could not be completed.") from None


@app.get("/api/dashboard/paper")
def dashboard_paper_settings(request: Request):
    require_dashboard(request)
    return JSONResponse({"config": request.app.state.dashboard_paper.config}, headers={"Cache-Control": "no-store"})


@app.post("/api/dashboard/paper")
async def save_dashboard_paper(request: Request):
    require_dashboard(request)
    if request.app.state.paper_session is not None:
        raise HTTPException(status_code=409, detail="The backend is already managing an externally configured paper session.")
    payload = await dashboard_json(request, limit=65536)
    return await asyncio.to_thread(dashboard_result, request.app.state.dashboard_paper.save, payload)


@app.get("/api/dashboard/kotak")
def dashboard_kotak_status(request: Request):
    require_dashboard(request)
    return dashboard_result(request.app.state.dashboard_kotak.status)


@app.get("/api/dashboard/kotak/trading-date")
def dashboard_kotak_trading_date(request: Request):
    require_dashboard(request)
    return dashboard_result(request.app.state.dashboard_kotak.get_trading_date)


@app.get("/api/dashboard/kotak/mis-policy")
def dashboard_kotak_mis_policy(request: Request):
    require_dashboard(request)
    return dashboard_result(request.app.state.dashboard_kotak.get_mis_policy)


@app.post("/api/dashboard/kotak/{action}")
async def dashboard_kotak_action(action: Literal["signin", "refresh", "disconnect", "budget", "quote", "cash-evidence", "trading-date", "mis-policy"], request: Request):
    require_dashboard(request)
    service = request.app.state.dashboard_kotak
    if action == "cash-evidence":
        payload = await dashboard_json(request, limit=256)
        return await asyncio.to_thread(dashboard_result, service.record_cash_evidence, payload)
    if action == "quote":
        return await asyncio.to_thread(dashboard_result, service.quote)
    if action == "signin":
        payload = await dashboard_json(request, limit=128)
        totp = payload.get("totp")
        if not isinstance(totp, str) or not re.fullmatch(r"[0-9]{6}", totp):
            raise HTTPException(status_code=422, detail="Enter a six-digit authenticator code.")
        return await asyncio.to_thread(dashboard_result, service.sign_in, totp)
    if action == "budget":
        payload = await dashboard_json(request, limit=128)
        budget = payload.get("budget")
        if not isinstance(budget, str) or not re.fullmatch(r"[0-9]{1,7}(\.[0-9]{1,2})?", budget):
            raise HTTPException(status_code=422, detail="Enter a positive INR budget with up to two decimals.")
        return await asyncio.to_thread(dashboard_result, service.set_budget, budget)
    if action == "trading-date":
        if request.method == "GET":
            return await asyncio.to_thread(dashboard_result, service.get_trading_date)
        payload = await dashboard_json(request, limit=128)
        date_str = payload.get("date")
        if not isinstance(date_str, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date_str):
            raise HTTPException(status_code=422, detail="Enter a trading date in YYYY-MM-DD format.")
        return await asyncio.to_thread(dashboard_result, service.set_trading_date, date_str)
    if action == "mis-policy":
        if request.method == "GET":
            return await asyncio.to_thread(dashboard_result, service.get_mis_policy)
        payload = await dashboard_json(request, limit=256)
        return await asyncio.to_thread(dashboard_result, service.set_mis_policy, payload)
    if action == "disconnect":
        await asyncio.to_thread(service.close)
        return dashboard_result(service.status)
    return await asyncio.to_thread(dashboard_result, service.refresh)


@app.post("/api/dashboard/statements")
async def reconcile_statements(request: Request):
    require_dashboard(request)
    data = await dashboard_json(request, limit=768)
    fields = {"product", "trade_date", "buy_fill", "sell_fill", "buy_note", "sell_note", "ledger_extra", "ledger_net"}
    if set(data) != fields or not all(isinstance(value, str) for value in data.values()):
        raise HTTPException(status_code=422, detail="Provide both fill IDs and all statement amounts.")
    try:
        await asyncio.to_thread(record_statement_charges, request.app.state.dashboard_kotak.journal, **data)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Journal unavailable. Check recorded charges before retrying.") from None
    return {"message": "Matched the statement amounts to the recorded fills."}


@app.post("/api/dashboard/orders/{action}")
async def dashboard_order(action: Literal["preview", "confirm"], request: Request):
    require_dashboard(request)
    payload = await dashboard_json(request, limit=512)
    operation = dashboard_orders.preview if action == "preview" else dashboard_orders.confirm
    return await asyncio.to_thread(dashboard_result, operation, request.app.state.dashboard_kotak, payload)


def recover_mis_exit(service):
    with service._lock:
        engine = dashboard_orders.execution(service, "MIS")
        service._session.require_reconciled_session()
        service.review = None
        return reconcile_exit(engine)


@app.post("/api/dashboard/mis-recovery")
async def dashboard_mis_recovery(request: Request):
    require_dashboard(request)
    return await asyncio.to_thread(dashboard_result, recover_mis_exit, request.app.state.dashboard_kotak)


@app.get("/api/live-test")
def live_test_status(request: Request):
    if (request.client is None or request.client.host not in LOCAL_HOSTS
            or request.url.hostname not in LOCAL_HOSTS):
        raise HTTPException(status_code=403, detail="Live test journal is local only.")
    try:
        journal = live_journal()
        result = journal.view()
        session = result.get("session") or {"state": "CLOSED"}
        if session["state"] in {"ACTIVE", "AUTHENTICATING"} and not session_process_alive(journal.session_lock_path):
            session["state"] = "CLOSED"
        test_quantity = sum(
            order["executed_quantity"] * (1 if order["side"] == "B" else -1)
            for order in result["orders"]
        )
        broker_attention = session["state"] != "ACTIVE" or bool(session.get("reconciliation_required"))
        session["positions_require_attention"] = broker_attention and (
            test_quantity > 0 or any(position["net_quantity"] for position in result["positions"])
            or any(order["state"] not in {"COMPLETE", "CANCELLED", "REJECTED"} for order in result["orders"])
        )
        result["session"] = session
        result["inventory"] = reconcile_cnc(result)
        result["mis_results"] = reconcile_mis(result)
        risk = mis_risk(result, datetime.now(IST))
        service = getattr(request.app.state, "dashboard_kotak", None)
        connected = service is not None and service._session is not None and session["state"] == "ACTIVE"
        result["writes_enabled"] = dashboard_orders.writes_enabled() and connected
        result["sync_failed"] = bool(getattr(service, "sync_failed", False))
        if risk["level"] != "clear" and (broker_attention or result["sync_failed"] or not connected):
            risk = dict(risk, level="urgent", message="MIS sync unavailable. Check Kotak and resolve exposure now.")
        result["mis_risk"] = risk
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Live test journal temporarily unavailable.")


@app.post("/api/live-test/halt")
def live_test_halt(request: Request):
    require_local_control(request, header="x-live-test-control")
    try:
        live_journal().halt()
        return {"halted": True}
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Unable to latch emergency stop. Stop the local terminal and check Kotak.")


@app.post("/api/live-test/orders/{order_id}/request-cancel")
def live_test_request_cancel(order_id: str, request: Request):
    require_local_control(request, header="x-live-test-control")
    try:
        live_journal().request_cancel(order_id)
        return {"requested": True}
    except LiveCheckError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, sqlite3.Error):
        raise HTTPException(status_code=503, detail="Unable to record cancellation request. Check Kotak manually.")

@app.post("/api/dashboard/discovery")
async def discover_paper(request: Request):
    require_dashboard(request)
    from backend.market_data.discovery import discovery
    from backend.market_data.ranking import rank_universe
    from backend.market_data.cache import HistoricalCache
    payload = await dashboard_json(request, limit=256)
    try:
        # Rank the universe and set the shortlist on the singleton discovery.
        # An empty shortlist means no candidates (no fallback to token order).
        cache = HistoricalCache()
        instruments = HistoricalCache.load_nse_instruments()
        result = rank_universe(cache, instruments)
        discovery.set_ranking_order([s.token for s in result.shortlist])
        cache.close()
        return await asyncio.to_thread(discovery.scan, payload["budget"], payload["cap"])
    except Exception:
        raise HTTPException(503, "Discovery unavailable. No selection. " + str(discovery.health)) from None

historical_job = HistoricalJob()


@app.get("/api/dashboard/historical-data")
async def historical_data_status(request: Request):
    require_dashboard(request)
    return JSONResponse(historical_job.snapshot(), headers={"Cache-Control": "no-store"})


def _opening_range_inr(opening_range):
    """Present the cached paise-based opening range in rupees for the API."""
    if not opening_range:
        return None
    return {
        "high_inr": round(opening_range["high"] / 100.0, 2),
        "low_inr": round(opening_range["low"] / 100.0, 2),
        "midpoint_inr": round(opening_range["midpoint"] / 100.0, 2),
        "width_inr": round(opening_range["width"] / 100.0, 2),
        "minutes": opening_range["minutes"],
        "bars": opening_range["bars"],
    }


@app.post("/api/dashboard/historical-data")
async def historical_data_start(request: Request):
    require_dashboard(request)
    payload = await dashboard_json(request, limit=256)
    if not isinstance(payload, dict):
        raise HTTPException(422, "Expected confirmation of data-source permission.")
    daily_only = payload.get("daily_only", True)
    if not isinstance(daily_only, bool):
        raise HTTPException(422, "daily_only must be true or false.")
    try:
        historical_job.start(
            request.app.state.dashboard_kotak,
            payload.get("permission_confirmed"),
            daily_only=daily_only,
            target_size=(payload.get("target_size") if payload.get("target_size") is not None
                         else payload.get("coverage_target")),
            max_price_inr=(payload.get("max_price_inr") if payload.get("max_price_inr") is not None
                           else payload.get("budget")),
            min_average_volume=payload.get("min_average_volume"),
            max_requests=payload.get("max_requests"),
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return JSONResponse(historical_job.snapshot(), status_code=202, headers={"Cache-Control": "no-store"})


@app.get("/api/dashboard/strategy-intelligence")
async def strategy_intelligence(request: Request):
    """Serve ranked stock candidates with indicators, strategy signals and coverage.

    Returns read-only research data from the cached OHLCV store. No broker
    credentials are used; no orders are placed. All data is labeled by source
    type (historical, simulated, or live).
    """
    require_dashboard(request)
    from backend.backtesting.engine import DEFAULT_HOLDOUT_FROM
    from backend.market_data.cache import HistoricalCache, _session_bounds
    from backend.market_data.ranking import MarketRanker, DEFAULT_CONFIG
    from backend.strategies.registry import load_strategy, list_strategies
    from backend.accounting.charges import estimate_charges

    try:
        cache = HistoricalCache()
        instruments = HistoricalCache.load_nse_instruments()
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(503, f"Market data unavailable: {exc}") from None

    try:
        # Rank the universe with default config.
        as_of = min(datetime.now(IST).date() - timedelta(days=1),
                    DEFAULT_HOLDOUT_FROM - timedelta(days=1))
        ranker = MarketRanker(cache, instruments, as_of=as_of)
        result = ranker.rank()

        # Build strategy signals for each shortlisted stock.
        strategies = list_strategies()
        strategy_results = []
        opening, closing = _session_bounds(as_of)
        expected = expected_bars(as_of, as_of, "1min")
        for stock in result.shortlist[:20]:  # Top 20 for the dashboard
            token = stock.token
            symbol = stock.symbol
            instrument = instruments.get(token, {})

            # Signals use a complete minute session, independently of daily ranking.
            # Broker-confirmed no-trade minutes satisfy coverage without creating
            # synthetic candles; any unresolved missing minute leaves it incomplete.
            candles = [bar for bar in cache.load_candles(symbol, token, opening, closing, source=HISTORY_SOURCE)
                       if bar.trade_timestamp in expected]
            present = {bar.trade_timestamp for bar in candles}
            missing = set(expected) - present
            if missing:
                confirmed_absent = set(cache.confirmed_minute_absences(
                    symbol, token, HISTORY_SOURCE, as_of, as_of))
                if missing - confirmed_absent:
                    candles = []
            session_vwap = cache.vwap(candles)

            # Compute all three strategy signals.
            signals = []
            for strat_name in ["opening_range", "momentum", "vwap"]:
                try:
                    strat = load_strategy(strat_name)
                    sig = strat.signal(symbol, token, candles, ranker.as_of)
                    signals.append(sig.to_dict())
                except Exception:
                    signals.append({"error": f"Strategy {strat_name} unavailable"})

            # Estimate charges for a sample trade (1 share at current price).
            charges = None
            if stock.price_paise:
                price_inr = stock.price_paise / 100.0
                try:
                    buy_charges = estimate_charges("MIS", "B", price_inr, 1)
                    sell_charges = estimate_charges("MIS", "S", price_inr, 1)
                    charges = {
                        "buy": buy_charges,
                        "sell": sell_charges,
                        "round_trip_total": str(
                            float(buy_charges["total"]) + float(sell_charges["total"])
                        ),
                    }
                except Exception:
                    pass

            # Build "Why this stock?" explanation.
            why = []
            if stock.score > 0:
                why.append(f"Composite score {stock.score:.1f}/100")
            if stock.average_volume and stock.average_volume > 100000:
                why.append(f"Avg volume {stock.average_volume:,.0f}")
            if stock.atr_pct is not None:
                why.append(f"ATR {stock.atr_pct:.2%} of price")
            if stock.relative_volume is not None and stock.relative_volume > 1.5:
                why.append(f"Relative volume {stock.relative_volume:.1f}x")
            if stock.rsi is not None:
                why.append(f"RSI {stock.rsi:.1f}")

            strategy_results.append({
                "symbol": symbol,
                "token": token,
                "name": stock.name,
                "rank": stock.rank,
                "score": round(stock.score, 2),
                "price_inr": round(stock.price_paise / 100.0, 2) if stock.price_paise else None,
                "indicators": {
                    "average_volume": stock.average_volume,
                    "atr_inr": round(stock.atr / 100.0, 4) if stock.atr else None,
                    "atr_pct": round(stock.atr_pct, 4) if stock.atr_pct else None,
                    "rsi": round(stock.rsi, 2) if stock.rsi else None,
                    "vwap_inr": round(session_vwap / 100.0, 2) if session_vwap else None,
                    "opening_range": _opening_range_inr(
                        cache.opening_range(candles)),
                },
                "coverage": stock.coverage,
                "signals": signals,
                "charges": charges,
                "why_this_stock": why,
                "data_source": "historical_cache",
                "data_as_of": ranker.as_of.isoformat(),
            })

        # Coverage summary.
        coverage_summary = {
            "universe_size": result.universe_size,
            "screened_count": result.screened_count,
            "shortlist_size": len(result.shortlist),
            "as_of": result.as_of,
        }

        cache.close()
        return JSONResponse({
            "strategies": strategies,
            "coverage": coverage_summary,
            "candidates": strategy_results,
            "config": result.config,
            "data_label": "historical",
        }, headers={"Cache-Control": "no-store"})
    except Exception as exc:
        raise HTTPException(503, f"Strategy intelligence unavailable: {type(exc).__name__}") from None


@app.post("/api/dashboard/daily-history-diagnostic")
@app.post("/api/dashboard/minute-history-diagnostic")
async def daily_history_diagnostic(request: Request):
    """Run a single-stock daily candle diagnostic for 20MICRONS-EQ.

    Requests daily candles only (never one-minute). Preserves the rate-limit
    cooldown. Captures the redacted raw response and HTTP status. Validates
    the response using the same checks as the historical pilot. Stores candles
    only if all validation checks pass. Preserves the December 4 holdout.
    """
    require_dashboard(request)
    service = request.app.state.dashboard_kotak

    # Look up 20MICRONS-EQ in the instrument master.
    from backend.market_data.cache import HistoricalCache
    from backend.backtesting.engine import DEFAULT_HOLDOUT_FROM
    try:
        instruments = HistoricalCache.load_nse_instruments()
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(503, f"Instrument master unavailable: {exc}") from None

    match = None
    for token, inst in instruments.items():
        if inst.get("symbol") == "20MICRONS-EQ":
            match = (token, inst)
            break
    if match is None:
        raise HTTPException(404, "20MICRONS-EQ not found in the instrument master.")

    token, inst = match
    # Use a short date range well before the holdout for the diagnostic.
    end = min(datetime.now(IST).date() - timedelta(days=1),
              DEFAULT_HOLDOUT_FROM - timedelta(days=1))
    if request.url.path.endswith("/minute-history-diagnostic"):
        from backend.core.market_time import NSE_CALENDAR
        while not NSE_CALENDAR.is_trading_day(end):
            end -= timedelta(days=1)
        try:
            result = await asyncio.to_thread(service.history_diagnostic, token, inst["symbol"], end, end, "1min")
            return JSONResponse(result, headers={"Cache-Control": "no-store"})
        except LiveCheckError as exc:
            raise HTTPException(409, str(exc)) from None
        except Exception as exc:
            raise HTTPException(503, f"Diagnostic failed: {type(exc).__name__}") from None
    start = end - timedelta(days=30)

    try:
        result = await asyncio.to_thread(
            service.daily_history_diagnostic, token, inst["symbol"], start, end
        )
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except LiveCheckError as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception as exc:
        raise HTTPException(503, f"Diagnostic failed: {type(exc).__name__}") from None


@app.post("/api/dashboard/mis-margin")
async def mis_margin(request: Request):
    require_dashboard(request)
    from backend.risk.margin_preview import preview
    payload = await dashboard_json(request, limit=256)
    if not isinstance(payload, dict):
        raise HTTPException(422, "Expected symbol and budget.")
    try:
        result = await asyncio.to_thread(preview, request.app.state.dashboard_kotak, payload)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except LiveCheckError as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception as exc:
        raise HTTPException(503, f"Read-only margin unavailable: {type(exc).__name__}. Refresh and retry.") from None
