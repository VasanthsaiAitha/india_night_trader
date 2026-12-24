"""Extensible strategy interface for intraday NSE strategies.

Pure, read-only strategy building blocks: opening-range, momentum and VWAP
strategies are expressed as interchangeable :class:`Strategy` implementations.
None of these modules place, size or route orders; they only produce signal
proposals (entry / stop / target) from historical candles.

Design notes
------------
* Strategies consume candles only up to and including the evaluation bar, so
  there is no look-ahead bias.
* Prices are integer paise, matching the rest of the codebase.
* Each strategy declares its name, description and minimum candle requirement.
* The interface is deliberately small so future strategies (momentum, VWAP,
  opening-range variants) can be added without changing existing code.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Sequence

from backend.market_data.cache import (
    Candle,
    HistoricalCache,
    SESSION_CLOSE,
    SESSION_OPEN,
)
from backend.core.market_time import IST


@dataclass(frozen=True)
class Signal:
    """A proposed signal from a strategy, never an order."""

    symbol: str
    token: str
    side: str  # "BUY" | "SELL" | "HOLD"
    confidence: float  # 0.0-1.0
    entry_paise: Optional[int]
    stop_paise: Optional[int]
    target_paise: Optional[int]
    indicators: dict  # indicator name -> value (may be None)
    reason: str  # human-readable explanation
    as_of: date  # evaluation date (last candle used)

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "token": self.token,
            "side": self.side,
            "confidence": round(self.confidence, 4),
            "entry_inr": round(self.entry_paise / 100.0, 2)
            if self.entry_paise is not None else None,
            "stop_inr": round(self.stop_paise / 100.0, 2)
            if self.stop_paise is not None else None,
            "target_inr": round(self.target_paise / 100.0, 2)
            if self.target_paise is not None else None,
            "indicators": self.indicators,
            "reason": self.reason,
            "as_of": self.as_of.isoformat(),
        }


class Strategy(ABC):
    """Abstract base for an intraday NSE strategy.

    Subclasses implement :meth:`indicators` and :meth:`signal`.
    """

    name: str = "base"
    description: str = "Base strategy."
    min_candles: int = 1

    @abstractmethod
    def indicators(self, candles: Sequence[Candle]) -> dict:
        """Compute indicator values from candles (oldest first, <= eval date)."""

    @abstractmethod
    def signal(self, symbol: str, token: str, candles: Sequence[Candle],
               as_of: date) -> Signal:
        """Produce a signal for one instrument on ``as_of`` using ``candles``."""


def _round_paise(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _typical_price_paise(candle: Candle) -> float:
    return (candle.high + candle.low + candle.close) / 3.0


class OpeningRangeStrategy(Strategy):
    """Opening-range breakout strategy.

    The opening range is the high/low of traded candles in the regular
    09:15-09:29 IST window (``opening_minutes`` starting at the 09:15 open) for
    the evaluation session. A BUY signal fires when a completed candle after
    the opening window closes above the range high; a SELL signal fires when it
    closes below the range low. Stop is the range midpoint; target is
    entry +- 2x range width. Sparse trade-minute data is supported: no-trade
    minutes are not fabricated, and a session with no traded candles in the
    opening window has no defined range (HOLD).
    """

    name = "opening_range"
    description = ("Opening-range breakout: 09:15-09:29 IST range, breakout "
                   "above range high = BUY, below range low = SELL.")
    min_candles = 16

    def __init__(self, opening_minutes: int = 15, target_multiplier: float = 2.0):
        self.opening_minutes = opening_minutes
        self.target_multiplier = target_multiplier

    def _indicator_for(self, candles: Sequence[Candle],
                       trade_date: date | None = None) -> dict:
        if not candles:
            return {"opening_range": None}
        session_date = trade_date or candles[-1].trade_date
        rng = HistoricalCache.opening_range(
            candles, opening_minutes=self.opening_minutes,
            trade_date=session_date,
        )
        return {"opening_range": rng}

    def indicators(self, candles: Sequence[Candle]) -> dict:
        return self._indicator_for(candles)

    def signal(self, symbol: str, token: str, candles: Sequence[Candle],
               as_of: date) -> Signal:
        ind = self._indicator_for(candles, as_of)
        rng = ind["opening_range"]
        if not candles or rng is None:
            return Signal(
                symbol=symbol, token=token, side="HOLD", confidence=0.0,
                entry_paise=None, stop_paise=None, target_paise=None,
                indicators=ind,
                reason="No traded candles in the 09:15-09:29 IST opening range.",
                as_of=as_of,
            )
        current = candles[-1]
        opening_end = (datetime.combine(as_of, SESSION_OPEN)
                       + timedelta(minutes=self.opening_minutes)).time()
        current_local = current.trade_timestamp.astimezone(IST)
        if (current.trade_date != as_of
                or not (opening_end <= current_local.time() < SESSION_CLOSE)):
            return Signal(
                symbol=symbol, token=token, side="HOLD", confidence=0.0,
                entry_paise=None, stop_paise=None, target_paise=None,
                indicators=ind,
                reason="Opening range is not complete for this session.",
                as_of=as_of,
            )
        range_high = rng["high"]
        range_low = rng["low"]
        midpoint = rng["midpoint"]
        width = rng["width"]

        side = "HOLD"
        entry = stop = target = None
        confidence = 0.0
        reason = "No breakout."

        if current.close > range_high:
            side = "BUY"
            entry = current.close
            stop = _round_paise(midpoint)
            target = _round_paise(entry + self.target_multiplier * width)
            confidence = 0.7
            reason = (f"Close {current.close/100:.2f} above range high "
                      f"{range_high/100:.2f}; stop at midpoint "
                      f"{stop/100:.2f}, target {target/100:.2f}.")
        elif current.close < range_low:
            side = "SELL"
            entry = current.close
            stop = _round_paise(midpoint)
            target = _round_paise(entry - self.target_multiplier * width)
            confidence = 0.7
            reason = (f"Close {current.close/100:.2f} below range low "
                      f"{range_low/100:.2f}; stop at midpoint "
                      f"{stop/100:.2f}, target {target/100:.2f}.")
        else:
            reason = (f"Close {current.close/100:.2f} inside range "
                      f"{range_low/100:.2f}-{range_high/100:.2f}.")

        return Signal(
            symbol=symbol, token=token, side=side, confidence=confidence,
            entry_paise=entry, stop_paise=stop, target_paise=target,
            indicators=ind, reason=reason, as_of=as_of,
        )


class MomentumStrategy(Strategy):
    """Momentum strategy based on EMA trend and RSI.

    BUY when the close is above the EMA and RSI is rising/neutral (not
    overbought). SELL when the close is below the EMA and RSI is not
    oversold. Stop is EMA - ATR; target is entry + 2x (entry - stop).
    """

    name = "momentum"
    description = ("EMA-trend + RSI momentum: close above EMA with RSI not "
                   "overbought = BUY; close below EMA with RSI not oversold = SELL.")
    min_candles = 21

    def __init__(self, ema_window: int = 20, rsi_window: int = 14,
                 atr_window: int = 14, target_multiplier: float = 2.0,
                 rsi_overbought: float = 70.0, rsi_oversold: float = 30.0):
        self.ema_window = ema_window
        self.rsi_window = rsi_window
        self.atr_window = atr_window
        self.target_multiplier = target_multiplier
        self.rsi_overbought = rsi_overbought
        self.rsi_oversold = rsi_oversold

    def indicators(self, candles: Sequence[Candle]) -> dict:
        from backend.market_data.cache import HistoricalCache
        return {
            "ema": HistoricalCache.ema(candles, window=self.ema_window),
            "rsi": HistoricalCache.rsi(candles, window=self.rsi_window),
            "atr": HistoricalCache.atr(candles, window=self.atr_window),
        }

    def signal(self, symbol: str, token: str, candles: Sequence[Candle],
               as_of: date) -> Signal:
        ind = self.indicators(candles)
        ema = ind["ema"]
        rsi = ind["rsi"]
        atr = ind["atr"]
        current = candles[-1] if candles else None

        if not current or ema is None or rsi is None or atr is None:
            return Signal(
                symbol=symbol, token=token, side="HOLD", confidence=0.0,
                entry_paise=None, stop_paise=None, target_paise=None,
                indicators=ind,
                reason="Insufficient candles for EMA/RSI/ATR evaluation.",
                as_of=as_of,
            )

        side = "HOLD"
        entry = stop = target = None
        confidence = 0.0
        reason = "No momentum signal."

        if current.close > ema and rsi < self.rsi_overbought:
            side = "BUY"
            entry = current.close
            stop = _round_paise(max(1, ema - atr))
            target = _round_paise(entry + self.target_multiplier * (entry - stop))
            confidence = 0.65
            reason = (f"Close {current.close/100:.2f} above EMA "
                      f"{ema/100:.2f}, RSI {rsi:.1f} below {self.rsi_overbought:.0f}; "
                      f"stop {stop/100:.2f}, target {target/100:.2f}.")
        elif current.close < ema and rsi > self.rsi_oversold:
            side = "SELL"
            entry = current.close
            stop = _round_paise(ema + atr)
            target = _round_paise(entry - self.target_multiplier * (stop - entry))
            confidence = 0.65
            reason = (f"Close {current.close/100:.2f} below EMA "
                      f"{ema/100:.2f}, RSI {rsi:.1f} above {self.rsi_oversold:.0f}; "
                      f"stop {stop/100:.2f}, target {target/100:.2f}.")
        else:
            reason = (f"Close {current.close/100:.2f} vs EMA {ema/100:.2f}, "
                      f"RSI {rsi:.1f} (oversold {self.rsi_oversold:.0f}, "
                      f"overbought {self.rsi_overbought:.0f}); no signal.")

        return Signal(
            symbol=symbol, token=token, side=side, confidence=confidence,
            entry_paise=entry, stop_paise=stop, target_paise=target,
            indicators=ind, reason=reason, as_of=as_of,
        )


class VWAPStrategy(Strategy):
    """VWAP reversion/trend strategy.

    BUY when price pulls back to VWAP from above and RSI is not overbought.
    SELL when price rallies to VWAP from below and RSI is not oversold.
    Stop is VWAP -/+ ATR; target is entry + 2x risk.
    """

    name = "vwap"
    description = ("VWAP mean reversion: pullback to VWAP from above = BUY; "
                   "rally to VWAP from below = SELL.")
    min_candles = 21

    def __init__(self, rsi_window: int = 14, atr_window: int = 14,
                 target_multiplier: float = 2.0,
                 rsi_overbought: float = 70.0, rsi_oversold: float = 30.0):
        self.rsi_window = rsi_window
        self.atr_window = atr_window
        self.target_multiplier = target_multiplier
        self.rsi_overbought = rsi_overbought
        self.rsi_oversold = rsi_oversold

    def indicators(self, candles: Sequence[Candle]) -> dict:
        from backend.market_data.cache import HistoricalCache
        # VWAP resets each session; use the most recent session's VWAP.
        vwap = None
        if candles:
            last_date = candles[-1].trade_date
            vwap = HistoricalCache.session_vwap(candles, last_date)
        return {
            "vwap": vwap,
            "rsi": HistoricalCache.rsi(candles, window=self.rsi_window),
            "atr": HistoricalCache.atr(candles, window=self.atr_window),
        }

    def signal(self, symbol: str, token: str, candles: Sequence[Candle],
               as_of: date) -> Signal:
        ind = self.indicators(candles)
        vwap = ind["vwap"]
        rsi = ind["rsi"]
        atr = ind["atr"]
        current = candles[-1] if candles else None

        if not current or vwap is None or rsi is None or atr is None:
            return Signal(
                symbol=symbol, token=token, side="HOLD", confidence=0.0,
                entry_paise=None, stop_paise=None, target_paise=None,
                indicators=ind,
                reason="Insufficient candles for VWAP/RSI/ATR evaluation.",
                as_of=as_of,
            )

        side = "HOLD"
        entry = stop = target = None
        confidence = 0.0
        reason = "No VWAP signal."

        # Pullback to VWAP from above: close slightly above VWAP.
        near_vwap_up = current.close >= vwap and current.close <= vwap * 1.002
        # Rally to VWAP from below: close slightly below VWAP.
        near_vwap_down = current.close <= vwap and current.close >= vwap * 0.998

        if near_vwap_up and rsi < self.rsi_overbought:
            side = "BUY"
            entry = current.close
            stop = _round_paise(max(1, vwap - atr))
            target = _round_paise(entry + self.target_multiplier * (entry - stop))
            confidence = 0.6
            reason = (f"Close {current.close/100:.2f} at VWAP {vwap/100:.2f} "
                      f"from above, RSI {rsi:.1f} below {self.rsi_overbought:.0f}; "
                      f"stop {stop/100:.2f}, target {target/100:.2f}.")
        elif near_vwap_down and rsi > self.rsi_oversold:
            side = "SELL"
            entry = current.close
            stop = _round_paise(vwap + atr)
            target = _round_paise(entry - self.target_multiplier * (stop - entry))
            confidence = 0.6
            reason = (f"Close {current.close/100:.2f} at VWAP {vwap/100:.2f} "
                      f"from below, RSI {rsi:.1f} above {self.rsi_oversold:.0f}; "
                      f"stop {stop/100:.2f}, target {target/100:.2f}.")
        else:
            reason = (f"Close {current.close/100:.2f} vs VWAP {vwap/100:.2f}, "
                      f"RSI {rsi:.1f}; no VWAP signal.")

        return Signal(
            symbol=symbol, token=token, side=side, confidence=confidence,
            entry_paise=entry, stop_paise=stop, target_paise=target,
            indicators=ind, reason=reason, as_of=as_of,
        )


# Registry: name -> strategy class. Future strategies register here.
STRATEGY_REGISTRY: dict[str, type[Strategy]] = {
    "opening_range": OpeningRangeStrategy,
    "momentum": MomentumStrategy,
    "vwap": VWAPStrategy,
}


def load_strategy(name: str, **kwargs) -> Strategy:
    """Instantiate a registered strategy by name."""
    if name not in STRATEGY_REGISTRY:
        raise ValueError(
            f"Unknown strategy '{name}'. Registered: {sorted(STRATEGY_REGISTRY)}"
        )
    return STRATEGY_REGISTRY[name](**kwargs)


def list_strategies() -> list[dict]:
    """List registered strategies with metadata."""
    return [
        {"name": cls.name, "description": cls.description, "min_candles": cls.min_candles}
        for cls in STRATEGY_REGISTRY.values()
    ]
