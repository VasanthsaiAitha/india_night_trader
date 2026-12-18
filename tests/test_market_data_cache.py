import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from market_data_cache import (
    Candle,
    CandleIssue,
    HistoricalCache,
    HistoricalSource,
    KotakHistoricalSource,
    NseHistoricalSource,
    RateLimiter,
    compute_indicators,
    update_universe,
)
from night_trader import IST, paise


def make_candle(symbol="REL-EQ", token="12345", trade_date=date(2026, 12, 1),
                open_=24.00, high=24.20, low=23.90, close=24.10, volume=100000):
    """Prices are rupees as a source would send them; cache stores paise."""
    return {"date": trade_date.isoformat(), "open": open_, "high": high,
            "low": low, "close": close, "volume": volume}


def consecutive_trading_days(base, count, symbol="REL-EQ", token="12345",
                             start_price=24.00, base_volume=100000):
    """Generate ``count`` consecutive NSE trading-day candles ending on ``base``."""
    candles = []
    day = base
    price = start_price
    while len(candles) < count:
        if day.weekday() < 5:
            candles.append(make_candle(symbol, token, day, price, price + 0.20,
                                       price - 0.20, price + 0.10,
                                       base_volume + len(candles) * 1000))
            price += 0.10
        day -= timedelta(days=1)
    candles.reverse()
    return candles


