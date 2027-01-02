"""Shared deterministic helpers for market and sector intelligence.

All functions are pure: given the same candles they return the same result.
Missing or stale evidence yields absence rather than fabricated values.
Prices are integer paise per the codebase convention; callers convert to
rupees for display only.

These helpers belong to the research shadow layer: they never contact a
broker, never download market data and never place orders.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Mapping, Optional, Sequence

from backend.core.market_time import NSE_CALENDAR
from backend.market_data.cache import Candle


NO_EVIDENCE = "insufficient_evidence"
OFFICIAL = "official"
CALCULATED = "calculated"


def dated_candles(candles, as_of):
    """Accept one unambiguous closed daily observation per session."""
    days = {}
    for candle in candles:
        if candle.trade_date <= as_of:
            previous = days.setdefault(candle.trade_date, candle)
            if previous != candle:
                return []
    return [days[day] for day in sorted(days)]


def aligned_momentum(left, right, as_of, window):
    first = dated_candles(left, as_of)[-window-1:]
    second = dated_candles(right, as_of)[-window-1:]
    if len(first) != window + 1 or [c.trade_date for c in first] != [c.trade_date for c in second]:
        return None
    return rate_of_change(closes(first), window) - rate_of_change(closes(second), window)


def closes(candles: Sequence[Candle]) -> list[float]:
    """Close prices in rupees."""
    return [c.close / 100.0 for c in candles]


def returns_list(candles: Sequence[Candle]) -> list[float]:
    """Simple close-to-close daily returns."""
    out: list[float] = []
    for i in range(1, len(candles)):
        prev = candles[i - 1].close
        if prev <= 0:
            continue
        out.append((candles[i].close - prev) / prev)
    return out


def ema(values: Sequence[float], window: int) -> Optional[float]:
    """Exponential moving average; None when there is not enough history."""
    if window <= 0 or len(values) < window:
        return None
    alpha = 2.0 / (window + 1.0)
    result = sum(values[:window]) / window
    for value in values[window:]:
        result = alpha * value + (1.0 - alpha) * result
    return result


def rate_of_change(close_series: Sequence[float], window: int) -> Optional[float]:
    """Simple rate of change over ``window`` periods."""
    if window <= 0 or len(close_series) < window + 1:
        return None
    base = close_series[-1 - window]
    if base <= 0:
        return None
    return close_series[-1] / base - 1.0


def volatility_of_returns(returns_series: Sequence[float], window: int) -> Optional[float]:
    """Population standard deviation of returns over the last ``window`` points."""
    if window <= 0 or len(returns_series) < window:
        return None
    return float(statistics.pstdev(list(returns_series)[-window:]))


def opening_gap(today_open_paise: int, prev_close_paise: int) -> Optional[float]:
    """Fractional gap from the previous close to today's open."""
    if not today_open_paise or not prev_close_paise or prev_close_paise <= 0:
        return None
    return (today_open_paise - prev_close_paise) / prev_close_paise


def advance_decline(
    candles_by_symbol: Mapping[str, Sequence[Candle]], as_of: date
) -> tuple[int, int, int]:
    """Count advances, declines and unchanged stocks at ``as_of``.

    For each symbol, the latest candle on or before ``as_of`` is compared with
    the previous candle (today's close vs yesterday's close). A symbol counts
    only when at least two candles are available.
    """
    advances = declines = unchanged = 0
    expected = as_of
    while not NSE_CALENDAR.is_historical_trading_day(expected):
        expected -= timedelta(days=1)
    previous = expected - timedelta(days=1)
    while not NSE_CALENDAR.is_historical_trading_day(previous):
        previous -= timedelta(days=1)
    for candles in candles_by_symbol.values():
        usable = dated_candles(candles, expected)
        if len(usable) < 2 or (usable[-2].trade_date, usable[-1].trade_date) != (previous, expected):
            continue
        close = usable[-1].close
        prev_close = usable[-2].close
        if close > prev_close:
            advances += 1
        elif close < prev_close:
            declines += 1
        else:
            unchanged += 1
    return advances, declines, unchanged


def session_return(candles: Sequence[Candle], as_of: date) -> Optional[float]:
    """Intraday/session return from the session's first close to its last close."""
    session = [c for c in candles if c.trade_date == as_of]
    if len(session) < 2:
        return None
    first = session[0].close
    last = session[-1].close
    if first <= 0:
        return None
    return (last - first) / first


@dataclass(frozen=True)
class Evidence:
    """A single piece of evidence with its availability and a 0-100 score."""

    available: bool
    value: Optional[float] = None
    score: Optional[float] = None
    note: str = ""
    source: Optional[str] = None


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def score_band(value: float,
               strong_min: float, bullish_min: float,
               bearish_max: float, strong_bearish_max: float) -> str:
    """Map a -1 to +1 score to a market condition band."""
    if value >= strong_min:
        return "Strong bullish"
    if value >= bullish_min:
        return "Bullish"
    if value > bearish_max:
        return "Sideways"
    if value >= strong_bearish_max:
        return "Bearish"
    return "Strong bearish"


