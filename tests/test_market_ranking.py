import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from market_data_cache import Candle
from market_ranking import MarketRanker, DEFAULT_CONFIG
from night_trader import paise


def ts(year, month, day, hour=0, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


def make_candles(base, count, symbol="REL-EQ", token="12345", start_price=24.0,
                 base_volume=100000):
    """``count`` consecutive trading-day candles ending on ``base`` (chronological)."""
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
            paise(price + 0.05), base_volume + idx * 1000,
        ))
    return candles


class FakeCache:
    """Minimal cache substitute preloaded with candles for a fixed symbol set."""

    def __init__(self, candles_by_symbol, completeness=1.0):
        self._candles = candles_by_symbol
        self.completeness = completeness

    def load_candles_daily(self, symbol, token, from_date, to_date):
        return [c for c in self._candles.get(symbol, [])
                if from_date <= c.trade_date <= to_date]

    def load_candles(self, symbol, token, from_timestamp=None, to_timestamp=None,
                     from_date=None, to_date=None):
        return self.load_candles_daily(symbol, token, from_date, to_date)

    def coverage(self, symbol, token):
        return {"completeness": self.completeness}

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
        ranker = MarketRanker(self.cache, self.instruments, as_of=self.base)
        result = ranker.rank()
        self.assertEqual(result.universe_size, 3)
        self.assertEqual(len(result.shortlist) + len(result.rejected), 3)

    def test_shortlist_bounded(self):
        ranker = MarketRanker(self.cache, self.instruments, as_of=self.base,
                              config=dict(DEFAULT_CONFIG, max_shortlist=2,
                                          min_shortlist=1, max_price_inr=100.0,
                                          min_completeness=0.0))
        result = ranker.rank()
        self.assertEqual(len(result.shortlist), 2)
        all_syms = sorted([s.symbol for s in result.shortlist] +
                          [s.symbol for s in result.rejected])
        expected = sorted(inst["symbol"] for inst in self.instruments.values())
        self.assertEqual(all_syms, expected)

    def test_rejection_reason_recorded(self):
        cfg = dict(DEFAULT_CONFIG, min_avg_volume=10**9, max_price_inr=100.0)
        ranker = MarketRanker(self.cache, self.instruments, as_of=self.base, config=cfg)
        result = ranker.rank()
        self.assertTrue(all(s.screened_out for s in result.shortlist + result.rejected))
        self.assertTrue(all(s.rejection_reason for s in result.shortlist + result.rejected))

    def test_price_cap_screens_out(self):
        cfg = dict(DEFAULT_CONFIG, max_price_inr=1.0)  # all are ~24 INR
        ranker = MarketRanker(self.cache, self.instruments, as_of=self.base, config=cfg)
        result = ranker.rank()
        self.assertTrue(all(s.screened_out for s in result.shortlist + result.rejected))

    def test_deterministic(self):
        r1 = MarketRanker(self.cache, self.instruments, as_of=self.base).rank()
        r2 = MarketRanker(self.cache, self.instruments, as_of=self.base).rank()
        self.assertEqual([s.symbol for s in r1.shortlist],
                         [s.symbol for s in r2.shortlist])

    def test_save_round_trip(self):
        temp = tempfile.TemporaryDirectory()
        path = Path(temp.name) / "shortlist.json"
        try:
            ranker = MarketRanker(self.cache, self.instruments, as_of=self.base)
            result = ranker.rank()
            ranker.save(result, path)
            data = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(data["universe_size"], 3)
            self.assertEqual(len(data["shortlist"]) + len(data["rejected"]), 3)
            self.assertEqual(data["as_of"], self.base.isoformat())
        finally:
            temp.cleanup()

    def test_completeness_gate(self):
        cache = FakeCache({}, completeness=0.5)
        ranker = MarketRanker(cache, self.instruments, as_of=self.base,
                              config=dict(DEFAULT_CONFIG, min_completeness=0.80,
                                          max_price_inr=100.0))
        result = ranker.rank()
        self.assertTrue(all(s.screened_out for s in result.shortlist + result.rejected))

    def test_no_history_rejected(self):
        # A symbol with no candles should be rejected (no usable history).
        instruments = {"9": {"symbol": "NOHIST-EQ", "token": "9", "name": "No History"}}
        ranker = MarketRanker(self.cache, instruments, as_of=self.base,
                              config=dict(DEFAULT_CONFIG, max_price_inr=100.0))
        result = ranker.rank()
        self.assertTrue(all(s.screened_out for s in result.shortlist + result.rejected))
        self.assertTrue(all(s.rejection_reason for s in result.shortlist + result.rejected))

    def test_score_in_range(self):
        ranker = MarketRanker(self.cache, self.instruments, as_of=self.base)
        result = ranker.rank()
        for s in result.shortlist:
            self.assertGreaterEqual(s.score, 0.0)
            self.assertLessEqual(s.score, 100.0)
            self.assertGreater(s.rank, 0)

    def test_weights_must_sum_to_one(self):
        with self.assertRaises(ValueError):
            MarketRanker(self.cache, self.instruments, as_of=self.base,
                         config=dict(DEFAULT_CONFIG, weight_liquidity=0.5))

    def test_indicators_recorded(self):
        ranker = MarketRanker(self.cache, self.instruments, as_of=self.base)
        result = ranker.rank()
        for s in result.shortlist:
            self.assertIn("average_volume", s.indicators)
            self.assertIn("atr", s.indicators)
            self.assertIn("rsi", s.indicators)
            self.assertIn("vwap", s.indicators)

    def test_point_in_time_excludes_future(self):
        # Candles beyond as_of must not be used.
        future = self.base + timedelta(days=5)
        future_candles = list(make_candles(future, 5))
        cache = FakeCache({"REL-EQ": future_candles})
        ranker = MarketRanker(cache, {"1": self.instruments["1"]}, as_of=self.base,
                              config=dict(DEFAULT_CONFIG, max_price_inr=100.0,
                                          min_completeness=0.0))
        result = ranker.rank()
        # No candles up to as_of -> no usable history -> screened out, empty shortlist.
        self.assertEqual(len(result.shortlist), 0)
        self.assertEqual(len(result.rejected), 1)
        self.assertEqual(result.rejected[0].symbol, "REL-EQ")
        self.assertEqual(result.rejected[0].rejection_reason, "No usable price history")


if __name__ == "__main__":
    unittest.main()
