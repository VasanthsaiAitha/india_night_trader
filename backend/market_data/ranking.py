"""Market-driven stock ranking and screening for NSE cash equities.

Replaces arbitrary instrument-token ordering with a market-driven ranking:
each eligible instrument is scored on liquidity, volatility, data quality and
budget fit, then screened and shortlisted. Never submits orders; read-only
research output only.

Design notes
------------
* Scores are deterministic and reproducible given the same cached candles and
  configuration.
* Screening gates (budget, liquidity, volatility, data quality) are all
  configurable. Every screened-out stock records a rejection reason.
* Look-ahead bias is avoided: indicators are computed only from cached candles
  up to and including the evaluation date; nothing fabricates future data.
* Point-in-time inputs: the ranker is given an explicit ``as_of`` date and a
  requested window. Coverage is computed for that window only, so historical
  decisions are never made with later data.
* Output is persisted as JSON under output/market-data/ so the dashboard can
  surface a "Why this stock?" explanation per symbol.
"""

from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Mapping, Optional

from backend.market_data.cache import (
    Candle,
    HistoricalCache,
    compute_indicators,
    current_trading_date,
    paise,
)
from backend.core.market_time import IST

DEFAULT_SHORTLIST_PATH = Path("output/market-data/shortlist.json")

# Default screening thresholds. Operators may override via the constructor.
DEFAULT_CONFIG = {
    # Budget (INR): maximum price per share considered.
    "max_price_inr": 25.0,
    # Minimum average daily volume for liquidity.
    "min_avg_volume": 50000,
    # Minimum relative volume (current vs average) for liquidity interest.
    "min_relative_volume": 1.0,
    # Maximum ATR as a fraction of price (volatility cap).
    "max_atr_pct": 0.08,
    # Minimum data completeness fraction (0-1) for data quality.
    "min_completeness": 0.80,
    # Minimum candles required before a stock is considered to have usable history.
    "min_candles": 20,
    # Shortlist size bounds.
    "min_shortlist": 50,
    "max_shortlist": 100,
    # Ranking weights (must sum to 1.0).
    "weight_liquidity": 0.35,
    "weight_volatility": 0.25,
    "weight_data_quality": 0.20,
    "weight_value": 0.20,
}

# Default lookback window (trading days) used to compute indicators and coverage.
DEFAULT_LOOKBACK_DAYS = 90


@dataclass
class StockScore:
    """Ranking result for one instrument."""

    symbol: str
    token: str
    name: Optional[str]
    score: float  # 0-100 composite, higher is better
    rank: int
    screened_out: bool
    rejection_reason: Optional[str]
    indicators: dict  # indicator name -> value (may be None)
    coverage: dict  # coverage summary for the requested window
    price_paise: Optional[int]
    average_volume: Optional[float]
    relative_volume: Optional[float]
    atr: Optional[float]
    atr_pct: Optional[float]
    rsi: Optional[float]
    vwap: Optional[float]
    opening_range: Optional[dict]

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "token": self.token,
            "name": self.name,
            "score": round(self.score, 4),
            "rank": self.rank,
            "screened_out": self.screened_out,
            "rejection_reason": self.rejection_reason,
            "indicators": self.indicators,
            "coverage": self.coverage,
            "price_inr": round(self.price_paise / 100.0, 2) if self.price_paise else None,
            "average_volume": self.average_volume,
            "relative_volume": round(self.relative_volume, 4)
            if self.relative_volume is not None else None,
            "atr_inr": round(self.atr / 100.0, 4) if self.atr is not None else None,
            "atr_pct": round(self.atr_pct, 4) if self.atr_pct is not None else None,
            "rsi": round(self.rsi, 2) if self.rsi is not None else None,
            "vwap_inr": round(self.vwap / 100.0, 2) if self.vwap is not None else None,
            "opening_range": self.opening_range,
        }


