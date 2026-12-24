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
from datetime import date
from typing import Optional, Sequence

from backend.market_data.cache import Candle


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

