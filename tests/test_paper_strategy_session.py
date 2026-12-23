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
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from dashboard_backend import DashboardPaper
from live_execution import IST, Journal
from night_trader import ROOT
from paper_session import PaperSession, SessionConflict
from paper_strategy_bridge import validate_strategy_config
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
    **overrides,
) -> dict:
    config = json.loads((ROOT / "config.example.json").read_bytes())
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
        "strategy": {
            "enabled": True,
            "strategies": list(strategies),
            "max_concurrent_positions": 1,
        },
    })
    config.update(overrides)
    return config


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
                        cache=None, broker_quotes=None) -> StrategyPaperSessionController:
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