def volatility_band(daily_vol: Optional[float],
                    vix: Optional[float],
                    low_max: float, normal_max: float,
                    elevated_max: float, high_max: float) -> str:
    """Separate volatility classification (Low / Normal / Elevated / High / Extreme)."""
    if daily_vol is None and vix is None:
        return "Insufficient evidence"
    # Normalise both inputs to a comparable daily-volatility scale.
    signals: list[float] = []
    if daily_vol is not None:
        signals.append(daily_vol)
    if vix is not None:
        # VIX is an annualised percentage (e.g. 15 means 15% approx daily ~ 15/sqrt(252)).
        signals.append(vix / 100.0 / (252.0 ** 0.5))
    level = max(signals) if signals else 0.0
    if level <= low_max:
        return "Low"
    if level <= normal_max:
        return "Normal"
    if level <= elevated_max:
        return "Elevated"
    if level <= high_max:
        return "High"
    return "Extreme"


def compute_index_indicators(candles: Sequence[Candle],
                             as_of: date,
                             config: Mapping[str, object]) -> dict:
    """Compute trend, momentum, gap and volatility evidence for one index.

    Returns a dict keyed by evidence name with ``Evidence`` values plus an
    ``indicators`` sub-dict of raw indicator values for the report.
    """
    min_candles = int(config.get("min_index_candles", 21))
    gap_bps = float(config.get("gap_significance_bps", 25.0))
    ema_window = int(config.get("trend_ema_window", 20))
    momentum_window = int(config.get("momentum_window", 5))
    vol_window = int(config.get("volatility_window", 20))

    evidence: dict[str, Evidence] = {}
    indicators: dict[str, object] = {
        "candle_count": len(candles),
        "as_of": as_of.isoformat(),
    }

    if len(candles) < min_candles:
        evidence["trend"] = Evidence(False, None, None,
                                     f"Fewer than {min_candles} candles for trend.")
        evidence["momentum"] = Evidence(False, None, None,
                                        f"Fewer than {min_candles} candles for momentum.")
        evidence["gap"] = Evidence(False, None, None,
                                   f"Fewer than {min_candles} candles for opening gap.")
        evidence["volatility"] = Evidence(False, None, None,
                                          f"Fewer than {min_candles} candles for volatility.")
        indicators.update({
            "close_inr": None, "ema_inr": None, "trend_strength": None,
            "momentum_pct": None, "gap_pct": None, "volatility": None,
        })
        return {"evidence": evidence, "indicators": indicators}

    close_series = closes(candles)
    close = close_series[-1]
    ema_value = ema(close_series, ema_window)

    # Trend: close relative to EMA.
    if ema_value is not None and ema_value > 0:
        trend_strength = (close - ema_value) / ema_value
        trend_score = clamp(trend_strength / 0.02 * 100.0, -100.0, 100.0)
        evidence["trend"] = Evidence(True, trend_strength, trend_score,
                                     f"Close {'above' if trend_strength >= 0 else 'below'} EMA{ema_window} "
                                     f"({trend_strength:+.2%}).")
    else:
        trend_strength = None
        trend_score = None
        evidence["trend"] = Evidence(False, None, None, "EMA unavailable.")

    # Momentum over the configured window.
    momentum = rate_of_change(close_series, momentum_window)
    if momentum is not None:
        momentum_score = clamp(momentum / 0.05 * 100.0, -100.0, 100.0)
        evidence["momentum"] = Evidence(True, momentum, momentum_score,
                                        f"{momentum_window}-day momentum {momentum:+.2%}.")
    else:
        momentum_score = None
        evidence["momentum"] = Evidence(False, None, None,
                                        f"Insufficient history for {momentum_window}-day momentum.")

    # Opening gap: today's open vs previous close.
    today = candles[-1]
    prev = candles[-2]
    gap = opening_gap(today.open, prev.close)
    if gap is not None:
        gap_score = clamp(gap / (gap_bps / 10000.0) * 100.0, -100.0, 100.0)
        evidence["gap"] = Evidence(True, gap, gap_score,
                                   f"Opening gap {gap:+.2%}.")
    else:
        gap_score = None
        evidence["gap"] = Evidence(False, None, None, "Opening gap unavailable.")

    # Volatility from daily returns.
    rets = returns_list(candles)
    vol = volatility_of_returns(rets, vol_window)
    if vol is not None:
        vol_score = clamp(100.0 - vol / 0.05 * 100.0, 0.0, 100.0)
        evidence["volatility"] = Evidence(True, vol, vol_score,
                                          f"20-day volatility {vol:+.2%}.")
    else:
        vol_score = None
        evidence["volatility"] = Evidence(False, None, None,
                                          "Insufficient returns for volatility.")

    indicators.update({
        "close_inr": round(close, 4),
        "ema_inr": round(ema_value, 4) if ema_value is not None else None,
        "trend_strength": round(trend_strength, 6) if trend_strength is not None else None,
        "momentum_pct": round(momentum, 6) if momentum is not None else None,
        "gap_pct": round(gap, 6) if gap is not None else None,
        "volatility": round(vol, 6) if vol is not None else None,
    })
    return {"evidence": evidence, "indicators": indicators}
