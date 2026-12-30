"""PAPER discovery, historical data and strategy intelligence."""

import asyncio
from datetime import datetime
from datetime import timedelta
from fastapi import HTTPException
from fastapi import Request
from fastapi.responses import JSONResponse
from backend.market_data.historical import HistoricalJob
from backend.market_data.historical import SOURCE as HISTORY_SOURCE
from backend.market_data.historical import expected_bars
from backend.brokers.kotak.client import LiveCheckError
from backend.core.market_time import IST
from fastapi import APIRouter
from backend.api.dependencies import require_dashboard
from backend.api.dependencies import dashboard_json


router = APIRouter()


@router.post("/api/dashboard/discovery")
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


@router.get("/api/dashboard/historical-data")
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


@router.post("/api/dashboard/historical-data")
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


@router.get("/api/dashboard/strategy-intelligence")
async def strategy_intelligence(request: Request):
    """Serve ranked stock candidates with indicators, strategy signals and coverage.

    Returns read-only research data from the cached OHLCV store. No broker
    credentials are used; no orders are placed. All data is labeled by source
    type (historical, simulated, or live).
    """
    require_dashboard(request)
    from backend.backtesting.window import DEFAULT_HOLDOUT_FROM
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


@router.post("/api/dashboard/daily-history-diagnostic")
@router.post("/api/dashboard/minute-history-diagnostic")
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
    from backend.backtesting.window import DEFAULT_HOLDOUT_FROM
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
        while not NSE_CALENDAR.is_historical_trading_day(end):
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
