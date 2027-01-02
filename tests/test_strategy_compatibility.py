"""Synthetic regressions for Strategy Compatibility (Phase 4).

No broker, no network, no orders.
"""

from __future__ import annotations

import unittest

from backend.analytics.strategy_compatibility import (
    NO_SUITABLE_STRATEGY,
    StrategyCompatibilityEngine,
)
from backend.analytics.market_intelligence import (
    MarketIntelligenceEngine,
    MarketIntelligenceResult,
    IndexCondition,
    Breadth,
    NIFTY_50,
)
from backend.market_data.cache import Candle
from datetime import date, datetime, timezone

AS_OF = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def index_candles(symbol, token, end, count=40, start=100.0, drift=0.001):
    candles = []
    for idx, day in enumerate(_trading_days(end, count)):
        close = start * (1 + drift) ** idx
        candles.append(Candle(symbol, token, _ts(day), day,
                              int(close * 999), int(close * 1002),
                              int(close * 998), int(close * 100), 1_000_000))
    return candles


def _ts(day):
    return datetime(day.year, day.month, day.day, 9, 15, tzinfo=timezone.utc)


def _trading_days(end, count):
    days = []
    day = end
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= __import__("datetime").timedelta(days=1)
    days.reverse()
    return days


class StrategyCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.engine = StrategyCompatibilityEngine(now=NOW)

    def _market(self, condition, volatility="Normal", nifty_available=True):
        nifty = None
        if nifty_available:
            nifty = IndexCondition(
                symbol=NIFTY_50, available=True, source="official",
                close_inr=100.0, trend="up", trend_score=50.0,
                momentum_pct=0.02, momentum_score=40.0,
                gap_pct=0.001, gap_score=10.0,
                volatility=0.015, volatility_score=70.0,
                candle_count=40, last_date=AS_OF, session_age=0, fresh=True,
            )
        return MarketIntelligenceResult(
            as_of=AS_OF, generated_at="now",
            nifty=nifty,
            banknifty=IndexCondition(symbol="BANK NIFTY", available=True, source="official",
                                     close_inr=100.0, trend="up", trend_score=50.0,
                                     momentum_pct=0.02, momentum_score=40.0,
                                     gap_pct=0.001, gap_score=10.0,
                                     volatility=0.015, volatility_score=70.0,
                                     candle_count=40, last_date=AS_OF, session_age=0, fresh=True),
            vix=None, breadth=Breadth(available=True, advances=60, declines=40,
                                      ratio=1.5, ratio_score=50.0, symbol_count=100),
            condition=condition, condition_score=0.5,
            volatility_class=volatility,
            components={}, missing_evidence=[], disclosures=[],
            data_freshness={},
        )

    def test_bullish_opening_range_suitable(self):
        market = self._market("Bullish")
        result = self.engine.evaluate(market)
        self.assertTrue(result.strategies["opening_range"]["suitable"])
        self.assertIn("opening_range", result.recommended)

    def test_sideways_vwap_suitable(self):
        market = self._market("Sideways")
        result = self.engine.evaluate(market)
        self.assertTrue(result.strategies["vwap"]["suitable"])

    def test_sideways_momentum_not_suitable(self):
        market = self._market("Sideways")
        result = self.engine.evaluate(market)
        self.assertFalse(result.strategies["momentum"]["suitable"])

    def test_strong_bearish_no_suitable_strategy(self):
        market = self._market("Strong bearish")
        result = self.engine.evaluate(market)
        self.assertEqual(result.outcome, NO_SUITABLE_STRATEGY)
        self.assertEqual(result.recommended, [])

    def test_high_volatility_blocks_momentum(self):
        market = self._market("Bullish", volatility="Extreme")
        result = self.engine.evaluate(market)
        momentum = result.strategies["momentum"]
        self.assertTrue(momentum["volatility_blocked"])
        self.assertFalse(momentum["suitable"])

    def test_no_nifty_unknown(self):
        market = self._market("Bullish", nifty_available=False)
        result = self.engine.evaluate(market)
        for s in result.strategies.values():
            self.assertIsNone(s["suitable"])
        self.assertEqual(result.outcome, NO_SUITABLE_STRATEGY)

    def test_determinism(self):
        market = self._market("Bullish")
        r1 = self.engine.evaluate(market)
        r2 = self.engine.evaluate(market)
        self.assertEqual(r1.outcome, r2.outcome)


if __name__ == "__main__":
    unittest.main()