class FakeSource(HistoricalSource):
    """Deterministic source that records every fetch call."""

    def __init__(self, candles_by_symbol, fail_on=None, delay_seconds=0.0):
        self.candles_by_symbol = candles_by_symbol
        self.fail_on = fail_on or set()
        self.delay_seconds = delay_seconds
        self.calls = []

    @property
    def name(self):
        return "fake"

    @property
    def min_interval_seconds(self):
        return self.delay_seconds

    def fetch_daily(self, symbol, token, from_date, to_date):
        self.calls.append((symbol, token, from_date, to_date))
        if symbol in self.fail_on:
            raise ConnectionError("simulated source failure")
        return [c for c in self.candles_by_symbol.get(symbol, [])
                if from_date <= datetime.strptime(c["date"], "%Y-%m-%d").date() <= to_date]


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "cache.sqlite3"
        self.cache = HistoricalCache(path=self.path, source=FakeSource({}))
        self.base = date(2026, 12, 18)

    def tearDown(self):
        try:
            self.cache.close()
        except Exception:
            pass
        try:
            self.temp.cleanup()
        except Exception:
            # Windows can hold sqlite WAL handles briefly; the test result is
            # already determined, so a temp-dir cleanup failure is noise.
            pass

    def test_store_and_load_round_trip(self):
        candles = consecutive_trading_days(self.base, 5)
        result = self.cache.store_candles("REL-EQ", "12345", candles, "fake")
        self.assertEqual(result["stored"], 5)
        self.assertEqual(result["skipped"], 0)
        loaded = self.cache.load_candles("REL-EQ", "12345", date(2026, 12, 1), self.base)
        self.assertEqual(len(loaded), 5)
        self.assertEqual(loaded[0].symbol, "REL-EQ")
        # consecutive_trading_days walks back from the base, so the earliest
        # cached day (Dec 14) opened at 24.40 and the latest (Dec 18) at 24.00.
        self.assertEqual(loaded[0].open, paise(24.40))
        self.assertEqual(loaded[-1].volume, 100000)

    def test_upsert_is_idempotent(self):
        candles = consecutive_trading_days(self.base, 3)
        self.cache.store_candles("REL-EQ", "12345", candles, "fake")
        self.cache.store_candles("REL-EQ", "12345", candles, "fake")
        loaded = self.cache.load_candles("REL-EQ", "12345", date(2026, 12, 1), self.base)
        self.assertEqual(len(loaded), 3)

    def test_invalid_ohlc_rejected(self):
        bad = [make_candle(open_=24.20, high=24.10, low=23.90, close=24.10)]  # open > high
        result = self.cache.store_candles("REL-EQ", "12345", bad, "fake")
        self.assertEqual(result["stored"], 0)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(len(result["issues"]), 1)
        self.assertEqual(result["issues"][0].kind, "invalid")
        self.assertEqual(self.cache.load_candles("REL-EQ", "12345", date(2026, 12, 1), self.base), [])

    def test_negative_volume_rejected(self):
        bad = [make_candle(volume=-100)]
        result = self.cache.store_candles("REL-EQ", "12345", bad, "fake")
        self.assertEqual(result["stored"], 0)
        self.assertEqual(result["issues"][0].kind, "invalid")

    def test_duplicate_in_batch_rejected(self):
        dup = [make_candle(), make_candle()]
        result = self.cache.store_candles("REL-EQ", "12345", dup, "fake")
        self.assertEqual(result["stored"], 1)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(len(result["issues"]), 1)
        self.assertEqual(result["issues"][0].kind, "duplicate")

    def test_future_candle_not_stored(self):
        future = date(2027, 1, 1)
        result = self.cache.store_candles("REL-EQ", "12345",
                                          [make_candle(trade_date=future)], "fake")
        self.assertEqual(result["stored"], 0)
        self.assertEqual(result["issues"][0].kind, "future")

    def test_load_respects_to_date_no_look_ahead(self):
        candles = consecutive_trading_days(self.base, 5)
        self.cache.store_candles("REL-EQ", "12345", candles, "fake")
        mid = datetime.strptime(candles[2]["date"], "%Y-%m-%d").date()
        loaded = self.cache.load_candles("REL-EQ", "12345", date(2026, 12, 1), mid)
        self.assertEqual(len(loaded), 3)

    def test_missing_trading_dates(self):
        candles = consecutive_trading_days(self.base, 5)
        keep = [candles[0], candles[2], candles[4]]
        self.cache.store_candles("REL-EQ", "12345", keep, "fake")
        from_date = datetime.strptime(candles[0]["date"], "%Y-%m-%d").date()
        to_date = datetime.strptime(candles[-1]["date"], "%Y-%m-%d").date()
        missing = self.cache.missing_trading_dates("REL-EQ", "12345", from_date, to_date)
        self.assertEqual(len(missing), 2)

    def test_incremental_update_fetches_only_missing(self):
        source = FakeSource({"REL-EQ": consecutive_trading_days(self.base, 5)})
        cache = HistoricalCache(path=self.path, source=source)
        existing = consecutive_trading_days(self.base, 5)[:2]
        cache.store_candles("REL-EQ", "12345", existing, "fake")
        from_date = datetime.strptime(existing[0]["date"], "%Y-%m-%d").date()
        result = cache.update_daily("REL-EQ", "12345", source, from_date, self.base)
        self.assertEqual(result["stored"], 3)  # only the 3 missing days
        self.assertEqual(len(source.calls), 1)  # one fetch for the whole range
        cache.close()

    def test_update_daily_source_error_recorded(self):
        source = FakeSource({}, fail_on={"REL-EQ"})
        cache = HistoricalCache(path=self.path, source=source)
        result = cache.update_daily("REL-EQ", "12345", source, date(2026, 12, 1), self.base)
        self.assertEqual(result["fetched"], 0)
        self.assertEqual(result["stored"], 0)
        self.assertTrue(result["issues"][0].detail.startswith("Source error:"))
        with sqlite3.connect(self.path) as db:
            log = db.execute("SELECT errors FROM update_log WHERE symbol='REL-EQ'").fetchone()
        self.assertIsNotNone(log)
        self.assertIn("simulated source failure", log[0])
        cache.close()

    def test_coverage_tracking(self):
        candles = consecutive_trading_days(self.base, 5)
        self.cache.store_candles("REL-EQ", "12345", candles, "fake")
        cov = self.cache.coverage("REL-EQ", "12345")
        self.assertEqual(cov["symbol"], "REL-EQ")
        self.assertEqual(cov["token"], "12345")
        self.assertEqual(cov["trading_days"], 5)
        self.assertGreaterEqual(cov["completeness"], 0.0)
        self.assertLessEqual(cov["completeness"], 1.0)

    def test_validate_range_finds_missing(self):
        candles = consecutive_trading_days(self.base, 5)
        self.cache.store_candles("REL-EQ", "12345", candles, "fake")
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM candles WHERE trade_date=?", (candles[2]["date"],))
            db.commit()
        from_date = datetime.strptime(candles[0]["date"], "%Y-%m-%d").date()
        to_date = datetime.strptime(candles[-1]["date"], "%Y-%m-%d").date()
        issues = self.cache.validate_range("REL-EQ", "12345", from_date, to_date)
        kinds = {i.kind for i in issues}
        self.assertIn("missing", kinds)

    def test_average_volume(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00, 24.20, 23.90,
                          24.10, 100000 + i * 1000) for i in range(1, 26)]
        # Last 20 volumes (i = 6..25): 106000 .. 125000, mean 115500.
        avg = HistoricalCache.average_volume(candles, window=20)
        self.assertAlmostEqual(avg, 115500.0)

    def test_average_volume_insufficient_data(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00, 24.20, 23.90,
                          24.10, 100000) for i in range(1, 6)]
        self.assertIsNone(HistoricalCache.average_volume(candles, window=20))

    def test_atr_wilder(self):
        # Closes rise 0.05 a bar; open=close, high=close+0.10, low=close-0.10.
        # True range = high-low = 0.20 (20 paise) on every bar.
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i),
                          24.00 + i * 0.05, 24.10 + i * 0.05,
                          23.90 + i * 0.05, 24.00 + i * 0.05, 100000)
                   for i in range(1, 17)]
        atr = HistoricalCache.atr(candles, window=14)
        self.assertIsNotNone(atr)
        self.assertAlmostEqual(atr, 0.20)

    def test_atr_insufficient_data(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00, 24.20, 23.90,
                          24.10, 100000) for i in range(1, 8)]
        self.assertIsNone(HistoricalCache.atr(candles, window=14))

    def test_volatility(self):
        prices = [24.00, 24.10, 23.90, 24.20, 23.80, 24.30, 23.70, 24.40, 23.60, 24.50,
                  23.50, 24.60, 23.40, 24.70, 23.30, 24.80, 23.20, 24.90, 23.10, 25.00,
                  23.00]
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), p, p + 0.10, p - 0.10,
                          p + 0.05, 100000) for i, p in enumerate(prices, start=1)]
        vol = HistoricalCache.volatility(candles, window=20)
        self.assertIsNotNone(vol)
        self.assertGreater(vol, 0)

    def test_relative_volume(self):
        self.assertAlmostEqual(HistoricalCache.relative_volume(200000, 100000), 2.0)
        self.assertIsNone(HistoricalCache.relative_volume(100000, None))
        self.assertIsNone(HistoricalCache.relative_volume(100000, 0))

    def test_compute_indicators(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00 + i * 0.01,
                          24.40 + i * 0.01, 24.00 + i * 0.01, 24.20 + i * 0.01,
                          100000 + i * 1000) for i in range(1, 22)]
        result = compute_indicators(candles)
        self.assertIsNotNone(result["average_volume"])
        self.assertIsNotNone(result["atr"])
        self.assertIsNotNone(result["volatility"])
        self.assertIsNotNone(result["rsi"])
        self.assertIsNotNone(result["ema"])
        self.assertIsNotNone(result["vwap"])
        self.assertEqual(result["candle_count"], 21)

    def test_rsi(self):
        # Monotonically rising closes -> RSI near 100.
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00 + i * 0.01,
                          24.40 + i * 0.01, 24.00 + i * 0.01, 24.20 + i * 0.01,
                          100000) for i in range(1, 17)]
        rsi = HistoricalCache.rsi(candles, window=14)
        self.assertIsNotNone(rsi)
        self.assertGreater(rsi, 70)

    def test_rsi_insufficient_data(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00, 24.20, 23.90,
                          24.10, 100000) for i in range(1, 8)]
        self.assertIsNone(HistoricalCache.rsi(candles, window=14))

    def test_ema(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00 + i * 0.01,
                          24.40 + i * 0.01, 24.00 + i * 0.01, 24.20 + i * 0.01,
                          100000) for i in range(1, 26)]
        ema = HistoricalCache.ema(candles, window=20)
        self.assertIsNotNone(ema)
        # EMA should lie between the lowest and highest close.
        closes = [c.close for c in candles]
        self.assertGreaterEqual(ema, min(closes))
        self.assertLessEqual(ema, max(closes))

    def test_ema_insufficient_data(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00, 24.20, 23.90,
                          24.10, 100000) for i in range(1, 5)]
        self.assertIsNone(HistoricalCache.ema(candles, window=20))

    def test_vwap(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00, 24.20, 23.90,
                          24.10, 100000) for i in range(1, 6)]
        vwap = HistoricalCache.vwap(candles)
        self.assertIsNotNone(vwap)
        typical = (24.20 + 23.90 + 24.10) / 3.0
        self.assertAlmostEqual(vwap, typical)

    def test_vwap_empty(self):
        self.assertIsNone(HistoricalCache.vwap([]))

    def test_opening_range(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00 + i * 0.01,
                          24.40 + i * 0.01, 23.90 + i * 0.01, 24.20 + i * 0.01,
                          100000) for i in range(1, 21)]
        rng = HistoricalCache.opening_range(candles, opening_minutes=15)
        self.assertIsNotNone(rng)
        self.assertEqual(rng["high"], max(c.high for c in candles[:15]))
        self.assertEqual(rng["low"], min(c.low for c in candles[:15]))
        self.assertEqual(rng["minutes"], 15)
        self.assertAlmostEqual(rng["midpoint"], (rng["high"] + rng["low"]) / 2.0)

    def test_opening_range_insufficient(self):
        candles = [Candle("REL-EQ", "12345", date(2026, 12, i), 24.00, 24.20, 23.90,
                          24.10, 100000) for i in range(1, 5)]
        self.assertIsNone(HistoricalCache.opening_range(candles, opening_minutes=15))


