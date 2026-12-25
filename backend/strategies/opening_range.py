"""Signal generation for opening range."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Sequence
from backend.core.market_time import IST
from backend.market_data.cache import Candle, HistoricalCache, SESSION_OPEN, SESSION_CLOSE
from backend.strategies.base import Signal, Strategy
from backend.strategies.prices import _round_paise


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
