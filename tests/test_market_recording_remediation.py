"""Offline recorder fault, provenance and PAPER equivalence regressions."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from backend.market_data.cache import HistoricalCache
from backend.market_data.recorder import MarketDataRecorder, RecordingConfig
from scripts.utilities.market_recording_quality import audit, import_minutes
from tests.test_paper_full_day_regimes import play_day


AUTHORIZED = dict(enabled=True, storage_permission_confirmed=True,
                  retention_permission_confirmed=True, retention_days=365)


class RecorderRemediationTests(unittest.TestCase):
    def test_connection_lock_and_ambiguous_commit_preserve_batch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recording.sqlite3"
            recorder = MarketDataRecorder(RecordingConfig(db_path=path, **AUTHORIZED))
            at = datetime.now(timezone.utc)
            recorder.record(symbol="SYN-EQ", observed_at=at)
            with patch.object(recorder, "_connect", side_effect=sqlite3.OperationalError):
                with self.assertRaises(sqlite3.OperationalError):
                    recorder.flush()
            self.assertEqual(recorder.queue_size, 1)
            recorder._ensure_schema()
            with closing(sqlite3.connect(path)) as blocker:
                blocker.execute("BEGIN EXCLUSIVE")
                with self.assertRaises(sqlite3.OperationalError):
                    recorder.flush()
                self.assertEqual(recorder.queue_size, 1)
                blocker.rollback()
            with patch.object(recorder, "_enforce_retention", side_effect=sqlite3.OperationalError):
                with self.assertRaises(sqlite3.OperationalError):
                    recorder.flush()
            self.assertEqual(recorder.count_by_symbol("SYN-EQ"), 0)
            # Replay the exact batch identity after the first successful commit.
            pending = recorder._pending
            recorder.flush()
            recorder._pending = pending
            self.assertTrue(recorder.close())
            run, = audit(path)
            self.assertEqual(run["write_errors"], 3)
            self.assertEqual(run["missing_sequences"], 0)
            self.assertEqual(run["event_counts"], {"observation": 1})
            restarted = MarketDataRecorder(RecordingConfig(db_path=path, **AUTHORIZED))
            restarted.record(symbol="SYN-EQ", observed_at=at)
            self.assertTrue(restarted.close())
            self.assertEqual(restarted.count_by_symbol("SYN-EQ"), 2)
            self.assertEqual(len(audit(path)), 2)

    def test_overflow_invalid_time_and_raw_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "recording.sqlite3"
            recorder = MarketDataRecorder(RecordingConfig(
                db_path=path, max_queue_records=1, **AUTHORIZED,
            ))
            self.assertFalse(recorder.record(symbol="SYN-EQ", fill_timestamp="2026-12-15"))
            for _ in range(2):
                self.assertTrue(recorder.record(symbol="SYN-EQ", payload={"password": "fake-secret"}))
            self.assertTrue(recorder.close())
            run, = audit(path)
            self.assertEqual((run["invalid"], run["dropped"], run["missing_sequences"]), (1, 1, 1))
            self.assertFalse(run["complete_capture"])
            self.assertNotIn(b"fake-secret", path.read_bytes())

    def test_newer_cache_unchanged_and_legacy_daily_migrated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cache.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE cache_meta(key TEXT PRIMARY KEY, value TEXT)")
                db.execute("INSERT INTO cache_meta VALUES ('schema_version', '99')")
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                HistoricalCache(path)
            self.assertEqual(path.read_bytes(), before)
            pragma_path = Path(folder) / "pragma.sqlite3"
            with closing(sqlite3.connect(pragma_path)) as db:
                db.execute("PRAGMA user_version=99")
            before = pragma_path.read_bytes()
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                HistoricalCache(pragma_path)
            self.assertEqual(pragma_path.read_bytes(), before)
            legacy = Path(folder) / "legacy.sqlite3"
            with closing(sqlite3.connect(legacy)) as db, db:
                db.execute("CREATE TABLE candles(symbol TEXT, token TEXT, trade_date TEXT, "
                           "open INTEGER, high INTEGER, low INTEGER, close INTEGER, volume INTEGER, "
                           "source TEXT, fetched_at TEXT, PRIMARY KEY(symbol,token,trade_date))")
                db.execute("INSERT INTO candles VALUES ('SYN-EQ','1','2026-12-01',100,102,99,101,2,'legacy','old')")
            with HistoricalCache(legacy) as cache:
                self.assertEqual(cache.schema_version(), "2")
                self.assertEqual(cache._connect().execute(
                    "SELECT trade_timestamp, close, source FROM candles"
                ).fetchone(), ("2026-12-01T00:00:00+00:00", 101, "legacy"))
            with HistoricalCache(legacy) as cache:
                self.assertEqual(cache._connect().execute("SELECT COUNT(*) FROM candles").fetchone()[0], 1)

    def test_local_import_provenance_and_holdout(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "minutes.csv"
            fixture = "SYN-EQ,1,2026-12-01T09:15:00+05:30,paise,100,102,99,101,2\n"
            source.write_text(
                "symbol,token,timestamp,unit,open,high,low,close,volume\n"
                + fixture * 2 + fixture.replace("12-01", "12-04"), encoding="utf-8",
            )
            destination = root / "dataset.sqlite3"
            report = import_minutes(source, destination, "Synthetic fixture approved for local retention.")
            self.assertEqual(report["issues"], {"duplicate": 1, "holdout_excluded": 1})
            self.assertEqual(report["coverage"][0]["missing_minutes"], 374)
            self.assertFalse(report["exact_replay"])
            with HistoricalCache(destination) as cache:
                self.assertEqual(cache.data_version(), report["dataset_id"])

    def test_identical_offline_paper_day_with_recording_and_writer_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            results = []
            for name in ("baseline", "recording", "failure"):
                target = root / name
                target.mkdir()
                if name == "failure":
                    (target / "session").mkdir()
                    path = target / "session" / "market-recording.sqlite3"
                    path.write_bytes(b"invalid SQLite file")
                results.append(play_day(
                    target, "volatile", poll_seconds=300,
                    recording=None if name == "baseline" else AUTHORIZED,
                ))
            baseline, baseline_stats = results[0]
            for report, stats in results[1:]:
                for key in ("fills", "equity", "events"):
                    self.assertEqual(report[key], baseline[key])
                for key in ("quote_batches", "candle_calls"):
                    self.assertEqual(stats[key], baseline_stats[key])
            run, = audit(root / "recording" / "session" / "market-recording.sqlite3")
            self.assertTrue(run["complete_capture"], run)
            self.assertEqual(run["event_counts"]["fill"], len(baseline["fills"]))
            for kind in ("quote", "candle", "signal", "evaluation", "decision", "lifecycle"):
                self.assertGreater(run["event_counts"][kind], 0)
            self.assertFalse((root / "baseline" / "session" / "market-recording.sqlite3").exists())
            self.assertEqual((root / "failure" / "session" / "market-recording.sqlite3").read_bytes(),
                             b"invalid SQLite file")
            print("PAPER recorder evidence", json.dumps({
                "fills": len(baseline["fills"]), "equity": baseline["equity"],
                "quote_batches": baseline_stats["quote_batches"], "candle_calls": baseline_stats["candle_calls"],
                "elapsed_seconds": [stats["elapsed_seconds"] for _, stats in results],
                "events": run["event_counts"], "missing_sequences": run["missing_sequences"],
                "clock_regressions": run["clock_regressions"],
            }, sort_keys=True))
