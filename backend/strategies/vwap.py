"""Signal generation for vwap."""

from __future__ import annotations

from datetime import date
from typing import Sequence
from backend.market_data.cache import Candle, HistoricalCache
from backend.strategies.base import Signal, Strategy
from backend.strategies.prices import _round_paise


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
