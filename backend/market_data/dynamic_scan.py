"""Research-only dynamic stock scanner for the eligible NSE cash equity universe.

Staged, explainable candidate evaluation for PAPER research. This module never
contacts a broker, never places orders and never writes the historical cache.
All market evidence arrives through injected callables so the scanner runs
offline against synthetic fixtures, cached data or (in a future authorized
phase) a rate-limited read-only provider.

Design notes
------------
* **Staged filtering** (Oracle Cloud ARM64 sized, limited API capacity):
  1. Instrument eligibility from the dated NSE master (EQ, ``nse_cm``, unit
     lot, ISIN/symbol/tick validation) — free, no requests.
  2. Cached daily evidence gate: budget affordability with modeled expenses,
     liquidity, data completeness and volatility bounds — free (local cache).
     Daily evidence must be fresh (within configured trading sessions) to avoid
     stale decisions.
  3. Optional intraday evidence (fresh two-sided quote, intraday candles) —
     expensive; only reached for stage-2 survivors and only when a provider is
     injected, with a per-scan call budget and a circuit breaker so a throttled
     or failing provider is not hammered.
  4. Opportunity scoring and ranking over available factors only.
* **No fabrication.** Every factor reports whether its evidence was available.
  Missing evidence is listed under ``missing_information`` and excluded from the
  composite instead of being scored as zero or invented. Market direction and
  sector strength are scored only when the operator supplies explicit evidence.
* **Scores are rankings, not probabilities.** The composite is a 0–100 index
  used to order candidates; it is never a probability of profit. NO SUITABLE
  STOCKS is a valid outcome.
* **Deterministic.** Identical inputs produce identical outputs; ties break by
  symbol so ranking is stable.
* **Prices are integer paise throughout, matching the codebase convention.**
* **Daily data freshness gate** based on completed NSE trading sessions. The
  scanner rejects outdated evidence for current ranking and accounts for
  weekends and exchange holidays. Historical research mode is explicit and
  separate from current-mode scanning.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Mapping, Optional, Sequence

from backend.accounting.charges import estimate_charges
from backend.core.market_time import IST, NSE_CALENDAR, current_trading_date
from backend.market_data.cache import (
    Candle,
    HistoricalCache,
    compute_indicators,
)

NO_SUITABLE_STOCKS = "NO SUITABLE STOCKS"

# Base factor weights (sum to 1.0). Evidence-gated factors (market direction,
# sector strength) are added only when the operator supplies evidence and the
# composite is renormalised over the available weights.
DEFAULT_SCAN_CONFIG = {
    # --- stage 1: eligibility ---
    # Nothing configurable: the dated master validation is fixed and conservative.
    # --- stage 2: cached daily evidence gates ---
    "min_daily_candles": 20,
    "min_avg_volume": 20_000,
    "min_completeness": 0.60,
    "max_atr_pct": 0.10,
    # --- daily data freshness gate ---
    "max_daily_session_age": 3,  # Maximum trading sessions between last candle and as_of
    "historical_research_mode": False,  # Explicit opt-in for historical analysis
    # --- stage 3: optional intraday evidence gates ---
    "max_quote_age_seconds": 60,
    "max_spread_bps": 100.0,
    "min_depth_shares": 50,
    # --- stage 4: scoring weights (base factors, sum 1.0) ---
    "weight_liquidity": 0.20,
    "weight_trend_strength": 0.15,
    "weight_volatility_fit": 0.15,
    "weight_intraday_movement": 0.15,
    "weight_opening_range": 0.10,
    "weight_risk_adjusted": 0.15,
    "weight_cost_efficiency": 0.05,
    "weight_data_quality": 0.05,
    # Evidence-gated factors (only when evidence is supplied).
    "weight_market_direction": 0.10,
    "weight_sector_strength": 0.05,
    # --- selection ---
    "max_selected": 10,
    "min_score": 25.0,
    # --- request budget (provider circuit breaking) ---
    "max_provider_failures": 3,
    "quote_call_budget": 0,
    "intraday_candle_call_budget": 0,
}

FACTOR_ORDER = (
    "liquidity",
    "trend_strength",
    "volatility_fit",
    "intraday_movement",
    "opening_range",
    "risk_adjusted",
    "cost_efficiency",
    "data_quality",
    "market_direction",
    "sector_strength",
)


@dataclass(frozen=True)
class FactorEvidence:
    """One ranking factor with its value, score and availability."""

    name: str
    available: bool
    value: Optional[float]
    score: Optional[float]  # 0-100; None when unavailable
    weight: float
    note: str

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "available": self.available,
            "value": round(self.value, 6) if self.value is not None else None,
            "score": round(self.score, 4) if self.score is not None else None,
            "weight": self.weight,
            "note": self.note,
        }


@dataclass(frozen=True)
class StrategyFit:
    """Deterministic suitability of a candidate for one registered strategy."""

    strategy: str
    suitable: Optional[bool]  # None = unknown (missing evidence), never guessed
    reason: str
    missing: tuple = ()

    def to_dict(self) -> dict:
        return {
            "strategy": self.strategy,
            "suitable": self.suitable,
            "reason": self.reason,
            "missing": list(self.missing),
        }


@dataclass
class CandidateEvaluation:
    """Full explainable evaluation of one instrument."""

    symbol: str
    token: str
    name: Optional[str]
    eligible: bool
    eligible_reason: Optional[str]
    selected: bool
    rank: int
    score: Optional[float]
    factors: dict
    rejection_reason: Optional[str]
    data_freshness: dict
    estimated_costs: dict
    risk_indicators: dict
    missing_information: list
    strategy_fit: dict
    quantity_available: Optional[int]

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "token": self.token,
            "name": self.name,
            "eligible": self.eligible,
            "eligible_reason": self.eligible_reason,
            "selected": self.selected,
            "rank": self.rank,
            "score": round(self.score, 4) if self.score is not None else None,
            "factors": {name: factor.to_dict() for name, factor in self.factors.items()},
            "rejection_reason": self.rejection_reason,
            "data_freshness": self.data_freshness,
            "estimated_costs": self.estimated_costs,
            "risk_indicators": self.risk_indicators,
            "missing_information": list(self.missing_information),
            "strategy_fit": {name: fit.to_dict() for name, fit in self.strategy_fit.items()},
            "quantity_available": self.quantity_available,
        }


@dataclass
class ScanReport:
    """Complete scanner output. Persisted by the shadow runner; read by the API."""

    as_of: date
    budget_inr: Decimal
    config: dict
    master_total: int
    eligible_total: int
    evaluated: int
    selected: list
    rejected: list
    missing_data_counts: dict
    provider_stats: dict
    market_direction: Optional[dict]
    sector_strength: Optional[dict]
    no_suitable_stocks: bool
    disclosures: list
    as_of_timestamp: str
    coverage_report: dict
    admission_order: list[str]

    def to_dict(self) -> dict:
        return {
            "as_of": self.as_of.isoformat(),
            "generated_at": self.as_of_timestamp,
            "budget_inr": str(self.budget_inr),
            "config": self.config,
            "master_total": self.master_total,
            "eligible_total": self.eligible_total,
            "evaluated": self.evaluated,
            "selected_count": len(self.selected),
            "rejected_count": len(self.rejected),
            "selected": [item.to_dict() for item in self.selected],
            "rejected": [item.to_dict() for item in self.rejected],
            "missing_data_counts": self.missing_data_counts,
            "provider_stats": self.provider_stats,
            "market_direction": self.market_direction,
            "sector_strength": self.sector_strength,
            "no_suitable_stocks": self.no_suitable_stocks,
            "outcome": NO_SUITABLE_STOCKS if self.no_suitable_stocks else "CANDIDATES SELECTED",
            "disclosures": self.disclosures,
            "coverage_report": self.coverage_report,
            "admission_order": self.admission_order,
        }


def _clamp(value, low=0.0, high=100.0):
    return max(low, min(high, value))


def _round_trip_fees_paise(price_paise: int, quantity: int) -> int:
    """Modeled MIS round-trip fees in paise for ``quantity`` shares at price."""
    price = Decimal(price_paise) / Decimal(100)
    buy = Decimal(estimate_charges("MIS", "B", price, quantity)["total"])
    sell = Decimal(estimate_charges("MIS", "S", price, quantity)["total"])
    return int(((buy + sell) * 100).to_integral_value(rounding="ROUND_HALF_UP"))


def affordable_quantity(budget_inr: Decimal, price_paise: int) -> int:
    """Largest quantity whose purchase cost plus modeled buy expenses fits the budget.

    Returns 0 when even one share plus modeled buy charges exceeds the budget.
    """
    budget = Decimal(str(budget_inr))
    if price_paise <= 0 or budget <= 0:
        return 0
    budget_paise = int((budget * 100).to_integral_value(rounding="ROUND_DOWN"))
    low, high = 0, 1
    # Exponential probe then binary search: cost is monotone in quantity.
    while high * price_paise + _round_trip_fees_paise(price_paise, high) <= budget_paise:
        low = high
        high *= 2
        if high > 10**7:
            break
    while low + 1 < high:
        mid = (low + high) // 2
        if mid * price_paise + _round_trip_fees_paise(price_paise, mid) <= budget_paise:
            low = mid
        else:
            high = mid
    return low


class _ProviderGuard:
    """Counts calls/failures and circuit-breaks a failing provider.

    A throttled or broken provider must never be hammered and must never stop
    the scan: after ``max_failures`` consecutive exceptions the provider is
    disabled for the rest of the scan and its evidence is reported missing.
    """

    def __init__(self, name: str, budget: int, max_failures: int):
        self.name = name
        self.budget = max(0, budget)
        self.max_failures = max(1, max_failures)
        self.calls = 0
        self.failures = 0
        self.consecutive_failures = 0
        self.disabled = False
        self.last_error: Optional[str] = None

    def allowed(self) -> bool:
        return not self.disabled and self.calls < self.budget

    def note_success(self):
        self.consecutive_failures = 0
        self.last_error = None

    def note_failure(self, error: str):
        self.failures += 1
        self.consecutive_failures += 1
        self.last_error = error
        if self.consecutive_failures >= self.max_failures:
            self.disabled = True

    def stats(self) -> dict:
        return {
            "calls": self.calls,
            "failures": self.failures,
            "budget": self.budget,
            "disabled": self.disabled,
            "last_error": self.last_error,
        }


class DynamicScanner:
    """Staged, explainable, offline dynamic candidate scanner.

    Providers (all optional, all injected):

    * ``daily_candles(token)`` — sequence of daily candles up to ``as_of``.
    * ``intraday_candles(token)`` — sequence of one-minute candles for ``as_of``.
    * ``quotes(token)`` — fresh two-sided quote mapping with ``timestamp``,
      ``bid``, ``ask``, ``bid_size``, ``ask_size`` (rupee values as strings or
      Decimals, matching ``live_feed.KotakReadOnlyMarketData.quotes`` rows).
    * ``coverage(token)`` — optional ``coverage_in_window``-style mapping.

    ``market_evidence`` and ``sector_map`` are the only sources of market
    direction and sector strength. Without them those factors are unavailable
    and reported as missing information; nothing is fabricated.
    """

    def __init__(
        self,
        instruments: Mapping[str, dict],
        *,
        config: Optional[Mapping[str, object]] = None,
        daily_candles: Optional[Callable[[str], Sequence[Candle]]] = None,
        intraday_candles: Optional[Callable[[str], Sequence[Candle]]] = None,
        quotes: Optional[Callable[[str], Mapping]] = None,
        coverage: Optional[Callable[[str], Mapping]] = None,
        market_evidence: Optional[Mapping[str, object]] = None,
        sector_map: Optional[Mapping[str, str]] = None,
        sector_performance: Optional[Mapping[str, Mapping[str, object]]] = None,
        as_of: Optional[date] = None,
        now: Optional[datetime] = None,
    ):
        self.instruments = dict(instruments or {})
        self.cfg = dict(DEFAULT_SCAN_CONFIG)
        if config:
            self.cfg.update(config)
        self._validate_config()
        self.daily_candles = daily_candles
        self.intraday_candles = intraday_candles
        self.quotes = quotes
        self.coverage = coverage
        self.market_evidence = dict(market_evidence) if market_evidence else None
        self.sector_map = dict(sector_map) if sector_map else None
        self.sector_performance = dict(sector_performance) if sector_performance else None
        self.as_of = as_of or current_trading_date()
        self.now = now or datetime.now(timezone.utc)
        if self.now.tzinfo is None:
            self.now = self.now.replace(tzinfo=timezone.utc)
        self._quote_guard = _ProviderGuard("quotes", int(self.cfg["quote_call_budget"]),
                                           int(self.cfg["max_provider_failures"]))
        self._intraday_guard = _ProviderGuard("intraday_candles",
                                              int(self.cfg["intraday_candle_call_budget"]),
                                              int(self.cfg["max_provider_failures"]))

    def _validate_config(self) -> None:
        base = sum(float(self.cfg[f"weight_{name}"]) for name in FACTOR_ORDER
                   if not name.startswith(("market_", "sector_")))
        gated = float(self.cfg["weight_market_direction"]) + float(self.cfg["weight_sector_strength"])
        if abs(base - 1.0) > 1e-9:
            raise ValueError("Base factor weights must sum to 1.0")
        if not (0.0 <= gated < 1.0):
            raise ValueError("Evidence-gated weights must be in [0, 1)")
        if not (1 <= int(self.cfg["max_selected"]) <= 100):
            raise ValueError("max_selected must be between 1 and 100")
        if float(self.cfg["min_score"]) < 0:
            raise ValueError("min_score must be non-negative")

    # ------------------------------------------------------------- providers
    def _call(self, guard: _ProviderGuard, provider: Optional[Callable], token: str,
              stage: str, stats: dict):
        """Invoke an injected provider once under budget/circuit breaking."""
        if provider is None or not guard.allowed():
            return None
        guard.calls += 1
        try:
            result = provider(token)
        except Exception as exc:  # noqa: BLE001 — provider failures are evidence gaps
            guard.note_failure(f"{type(exc).__name__}: {exc}"[:200])
            stats["failures"] = stats.get("failures", 0) + 1
            stats.setdefault("last_error", guard.last_error)
            if guard.disabled:
                stats[f"{stage}_circuit_broken"] = True
            return None
        guard.note_success()
        return result

    # ------------------------------------------------------------- eligibility
    def _eligible(self, instrument: Mapping) -> tuple[bool, Optional[str]]:
        """Re-validate one master record defensively (stage 0)."""
        if not isinstance(instrument, Mapping):
            return False, "Instrument record is not a mapping."
        symbol = instrument.get("symbol")
        token = instrument.get("token")
        if not (isinstance(symbol, str) and symbol.endswith("-EQ")):
            return False, "Symbol is not an NSE cash EQ symbol."
        if token is None or not str(token).isdigit():
            return False, "Instrument token is missing or invalid."
        if instrument.get("isin") and not isinstance(instrument["isin"], str):
            return False, "ISIN is invalid."
        return True, None

    # ---------------------------------------------------------------- factors
    def _factor_liquidity(self, avg_volume, rel_vol):
        if avg_volume is None or avg_volume <= 0:
            return FactorEvidence("liquidity", False, None, None,
                                  float(self.cfg["weight_liquidity"]),
                                  "No average volume evidence.")
        vol_score = _clamp(40.0 + 30.0 * math.log10(max(avg_volume, 1) / 20_000.0))
        if rel_vol is None:
            score = vol_score
            note = f"Average volume {avg_volume:,.0f}; relative volume unavailable."
        else:
            rv_score = _clamp(50.0 + (rel_vol - 1.0) * 50.0)
            score = 0.6 * vol_score + 0.4 * rv_score
            note = (f"Average volume {avg_volume:,.0f}; relative volume {rel_vol:.2f}x.")
        return FactorEvidence("liquidity", True, float(avg_volume), score,
                              float(self.cfg["weight_liquidity"]), note)

    def _factor_trend(self, candles, ind=None):
        """Daily-evidence trend strength: close vs EMA, EMA slope, RSI band."""
        weight = float(self.cfg["weight_trend_strength"])
        if len(candles) < 21:
            return FactorEvidence("trend_strength", False, None, None, weight,
                                  "Fewer than 21 daily candles for EMA/RSI.")
        if ind is None:
            ind = compute_indicators(candles)
        ema, rsi = ind["ema"], ind["rsi"]
        close = candles[-1].close
        if ema is None or rsi is None or not ema:
            return FactorEvidence("trend_strength", False, None, None, weight,
                                  "EMA/RSI unavailable for the candle window.")
        prior = candles[-6].close if len(candles) >= 6 else candles[0].close
        # EMA slope proxy: recent close drift over the last five sessions.
        slope = (close - prior) / prior if prior else 0.0
        score = 50.0
        if close > ema:
            score += 30.0
        score += _clamp(slope / 0.02, -1.0, 1.0) * 20.0
        if 40.0 <= rsi <= 65.0:
            score += 10.0
        elif rsi > 75.0 or rsi < 25.0:
            score -= 15.0
        value = (close - ema) / ema
        return FactorEvidence(
            "trend_strength", True, float(value), _clamp(score), weight,
            f"Close {'above' if close > ema else 'at/below'} EMA20 ({value:+.2%}); "
            f"5-day drift {slope:+.2%}; RSI {rsi:.1f}.",
        )

    def _factor_volatility_fit(self, atr_pct):
        weight = float(self.cfg["weight_volatility_fit"])
        if atr_pct is None or atr_pct <= 0:
            return FactorEvidence("volatility_fit", False, None, None, weight,
                                  "ATR unavailable; volatility fit unknown.")
        # Sweet band: reward tradable movement (0.75%-5% ATR), penalise extremes.
        low, peak, high = 0.0075, 0.02, 0.05
        if atr_pct < low:
            score = 100.0 * (atr_pct / low) * 0.5
        elif atr_pct <= peak:
            score = 50.0 + 50.0 * (atr_pct - low) / (peak - low)
        elif atr_pct <= high:
            score = 100.0 - 60.0 * (atr_pct - peak) / (high - peak)
        else:
            score = max(0.0, 40.0 - 40.0 * (atr_pct - high) / 0.05)
        return FactorEvidence("volatility_fit", True, float(atr_pct), _clamp(score), weight,
                              f"ATR {atr_pct:.2%} of price (sweet band 0.75%-5%).")

    def _factor_intraday_movement(self, intraday, as_of):
        weight = float(self.cfg["weight_intraday_movement"])
        session = [c for c in (intraday or []) if c.trade_date == as_of]
        if len(session) < 2:
            return FactorEvidence("intraday_movement", False, None, None, weight,
                                  "No intraday candles supplied for the session.")
        day_open, last_close = session[0].open, session[-1].close
        if day_open <= 0:
            return FactorEvidence("intraday_movement", False, None, None, weight,
                                  "Invalid intraday open price.")
        move = (last_close - day_open) / day_open
        high = max(c.high for c in session)
        low = min(c.low for c in session)
        position = (last_close - low) / (high - low) if high > low else 0.5
        # Long-only PAPER bias: reward positive drift, mild penalty for negative.
        score = 50.0 + _clamp(move / 0.02, -1.0, 1.0) * 40.0
        score += (position - 0.5) * 20.0
        return FactorEvidence("intraday_movement", True, float(move), _clamp(score), weight,
                              f"Session move {move:+.2%}; close at {position:.0%} of day range.")

    def _factor_opening_range(self, intraday, as_of):
        weight = float(self.cfg["weight_opening_range"])
        session = [c for c in (intraday or []) if c.trade_date == as_of]
        if not session:
            return FactorEvidence("opening_range", False, None, None, weight,
                                  "No intraday candles supplied; opening range unknown.")
        rng = HistoricalCache.opening_range(session, opening_minutes=15, trade_date=as_of)
        if rng is None:
            return FactorEvidence("opening_range", False, None, None, weight,
                                  "No traded candles in the 09:15-09:29 IST opening window.")
        price = session[-1].close
        width_pct = rng["width"] / price if price else 0.0
        score = 50.0
        if 0.003 <= width_pct <= 0.02:
            score += 25.0
        elif width_pct > 0.04:
            score -= 20.0
        last_close = session[-1].close
        if last_close > rng["high"]:
            score += 25.0
            position = "above range high (breakout)"
        elif last_close < rng["low"]:
            score -= 25.0
            position = "below range low"
        else:
            position = "inside range"
        return FactorEvidence("opening_range", True, float(width_pct), _clamp(score), weight,
                              f"Opening range width {width_pct:.2%} of price; close {position}.")

    def _factor_risk_adjusted(self, atr_paise, price_paise, quantity, spread_paise):
        """Risk-adjusted reward:risk ratio after transaction costs.

        Cost basis (shared with :meth:`_factor_cost_efficiency` so the two factors
        never disagree): modeled MIS round-trip fees for ``quantity`` shares plus
        the full bid/ask spread crossed once per share. A round trip buys at the
        ask and sells at the bid, so the full spread is the correct round-trip
        cost; the earlier ``spread/2`` form under-counted it. Fees and spread are
        counted once each here — the factors are separately *weighted* (0.15 and
        0.05), which is intentional and is not a double count of the same number.
        """
        weight = float(self.cfg["weight_risk_adjusted"])
        if not atr_paise or not price_paise or quantity < 1:
            return FactorEvidence("risk_adjusted", False, None, None, weight,
                                  "ATR, price or affordable quantity unavailable.")

        stop_dist = atr_paise
        target_dist = 2 * atr_paise

        # Calculate total transaction costs consistently
        fees_total = _round_trip_fees_paise(price_paise, quantity)

        # Spread cost: half-spread on entry and exit (round-trip)
        spread_cost = Decimal(spread_paise) * Decimal(quantity) if spread_paise else Decimal(0)

        # Total costs in paise
        total_costs_paise = Decimal(fees_total) + spread_cost

        # Net reward after costs
        gross_reward = Decimal(target_dist) * Decimal(quantity)
        net_reward = gross_reward - total_costs_paise

        # Risk is the stop distance times quantity
        risk_paise = Decimal(stop_dist) * Decimal(quantity)

        # Reward:risk ratio after costs
        ratio = float(net_reward / risk_paise) if risk_paise > 0 else 0.0

        # Score: positive ratio scores higher, capped at 100
        score = _clamp(ratio / 3.0 * 100.0) if net_reward > 0 else 0.0

        cost_per_share = float(total_costs_paise / Decimal(quantity))

        return FactorEvidence(
            "risk_adjusted", True, float(ratio), score, weight,
            f"Modeled reward:risk after costs {ratio:.2f} "
            f"(target 2x ATR, stop 1x ATR, costs {cost_per_share:.2f} paise/share).",
        )

    def _factor_cost_efficiency(self, price_paise, quantity, spread_paise):
        """Transaction cost efficiency as bps of turnover.

        Uses the identical cost basis as :meth:`_factor_risk_adjusted`: modeled
        MIS round-trip fees plus the full round-trip spread, each counted once.
        Lower cost drag scores higher.
        """
        weight = float(self.cfg["weight_cost_efficiency"])
        if not price_paise or quantity < 1:
            return FactorEvidence("cost_efficiency", False, None, None, weight,
                                  "Price or affordable quantity unavailable.")

        # Calculate all costs consistently
        fees_total = _round_trip_fees_paise(price_paise, quantity)
        spread_cost = Decimal(spread_paise) * Decimal(quantity) if spread_paise else Decimal(0)

        # Total costs and turnover
        total_costs_paise = Decimal(fees_total) + spread_cost
        turnover_paise = Decimal(price_paise) * Decimal(quantity)

        # Cost in basis points of turnover
        cost_bps = float(total_costs_paise / turnover_paise * 10_000) if turnover_paise > 0 else 0.0

        # Score: lower costs = higher score (100 - cost_bps, capped)
        score = _clamp(100.0 - cost_bps)

        return FactorEvidence("cost_efficiency", True, float(cost_bps), score, weight,
                              f"Modeled round-trip cost {cost_bps:.1f} bps of turnover.")

    def _factor_data_quality(self, completeness, candle_count):
        weight = float(self.cfg["weight_data_quality"])
        if completeness is None:
            if candle_count is None:
                return FactorEvidence("data_quality", False, None, None, weight,
                                      "No coverage or candle-count evidence.")
            completeness = min(1.0, candle_count / max(1, self._expected_days()))
            note = f"Completeness approximated from {candle_count} cached candles."
        else:
            note = f"Window completeness {completeness:.0%}."
        score = _clamp(100.0 * float(completeness))
        return FactorEvidence("data_quality", True, float(completeness), score, weight, note)

    def _lookback_days(self) -> int:
        return 90

    def _expected_days(self) -> int:
        cached = getattr(self, "_expected_days_cache", None)
        if cached is not None:
            return cached
        expected = 0
        day = self.as_of - timedelta(days=self._lookback_days())
        while day <= self.as_of:
            if NSE_CALENDAR.is_historical_trading_day(day):
                expected += 1
            day += timedelta(days=1)
        self._expected_days_cache = max(1, expected)
        return self._expected_days_cache

    def _factor_market_direction(self):
        weight = float(self.cfg["weight_market_direction"])
        evidence = self.market_evidence or {}
        direction = evidence.get("direction")
        if direction not in ("up", "down", "sideways"):
            return FactorEvidence("market_direction", False, None, None, weight,
                                  "No operator-supplied market direction evidence.")
        # Long-only PAPER bias: up favours entries, down penalises them.
        score = {"up": 100.0, "sideways": 50.0, "down": 0.0}[direction]
        source = evidence.get("source") or "unspecified"
        return FactorEvidence("market_direction", True,
                              {"up": 1.0, "sideways": 0.0, "down": -1.0}[direction],
                              score, weight,
                              f"Operator-supplied market direction '{direction}' (source: {source}).")

    def _factor_sector_strength(self, symbol):
        weight = float(self.cfg["weight_sector_strength"])
        if not self.sector_map or not self.sector_performance:
            return FactorEvidence("sector_strength", False, None, None, weight,
                                  "No operator-supplied sector map or sector performance evidence.")
        sector = self.sector_map.get(symbol)
        if not sector:
            return FactorEvidence("sector_strength", False, None, None, weight,
                                  f"No sector assignment supplied for {symbol}.")
        perf = self.sector_performance.get(sector)
        if not isinstance(perf, Mapping) or perf.get("change_pct") is None:
            return FactorEvidence("sector_strength", False, None, None, weight,
                                  f"No performance evidence supplied for sector '{sector}'.")
        change = float(perf["change_pct"])
        score = _clamp(50.0 + change / 0.02 * 50.0)
        return FactorEvidence("sector_strength", True, change, score, weight,
                              f"Sector '{sector}' change {change:+.2%} (operator-supplied).")

    # ------------------------------------------------------------- evaluation
    def _session_age(self, last_date):
        """Completed NSE trading sessions strictly after ``last_date`` and up to ``as_of``.

        Same-day evidence therefore has age 0, the previous session 1, and so on.
        Weekends and exchange holidays are skipped via the verified calendar so
        a Friday candle is age 0 on Monday's pre-open scan, not age 3.
        """
        if last_date is None or last_date > self.as_of:
            return None
        age = 0
        day = last_date + timedelta(days=1)
        while day <= self.as_of:
            if NSE_CALENDAR.is_historical_trading_day(day):
                age += 1
            day += timedelta(days=1)
        return age

    def _daily_freshness_gate(self, daily):
        """Check if daily evidence is fresh enough for current ranking.

        Returns ``(status, session_age, last_date, reason)`` where ``status`` is
        ``"fresh"``, ``"stale"`` or ``"future"``.
        """
        if not daily:
            return "missing", None, None, "No daily candles provided."

        last_candle_date = daily[-1].trade_date

        # Prevent future candle leakage: an as_of scan may not see beyond itself.
        if last_candle_date > self.as_of:
            return "future", 0, last_candle_date, (
                f"Future candle excluded: {last_candle_date.isoformat()} is after as_of "
                f"{self.as_of.isoformat()}."
            )

        session_age = self._session_age(last_candle_date)

        # Historical research mode is an explicit opt-in: the age is still computed
        # and reported, but it does not reject the candidate.
        if self.cfg.get("historical_research_mode", False):
            return "fresh", session_age, last_candle_date, None

        max_age = int(self.cfg.get("max_daily_session_age", 3))
        if session_age is not None and session_age > max_age:
            return "stale", session_age, last_candle_date, (
                f"DAILY EVIDENCE STALE: {session_age} trading sessions old "
                f"(max {max_age}); last candle {last_candle_date.isoformat()}."
            )
        return "fresh", session_age, last_candle_date, None

    def _freshness(self, daily, intraday, quote, quote_age):
        freshness = {
            "daily": None,
            "intraday": None,
            "quote": None,
            "quote_age_seconds": None,
            "daily_session_age": None,
            "daily_freshness_status": None,
        }
        if daily:
            freshness["daily"] = daily[-1].trade_date.isoformat()
            status, session_age, _, _ = self._daily_freshness_gate(daily)
            freshness["daily_session_age"] = session_age
            freshness["daily_freshness_status"] = status
        if intraday:
            freshness["intraday"] = intraday[-1].trade_timestamp.astimezone(IST).isoformat()
        if quote:
            freshness["quote"] = quote.get("timestamp")
            freshness["quote_age_seconds"] = quote_age
        return freshness

    def _parse_quote(self, quote):
        """Validate an injected quote row; return None when unusable."""
        if not isinstance(quote, Mapping):
            return None
        try:
            stamp = datetime.fromisoformat(str(quote["timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            age = (self.now - stamp).total_seconds()
            bid = Decimal(str(quote["bid"]))
            ask = Decimal(str(quote["ask"]))
            bid_size = int(quote["bid_size"])
            ask_size = int(quote["ask_size"])
        except (KeyError, TypeError, ValueError, ArithmeticError):
            return None
        if not (bid > 0 and ask >= bid and bid_size > 0 and ask_size > 0):
            return None
        return {
            "stamp": stamp, "age": age,
            "bid_paise": int((bid * 100).to_integral_value(rounding="ROUND_HALF_UP")),
            "ask_paise": int((ask * 100).to_integral_value(rounding="ROUND_HALF_UP")),
            "bid_size": bid_size, "ask_size": ask_size,
        }

    def _strategy_fit(self, symbol, token, daily, intraday, as_of):
        """Deterministic suitability per registered strategy; no LLM involved."""
        fits = {}
        # opening_range: needs intraday candles with a defined opening window.
        session = [c for c in (intraday or []) if c.trade_date == as_of]
        if not session:
            fits["opening_range"] = StrategyFit(
                "opening_range", None,
                "Unknown without intraday candles; the opening-range strategy "
                "needs traded 09:15-09:29 IST bars.",
                ("intraday_candles",),
            )
        else:
            rng = HistoricalCache.opening_range(session, opening_minutes=15, trade_date=as_of)
            if rng is None:
                fits["opening_range"] = StrategyFit(
                    "opening_range", False,
                    "No traded candles in the 09:15-09:29 IST opening window; "
                    "no opening range is defined.",
                )
            else:
                width_pct = rng["width"] / session[-1].close if session[-1].close else 0
                fits["opening_range"] = StrategyFit(
                    "opening_range", True,
                    f"Opening range defined ({rng['bars']} bars, width {width_pct:.2%} "
                    "of price); breakout evaluation possible.",
                )
        # momentum: needs >= 21 daily candles for EMA/RSI/ATR.
        if len(daily or []) < 21:
            fits["momentum"] = StrategyFit(
                "momentum", None if not daily else False,
                (f"Only {len(daily or [])} daily candles; momentum needs 21 "
                 "(EMA20/RSI14/ATR14)." if daily else
                 "No daily candles supplied; momentum suitability unknown."),
                () if daily else ("daily_candles",),
            )
        else:
            ind = compute_indicators(daily)
            ema, rsi = ind["ema"], ind["rsi"]
            close = daily[-1].close
            if ema is None or rsi is None:
                fits["momentum"] = StrategyFit(
                    "momentum", None, "EMA/RSI could not be computed.", ("indicators",))
            else:
                above = close > ema
                fits["momentum"] = StrategyFit(
                    "momentum", True,
                    f"Close {'above' if above else 'below'} EMA20, RSI {rsi:.1f}; "
                    "momentum evaluation possible.",
                )
        # vwap: needs daily history plus intraday candles for session VWAP.
        if len(daily or []) < 21:
            fits["vwap"] = StrategyFit(
                "vwap", None if not daily else False,
                (f"Only {len(daily or [])} daily candles; VWAP strategy needs 21."
                 if daily else "No daily candles supplied; VWAP suitability unknown."),
                () if daily else ("daily_candles",),
            )
        elif not session:
            fits["vwap"] = StrategyFit(
                "vwap", None,
                "Unknown without intraday candles; session VWAP is computed "
                "from today's traded minutes.",
                ("intraday_candles",),
            )
        else:
            vwap = HistoricalCache.session_vwap(session, as_of)
            if vwap is None:
                fits["vwap"] = StrategyFit(
                    "vwap", False, "Session VWAP unavailable (no traded volume).")
            else:
                fits["vwap"] = StrategyFit(
                    "vwap", True,
                    f"Session VWAP {vwap / 100:.2f} available from {len(session)} "
                    "traded minutes; reversion evaluation possible.",
                )
        return fits

    def scan(self, budget_inr) -> ScanReport:
        """Run the full staged scan for one virtual budget."""
        budget = Decimal(str(budget_inr))
        if not (0 < budget <= Decimal("1000000000")):
            raise ValueError("Budget must be a positive amount up to 1e9 INR.")
        provider_stats: dict = {"failures": 0}
        master_total = len(self.instruments)
        missing_data_counts: dict = {}
        evaluations: list[CandidateEvaluation] = []
        seen_symbols: dict[str, str] = {}
        evaluated_count = 0  # instruments whose evidence evaluation was attempted

        def note_missing(reason: str):
            missing_data_counts[reason] = missing_data_counts.get(reason, 0) + 1

        # Per-candidate coverage tallies. These are the only source for the
        # coverage report so no metric can silently alias a larger population.
        tallies = {
            "with_historical_evidence": 0,
            "with_fresh_evidence": 0,
            "scored": 0,
            "missing_data": 0,
            "stale_excluded": 0,
            "future_excluded": 0,
        }

        for token, instrument in self.instruments.items():
            ok, reason = self._eligible(instrument)
            if not ok:
                evaluations.append(CandidateEvaluation(
                    symbol=str(instrument.get("symbol") or token) if isinstance(instrument, Mapping) else str(token),
                    token=str(token), name=None,
                    eligible=False, eligible_reason=reason, selected=False, rank=0,
                    score=None, factors={}, rejection_reason=reason,
                    data_freshness={}, estimated_costs={}, risk_indicators={},
                    missing_information=[], strategy_fit={}, quantity_available=None,
                ))
                continue
            symbol = str(instrument["symbol"])
            if symbol in seen_symbols:
                evaluations.append(CandidateEvaluation(
                    symbol=symbol, token=str(token), name=instrument.get("name"),
                    eligible=False, eligible_reason=None, selected=False, rank=0,
                    score=None, factors={},
                    rejection_reason=f"Duplicate symbol in universe (first seen for token {seen_symbols[symbol]}).",
                    data_freshness={}, estimated_costs={}, risk_indicators={},
                    missing_information=[], strategy_fit={}, quantity_available=None,
                ))
                note_missing("duplicate_symbol")
                continue
            seen_symbols[symbol] = str(token)
            evaluated_count += 1
            evaluation = self._evaluate_symbol(
                symbol, str(token), instrument, budget,
                provider_stats, note_missing, tallies,
            )
            evaluations.append(evaluation)

        eligible_items = [item for item in evaluations if item.eligible]
        # `evaluated` counts instruments whose evidence evaluation was attempted
        # (stage-0 eligible, non-duplicate), whether or not they passed the gates.
        # Rank eligible candidates by score (desc), then symbol for stability.
        ranked = sorted(
            (item for item in eligible_items if item.score is not None),
            key=lambda item: (-item.score, item.symbol),
        )
        selected: list[CandidateEvaluation] = []
        for rank, item in enumerate(ranked, start=1):
            if rank <= int(self.cfg["max_selected"]) and item.score >= float(self.cfg["min_score"]):
                item.selected = True
                item.rank = rank
                selected.append(item)
            else:
                item.selected = False
                item.rank = 0
                item.rejection_reason = (
                    f"Out-ranked (score {item.score:.2f} below cutoff {float(self.cfg['min_score']):.2f} "
                    f"or outside top {self.cfg['max_selected']})."
                )
        selected_set = {id(item) for item in selected}
        rejected = [item for item in evaluations if id(item) not in selected_set]
        # Keep deterministic output order for rejected items.
        rejected.sort(key=lambda item: item.symbol)

        provider_stats["quotes"] = {**self._quote_guard.stats(),
                                    "configured": self.quotes is not None}
        provider_stats["intraday_candles"] = {**self._intraday_guard.stats(),
                                              "configured": self.intraday_candles is not None}
        no_suitable = not selected
        if no_suitable:
            note_missing("no_suitable_stocks")
        market_direction = None
        sector_strength = None
        if self.market_evidence:
            market_direction = {
                "direction": self.market_evidence.get("direction"),
                "source": self.market_evidence.get("source"),
                "evidence": self.market_evidence.get("evidence"),
            }
        if self.sector_map and self.sector_performance:
            sector_strength = {
                "sectors": {
                    sector: dict(perf)
                    for sector, perf in self.sector_performance.items()
                    if isinstance(perf, Mapping)
                },
                "source": (self.sector_performance.get("__source__")
                           if isinstance(self.sector_performance, Mapping) else None),
            }

        # Build comprehensive coverage report from measured per-candidate tallies.
        coverage_report = self._build_coverage_report(
            master_total=master_total,
            eligible_total=len(seen_symbols),
            evaluated=evaluated_count,
            selected_count=len(selected),
            rejected_count=len(rejected),
            missing_data_counts=missing_data_counts,
            provider_stats=provider_stats,
            tallies=tallies,
        )

        report = ScanReport(
            as_of=self.as_of,
            budget_inr=budget,
            config=dict(self.cfg),
            master_total=master_total,
            eligible_total=len(seen_symbols),
            evaluated=evaluated_count,
            selected=selected,
            rejected=rejected,
            missing_data_counts=missing_data_counts,
            provider_stats=provider_stats,
            market_direction=market_direction,
            sector_strength=sector_strength,
            no_suitable_stocks=no_suitable,
            disclosures=[
                "PAPER research only. No orders are placed and no broker is contacted by this scanner.",
                "Ranking scores are 0-100 composite indices used to order candidates; "
                "they are not probabilities of profit.",
                "Factors whose evidence is unavailable are excluded from the composite "
                "and listed under missing_information; nothing is fabricated.",
                "Market direction and sector strength are scored only when the operator "
                "supplies explicit evidence.",
                "NO SUITABLE STOCKS is a valid outcome when no candidate passes the gates "
                "or the minimum score.",
                "Shadow evaluation only: selections never change baseline trades, positions, "
                "risk limits or orders.",
            ],
            as_of_timestamp=self.now.astimezone(timezone.utc).isoformat(),
            coverage_report=coverage_report,
            admission_order=[item.symbol for item in eligible_items],
        )
        return report

    def _build_coverage_report(self, master_total, eligible_total, evaluated,
                               selected_count, rejected_count, missing_data_counts,
                               provider_stats, tallies):
        """Build the scanner coverage report.

        Every figure here is *measured* from ``tallies`` (a per-candidate record
        of what each instrument actually reached), not inferred from a counter
        that may never have been written. A metric with no evidence is 0, never
        an alias of a larger population.
        """
        quote_stats = provider_stats.get("quotes") or {}
        intraday_stats = provider_stats.get("intraday_candles") or {}

        def exhaustion(stats):
            """Distinguish 'no provider configured' from a genuinely spent budget."""
            if not stats.get("configured"):
                return "not_configured"
            budget = int(stats.get("budget", 0))
            if budget <= 0:
                return "not_configured"
            if stats.get("disabled"):
                return "circuit_broken"
            if int(stats.get("calls", 0)) >= budget:
                return "exhausted"
            return "available"

        with_history = tallies["with_historical_evidence"]
        with_fresh = tallies["with_fresh_evidence"]
        scored = tallies["scored"]
        quote_state = exhaustion(quote_stats)
        intraday_state = exhaustion(intraday_stats)

        pct = lambda n, d: round(n / d * 100.0, 2) if d else 0.0
        return {
            "total_master_instruments": master_total,
            "eligible_instruments": eligible_total,
            "instruments_with_historical_evidence": with_history,
            "instruments_with_fresh_historical_evidence": with_fresh,
            "instruments_actually_scored": scored,
            "instruments_missing_data": tallies["missing_data"],
            "instruments_excluded_stale_evidence": tallies["stale_excluded"],
            "instruments_excluded_future_evidence": tallies["future_excluded"],
            "quote_budget_state": quote_state,
            "quote_budget_exhausted": quote_state == "exhausted",
            "intraday_budget_state": intraday_state,
            "intraday_budget_exhausted": intraday_state == "exhausted",
            "selected_instruments": selected_count,
            "rejected_instruments": rejected_count,
            "coverage_percentage": pct(with_fresh, eligible_total),
            "historical_coverage_percentage": pct(with_history, eligible_total),
            "scored_coverage_percentage": pct(scored, eligible_total),
            "missing_data_breakdown": dict(missing_data_counts),
        }

    def _evaluate_symbol(self, symbol, token, instrument, budget,
                         provider_stats, note_missing, tallies=None) -> CandidateEvaluation:
        missing: list[str] = []
        cfg = self.cfg
        if tallies is None:  # defensive: keep older callers working
            tallies = {"with_historical_evidence": 0, "with_fresh_evidence": 0,
                       "scored": 0, "missing_data": 0, "stale_excluded": 0,
                       "future_excluded": 0}

        def _tally(key):
            tallies[key] = tallies.get(key, 0) + 1

        # --- stage 2: cached daily evidence (free, local) ---
        try:
            daily = self.daily_candles(token) if self.daily_candles else None
        except Exception as exc:  # noqa: BLE001
            daily = None
            provider_stats["failures"] = provider_stats.get("failures", 0) + 1
            missing.append(f"Daily candle lookup failed: {type(exc).__name__}")
            note_missing("daily_candles_failed")
            _tally("missing_data")
        if daily is not None:
            daily = list(daily)
        if not daily:
            missing.append("No cached daily history.")
            note_missing("daily_history_missing")
            _tally("missing_data")
            return self._rejected_candidate(
                symbol, token, instrument, "No cached daily history.", missing, None)

        _tally("with_historical_evidence")

        # --- daily data freshness gate ---
        status, session_age, last_date, freshness_reason = self._daily_freshness_gate(daily)
        if status == "stale":
            note_missing("stale_daily_evidence")
            _tally("stale_excluded")
            _tally("missing_data")
            return self._rejected_candidate(
                symbol, token, instrument, freshness_reason, missing, daily)
        if status == "future":
            note_missing("future_daily_evidence")
            _tally("future_excluded")
            _tally("missing_data")
            return self._rejected_candidate(
                symbol, token, instrument, freshness_reason, missing, daily)
        _tally("with_fresh_evidence")

        if len(daily) < int(cfg["min_daily_candles"]):
            return self._rejected_candidate(
                symbol, token, instrument,
                f"Insufficient daily history ({len(daily)} candles < {cfg['min_daily_candles']}).",
                missing, daily)
        ind = compute_indicators(daily)
        price_paise = daily[-1].close
        avg_volume = ind["average_volume"]
        atr = ind["atr"]
        atr_pct = (atr / price_paise) if (atr and price_paise) else None
        rel_vol = None
        if avg_volume:
            rel_vol = daily[-1].volume / avg_volume

        # Coverage (optional provider; approximated from candles otherwise).
        completeness = None
        if self.coverage is not None:
            try:
                cov = self.coverage(token)
                if isinstance(cov, Mapping):
                    completeness = cov.get("completeness_window")
            except Exception:  # noqa: BLE001
                note_missing("coverage_failed")
        if completeness is None:
            completeness = min(1.0, len(daily) / self._expected_days())

        # Budget affordability with modeled expenses.
        quantity = affordable_quantity(budget, price_paise)
        if quantity < 1:
            return self._rejected_candidate(
                symbol, token, instrument,
                f"Budget below one share plus modeled costs "
                f"(share at INR {price_paise / 100:.2f}, budget INR {budget}).",
                missing, daily, price_paise=price_paise)
        if avg_volume is None:
            return self._rejected_candidate(
                symbol, token, instrument, "Average volume unavailable.", missing, daily,
                price_paise=price_paise, quantity=quantity)
        if avg_volume < cfg["min_avg_volume"]:
            return self._rejected_candidate(
                symbol, token, instrument,
                f"Average volume below {int(cfg['min_avg_volume']):,}.",
                missing, daily, price_paise=price_paise, quantity=quantity)
        if completeness < float(cfg["min_completeness"]):
            return self._rejected_candidate(
                symbol, token, instrument,
                f"Data completeness below {float(cfg['min_completeness']):.0%}.",
                missing, daily, price_paise=price_paise, quantity=quantity)
        if atr_pct is not None and atr_pct > float(cfg["max_atr_pct"]):
            return self._rejected_candidate(
                symbol, token, instrument,
                f"ATR% above {float(cfg['max_atr_pct']):.0%}.",
                missing, daily, price_paise=price_paise, quantity=quantity)

        # --- stage 3: optional intraday evidence (budgeted, circuit-broken) ---
        quote = None
        if self.quotes is not None:
            raw = self._call(self._quote_guard, self.quotes, token, "quotes", provider_stats)
            quote = self._parse_quote(raw) if raw is not None else None
            if raw is not None and quote is None:
                missing.append("Quote present but invalid; treated as missing.")
                note_missing("quote_invalid")
            if raw is None and self._quote_guard.allowed():
                missing.append("Quote unavailable.")
                note_missing("quote_missing")
        else:
            missing.append("Quote provider not configured.")
            note_missing("quote_missing")
        spread_paise = None
        if quote is not None:
            if quote["age"] > float(cfg["max_quote_age_seconds"]):
                return self._rejected_candidate(
                    symbol, token, instrument,
                    f"Stale quote (age {quote['age']:.0f}s > {cfg['max_quote_age_seconds']}s).",
                    missing, daily, price_paise=price_paise, quantity=quantity,
                    quote=quote)
            spread_paise = quote["ask_paise"] - quote["bid_paise"]
            spread_bps = spread_paise / quote["bid_paise"] * 10_000
            if spread_bps > float(cfg["max_spread_bps"]):
                return self._rejected_candidate(
                    symbol, token, instrument,
                    f"Spread above {cfg['max_spread_bps']} bps ({spread_bps:.1f} bps).",
                    missing, daily, price_paise=price_paise, quantity=quantity,
                    quote=quote)
            if min(quote["bid_size"], quote["ask_size"]) < int(cfg["min_depth_shares"]):
                return self._rejected_candidate(
                    symbol, token, instrument,
                    f"Depth below {cfg['min_depth_shares']} shares.",
                    missing, daily, price_paise=price_paise, quantity=quantity,
                    quote=quote)

        intraday = None
        if self.intraday_candles is not None:
            raw = self._call(self._intraday_guard, self.intraday_candles, token,
                             "intraday_candles", provider_stats)
            if raw is None:
                missing.append("Intraday candles unavailable.")
                note_missing("intraday_missing")
            else:
                try:
                    intraday = list(raw)
                except TypeError:
                    intraday = None
                    missing.append("Intraday candles malformed; treated as missing.")
                    note_missing("intraday_invalid")
        else:
            missing.append("Intraday candle provider not configured.")
            note_missing("intraday_missing")

        # --- stage 4: scoring over available factors ---
        factors = {
            "liquidity": self._factor_liquidity(avg_volume, rel_vol),
            "trend_strength": self._factor_trend(daily, ind),
            "volatility_fit": self._factor_volatility_fit(atr_pct),
            "intraday_movement": self._factor_intraday_movement(intraday, self.as_of),
            "opening_range": self._factor_opening_range(intraday, self.as_of),
            "risk_adjusted": self._factor_risk_adjusted(atr, price_paise, quantity, spread_paise),
            "cost_efficiency": self._factor_cost_efficiency(price_paise, quantity, spread_paise),
            "data_quality": self._factor_data_quality(completeness, len(daily)),
            "market_direction": self._factor_market_direction(),
            "sector_strength": self._factor_sector_strength(symbol),
        }
        available = [f for f in factors.values() if f.available and f.score is not None]
        weight_sum = sum(f.weight for f in available)
        if self.cfg.get("reserve_missing_sector_weight") and not factors["sector_strength"].available:
            weight_sum += factors["sector_strength"].weight
        if available and weight_sum > 0:
            score = sum(f.score * f.weight for f in available) / weight_sum
            _tally("scored")
        else:
            score = None  # no factor evidence at all: cannot rank, do not fabricate
            note_missing("unscored_no_factor_evidence")
        for name, factor in factors.items():
            if not factor.available:
                missing.append(f"Factor unavailable: {factor.note}")

        freshness = self._freshness(daily, intraday, quote,
                                    quote["age"] if quote else None)
        fees = _round_trip_fees_paise(price_paise, quantity)
        costs = {
            "reference_price_inr": round(price_paise / 100.0, 2),
            "quantity_available": quantity,
            "round_trip_fees_inr": round(fees / 100.0, 2),
            "spread_paise": spread_paise,
            "budget_utilization": round(float(quantity * price_paise + fees) / float(budget * 100), 4)
            if budget > 0 else None,
        }
        risks = {
            "atr_pct": round(atr_pct, 4) if atr_pct is not None else None,
            "volatility": ind["volatility"],
            "rsi": round(ind["rsi"], 2) if ind["rsi"] is not None else None,
            "spread_bps": round(spread_paise / (price_paise) * 10_000, 2)
            if spread_paise is not None else None,
        }
        return CandidateEvaluation(
            symbol=symbol,
            token=token,
            name=instrument.get("name"),
            eligible=True,
            eligible_reason=None,
            selected=False,
            rank=0,
            score=score,
            factors=factors,
            rejection_reason=None,
            data_freshness=freshness,
            estimated_costs=costs,
            risk_indicators=risks,
            missing_information=missing,
            strategy_fit=self._strategy_fit(symbol, token, daily, intraday, self.as_of),
            quantity_available=quantity,
        )

    def _rejected_candidate(self, symbol, token, instrument, reason, missing,
                            daily, price_paise=None, quantity=None, quote=None) -> CandidateEvaluation:
        freshness = self._freshness(
            daily, None, quote, quote["age"] if quote else None)
        return CandidateEvaluation(
            symbol=symbol,
            token=token,
            name=instrument.get("name") if isinstance(instrument, Mapping) else None,
            eligible=False,
            eligible_reason=None,
            selected=False,
            rank=0,
            score=None,
            factors={},
            rejection_reason=reason,
            data_freshness=freshness,
            estimated_costs={},
            risk_indicators={},
            missing_information=list(missing),
            strategy_fit={},
            quantity_available=quantity,
        )
