import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from market_data_cache import (
    Candle,
    CandleError,
    CandleIssue,
    HistoricalCache,
    HistoricalSource,
    KotakHistoricalSource,
    NseHistoricalSource,
    RateLimiter,
    compute_indicators,
    update_universe,
    _normalize_candle,
    _validate_price_rupees,
)
from night_trader import IST, paise

IST = timezone(timedelta(hours=5, minutes=30), name="IST")


def ts(year, month, day, hour=0, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


def make_candle_row(trade_date, open_=24.00, high=24.20, low=23.90, close=24.10,
                    volume=100000, timestamp=None, unit="rupees"):
    """Prices are rupees as a source would send them; cache stores paise once."""
    row = {"date": trade_date.isoformat(), "open": open_, "high": high,
           "low": low, "close": close, "volume": volume, "unit": unit}
    if timestamp is not None:
        row["timestamp"] = timestamp.isoformat()
    return row


def consecutive_trading_days(base, count, symbol="REL-EQ", token="12345",
                             start_price=24.00, base_volume=100000):
    """Generate ``count`` consecutive NSE trading-day candles ending on ``base``.

    Built chronologically (earliest first), idx increases with the date so the
    most recent candle has the highest volume/price.
    """
    from datetime import timedelta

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
        candles.append(make_candle_row(d, price, price + 0.20, price - 0.20,
                                       price + 0.10, base_volume + idx * 1000))
    return candles


def consecutive_intraday_minutes(trade_date, count, start_hour=9, start_minute=15,
                                 start_price=24.00, base_volume=100000):
    """Generate ``count`` consecutive 1-minute intraday candles starting at session open."""
    candles = []
    ts = datetime(trade_date.year, trade_date.month, trade_date.day, start_hour,
                  start_minute, tzinfo=IST).astimezone(timezone.utc)
    price = start_price
    for i in range(count):
        candles.append(make_candle_row(trade_date, price, price + 0.10, price - 0.10,
                                       price + 0.05, base_volume + i * 100,
                                       timestamp=ts))
        price += 0.01
        ts += timedelta(minutes=1)
    return candles


class FakeSource(HistoricalSource):
    """Deterministic source that records every fetch call. Prices in rupees."""

    def __init__(self, candles_by_symbol, fail_on=None, delay_seconds=0.0):
        self.candles_by_symbol = candles_by_symbol
        self.fail_on = fail_on or set()
        self.delay_seconds = delay_seconds
        self.calls = []
        self.intraday_calls = []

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
                if "timestamp" not in c
                and from_date <= datetime.strptime(c["date"], "%Y-%m-%d").date() <= to_date]

    def fetch_intraday(self, symbol, token, from_timestamp, to_timestamp):
        self.intraday_calls.append((symbol, token, from_timestamp, to_timestamp))
        if symbol in self.fail_on:
            raise ConnectionError("simulated source failure")
        return [c for c in self.candles_by_symbol.get(symbol, [])
                if "timestamp" in c
                and from_timestamp <= datetime.fromisoformat(c["timestamp"]) <= to_timestamp]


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
            pass

    def test_store_and_load_daily_round_trip(self):
        rows = consecutive_trading_days(self.base, 5)
        result = self.cache.store_candles("REL-EQ", "12345", rows, "fake")
        self.assertEqual(result["stored"], 5)
        self.assertEqual(result["skipped"], 0)
        loaded = self.cache.load_candles_daily("REL-EQ", "12345",
                                               date(2026, 12, 1), self.base)
        self.assertEqual(len(loaded), 5)
        self.assertEqual(loaded[0].symbol, "REL-EQ")
        # Chronological: Dec 14 (idx 0) opens at 24.00 -> 2400 paise; conversion once.
        self.assertEqual(loaded[0].open, paise(24.00))
        self.assertEqual(loaded[-1].open, paise(24.40))
        self.assertEqual(loaded[-1].volume, 104000)
        # trade_timestamp/trade_date consistency.
        self.assertEqual(loaded[-1].trade_date, self.base)

    def test_price_converted_once_not_twice(self):
        # A source returning 2500 rupees must store 250000 paise, not 25,000,000.
        row = make_candle_row(self.base, open_=25.00, high=25.20, low=24.90, close=25.10)
        result = self.cache.store_candles("REL-EQ", "12345", [row], "fake")
        self.assertEqual(result["stored"], 1)
        loaded = self.cache.load_candles_daily("REL-EQ", "12345", self.base, self.base)
        self.assertEqual(loaded[0].open, paise(25.00))
        self.assertEqual(loaded[0].close, paise(25.10))
        # Confirm we did NOT store 25,000,000 paise (the double-conversion defect).
        self.assertNotEqual(loaded[0].open, paise(2500.00))
        self.assertNotEqual(loaded[0].open, 25000000)

    def test_intraday_candles_stored_and_loaded(self):
        rows = consecutive_intraday_minutes(self.base, 30)
        result = self.cache.store_candles("REL-EQ", "12345", rows, "fake")
        self.assertEqual(result["stored"], 30)
        open_ts = datetime(self.base.year, self.base.month, self.base.day, 9, 15,
                           tzinfo=IST).astimezone(timezone.utc)
        close_ts = datetime(self.base.year, self.base.month, self.base.day, 15, 30,
                            tzinfo=IST).astimezone(timezone.utc)
        loaded = self.cache.load_candles("REL-EQ", "12345",
                                         from_timestamp=open_ts, to_timestamp=close_ts)
        self.assertEqual(len(loaded), 30)
        self.assertEqual(loaded[0].trade_timestamp, open_ts)

    def test_load_bounded_by_end_timestamp_no_look_ahead(self):
        rows = consecutive_intraday_minutes(self.base, 30)
        self.cache.store_candles("REL-EQ", "12345", rows, "fake")
        mid = rows[14]["timestamp"]
        loaded = self.cache.load_candles("REL-EQ", "12345",
                                         from_timestamp=rows[0]["timestamp"],
                                         to_timestamp=mid)
        self.assertEqual(len(loaded), 15)

    def test_upsert_is_idempotent(self):
        rows = consecutive_trading_days(self.base, 3)
        self.cache.store_candles("REL-EQ", "12345", rows, "fake")
        self.cache.store_candles("REL-EQ", "12345", rows, "fake")
        loaded = self.cache.load_candles_daily("REL-EQ", "12345",
                                               date(2026, 12, 1), self.base)
        self.assertEqual(len(loaded), 3)

    def test_invalid_ohlc_rejected(self):
        bad = [make_candle_row(self.base, open_=24.20, high=24.10,
                               low=23.90, close=24.10)]  # open > high
        result = self.cache.store_candles("REL-EQ", "12345", bad, "fake")
        self.assertEqual(result["stored"], 0)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(len(result["issues"]), 1)
        self.assertEqual(result["issues"][0].kind, "invalid")
        self.assertEqual(self.cache.load_candles_daily("REL-EQ", "12345",
                                                       date(2026, 12, 1), self.base), [])

    def test_negative_volume_rejected(self):
        bad = [make_candle_row(self.base, volume=-100)]
        result = self.cache.store_candles("REL-EQ", "12345", bad, "fake")
        self.assertEqual(result["stored"], 0)
        self.assertEqual(result["issues"][0].kind, "invalid")

    def test_duplicate_timestamp_rejected(self):
        dup = [make_candle_row(self.base), make_candle_row(self.base)]
        result = self.cache.store_candles("REL-EQ", "12345", dup, "fake")
        self.assertEqual(result["stored"], 1)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["issues"][0].kind, "duplicate")

    def test_future_candle_not_stored(self):
        # Derive a date that is always in the future relative to the test run.
        future = datetime.now(timezone.utc).date() + timedelta(days=1)
        result = self.cache.store_candles("REL-EQ", "12345",
                                          [make_candle_row(future)], "fake")
        self.assertEqual(result["stored"], 0)
        self.assertEqual(result["issues"][0].kind, "future")

    def test_paise_mislabeled_as_rupees_rejected(self):
        # Source accidentally returns 250000 (paise) as if rupees -> boundary rejects.
        row = make_candle_row(self.base, open_=250000.00)
        result = self.cache.store_candles("REL-EQ", "12345", [row], "fake")
        self.assertEqual(result["stored"], 0)
        self.assertEqual(result["issues"][0].kind, "invalid")

    def test_missing_trading_dates(self):
        candles = consecutive_trading_days(self.base, 5)
        keep = [candles[0], candles[2], candles[4]]
        self.cache.store_candles("REL-EQ", "12345", keep, "fake")
        from_date = datetime.strptime(candles[0]["date"], "%Y-%m-%d").date()
        to_date = datetime.strptime(candles[-1]["date"], "%Y-%m-%d").date()
        missing = self.cache.missing_trading_dates("REL-EQ", "12345", from_date, to_date)
        self.assertEqual(len(missing), 2)

    def test_daily_absence_is_source_scoped_and_cleared_by_later_candle(self):
        saturday = date(2026, 12, 19)
        self.assertEqual(self.cache.record_daily_absences(
            "REL-EQ", "12345", [self.base, saturday], "fake"), 1)
        self.assertEqual(self.cache.confirmed_daily_absences(
            "REL-EQ", "12345", "fake", date(2026, 12, 1), self.base), [self.base])
        self.assertEqual(self.cache.confirmed_daily_absences(
            "REL-EQ", "12345", "other", date(2026, 12, 1), self.base), [])
        row = make_candle_row(self.base)
        self.cache.store_candles("REL-EQ", "12345", [row], "fake")
        self.assertEqual(self.cache.confirmed_daily_absences(
            "REL-EQ", "12345", "fake", date(2026, 12, 1), self.base), [])

    def test_missing_intraday_timestamps(self):
        rows = consecutive_intraday_minutes(self.base, 30)
        # Store only the first and last minute.
        self.cache.store_candles("REL-EQ", "12345", [rows[0], rows[-1]], "fake")
        missing = self.cache.missing_intraday_timestamps("REL-EQ", "12345", self.base, 1)
        # Session 09:15-15:30 = 375 minute slots; 2 stored -> 373 missing.
        self.assertEqual(len(missing), 373)

    def test_incremental_update_fetches_only_missing(self):
        source = FakeSource({"REL-EQ": consecutive_trading_days(self.base, 5)})
        cache = HistoricalCache(path=self.path, source=source)
        existing = consecutive_trading_days(self.base, 5)[:2]
        cache.store_candles("REL-EQ", "12345", existing, "fake")
        from_date = datetime.strptime(existing[0]["date"], "%Y-%m-%d").date()
        result = cache.update_daily("REL-EQ", "12345", source, from_date, self.base)
        self.assertEqual(result["stored"], 3)
        self.assertEqual(len(source.calls), 1)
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

    def test_coverage_in_window(self):
        candles = consecutive_trading_days(self.base, 5)
        self.cache.store_candles("REL-EQ", "12345", candles, "fake")
        cov = self.cache.coverage_in_window("REL-EQ", "12345",
                                            date(2026, 12, 14), self.base)
        self.assertEqual(cov["fetched_window"], 5)
        self.assertEqual(cov["expected_window"], 5)
        self.assertEqual(cov["completeness_window"], 1.0)

    def test_validate_range_finds_missing(self):
        candles = consecutive_trading_days(self.base, 5)
        self.cache.store_candles("REL-EQ", "12345", candles, "fake")
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM candles WHERE trade_date=?",
                       (candles[2]["date"],))
            db.commit()
        from_date = datetime.strptime(candles[0]["date"], "%Y-%m-%d").date()
        to_date = datetime.strptime(candles[-1]["date"], "%Y-%m-%d").date()
        issues = self.cache.validate_range("REL-EQ", "12345", from_date, to_date)
        kinds = {i.kind for i in issues}
        self.assertIn("missing", kinds)

    def test_average_volume(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00), paise(24.20), paise(23.90), paise(24.10),
                          100000 + i * 1000) for i in range(1, 26)]
        avg = HistoricalCache.average_volume(candles, window=20)
        self.assertAlmostEqual(avg, 115500.0)

    def test_average_volume_insufficient_data(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00), paise(24.20), paise(23.90), paise(24.10),
                          100000) for i in range(1, 6)]
        self.assertIsNone(HistoricalCache.average_volume(candles, window=20))

    def test_atr_wilder(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00 + i * 0.05), paise(24.10 + i * 0.05),
                          paise(23.90 + i * 0.05), paise(24.00 + i * 0.05),
                          100000) for i in range(1, 17)]
        atr = HistoricalCache.atr(candles, window=14)
        self.assertIsNotNone(atr)
        # ATR is in paise (candle prices are stored in paise): 0.20 rupees = 20 paise.
        self.assertAlmostEqual(atr, paise(0.20))

    def test_atr_insufficient_data(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00), paise(24.20), paise(23.90), paise(24.10),
                          100000) for i in range(1, 8)]
        self.assertIsNone(HistoricalCache.atr(candles, window=14))

    def test_volatility(self):
        prices = [24.00, 24.10, 23.90, 24.20, 23.80, 24.30, 23.70, 24.40, 23.60, 24.50,
                  23.50, 24.60, 23.40, 24.70, 23.30, 24.80, 23.20, 24.90, 23.10, 25.00,
                  23.00]
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(p), paise(p + 0.10), paise(p - 0.10), paise(p + 0.05),
                          100000) for i, p in enumerate(prices, start=1)]
        vol = HistoricalCache.volatility(candles, window=20)
        self.assertIsNotNone(vol)
        self.assertGreater(vol, 0)

    def test_relative_volume(self):
        self.assertAlmostEqual(HistoricalCache.relative_volume(200000, 100000), 2.0)
        self.assertIsNone(HistoricalCache.relative_volume(100000, None))
        self.assertIsNone(HistoricalCache.relative_volume(100000, 0))

    def test_rsi(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00 + i * 0.01), paise(24.40 + i * 0.01),
                          paise(24.00 + i * 0.01), paise(24.20 + i * 0.01),
                          100000) for i in range(1, 17)]
        rsi = HistoricalCache.rsi(candles, window=14)
        self.assertIsNotNone(rsi)
        self.assertGreater(rsi, 70)

    def test_rsi_insufficient_data(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00), paise(24.20), paise(23.90), paise(24.10),
                          100000) for i in range(1, 8)]
        self.assertIsNone(HistoricalCache.rsi(candles, window=14))

    def test_ema(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00 + i * 0.01), paise(24.40 + i * 0.01),
                          paise(24.00 + i * 0.01), paise(24.20 + i * 0.01),
                          100000) for i in range(1, 26)]
        ema = HistoricalCache.ema(candles, window=20)
        self.assertIsNotNone(ema)
        closes = [c.close for c in candles]
        self.assertGreaterEqual(ema, min(closes))
        self.assertLessEqual(ema, max(closes))

    def test_ema_insufficient_data(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00), paise(24.20), paise(23.90), paise(24.10),
                          100000) for i in range(1, 5)]
        self.assertIsNone(HistoricalCache.ema(candles, window=20))

    def test_vwap(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00), paise(24.20), paise(23.90), paise(24.10),
                          100000) for i in range(1, 6)]
        vwap = HistoricalCache.vwap(candles)
        self.assertIsNotNone(vwap)
        # VWAP is computed in paise; convert to rupees for comparison.
        typical = (24.20 + 23.90 + 24.10) / 3.0
        self.assertAlmostEqual(vwap / 100, typical)

    def test_vwap_empty(self):
        self.assertIsNone(HistoricalCache.vwap([]))

    def test_session_vwap_filters_by_date(self):
        d1 = date(2026, 12, 17)
        d2 = date(2026, 12, 18)
        candles = [
            Candle("REL-EQ", "12345", ts(2026, 12, 17, 9, 15), d1,
                   paise(24.00), paise(24.20), paise(23.90), paise(24.10), 100000),
            Candle("REL-EQ", "12345", ts(2026, 12, 18, 9, 15), d2,
                   paise(25.00), paise(25.20), paise(24.90), paise(25.10), 100000),
        ]
        vwap = HistoricalCache.session_vwap(candles, d2)
        self.assertIsNotNone(vwap)
        typical = (25.20 + 24.90 + 25.10) / 3.0
        self.assertAlmostEqual(vwap / 100, typical)

    def test_opening_range_intraday(self):
        candles = []
        ts = datetime(self.base.year, self.base.month, self.base.day, 9, 15, tzinfo=IST).astimezone(timezone.utc)
        for i in range(20):
            t = ts + timedelta(minutes=i)
            candles.append(Candle("REL-EQ", "12345", t, self.base,
                                  paise(24.00 + i * 0.01), paise(24.20 + i * 0.01),
                                  paise(23.90 + i * 0.01), paise(24.10 + i * 0.01),
                                  100000))
        rng = HistoricalCache.opening_range(candles, opening_minutes=15)
        self.assertIsNotNone(rng)
        self.assertEqual(rng["high"], max(c.high for c in candles[:15]))
        self.assertEqual(rng["low"], min(c.low for c in candles[:15]))
        self.assertEqual(rng["minutes"], 15)

    def test_opening_range_insufficient(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00), paise(24.20), paise(23.90), paise(24.10),
                          100000) for i in range(1, 5)]
        self.assertIsNone(HistoricalCache.opening_range(candles, opening_minutes=15))

    def test_opening_range_uses_ist_window_and_session_date(self):
        day = date(2026, 12, 18)
        start = datetime(2026, 12, 18, 9, 10, tzinfo=IST).astimezone(timezone.utc)
        candles = []
        for i in range(25):
            at = start + timedelta(minutes=i)
            local = at.astimezone(IST)
            in_window = (9, 15) <= (local.hour, local.minute) < (9, 30)
            high = paise(25.0 if in_window else (30.0 if local.minute < 15 else 26.0))
            low = paise(24.0 if in_window else 10.0)
            candles.append(Candle("REL-EQ", "12345", at, day,
                                  paise(24.5), high, low, paise(24.6), 100000))
        rng = HistoricalCache.opening_range(candles, opening_minutes=15, trade_date=day)
        self.assertIsNotNone(rng)
        self.assertEqual((rng["high"], rng["low"], rng["bars"]),
                         (paise(25.0), paise(24.0), 15))

    def test_opening_range_sparse_window_bars(self):
        day = date(2026, 12, 18)
        start = datetime(2026, 12, 18, 9, 15, tzinfo=IST).astimezone(timezone.utc)
        candles = [
            Candle("REL-EQ", "12345", start + timedelta(minutes=off), day,
                   paise(24.2), paise(high), paise(low), paise(24.2), 100000)
            for off, high, low in ((0, 24.5, 24.1), (4, 24.7, 23.9),
                                   (14, 24.4, 24.0), (15, 25.5, 24.8))
        ]
        rng = HistoricalCache.opening_range(candles, opening_minutes=15, trade_date=day)
        self.assertEqual((rng["high"], rng["low"], rng["bars"]),
                         (paise(24.7), paise(23.9), 3))

    def test_minute_absence_is_source_scoped_and_cleared_by_later_candle(self):
        self.base = date(2026, 12, 18)
        at = datetime(2026, 12, 18, 9, 16, tzinfo=IST).astimezone(timezone.utc)
        off_session = datetime(2026, 12, 18, 9, 10, tzinfo=IST).astimezone(timezone.utc)
        saturday = datetime(2026, 12, 19, 9, 16, tzinfo=IST).astimezone(timezone.utc)
        recorded = self.cache.record_minute_absences(
            "REL-EQ", "12345", [at, off_session, saturday,
                                at + timedelta(seconds=30)], "fake")
        self.assertEqual(recorded, 1)
        self.assertEqual(self.cache.confirmed_minute_absences(
            "REL-EQ", "12345", "fake", self.base, self.base), [at])
        self.assertEqual(self.cache.confirmed_minute_absences(
            "REL-EQ", "12345", "other", self.base, self.base), [])
        # Storing the real candle clears the confirmed absence.
        row = make_candle_row(self.base, timestamp=at)
        self.cache.store_candles("REL-EQ", "12345", [row], "fake")
        self.assertEqual(self.cache.confirmed_minute_absences(
            "REL-EQ", "12345", "fake", self.base, self.base), [])

    def test_compute_indicators(self):
        candles = [Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                          paise(24.00 + i * 0.01), paise(24.40 + i * 0.01),
                          paise(24.00 + i * 0.01), paise(24.20 + i * 0.01),
                          100000 + i * 1000) for i in range(1, 22)]
        result = compute_indicators(candles)
        self.assertIsNotNone(result["average_volume"])
        self.assertIsNotNone(result["atr"])
        self.assertIsNotNone(result["volatility"])
        self.assertIsNotNone(result["rsi"])
        self.assertIsNotNone(result["ema"])
        self.assertIsNotNone(result["vwap"])
        self.assertEqual(result["candle_count"], 21)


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
            return [make_candle_row(from_date)]
        source = KotakHistoricalSource(fetch)
        source.fetch_daily("REL-EQ", "12345", date(2026, 12, 1), date(2026, 12, 5))
        self.assertEqual(source.call_count, 1)
        self.assertEqual(source.name, "kotak")

    def test_kotak_intraday_source_records_calls(self):
        def fetch(symbol, token, from_ts, to_ts):
            return [make_candle_row(date(2026, 12, 18),
                                    timestamp=datetime(2026, 12, 18, 9, 15,
                                                         tzinfo=IST).astimezone(timezone.utc))]
        source = KotakHistoricalSource(lambda s, t, f, to: [], fetch)
        source.fetch_intraday("REL-EQ", "12345",
                              datetime(2026, 12, 18, 9, 15, tzinfo=IST).astimezone(timezone.utc),
                              datetime(2026, 12, 18, 9, 16, tzinfo=IST).astimezone(timezone.utc))
        self.assertEqual(source.intraday_call_count, 1)

    def test_nse_source_disabled_by_default(self):
        with self.assertRaises(CandleError):
            NseHistoricalSource()

    def test_nse_source_enabled_with_authorization(self):
        source = NseHistoricalSource(authorize_nse=True)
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


class CacheVersioningTests(unittest.TestCase):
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
            pass

    def test_schema_version_initialized(self):
        version = self.cache.schema_version()
        self.assertEqual(version, "2")

    def test_data_version_defaults_to_unset(self):
        self.assertEqual(self.cache.data_version(), "unset")

    def test_set_and_get_data_version(self):
        self.cache.set_data_version("kotak-2026-09-07-to-2026-12-03",
                                    note="40 symbols, daily + 20MICRONS-EQ intraday")
        self.assertEqual(
            self.cache.data_version(),
            "kotak-2026-09-07-to-2026-12-03",
        )

    def test_data_version_persists_across_reopen(self):
        self.cache.set_data_version("v1")
        self.cache.close()
        cache2 = HistoricalCache(path=self.path, source=FakeSource({}))
        try:
            self.assertEqual(cache2.data_version(), "v1")
        finally:
            cache2.close()


if __name__ == "__main__":
    unittest.main()