@dataclass
class RankingResult:
    """Full ranking output."""

    config: dict
    as_of: str
    universe_size: int
    screened_count: int
    shortlist: list[StockScore]
    rejected: list[StockScore]

    @property
    def shortlist_symbols(self) -> list[str]:
        return [s.symbol for s in self.shortlist]

    def to_dict(self) -> dict:
        return {
            "config": self.config,
            "as_of": self.as_of,
            "universe_size": self.universe_size,
            "screened_count": self.screened_count,
            "shortlist_size": len(self.shortlist),
            "shortlist": [s.to_dict() for s in self.shortlist],
            "rejected_count": len(self.rejected),
            "rejected": [s.to_dict() for s in self.rejected],
        }


class MarketRanker:
    """Scores and screens the eligible NSE universe into a ranked shortlist.

    The ranker is point-in-time: it is constructed with an explicit
    ``as_of`` date and lookback window, and only candles up to ``as_of`` are
    used. This prevents look-ahead bias and keeps historical decisions
    reproducible.
    """

    def __init__(
        self,
        cache: HistoricalCache,
        instruments: Mapping[str, dict],
        config: Optional[Mapping[str, object]] = None,
        *,
        as_of: Optional[date] = None,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    ):
        self.cache = cache
        self.instruments = dict(instruments)
        self.cfg = dict(DEFAULT_CONFIG)
        if config:
            self.cfg.update(config)
        self._validate_config()
        self.as_of = as_of or current_trading_date()
        self.lookback_days = int(lookback_days)
        self.from_date = self.as_of - timedelta(days=self.lookback_days)

    def _validate_config(self) -> None:
        weights = (
            self.cfg["weight_liquidity"]
            + self.cfg["weight_volatility"]
            + self.cfg["weight_data_quality"]
            + self.cfg["weight_value"]
        )
        if abs(weights - 1.0) > 1e-9:
            raise ValueError("Ranking weights must sum to 1.0")
        if not (0 < self.cfg["min_shortlist"] <= self.cfg["max_shortlist"]):
            raise ValueError("Invalid shortlist bounds")
        if not (0.0 <= self.cfg["min_completeness"] <= 1.0):
            raise ValueError("min_completeness must be between 0 and 1")
        if self.cfg["min_candles"] < 1:
            raise ValueError("min_candles must be positive")

    def _liq_score(self, avg_volume: Optional[float], rel_vol: Optional[float]) -> float:
        """0-100 liquidity score from average volume and relative volume."""
        if avg_volume is None or avg_volume <= 0:
            return 0.0
        vol_score = min(100.0, 40.0 + 30.0 * math.log10(max(avg_volume, 1) / 50000.0))
        rv_score = 50.0
        if rel_vol is not None:
            rv_score = min(100.0, max(0.0, 50.0 + (rel_vol - 1.0) * 100.0))
        return 0.6 * vol_score + 0.4 * rv_score

    def _vol_score(self, atr_pct: Optional[float]) -> float:
        """0-100 volatility score: lower ATR% is better (less risky), but not zero."""
        if atr_pct is None or atr_pct <= 0:
            return 50.0  # unknown: neutral
        return max(0.0, min(100.0, 100.0 - (atr_pct / 0.04) * 100.0))

    def _dq_score(self, completeness: Optional[float]) -> float:
        """0-100 data-quality score from coverage completeness."""
        if completeness is None:
            return 0.0
        return 100.0 * completeness

    def _value_score(self, price_inr: Optional[float], max_price: float) -> float:
        """0-100 value score: cheaper liquid stocks score higher (budget fit)."""
        if price_inr is None or price_inr <= 0:
            return 0.0
        if price_inr > max_price:
            return 0.0
        return max(0.0, 100.0 * (1.0 - price_inr / max_price))

    def _passes_screen(self, s: StockScore) -> Optional[str]:
        """Return a rejection reason if the stock fails any gate, else None."""
        cfg = self.cfg
        if s.price_paise is not None and s.price_paise / 100.0 > cfg["max_price_inr"]:
            return f"Price above max {cfg['max_price_inr']}"
        # Reject stocks with no usable history (indicators absent).
        if s.average_volume is None:
            return "No usable price history"
        if s.average_volume < cfg["min_avg_volume"]:
            return f"Avg volume below {cfg['min_avg_volume']:,}"
        if s.relative_volume is not None and s.relative_volume < cfg["min_relative_volume"]:
            return "Relative volume below 1.0"
        if s.atr_pct is not None and s.atr_pct > cfg["max_atr_pct"]:
            return f"ATR% above {cfg['max_atr_pct']:.0%}"
        completeness = s.coverage.get("completeness_window")
        if completeness is None:
            return "No coverage data"
        if completeness < cfg["min_completeness"]:
            return f"Data completeness below {cfg['min_completeness']:.0%}"
        return None

    def _score_stock(self, symbol: str, token: str, instrument: dict) -> StockScore:
        # Load candles only up to and including as_of (no look-ahead).
        candles = self.cache.load_candles_daily(symbol, token, self.from_date, self.as_of)
        ind = compute_indicators(candles)
        # Coverage for the requested window only (point-in-time).
        coverage = self.cache.coverage_in_window(symbol, token, self.from_date, self.as_of)

        price_paise = None
        if candles:
            price_paise = candles[-1].close
        price_inr = price_paise / 100.0 if price_paise else None

        avg_vol = ind["average_volume"]
        atr = ind["atr"]
        rsi = ind["rsi"]
        vwap = ind["vwap"]
        atr_pct = (atr / price_paise) if (atr is not None and price_paise) else None
        rel_vol = None
        if candles and avg_vol:
            rel_vol = candles[-1].volume / avg_vol

        opening_range = None
        if len(candles) >= 15:
            opening_range = self.cache.opening_range(candles, opening_minutes=15)

        completeness = coverage.get("completeness_window")

        s = StockScore(
            symbol=symbol,
            token=token,
            name=instrument.get("name"),
            score=0.0,
            rank=0,
            screened_out=False,
            rejection_reason=None,
            indicators={
                "average_volume": avg_vol,
                "atr": atr,
                "volatility": ind["volatility"],
                "rsi": rsi,
                "ema": ind["ema"],
                "vwap": vwap,
                "opening_range": opening_range,
            },
            coverage={
                "from_date": coverage.get("from_date"),
                "to_date": coverage.get("to_date"),
                "fetched_window": coverage.get("fetched_window"),
                "expected_window": coverage.get("expected_window"),
                "completeness_window": completeness,
                "overall_completeness": coverage.get("overall_completeness"),
            },
            price_paise=price_paise,
            average_volume=avg_vol,
            relative_volume=rel_vol,
            atr=atr,
            atr_pct=atr_pct,
            rsi=rsi,
            vwap=vwap,
            opening_range=opening_range,
        )

        reason = self._passes_screen(s)
        if reason:
            s.screened_out = True
            s.rejection_reason = reason
            s.score = 0.0
            return s

        cfg = self.cfg
        s.score = (
            cfg["weight_liquidity"] * self._liq_score(avg_vol, rel_vol)
            + cfg["weight_volatility"] * self._vol_score(atr_pct)
            + cfg["weight_data_quality"] * self._dq_score(completeness)
            + cfg["weight_value"] * self._value_score(price_inr, cfg["max_price_inr"])
        )
        return s

    def rank(self) -> RankingResult:
        """Rank every instrument and return the full result."""
        scored: list[StockScore] = []
        for token, instrument in self.instruments.items():
            symbol = instrument["symbol"]
            try:
                s = self._score_stock(symbol, token, instrument)
            except Exception:
                # One instrument's failure must not stop the whole universe.
                s = StockScore(
                    symbol=symbol,
                    token=token,
                    name=instrument.get("name"),
                    score=0.0,
                    rank=0,
                    screened_out=True,
                    rejection_reason="Scoring error",
                    indicators={},
                    coverage={},
                    price_paise=None,
                    average_volume=None,
                    relative_volume=None,
                    atr=None,
                    atr_pct=None,
                    rsi=None,
                    vwap=None,
                    opening_range=None,
                )
            scored.append(s)

        # Sort: screened-out last; among screened-in, descending score then symbol.
        screened_in = [s for s in scored if not s.screened_out]
        screened_out = [s for s in scored if s.screened_out]
        screened_in.sort(key=lambda s: (-s.score, s.symbol))
        screened_out.sort(key=lambda s: s.symbol)

        # Assign ranks only to screened-in stocks.
        for i, s in enumerate(screened_in):
            s.rank = i + 1
        for s in screened_out:
            s.rank = 0

        # Shortlist: top N screened-in, bounded by min/max shortlist.
        max_shortlist = int(self.cfg["max_shortlist"])
        min_shortlist = int(self.cfg["min_shortlist"])
        shortlist = screened_in[:max_shortlist]
        if len(shortlist) < min_shortlist:
            shortlist = screened_in[:min_shortlist]
        # Screened-in stocks that did not make the shortlist are rejected with a
        # cutoff reason, so every instrument is accounted for exactly once.
        cutoff = shortlist[-1].score if shortlist else 0.0
        for s in screened_in[len(shortlist):]:
            s.screened_out = True
            s.rejection_reason = (
                f"Not in shortlist (score {s.score:.2f} below cutoff {cutoff:.2f})"
            )
            s.rank = 0
        rejected = screened_out + screened_in[len(shortlist):]
        rejected.sort(key=lambda s: s.symbol)

        return RankingResult(
            config=dict(self.cfg),
            as_of=self.as_of.isoformat(),
            universe_size=len(self.instruments),
            screened_count=len(screened_in),
            shortlist=shortlist,
            rejected=rejected,
        )

    def save(self, result: RankingResult, path: Path = DEFAULT_SHORTLIST_PATH) -> None:
        """Persist the ranking result as JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic = path.with_name(f".{path.name}.tmp")
        atomic.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf8")
        atomic.replace(path)


def rank_universe(
    cache: Optional[HistoricalCache] = None,
    instruments: Optional[Mapping[str, dict]] = None,
    config: Optional[Mapping[str, object]] = None,
    save_path: Optional[Path] = None,
    *,
    as_of: Optional[date] = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
) -> RankingResult:
    """Convenience: build a ranker, rank the universe, optionally persist."""
    if cache is None:
        cache = HistoricalCache()
    if instruments is None:
        instruments = HistoricalCache.load_nse_instruments()
    ranker = MarketRanker(cache, instruments, config=config,
                          as_of=as_of, lookback_days=lookback_days)
    result = ranker.rank()
    if save_path is not None:
        ranker.save(result, save_path)
    return result


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-symbols", type=int, default=None,
                        help="Limit universe size (dry-run friendly).")
    parser.add_argument("--max-price", type=float, default=25.0,
                        help="Maximum price per share in INR.")
    parser.add_argument("--min-avg-volume", type=int, default=50000,
                        help="Minimum average daily volume.")
    parser.add_argument("--max-atr-pct", type=float, default=0.08,
                        help="Maximum ATR as a fraction of price.")
    parser.add_argument("--min-completeness", type=float, default=0.80,
                        help="Minimum data completeness fraction (0-1).")
    parser.add_argument("--max-shortlist", type=int, default=100,
                        help="Maximum shortlist size.")
    parser.add_argument("--min-shortlist", type=int, default=50,
                        help="Minimum shortlist size.")
    parser.add_argument("--as-of", help="Evaluation date YYYY-MM-DD (default: current trading date).")
    parser.add_argument("--lookback-days", type=int, default=DEFAULT_LOOKBACK_DAYS,
                        help="Lookback window in days for indicators/coverage.")
    parser.add_argument("--output", type=Path, default=DEFAULT_SHORTLIST_PATH,
                        help="Path to persist the shortlist JSON.")
    args = parser.parse_args(argv)

    cache = HistoricalCache()
    instruments = HistoricalCache.load_nse_instruments()
    if args.max_symbols is not None:
        instruments = dict(list(instruments.items())[: args.max_symbols])

    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    config = {
        "max_price_inr": args.max_price,
        "min_avg_volume": args.min_avg_volume,
        "min_relative_volume": 1.0,
        "max_atr_pct": args.max_atr_pct,
        "min_completeness": args.min_completeness,
        "min_shortlist": args.min_shortlist,
        "max_shortlist": args.max_shortlist,
        "weight_liquidity": 0.35,
        "weight_volatility": 0.25,
        "weight_data_quality": 0.20,
        "weight_value": 0.20,
    }
    result = rank_universe(cache, instruments, config, save_path=args.output,
                           as_of=as_of, lookback_days=args.lookback_days)
    cache.close()
    print(json.dumps(result.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
