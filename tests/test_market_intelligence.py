"""Synthetic regressions for Market Intelligence (Phase 1).

All candles are offline fixtures. No broker, no network, no orders.
"""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from backend.analytics.market_intelligence import (
    BANK_NIFTY,
    BEARISH,
    BULLISH,
    INDIA_VIX,
    INSUFFICIENT_EVIDENCE,
    MarketIntelligenceEngine,
    NIFTY_50,
    SIDEWAYS,
    STRONG_BEARISH,
    STRONG_BULLISH,
    VOLATILITY_HIGH,
    VOLATILITY_LOW,
    VOLATILITY_NORMAL,
    VOLATILITY_EXTREME,
    VOLATILITY_ELEVATED,
)
from backend.market_data.cache import Candle

AS_OF = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def ts(day: date, hour=9, minute=15):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)


def index_candles(symbol, token, end, count=40, start=100.0, drift=0.001):
    """Daily index candles with a gentle drift."""
    candles = []
    price = start
    for idx, day in enumerate(_trading_days(end, count)):
        close = start * (1 + drift) ** idx
        open_p = close * 0.999
        high = close * 1.002
        low = close * 0.998
        candles.append(Candle(symbol, token, ts(day), day,
                              int(open_p * 100), int(high * 100), int(low * 100),
                              int(close * 100), 1_000_000))
    return candles


def _trading_days(end: date, count: int):
    days = []
    day = end
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    days.reverse()
    return days


class MarketIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = MarketIntelligenceEngine(now=NOW)

    def _run(self, nifty=None, bank=None, vix=None, breadth=None, as_of=AS_OF):
        return self.engine.evaluate(
            index_candles={
                NIFTY_50: index_candles(NIFTY_50, "1", AS_OF) if nifty is None else nifty,
                BANK_NIFTY: index_candles(BANK_NIFTY, "2", AS_OF) if bank is None else bank,
                INDIA_VIX: vix if vix is not None else [],
            },
            breadth_candles=breadth if breadth is not None else {},
            as_of=as_of,
        )

    def test_strong_bullish(self):
        nifty = index_candles(NIFTY_50, "1", AS_OF, drift=0.02)
        bank = index_candles(BANK_NIFTY, "2", AS_OF, drift=0.02)
        result = self._run(nifty=nifty, bank=bank)
        self.assertEqual(result.condition, STRONG_BULLISH)

    def test_bearish_market(self):
        nifty = index_candles(NIFTY_50, "1", AS_OF, drift=-0.02)
        bank = index_candles(BANK_NIFTY, "2", AS_OF, drift=-0.02)
        result = self._run(nifty=nifty, bank=bank)
        self.assertIn(result.condition, (BEARISH, STRONG_BEARISH))

    def test_sideways_market(self):
        nifty = index_candles(NIFTY_50, "1", AS_OF, drift=0.0)
        bank = index_candles(BANK_NIFTY, "2", AS_OF, drift=0.0)
        result = self._run(nifty=nifty, bank=bank)
        self.assertEqual(result.condition, SIDEWAYS)

    def test_insufficient_without_nifty(self):
        result = self._run(nifty=[])
        self.assertEqual(result.condition, INSUFFICIENT_EVIDENCE)
        self.assertFalse(result.nifty.available)

    def test_vix_volatility_classification(self):
        nifty = index_candles(NIFTY_50, "1", AS_OF)
        bank = index_candles(BANK_NIFTY, "2", AS_OF)
        vix = index_candles(INDIA_VIX, "3", AS_OF, start=15.0, drift=0.0)
        result = self._run(nifty=nifty, bank=bank, vix=vix)
        self.assertIn(result.volatility_class,
                      (VOLATILITY_LOW, VOLATILITY_NORMAL, VOLATILITY_ELEVATED,
                       VOLATILITY_HIGH, VOLATILITY_EXTREME))

    def test_vix_high_volatility(self):
        vix = index_candles(INDIA_VIX, "3", AS_OF, start=40.0, drift=0.0)
        result = self._run(vix=vix)
        self.assertEqual(result.volatility_class, VOLATILITY_EXTREME)

    def test_vix_high_band(self):
        vix = index_candles(INDIA_VIX, "3", AS_OF, start=30.0, drift=0.0)
        result = self._run(vix=vix)
        self.assertEqual(result.volatility_class, VOLATILITY_HIGH)

    def test_vix_low_volatility(self):
        vix = index_candles(INDIA_VIX, "3", AS_OF, start=10.0, drift=0.0)
        result = self._run(vix=vix)
        self.assertEqual(result.volatility_class, VOLATILITY_LOW)

    def test_breadth_absent(self):
        result = self._run(breadth={})
        self.assertFalse(result.breadth.available)
        self.assertIn("breadth", " ".join(result.missing_evidence))

    def test_breadth_present(self):
        candles = {}
        for i in range(20):
            sym = f"STOCK{i:02d}-EQ"
            candles[sym] = index_candles(sym, str(i + 10), AS_OF, drift=0.001 if i < 12 else -0.001)
        result = self._run(breadth=candles)
        self.assertTrue(result.breadth.available)
        self.assertIsNotNone(result.breadth.ratio)

    def test_data_freshness(self):
        result = self._run()
        self.assertIn("nifty_50", result.data_freshness)
        self.assertIn("bank_nifty", result.data_freshness)
        self.assertIn("india_vix", result.data_freshness)
        self.assertTrue(result.data_freshness["nifty_50"]["fresh"])

    def test_stale_evidence(self):
        old = date(2026, 11, 10)
        nifty = index_candles(NIFTY_50, "1", old)
        bank = index_candles(BANK_NIFTY, "2", old)
        result = self._run(nifty=nifty, bank=bank, as_of=AS_OF)
        self.assertFalse(result.nifty.fresh)
        self.assertFalse(result.banknifty.fresh)

    def test_determinism(self):
        r1 = self._run()
        r2 = self._run()
        self.assertEqual(r1.condition, r2.condition)
        self.assertEqual(r1.condition_score, r2.condition_score)


if __name__ == "__main__":
    unittest.main()
