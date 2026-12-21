"""Tests for the Strategy Intelligence API endpoint and supporting modules."""

import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from market_data_cache import Candle, HistoricalCache, paise
from market_ranking import MarketRanker, DEFAULT_CONFIG, RankingResult, StockScore
from strategy import (
    OpeningRangeStrategy,
    MomentumStrategy,
    VWAPStrategy,
    Signal,
    load_strategy,
    list_strategies,
)
from night_trader import IST


def ts(year, month, day, hour=9, minute=15, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


def make_daily_candles(base, count, symbol="REL-EQ", token="12345", start_price=20.0):
    """Generate daily candles for ranking tests."""
    days = []
    day = base
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    days.reverse()
    candles = []
    for idx, d in enumerate(days):
        price = start_price + idx * 0.05
        candles.append(Candle(
            symbol, token, ts(d.year, d.month, d.day), d,
            paise(price), paise(price + 0.10), paise(price - 0.10),
            paise(price + 0.05), 100000 + idx * 1000,
        ))
    return candles


class FakeCache:
    """Minimal cache for testing."""

    def __init__(self, candles_by_symbol):
        self._candles = candles_by_symbol

    def load_candles_daily(self, symbol, token, from_date, to_date):
        return [c for c in self._candles.get(symbol, [])
                if from_date <= c.trade_date <= to_date]

    def load_candles(self, symbol, token, from_timestamp=None, to_timestamp=None,
                     from_date=None, to_date=None):
        return self.load_candles_daily(symbol, token, from_date or date.min, to_date or date.max)

    def coverage_in_window(self, symbol, token, from_date, to_date):
        fetched = len(self.load_candles_daily(symbol, token, from_date, to_date))
        expected = 0
        d = from_date
        while d <= to_date:
            if d.weekday() < 5:
                expected += 1
            d += timedelta(days=1)
        comp = (fetched / expected) if expected else 0.0
        return {"from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
                "fetched_window": fetched, "expected_window": expected,
                "completeness_window": round(comp, 4)}

    def coverage(self, symbol, token):
        return {"completeness": 1.0}

    def opening_range(self, candles, opening_minutes=15):
        return HistoricalCache.opening_range(candles, opening_minutes=opening_minutes)


class StrategyRegistryTests(unittest.TestCase):
    def test_list_strategies(self):
        strategies = list_strategies()
        self.assertEqual(len(strategies), 3)
        names = {s["name"] for s in strategies}
        self.assertIn("opening_range", names)
        self.assertIn("momentum", names)
        self.assertIn("vwap", names)

    def test_load_strategy(self):
        s = load_strategy("opening_range")
        self.assertIsInstance(s, OpeningRangeStrategy)
        s = load_strategy("momentum")
        self.assertIsInstance(s, MomentumStrategy)
        s = load_strategy("vwap")
        self.assertIsInstance(s, VWAPStrategy)

    def test_load_unknown_strategy(self):
        with self.assertRaises(ValueError):
            load_strategy("nonexistent")


class StrategySignalTests(unittest.TestCase):
    def setUp(self):
        self.base = date(2026, 11, 28)
        self.candles = make_daily_candles(self.base, 30)

    def test_opening_range_signal(self):
        strat = OpeningRangeStrategy(opening_minutes=15)
        sig = strat.signal("REL-EQ", "1", self.candles, self.base)
        self.assertIsInstance(sig, Signal)
        self.assertIn(sig.side, ("BUY", "SELL", "HOLD"))

    def test_momentum_signal(self):
        strat = MomentumStrategy()
        sig = strat.signal("REL-EQ", "1", self.candles, self.base)
        self.assertIsInstance(sig, Signal)
        self.assertIn(sig.side, ("BUY", "SELL", "HOLD"))

    def test_vwap_signal(self):
        strat = VWAPStrategy()
        sig = strat.signal("REL-EQ", "1", self.candles, self.base)
        self.assertIsInstance(sig, Signal)
        self.assertIn(sig.side, ("BUY", "SELL", "HOLD"))

    def test_signal_to_dict(self):
        strat = OpeningRangeStrategy()
        sig = strat.signal("REL-EQ", "1", self.candles, self.base)
        d = sig.to_dict()
        self.assertIn("symbol", d)
        self.assertIn("side", d)
        self.assertIn("confidence", d)
        self.assertIn("indicators", d)
        self.assertIn("reason", d)


class MarketRankingIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.base = date(2026, 11, 28)
        self.instruments = {
            "1": {"symbol": "REL-EQ", "token": "1", "name": "RELIANCE"},
            "2": {"symbol": "TCS-EQ", "token": "2", "name": "TCS"},
        }
        candles = make_daily_candles(self.base, 30)
        self.cache = FakeCache({"REL-EQ": candles})

    def test_rank_returns_result(self):
        config = dict(DEFAULT_CONFIG, min_shortlist=1, max_shortlist=2,
                      min_completeness=0.30, min_avg_volume=50000)
        ranker = MarketRanker(self.cache, self.instruments, config=config, as_of=self.base)
        result = ranker.rank()
        self.assertIsInstance(result, RankingResult)
        self.assertEqual(result.universe_size, 2)

    def test_shortlist_has_scores(self):
        config = dict(DEFAULT_CONFIG, min_shortlist=1, max_shortlist=2,
                      min_completeness=0.30)
        ranker = MarketRanker(self.cache, self.instruments, config=config, as_of=self.base)
        result = ranker.rank()
        for stock in result.shortlist:
            self.assertGreater(stock.score, 0)
            self.assertIsNotNone(stock.price_paise)

    def test_rejected_have_reasons(self):
        config = dict(DEFAULT_CONFIG, min_shortlist=1, max_shortlist=1,
                      min_completeness=0.30)
        ranker = MarketRanker(self.cache, self.instruments, config=config, as_of=self.base)
        result = ranker.rank()
        for stock in result.rejected:
            self.assertTrue(stock.screened_out)
            self.assertIsNotNone(stock.rejection_reason)


class ChargesEstimationTests(unittest.TestCase):
    def test_estimate_charges_mis(self):
        from accounting import estimate_charges
        # Use a larger quantity so charges don't round to zero for small MIS buys.
        buy = estimate_charges("MIS", "B", 20.0, 100)
        sell = estimate_charges("MIS", "S", 20.0, 100)
        self.assertIn("total", buy)
        self.assertIn("total", sell)
        # Both should have non-negative charges.
        self.assertGreaterEqual(float(buy["total"]), 0)
        self.assertGreaterEqual(float(sell["total"]), 0)
        # Sell should have positive charges (STT applies).
        self.assertGreater(float(sell["total"]), 0)

    def test_round_trip_charges(self):
        from accounting import estimate_charges
        buy = estimate_charges("MIS", "B", 20.0, 100)
        sell = estimate_charges("MIS", "S", 20.0, 100)
        total = float(buy["total"]) + float(sell["total"])
        self.assertGreater(total, 0)

    def test_small_trade_charges_round_to_zero(self):
        """Small MIS buy trades can have charges that round to ₹0.00."""
        from accounting import estimate_charges
        buy = estimate_charges("MIS", "B", 20.0, 1)
        # The raw charge exists but rounds to zero at 2 decimal places.
        self.assertEqual(buy["total"], "0.00")


class StrategyIntelligenceFormattingTests(unittest.TestCase):
    def test_opening_range_is_presented_in_rupees(self):
        from report_api import _opening_range_inr

        self.assertIsNone(_opening_range_inr(None))
        self.assertEqual(
            _opening_range_inr({
                "high": 2500, "low": 2400, "midpoint": 2450.0,
                "width": 100, "minutes": 15, "bars": 3,
            }),
            {
                "high_inr": 25.0, "low_inr": 24.0, "midpoint_inr": 24.5,
                "width_inr": 1.0, "minutes": 15, "bars": 3,
            },
        )


if __name__ == "__main__":
    unittest.main()