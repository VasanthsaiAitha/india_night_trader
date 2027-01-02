"""Offline TejHQ contract, ingestion, access and scanner regressions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes.market_data import router
from backend.backtesting.window import DEFAULT_HOLDOUT_FROM
from backend.core.market_time import IST, NSE_CALENDAR
from backend.market_data.daily_pipeline import PipelineError
from backend.market_data.permissions import collection_gate
from backend.market_data.providers.pilot import MarketDataPilot, pilot_sessions, watchlist
from backend.market_data.providers.request_budget import ProviderError, RateLimited, RequestBudget
from backend.market_data.providers.tejhq_provider import (
    TejhqProvider, normalize_actions, normalize_snapshot,
)
from scripts.utilities.prepare_market_data_pilot import main as pilot_main

DAY = date(2026, 12, 3)
RELIANCE = "INE001A01010"
HDFC = "INE002A01018"
HDFCBANK_REISSUE = "INE003A01024"
HEADERS = {"X-Night-Trader-Dashboard": "1"}


def snapshot_row(symbol="RELIANCE", isin=RELIANCE, price=100, *, series="EQ"):
    return {
        "symbol": symbol, "series": series, "isin": isin, "name": f"Synthetic {symbol}",
        "open": price, "high": price + 2, "low": price - 1, "close": price + 1,
        "last": price + 1, "prev_close": price, "volume": 900_000,
        "turnover": 90_000_000, "trades": 5000,
    }


def snapshot_payload(day, *rows, with_meta=False):
    payload = {"data": list(rows)}
    if with_meta:
        payload["meta"] = {"date": day.isoformat(), "exchange": "nse", "count": len(rows)}
    return payload


def action_row(day, *, kind="split", isin=RELIANCE, **fields):
    return {
        "exchange": "NSE", "symbol": "RELIANCE", "isin": isin, "company": "Synthetic Reliance",
        "ex_date": day.isoformat(), "type": kind, "raw_subject": "Synthetic action",
        "face_value_from": 10, "face_value_to": 5, **fields,
    }


def write_capture(root, directory, filename, payload):
    path = root / directory / f"{filename}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def seed_pilot(database, capture):
    sessions = pilot_sessions()
    pilot = MarketDataPilot(database, sessions=sessions, input_kind="synthetic")
    split = sessions[45]
    for index, day in enumerate(sessions):
        price = 200 + index * 2 if day < split else 100 + index
        rows = [snapshot_row(price=price)]
        if index < 80 and index != 30:
            rows.append(snapshot_row("HDFCBANK", HDFC, 120 + index))
        write_capture(capture, "snapshots", day, snapshot_payload(day, *rows))
    write_capture(capture, "actions", "RELIANCE", {"data": [action_row(split)]})
    imported = pilot.import_capture(capture, captured_on=sessions[-1])
    return pilot, imported


class TestTejhqContract(unittest.TestCase):
    def test_snapshot_fields_and_rupee_units(self):
        payload = snapshot_payload(DAY, snapshot_row(price=123.25))
        row, = normalize_snapshot(DAY, payload, watchlist())
        self.assertEqual((row["token"], row["isin"], row["trade_date"], row["series"]),
                         (RELIANCE, RELIANCE, DAY, "EQ"))
        self.assertEqual(row["open"], Decimal("123.25"))
        self.assertEqual(row["volume"], 900_000)

    def test_non_eq_and_other_tickers_are_excluded(self):
        snapshot = snapshot_payload(DAY, snapshot_row(series="BE"), snapshot_row("OTHER"))
        self.assertEqual(normalize_snapshot(DAY, snapshot, watchlist()), [])

    def test_historical_series_is_required(self):
        row = snapshot_row()
        del row["series"]
        with self.assertRaises(ProviderError):
            normalize_snapshot(DAY, snapshot_payload(DAY, row), watchlist())

    def test_isin_is_required(self):
        with self.assertRaises(ProviderError):
            normalize_snapshot(DAY, snapshot_payload(DAY, snapshot_row(isin=None)), watchlist())

    def test_wrong_exchange_date_count_or_truncation_rejected(self):
        for field, value in (("date", "2026-12-02"), ("exchange", "bse"),
                             ("count", 5), ("truncated", True)):
            with self.subTest(field=field):
                payload = snapshot_payload(DAY, snapshot_row(), with_meta=True)
                payload["meta"][field] = value
                with self.assertRaises(ProviderError):
                    normalize_snapshot(DAY, payload, watchlist())

    def test_adjusted_prices_rejected(self):
        with self.assertRaises(ProviderError):
            normalize_snapshot(DAY, snapshot_payload(DAY, {**snapshot_row(), "adj_close": 99}), watchlist())

    def test_noninteger_share_volume_rejected(self):
        with self.assertRaises(ProviderError):
            normalize_snapshot(DAY, snapshot_payload(DAY, {**snapshot_row(), "volume": 5.5}), watchlist())

    def test_split_and_bonus_share_ratios(self):
        rows = [action_row(DAY), action_row(DAY, kind="bonus", ratio_num=1, ratio_den=2)]
        actions, skipped = normalize_actions("RELIANCE", {"data": rows}, DAY, DAY, DAY, {DAY: RELIANCE})
        self.assertEqual([(a["numerator"], a["denominator"]) for a in actions], [(2, 1), (3, 2)])
        self.assertEqual(skipped, 0)

    def test_unmatched_bse_and_unsupported_actions_are_not_applied(self):
        rows = [action_row(DAY, isin=HDFC), action_row(DAY, kind="dividend"),
                action_row(DAY, exchange="BSE")]
        actions, skipped = normalize_actions("RELIANCE", {"data": rows}, DAY, DAY, DAY, {DAY: RELIANCE})
        self.assertEqual((actions, skipped), ([], 2))

    def test_disabled_transport_is_never_called(self):
        transport = Mock(side_effect=AssertionError("network path was reached"))
        provider = TejhqProvider(transport=transport)
        for call, arg in ((provider.snapshot, DAY), (provider.actions, "RELIANCE")):
            with self.assertRaisesRegex(ProviderError, "disabled"):
                call(arg)
        transport.assert_not_called()
        self.assertEqual(provider.budget.snapshot()["health"]["total_requests"], 0)

    def test_enabled_switch_cannot_bypass_policy(self):
        transport = Mock()
        self.assertFalse(collection_gate(["tejhq"])["eligible"])
        with self.assertRaisesRegex(ProviderError, "disabled"):
            TejhqProvider(enabled=True, transport=transport).snapshot(DAY)
        transport.assert_not_called()

    def test_documented_snapshot_and_action_paths(self):
        transport = Mock(side_effect=[snapshot_payload(DAY), {"data": []}])
        provider = TejhqProvider(enabled=True, transport=transport)
        with patch("backend.market_data.providers.tejhq_provider.collection_gate", return_value={"eligible": True}):
            self.assertEqual(provider.snapshot(DAY), snapshot_payload(DAY))
            provider.actions("M&M")
        self.assertEqual([call.args[0] for call in transport.call_args_list],
                         ["/v1/snapshot/nse?date=2026-12-03", "/v1/actions/M%26M"])


class TestRequestControl(unittest.TestCase):
    def setUp(self):
        self.tick = 0
        self.utc = datetime(2026, 12, 3, tzinfo=timezone.utc)
        self.gate = RequestBudget(clock=lambda: self.tick, utc_now=lambda: self.utc)

    def test_window_and_counters(self):
        for _ in range(4):
            self.gate.call(lambda: True)
        with self.assertRaisesRegex(ProviderError, "budget"):
            self.gate.call(lambda: self.fail("unexpected attempt"))
        self.tick = 10.1
        self.assertTrue(self.gate.call(lambda: True))
        self.assertEqual(self.gate.snapshot()["health"]["total_requests"], 5)

    def test_utc_daily_reset(self):
        self.gate.daily_limit = 1
        self.gate.call(lambda: True)
        self.tick = 11
        with self.assertRaises(ProviderError):
            self.gate.call(self.fail)
        self.utc += timedelta(days=1)
        self.assertTrue(self.gate.call(lambda: True))
        self.assertEqual(self.gate.snapshot()["budget"]["requests_today"], 1)

    def test_429_observes_retry_after(self):
        with self.assertRaises(RateLimited):
            self.gate.call(Mock(side_effect=RateLimited(42)))
        self.tick = 41
        with self.assertRaisesRegex(ProviderError, "budget"):
            self.gate.call(self.fail)
        self.tick = 42
        self.assertTrue(self.gate.call(lambda: True))
        self.assertEqual(self.gate.snapshot()["health"]["failed_requests"], 1)

    def _open(self):
        for _ in range(3):
            with self.assertRaisesRegex(ProviderError, "request failed"):
                self.gate.call(Mock(side_effect=RuntimeError("secret upstream payload")))
        self.assertEqual(self.gate.snapshot()["circuit"]["state"], "open")

    def test_failure_redacts_upstream_error_and_opens_breaker(self):
        self._open()
        with self.assertRaisesRegex(ProviderError, "circuit"):
            self.gate.call(self.fail)
        self.assertNotIn("secret", json.dumps(self.gate.snapshot()))

    def test_successful_probe_recovers(self):
        self._open()
        self.tick = 60
        self.assertEqual(self.gate.snapshot()["circuit"]["state"], "probe_ready")
        self.assertTrue(self.gate.call(lambda: True))
        self.assertEqual(self.gate.snapshot()["circuit"]["state"], "closed")

    def test_failed_probe_reopens_and_serializes_concurrent_calls(self):
        self._open()
        self.tick = 60
        entered = Event()
        release = Event()

        def probe():
            entered.set()
            self.assertTrue(release.wait(3))
            raise ProviderError("upstream fault")

        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.gate.call, probe)
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.gate.snapshot()["circuit"]["state"], "half_open")
            second = pool.submit(self.gate.call, Mock(side_effect=AssertionError("second probe")))
            release.set()
            with self.assertRaisesRegex(ProviderError, "request failed"):
                first.result(timeout=3)
            with self.assertRaisesRegex(ProviderError, "circuit"):
                second.result(timeout=3)
        self.assertEqual(self.gate.snapshot()["health"]["total_requests"], 4)


class TestPilot(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = self.root / "pilot.sqlite3"
        self.capture = self.root / "capture"
        self.pilot = MarketDataPilot(self.db, sessions=pilot_sessions(), input_kind="synthetic")

    def test_90_completed_sessions_and_special_muhurat(self):
        days = self.pilot.sessions
        self.assertEqual(len(days), 90)
        self.assertEqual(days[-1], DAY)
        self.assertIn(date(2026, 11, 8), days)
        self.assertNotIn(date(2026, 11, 10), days)
        self.assertFalse(NSE_CALENDAR.is_trading_day(date(2026, 11, 8)))
        self.assertEqual(len(self.pilot.symbols), 14)

    def test_same_day_before_close_excluded(self):
        morning = datetime(2026, 12, 3, 11, tzinfo=IST)
        self.assertEqual(pilot_sessions(now=morning)[-1], date(2026, 12, 2))

    def test_holdout_boundary_is_inclusive(self):
        with self.assertRaisesRegex(ProviderError, "holdout"):
            pilot_sessions(DEFAULT_HOLDOUT_FROM)
        with self.assertRaisesRegex(ProviderError, "inside"):
            self.pilot.rank(25_000, as_of=DEFAULT_HOLDOUT_FROM)

    def test_short_verified_window(self):
        self.assertEqual(pilot_sessions(date(2026, 1, 2)),
                         (date(2026, 1, 1), date(2026, 1, 2)))

    def test_unowned_database_is_rejected_without_writes(self):
        other = self.root / "unrelated.sqlite3"
        with sqlite3.connect(other) as conn:
            conn.execute("CREATE TABLE example(value TEXT)")
        conn.close()
        original = other.read_bytes()
        with self.assertRaisesRegex(ProviderError, "valid watchlist pilot"):
            MarketDataPilot(other, sessions=pilot_sessions(), input_kind="synthetic")
        self.assertEqual(other.read_bytes(), original)

    def test_authorized_import_requires_separate_rights_reference(self):
        other = MarketDataPilot(self.root / "authorized.db", sessions=pilot_sessions(),
                                input_kind="authorized_local")
        self.capture.mkdir()
        with self.assertRaisesRegex(ProviderError, "authorization"):
            other.import_capture(self.capture, captured_on=DAY)

    def test_restart_duplicate_and_incremental_gap_fill(self):
        first, middle, last = self.pilot.sessions[-3:]
        for day in (first, last):
            write_capture(self.capture, "snapshots", day, snapshot_payload(day, snapshot_row()))
        self.assertEqual(self.pilot.import_capture(self.capture, captured_on=DAY)["rows_accepted"], 2)
        self.assertEqual(self.pilot.coverage()["per_token"]["RELIANCE"]["sessions_present"], 2)
        restarted = MarketDataPilot(self.db, sessions=pilot_sessions(), input_kind="synthetic")
        write_capture(self.capture, "snapshots", middle, snapshot_payload(middle, snapshot_row()))
        result = restarted.import_capture(self.capture, captured_on=DAY)
        self.assertEqual((result["rows_accepted"], result["rows_skipped_duplicate"]), (1, 2))
        self.assertEqual(restarted.pipeline.stats()["rows"], 3)

    def test_same_symbol_new_isin_does_not_relabel_old_rows(self):
        first, last = self.pilot.sessions[-2:]
        for day, isin in ((first, HDFC), (last, HDFCBANK_REISSUE)):
            write_capture(self.capture, "snapshots", day, snapshot_payload(day, snapshot_row("HDFCBANK", isin)))
        self.pilot.import_capture(self.capture, captured_on=DAY)
        self.assertIsNone(self.pilot.pipeline.identity_as_of(HDFCBANK_REISSUE, first))
        self.assertEqual(self.pilot.pipeline.load_daily(HDFC, first, last)[0][0], first.isoformat())
        self.assertEqual(self.pilot.coverage()["per_token"]["HDFCBANK"]["sessions_present"], 2)

    def test_conflicting_reimport_rolls_back_new_rows(self):
        first, last = self.pilot.sessions[-2:]
        write_capture(self.capture, "snapshots", last, snapshot_payload(last, snapshot_row()))
        self.pilot.import_capture(self.capture, captured_on=DAY)
        write_capture(self.capture, "snapshots", first, snapshot_payload(first, snapshot_row()))
        write_capture(self.capture, "snapshots", last, snapshot_payload(last, snapshot_row(price=200)))
        with self.assertRaisesRegex(PipelineError, "Conflicting daily bar"):
            self.pilot.import_capture(self.capture, captured_on=DAY)
        self.assertEqual(self.pilot.pipeline.stats()["rows"], 1)
        self.assertEqual(len(self.pilot.pipeline.runs()), 1)

    def test_actions_ingested_atomically_and_known_by_horizon(self):
        first, ex_day = self.pilot.sessions[-3:-1]
        for day in (first, ex_day):
            write_capture(self.capture, "snapshots", day, snapshot_payload(day, snapshot_row()))
        write_capture(self.capture, "actions", "RELIANCE", {"data": [action_row(ex_day)]})
        self.pilot.import_capture(self.capture, captured_on=DAY)
        self.assertEqual(self.pilot.pipeline.adjustment_factor(RELIANCE, first, as_of=ex_day), 1)
        self.assertEqual(self.pilot.pipeline.adjustment_factor(RELIANCE, first, as_of=DAY), Decimal("0.5"))
        self.assertEqual(self.pilot.pipeline.load_daily(RELIANCE, first, DAY)[0][1], 5000)
        self.assertEqual(self.pilot.pipeline.load_daily(RELIANCE, first, DAY, apply_actions=False)[0][1], 10000)

    def test_conflicting_actions_roll_back_new_bars(self):
        first, ex_day = self.pilot.sessions[-3:-1]
        write_capture(self.capture, "snapshots", ex_day, snapshot_payload(ex_day, snapshot_row()))
        write_capture(self.capture, "snapshots", first, snapshot_payload(first, snapshot_row()))
        write_capture(self.capture, "actions", "RELIANCE", {
            "data": [action_row(ex_day), action_row(ex_day, face_value_to=2)],
        })
        with self.assertRaisesRegex(PipelineError, "Conflicting corporate action"):
            self.pilot.import_capture(self.capture, captured_on=DAY)
        self.assertEqual(self.pilot.pipeline.stats()["rows"], 0)
        self.assertEqual(self.pilot.pipeline.runs(), [])

    def test_pilot_never_reports_current_market_freshness(self):
        write_capture(self.capture, "snapshots", DAY, snapshot_payload(DAY, snapshot_row()))
        self.pilot.import_capture(self.capture, captured_on=DAY)
        report = self.pilot.coverage()
        self.assertEqual(report["coverage"]["cells_missing"], 1259)
        self.assertFalse(report["current_market_evidence"])
        self.assertTrue(report["per_token"]["RELIANCE"]["complete_through_window_end"])

    def test_full_provider_pipeline_and_ranked_candidates(self):
        pilot, imported = seed_pilot(self.db, self.capture)
        self.assertEqual(imported["rows_accepted"], 169)
        report = MarketDataPilot(self.db).rank(25_000)
        self.assertEqual(report["observed_instruments"], 2)
        self.assertEqual(report["watchlist_size"], 14)
        self.assertGreaterEqual(report["candidate_count"], 1)
        self.assertEqual([row["score"] for row in report["candidates"]],
                         sorted((row["score"] for row in report["candidates"]), reverse=True))
        self.assertFalse(report["current_market_evidence"])
        self.assertFalse(pilot.coverage()["per_token"]["HDFCBANK"]["complete_through_window_end"])

    def test_actual_cli_inspects_read_only(self):
        from contextlib import redirect_stdout
        from io import StringIO
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(pilot_main(["--database", str(self.db), "--inspect"]), 0)
        report = json.loads(out.getvalue())
        self.assertEqual((report["watchlist_size"], report["sessions_expected"]), (14, 90))


class TestMarketDataEndpoints(unittest.TestCase):
    PATHS = ("health", "providers", "coverage", "providers/tejhq/health", "circuit-breakers", "budgets")

    def setUp(self):
        application = FastAPI()
        application.state.tejhq_provider = TejhqProvider()
        application.include_router(router)
        self.app = application
        self.client = TestClient(application, base_url="http://127.0.0.1", client=("127.0.0.1", 50001))
        self.addCleanup(self.client.close)

    def test_all_six_use_existing_dashboard_protection(self):
        for path in self.PATHS:
            with self.subTest(path=path):
                url = "/api/market-data/" + path
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.get(url, headers={**HEADERS, "Origin": "https://example.org"}).status_code, 403)
                response = self.client.get(url, headers=HEADERS)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["cache-control"], "no-store")

    def test_api_uses_stored_coverage_and_restricts_windows(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self.app.state.market_data_pilot_path = root / "pilot.db"
            seed_pilot(root / "pilot.db", root / "capture")
            response = self.client.get("/api/market-data/coverage", headers=HEADERS)
            self.assertEqual(response.json()["coverage"]["cells_present"], 169)
            self.assertNotIn(str(root), response.text)
            health = self.client.get("/api/market-data/health", headers=HEADERS).json()
            self.assertEqual(health["coverage"]["sampled_instruments"], 2)
            self.assertEqual(self.client.get("/api/market-data/coverage",
                                             params={"end_date": "2026-12-04"}, headers=HEADERS).status_code, 422)

    def test_unknown_provider_and_missing_database_are_explicit(self):
        self.assertEqual(self.client.get("/api/market-data/providers/missing/health", headers=HEADERS).status_code, 404)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "missing.db"
            self.app.state.market_data_pilot_path = path
            coverage = self.client.get("/api/market-data/coverage", headers=HEADERS).json()
            self.assertEqual(coverage["status"], "no_pilot")
            self.assertIsNone(coverage["coverage"])
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
