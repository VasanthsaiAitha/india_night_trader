"""Signal generation for momentum."""

from __future__ import annotations

from datetime import date
from typing import Sequence
from backend.market_data.cache import Candle, HistoricalCache
from backend.strategies.base import Signal, Strategy
from backend.strategies.prices import _round_paise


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
