"""Synthetic regressions for Stock Relative Strength (Phase 3).

All candles are offline fixtures. No broker, no network, no orders.
"""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone

from backend.analytics.stock_relative_strength import (
    StockRelativeStrengthEngine,
)
from backend.market_data.cache import Candle

AS_OF = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def ts(day: date, hour=9, minute=15):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)


def _trading_days(end: date, count: int):
    days = []
    day = end
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    days.reverse()
    return days


def candles(symbol, token, end, count=40, start=100.0, drift=0.001, volume=1_000_000):
    out = []
    for idx, day in enumerate(_trading_days(end, count)):
        close = start * (1 + drift) ** idx
        out.append(Candle(symbol, token, ts(day), day,
                          int(close * 999), int(close * 1002),
                          int(close * 998), int(close * 100), volume))
    return out


class StockRelativeStrengthTests(unittest.TestCase):
    def setUp(self):
        self.engine = StockRelativeStrengthEngine(now=NOW)

    def _run(self, *, stock_candles=None, sector_candles=None, nifty_candles=None,
             sector_of=None, as_of=AS_OF):
        if stock_candles is None:
            stock_candles = {
                "RELIANCE-EQ": candles("RELIANCE-EQ", "1", AS_OF, drift=0.003),
                "TCS-EQ": candles("TCS-EQ", "2", AS_OF, drift=0.001),
            }
        if sector_candles is None:
            sector_candles = {
                "Energy": candles("NIFTY ENERGY", "e1", AS_OF, drift=0.001),
            }
        if nifty_candles is None:
            nifty_candles = candles("NIFTY 50", "n1", AS_OF, drift=0.001)
        if sector_of is None:
            sector_of = {"RELIANCE-EQ": "Energy", "TCS-EQ": "IT"}
        return self.engine.evaluate(
            stock_candles=stock_candles,
            sector_candles=sector_candles,
            nifty_candles=nifty_candles,
            sector_of=sector_of,
            as_of=as_of,
        )

    def test_compute_relative_strength(self):
        result = self._run()
        self.assertIn("RELIANCE-EQ", result["stocks"])
        rel = result["stocks"]["RELIANCE-EQ"]
        self.assertTrue(rel["available"])
        self.assertIsNotNone(rel["vs_nifty_pct"])
        self.assertIsNotNone(rel["composite_score"])

    def test_vs_sector(self):
        result = self._run()
        rel = result["stocks"]["RELIANCE-EQ"]
        self.assertIsNotNone(rel["vs_sector_pct"])

    def test_no_sector(self):
        result = self._run(sector_of={"RELIANCE-EQ": None})
        rel = result["stocks"]["RELIANCE-EQ"]
        self.assertTrue(any("sector" in m.lower() for m in rel["missing"]))

    def test_missing_nifty(self):
        result = self._run(nifty_candles=[])
        rel = result["stocks"]["RELIANCE-EQ"]
        self.assertTrue(rel["available"])
        self.assertIsNone(rel["vs_nifty_pct"])
        self.assertTrue(any("NIFTY" in m for m in rel["missing"]))

    def test_stale_evidence(self):
        old = date(2026, 11, 10)
        result = self._run(stock_candles={"RELIANCE-EQ": candles("RELIANCE-EQ", "1", old)})
        rel = result["stocks"]["RELIANCE-EQ"]
        self.assertFalse(rel["fresh"])

    def test_ranking(self):
        result = self._run()
        ranks = result["ranking"]
        scores = [r["composite_score"] for r in ranks]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_no_stocks(self):
        result = self._run(stock_candles={})
        self.assertEqual(result["stocks"], {})
        self.assertEqual(result["ranking"], [])

    def test_determinism(self):
        r1 = self._run()
        r2 = self._run()
        self.assertEqual(r1["stocks"]["RELIANCE-EQ"]["composite_score"],
                         r2["stocks"]["RELIANCE-EQ"]["composite_score"])


if __name__ == "__main__":
    unittest.main()
