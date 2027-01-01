"""Research-only Dynamic Selection Shadow API.

Reads persisted shadow snapshots and runs explicit offline research scans.
No broker contact, no external market-data downloads and no order path: the
run endpoint reads only the locally cached NSE master and the local historical
candle cache. Disabled by default — nothing executes until the operator
explicitly triggers a run with the research-only confirmation.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.analytics.dynamic_selection_shadow import (
    DynamicSelectionShadow,
    resolve_daily_provider,
)
from backend.analytics.ranked_admission_shadow import (
    RankedAdmissionShadow,
    build_cycle_from_scan,
)
from backend.api.dependencies import dashboard_json, require_dashboard
from backend.core.market_time import current_trading_date
from backend.market_data.cache import HistoricalCache
from backend.market_data.staged_scanner import StagedScanner

router = APIRouter()

MAX_BUDGET_INR = Decimal("1000000000")

# Coverage keys surfaced by the status route. Kept explicit so a dashboard
# reader never has to guess which of the scanner metrics are available.
COVERAGE_HISTORY_KEYS = (
    "total_master_instruments",
    "eligible_instruments",
    "instruments_with_historical_evidence",
    "instruments_with_fresh_historical_evidence",
    "instruments_actually_scored",
    "instruments_missing_data",
    "instruments_excluded_stale_evidence",
    "instruments_excluded_future_evidence",
    "quote_budget_state",
    "quote_budget_exhausted",
    "intraday_budget_state",
    "intraday_budget_exhausted",
    "selected_instruments",
    "rejected_instruments",
    "coverage_percentage",
    "historical_coverage_percentage",
    "scored_coverage_percentage",
)


def _shadow() -> DynamicSelectionShadow:
    return DynamicSelectionShadow()


def _coverage_brief(coverage: dict | None) -> dict:
    if not isinstance(coverage, dict):
        return {}
    return {key: coverage.get(key) for key in COVERAGE_HISTORY_KEYS if key in coverage}


@router.get("/api/dashboard/dynamic-selection")
async def dynamic_selection_status(request: Request):
    """Latest persisted shadow snapshot plus recent history (read-only)."""
    require_dashboard(request)
    shadow = _shadow()
    latest = await asyncio.to_thread(shadow.latest)
    history = await asyncio.to_thread(shadow.history, 10)
    ranked = RankedAdmissionShadow()
    ranked_latest = await asyncio.to_thread(ranked.latest)
    return JSONResponse(
        {
            "latest": latest,
            "history": [
                {
                    "as_of": item.get("as_of"),
                    "generated_at": item.get("generated_at"),
                    "budget_inr": item.get("budget_inr"),
                    "eligible_total": item.get("eligible_total"),
                    "evaluated": item.get("evaluated"),
                    "selected_count": item.get("selected_count"),
                    "no_suitable_stocks": item.get("no_suitable_stocks"),
                    "outcome": item.get("outcome"),
                    # Coverage metrics reach the dashboard here too, not only on
                    # the POST /run response.
                    "coverage_report": _coverage_brief(item.get("coverage_report")),
                }
                for item in history
            ],
            "ranked_admission": ranked_latest,
            "paper_only": True,
            "baseline_untouched": True,
        },
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/dashboard/dynamic-selection/run")
async def dynamic_selection_run(request: Request):
    """Run one offline research scan for a virtual budget.

    Requires explicit research-only confirmation. Uses the dated NSE master and
    cached daily candles only; intraday/quote providers are not configured, so
    the report lists that evidence as missing. No broker request is made.
    """
    require_dashboard(request)
    payload = await dashboard_json(request, limit=8192)
    if payload.get("research_only_confirmed") is not True:
        raise HTTPException(
            422,
            "Set research_only_confirmed to run the dynamic selection shadow. "
            "Runs are PAPER research only and contact no broker.",
        )
    raw_budget = payload.get("budget_inr")
    try:
        budget = Decimal(str(raw_budget))
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(422, "budget_inr must be a number.") from None
    if not (0 < budget <= MAX_BUDGET_INR):
        raise HTTPException(422, f"budget_inr must be between 0 and {MAX_BUDGET_INR}.")
    baseline = payload.get("baseline_symbols") or []
    if not isinstance(baseline, list) or len(baseline) > 200 or not all(
        isinstance(item, str) for item in baseline
    ):
        raise HTTPException(422, "baseline_symbols must be a list of symbol strings.")
    try:
        as_of = date.fromisoformat(payload["as_of"]) if payload.get("as_of") else None
    except (KeyError, ValueError):
        raise HTTPException(422, "as_of must be an ISO date (YYYY-MM-DD).") from None
    as_of = as_of or current_trading_date()

    try:
        instruments = HistoricalCache.load_nse_instruments(as_of=as_of)
    except FileNotFoundError:
        raise HTTPException(
            503,
            "No dated NSE instrument master snapshot on or before "
            f"{as_of.isoformat()}; dynamic selection cannot run.",
        ) from None
    except (OSError, ValueError) as exc:
        raise HTTPException(503, f"NSE instrument master unavailable: {exc}") from None

    def run():
        cache = HistoricalCache()
        try:
            shadow = _shadow()
            return shadow.run(
                budget_inr=budget,
                instruments=instruments,
                baseline_symbols=baseline,
                daily_provider=resolve_daily_provider(cache, instruments, as_of),
                as_of=as_of,
            )
        finally:
            cache.close()

    try:
        result = await asyncio.to_thread(run)
    except (OSError, ValueError) as exc:
        raise HTTPException(422, f"Dynamic selection run failed: {exc}") from None
    except Exception:  # noqa: BLE001 — never leak internals; research endpoint
        raise HTTPException(503, "Dynamic selection run could not be completed.") from None
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/api/dashboard/dynamic-selection/staged-scan")
async def dynamic_selection_staged_scan(request: Request):
    """Run the configurable seven-stage research screen.

    Optional ``stage_config`` overrides thresholds. ``shortlist_size`` is
    advisory metadata only and never truncates the candidate list.
    """
    require_dashboard(request)
    payload = await dashboard_json(request, limit=16384)
    if payload.get("research_only_confirmed") is not True:
        raise HTTPException(
            422, "Set research_only_confirmed to run the staged screen.")
    raw_budget = payload.get("budget_inr")
    try:
        budget = Decimal(str(raw_budget))
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(422, "budget_inr must be a number.") from None
    if not (0 < budget <= MAX_BUDGET_INR):
        raise HTTPException(422, f"budget_inr must be between 0 and {MAX_BUDGET_INR}.")
    stage_config = payload.get("stage_config") or {}
    if not isinstance(stage_config, dict):
        raise HTTPException(422, "stage_config must be an object.")
    try:
        as_of = date.fromisoformat(payload["as_of"]) if payload.get("as_of") else None
    except (KeyError, ValueError):
        raise HTTPException(422, "as_of must be an ISO date (YYYY-MM-DD).") from None
    as_of = as_of or current_trading_date()

    try:
        instruments = HistoricalCache.load_nse_instruments(as_of=as_of)
    except FileNotFoundError:
        raise HTTPException(503, f"No dated NSE instrument master for {as_of.isoformat()}.") from None
    except (OSError, ValueError) as exc:
        raise HTTPException(503, f"NSE instrument master unavailable: {exc}") from None

    def run():
        cache = HistoricalCache()
        try:
            scanner = StagedScanner(stage_config)
            return scanner.run(
                instruments, budget_inr=budget, as_of=as_of,
                daily_provider=resolve_daily_provider(cache, instruments, as_of),
            )
        finally:
            cache.close()

    try:
        result = await asyncio.to_thread(run)
    except (OSError, ValueError) as exc:
        raise HTTPException(422, f"Staged scan failed: {exc}") from None
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "Staged scan could not be completed.") from None
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/api/dashboard/dynamic-selection/ranked-admission")
async def dynamic_selection_ranked_admission(request: Request):
    """Compare first-eligible vs ranked admission over synthetic decision cycles.

    Research only. Records who would have been admitted, rejected or displaced.
    Never computes hypothetical profit: chronological replay evidence for later
    prices does not exist yet.
    """
    require_dashboard(request)
    payload = await dashboard_json(request, limit=65536)
    if payload.get("research_only_confirmed") is not True:
        raise HTTPException(
            422, "Set research_only_confirmed to run the ranked-admission experiment.")

    concurrency = payload.get("max_concurrent_positions", 2)
    daily_entries = payload.get("max_daily_entries", 5)
    if not (isinstance(concurrency, int) and 1 <= concurrency <= 100):
        raise HTTPException(422, "max_concurrent_positions must be an integer 1-100.")
    if not (isinstance(daily_entries, int) and 1 <= daily_entries <= 200):
        raise HTTPException(422, "max_daily_entries must be an integer 1-200.")

    raw_cycles = payload.get("cycles")
    if not isinstance(raw_cycles, list) or not raw_cycles or len(raw_cycles) > 500:
        raise HTTPException(422, "cycles must be a non-empty list (max 500).")

    from backend.analytics.ranked_admission_shadow import CycleCandidate

    parsed: list[list[CycleCandidate]] = []
    for index, cycle in enumerate(raw_cycles):
        if not isinstance(cycle, list) or not cycle:
            raise HTTPException(422, f"cycles[{index}] must be a non-empty list.")
        stamp_raw = cycle[0].get("observed_at") if isinstance(cycle[0], Mapping) else None
        try:
            observed = datetime.fromisoformat(str(stamp_raw).replace("Z", "+00:00"))
            if observed.tzinfo is None:
                observed = observed.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            raise HTTPException(
                422, f"cycles[{index}][0].observed_at must be an ISO-8601 timestamp.") from None
        items: list[CycleCandidate] = []
        for raw in cycle:
            if not isinstance(raw, dict):
                raise HTTPException(422, f"cycles[{index}] entries must be objects.")
            symbol = str(raw.get("symbol") or "").strip()
            if not symbol:
                raise HTTPException(422, f"cycles[{index}] entry missing symbol.")
            score = raw.get("score")
            status = str(raw.get("evidence_status") or "fresh")
            if status not in ("fresh", "stale", "future", "missing"):
                raise HTTPException(422, f"cycles[{index}] invalid evidence_status.")
            items.append(CycleCandidate(
                symbol=symbol,
                score=float(score) if score is not None else None,
                price_paise=int(raw.get("price_paise") or 0),
                quantity=int(raw.get("quantity") or 0),
                observed_at=observed,
                strategy=str(raw.get("strategy") or "unspecified"),
                evidence_status=status,
                detail=str(raw.get("detail") or ""),
            ))
        parsed.append(items)

    try:
        as_of = date.fromisoformat(payload["as_of"]) if payload.get("as_of") else None
    except (KeyError, ValueError):
        raise HTTPException(422, "as_of must be an ISO date (YYYY-MM-DD).") from None

    def run():
        shadow = RankedAdmissionShadow()
        return shadow.replay(
            parsed,
            max_concurrent_positions=concurrency,
            max_daily_entries=daily_entries,
            as_of=as_of,
            persist=bool(payload.get("persist", True)),
        )

    try:
        result = await asyncio.to_thread(run)
    except (OSError, ValueError) as exc:
        raise HTTPException(422, f"Ranked admission run failed: {exc}") from None
    return JSONResponse(result, headers={"Cache-Control": "no-store"})