class RateLimiterTests(unittest.TestCase):
    def test_wait_returns_zero_when_no_delay_needed(self):
        limiter = RateLimiter(min_interval=0.01)
        self.assertEqual(limiter.wait(), 0.0)

    def test_wait_returns_positive_after_min_interval(self):
        limiter = RateLimiter(min_interval=0.5)
        limiter.wait()
        self.assertGreater(limiter.wait(), 0)

    def test_note_retry_after_extends_deadline(self):
        limiter = RateLimiter(min_interval=0.01)
        limiter.note_retry_after(2.0)
        self.assertGreater(limiter.wait(), 1.5)


class SourceTests(unittest.TestCase):
    def test_kotak_source_records_calls(self):
        def fetch(symbol, token, from_date, to_date):
            return [make_candle(symbol, token, from_date)]
        source = KotakHistoricalSource(fetch)
        source.fetch_daily("REL-EQ", "12345", date(2026, 12, 1), date(2026, 12, 5))
        self.assertEqual(source.call_count, 1)
        self.assertEqual(source.name, "kotak")

    def test_nse_source_has_best_effort_name(self):
        source = NseHistoricalSource()
        self.assertEqual(source.name, "nse")
        source._client.close()

    def test_update_universe_respects_max_symbols_and_isolation(self):
        base = date(2026, 12, 18)
        candles_by_symbol = {
            "REL-EQ": consecutive_trading_days(base, 3),
            "TCS-EQ": consecutive_trading_days(base, 3),
        }
        source = FakeSource(candles_by_symbol)
        temp = tempfile.TemporaryDirectory()
        cache = HistoricalCache(path=Path(temp.name) / "cache.sqlite3", source=source)
        try:
            instruments = {
                "12345": {"symbol": "REL-EQ", "token": "12345", "name": "RELIANCE"},
                "67890": {"symbol": "TCS-EQ", "token": "67890", "name": "TCS"},
            }
            summary = update_universe(cache, instruments, source,
                                      from_date=date(2026, 12, 1), to_date=base,
                                      max_symbols=1)
            self.assertEqual(summary["symbols_requested"], 1)
            self.assertEqual(summary["symbols_updated"], 1)
            self.assertEqual(summary["stored"], 3)
        finally:
            cache.close()
            temp.cleanup()


if __name__ == "__main__":
    unittest.main()
