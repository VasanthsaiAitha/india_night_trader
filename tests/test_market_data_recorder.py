"""Offline tests for the PAPER market data recorder.

No broker contact, no external data downloads, no real orders. All tests use
temporary SQLite databases and in-memory observation dicts.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.market_data.recorder import (
    DEFAULT_DB_PATH,
    RecordingConfig,
    MarketDataRecorder,
)


def utc_iso(**kwargs):
    """Return an ISO-8601 UTC timestamp for a datetime constructed from kwargs."""
    return datetime(kwargs.get("year", 2026), kwargs.get("month", 12),
                    kwargs.get("day", 30), kwargs.get("hour", 9),
                    kwargs.get("minute", 15), kwargs.get("second", 0),
                    tzinfo=timezone.utc).isoformat()


class RecordingConfigTests(unittest.TestCase):
    def test_defaults_are_disabled(self):
        cfg = RecordingConfig()
        self.assertFalse(cfg.enabled)
        self.assertFalse(cfg.is_authorized())
        self.assertFalse(cfg.storage_permission_confirmed)
        self.assertFalse(cfg.retention_permission_confirmed)

    def test_authorized_requires_all_three(self):
        cfg = RecordingConfig(enabled=True)
        self.assertFalse(cfg.is_authorized())
        cfg.storage_permission_confirmed = True
        self.assertFalse(cfg.is_authorized())
        cfg.retention_permission_confirmed = True
        self.assertTrue(cfg.is_authorized())

    def test_default_db_path_is_under_output(self):
        self.assertTrue(str(DEFAULT_DB_PATH).startswith(str(Path.cwd())))
        self.assertEqual(DEFAULT_DB_PATH.name, "market_data_recorder.sqlite3")


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "recorder.sqlite3"

    def tearDown(self):
        try:
            self.temp.cleanup()
        except Exception:
            pass

    def _enabled_config(self):
        return RecordingConfig(
            enabled=True,
            db_path=self.db_path,
            max_queue_records=100,
            max_stored_records=10_000,
            retention_days=3650,
            storage_permission_confirmed=True,
            retention_permission_confirmed=True,
        )

    def test_disabled_recorder_accepts_nothing(self):
        cfg = RecordingConfig(enabled=False, db_path=self.db_path)
        rec = MarketDataRecorder(cfg)
        self.assertFalse(rec.enabled)
        self.assertFalse(rec.record(symbol="REL-EQ", exchange_timestamp=utc_iso()))
        self.assertEqual(rec.queue_size, 0)
        self.assertEqual(rec.dropped_count, 0)
        self.assertEqual(rec.flush(), 0)

    def test_enabled_but_unauthorized_is_disabled(self):
        cfg = RecordingConfig(
            enabled=True, db_path=self.db_path,
            storage_permission_confirmed=False,
            retention_permission_confirmed=False,
        )
        rec = MarketDataRecorder(cfg)
        self.assertFalse(rec.enabled)
        self.assertFalse(rec.record(symbol="REL-EQ", exchange_timestamp=utc_iso()))

    def test_record_and_flush_persists(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        ets = utc_iso(hour=9, minute=15)
        obs_at = utc_iso(hour=9, minute=16)
        self.assertTrue(rec.record(
            symbol="REL-EQ", token="12345",
            exchange_timestamp=ets, observed_at=obs_at,
            source="test",
            bid_paise=2400, ask_paise=2401,
            bid_size=100, ask_size=100,
            last_traded_price_paise=2400,
            volume=5000,
            interval="1min",
            candle_open_paise=2399, candle_high_paise=2402,
            candle_low_paise=2398, candle_close_paise=2400,
            signal_generated_at=utc_iso(hour=9, minute=14),
            signal_evaluated_at=utc_iso(hour=9, minute=14, second=30),
            fill_timestamp=utc_iso(hour=9, minute=15, second=5),
            entry_reason="breakout",
            exit_reason="target",
            payload={"key": "value"},
        ))
        self.assertEqual(rec.queue_size, 1)
        written = rec.flush()
        self.assertEqual(written, 1)
        self.assertEqual(rec.stats["flushed_records"], 1)

    def test_flush_writes_all_fields(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        ets = utc_iso(hour=9, minute=15)
        rec.record(symbol="REL-EQ", exchange_timestamp=ets,
                   bid_paise=2400, ask_paise=2401, volume=5000)
        rec.flush()
        # Verify via SQLite directly.
        import sqlite3
        db = sqlite3.connect(str(self.db_path))
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM market_data_observations").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["symbol"], "REL-EQ")
        self.assertEqual(row["bid_paise"], 2400)
        self.assertEqual(row["ask_paise"], 2401)
        self.assertEqual(row["volume"], 5000)
        self.assertIsNone(row["token"])
        self.assertIsNone(row["entry_reason"])
        db.close()

    def test_record_signal_convenience(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        ets = utc_iso(hour=9, minute=15)
        self.assertTrue(rec.record_signal(
            symbol="REL-EQ", exchange_timestamp=ets,
            signal_generated_at=utc_iso(hour=9, minute=14),
            signal_evaluated_at=utc_iso(hour=9, minute=14, second=30),
            entry_reason="breakout",
        ))
        rec.flush()
        import sqlite3
        db = sqlite3.connect(str(self.db_path))
        row = db.execute(
            "SELECT entry_reason, signal_generated_at, signal_evaluated_at "
            "FROM market_data_observations WHERE symbol='REL-EQ'"
        ).fetchone()
        self.assertEqual(row[0], "breakout")
        self.assertIsNotNone(row[1])
        self.assertIsNotNone(row[2])
        db.close()

    def test_record_fill_convenience(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        ets = utc_iso(hour=9, minute=15)
        self.assertTrue(rec.record_fill(
            symbol="REL-EQ", exchange_timestamp=ets,
            fill_timestamp=utc_iso(hour=9, minute=15, second=5),
            exit_reason="stop",
        ))
        rec.flush()
        import sqlite3
        db = sqlite3.connect(str(self.db_path))
        row = db.execute(
            "SELECT exit_reason, fill_timestamp FROM market_data_observations "
            "WHERE symbol='REL-EQ'"
        ).fetchone()
        self.assertEqual(row[0], "stop")
        self.assertIsNotNone(row[1])
        db.close()

    def test_record_candle_convenience(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        ets = utc_iso(hour=9, minute=15)
        self.assertTrue(rec.record_candle(
            symbol="REL-EQ", exchange_timestamp=ets,
            interval="1min", open_paise=2399, high_paise=2402,
            low_paise=2398, close_paise=2400, volume=5000,
        ))
        rec.flush()
        import sqlite3
        db = sqlite3.connect(str(self.db_path))
        row = db.execute(
            "SELECT interval, candle_open_paise, candle_high_paise, "
            "candle_low_paise, candle_close_paise, volume "
            "FROM market_data_observations WHERE symbol='REL-EQ'"
        ).fetchone()
        self.assertEqual(row[0], "1min")
        self.assertEqual(row[1], 2399)
        self.assertEqual(row[2], 2402)
        self.assertEqual(row[3], 2398)
        self.assertEqual(row[4], 2400)
        self.assertEqual(row[5], 5000)
        db.close()

    def test_record_quote_convenience(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        ets = utc_iso(hour=9, minute=15)
        self.assertTrue(rec.record_quote(
            symbol="REL-EQ", exchange_timestamp=ets,
            bid_paise=2400, ask_paise=2401, bid_size=100, ask_size=100,
            last_traded_price_paise=2400, volume=5000,
        ))
        rec.flush()
        import sqlite3
        db = sqlite3.connect(str(self.db_path))
        row = db.execute(
            "SELECT bid_paise, ask_paise, bid_size, ask_size, "
            "last_traded_price_paise, volume FROM market_data_observations "
            "WHERE symbol='REL-EQ'"
        ).fetchone()
        self.assertEqual(row[0], 2400)
        self.assertEqual(row[1], 2401)
        self.assertEqual(row[2], 100)
        self.assertEqual(row[3], 100)
        self.assertEqual(row[4], 2400)
        self.assertEqual(row[5], 5000)
        db.close()

    def test_invalid_exchange_timestamp_is_rejected(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        self.assertFalse(rec.record(symbol="REL-EQ", exchange_timestamp="not-a-timestamp"))
        self.assertEqual(rec.queue_size, 0)
        self.assertEqual(rec.flush(), 0)

    def test_bounded_queue_drops_oldest(self):
        cfg = RecordingConfig(
            enabled=True, db_path=self.db_path,
            max_queue_records=3,
            retention_days=3650,
            storage_permission_confirmed=True,
            retention_permission_confirmed=True,
        )
        rec = MarketDataRecorder(cfg)
        base = datetime(2026, 12, 30, 9, 15, tzinfo=timezone.utc)
        for i in range(5):
            ets = (base + timedelta(seconds=i)).isoformat()
            rec.record(symbol=f"SYM{i}", exchange_timestamp=ets)
        # Queue maxlen is 3, so only the last 3 remain; 2 dropped.
        self.assertEqual(rec.queue_size, 3)
        self.assertEqual(rec.dropped_count, 2)
        rec.flush()
        import sqlite3
        db = sqlite3.connect(str(self.db_path))
        symbols = [r[0] for r in db.execute(
            "SELECT symbol FROM market_data_observations ORDER BY exchange_timestamp"
        )]
        db.close()
        self.assertEqual(symbols, ["SYM2", "SYM3", "SYM4"])

    def test_stats_report(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        rec.record(symbol="REL-EQ", exchange_timestamp=utc_iso())
        stats = rec.stats
        self.assertTrue(stats["enabled"])
        self.assertEqual(stats["queued_records"], 1)
        self.assertEqual(stats["max_queue_records"], 100)
        self.assertEqual(stats["dropped_records"], 0)
        self.assertEqual(stats["storage_permission_confirmed"], True)
        self.assertEqual(stats["retention_permission_confirmed"], True)

    def test_count_by_symbol(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        rec.record(symbol="REL-EQ", exchange_timestamp=utc_iso(hour=9, minute=15))
        rec.record(symbol="REL-EQ", exchange_timestamp=utc_iso(hour=9, minute=16))
        rec.record(symbol="TCS-EQ", exchange_timestamp=utc_iso(hour=9, minute=15))
        rec.flush()
        self.assertEqual(rec.count_by_symbol("REL-EQ"), 2)
        self.assertEqual(rec.count_by_symbol("TCS-EQ"), 1)
        self.assertEqual(rec.count_by_symbol("INFY-EQ"), 0)

    def test_observations_for_symbol(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        t1 = utc_iso(hour=9, minute=15)
        t2 = utc_iso(hour=9, minute=16)
        rec.record(symbol="REL-EQ", exchange_timestamp=t1)
        rec.record(symbol="REL-EQ", exchange_timestamp=t2)
        rec.flush()
        rows = rec.observations_for_symbol("REL-EQ")
        self.assertEqual(len(rows), 2)
        # Newest first.
        self.assertEqual(datetime.fromisoformat(rows[0]["exchange_timestamp"]), datetime.fromisoformat(t2))
        self.assertEqual(datetime.fromisoformat(rows[1]["exchange_timestamp"]), datetime.fromisoformat(t1))

    def test_empty_db_queries_return_zero(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        self.assertEqual(rec.count_by_symbol("REL-EQ"), 0)
        self.assertEqual(len(rec.observations_for_symbol("REL-EQ")), 0)

    def test_flush_when_disabled_returns_zero(self):
        cfg = RecordingConfig(enabled=False, db_path=self.db_path)
        rec = MarketDataRecorder(cfg)
        self.assertEqual(rec.flush(), 0)

    def test_close_flushes(self):
        cfg = self._enabled_config()
        rec = MarketDataRecorder(cfg)
        rec.record(symbol="REL-EQ", exchange_timestamp=utc_iso())
        rec.close()
        import sqlite3
        db = sqlite3.connect(str(self.db_path))
        count = db.execute(
            "SELECT COUNT(*) FROM market_data_observations"
        ).fetchone()[0]
        db.close()
        self.assertEqual(count, 1)


class RecorderRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "recorder.sqlite3"

    def tearDown(self):
        try:
            self.temp.cleanup()
        except Exception:
            pass

    def test_record_count_limit_enforced_on_flush(self):
        cfg = RecordingConfig(
            enabled=True, db_path=self.db_path,
            max_queue_records=1000,
            max_stored_records=3,
            retention_days=3650,
            storage_permission_confirmed=True,
            retention_permission_confirmed=True,
        )
        rec = MarketDataRecorder(cfg)
        base = datetime(2026, 12, 30, 9, 15, tzinfo=timezone.utc)
        for i in range(5):
            ets = (base + timedelta(seconds=i)).isoformat()
            rec.record(symbol=f"SYM{i}", exchange_timestamp=ets)
        rec.flush()
        import sqlite3
        db = sqlite3.connect(str(self.db_path))
        count = db.execute("SELECT COUNT(*) FROM market_data_observations").fetchone()[0]
        db.close()
        self.assertLessEqual(count, 3)


if __name__ == "__main__":
    unittest.main()
