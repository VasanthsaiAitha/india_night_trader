import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from market_data_cache import Candle
from market_ranking import MarketRanker, DEFAULT_CONFIG
from night_trader import paise


def make_candles(base, count, symbol="REL-EQ", token="12345", start_price=24.0,
                 base_volume=100000):
    """``count`` consecutive trading-day candles ending on ``base`` (prices in rupees).

    Built in chronological order: earliest first, most recent last. Volume and
    price both trend upward so the most recent bar has the highest values.
    """

    # Collect trading days ending at base, most recent first.
    days = []
    day = base
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    days.reverse()  # chronological: earliest first, base last

    candles = []
    for idx, d in enumerate(days):
        price = start_price + idx * 0.10
        candles.append(Candle(
            symbol, token, d,
            paise(price), paise(price + 0.20), paise(price - 0.20),
            paise(price + 0.10), base_volume + idx * 1000,
        ))
    return candles


class FakeCache:
    """Minimal cache substitute preloaded with candles for a fixed symbol set."""

    def __init__(self, candles_by_symbol, completeness=1.0):
        self._candles = candles_by_symbol
        self.completeness = completeness

    def load_candles(self, symbol, token, from_date, to_date):
        return [c for c in self._candles.get(symbol, [])
                if from_date <= c.trade_date <= to_date]

    def coverage(self, symbol, token):
        return {"completeness_window": self.completeness, "first_date": None,
                "last_date": None, "trading_days": 0, "expected_days": 0}

    def opening_range(self, candles, opening_minutes=15):
        from market_data_cache import HistoricalCache
        return HistoricalCache.opening_range(candles, opening_minutes=opening_minutes)


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.base = date(2026, 12, 18)
        self.instruments = {
            "1": {"symbol": "REL-EQ", "token": "1", "name": "RELIANCE"},
            "2": {"symbol": "TCS-EQ", "token": "2", "name": "TCS"},
            "3": {"symbol": "INFY-EQ", "token": "3", "name": "INFOSYS"},
        }
        candles_by_symbol = {
            "REL-EQ": make_candles(self.base, 40),
            "TCS-EQ": make_candles(self.base, 40),
            "INFY-EQ": make_candles(self.base, 40),
        }
        self.cache = FakeCache(candles_by_symbol)

    def test_rank_returns_all_symbols(self):
        ranker = MarketRanker(self.cache, self.instruments)
        result = ranker.rank()
        self.assertEqual(result.universe_size, 3)
        self.assertEqual(len(result.shortlist) + len(result.rejected), 3)

    def test_shortlist_bounded(self):
        ranker = MarketRanker(self.cache, self.instruments,
                              config=dict(DEFAULT_CONFIG, max_shortlist=2,
                                          min_shortlist=1, max_price_inr=100.0))
        result = ranker.rank()
        self.assertEqual(len(result.shortlist), 2)
        all_syms = sorted([s.symbol for s in result.shortlist] +
                          [s.symbol for s in result.rejected])
        expected = sorted(inst["symbol"] for inst in self.instruments.values())
        self.assertEqual(all_syms, expected)

    def test_rejection_reason_recorded(self):
        cfg = dict(DEFAULT_CONFIG, min_avg_volume=10**9)
        ranker = MarketRanker(self.cache, self.instruments, config=cfg)
        result = ranker.rank()
        self.assertTrue(all(s.screened_out for s in result.shortlist + result.rejected))
        self.assertTrue(all(s.rejection_reason for s in result.shortlist + result.rejected))

    def test_price_cap_screens_out(self):
        cfg = dict(DEFAULT_CONFIG, max_price_inr=1.0)  # all are ~24 INR
        ranker = MarketRanker(self.cache, self.instruments, config=cfg)
        result = ranker.rank()
        self.assertTrue(all(s.screened_out for s in result.shortlist + result.rejected))

    def test_deterministic(self):
        r1 = MarketRanker(self.cache, self.instruments).rank()
        r2 = MarketRanker(self.cache, self.instruments).rank()
        self.assertEqual([s.symbol for s in r1.shortlist],
                         [s.symbol for s in r2.shortlist])

    def test_save_round_trip(self):
        temp = tempfile.TemporaryDirectory()
        path = Path(temp.name) / "shortlist.json"
        try:
            ranker = MarketRanker(self.cache, self.instruments)
            result = ranker.rank()
            ranker.save(result, path)
            data = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(data["universe_size"], 3)
            self.assertEqual(len(data["shortlist"]) + len(data["rejected"]), 3)
        finally:
            temp.cleanup()

    def test_completeness_gate(self):
        cache = FakeCache({}, completeness=0.5)
        ranker = MarketRanker(cache, self.instruments,
                              config=dict(DEFAULT_CONFIG, min_completeness=0.80))
        result = ranker.rank()
        self.assertTrue(all(s.screened_out for s in result.shortlist + result.rejected))

    def test_score_in_range(self):
        ranker = MarketRanker(self.cache, self.instruments)
        result = ranker.rank()
        for s in result.shortlist:
            self.assertGreaterEqual(s.score, 0.0)
            self.assertLessEqual(s.score, 100.0)
            self.assertGreater(s.rank, 0)

    def test_weights_must_sum_to_one(self):
        with self.assertRaises(ValueError):
            MarketRanker(self.cache, self.instruments,
                         config=dict(DEFAULT_CONFIG, weight_liquidity=0.5))

    def test_indicators_recorded(self):
        ranker = MarketRanker(self.cache, self.instruments)
        result = ranker.rank()
        for s in result.shortlist:
            self.assertIn("average_volume", s.indicators)
            self.assertIn("atr", s.indicators)
            self.assertIn("rsi", s.indicators)
            self.assertIn("vwap", s.indicators)


if __name__ == "__main__":
    unittest.main()
