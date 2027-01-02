"""Synthetic regressions for Sector Intelligence (Phase 2).

All candles and membership are offline fixtures. No broker, no network, no
orders. Dated sector membership is used point-in-time.
"""

from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta, timezone

from backend.analytics.sector_intelligence import (
    DEFAULT_CONFIG,
    SectorIntelligenceEngine,
    SectorMembership,
    SECTORS,
    OFFICIAL_SECTOR_INDICES,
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


def index_candles(symbol, token, end, count=40, start=100.0, drift=0.001):
    candles = []
    price = start
    for idx, day in enumerate(_trading_days(end, count)):
        close = start * (1 + drift) ** idx
        candles.append(Candle(symbol, token, ts(day), day,
                              int(close * 999), int(close * 1002),
                              int(close * 998), int(close * 100), 1_000_000))
    return candles


def stock_candles(symbol, token, end, count=40, start=100.0, drift=0.001):
    return index_candles(symbol, token, end, count, start, drift)


class SectorIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = SectorIntelligenceEngine(now=NOW)

    def _members(self, sector, symbols, effective_from=None, effective_through=None):
        if effective_from is None:
            effective_from = date(2026, 1, 1)
        return [SectorMembership(sym, sector, effective_from, effective_through)
                for sym in symbols]

    def _run(self, *, sector_membership=None, sector_index_candles=None,
             stock_candles_map=None, nifty_candles=None, as_of=AS_OF):
        if sector_membership is None:
            sector_membership = {
                "Banking": self._members("Banking", ["HDFCBANK-EQ", "ICICIBANK-EQ"]),
                "IT": self._members("IT", ["INFY-EQ", "TCS-EQ"]),
            }
        if sector_index_candles is None:
            sector_index_candles = {
                "NIFTY BANK": index_candles("NIFTY BANK", "b1", AS_OF, drift=0.002),
                "NIFTY IT": index_candles("NIFTY IT", "i1", AS_OF, drift=0.001),
            }
        if stock_candles_map is None:
            stock_candles_map = {
                "HDFCBANK-EQ": stock_candles("HDFCBANK-EQ", "s1", AS_OF, drift=0.002),
                "ICICIBANK-EQ": stock_candles("ICICIBANK-EQ", "s2", AS_OF, drift=0.002),
                "INFY-EQ": stock_candles("INFY-EQ", "s3", AS_OF, drift=0.001),
                "TCS-EQ": stock_candles("TCS-EQ", "s4", AS_OF, drift=0.001),
            }
        if nifty_candles is None:
            nifty_candles = index_candles("NIFTY 50", "n1", AS_OF, drift=0.001)
        return self.engine.evaluate(
            sector_membership=sector_membership,
            sector_index_candles=sector_index_candles,
            stock_candles=stock_candles_map,
            nifty_candles=nifty_candles,
            as_of=as_of,
        )

    def test_all_sectors_present(self):
        result = self._run()
        for sector in SECTORS:
            self.assertIn(sector, result.sectors)

    def test_official_index_used(self):
        result = self._run()
        banking = result.sectors["Banking"]
        self.assertTrue(banking["available"])
        self.assertEqual(banking["source"], "official")
        self.assertFalse(banking["is_proxy"])
        self.assertEqual(banking["index_symbol"], "NIFTY BANK")

    def test_calculated_proxy_when_no_official_index(self):
        # Pharmaceuticals has membership but no official index candles → proxy.
        membership = {
            "Pharmaceuticals": self._members("Pharmaceuticals",
                                             ["SUNPHARMA-EQ", "DRREDDY-EQ",
                                              "CIPLA-EQ", "BIOCON-EQ", "DIVISLAB-EQ"]),
        }
        stocks = {
            "SUNPHARMA-EQ": stock_candles("SUNPHARMA-EQ", "p1", AS_OF, drift=0.003),
            "DRREDDY-EQ": stock_candles("DRREDDY-EQ", "p2", AS_OF, drift=0.003),
            "CIPLA-EQ": stock_candles("CIPLA-EQ", "p3", AS_OF, drift=0.003),
            "BIOCON-EQ": stock_candles("BIOCON-EQ", "p4", AS_OF, drift=0.003),
            "DIVISLAB-EQ": stock_candles("DIVISLAB-EQ", "p5", AS_OF, drift=0.003),
        }
        result = self._run(sector_membership=membership,
                           sector_index_candles={},
                           stock_candles_map=stocks,
                           nifty_candles=index_candles("NIFTY 50", "n1", AS_OF))
        pharma = result.sectors["Pharmaceuticals"]
        self.assertTrue(pharma["available"], pharma["note"])
        self.assertTrue(pharma["is_proxy"])
        self.assertEqual(pharma["source"], "calculated")
        self.assertIsNone(pharma["index_symbol"])

    def test_sector_unavailable_without_evidence(self):
        result = self._run(sector_membership={},
                           sector_index_candles={},
                           stock_candles_map={},
                           nifty_candles=index_candles("NIFTY 50", "n1", AS_OF))
        for sector in SECTORS:
            cond = result.sectors[sector]
            self.assertFalse(cond["available"])
            self.assertEqual(cond["source"], "missing")

    def test_rankings_ordered(self):
        result = self._run()
        available = [r for r in result.rankings if r["available"]]
        scores = [r["momentum_score"] for r in available if r["momentum_score"] is not None]
        self.assertEqual(scores, sorted(scores, reverse=True))
        ranks = [r["rank"] for r in available if r["rank"] is not None]
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))

    def test_strongest_and_weakest(self):
        result = self._run()
        ranked = [r for r in result.rankings if r["available"] and r["rank"] is not None]
        self.assertGreaterEqual(len(ranked), 1)
        strongest = ranked[0]
        weakest = ranked[-1]
        self.assertGreaterEqual(strongest["momentum_score"], weakest["momentum_score"])

    def test_relative_to_nifty(self):
        result = self._run()
        banking = result.relative_to_nifty["Banking"]
        self.assertIsNotNone(banking["sector_momentum_pct"])
        self.assertIsNotNone(banking["relative_pct"])
        self.assertIn(banking["note"],
                      ("Outperforming NIFTY", "Underperforming NIFTY", "In line with NIFTY"))

    def test_relative_to_nifty_missing_nifty(self):
        result = self._run(nifty_candles=[])
        banking = result.relative_to_nifty["Banking"]
        self.assertIn("NIFTY", banking["note"])

    def test_sector_breadth(self):
        membership = {
            "Banking": self._members("Banking", ["HDFCBANK-EQ", "ICICIBANK-EQ",
                                                 "AXISBANK-EQ", "KOTAKBANK-EQ", "SBIN-EQ"]),
        }
        stocks = {sym: stock_candles(sym, "s" + str(i), AS_OF, drift=0.002)
                  for i, sym in enumerate(["HDFCBANK-EQ", "ICICIBANK-EQ",
                                           "AXISBANK-EQ", "KOTAKBANK-EQ", "SBIN-EQ"], start=1)}
        result = self._run(sector_membership=membership,
                           sector_index_candles={"NIFTY BANK": index_candles("NIFTY BANK", "b1", AS_OF)},
                           stock_candles_map=stocks,
                           nifty_candles=index_candles("NIFTY 50", "n1", AS_OF))
        banking = result.breadth["Banking"]
        self.assertTrue(banking["available"], banking["note"])
        self.assertIsNotNone(banking["ratio"])

    def test_breadth_insufficient_members(self):
        # Only one member → below min_breadth_symbols (5).
        membership = {
            "Realty": self._members("Realty", ["OBEROI-EQ"]),
        }
        result = self._run(sector_membership=membership,
                           sector_index_candles={},
                           stock_candles_map={"OBEROI-EQ": stock_candles("OBEROI-EQ", "r1", AS_OF)},
                           nifty_candles=index_candles("NIFTY 50", "n1", AS_OF))
        realty = result.breadth["Realty"]
        self.assertFalse(realty["available"])

    def test_dated_membership_look_ahead_prevention(self):
        # Membership effective only before as_of → symbol should not count at as_of.
        membership = {
            "Banking": self._members("Banking", ["HDFCBANK-EQ", "ICICIBANK-EQ"],
                                     effective_from=date(2027, 1, 1)),
        }
        result = self._run(sector_membership=membership,
                           sector_index_candles={"NIFTY BANK": index_candles("NIFTY BANK", "b1", AS_OF)},
                           stock_candles_map={},
                           nifty_candles=index_candles("NIFTY 50", "n1", AS_OF))
        banking = result.sectors["Banking"]
        self.assertEqual(banking["member_count"], 0)

    def test_historical_sector_change(self):
        # Symbol leaves the sector before as_of → not counted.
        left = date(2026, 11, 30)
        membership = {
            "Banking": self._members("Banking", ["HDFCBANK-EQ"],
                                     effective_from=date(2026, 1, 1),
                                     effective_through=left),
        }
        result = self._run(sector_membership=membership,
                           sector_index_candles={"NIFTY BANK": index_candles("NIFTY BANK", "b1", AS_OF)},
                           stock_candles_map={},
                           nifty_candles=index_candles("NIFTY 50", "n1", AS_OF))
        banking = result.sectors["Banking"]
        self.assertEqual(banking["member_count"], 0)

    def test_stale_sector_evidence(self):
        old = date(2026, 11, 10)
        result = self._run(sector_index_candles={
            "NIFTY BANK": index_candles("NIFTY BANK", "b1", old),
            "NIFTY IT": index_candles("NIFTY IT", "i1", old),
        }, as_of=AS_OF)
        self.assertFalse(result.sectors["Banking"]["fresh"])
        self.assertFalse(result.sectors["IT"]["fresh"])

    def test_disclosures_present(self):
        result = self._run()
        self.assertGreater(len(result.disclosures), 0)
        self.assertTrue(any("PAPER research" in d for d in result.disclosures))

    def test_determinism(self):
        r1 = self._run()
        r2 = self._run()
        self.assertEqual(r1.sectors["Banking"]["momentum_score"],
                         r2.sectors["Banking"]["momentum_score"])


if __name__ == "__main__":
    unittest.main()
