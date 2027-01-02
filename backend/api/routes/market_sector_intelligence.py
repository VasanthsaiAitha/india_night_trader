"""Research-only Market and Sector Intelligence API.

Registers backend routes for Phase 1-5 market/sector intelligence:

* GET    /api/dashboard/market-sector-intelligence   latest intelligence snapshot
* POST   /api/dashboard/market-sector-intelligence/run   run market + sector intelligence
* POST   /api/dashboard/market-sector-intelligence/scan  four-mode scanner comparison

Everything is PAPER research only: no broker contact, no external market-data
downloads, no orders. Runs read only the locally cached NSE master and the
local historical candle cache. Disabled by default — nothing executes until the
operator explicitly triggers a run with research_only_confirmed: true.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sqlite3
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.analytics.market_intelligence import MarketIntelligenceEngine
from backend.analytics.sector_intelligence import (
    SectorIntelligenceEngine,
    SectorMembership,
)
from backend.analytics.stock_relative_strength import StockRelativeStrengthEngine
from backend.analytics.strategy_compatibility import StrategyCompatibilityEngine
from backend.analytics.market_sector_scanner import MarketSectorScanner
from backend.api.dependencies import dashboard_json, require_dashboard
from backend.core.market_time import NSE_CALENDAR
from backend.backtesting.window import DEFAULT_HOLDOUT_FROM
from backend.market_data.cache import HistoricalCache
from backend.analytics.dynamic_selection_shadow import resolve_daily_provider

router = APIRouter()

MAX_BUDGET_INR = Decimal("1000000000")
INDEX_ALIASES = {"NIFTY": "NIFTY 50", "NIFTY 50": "NIFTY 50",
                 "BANKNIFTY": "BANK NIFTY", "NIFTY BANK": "BANK NIFTY",
                 "BANK NIFTY": "BANK NIFTY", "INDIA VIX": "INDIA VIX"}


def _research_date(value):
    cutoff = min(DEFAULT_HOLDOUT_FROM - timedelta(days=1),
                 NSE_CALENDAR.completed_equity_session(datetime.now(timezone.utc)))
    try:
        day = date.fromisoformat(value) if value is not None else cutoff
        if day > cutoff or not NSE_CALENDAR.is_daily_equity_session(day):
            raise ValueError
    except (TypeError, ValueError):
        raise HTTPException(422, "Choose a verified completed session before the holdout.") from None
    return day


def _shadow_cache():
    return HistoricalCache(path=os.environ.get("NIGHT_TRADER_INTELLIGENCE_CACHE"), read_only=True)


def _instruments(as_of: date):
    try:
        root = os.environ.get("NIGHT_TRADER_INTELLIGENCE_MASTER_ROOT")
        if not root:
            return HistoricalCache.load_nse_instruments(as_of=as_of)
        eligible = []
        for path in Path(root).glob("????-??-??.json"):
            try:
                observed = date.fromisoformat(path.stem)
            except ValueError:
                continue
            if observed <= as_of:
                eligible.append((observed, path))
        if not eligible:
            raise FileNotFoundError
        return HistoricalCache.load_nse_instruments(max(eligible)[1], as_of=as_of)
    except FileNotFoundError:
        raise HTTPException(
            503,
            f"No dated NSE instrument master snapshot on or before "
            f"{as_of.isoformat()}; market-sector intelligence cannot run.",
        ) from None
    except (TypeError, KeyError, AttributeError, ValueError):
        raise HTTPException(503, "NSE instrument master unavailable.") from None


def _market_snapshot(cache, instruments, as_of):
    index_symbols = {}
    for token, instrument in instruments.items():
        symbol = instrument.get("symbol")
        if symbol in INDEX_ALIASES:
            index_symbols[INDEX_ALIASES[symbol]] = (symbol, token)

    index_candles = {}
    for symbol, (stored_symbol, token) in index_symbols.items():
        try:
            index_candles[symbol] = cache.load_candles_daily(
                stored_symbol, token,
                as_of - timedelta(days=90), as_of)
        except (OSError, ValueError, sqlite3.Error):
            index_candles[symbol] = []

    breadth_candles = {}
    for token, instrument in instruments.items():
        symbol = instrument.get("symbol")
        if symbol and symbol.endswith("-EQ"):
            try:
                breadth_candles[symbol] = cache.load_candles_daily(
                    symbol, token,
                    as_of - timedelta(days=90), as_of)
            except (OSError, ValueError, sqlite3.Error):
                breadth_candles[symbol] = []

    engine = MarketIntelligenceEngine()
    return engine.evaluate(index_candles=index_candles,
                           breadth_candles=breadth_candles, as_of=as_of)


@router.get("/api/dashboard/market-sector-intelligence")
async def market_sector_intelligence_status(request: Request):
    """Latest computed market and sector intelligence (read-only)."""
    require_dashboard(request)
    return JSONResponse({"as_of": _research_date(None).isoformat(),
                         "disabled_by_default": True, "paper_only": True,
                         "research_only": True}, headers={"Cache-Control": "no-store"})


@router.post("/api/dashboard/market-sector-intelligence/run")
async def market_sector_intelligence_run(request: Request):
    """Run market, sector, stock relative-strength and strategy compatibility.

    Requires explicit research-only confirmation. Reads only the local NSE
    master and candle cache. Sector membership and sector performance, when
    supplied by the operator, are used point-in-time; otherwise sectors report
    missing evidence and nothing is fabricated.
    """
    require_dashboard(request)
    payload = await dashboard_json(request, limit=16384)
    if payload.get("research_only_confirmed") is not True:
        raise HTTPException(
            422, "Set research_only_confirmed to run market-sector intelligence. "
                 "Runs are PAPER research only and contact no broker.")
    as_of = _research_date(payload.get("as_of"))

    try:
        instruments = _instruments(as_of)
    except HTTPException:
        raise

    result = await market_sector_run_data(payload, instruments, as_of)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


def _cache_work(operation):
    with _shadow_cache() as cache:
        return operation(cache)


async def market_sector_run_data(payload, instruments, as_of):
    try:
        def run(cache):
            market = _market_snapshot(cache, instruments, as_of)

            # Sector membership: operator-supplied, else empty (reported missing).
            membership_raw = payload.get("sector_membership") or {}
            sector_membership = {}
            for sector_name, rows in membership_raw.items():
                sector_membership[sector_name] = [
                    SectorMembership(
                        symbol=str(row["symbol"]),
                        sector=str(sector_name),
                        effective_from=date.fromisoformat(row["effective_from"]),
                        effective_through=(
                            date.fromisoformat(row["effective_through"])
                            if row.get("effective_through") else None),
                    )
                    for row in rows
                ]

            # Sector index candles (official), keyed by index symbol.
            sector_index_candles = {}
            for token, instrument in instruments.items():
                symbol = instrument.get("symbol")
                if symbol and symbol.startswith("NIFTY ") and symbol != "NIFTY 50":
                    try:
                        sector_index_candles[symbol] = cache.load_candles_daily(
                            symbol, token,
                            as_of - timedelta(days=90), as_of)
                    except (OSError, ValueError, sqlite3.Error):
                        sector_index_candles[symbol] = []

            # Stock candles for sector membership + the index/stock universe.
            stock_candles = {}
            sector_of = {}
            for sector_name, rows in sector_membership.items():
                for row in rows:
                    sym = row.symbol
                    if row.covers(as_of):
                        if sym in sector_of and sector_of[sym] != sector_name:
                            raise ValueError("Conflicting active sector membership")
                        sector_of[sym] = sector_name
                    stock_candles.setdefault(sym, [])
            tokens = {inst.get("symbol"): token for token, inst in instruments.items()}
            for sym in tokens:
                if sym and sym.endswith("-EQ") and sym not in stock_candles:
                    stock_candles[sym] = []
            for sym in list(stock_candles):
                token = tokens.get(sym)
                if token is None:
                    continue
                try:
                    stock_candles[sym] = cache.load_candles_daily(
                        sym, token,
                        as_of - timedelta(days=90), as_of)
                except (OSError, ValueError, sqlite3.Error):
                    stock_candles[sym] = []

            nifty_candles = []
            for token, instrument in instruments.items():
                if INDEX_ALIASES.get(instrument.get("symbol")) == "NIFTY 50":
                    try:
                        nifty_candles = cache.load_candles_daily(
                            instrument["symbol"], token,
                            as_of - timedelta(days=90), as_of)
                    except (OSError, ValueError, sqlite3.Error):
                        nifty_candles = []
                    break

            sector_engine = SectorIntelligenceEngine()
            sector_result = sector_engine.evaluate(
                sector_membership=sector_membership,
                sector_index_candles=sector_index_candles,
                stock_candles=stock_candles,
                nifty_candles=nifty_candles,
                as_of=as_of)

            strength_engine = StockRelativeStrengthEngine()
            strength_result = strength_engine.evaluate(
                stock_candles=stock_candles,
                sector_candles={name: sector_index_candles.get(row["index_symbol"], [])
                                for name, row in sector_result.sectors.items()},
                nifty_candles=nifty_candles,
                sector_of=sector_of,
                as_of=as_of)

            strategy_engine = StrategyCompatibilityEngine()
            strategy_result = strategy_engine.evaluate(market)

            return {
                "market": {
                    "condition": market.condition,
                    "condition_score": market.condition_score,
                    "volatility_class": market.volatility_class,
                    "nifty": {
                        "available": market.nifty.available,
                        "close_inr": market.nifty.close_inr,
                        "trend": market.nifty.trend,
                        "trend_score": market.nifty.trend_score,
                        "momentum_pct": market.nifty.momentum_pct,
                        "gap_pct": market.nifty.gap_pct,
                        "volatility": market.nifty.volatility,
                        "candle_count": market.nifty.candle_count,
                        "last_date": market.nifty.last_date.isoformat() if market.nifty.last_date else None,
                        "session_age": market.nifty.session_age,
                        "fresh": market.nifty.fresh,
                        "source": market.nifty.source,
                    },
                    "banknifty": {
                        "available": market.banknifty.available,
                        "close_inr": market.banknifty.close_inr,
                        "trend": market.banknifty.trend,
                        "trend_score": market.banknifty.trend_score,
                        "momentum_pct": market.banknifty.momentum_pct,
                        "gap_pct": market.banknifty.gap_pct,
                        "source": market.banknifty.source,
                    },
                    "vix": {
                        "available": market.vix is not None and market.vix.available,
                        "close_inr": market.vix.close_inr if market.vix else None,
                        "volatility": market.vix.volatility if market.vix else None,
                        "source": market.vix.source if market.vix else None,
                    } if market.vix else {"available": False},
                    "breadth": {
                        "available": market.breadth.available,
                        "ratio": market.breadth.ratio,
                        "ratio_score": market.breadth.ratio_score,
                        "advances": market.breadth.advances,
                        "declines": market.breadth.declines,
                        "unchanged": market.breadth.unchanged,
                        "symbol_count": market.breadth.symbol_count,
                    },
                    "components": market.components,
                    "missing_evidence": market.missing_evidence,
                },
                "sectors": sector_result.sectors,
                "sector_rankings": sector_result.rankings,
                "sector_relative_to_nifty": sector_result.relative_to_nifty,
                "sector_breadth": sector_result.breadth,
                "sector_nifty": sector_result.nifty,
                "sector_missing_evidence": sector_result.missing_evidence,
                "stocks": strength_result["stocks"],
                "stock_ranking": strength_result["ranking"],
                "strategies": {**asdict(strategy_result), "as_of": as_of.isoformat()},
                "strategy_recommended": strategy_result.recommended,
                "strategy_unsuitable": strategy_result.unsuitable,
                "strategy_unknown": strategy_result.unknown,
                "strategy_outcome": strategy_result.outcome,
                "missing_evidence": (market.missing_evidence
                                     + sector_result.missing_evidence),
                "data_freshness": market.data_freshness,
                "disclosures": (market.disclosures
                                + sector_result.disclosures
                                + strategy_result.disclosures),
                "as_of": as_of.isoformat(),
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "paper_only": True,
                "research_only": True,
                "disabled_by_default": True,
            }

        result = await asyncio.to_thread(_cache_work, run)
        return result
    except HTTPException:
        raise
    except (TypeError, KeyError, AttributeError, ValueError):
        raise HTTPException(422, "Invalid market-sector research input.") from None
    except Exception:  # noqa: BLE001 — never leak internals; research endpoint
        raise HTTPException(503, "Market-sector intelligence could not be completed.") from None


@router.post("/api/dashboard/market-sector-intelligence/scan")
async def market_sector_intelligence_scan(request: Request):
    """Run the four-mode dynamic scanner comparison (Phase 5).

    Modes: A baseline, B market intelligence only, C sector intelligence only,
    D combined. Shows promotions, displacements, ranking changes and missing
    evidence. Preserves original trading decisions.
    """
    require_dashboard(request)
    payload = await dashboard_json(request, limit=16384)
    if payload.get("research_only_confirmed") is not True:
        raise HTTPException(
            422, "Set research_only_confirmed to run the scanner comparison. "
                 "Runs are PAPER research only and contact no broker.")
    raw_budget = payload.get("budget_inr")
    try:
        budget = Decimal(str(raw_budget))
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(422, "budget_inr must be a number.") from None
    if not budget.is_finite() or not (0 < budget <= MAX_BUDGET_INR):
        raise HTTPException(422, f"budget_inr must be between 0 and {MAX_BUDGET_INR}.")
    as_of = _research_date(payload.get("as_of"))

    try:
        instruments = _instruments(as_of)
    except HTTPException:
        raise

    if any(key in payload for key in ("market_evidence", "sector_map", "sector_performance")):
        raise HTTPException(422, "Supply dated sector membership instead of undated scores.")
    evidence_response = await market_sector_run_data(payload, instruments, as_of)
    market = evidence_response["market"]
    condition = market["condition"].lower()
    market_evidence = ({"direction": "up" if "bullish" in condition else
                        "down" if "bearish" in condition else "sideways",
                        "source": "dated research snapshot"}
                       if market["nifty"]["available"] and market["condition_score"] is not None else None)
    sector_map = {symbol: stock["sector"] for symbol, stock in evidence_response["stocks"].items()
                  if stock["sector"]}
    sector_performance = {sector: {"change_pct": row["momentum_pct"]}
                          for sector, row in evidence_response["sectors"].items()
                          if row["available"] and row["momentum_pct"] is not None}

    try:
        def run(cache):
            scanner = MarketSectorScanner()
            return scanner.compare(
                instruments=instruments,
                budget_inr=budget,
                daily_provider=resolve_daily_provider(cache, instruments, as_of),
                market_evidence=market_evidence,
                sector_map=sector_map,
                sector_performance=sector_performance,
                as_of=as_of,
            )

        result = await asyncio.to_thread(_cache_work, run)
        return JSONResponse({
            "as_of": result.as_of.isoformat(),
            "generated_at": result.generated_at,
            "budget_inr": str(result.budget_inr),
            "modes": result.modes,
            "comparisons": result.comparisons,
            "promotions": result.promotions,
            "displacements": result.displacements,
            "ranking_changes": result.ranking_changes,
            "missing_evidence_summary": result.missing_evidence_summary,
            "disclosures": result.disclosures,
            "paper_only": True,
            "research_only": True,
        }, headers={"Cache-Control": "no-store"})
    except (TypeError, KeyError, AttributeError, ValueError):
        raise HTTPException(422, "Invalid scanner comparison input.") from None
    except Exception:  # noqa: BLE001 — research endpoint
        raise HTTPException(503, "Scanner comparison could not be completed.") from None
