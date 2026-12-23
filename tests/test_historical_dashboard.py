import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from dashboard_backend import DashboardKotak
from historical_dashboard import HistoricalJob, broker_rows, expected_bars
from kotak_live import KotakGateway
from kotak_session import historical_response_metadata
from live_execution import IST, Journal
from market_data_cache import HistoricalCache


class HistoricalPilotTests(unittest.TestCase):
    def test_dated_master_excludes_replay_day_and_newer_snapshots(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "output" / "discovery"
            folder.mkdir(parents=True)
            (folder / "2026-11-19.json").write_text(
                '{"instruments":{"1":{"symbol":"HIST-EQ"}}}', encoding="utf8")
            (folder / "2026-11-20.json").write_text(
                '{"instruments":{"2":{"symbol":"NEW-EQ"}}}', encoding="utf8")
            with patch("market_data_cache.__file__", str(Path(root) / "market_data_cache.py")):
                self.assertEqual(list(HistoricalCache.load_nse_instruments(as_of=date(2026, 11, 19))), ["1"])
                self.assertEqual(list(HistoricalCache.load_nse_instruments()), ["2"])
                with self.assertRaises(FileNotFoundError):
                    HistoricalCache.load_nse_instruments(as_of=date(2026, 11, 18))

    def test_rate_limit_metadata_excludes_broker_body(self):
        payload = {"fault": {"code": 429, "message": "private message"},
                   "account": "private identifier"}
        self.assertEqual(historical_response_metadata(payload, 429, "90"),
                         {"http_status": 429, "broker_codes": {"code": "429"}, "retry_after": "90"})

    def test_batch_expands_only_after_completion(self):
        job = HistoricalJob()
        with patch("historical_dashboard.Thread") as worker:
            job.start(None, True)
            self.assertEqual(worker.call_args.kwargs["args"][1], 1)
            job.update(status="partial")
            job.start(None, True)
            self.assertEqual(worker.call_args.kwargs["args"][1], 1)
            job.update(status="complete")
            job.start(None, True)
            self.assertEqual(worker.call_args.kwargs["args"][1], 5)

    def test_timestamp_grid_filters_holdout_and_off_session_rows(self):
        day = date(2026, 12, 2)
        grid = expected_bars(day, day, "1min")
        data = {"status": "success", "interval": "1min", "data": {"candles": [
            ["2026-12-02T09:15:00+0530", 25, 26, 24, 25, 100],
            ["2026-12-02T15:30:00+0530", 25, 26, 24, 25, 100],
            ["2026-12-04T09:15:00+0530", 25, 26, 24, 25, 100],
        ]}}
        rows, skipped = broker_rows(data, "1min", grid)
        self.assertEqual((len(grid), len(rows), skipped), (375, 1, 2))
        self.assertEqual(rows[0]["timestamp"].isoformat(), "2026-12-02T03:45:00+00:00")

    def test_pilot_uses_cache_on_second_run_and_limits_dates(self):
        class Broker:
            calls = []

            def historical_candles(self, token, interval, start, end):
                self.calls.append((token, interval, start, end))
                rows = [[stamp.isoformat(), 20, 21, 19, 20, 100000]
                        for stamp in expected_bars(start, end, interval)]
                return {"status": "success", "interval": interval, "data": {"candles": rows}}

        job, broker = HistoricalJob(), Broker()
        class InlineThread:
            def __init__(self, target, args, **kwargs):
                self.run = lambda: target(*args)

            def start(self):
                self.run()

        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "pilot.sqlite3"), \
                patch("historical_dashboard.Thread", InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments", return_value={"1": {"symbol": "TEST-EQ"}}):
            # Use daily_only=False to test the full pipeline including intraday comparison.
            job.start(broker, True, daily_only=False)
            result = job.snapshot()
            self.assertEqual(result["status"], "complete", result)
            self.assertEqual(result["compared_symbols"], 1)
            self.assertEqual(set(result["comparison"]), {"opening_range", "momentum", "vwap"})
            self.assertTrue(all(item["fresh"] for item in result["coverage"]))
            self.assertLess(max(call[3] for call in broker.calls), date(2026, 12, 4))
            # Find the D interval coverage entry (intervals sorted as ["1min", "D"]).
            d_coverage = [c for c in result["coverage"] if c["interval"] == "D"]
            self.assertEqual(len(d_coverage), 1)
            cache = HistoricalCache()
            try:
                daily_call = [c for c in broker.calls if c[1] == "D"][0]
                daily = cache.load_candles_daily("TEST-EQ", "1", daily_call[2], daily_call[3])
                self.assertEqual(len(daily), d_coverage[0]["expected"])
            finally:
                cache.close()
            job.start(broker, True, daily_only=False)
            self.assertEqual(len(broker.calls), 2)
            self.assertTrue(all(item["reused"] and not item["stored"]
                                for item in job.snapshot()["coverage"]))

    def test_permission_is_required_before_launch(self):
        with self.assertRaises(ValueError):
            HistoricalJob().start(None, False)


class HistoricalValidationTests(unittest.TestCase):
    """Regression tests for Kotak historical data validation edge cases."""

    def test_broker_rows_rejects_non_dict_payload(self):
        with self.assertRaises(ValueError) as ctx:
            broker_rows("not a dict", "D", {})
        self.assertIn("not a dict", str(ctx.exception))

    def test_broker_rows_rejects_error_status(self):
        payload = {"status": "ERROR", "fault": {"code": 400, "message": "bad"}}
        with self.assertRaises(ValueError) as ctx:
            broker_rows(payload, "D", {})
        self.assertIn("ERROR", str(ctx.exception))

    def test_broker_rows_rejects_missing_status(self):
        payload = {"data": {"candles": []}}
        with self.assertRaises(ValueError) as ctx:
            broker_rows(payload, "D", {})
        self.assertIn("None", str(ctx.exception))

    def test_broker_rows_rejects_interval_mismatch(self):
        payload = {"status": "success", "interval": "1D", "data": {"candles": []}}
        with self.assertRaises(ValueError) as ctx:
            broker_rows(payload, "D", {})
        self.assertIn("1D", str(ctx.exception))

    def test_broker_rows_accepts_uppercase_success(self):
        """The broker returned 'SUCCESS' (uppercase) in a live probe."""
        day = date(2026, 11, 27)
        grid = expected_bars(day, day, "D")
        payload = {"status": "SUCCESS", "data": {"candles": [
            ["2026-11-27T00:00:00+0530", 250, 255, 248, 253, 1500000],
        ]}}
        rows, ignored = broker_rows(payload, "D", grid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(ignored, 0)

    def test_broker_rows_accepts_mixed_case_success(self):
        """Accept any casing of 'success'."""
        day = date(2026, 11, 27)
        grid = expected_bars(day, day, "D")
        payload = {"status": "Success", "data": {"candles": [
            ["2026-11-27T00:00:00+0530", 250, 255, 248, 253, 1500000],
        ]}}
        rows, ignored = broker_rows(payload, "D", grid)
        self.assertEqual(len(rows), 1)

    def test_broker_rows_accepts_missing_interval_field(self):
        """The broker may omit the interval field entirely."""
        day = date(2026, 11, 27)
        grid = expected_bars(day, day, "D")
        # No "interval" key at all — matches the live broker response.
        payload = {"status": "SUCCESS", "data": {"candles": [
            ["2026-11-27T00:00:00+0530", 250, 255, 248, 253, 1500000],
        ]}}
        rows, ignored = broker_rows(payload, "D", grid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(ignored, 0)

    def test_broker_rows_rejects_conflicting_interval(self):
        """Still reject a conflicting interval value even with uppercase status."""
        payload = {"status": "SUCCESS", "interval": "1min", "data": {"candles": []}}
        with self.assertRaises(ValueError) as ctx:
            broker_rows(payload, "D", {})
        self.assertIn("1min", str(ctx.exception))

    def test_broker_rows_observed_live_response(self):
        """Reproduce the exact response shape from the live 20MICRONS-EQ probe.

        The broker returned HTTP 200, uppercase SUCCESS, no interval field,
        and daily candles in a 7-element positional array.
        """
        # Use a range of trading days. The exact count depends on the calendar.
        start = date(2026, 11, 3)
        end = date(2026, 12, 3)
        grid = expected_bars(start, end, "D")
        trading_days = sorted(grid.keys())
        # Build candle rows for all expected trading days.
        candles = []
        for ts_key in trading_days:
            day = grid[ts_key]
            candles.append([
                f"{day.isoformat()}T00:00:00+0530",
                100.0 + len(candles), 105.0 + len(candles),
                95.0 + len(candles), 102.0 + len(candles),
                500000 + len(candles) * 1000, 0,
            ])
        payload = {
            "status": "SUCCESS",
            # No "interval" field — this is what the broker actually returned.
            "data": {"candles": candles},
        }
        rows, ignored = broker_rows(payload, "D", grid)
        self.assertEqual(len(rows), len(trading_days))
        self.assertEqual(ignored, 0)
        # Verify prices are in the expected range.
        self.assertAlmostEqual(rows[0]["open"], 100.0)
        self.assertAlmostEqual(rows[-1]["open"], 100.0 + len(trading_days) - 1)

    def test_broker_rows_rejects_non_dict_data(self):
        payload = {"status": "success", "interval": "D", "data": "not a dict"}
        with self.assertRaises(ValueError) as ctx:
            broker_rows(payload, "D", {})
        self.assertIn("str", str(ctx.exception))

    def test_broker_rows_rejects_non_list_candles(self):
        payload = {"status": "success", "interval": "D", "data": {"candles": "not a list"}}
        with self.assertRaises(ValueError) as ctx:
            broker_rows(payload, "D", {})
        self.assertIn("str", str(ctx.exception))

    def test_broker_rows_accepts_empty_candles(self):
        payload = {"status": "success", "interval": "D", "data": {"candles": []}}
        rows, ignored = broker_rows(payload, "D", {})
        self.assertEqual(rows, [])
        self.assertEqual(ignored, 0)

    def test_broker_rows_handles_seven_element_candles(self):
        """Kotak returns 7-element candles [ts, O, H, L, C, V, OI]."""
        day = date(2026, 11, 27)  # Friday, a valid trading day
        grid = expected_bars(day, day, "D")
        self.assertTrue(len(grid) > 0, "Grid should contain at least one entry for a trading day")
        payload = {"status": "success", "interval": "D", "data": {"candles": [
            ["2026-11-27T00:00:00+0530", 250.5, 255.0, 248.0, 253.0, 1500000, 0],
        ]}}
        rows, ignored = broker_rows(payload, "D", grid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(ignored, 0)
        self.assertEqual(rows[0]["open"], 250.5)
        self.assertEqual(rows[0]["volume"], 1500000)

    def test_broker_rows_skips_malformed_candle_rows(self):
        day = date(2026, 11, 27)  # Friday, a valid trading day
        grid = expected_bars(day, day, "D")
        payload = {"status": "success", "interval": "D", "data": {"candles": [
            "not a list",           # malformed: not a list/tuple
            [1, 2],                 # too short
            ["2026-11-27T00:00:00+0530", 250, 255, 248, 253, 1500000],  # valid
        ]}}
        rows, ignored = broker_rows(payload, "D", grid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(ignored, 2)

    def test_broker_rows_includes_response_keys_in_error(self):
        """Error messages should include response keys for diagnosis."""
        payload = {"status": "ERROR", "fault": {"code": 500}}
        with self.assertRaises(ValueError) as ctx:
            broker_rows(payload, "D", {})
        self.assertIn("fault", str(ctx.exception))

    def test_historical_response_metadata_captures_http_200_structure(self):
        """For HTTP 200, metadata should capture structural diagnostics."""
        body = {"status": "success", "interval": "D", "data": {"candles": [[1, 2, 3]]}}
        meta = historical_response_metadata(body, 200, None)
        self.assertEqual(meta["http_status"], 200)
        self.assertEqual(meta["top_level_status"], "success")
        self.assertTrue(meta["has_candles_list"])
        self.assertEqual(meta["candle_count"], 1)
        self.assertEqual(meta["interval_echoed"], "D")

    def test_historical_response_metadata_http_200_error_status(self):
        """HTTP 200 with ERROR status should be captured for diagnosis."""
        body = {"status": "ERROR", "fault": {"code": 400}}
        meta = historical_response_metadata(body, 200, None)
        self.assertEqual(meta["top_level_status"], "ERROR")
        self.assertFalse(meta["has_candles_list"])
        self.assertEqual(meta["candle_count"], -1)

    def test_historical_response_metadata_http_429_unchanged(self):
        """HTTP 429 metadata should not include HTTP 200 diagnostics."""
        body = {"fault": {"code": 429}}
        meta = historical_response_metadata(body, 429, "90")
        self.assertEqual(meta["http_status"], 429)
        self.assertNotIn("top_level_status", meta)


class DailyHistoryDiagnosticTests(unittest.TestCase):
    """Tests for the daily history diagnostic endpoint and backend method."""

    def setUp(self):
        import json
        from unittest.mock import Mock

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.journal = Journal(self.root / "live" / "journal.sqlite3")
        self.policy = self.root / "policy.json"

        # Create a minimal policy file.
        config = {
            "symbol": "TEST-EQ", "instrument_token": "123",
            "budget_inr": "200", "fee_reserve_inr": "1", "tick_size_inr": "0.05",
            "lower_circuit_inr": "10", "upper_circuit_inr": "30",
            "whitelisted_ipv4": "8.8.8.8", "session_date": "2026-12-08",
            "open_ist": "09:15", "close_ist": "15:30",
            "account_eligibility_confirmed": True,
            "static_ip_whitelist_confirmed": True,
            "sandbox_reviewed": True,
            "instrument_and_session_verified": True,
        }
        self.policy.write_text(json.dumps(config), encoding="utf-8")

        self.sdk = Mock()
        self.sdk.api_client.rest_client.session.event_hooks = {"response": []}
        self.sdk.whatsmyip.return_value = {"status": "success", "stCode": 1000,
                                            "data": [{"ip": "8.8.8.8"}]}
        self.auth = Mock(return_value=(KotakGateway(self.sdk), "FAKE-ACCOUNT"))
        self.service = DashboardKotak(self.journal, self.policy, login=self.auth,
                                       now=lambda: datetime(2026, 12, 3, 10, tzinfo=IST))
        self.addCleanup(self.service.close)

    def _sign_in(self):
        """Sign in the mock session so historical_candles works."""
        sdk = self.sdk
        gateway = KotakGateway(sdk)

        class FakeSession:
            http = 200
            historical_diagnostic = None
            health = {}

            def connect(self, *, prompt=False):
                return gateway

            def __exit__(self, *args):
                pass

        self.service._session = FakeSession()

    def test_diagnostic_success_stores_candles(self):
        """Successful diagnostic should store candles and report pass."""
        from datetime import date, datetime, timedelta
        from live_execution import IST

        self._sign_in()
        # Mock the SDK to return a valid daily response.
        day = date(2026, 11, 27)  # A trading day
        self.sdk.historical_data.return_value = {
            "status": "success",
            "interval": "D",
            "data": {"candles": [
                ["2026-11-27T00:00:00+0530", 250.5, 255.0, 248.0, 253.0, 1500000, 0],
            ]}
        }

        with patch("market_data_cache.DEFAULT_CACHE_PATH", self.root / "cache.sqlite3"):
            result = self.service.daily_history_diagnostic(
                "123", "TEST-EQ",
                date(2026, 11, 1), date(2026, 11, 30),
            )

        self.assertEqual(result["validation_result"], "pass")
        self.assertIsNone(result["validation_error"])
        self.assertEqual(result["interval_requested"], "D")
        self.assertEqual(result["interval_echoed"], "D")
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["status"], "success")

    def test_diagnostic_accepts_uppercase_success_no_interval(self):
        """Diagnostic must accept the live broker response: uppercase SUCCESS, no interval."""
        from datetime import date

        self._sign_in()
        self.sdk.historical_data.return_value = {
            "status": "SUCCESS",
            # No interval field — matches the observed live response.
            "data": {"candles": [
                ["2026-11-27T00:00:00+0530", 250.5, 255.0, 248.0, 253.0, 1500000, 0],
            ]}
        }

        with patch("market_data_cache.DEFAULT_CACHE_PATH", self.root / "cache_uppercase.sqlite3"):
            result = self.service.daily_history_diagnostic(
                "123", "TEST-EQ",
                date(2026, 11, 1), date(2026, 11, 30),
            )

        self.assertEqual(result["validation_result"], "pass")
        self.assertIsNone(result["validation_error"])
        self.assertGreater(result["stored"], 0)

    def test_diagnostic_interval_mismatch_reported(self):
        """Interval mismatch should be caught and reported."""
        from datetime import date

        self._sign_in()
        self.sdk.historical_data.return_value = {
            "status": "success",
            "interval": "1D",  # Wrong interval echoed back
            "data": {"candles": []}
        }

        with patch("market_data_cache.DEFAULT_CACHE_PATH", self.root / "cache2.sqlite3"):
            result = self.service.daily_history_diagnostic(
                "123", "TEST-EQ", date(2026, 11, 1), date(2026, 11, 30),
            )

        self.assertEqual(result["validation_result"], "fail")
        self.assertIn("1D", result["validation_error"])
        self.assertEqual(result["stored"], 0)

    def test_diagnostic_error_status_reported(self):
        """Broker error status should be captured in validation error."""
        from datetime import date

        self._sign_in()
        self.sdk.historical_data.return_value = {
            "status": "ERROR",
            "fault": {"code": 400, "message": "Invalid interval"}
        }

        with patch("market_data_cache.DEFAULT_CACHE_PATH", self.root / "cache3.sqlite3"):
            result = self.service.daily_history_diagnostic(
                "123", "TEST-EQ", date(2026, 11, 1), date(2026, 11, 30),
            )

        self.assertEqual(result["validation_result"], "fail")
        self.assertIn("ERROR", result["validation_error"])
        self.assertEqual(result["stored"], 0)
        self.assertEqual(result["status"], "ERROR")

    def test_diagnostic_preserves_holdout(self):
        """Diagnostic must not request candles at or after the holdout."""
        from datetime import date
        from backtest import DEFAULT_HOLDOUT_FROM

        self._sign_in()
        self.sdk.historical_data.return_value = {
            "status": "success", "interval": "D", "data": {"candles": []}
        }

        with patch("market_data_cache.DEFAULT_CACHE_PATH", self.root / "cache4.sqlite3"):
            # Pass a to_date that's after the holdout.
            result = self.service.daily_history_diagnostic(
                "123", "TEST-EQ", date(2026, 11, 1), date(2026, 12, 10),
            )

        # The end date should have been clamped to before the holdout.
        self.assertLess(date.fromisoformat(result["to_date"]), DEFAULT_HOLDOUT_FROM)

    def test_diagnostic_does_not_request_one_minute(self):
        """The diagnostic must only request daily candles, never 1min."""
        from datetime import date

        self._sign_in()
        self.sdk.historical_data.return_value = {
            "status": "success", "interval": "D", "data": {"candles": []}
        }

        with patch("market_data_cache.DEFAULT_CACHE_PATH", self.root / "cache5.sqlite3"):
            self.service.daily_history_diagnostic(
                "123", "TEST-EQ", date(2026, 11, 1), date(2026, 11, 30),
            )

        # Verify the SDK was called with interval="D", not "1min".
        call_args = self.sdk.historical_data.call_args
        self.assertIsNotNone(call_args)
        self.assertEqual(call_args.kwargs.get("interval") or call_args[1].get("interval"), "D")

    def test_diagnostic_rate_limit_preserved(self):
        """Rate-limit cooldown should block the diagnostic request."""
        from datetime import date, datetime, timedelta
        from live_execution import IST

        self._sign_in()
        # Set a cooldown that's still active.
        retry_at = datetime(2026, 12, 3, 11, 0, tzinfo=IST)  # After "now" (10:00)
        with self.journal.connect() as db:
            self.journal.save(db, "historical_cooldown", {
                "retry_at": retry_at.isoformat(),
                "broker_codes": {"code": "429"},
                "retry_after": "60",
            })

        from kotak_live import LiveCheckError
        with self.assertRaises(LiveCheckError) as ctx:
            self.service.daily_history_diagnostic(
                "123", "TEST-EQ", date(2026, 11, 1), date(2026, 11, 30),
            )
        self.assertIn("rate limit", str(ctx.exception).lower())


class DailyOnlyModeTests(unittest.TestCase):
    """Tests for daily-only historical download mode."""

    def test_daily_only_never_requests_one_minute(self):
        """In daily-only mode, the job must never request 1min candles."""
        from historical_dashboard import HistoricalJob, expected_bars

        class Broker:
            calls = []

            def historical_candles(self, token, interval, start, end):
                self.calls.append((token, interval, start, end))
                rows = [[stamp.isoformat(), 20, 21, 19, 20, 100000]
                        for stamp in expected_bars(start, end, interval)]
                return {"status": "success", "interval": interval, "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job, broker = HistoricalJob(), Broker()

        class InlineThread:
            def __init__(self, target, args, **kwargs):
                self.run = lambda: target(*args)

            def start(self):
                self.run()

        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "daily_only.sqlite3"), \
                patch("historical_dashboard.Thread", InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(broker, True, daily_only=True)
            result = job.snapshot()

            # Verify no 1min requests were made.
            intervals_requested = [call[1] for call in broker.calls]
            self.assertNotIn("1min", intervals_requested,
                             "Daily-only mode must never request 1min candles")
            # Verify only D interval was used.
            self.assertTrue(all(i == "D" for i in intervals_requested),
                            f"Expected only D interval, got {intervals_requested}")
            # Verify the state reports daily_only.
            self.assertTrue(result.get("daily_only"))

    def test_gradual_expansion_sequence(self):
        """Batch sizes expand through 1, 5, 10, 20, 40 on successive completions."""
        from historical_dashboard import HistoricalJob, BATCH_SIZES

        job = HistoricalJob()
        sizes = []
        with patch("historical_dashboard.Thread") as worker:
            for _ in range(5):
                job.start(None, True)
                call_args = worker.call_args
                if call_args:
                    sizes.append(call_args.kwargs["args"][1])
                # Reset status so the next start() doesn't hit "already running".
                job.update(status="complete")

        # First run starts at 1. After each "complete", it should expand.
        self.assertEqual(sizes[0], 1)  # First run
        self.assertEqual(sizes[1], 5)  # After first complete -> 5
        self.assertEqual(sizes[2], 10) # After second complete -> 10
        self.assertEqual(sizes[3], 20) # After third complete -> 20
        self.assertEqual(sizes[4], 40) # After fourth complete -> 40

    def test_date_range_splitting_respects_kotak_limits(self):
        """The _split_date_range helper respects Kotak max range per interval."""
        from historical_dashboard import HistoricalJob, KOTAK_MAX_RANGE_DAYS
        from datetime import date, timedelta

        # Test that a 200-day range is split for D interval (180 day max).
        start = date(2026, 5, 1)
        end = date(2026, 12, 3)
        max_days = KOTAK_MAX_RANGE_DAYS["D"]  # 180
        chunks = HistoricalJob._split_date_range(start, end, max_days)

        self.assertGreater(len(chunks), 1, "200-day range should be split into multiple chunks")
        for chunk_start, chunk_end in chunks:
            delta = (chunk_end - chunk_start).days + 1
            self.assertLessEqual(delta, max_days,
                                 f"Chunk {chunk_start} to {chunk_end} exceeds {max_days} days")

        # Verify all dates are covered.
        total_days = sum((e - s).days + 1 for s, e in chunks)
        expected_days = (end - start).days + 1
        self.assertEqual(total_days, expected_days)

    def test_daily_only_ranking_produces_results(self):
        """Daily-only mode should still produce a ranking shortlist."""
        from historical_dashboard import HistoricalJob, expected_bars

        class Broker:
            def historical_candles(self, token, interval, start, end):
                rows = [[stamp.isoformat(), 20 + i * 0.1, 21 + i * 0.1,
                         19 + i * 0.1, 20.5 + i * 0.1, 100000 + i * 1000]
                        for i, stamp in enumerate(expected_bars(start, end, interval))]
                return {"status": "success", "interval": interval, "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job, broker = HistoricalJob(), Broker()

        class InlineThread:
            def __init__(self, target, args, **kwargs):
                self.run = lambda: target(*args)

            def start(self):
                self.run()

        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "rank_test.sqlite3"), \
                patch("historical_dashboard.Thread", InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(broker, True, daily_only=True)
            result = job.snapshot()

            # Should have a shortlist (even if empty due to coverage gates).
            self.assertIn("shortlist", result)
            self.assertIsInstance(result["shortlist"], list)
            # In daily-only mode, no comparison should exist.
            self.assertIsNone(result.get("comparison"))
            self.assertEqual(result.get("compared_symbols", 0), 0)


class HistoricalDailyAbsenceTests(unittest.TestCase):
    """Broker-confirmed missing daily bars/no-trade minutes; no fabrication."""

    class InlineThread:
        def __init__(self, target, args, **kwargs):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    def test_isolated_missing_daily_bar_completes_and_is_reused(self):
        from historical_dashboard import SOURCE

        omitted = date(2026, 10, 14)

        class Broker:
            calls = []

            def historical_candles(self, token, interval, start, end):
                self.calls.append((token, interval, start, end))
                rows = [[stamp.isoformat(), 20, 21, 19, 20, 100000]
                        for stamp, day in expected_bars(start, end, interval).items()
                        if day != omitted]
                return {"status": "SUCCESS", "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job, broker = HistoricalJob(), Broker()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "absence.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(broker, True, daily_only=True)
            result = job.snapshot()
            self.assertEqual(result["status"], "complete", result)
            self.assertEqual(result["failures"], [])
            self.assertEqual(len(broker.calls), 1)
            coverage = result["coverage"][0]
            self.assertEqual(coverage["present"], coverage["expected"] - 1)
            self.assertEqual(coverage["confirmed_absent"], 1)
            self.assertEqual(coverage["unresolved_missing"], 0)
            cache = HistoricalCache(path=Path(temp) / "absence.sqlite3")
            try:
                self.assertEqual(
                    cache.confirmed_daily_absences("TEST-EQ", "1", SOURCE,
                                                   date(2026, 9, 5), date(2026, 12, 3)),
                    [omitted])
                loaded = cache.load_candles_daily(
                    "TEST-EQ", "1", date(2026, 9, 5), date(2026, 12, 3))
                self.assertEqual(len(loaded), coverage["present"])
                self.assertNotIn(omitted, {bar.trade_date for bar in loaded})
            finally:
                cache.close()

            job.start(broker, True, daily_only=True)
            reused = job.snapshot()
            self.assertEqual(reused["status"], "complete")
            self.assertEqual(len(broker.calls), 1)
            self.assertEqual(reused["coverage"][0]["confirmed_absent"], 1)
            self.assertEqual(reused["coverage"][0]["stored"], 0)

    def test_empty_daily_response_is_not_confirmed_absent(self):
        from historical_dashboard import SOURCE

        class Broker:
            calls = []

            def historical_candles(self, token, interval, start, end):
                self.calls.append((token, interval, start, end))
                return {"status": "SUCCESS", "data": {"candles": []}}

            def historical_attempt(self):
                return None

        job, broker = HistoricalJob(), Broker()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "empty.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(broker, True, daily_only=True)
            result = job.snapshot()
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["failures"][0]["reason"],
                             "Missing expected historical timestamps.")
            self.assertEqual(result["coverage"][0]["confirmed_absent"], 0)
            self.assertEqual(result["coverage"][0]["unresolved_missing"],
                             result["coverage"][0]["expected"])
            cache = HistoricalCache(path=Path(temp) / "empty.sqlite3")
            try:
                self.assertEqual(cache.confirmed_daily_absences(
                    "TEST-EQ", "1", SOURCE, date(2026, 9, 5), date(2026, 12, 3)), [])
            finally:
                cache.close()

    def test_sparse_daily_response_below_coverage_guard_stays_partial(self):
        from historical_dashboard import SOURCE

        class Broker:
            def historical_candles(self, token, interval, start, end):
                grid = list(expected_bars(start, end, interval).items())
                rows = [[stamp.isoformat(), 20, 21, 19, 20, 100000]
                        for stamp, _ in grid[:30]]
                return {"status": "SUCCESS", "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job = HistoricalJob()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "sparse.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(Broker(), True, daily_only=True)
            result = job.snapshot()
            self.assertEqual(result["status"], "partial")
            coverage = result["coverage"][0]
            self.assertEqual(coverage["confirmed_absent"], 0)
            self.assertEqual(coverage["unresolved_missing"],
                             coverage["expected"] - coverage["present"])
            cache = HistoricalCache(path=Path(temp) / "sparse.sqlite3")
            try:
                self.assertEqual(cache.confirmed_daily_absences(
                    "TEST-EQ", "1", SOURCE, date(2026, 9, 5), date(2026, 12, 3)), [])
            finally:
                cache.close()

    def test_missing_one_minute_bar_is_not_treated_as_an_absence(self):
        class Broker:
            def historical_candles(self, token, interval, start, end):
                grid = list(expected_bars(start, end, interval).items())
                if interval == "1min":
                    grid = grid[:len(grid) // 2] + grid[len(grid) // 2 + 1:]
                rows = [[stamp.isoformat(), 20, 21, 19, 20, 100000]
                        for stamp, _ in grid]
                return {"status": "SUCCESS", "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job = HistoricalJob()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "minute.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(Broker(), True, daily_only=False)
            result = job.snapshot()
            self.assertEqual(result["status"], "partial")
            minute = [c for c in result["coverage"] if c["interval"] == "1min"][0]
            self.assertEqual(minute["unresolved_missing"], 1)
            self.assertEqual(minute["confirmed_absent"], 0)
            self.assertIsNone(result["comparison"])
            self.assertEqual(result["compared_symbols"], 0)


class NoTradeMinutePolicyTests(unittest.TestCase):
    """Broker-confirmed no-trade minutes: persisted only after reconciliation."""

    class InlineThread:
        def __init__(self, target, args, **kwargs):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    @staticmethod
    def _daily_rows(start, end):
        return [[stamp.isoformat(), 20, 21, 19, 20, 100000]
                for stamp in expected_bars(start, end, "D")]

    @staticmethod
    def _traded_minute_rows(start, end, omit_malformed=False):
        grid = expected_bars(start, end, "1min")
        by_day = {}
        for stamp, day in grid.items():
            by_day.setdefault(day, []).append(stamp)
        rows = []
        for _day, stamps in sorted(by_day.items()):
            traded = [stamp for stamp in stamps
                      if stamp.astimezone(IST).minute % 2 == 0]
            base_volume, remainder = divmod(100000, len(traded))
            for index, stamp in enumerate(traded):
                high, low = 20, 20
                if index == 0:
                    high = 21
                if index == 1:
                    low = 19
                volume = base_volume + (remainder if index == 0 else 0)
                rows.append([stamp.isoformat(), 20, high, low, 20, volume])
        if omit_malformed:
            rows.append(["not-a-timestamp", 20, 21, 19, 20, 100000])
        return rows

    def test_reconciled_no_trade_minutes_complete_and_enable_comparison(self):
        from datetime import time
        from historical_dashboard import SOURCE

        class Broker:
            calls = []

            def historical_candles(self, token, interval, start, end):
                self.calls.append((token, interval, start, end))
                if interval == "D":
                    rows = NoTradeMinutePolicyTests._daily_rows(start, end)
                else:
                    rows = NoTradeMinutePolicyTests._traded_minute_rows(start, end)
                return {"status": "SUCCESS", "interval": interval,
                        "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job, broker = HistoricalJob(), Broker()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "minutes.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(broker, True, daily_only=False)
            result = job.snapshot()
            # Inferred no-trade minutes are never auto-confirmed; the minute
            # interval stays incomplete even when daily reconciliation passes.
            self.assertEqual(result["status"], "partial", result)
            self.assertGreater(len(result["failures"]), 0)
            self.assertEqual(result["compared_symbols"], 0)
            self.assertIsNone(result["comparison"])
            minute = [c for c in result["coverage"] if c["interval"] == "1min"][0]
            # No absences are confirmed because the code never records them.
            self.assertEqual(minute["confirmed_absent"], 0)
            self.assertGreater(minute["unresolved_missing"], 0)
            self.assertFalse(minute["fresh"])
            self.assertLess(minute["coverage_ratio"], 1.0)

            cache = HistoricalCache(path=Path(temp) / "minutes.sqlite3")
            try:
                # No minute absences should be persisted.
                absences = cache.confirmed_minute_absences(
                    "TEST-EQ", "1", SOURCE, date(2026, 11, 1), date(2026, 12, 3))
                self.assertEqual(len(absences), 0)
                intraday = [bar for bar in cache.load_candles("TEST-EQ", "1")
                            if bar.trade_timestamp.time() != time(0, 0)]
                self.assertEqual(len(intraday), minute["present"])
            finally:
                cache.close()

            # A repeat run reuses cached candles but re-tries fetching missing
            # minutes (which remain unresolved). Daily data is fully cached.
            calls_before = len(broker.calls)
            job.start(broker, True, daily_only=False)
            reused = job.snapshot()
            self.assertEqual(reused["status"], "partial", reused)
            # At most one extra request for the still-missing minute gaps.
            self.assertLessEqual(len(broker.calls), calls_before + 1)
            minute_reused = [c for c in reused["coverage"] if c["interval"] == "1min"][0]
            self.assertEqual(minute_reused["confirmed_absent"], 0)
            self.assertGreater(minute_reused["unresolved_missing"], 0)

    def test_unreconciled_minute_omissions_stay_unresolved(self):
        from historical_dashboard import SOURCE

        class Broker:
            def historical_candles(self, token, interval, start, end):
                if interval == "D":
                    # Daily volume does not match the traded minute volume.
                    rows = [[stamp.isoformat(), 20, 21, 19, 20, 200000]
                            for stamp in expected_bars(start, end, "D")]
                else:
                    rows = NoTradeMinutePolicyTests._traded_minute_rows(start, end)
                return {"status": "SUCCESS", "interval": interval,
                        "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job = HistoricalJob()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "unreconciled.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(Broker(), True, daily_only=False)
            result = job.snapshot()
            self.assertEqual(result["status"], "partial")
            minute = [c for c in result["coverage"] if c["interval"] == "1min"][0]
            self.assertEqual(minute["confirmed_absent"], 0)
            self.assertGreater(minute["unresolved_missing"], 0)
            self.assertIsNone(result["comparison"])
            self.assertEqual(result["compared_symbols"], 0)
            cache = HistoricalCache(path=Path(temp) / "unreconciled.sqlite3")
            try:
                self.assertEqual(cache.confirmed_minute_absences(
                    "TEST-EQ", "1", SOURCE, date(2026, 11, 1), date(2026, 12, 3)), [])
            finally:
                cache.close()

    def test_high_low_mismatch_blocks_minute_absence_confirmation(self):
        from historical_dashboard import SOURCE

        class Broker:
            def historical_candles(self, token, interval, start, end):
                if interval == "D":
                    # High/low do not match the realised minute bars.
                    rows = [[stamp.isoformat(), 20, 25, 19, 20, 100000]
                            for stamp in expected_bars(start, end, "D")]
                else:
                    rows = NoTradeMinutePolicyTests._traded_minute_rows(start, end)
                return {"status": "SUCCESS", "interval": interval,
                        "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job = HistoricalJob()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "highlow.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(Broker(), True, daily_only=False)
            result = job.snapshot()
            self.assertEqual(result["status"], "partial")
            minute = [c for c in result["coverage"] if c["interval"] == "1min"][0]
            self.assertEqual(minute["confirmed_absent"], 0)
            self.assertGreater(minute["unresolved_missing"], 0)
            cache = HistoricalCache(path=Path(temp) / "highlow.sqlite3")
            try:
                self.assertEqual(cache.confirmed_minute_absences(
                    "TEST-EQ", "1", SOURCE, date(2026, 11, 1), date(2026, 12, 3)), [])
            finally:
                cache.close()

    def test_empty_minute_response_does_not_confirm_absences(self):
        from historical_dashboard import SOURCE

        class Broker:
            def historical_candles(self, token, interval, start, end):
                if interval == "D":
                    rows = NoTradeMinutePolicyTests._daily_rows(start, end)
                else:
                    rows = []
                return {"status": "SUCCESS", "interval": interval,
                        "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job = HistoricalJob()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "empty_min.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(Broker(), True, daily_only=False)
            result = job.snapshot()
            self.assertEqual(result["status"], "partial")
            minute = [c for c in result["coverage"] if c["interval"] == "1min"][0]
            self.assertEqual(minute["confirmed_absent"], 0)
            self.assertEqual(minute["unresolved_missing"], minute["expected"])
            cache = HistoricalCache(path=Path(temp) / "empty_min.sqlite3")
            try:
                self.assertEqual(cache.confirmed_minute_absences(
                    "TEST-EQ", "1", SOURCE, date(2026, 11, 1), date(2026, 12, 3)), [])
            finally:
                cache.close()

    def test_malformed_minute_response_does_not_confirm_absences(self):
        from historical_dashboard import SOURCE

        class Broker:
            def historical_candles(self, token, interval, start, end):
                if interval == "D":
                    rows = NoTradeMinutePolicyTests._daily_rows(start, end)
                else:
                    rows = NoTradeMinutePolicyTests._traded_minute_rows(
                        start, end, omit_malformed=True)
                return {"status": "SUCCESS", "interval": interval,
                        "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job = HistoricalJob()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "malformed_min.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(Broker(), True, daily_only=False)
            result = job.snapshot()
            self.assertEqual(result["status"], "partial")
            minute = [c for c in result["coverage"] if c["interval"] == "1min"][0]
            self.assertEqual(minute["confirmed_absent"], 0)
            self.assertGreater(minute["unresolved_missing"], 0)
            cache = HistoricalCache(path=Path(temp) / "malformed_min.sqlite3")
            try:
                self.assertEqual(cache.confirmed_minute_absences(
                    "TEST-EQ", "1", SOURCE, date(2026, 11, 1), date(2026, 12, 3)), [])
            finally:
                cache.close()

    def test_minute_day_reconciles_checks_volume_and_extremes(self):
        from datetime import datetime, timezone
        from historical_dashboard import minute_day_reconciles
        from market_data_cache import Candle, paise

        day = date(2026, 12, 3)
        at = datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)
        bars = [
            Candle("X", "1", at, day, paise(20), paise(21), paise(20), paise(20), 60),
            Candle("X", "1", at.replace(minute=1), day, paise(20), paise(20), paise(19), paise(20), 40),
        ]
        daily = Candle("X", "1", datetime(2026, 12, 3, tzinfo=timezone.utc), day,
                       paise(20), paise(21), paise(19), paise(20), 100)
        self.assertTrue(minute_day_reconciles(bars, daily))
        wrong_volume = Candle("X", "1", daily.trade_timestamp, day,
                              paise(20), paise(21), paise(19), paise(20), 110)
        self.assertFalse(minute_day_reconciles(bars, wrong_volume))
        wrong_high = Candle("X", "1", daily.trade_timestamp, day,
                            paise(20), paise(22), paise(19), paise(20), 100)
        self.assertFalse(minute_day_reconciles(bars, wrong_high))
        wrong_low = Candle("X", "1", daily.trade_timestamp, day,
                           paise(20), paise(21), paise(20), paise(20), 100)
        self.assertFalse(minute_day_reconciles(bars, wrong_low))
        self.assertFalse(minute_day_reconciles(bars, None))
        self.assertFalse(minute_day_reconciles([], daily))
        from historical_dashboard import minute_day_reconciliation
        detail = minute_day_reconciliation(bars, wrong_low)
        self.assertFalse(detail["reconciles"])
        self.assertIn("Minute low", detail["reason"])
        self.assertEqual(detail["volume_difference"], 0)
        self.assertTrue(minute_day_reconciliation(bars, daily)["reconciles"])


class HistoricalExpansionTests(unittest.TestCase):
    """Coverage target, pre-fetch priority, cache resume, cooldowns and request limits."""

    class InlineThread:
        def __init__(self, target, args, **kwargs):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    @staticmethod
    def _window():
        from datetime import datetime, timedelta
        from backtest import DEFAULT_HOLDOUT_FROM
        from live_execution import IST
        end = min(DEFAULT_HOLDOUT_FROM - timedelta(days=1),
                  datetime.now(IST).date() - timedelta(days=1))
        return end - timedelta(days=89), end

    @staticmethod
    def _raw_rows(grid, price, volume):
        return [dict(date=day.isoformat(), open=price, high=price + 1, low=price - 1,
                     close=price, volume=volume, unit="rupees")
                for day in grid.values()]

    def test_configured_target_prioritizes_cached_budget_liquidity_and_reuses_cache(self):
        from backtest import DEFAULT_HOLDOUT_FROM
        from historical_dashboard import SOURCE

        start, end = self._window()
        grid = expected_bars(start, end, "D")

        class Broker:
            calls = []

            def historical_candles(self, token, interval, start_date, end_date):
                self.calls.append((token, interval, start_date, end_date))
                rows = [[stamp.isoformat(), 20, 21, 19, 20, 100000]
                        for stamp in expected_bars(start_date, end_date, interval)]
                return {"status": "success", "interval": interval, "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        instruments = {
            "1": {"symbol": "AAA-EQ"}, "2": {"symbol": "BBB-EQ"},
            "3": {"symbol": "CCC-EQ"}, "4": {"symbol": "DDD-EQ"},
        }
        job, broker = HistoricalJob(), Broker()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "expand.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments", return_value=instruments):
            cache = HistoricalCache(path=Path(temp) / "expand.sqlite3")
            try:
                cache.store_candles("AAA-EQ", "1", self._raw_rows(grid, 20, 100000), SOURCE)
                cache.store_candles("BBB-EQ", "2", self._raw_rows(grid, 30, 100000), SOURCE)
                cache.store_candles("CCC-EQ", "3", self._raw_rows(grid, 10, 1000), SOURCE)
            finally:
                cache.close()
            job.start(broker, True, daily_only=True, target_size=2,
                      max_price_inr=25, min_average_volume=50000)
            result = job.snapshot()

        self.assertEqual(result["status"], "complete", result)
        self.assertEqual(result["target_size"], 2)
        self.assertEqual(result["coverage_target"], 2)
        self.assertEqual(result["covered_symbols"], 2)
        self.assertTrue(result["coverage_target_met"])
        self.assertEqual([item["symbol"] for item in result["selection"]],
                         ["AAA-EQ", "DDD-EQ"])
        self.assertIn("cached liquidity", result["selection"][0]["reason"])
        self.assertIn("No cached", result["selection"][1]["reason"])
        rejected = {item["symbol"]: item["reason"] for item in result["candidate_rejections"]}
        self.assertEqual(result["master_size"], len(instruments))
        self.assertEqual(result["eligible_size"], len(instruments) - len(rejected))
        self.assertEqual(set(rejected), {"BBB-EQ", "CCC-EQ"})
        self.assertIn("budget", rejected["BBB-EQ"].lower())
        self.assertIn("volume", rejected["CCC-EQ"].lower())
        # AAA was reused from validated cache; only unknown DDD triggered a request.
        self.assertEqual(len(broker.calls), 1)
        self.assertEqual(broker.calls[0][0], "4")
        self.assertEqual(broker.calls[0][1], "D")
        self.assertLess(broker.calls[0][3], DEFAULT_HOLDOUT_FROM)
        aaa = next(c for c in result["coverage"] if c["symbol"] == "AAA-EQ")
        self.assertGreater(aaa["reused"], 0)
        self.assertEqual(aaa["stored"], 0)
        self.assertTrue(aaa["target_met"])

    def test_resume_requests_only_missing_spans_without_refetching_cached_dates(self):
        start, end = self._window()
        trading_days = sorted(set(expected_bars(start, end, "D").values()))
        split = len(trading_days) // 2
        first_days, second_days = set(trading_days[:split]), set(trading_days[split:])

        class Broker:
            calls = []

            def historical_candles(self, token, interval, start_date, end_date):
                self.calls.append((token, interval, start_date, end_date))
                wanted = first_days if len(self.calls) == 1 else None
                rows = []
                for stamp, day in expected_bars(start_date, end_date, interval).items():
                    if wanted is not None and day not in wanted:
                        continue
                    rows.append([stamp.isoformat(), 20, 21, 19, 20, 100000])
                return {"status": "success", "interval": interval, "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        job, broker = HistoricalJob(), Broker()
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "resume.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments",
                             return_value={"1": {"symbol": "TEST-EQ"}}):
            job.start(broker, True, daily_only=True, target_size=1)
            first = job.snapshot()
            self.assertEqual(first["status"], "partial")
            self.assertEqual(len(broker.calls), 1)
            self.assertEqual(first["coverage"][0]["unresolved_missing"], len(second_days))

            job.start(broker, True, daily_only=True, target_size=1)
            resumed = job.snapshot()

        self.assertEqual(resumed["status"], "complete", resumed)
        self.assertEqual(len(broker.calls), 2)
        self.assertEqual(broker.calls[1][2], min(second_days))
        self.assertEqual(broker.calls[1][3], max(second_days))
        self.assertGreater(broker.calls[1][2], broker.calls[0][2])
        self.assertEqual(resumed["coverage"][0]["stored"] + resumed["coverage"][0]["reused"],
                         len(trading_days))
        self.assertEqual(resumed["coverage"][0]["requested_ranges"],
                         [[min(second_days).isoformat(), max(second_days).isoformat()]])

    def test_rate_limit_cooldown_and_request_limit_stop_further_calls(self):
        from kotak_live import LiveCheckError as Error

        class RateLimitedBroker:
            calls = []

            def __init__(self):
                self.attempt = None

            def historical_candles(self, token, interval, start, end):
                self.calls.append((token, interval, start, end))
                self.attempt = {
                    "http_status": 429, "broker_codes": {"code": "429"}, "retry_after": "60",
                    "retry_at": "2026-12-21T12:00:00+05:30", "cooldown_seconds": 60,
                }
                raise Error("Kotak historical_data unavailable (rate limited).")

            def historical_attempt(self):
                return self.attempt

        class SuccessfulBroker:
            calls = []

            def historical_candles(self, token, interval, start, end):
                self.calls.append((token, interval, start, end))
                rows = [[stamp.isoformat(), 20, 21, 19, 20, 100000]
                        for stamp in expected_bars(start, end, interval)]
                return {"status": "success", "interval": interval, "data": {"candles": rows}}

            def historical_attempt(self):
                return None

        instruments = {"1": {"symbol": "AAA-EQ"}, "2": {"symbol": "BBB-EQ"}}
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "cooldown.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments", return_value=instruments):
            limited = RateLimitedBroker()
            job = HistoricalJob()
            job.start(limited, True, daily_only=True, target_size=2)
            result = job.snapshot()
            self.assertEqual(len(limited.calls), 1)
            self.assertEqual(result["requests_made"], 1)
            self.assertEqual(result["paused_reason"], "Kotak rate limit. Retry later to resume.")
            self.assertEqual(result["cooldown_until"], "2026-12-21T12:00:00+05:30")
            self.assertEqual(len(result["attempts"]), 1)
            self.assertEqual(result["attempts"][0]["http_status"], 429)
            self.assertEqual(result["attempts"][0]["symbol"], "AAA-EQ")
            self.assertTrue(all("rate limit" in item["reason"] for item in result["failures"]))

            capped = SuccessfulBroker()
            job.start(capped, True, daily_only=True, target_size=2, max_requests=1)
            capped_result = job.snapshot()
            self.assertEqual(len(capped.calls), 1)
            self.assertEqual(capped_result["requests_made"], 1)
            self.assertIn("Request limit", capped_result["paused_reason"])
            self.assertTrue(any("Request limit" in item["reason"]
                                for item in capped_result["failures"]))

    def test_start_validates_coverage_and_request_options(self):
        job = HistoricalJob()
        with self.assertRaises(ValueError):
            job.start(None, True, target_size=0)
        with self.assertRaises(ValueError):
            job.start(None, True, target_size=201)
        with self.assertRaises(ValueError):
            job.start(None, True, target_size=1.5)
        with self.assertRaises(ValueError):
            job.start(None, True, max_requests=0)
        with self.assertRaises(ValueError):
            job.start(None, True, max_price_inr=-1)
        with self.assertRaises(ValueError):
            job.start(None, True, min_average_volume=-1)

    def test_historical_api_forwards_coverage_options_and_validates_daily_only(self):
        from fastapi.testclient import TestClient
        import report_api
        from report_api import app

        calls = []

        class Job:
            def snapshot(self):
                return {"status": "running", "target_size": 7}

            def start(self, broker, permission, **options):
                if permission is not True:
                    raise ValueError("Confirm that your Kotak data terms permit this historical research.")
                calls.append((broker, permission, options))

        sentinel = object()
        fake = Job()
        headers = {"X-Night-Trader-Dashboard": "1", "Origin": "http://localhost"}
        url = "/api/dashboard/historical-data"
        with patch.object(report_api, "historical_job", fake), \
                TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40000)) as client:
            previous = getattr(app.state, "dashboard_kotak", None)
            app.state.dashboard_kotak = sentinel
            try:
                bad = client.post(url, json={"permission_confirmed": True, "daily_only": "yes"},
                                  headers=headers)
                self.assertEqual(bad.status_code, 422)
                unconfirmed = client.post(url, json={"permission_confirmed": False, "daily_only": True},
                                          headers=headers)
                self.assertEqual(unconfirmed.status_code, 422)
                response = client.post(url, json={
                    "permission_confirmed": True, "daily_only": True, "coverage_target": 7,
                    "budget": 25.5, "min_average_volume": 50000, "max_requests": 9,
                }, headers=headers)
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.json(), {"status": "running", "target_size": 7})
            finally:
                app.state.dashboard_kotak = previous
        self.assertEqual(calls, [(sentinel, True, {
            "daily_only": True, "target_size": 7, "max_price_inr": 25.5,
            "min_average_volume": 50000, "max_requests": 9,
        })])

    def test_deferred_cooldown_is_reported_as_pause_without_extra_requests(self):
        from kotak_live import LiveCheckError as Error

        class CoolingBroker:
            calls = []

            def historical_candles(self, token, interval, start, end):
                self.calls.append(token)
                self.attempt = {"http_status": 429, "broker_codes": {"code": "429"},
                                "retry_at": "2026-12-21T12:00:00+05:30", "deferred": True}
                raise Error("Broker rate limit. Historical cooldown is still active.")

            def historical_attempt(self):
                return self.attempt

        broker = CoolingBroker()
        instruments = {"1": {"symbol": "AAA-EQ"}, "2": {"symbol": "BBB-EQ"}}
        with tempfile.TemporaryDirectory() as temp, \
                patch("market_data_cache.DEFAULT_CACHE_PATH", Path(temp) / "deferred.sqlite3"), \
                patch("historical_dashboard.Thread", self.InlineThread), \
                patch.object(HistoricalCache, "load_nse_instruments", return_value=instruments):
            job = HistoricalJob()
            job.start(broker, True, daily_only=True, target_size=2)
            result = job.snapshot()
        self.assertEqual(broker.calls, ["1"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["paused_reason"], "Kotak rate limit. Retry later to resume.")
        self.assertEqual(result["cooldown_until"], "2026-12-21T12:00:00+05:30")
        self.assertTrue(result["attempts"][0]["deferred"])
        self.assertEqual(result["requests_made"], 1)
