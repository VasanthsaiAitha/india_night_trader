"""Deterministic stock relative strength (Phase 3).

Research-only shadow engine. Calculates where evidence exists:

* Stock versus NIFTY performance
* Stock versus sector performance
* Relative volume
* Trend consistency
* Volatility-adjusted strength
* Liquidity
* Transaction costs

Timestamps are matched and periods are kept comparable so no look-ahead or
mixed-horizon comparison is made. Missing or stale evidence yields absence
rather than a fabricated value.

Disabled by default: nothing runs unless an explicit caller invokes the engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Mapping, Optional, Sequence

from backend.core.market_time import IST, current_trading_date
from backend.market_data.cache import Candle
from backend.analytics.intelligence_common import (
    CALCULATED,
    OFFICIAL,
    clamp, dated_candles, aligned_momentum,
    rate_of_change,
    returns_list,
    volatility_band,
    volatility_of_returns,
)

TRANSACTION_COST_BPS = 10.0  # modeled round-trip cost in bps for liquidity scoring


@dataclass
class StockStrength:
    """Relative strength evaluation for one stock."""

    symbol: str
    sector: Optional[str]
    available: bool
    source: str  # calculated | missing
    vs_nifty_pct: Optional[float] = None
    vs_nifty_score: Optional[float] = None
    vs_sector_pct: Optional[float] = None
    vs_sector_score: Optional[float] = None
    relative_volume: Optional[float] = None
    relative_volume_score: Optional[float] = None
    trend_consistency: Optional[float] = None
    trend_consistency_score: Optional[float] = None
    volatility_adjusted_strength: Optional[float] = None
    volatility_adjusted_score: Optional[float] = None
    liquidity_score: Optional[float] = None
    transaction_cost_bps: Optional[float] = None
    composite_score: Optional[float] = None
    composite_rank: Optional[int] = None
    candle_count: int = 0
    last_date: Optional[date] = None
    session_age: Optional[int] = None
    fresh: bool = False
    missing: list[str] = None  # type: ignore[assignment]

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "sector": self.sector,
            "available": self.available,
            "source": self.source,
            "vs_nifty_pct": round(self.vs_nifty_pct, 6) if self.vs_nifty_pct is not None else None,
            "vs_nifty_score": round(self.vs_nifty_score, 2) if self.vs_nifty_score is not None else None,
            "vs_sector_pct": round(self.vs_sector_pct, 6) if self.vs_sector_pct is not None else None,
            "vs_sector_score": round(self.vs_sector_score, 2) if self.vs_sector_score is not None else None,
            "relative_volume": round(self.relative_volume, 4) if self.relative_volume is not None else None,
            "relative_volume_score": round(self.relative_volume_score, 2) if self.relative_volume_score is not None else None,
            "trend_consistency": round(self.trend_consistency, 4) if self.trend_consistency is not None else None,
            "trend_consistency_score": round(self.trend_consistency_score, 2) if self.trend_consistency_score is not None else None,
            "volatility_adjusted_strength": round(self.volatility_adjusted_strength, 6) if self.volatility_adjusted_strength is not None else None,
            "volatility_adjusted_score": round(self.volatility_adjusted_score, 2) if self.volatility_adjusted_score is not None else None,
            "liquidity_score": round(self.liquidity_score, 2) if self.liquidity_score is not None else None,
            "transaction_cost_bps": round(self.transaction_cost_bps, 4) if self.transaction_cost_bps is not None else None,
            "composite_score": round(self.composite_score, 2) if self.composite_score is not None else None,
            "composite_rank": self.composite_rank,
            "candle_count": self.candle_count,
            "last_date": self.last_date.isoformat() if self.last_date else None,
            "session_age": self.session_age,
            "fresh": self.fresh,
            "missing": list(self.missing or []),
        }


DEFAULT_CONFIG = {
    # Maximum trading sessions between last stock candle and as_of.
    "max_daily_session_age": 3,
    # Minimum candles required for relative strength.
    "min_candles": 21,
    # Momentum window (days) for stock vs index/sector comparison.
    "momentum_window": 5,
    # Volatility window (days).
    "volatility_window": 20,
    # Trend consistency window (days).
    "trend_window": 10,
    # Liquidity: minimum average volume.
    "min_avg_volume": 50_000,
    # Composite weights (sum to 1.0 over available factors).
    "weight_vs_nifty": 0.25,
    "weight_vs_sector": 0.20,
    "weight_relative_volume": 0.15,
    "weight_trend_consistency": 0.15,
    "weight_volatility_adjusted": 0.15,
    "weight_liquidity": 0.10,
}


class StockRelativeStrengthEngine:
    """Evaluates individual stock relative strength deterministically."""

    def __init__(self, *,
                 config: Optional[Mapping[str, object]] = None,
                 now: Optional[datetime] = None):
        self.cfg = dict(DEFAULT_CONFIG)
        if config:
            self.cfg.update(config)
        self.now = now or datetime.now(timezone.utc)
        if self.now.tzinfo is None:
            self.now = self.now.replace(tzinfo=timezone.utc)

    # --------------------------------------------------------------- entry point
    def evaluate(self, *,
                 stock_candles: Mapping[str, Sequence[Candle]],
                 sector_candles: Mapping[str, Sequence[Candle]],
                 nifty_candles: Sequence[Candle],
                 sector_of: Mapping[str, str],
                 as_of: Optional[date] = None) -> dict:
        """Run relative strength for every stock in ``stock_candles``.

        ``sector_candles`` maps sector name -> sector index/proxy candles.
        ``sector_of`` maps symbol -> sector name. ``nifty_candles`` is the
        NIFTY 50 reference.
        """
        as_of = as_of or current_trading_date()

        nifty_momentum = self._momentum(nifty_candles, as_of)
        results: dict[str, StockStrength] = {}

        for symbol, candles in stock_candles.items():
            results[symbol] = self._evaluate_stock(
                symbol, sector_of.get(symbol), list(candles),
                sector_candles, nifty_candles, nifty_momentum, as_of)

        # Composite ranking over available composites.
        self._rank_composites(results)

        return {
            "as_of": as_of.isoformat(),
            "stocks": {symbol: s.to_dict() for symbol, s in results.items()},
            "ranking": [
                {"symbol": s.symbol, "rank": s.composite_rank,
                 "composite_score": s.composite_score}
                for s in sorted(
                    (s for s in results.values()
                     if s.composite_score is not None),
                    key=lambda s: (-s.composite_score, s.symbol))
            ],
            "disclosures": self._disclosures(),
        }

    # --------------------------------------------------------------- single stock
    def _evaluate_stock(self, symbol: str, sector: Optional[str],
                        candles: Sequence[Candle],
                        sector_candles: Mapping[str, Sequence[Candle]],
                        nifty_candles: Sequence[Candle],
                        nifty_momentum: Optional[float],
                        as_of: date) -> StockStrength:
        candles = dated_candles(candles, as_of)
        missing: list[str] = []
        max_age = int(self.cfg.get("max_daily_session_age", 3))
        min_candles = int(self.cfg.get("min_candles", 21))

        strength = StockStrength(
            symbol=symbol, sector=sector, available=False, source="calculated",
            candle_count=len(candles),
            last_date=candles[-1].trade_date if candles else None,
            session_age=self._session_age(candles[-1].trade_date, as_of) if candles else None,
            fresh=False,
            missing=[],
        )

        if not candles:
            strength.missing.append("No stock candles supplied.")
            return strength
        if not self._fresh(candles[-1].trade_date, as_of, max_age):
            strength.missing.append(
                f"Stale evidence: {candles[-1].trade_date.isoformat()} is "
                f"{strength.session_age} session(s) old (max {max_age}).")
            return strength
        if len(candles) < min_candles:
            strength.missing.append(
                f"Fewer than {min_candles} candles ({len(candles)}).")
            return strength

        strength.fresh = True
        strength.available = True
        close_series = [c.close / 100.0 for c in candles]
        close = close_series[-1]
        volumes = [c.volume for c in candles]

        # Stock vs NIFTY performance (same momentum window).
        stock_momentum = rate_of_change(close_series,
                                        int(self.cfg.get("momentum_window", 5)))
        window = int(self.cfg["momentum_window"])
        for label, benchmark in (("nifty", nifty_candles), ("sector", sector_candles.get(sector, ()))):
            difference = aligned_momentum(candles, benchmark, as_of, window)
            if difference is None:
                missing.append(f"Comparable {label.upper()} candles unavailable.")
                continue
            setattr(strength, f"vs_{label}_pct", difference)
            setattr(strength, f"vs_{label}_score", clamp(difference / 0.05 * 100, -100, 100))

        # Relative volume: last volume vs average volume.
        avg_volume = self._average_volume(volumes)
        if avg_volume and volumes[-1] > 0:
            strength.relative_volume = volumes[-1] / avg_volume
            strength.relative_volume_score = clamp(
                (strength.relative_volume - 1.0) * 100.0, -100.0, 100.0)
        elif not avg_volume:
            missing.append("Average volume unavailable for relative volume.")

        # Trend consistency: fraction of up days over the trend window.
        rets = returns_list(candles)
        trend_window = int(self.cfg.get("trend_window", 10))
        if len(rets) >= trend_window:
            up = sum(1 for r in rets[-trend_window:] if r > 0)
            strength.trend_consistency = up / trend_window
            strength.trend_consistency_score = clamp(
                (strength.trend_consistency - 0.5) * 200.0, -100.0, 100.0)
        else:
            missing.append("Insufficient returns for trend consistency.")

        # Volatility-adjusted strength: momentum / volatility.
        vol_window = int(self.cfg.get("volatility_window", 20))
        vol = volatility_of_returns(rets, vol_window)
        if stock_momentum is not None and vol is not None and vol > 0:
            strength.volatility_adjusted_strength = stock_momentum / vol
            strength.volatility_adjusted_score = clamp(
                strength.volatility_adjusted_strength / 0.5 * 100.0, -100.0, 100.0)
        elif vol is None:
            missing.append("Insufficient returns for volatility-adjusted strength.")

        # Liquidity score from average volume.
        if avg_volume:
            strength.liquidity_score = clamp(
                40.0 + 30.0 * __import__("math").log10(max(avg_volume, 1) / 50_000.0))
        else:
            missing.append("Average volume unavailable for liquidity.")

        # Transaction costs (modeled round-trip bps).
        strength.transaction_cost_bps = TRANSACTION_COST_BPS

        # Composite over available factor scores.
        factors = [
            ("weight_vs_nifty", strength.vs_nifty_score),
            ("weight_vs_sector", strength.vs_sector_score),
            ("weight_relative_volume", strength.relative_volume_score),
            ("weight_trend_consistency", strength.trend_consistency_score),
            ("weight_volatility_adjusted", strength.volatility_adjusted_score),
            ("weight_liquidity", strength.liquidity_score),
        ]
        weighted = [(self.cfg[key], score) for key, score in factors if score is not None]
        if weighted:
            weight_sum = sum(self.cfg[key] for key, _ in factors)
            if weight_sum > 0:
                strength.composite_score = sum(w * (score + 100) for w, score in weighted) / weight_sum - 100

        strength.missing = missing
        return strength

    # --------------------------------------------------------------- ranking
    def _rank_composites(self, results: Mapping[str, StockStrength]) -> None:
        ranked = sorted(
            (s for s in results.values() if s.composite_score is not None),
            key=lambda s: (-s.composite_score, s.symbol),
        )
        for position, s in enumerate(ranked, start=1):
            s.composite_rank = position

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _momentum(candles: Sequence[Candle], as_of: date) -> Optional[float]:
        usable = sorted((c for c in candles if c.trade_date <= as_of),
                        key=lambda c: c.trade_date)
        if len(usable) < 2:
            return None
        close_series = [c.close / 100.0 for c in usable]
        return rate_of_change(close_series, 5)

    @staticmethod
    def _average_volume(volumes: Sequence[int]) -> Optional[float]:
        if len(volumes) < 21:
            return None
        return sum(volumes[-21:]) / 21.0

    @staticmethod
    def _session_age(last_date: date, as_of: date) -> Optional[int]:
        if last_date > as_of:
            return None
        age = 0
        day = last_date
        while day < as_of:
            day = date.fromordinal(day.toordinal() + 1)
            from backend.core.market_time import NSE_CALENDAR
            if NSE_CALENDAR.is_historical_trading_day(day):
                age += 1
        return age

    @staticmethod
    def _fresh(last_date: date, as_of: date, max_age: int) -> bool:
        age = StockRelativeStrengthEngine._session_age(last_date, as_of)
        return age is not None and age <= max_age

    def _disclosures(self) -> list[str]:
        return [
            "Stock relative strength is PAPER research only. No orders are placed and no broker is contacted.",
            "Relative strength scores are deterministic heuristics, not validated probabilities or investment advice.",
            "Stock vs NIFTY and stock vs sector comparisons use the same momentum window and matching timestamps.",
            "Missing or stale evidence yields absence; nothing is fabricated.",
            "Transaction costs are modeled estimates, not actual broker charges.",
        ]
