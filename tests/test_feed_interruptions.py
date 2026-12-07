"""Offline adapter and watch command interruption coverage."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from night_trader import ROOT, PaperEngine, atomic_write, main, timestamp
from quote_adapter import QuoteBatchPublisher, publish_disconnect, publish_snapshot


class FeedInterruptionTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows file replacement semantics")
    def test_snapshot_replacement_recovers_after_reader_releases_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "feed.json"
            path.write_text("original")
            with path.open() as reader, patch("night_trader.time.sleep", side_effect=lambda _: reader.close()) as wait:
                atomic_write(path, "updated")
            wait.assert_called_once()
            self.assertEqual(path.read_text(), "updated")
            self.assertEqual(list(Path(temp).iterdir()), [path])

    @unittest.skipUnless(sys.platform == "win32", "Windows file replacement semantics")
    def test_persistent_snapshot_lock_leaves_previous_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "feed.json"
            path.write_text("original")
            with path.open(), patch("night_trader.time.sleep") as wait:
                with self.assertRaises(PermissionError):
                    atomic_write(path, "updated")
            self.assertEqual(wait.call_count, 6)
            self.assertEqual(path.read_text(), "original")
            self.assertEqual(list(Path(temp).iterdir()), [path])

    @unittest.skipUnless(sys.platform == "win32", "Windows file replacement semantics")
    def test_locked_feed_preserves_last_snapshot_and_retry_cannot_duplicate_fill(self):
        config = json.loads((ROOT / "config.example.json").read_text())
        demo = json.loads((ROOT / "data" / "demo_quotes.jsonl").read_text().splitlines()[1])
        now = timestamp(demo["observed_at"])
        instruments = {symbol: symbol for symbol in config["rules"]}
        messages = [dict(quote, instrument_id=quote["symbol"]) for quote in demo["quotes"]]

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            path = folder / "latest.json"
            initial = publish_snapshot(messages, instruments, path, observed_at=now)
            engine = PaperEngine(config, folder / "state.sqlite3")
            self.addCleanup(engine.close)
            try:
                self.assertEqual(engine.process(initial, now), "processed")
                with path.open(), patch("night_trader.time.sleep"):
                    with self.assertRaises(PermissionError):
                        publish_snapshot(messages, instruments, path, observed_at=now + timedelta(seconds=1))
                self.assertEqual(json.loads(path.read_bytes()), initial)
                retried = publish_snapshot(messages, instruments, path, observed_at=now + timedelta(seconds=1))
                self.assertNotEqual(retried["id"], initial["id"])
                self.assertEqual(engine.process(retried, now + timedelta(seconds=1)), "blocked")
                self.assertEqual(len(engine.report_data()["fills"]), 1)
            finally:
                engine.close()

    def test_watch_keeps_paper_state_when_report_refresh_fails(self):
        configuration = json.loads((ROOT / "config.example.json").read_text())
        snapshot = json.loads((ROOT / "data" / "demo_quotes.jsonl").read_text().splitlines()[1])
        now = timestamp(snapshot["observed_at"])
        original_report = PaperEngine.report
        attempts = 0

        def report_after_lock(engine, output):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise PermissionError("Report file temporarily locked")
            return original_report(engine, output)

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            config, feed, output = folder / "config.json", folder / "feed.json", folder / "watch"
            config.write_text(json.dumps(configuration))
            feed.write_text(json.dumps(snapshot))
            with patch("night_trader.datetime", wraps=datetime) as clock, patch(
                "night_trader.time.monotonic", side_effect=[0, 0, 0.1, 0.2, 0.3, 2]
            ), patch("night_trader.time.sleep"), patch.object(PaperEngine, "report", report_after_lock), (
                contextlib.redirect_stdout(io.StringIO())
            ), contextlib.redirect_stderr(io.StringIO()) as errors:
                clock.now.return_value = now
                self.assertEqual(main(["watch", "--config", str(config), "--input", str(feed),
                                       "--output", str(output), "--duration-seconds", "1"]), 0)
            self.assertEqual(attempts, 3)
            self.assertIn("report refresh failed", errors.getvalue())
            report = json.loads((output / "report.json").read_text())
            self.assertEqual(len(report["fills"]), 1)

    def test_watcher_distinguishes_fresh_close_from_early_feed_loss(self):
        configuration = json.loads((ROOT / "config.example.json").read_text())
        demo = json.loads((ROOT / "data" / "demo_quotes.jsonl").read_text().splitlines()[1])
        close = timestamp("2026-12-02T15:15:00+05:30")
        for age, status, detail in (
            (15, "complete", "Reached the configured close"),
            (600, "incomplete", "Fresh quotes stopped"),
        ):
            with self.subTest(age=age), tempfile.TemporaryDirectory() as temp:
                accepted = close - timedelta(seconds=age)
                folder = Path(temp)
                config, feed, output = folder / "config.json", folder / "feed.json", folder / "watch"
                config.write_text(json.dumps(configuration))
                demo["observed_at"] = accepted.isoformat()
                for quote in demo["quotes"]:
                    quote["timestamp"] = accepted.isoformat()
                feed.write_text(json.dumps(demo))
                with patch("night_trader.datetime", wraps=datetime) as clock, patch(
                    "night_trader.time.monotonic", side_effect=[0, 0, 0.1, 0.2]
                ), patch("night_trader.time.sleep"), contextlib.redirect_stdout(io.StringIO()):
                    clock.now.side_effect = [accepted, accepted, close]
                    self.assertEqual(main(["watch", "--config", str(config), "--input", str(feed),
                                           "--output", str(output)]), 0)
                report = json.loads((output / "report.json").read_text())
                outcome = report["state"]["session_outcome"]
                self.assertEqual(outcome["status"], status)
                self.assertIn(detail, outcome["detail"])

    def test_incremental_publisher_waits_for_a_fresh_complete_batch(self):
        at = timestamp("2026-12-02T09:15:00+05:30")
        with tempfile.TemporaryDirectory() as temp:
            feed = Path(temp) / "feed.json"
            publisher = QuoteBatchPublisher({"1": "DEMO_A", "2": "DEMO_B"}, feed, max_quote_age_seconds=60)

            def receive(instrument, seen, source=None):
                return publisher.receive(
                    {"instrument_id": instrument, "timestamp": (source or seen).isoformat(),
                     "bid": 99, "ask": 100, "bid_size": 5, "ask_size": 5},
                    received_at=seen,
                )

            self.assertIsNone(receive("1", at))
            self.assertFalse(feed.exists())
            later = at + timedelta(seconds=61)
            self.assertIsNone(receive("2", later))
            self.assertFalse(feed.exists())
            first = receive("1", later)
            self.assertEqual(len(first["quotes"]), 2)
            self.assertIsNone(receive("1", later))

            self.assertIsNone(receive("2", later + timedelta(seconds=1)))
            down = later + timedelta(seconds=2)
            publisher.disconnect(received_at=down)
            after = down + timedelta(seconds=1)
            self.assertIsNone(receive("1", after))
            self.assertIsNone(receive("2", after, source=later))
            self.assertEqual(json.loads(feed.read_text())["feed_status"], "disconnected")
            second = receive("2", after)
            self.assertNotEqual(first["id"], second["id"])
            self.assertEqual({quote["timestamp"] for quote in second["quotes"]}, {after.isoformat()})

    def test_watch_disconnect_and_recovery_across_restarts(self):
        configuration = json.loads((ROOT / "config.example.json").read_text())
        demo = [json.loads(line) for line in (ROOT / "data" / "demo_quotes.jsonl").read_text().splitlines()]
        instruments = {symbol: symbol for symbol in configuration["rules"]}

        def batch(row):
            return [dict(quote, instrument_id=quote["symbol"]) for quote in demo[row]["quotes"]]

        def at(value):
            return timestamp(f"2026-12-02T{value}+05:30")

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            config, feed, output = folder / "config.json", folder / "feed.json", folder / "watch"
            config.write_text(json.dumps(configuration))

            def watch(now):
                with patch("night_trader.datetime", wraps=datetime) as clock, patch(
                    "night_trader.time.monotonic", side_effect=[0, 0, 0.1, 2]
                ), patch("night_trader.time.sleep"), contextlib.redirect_stdout(io.StringIO()):
                    clock.now.return_value = now
                    self.assertEqual(main(["watch", "--config", str(config), "--input", str(feed),
                                           "--output", str(output), "--duration-seconds", "1"]), 0)
                return json.loads((output / "report.json").read_text())

            publish_snapshot(batch(1), instruments, feed, observed_at=at("09:15:00"))
            publish_disconnect(feed, observed_at=at("09:15:01"))
            self.assertEqual(watch(at("09:15:02"))["fills"], [])

            marker = feed.read_bytes()
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                publish_snapshot(batch(2)[:1], instruments, feed, observed_at=at("09:20:00"))
            with self.assertRaisesRegex(ValueError, "Waiting for fresh"):
                publish_snapshot(batch(1), instruments, feed, observed_at=at("09:15:03"))
            self.assertEqual(feed.read_bytes(), marker)

            publish_snapshot(batch(2), instruments, feed, observed_at=at("09:20:00"))
            recovered = watch(at("09:20:00"))
            self.assertTrue(recovered["state"]["positions"])
            self.assertIn("Feed recovered", recovered["state"]["last_health"])

            publish_snapshot(batch(2), instruments, feed, observed_at=at("09:20:01"))
            repeated = watch(at("09:20:01"))
            self.assertEqual(repeated["fills"], recovered["fills"])
            self.assertTrue(any("Repeated or out-of-order" in e["detail"] for e in repeated["events"]))

            exit_time = at("09:20:02")
            exit_quotes = [dict(quote, timestamp=exit_time.isoformat(), bid=1, ask=1) for quote in batch(2)]
            publish_snapshot(exit_quotes, instruments, feed, observed_at=exit_time)
            publish_disconnect(feed, observed_at=at("09:20:03"))
            interrupted = watch(at("09:20:04"))
            self.assertEqual(interrupted["fills"], recovered["fills"])
            self.assertEqual(interrupted["state"]["positions"], recovered["state"]["positions"])
            self.assertEqual(interrupted["state"]["last_at"], recovered["state"]["last_at"])
            self.assertIn("Feed disconnected", interrupted["state"]["last_health"])
            self.assertIn("still open", (output / "report.html").read_text(encoding="utf-8"))
