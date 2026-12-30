"""PAPER strategy session controller and dashboard API integration tests.

Market data, quotes and the clock are mocked. No real broker connection is
opened and no real orders are submitted.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from dashboard_backend import DashboardPaper
from live_execution import IST, Journal
from live_market_data import LIVE_QUOTE_SOURCE
from night_trader import ROOT
from paper_session import PaperSession, SessionConflict
from paper_strategy_bridge import PaperStrategySession, validate_strategy_config
from paper_strategy_controller import StrategyPaperSessionController
from tests.test_paper_strategy_bridge import (
    FakeCache,
    SYMBOL,
    instruments_fixture,
    minute_candles,
)


def strategy_config(
    *,
    session_date: date = date(2026, 12, 15),
    data_label: str = "synthetic",
    strategies: tuple[str, ...] = ("opening_range",),
    rules: dict | None = None,
    sessions: dict | None = None,
    signal_mode: str | None = None,
    live_symbols: list[str] | None = None,
    **overrides,
) -> dict:
    config = json.loads((ROOT / "config.example.json").read_bytes())
    strategy = {
        "enabled": True,
        "strategies": list(strategies),
        "max_concurrent_positions": 1,
    }
    if signal_mode is not None:
        strategy["signal_mode"] = signal_mode
    if live_symbols is not None:
        strategy["live_symbols"] = live_symbols
    config.update({
        "mode": "paper",
        "currency": "INR",
        "data_label": data_label,
        "starting_cash_inr": 5000,
        "max_position_inr": 2000,
        "risk_per_entry_inr": 500,
        "daily_loss_inr": 50,
        "max_entries_per_day": 2,
        "max_quote_age_seconds": 60,
        "max_spread_bps": 50,
        "fee_bps": 10,
        "fixed_fee_inr": 0,
        "slippage_bps": 5,
        "sessions": sessions or {
            session_date.isoformat(): {
                "open": "09:15", "entries_until": "14:30",
                "exit_after": "15:00", "close": "15:15",
            },
        },
        "rules": rules or {},
        "strategy": strategy,
    })
    config.update(overrides)
    return config


class FakeLiveProvider:
    """Read-only live provider test double; no network or broker writes."""

    def __init__(self, clock, *, bars=None, quote_bid="10.49", quote_ask="10.50"):
        self.clock = clock
        self.bars = bars
        self.quote_bid = quote_bid
        self.quote_ask = quote_ask
        self.candle_calls: list[tuple[str, str, date]] = []
        self.quote_calls: list[tuple[tuple[str, ...], dict]] = []

    def minute_candles(self, symbol, token, trade_date):
        self.candle_calls.append((symbol, token, trade_date))
        if callable(self.bars):
            result = self.bars(symbol, token, trade_date)
        else:
            result = self.bars
        if isinstance(result, Exception):
            raise result
        if result is None:
            candles = minute_candles(symbol, token, trade_date)
        else:
            candles = list(result)
        return candles, {
            "source": "test_live_read_only",
            "observed_at": self.clock().astimezone(timezone.utc).isoformat(),
            "trade_date": trade_date.isoformat(),
            "bar_count": len(candles),
            "skipped_rows": 0,
            "first_bar_at": candles[0].trade_timestamp.isoformat() if candles else None,
            "last_bar_at": candles[-1].trade_timestamp.isoformat() if candles else None,
            "first_close_inr": round(candles[0].close / 100, 2) if candles else None,
            "last_close_inr": round(candles[-1].close / 100, 2) if candles else None,
            "high_inr": round(max(c.high for c in candles) / 100, 2) if candles else None,
            "low_inr": round(min(c.low for c in candles) / 100, 2) if candles else None,
            "volume": sum(c.volume for c in candles),
            "cache_written": False,
            "holdout_touched": False,
        }

    def quotes(self, symbols, instruments):
        self.quote_calls.append((tuple(symbols), dict(instruments)))
        return [{
            "symbol": symbol,
            "timestamp": self.clock().astimezone(timezone.utc).isoformat(),
            "bid": self.quote_bid,
            "ask": self.quote_ask,
            "bid_size": 100,
            "ask_size": 100,
        } for symbol in symbols]


class MutableClock:
    def __init__(self, current: datetime):
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def set(self, value: datetime) -> None:
        self.current = value


def wait_for(predicate, timeout: float = 8.0, message: str = "Timed out waiting for condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = predicate()
        except (OSError, ValueError, json.JSONDecodeError):
            result = None
        if result:
            return result
        time.sleep(0.02)
    raise AssertionError(message)


def read_report(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None


def safe_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and abs(value) <= 2**53 - 1


def assert_paper_report_schema(test: unittest.TestCase, report: dict) -> None:
    """Mirror the frontend isPaperReport guard for controller reports."""
    test.assertEqual(report["mode"], "PAPER ONLY")
    test.assertIn(report["data_label"], ("synthetic", "external"))
    test.assertTrue(safe_int(report["equity"]))
    test.assertTrue(safe_int(report["starting_cash"]))
    state = report["state"]
    test.assertIsInstance(state["last_health"], str)
    test.assertIsInstance(state["positions"], dict)
    for symbol, position in state["positions"].items():
        test.assertIsInstance(symbol, str)
        test.assertTrue(safe_int(position["qty"]))
        test.assertTrue(safe_int(position["cost"]))
    last_at = state.get("last_at")
    if last_at is not None:
        test.assertIsInstance(last_at, str)
        datetime.fromisoformat(last_at.replace("Z", "+00:00"))
    outcome = state.get("session_outcome")
    if outcome is not None:
        test.assertIn(outcome["status"], ("running", "complete", "incomplete"))
        test.assertIsInstance(outcome["detail"], str)
    test.assertIsInstance(report["fills"], list)
    for fill in report["fills"]:
        test.assertIsInstance(fill["symbol"], str)
        test.assertIn(fill["side"], ("BUY", "SELL"))
        test.assertTrue(safe_int(fill["qty"]))
        test.assertTrue(safe_int(fill["price"]))
    for event in report.get("events", []):
        test.assertIsInstance(event["at"], str)
        datetime.fromisoformat(event["at"].replace("Z", "+00:00"))
        test.assertIsInstance(event["kind"], str)
        test.assertIsInstance(event["symbol"], str)
        test.assertIsInstance(event["detail"], str)
    strategy = report.get("strategy")
    if strategy is not None:
        test.assertIsInstance(strategy, dict)
        test.assertIsInstance(strategy.get("strategies", []), list)
        test.assertIsInstance(strategy.get("rejections", []), list)
        if strategy.get("scan") is not None:
            test.assertIsInstance(strategy["scan"], dict)
        if strategy.get("performance") is not None:
            test.assertIsInstance(strategy["performance"], dict)


class StrategyControllerTests(unittest.TestCase):
    def make_controller(self, root: Path, config: dict, *, clock: MutableClock,
                        cache=None, broker_quotes=None,
                        live_market_data=None) -> StrategyPaperSessionController:
        root.mkdir(parents=True, exist_ok=True)
        config_path = root / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        fixture = cache or FakeCache()
        return StrategyPaperSessionController(
            config_path,
            root / "quotes.json",
            root / "out",
            cache_factory=lambda: fixture,
            instruments=instruments_fixture(),
            broker_quotes=broker_quotes,
            live_market_data=live_market_data,
            now_fn=clock,
            poll_seconds=0.05,
        )

    def test_start_requires_enabled_strategy_and_todays_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            legacy = strategy_config()
            legacy.pop("strategy")
            legacy["rules"] = {"DEMO": {"buy_limit": 20, "stop": 19, "target": 22}}
            controller = self.make_controller(root / "legacy", legacy, clock=clock)
            with self.assertRaisesRegex(SessionConflict, "Enable strategy signals"):
                controller.start()
            controller.stop()
            controller.close()

            other_day = strategy_config(
                sessions={"2026-12-14": {
                    "open": "09:15", "entries_until": "14:30",
                    "exit_after": "15:00", "close": "15:15",
                }}
            )
            controller = self.make_controller(root / "wrong-day", other_day, clock=clock)
            with self.assertRaisesRegex(SessionConflict, "no upcoming or open session"):
                controller.start()
            controller.stop()
            controller.close()

            closed = strategy_config(
                sessions={"2026-12-15": {
                    "open": "09:15", "entries_until": "09:30",
                    "exit_after": "09:45", "close": "10:00",
                }}
            )
            controller = self.make_controller(root / "closed", closed, clock=clock)
            with self.assertRaisesRegex(SessionConflict, "no upcoming or open session"):
                controller.start()
            controller.close()

    def test_restart_preserves_report_with_unresolved_positions(self):
        with tempfile.TemporaryDirectory() as folder:
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            controller = self.make_controller(Path(folder), strategy_config(), clock=clock)
            controller.report.parent.mkdir()
            previous = json.dumps({"state": {"positions": {"DEMO": {"qty": 1}}}})
            controller.report.write_text(previous, encoding="utf8")
            with self.assertRaisesRegex(SessionConflict, "unresolved positions"):
                controller.start()
            self.assertEqual(controller.report.read_text(encoding="utf8"), previous)
            self.assertIsNone(controller.worker)

    def test_synthetic_session_enters_pauses_exits_at_cutoff_and_completes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            config = strategy_config(
                sessions={"2026-12-15": {
                    "open": "09:15", "entries_until": "14:30",
                    "exit_after": "15:00", "close": "15:06",
                }}
            )
            broker_quotes = Mock()
            controller = self.make_controller(
                root, config, clock=clock, broker_quotes=broker_quotes,
            )
            try:
                started = controller.start()
                self.assertEqual(started["state"], "running")
                self.assertEqual(started["capital"]["allocated"], 500000)

                def has_buy():
                    report = read_report(controller.report)
                    return report if report and any(
                        fill["side"] == "BUY" for fill in report["fills"]
                    ) else None

                report = wait_for(has_buy)
                assert_paper_report_schema(self, report)
                self.assertEqual(len(report["fills"]), 1)
                buy = report["fills"][0]
                self.assertEqual(buy["symbol"], SYMBOL)
                self.assertEqual(buy["strategy"], "opening_range")
                self.assertEqual(buy["price"], 1051)  # ask 1050 + 5 bps slippage
                self.assertIn(SYMBOL, report["state"]["positions"])
                broker_quotes.assert_not_called()
                status = controller.status()
                self.assertEqual(status["state"], "running")
                self.assertEqual(status["strategy"]["signal_as_of"], "2026-12-03")
                self.assertEqual(status["strategy"]["scan"]["universe_size"], 1)
                self.assertEqual(status["strategy"]["scan"]["evaluated_count"], 1)

                self.assertTrue(controller.set_paused(True)["paused"])
                wait_for(lambda: any(
                    event["kind"] == "PAUSE"
                    for event in (read_report(controller.report) or {}).get("events", [])
                ), message="Pause event was not recorded")

                clock.set(datetime(2026, 12, 15, 15, 5, 10, tzinfo=IST))
                wait_for(lambda: any(
                    fill["side"] == "SELL"
                    for fill in (read_report(controller.report) or {}).get("fills", [])
                ), message="MIS cutoff exit was not recorded")

                report = read_report(controller.report)
                sells = [fill for fill in report["fills"] if fill["side"] == "SELL"]
                self.assertEqual(len(sells), 1)
                self.assertEqual(sells[0]["exit_reason"], "mis_cutoff")
                self.assertEqual(report["state"]["positions"], {})
                self.assertEqual(report["strategy"]["performance"]["total_trades"], 1)
                self.assertEqual(
                    report["strategy"]["performance"]["exit_reasons"], {"mis_cutoff": 1}
                )
                self.assertEqual(
                    report["strategy"]["performance"]["by_strategy"]["opening_range"]["trades"], 1
                )

                clock.set(datetime(2026, 12, 15, 15, 6, 0, tzinfo=IST))
                wait_for(lambda: controller.status()["state"] == "complete",
                         message="Controller did not complete at close")
                report = read_report(controller.report)
                assert_paper_report_schema(self, report)
                self.assertEqual(report["state"]["session_outcome"]["status"], "complete")
                self.assertIn("end-of-session performance report saved",
                              report["state"]["session_outcome"]["detail"])
                self.assertEqual(report["state"]["positions"], {})
                self.assertTrue(controller.report.is_file())
                self.assertTrue(controller.html_report.is_file())
                self.assertNotIn("place_order", controller.config.read_text(encoding="utf-8"))
                broker_quotes.assert_not_called()
            finally:
                controller.close()
            self.assertNotEqual(controller.status()["state"], "running")

    def test_incomplete_minute_session_is_rejected_with_explicit_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            cache = FakeCache(minute=minute_candles(drop={370, 371, 372, 373, 374}))
            controller = self.make_controller(
                root, strategy_config(), clock=clock, cache=cache,
            )
            try:
                controller.start()
                report = wait_for(
                    lambda: (r := read_report(controller.report)) and r.get("strategy", {}).get("scan") and r
                )
                candidate = report["strategy"]["scan"]["candidates"][0]
                self.assertIn("Incomplete minute session", candidate["rejection_reason"])
                self.assertEqual(candidate["signals"], [])
                self.assertEqual(candidate["expected_bars"], 375)
                self.assertEqual(candidate["candle_count"], 370)
                self.assertEqual(report["fills"], [])
                self.assertEqual(report["state"]["positions"], {})
                self.assertTrue(any(
                    event["kind"] == "BLOCK" and "Signal rejected" in event["detail"]
                    for event in report["events"]
                ))
                self.assertTrue(any(
                    SYMBOL in item and "Incomplete minute session" in item
                    for item in report["strategy"]["rejections"]
                ))
                self.assertEqual(controller.status()["state"], "running")
            finally:
                controller.stop()
                controller.close()
            report = read_report(controller.report)
            assert_paper_report_schema(self, report)
            self.assertEqual(report["state"]["session_outcome"]["status"], "incomplete")
            self.assertEqual(controller.status()["state"], "stopped")

    def test_stale_missing_and_crossed_quotes_are_rejected_without_fills(self):
        scenarios = [
            ("stale", lambda now: [{
                "symbol": SYMBOL,
                "timestamp": (now - timedelta(seconds=120)).isoformat(),
                "bid": "10.49", "ask": "10.50", "bid_size": 100, "ask_size": 100,
            }], "stale"),
            ("missing", lambda now: [], "Missing quote"),
            ("crossed", lambda now: [{
                "symbol": SYMBOL, "timestamp": now.isoformat(),
                "bid": "10.60", "ask": "10.50", "bid_size": 100, "ask_size": 100,
            }], "ask is below bid"),
            ("wide_spread", lambda now: [{
                "symbol": SYMBOL, "timestamp": now.isoformat(),
                "bid": "10.00", "ask": "10.20", "bid_size": 100, "ask_size": 100,
            }], "exceeds limit 50 bps"),
        ]
        for name, rows, expected in scenarios:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
                config = strategy_config(data_label="external")
                controller = self.make_controller(
                    root, config, clock=clock,
                    broker_quotes=lambda symbols: rows(clock()),
                )
                try:
                    controller.start()
                    report = wait_for(
                        lambda: (r := read_report(controller.report)) and any(
                            expected in event["detail"]
                            for event in r.get("events", [])
                        ) and r,
                        message=f"{name} quote rejection was not recorded",
                    )
                    assert_paper_report_schema(self, report)
                    self.assertEqual(report["fills"], [])
                    self.assertEqual(report["state"]["positions"], {})
                    self.assertTrue(any(
                        event["kind"] == "BLOCK" and SYMBOL in event["symbol"]
                        and "Quote rejected" in event["detail"]
                        for event in report["events"]
                    ))
                    self.assertTrue(any(
                        expected in item for item in report["strategy"]["rejections"]
                    ))
                    self.assertIsNone(report["state"]["last_at"])
                    self.assertIn("Accepted 0/1 validated quotes",
                                  report["state"]["last_health"])
                finally:
                    controller.stop()
                    controller.close()
                self.assertEqual(controller.status()["state"], "stopped")
                stopped = read_report(controller.report)
                self.assertEqual(stopped["state"]["session_outcome"]["status"], "incomplete")

    def test_external_fresh_quotes_fill_and_record_broker_request(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            requested: list[tuple[str, ...]] = []

            def quotes(symbols):
                requested.append(tuple(symbols))
                return [{
                    "symbol": symbol,
                    "timestamp": clock().isoformat(),
                    "bid": "10.49", "ask": "10.50",
                    "bid_size": 100, "ask_size": 100,
                } for symbol in symbols]

            controller = self.make_controller(
                root, strategy_config(data_label="external"), clock=clock,
                broker_quotes=quotes,
            )
            try:
                controller.start()
                report = wait_for(lambda: (
                    (r := read_report(controller.report)) and any(
                        fill["side"] == "BUY" for fill in r["fills"]
                    ) and r
                ), message="External fresh quote did not trigger a paper fill")
                assert_paper_report_schema(self, report)
                self.assertIn((SYMBOL,), requested)
                fill = report["fills"][0]
                self.assertEqual(fill["side"], "BUY")
                self.assertEqual(fill["price"], 1051)
                self.assertEqual(report["state"]["positions"][SYMBOL]["qty"], fill["qty"])
            finally:
                controller.stop()
                controller.close()
            self.assertEqual(controller.status()["state"], "stopped")

    def test_quote_feed_exception_is_recorded_as_feed_event(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            controller = self.make_controller(
                root, strategy_config(data_label="external"), clock=clock,
                broker_quotes=Mock(side_effect=RuntimeError("dial failed")),
            )
            try:
                controller.start()
                report = wait_for(
                    lambda: (r := read_report(controller.report)) and any(
                        "Quote feed unavailable: RuntimeError: dial failed" in event["detail"]
                        for event in r.get("events", [])
                    ) and r,
                    message="Feed failure event was not recorded",
                )
                self.assertEqual(report["fills"], [])
                self.assertIn("Quote feed unavailable", report["state"]["last_health"])
                self.assertTrue(any(
                    "Quote feed unavailable" in item
                    for item in report["strategy"]["rejections"]
                ))
            finally:
                controller.stop()
                controller.close()


    def test_live_mode_uses_read_only_provider_and_records_verification(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            provider = FakeLiveProvider(clock)
            broker = Mock()
            config = strategy_config(
                data_label="external", signal_mode="live",
                live_symbols=[SYMBOL], strategies=("opening_range",),
            )
            controller = self.make_controller(
                root, config, clock=clock, cache=FakeCache(minute=[]),
                broker_quotes=broker, live_market_data=provider,
            )
            try:
                controller.start()
                report = wait_for(lambda: (
                    (r := read_report(controller.report))
                    and any(fill["side"] == "BUY" for fill in r["fills"]) and r
                ), message="Live PAPER entry fill was not simulated")
                assert_paper_report_schema(self, report)
                broker.assert_not_called()
                self.assertIn((SYMBOL, "12345", date(2026, 12, 15)),
                              provider.candle_calls)
                self.assertTrue(provider.quote_calls)
                self.assertEqual(provider.quote_calls[0][0], (SYMBOL,))
                strategy = report["strategy"]
                self.assertEqual(strategy["signal_date"], "2026-12-15")
                self.assertEqual(strategy["session_date"], "2026-12-15")
                self.assertEqual(strategy["signal_mode"], "live")
                self.assertEqual(strategy["data_source"], "live_read_only")
                self.assertEqual(strategy["quote_source"], LIVE_QUOTE_SOURCE)
                self.assertEqual(strategy["scan"]["signal_mode"], "live")
                self.assertEqual(strategy["scan"]["selection_source"], "live_watchlist")
                self.assertEqual(strategy["scan"]["master_size"], 1)
                self.assertEqual(strategy["scan"]["sampled_count"], 1)

                verification = strategy["verification"]
                self.assertEqual(verification["scope"], "prospective_live_paper")
                self.assertTrue(verification["paper_only"])
                self.assertFalse(verification["live_auto_enabled"])
                self.assertEqual(verification["real_orders_submitted"], 0)
                self.assertFalse(verification["historical_cache_written"])
                self.assertFalse(verification["holdout_touched"])
                market = verification["market_data"]
                self.assertEqual(market["minute_sources"], ["test_live_read_only"])
                self.assertEqual(market["quote_source"], LIVE_QUOTE_SOURCE)
                self.assertIsNotNone(market["last_quote_accepted_at"])
                symbol_evidence = market["symbols"][SYMBOL]
                self.assertEqual(symbol_evidence["source"], "test_live_read_only")
                self.assertEqual(symbol_evidence["bar_count"], 375)
                self.assertFalse(symbol_evidence["cache_written"])
                self.assertFalse(symbol_evidence["holdout_touched"])
                entry_state = verification["strategies"]["opening_range"]
                self.assertEqual(entry_state["signal"], "verified")
                self.assertEqual(entry_state["actionable_signal"], "verified")
                self.assertEqual(entry_state["entry"], "verified")
                self.assertEqual(entry_state["exit"], "unverified")
                self.assertEqual(entry_state["entry_fills"], 1)
                self.assertEqual(entry_state["exit_fills"], 0)
                self.assertIn("no simulated exit fill observed yet",
                              entry_state["detail"])
                self.assertIn("Prospective live PAPER validation started",
                              " ".join(event["detail"] for event in report["events"]))

                status = controller.status()
                self.assertEqual(status["strategy"]["signal_mode"], "live")
                self.assertEqual(status["strategy"]["data_source"], "live_read_only")
                self.assertEqual(status["strategy"]["quote_source"], LIVE_QUOTE_SOURCE)
                self.assertEqual(
                    status["strategy"]["verification"]["strategies"]["opening_range"]["entry"],
                    "verified",
                )

                provider.quote_bid, provider.quote_ask = "20.00", "20.01"
                report = wait_for(lambda: (
                    (r := read_report(controller.report))
                    and any(fill["side"] == "SELL" for fill in r["fills"]) and r
                ), message="Live target exit was not simulated")
                exit_state = report["strategy"]["verification"]["strategies"]["opening_range"]
                self.assertEqual(exit_state["entry"], "verified")
                self.assertEqual(exit_state["exit"], "verified")
                self.assertGreaterEqual(exit_state["exit_fills"], 1)
                self.assertIn("simulated exit fills observed", exit_state["detail"])
                broker.assert_not_called()
                clock.set(datetime(2026, 12, 15, 15, 14, 45, tzinfo=IST))
                wait_for(lambda: (
                    (r := read_report(controller.report))
                    and r["strategy"]["verification"]["market_data"]["last_quote_accepted_at"]
                    == clock().astimezone(timezone.utc).isoformat()
                ), message="No fresh watchlist quote was accepted after the scheduled exit")
            finally:
                controller.stop()
                controller.close()
            self.assertEqual(controller.status()["state"], "stopped")

    def test_live_stale_candles_block_new_entries_and_expose_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bars = minute_candles(trade_date=date(2026, 12, 15))[:60]
            clock = MutableClock(datetime(2026, 12, 15, 10, 18, 1, tzinfo=IST))
            provider = FakeLiveProvider(clock, bars=bars)
            broker = Mock()
            config = strategy_config(
                data_label="external", signal_mode="live",
                live_symbols=[SYMBOL],
                strategies=("opening_range", "momentum"),
            )
            config["strategy"]["max_candle_age_seconds"] = 60
            controller = self.make_controller(
                root, config, clock=clock, cache=FakeCache(minute=[]),
                broker_quotes=broker, live_market_data=provider,
            )
            try:
                controller.start()
                report = wait_for(lambda: (
                    (r := read_report(controller.report))
                    and r["strategy"].get("scan")
                    and any(
                        "Stale live minute candles" in item
                        for item in r["strategy"].get("rejections", [])
                    )
                    and r
                ), message="Stale live candle rejection evidence was not published")
                assert_paper_report_schema(self, report)
                broker.assert_not_called()
                self.assertEqual(report["fills"], [])
                self.assertEqual(report["state"]["positions"], {})
                strategy = report["strategy"]
                candidate = strategy["scan"]["candidates"][0]
                self.assertIn("Stale live minute candles", candidate["entry_blocked_reason"])
                self.assertIn(
                    "new PAPER entries blocked",
                    candidate["entry_blocked_reason"],
                )
                provenance = candidate["provenance"]
                self.assertEqual(provenance["candle_age_seconds"], 181.0)
                self.assertEqual(provenance["max_candle_age_seconds"], 60)
                self.assertFalse(provenance["candles_fresh"])
                self.assertEqual(
                    provenance["latest_completed_bar_at"],
                    "2026-12-15T10:15:00+05:30",
                )
                evidence = strategy["verification"]["market_data"]["symbols"][SYMBOL]
                self.assertEqual(evidence["candle_age_seconds"], 181.0)
                self.assertEqual(evidence["max_candle_age_seconds"], 60)
                self.assertFalse(evidence["candles_fresh"])
                self.assertIn("Stale live minute candles", evidence["entry_blocked_reason"])
                self.assertEqual(
                    evidence["latest_completed_bar_at"],
                    "2026-12-15T10:15:00+05:30",
                )
                self.assertEqual(
                    strategy["verification"]["strategies"]["opening_range"]["entry"],
                    "unverified",
                )
                self.assertEqual(
                    strategy["verification"]["strategies"]["momentum"]["entry"],
                    "unverified",
                )
                self.assertTrue(any(
                    event["kind"] == "BLOCK"
                    and "New entries blocked" in event["detail"]
                    for event in report["events"]
                ))
            finally:
                controller.stop()
                controller.close()

    def test_journal_schema_is_readable_before_the_worker_publishes(self):
        from threading import Event

        from backend.persistence.research_journal import ResearchJournal

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            controller = self.make_controller(root, strategy_config(), clock=clock, cache=FakeCache())
            journal = ResearchJournal(root / "research.sqlite3")
            controller.research_journal = journal
            release_worker = Event()
            with patch.object(controller, "_run", lambda: release_worker.wait(5)):
                try:
                    controller.start()
                    self.assertTrue(journal.path.is_file())
                    with journal.connect(read_only=True) as connection:
                        self.assertEqual(connection.execute("SELECT count(*) FROM research_sessions").fetchone()[0], 0)
                finally:
                    release_worker.set()
                    controller.close()

    def test_background_candle_scan_cannot_hold_open_position_exit(self):
        from threading import Event

        with tempfile.TemporaryDirectory() as folder:
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            provider = FakeLiveProvider(clock)
            entered_scan, release_scan = Event(), Event()
            candles = provider.minute_candles

            def slow_candles(*args):
                if clock().minute > 0:
                    entered_scan.set()
                    if not release_scan.wait(10):
                        raise TimeoutError("Test did not release candle request.")
                return candles(*args)

            provider.minute_candles = slow_candles
            config = strategy_config(
                data_label="external", signal_mode="live", live_symbols=[SYMBOL],
            )
            controller = self.make_controller(
                Path(folder), config, clock=clock, cache=FakeCache(minute=[]),
                broker_quotes=Mock(), live_market_data=provider,
            )
            controller.background_live_scans = True
            try:
                controller.start()
                wait_for(lambda: (read_report(controller.report) or {}).get("state", {}).get("positions"))
                clock.set(datetime(2026, 12, 15, 10, 2, tzinfo=IST))
                self.assertTrue(entered_scan.wait(5))
                provider.quote_bid, provider.quote_ask = "20.00", "20.01"
                report = wait_for(lambda: (
                    (current := read_report(controller.report))
                    and any(row["side"] == "SELL" for row in current["fills"])
                    and current
                ))
                self.assertEqual([row["side"] for row in report["fills"]], ["BUY", "SELL"])
                self.assertFalse(release_scan.is_set())
            finally:
                release_scan.set()
                controller.close()

    def test_advance_cutoff_requires_fresh_quote_and_keeps_actual_time(self):
        from threading import Event
        from backend.reporting.paper import write_html

        rendering, release = Event(), Event()

        def delayed_render(payload, path):
            rendering.set()
            if not release.wait(15):
                raise TimeoutError("HTML rendering was not released")
            write_html(payload, path)

        with tempfile.TemporaryDirectory() as folder, patch("backend.reporting.paper.write_html", delayed_render):
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            provider = FakeLiveProvider(clock)
            original_quotes = provider.quotes
            config = strategy_config(
                data_label="external", signal_mode="live", live_symbols=[SYMBOL],
            )
            schedule = config["sessions"]["2026-12-15"]
            schedule["exit_after"] = "15:05"
            controller = self.make_controller(
                Path(folder), config, clock=clock, cache=FakeCache(minute=[]),
                broker_quotes=Mock(), live_market_data=provider,
            )
            controller.background_live_scans = True
            try:
                controller.start()
                wait_for(lambda: (read_report(controller.report) or {}).get("state", {}).get("positions"))
                self.assertTrue(rendering.wait(3))
                provider.quotes = lambda *_: []
                clock.set(datetime(2026, 12, 15, 15, 4, 30, tzinfo=IST))
                wait_for(lambda: controller.status()["system_health"]["positions_awaiting_quotes"])
                self.assertEqual([row["side"] for row in read_report(controller.report)["fills"]], ["BUY"])
                clock.set(datetime(2026, 12, 15, 15, 4, 40, tzinfo=IST))
                provider.quotes = original_quotes
                report = wait_for(lambda: (
                    (current := read_report(controller.report))
                    and len(current["fills"]) == 2 and current
                ))
                self.assertEqual(datetime.fromisoformat(report["fills"][-1]["at"]), clock())
                self.assertEqual(report["fills"][-1]["side"], "SELL")
                self.assertEqual(controller.status()["system_health"]["cutoff_at"][-14:], "15:05:00+05:30")
                self.assertFalse(release.is_set())
                self.assertIn("quote_timestamp", report["fills"][-1])
            finally:
                release.set()
                controller.close()

    def test_restart_near_cutoff_preserves_open_position_until_fresh_quote(self):
        with tempfile.TemporaryDirectory() as folder:
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            provider = FakeLiveProvider(clock)
            config = strategy_config(data_label="external", signal_mode="live", live_symbols=[SYMBOL])
            config["sessions"]["2026-12-15"]["exit_after"] = "15:05"

            def instance():
                controller = self.make_controller(Path(folder), config, clock=clock, live_market_data=provider)
                controller.background_live_scans = True
                return controller

            first = instance()
            try:
                first.start()
                wait_for(lambda: (read_report(first.report) or {}).get("state", {}).get("positions"))
            finally:
                first.close()
            original = provider.quotes
            provider.quotes = lambda *_: []
            clock.set(datetime(2026, 12, 15, 15, 4, 31, tzinfo=IST))
            second = instance()
            try:
                second.start()
                wait_for(lambda: second.status()["system_health"]["positions_awaiting_quotes"])
                self.assertEqual(len(read_report(second.report)["fills"]), 1)
                clock.set(datetime(2026, 12, 15, 15, 4, 50, tzinfo=IST))
                provider.quotes = original
                report = wait_for(lambda: (r := read_report(second.report)) and len(r["fills"]) == 2 and r)
                self.assertEqual([f["side"] for f in report["fills"]], ["BUY", "SELL"])
                self.assertEqual(datetime.fromisoformat(report["fills"][-1]["at"]), clock())
            finally:
                second.close()

    def test_stream_disconnect_keeps_position_until_fresh_recovery(self):
        from threading import Event

        from backend.market_data.streaming import QuoteCache

        with tempfile.TemporaryDirectory() as folder:
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            provider = FakeLiveProvider(clock)

            class OfflineStream:
                def __init__(self):
                    self.cache = QuoteCache([SYMBOL], 5, now=clock)
                    self.changed = Event()

                def start(self):
                    self.changed.set()

                def close(self):
                    self.cache.invalidate()

                def quotes(self, symbols, instruments):
                    return self.cache.snapshot(symbols)

                def health(self):
                    return self.cache.health()

            stream = OfflineStream()
            initial = provider.quotes([SYMBOL], {})[0]
            self.assertTrue(stream.cache.publish(initial, 0))
            config = strategy_config(
                data_label="external", signal_mode="live", live_symbols=[SYMBOL],
            )
            controller = self.make_controller(
                Path(folder), config, clock=clock, cache=FakeCache(minute=[]),
                broker_quotes=Mock(), live_market_data=provider,
            )
            controller.market_stream = stream
            try:
                controller.start()
                wait_for(lambda: (read_report(controller.report) or {}).get("state", {}).get("positions"))
                provider.quotes = lambda *_: []
                stream.cache.invalidate()
                stream.changed.set()
                wait_for(lambda: controller.status()["system_health"]["positions_awaiting_quotes"] == [SYMBOL])
                self.assertEqual([row["side"] for row in read_report(controller.report)["fills"]], ["BUY"])
                clock.set(clock() + timedelta(seconds=7))
                generation = stream.cache.invalidate()
                recovered = {
                    **initial, "timestamp": clock().isoformat(), "bid": "20.00", "ask": "20.01",
                }
                self.assertTrue(stream.cache.publish(recovered, generation))
                report = wait_for(lambda: (
                    (current := read_report(controller.report))
                    and len(current["fills"]) == 2 and current
                ))
                self.assertEqual([row["side"] for row in report["fills"]], ["BUY", "SELL"])
                self.assertEqual(datetime.fromisoformat(report["fills"][-1]["at"]), clock())
            finally:
                controller.close()

    def test_live_rescan_failure_still_allows_target_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            provider = FakeLiveProvider(clock)
            config = strategy_config(
                data_label="external", signal_mode="live", live_symbols=[SYMBOL],
            )
            controller = self.make_controller(
                Path(folder), config, clock=clock, cache=FakeCache(minute=[]),
                broker_quotes=Mock(), live_market_data=provider,
            )
            original_scan = PaperStrategySession.run_scan

            def scan(session, **kwargs):
                if clock().minute > 0:
                    raise RuntimeError("Synthetic rescan failure")
                return original_scan(session, **kwargs)

            with patch.object(PaperStrategySession, "run_scan", scan):
                try:
                    controller.start()
                    wait_for(lambda: (read_report(controller.report) or {}).get("state", {}).get("positions"))
                    clock.set(datetime(2026, 12, 15, 10, 2, tzinfo=IST))
                    provider.quote_bid, provider.quote_ask = "20.00", "20.01"
                    report = wait_for(lambda: (
                        (current := read_report(controller.report))
                        and any(row["side"] == "SELL" for row in current["fills"])
                        and current
                    ))
                    self.assertEqual([row["side"] for row in report["fills"]], ["BUY", "SELL"])
                    self.assertTrue(any("Synthetic rescan failure" in event["detail"]
                                        for event in report["events"]))
                finally:
                    controller.close()

    def test_live_hold_only_reports_entry_and_exit_unverified(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            short = minute_candles(trade_date=date(2026, 12, 15))[:5]
            provider = FakeLiveProvider(clock, bars=short)
            broker = Mock()
            config = strategy_config(
                data_label="external", signal_mode="live",
                live_symbols=[SYMBOL],
                strategies=("opening_range", "momentum", "vwap"),
            )
            controller = self.make_controller(
                root, config, clock=clock, cache=FakeCache(minute=[]),
                broker_quotes=broker, live_market_data=provider,
            )
            try:
                controller.start()
                report = wait_for(lambda: (
                    (r := read_report(controller.report))
                    and r["strategy"].get("scan")
                    and r["strategy"]["scan"]["evaluated_count"] == 1 and r
                ), message="Live HOLD scan was not recorded")
                assert_paper_report_schema(self, report)
                broker.assert_not_called()
                self.assertEqual(provider.quote_calls, [])
                candidate = report["strategy"]["scan"]["candidates"][0]
                self.assertEqual(candidate["signals"] and
                                 {item["side"] for item in candidate["signals"]}, {"HOLD"})
                verification = report["strategy"]["verification"]
                self.assertEqual(verification["strategies"]["opening_range"]["signal"],
                                 "verified")
                for name in ("opening_range", "momentum", "vwap"):
                    state = verification["strategies"][name]
                    self.assertEqual(state["actionable_signal"], "unverified")
                    self.assertEqual(state["entry"], "unverified")
                    self.assertEqual(state["exit"], "unverified")
                    self.assertIn("No BUY/SELL signal occurred", state["detail"])
                self.assertEqual(verification["summary"]["entry_verified"], [])
                self.assertEqual(verification["summary"]["exit_verified"], [])
                self.assertFalse(
                    verification["summary"]["all_strategies_entry_exit_verified"]
                )
                self.assertEqual(report["fills"], [])
                self.assertEqual(report["state"]["positions"], {})
            finally:
                controller.stop()
                controller.close()

    def test_live_provider_failure_and_no_bars_leave_validation_incomplete(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            provider = FakeLiveProvider(clock, bars=RuntimeError("rate limited"))
            broker = Mock()
            config = strategy_config(
                data_label="external", signal_mode="live",
                live_symbols=[SYMBOL], strategies=("opening_range",),
            )
            controller = self.make_controller(
                root, config, clock=clock, cache=FakeCache(minute=[]),
                broker_quotes=broker, live_market_data=provider,
            )
            try:
                controller.start()
                report = wait_for(lambda: (
                    (r := read_report(controller.report))
                    and r["strategy"].get("scan")
                    and r["strategy"]["scan"]["evaluated_count"] == 1 and r
                ), message="Live provider failure scan was not recorded")
                assert_paper_report_schema(self, report)
                candidate = report["strategy"]["scan"]["candidates"][0]
                self.assertEqual(candidate["signals"], [])
                self.assertIn("Live market data unavailable",
                              candidate["rejection_reason"])
                state = report["strategy"]["verification"]["strategies"]["opening_range"]
                self.assertEqual(state["signal"], "unverified")
                self.assertEqual(state["entry"], "unverified")
                self.assertEqual(state["exit"], "unverified")
                self.assertIn("rate limited",
                              report["strategy"]["verification"]["market_data"]["symbols"][SYMBOL]["error"])
                broker.assert_not_called()
                self.assertEqual(provider.quote_calls, [])

                clock.set(datetime(2026, 12, 15, 15, 16, tzinfo=IST))
                wait_for(lambda: controller.status()["state"] == "incomplete",
                         message="No-bars live session did not finish incomplete")
                final = read_report(controller.report)
                self.assertIn("No live minute bars were observed",
                              final["state"]["session_outcome"]["detail"])
            finally:
                controller.stop()
                controller.close()


class DashboardPaperStrategyTests(unittest.TestCase):
    def test_save_validates_strategy_and_keeps_legacy_manual_controller(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            settings = Journal(root / "settings.sqlite3")
            paper = DashboardPaper(
                root / "paper", settings, Mock(),
                cache_factory=lambda: FakeCache(),
                instruments=instruments_fixture(),
                now_fn=clock, poll_seconds=0.05,
            )
            self.assertIsNone(paper.config)
            config = strategy_config()
            saved = paper.save(config)
            self.assertEqual(saved, config)
            self.assertIsInstance(paper.controller, StrategyPaperSessionController)
            self.assertTrue(paper.controller.config.is_file())

            bad = dict(config, strategy={
                "enabled": True, "strategies": ["bogus"], "max_concurrent_positions": 1,
            })
            with self.assertRaises(ValueError):
                paper.save(bad)
            bad_extra = dict(config, strategy={"enabled": True, "extra": 1})
            with self.assertRaises(ValueError):
                paper.save(bad_extra)
            self.assertEqual(paper.config, config)

            restored = DashboardPaper(
                root / "paper", settings, Mock(),
                cache_factory=lambda: FakeCache(),
                instruments=instruments_fixture(), now_fn=clock, poll_seconds=0.05,
            )
            self.assertEqual(restored.config, config)
            self.assertIsInstance(restored.controller, StrategyPaperSessionController)

            legacy_config = strategy_config(
                rules={"DEMO": {"buy_limit": 20, "stop": 19, "target": 22}},
            )
            legacy_config.pop("strategy")
            paper.save(legacy_config)
            self.assertIsInstance(paper.controller, PaperSession)
            paper.controller.close()

            disabled = strategy_config(
                rules={"DEMO": {"buy_limit": 20, "stop": 19, "target": 22}},
                strategy={"enabled": False, "strategies": ["momentum"],
                          "max_concurrent_positions": 1},
            )
            paper.save(disabled)
            self.assertIsInstance(paper.controller, PaperSession)
            paper.controller.close()

    def test_save_is_rejected_while_strategy_session_is_running(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            settings = Journal(root / "settings.sqlite3")
            paper = DashboardPaper(
                root / "paper", settings, Mock(),
                cache_factory=lambda: FakeCache(),
                instruments=instruments_fixture(),
                now_fn=clock, poll_seconds=0.05,
            )
            config = strategy_config()
            paper.save(config)
            try:
                self.assertEqual(paper.action("start")["state"], "running")
                changed = dict(config, starting_cash_inr=6000)
                with self.assertRaisesRegex(SessionConflict, "Stop the paper session"):
                    paper.save(changed)
                self.assertEqual(paper.config, config)
                self.assertEqual(paper.action("stop")["state"], "stopping")
                wait_for(lambda: paper.controller.status()["state"] == "stopped")
            finally:
                paper.controller.close()

    def test_save_accepts_live_mode_and_validates_watchlist_bounds(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            settings = Journal(root / "settings.sqlite3")
            paper = DashboardPaper(
                root / "paper", settings, Mock(),
                cache_factory=lambda: FakeCache(minute=[]),
                instruments=instruments_fixture(),
                now_fn=clock, poll_seconds=0.05,
            )
            live_config = strategy_config(
                data_label="external", signal_mode="live",
                live_symbols=[SYMBOL, "OTHER-EQ"],
                strategies=("opening_range", "momentum", "vwap"),
            )
            saved = paper.save(live_config)
            self.assertEqual(saved, live_config)
            self.assertIsInstance(paper.controller, StrategyPaperSessionController)
            stored = json.loads(paper.controller.config.read_bytes())
            self.assertEqual(stored["strategy"]["signal_mode"], "live")
            self.assertEqual(stored["strategy"]["live_symbols"], [SYMBOL, "OTHER-EQ"])
            paper.controller.close()

            bad_too_many = strategy_config(
                signal_mode="live",
                live_symbols=[f"SYM{i}-EQ" for i in range(21)],
            )
            with self.assertRaisesRegex(ValueError, "at most 20"):
                paper.save(bad_too_many)
            bad_historical = strategy_config(
                signal_mode="historical", live_symbols=[SYMBOL],
            )
            with self.assertRaisesRegex(ValueError, "requires strategy.signal_mode"):
                paper.save(bad_historical)
            bad_duplicate = strategy_config(
                signal_mode="live", live_symbols=[SYMBOL, SYMBOL],
            )
            with self.assertRaisesRegex(ValueError, "Duplicate live symbol"):
                paper.save(bad_duplicate)
            self.assertEqual(paper.config, live_config)

    def test_validate_strategy_config_rejects_disabled_empty_lists(self):
        with self.assertRaises(ValueError):
            validate_strategy_config({"enabled": True, "strategies": []})


class StrategyApiTests(unittest.TestCase):
    def test_strategy_setup_start_report_controls_and_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            settings = Journal(root / "settings.sqlite3")
            paper = DashboardPaper(
                root / "paper", settings, Mock(),
                cache_factory=lambda: FakeCache(),
                instruments=instruments_fixture(),
                now_fn=clock, poll_seconds=0.05,
            )
            broker = Mock()
            broker.close.return_value = None
            dashboard_headers = {
                "X-Night-Trader-Dashboard": "1",
                "Origin": "http://localhost",
            }
            control_headers = {
                "X-Paper-Control": "1",
                "Origin": "http://localhost",
            }
            with patch("report_api.CONTROL_ROOT", root / "paper"), \
                    patch("report_api.DashboardPaper", return_value=paper), \
                    patch("report_api.DashboardKotak", return_value=broker), \
                    patch.dict(os.environ, NIGHT_TRADER_ENABLE_LIVE_TEST=""), \
                    TestClient(app_factory(), base_url="http://localhost",
                               client=("127.0.0.1", 40000)) as client:
                self.assertEqual(client.get("/api/dashboard/paper").status_code, 403)
                settings_response = client.get(
                    "/api/dashboard/paper", headers=dashboard_headers,
                )
                self.assertEqual(settings_response.status_code, 200)
                self.assertIsNone(settings_response.json()["config"])

                report_response = client.get("/api/report")
                self.assertEqual(report_response.status_code, 503)

                foreign = dict(dashboard_headers, Origin="http://localhost:9000")
                config = strategy_config()
                self.assertEqual(client.post(
                    "/api/dashboard/paper", json=config, headers=foreign,
                ).status_code, 403)
                invalid = dict(config, strategy={
                    "enabled": True, "strategies": [], "max_concurrent_positions": 1,
                })
                self.assertEqual(client.post(
                    "/api/dashboard/paper", json=invalid, headers=dashboard_headers,
                ).status_code, 422)
                self.assertIsNone(paper.controller)

                saved = client.post(
                    "/api/dashboard/paper", json=config, headers=dashboard_headers,
                )
                self.assertEqual(saved.status_code, 200, saved.text)
                self.assertEqual(saved.json()["strategy"], config["strategy"])
                self.assertIsInstance(paper.controller, StrategyPaperSessionController)

                idle = client.get("/api/session")
                self.assertEqual(idle.status_code, 200)
                self.assertEqual(idle.json()["state"], "idle")
                self.assertTrue(idle.json()["enabled"])
                self.assertEqual(idle.json()["capital"]["allocated"], 500000)

                self.assertEqual(client.post("/api/session/start").status_code, 403)
                started = client.post("/api/session/start", headers=control_headers)
                self.assertEqual(started.status_code, 200, started.text)
                self.assertEqual(started.json()["state"], "running")

                def scanned():
                    status = client.get("/api/session").json()
                    scan = (status.get("strategy") or {}).get("scan")
                    return status if scan and scan.get("evaluated_count") == 1 else None

                status = wait_for(scanned)
                self.assertEqual(status["strategy"]["signal_as_of"], "2026-12-03")
                self.assertEqual(status["strategy"]["strategies"], ["opening_range"])

                report_response = client.get("/api/report")
                self.assertEqual(report_response.status_code, 200)
                self.assertEqual(report_response.headers["cache-control"], "no-store")
                report = report_response.json()
                assert_paper_report_schema(self, report)
                self.assertEqual(report["mode"], "PAPER ONLY")
                self.assertEqual(report["data_label"], "synthetic")
                self.assertEqual(report["strategy"]["signal_date"], "2026-12-03")
                self.assertEqual(report["strategy"]["session_date"], "2026-12-15")
                self.assertEqual(report["strategy"]["scan"]["universe_size"], 1)
                self.assertIsNotNone(report["strategy"]["scan"]["candidates"][0]["selection_reason"])

                wait_for(lambda: any(
                    fill["side"] == "BUY"
                    for fill in (client.get("/api/report").json()).get("fills", [])
                ), message="Strategy session did not enter a paper trade")

                paused = client.post("/api/session/pause", headers=control_headers)
                self.assertEqual(paused.status_code, 200)
                self.assertTrue(paused.json()["paused"])
                resumed = client.post("/api/session/resume", headers=control_headers)
                self.assertEqual(resumed.status_code, 200)
                self.assertFalse(resumed.json()["paused"])

                changed = dict(config, starting_cash_inr=7000)
                self.assertEqual(client.post(
                    "/api/dashboard/paper", json=changed, headers=dashboard_headers,
                ).status_code, 409)

                stopped = client.post("/api/session/stop", headers=control_headers)
                self.assertEqual(stopped.status_code, 200)
                self.assertEqual(stopped.json()["state"], "stopping")
                wait_for(lambda: client.get("/api/session").json()["state"] == "stopped")
                final_response = client.get("/api/report")
                self.assertEqual(final_response.status_code, 200)
                final = final_response.json()
                assert_paper_report_schema(self, final)
                self.assertEqual(final["state"]["session_outcome"]["status"], "incomplete")
                self.assertIn("stopped before the configured close",
                              final["state"]["session_outcome"]["detail"])
                self.assertIn(SYMBOL, final["state"]["positions"])
                position = final["state"]["positions"][SYMBOL]
                self.assertTrue(safe_int(position["qty"]))
                self.assertTrue(safe_int(position["cost"]))
                self.assertTrue(any(
                    event["kind"] == "STRATEGY" and "Session incomplete" in event["detail"]
                    for event in final["events"]
                ))
                self.assertEqual(final["strategy"]["performance"]["open_positions"], 1)
                self.assertNotIn("123456", final_response.text)
            broker.close.assert_called()


def app_factory():
    from report_api import app
    return app


if __name__ == "__main__":
    unittest.main()
