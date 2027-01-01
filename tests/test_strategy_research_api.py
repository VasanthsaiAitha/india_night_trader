"""HTTP API tests for the Strategy Research routes.

Every test uses the real FastAPI app with a temporary PAPER workspace, mocked
broker object, synthetic candles and a controllable clock. No broker network
request, credentials or real order route is exercised.
"""

from __future__ import annotations

import csv
import html
import io
import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend.api.dashboard import DashboardPaper
from backend.persistence.research_journal import ResearchJournal
from backend.research.service import ResearchService
from live_execution import IST, Journal
from report_api import app
from tests.test_paper_strategy_bridge import FakeCache, instruments_fixture
from tests.test_paper_strategy_session import (
    MutableClock,
    read_report,
    strategy_config,
    wait_for,
)

DASH = {"X-Night-Trader-Dashboard": "1", "Origin": "http://localhost"}
CONTROL = {"X-Paper-Control": "1", "Origin": "http://localhost"}
JSON_HEADERS = dict(DASH, **{"Content-Type": "application/json"})
STRATEGIES = ("opening_range", "momentum", "vwap")


class StrategyResearchApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.journal_path = self.root / "research" / "research.sqlite3"
        self.settings_path = self.root / "settings.sqlite3"
        self.journal = ResearchJournal(self.journal_path)
        self.clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))

    # ----------------------------------------------------------- fixtures
    def make_paper(self, journal=None):
        journal = journal or self.journal
        return DashboardPaper(
            self.root / "paper",
            Journal(self.settings_path),
            Mock(),
            cache_factory=lambda: FakeCache(),
            instruments=instruments_fixture(),
            now_fn=self.clock,
            poll_seconds=0.05,
            research_journal=journal,
        )

    @contextmanager
    def client(self, *, paper=None, journal=None):
        journal = journal or self.journal
        paper = paper or self.make_paper(journal=journal)
        broker = Mock()
        broker.close.return_value = None
        env = {
            "NIGHT_TRADER_ENABLE_LIVE_TEST": "",
            "NIGHT_TRADER_SESSION_CONFIG": "",
            "NIGHT_TRADER_SESSION_FEED": "",
            "NIGHT_TRADER_SESSION_OUTPUT": "",
        }
        with patch("report_api.CONTROL_ROOT", self.root / "control"), \
                patch("report_api.DashboardPaper", return_value=paper), \
                patch("report_api.ResearchJournal", return_value=journal), \
                patch("report_api.DashboardKotak", return_value=broker), \
                patch.dict(os.environ, env):
            with TestClient(
                app, base_url="http://localhost", client=("127.0.0.1", 40000)
            ) as client:
                yield client, paper, broker

    def independent_config(self):
        config = strategy_config(
            strategies=STRATEGIES,
            sessions={
                "2026-12-15": {
                    "open": "09:15",
                    "entries_until": "14:30",
                    "exit_after": "15:00",
                    "close": "15:06",
                }
            },
        )
        config["strategy"]["evaluation_mode"] = "independent"
        return config

    def save_setup(self, client, config):
        response = client.post("/api/dashboard/paper", json=config, headers=DASH)
        self.assertEqual(response.status_code, 200, response.text)
        return response

    # ----------------------------------------------------------- auth/empty
    def test_auth_empty_reads_missing_resources_and_route_inventory(self):
        with self.client() as (client, _paper, broker):
            # Missing dashboard header is forbidden on every research route.
            self.assertEqual(client.get("/api/strategy-research/config").status_code, 403)
            self.assertEqual(client.get("/api/strategy-research/sessions").status_code, 403)
            shadow_path = "/api/strategy-research/entry-validation-shadow"
            self.assertEqual(client.get(shadow_path).status_code, 403)
            shadow = client.get(shadow_path, headers=DASH)
            self.assertEqual(shadow.status_code, 200)
            self.assertEqual(shadow.headers["cache-control"], "no-store")
            self.assertFalse(shadow.json()["capture_available"])
            self.assertEqual(shadow.json()["daily"], {})
            self.assertEqual(client.get(shadow_path + "?session_id=missing", headers=DASH).status_code, 404)
            self.assertEqual(
                client.get(
                    "/api/strategy-research/config",
                    headers={"X-Night-Trader-Dashboard": "0"},
                ).status_code,
                403,
            )
            foreign_get = dict(DASH, Origin="http://evil.example")
            self.assertEqual(
                client.get("/api/strategy-research/config", headers=foreign_get).status_code,
                403,
            )

            config_response = client.get("/api/strategy-research/config", headers=DASH)
            self.assertEqual(config_response.status_code, 200, config_response.text)
            self.assertEqual(config_response.headers.get("cache-control"), "no-store")
            config = config_response.json()
            self.assertFalse(config["saved"])
            self.assertEqual(config["source"], "defaults")
            self.assertEqual(config["evaluation_mode"], "shared")
            self.assertEqual(config["default_evaluation_mode"], "shared")
            self.assertEqual(
                set(config["available_evaluation_modes"]), {"shared", "independent"}
            )
            self.assertEqual(config["strategies"], list(STRATEGIES))
            self.assertEqual(set(config["portfolios"]), set(STRATEGIES))
            self.assertFalse(config["portfolios_active"])
            self.assertTrue(config["paper_only"])
            self.assertFalse(config["live_auto_enabled"])
            self.assertTrue(config["disclosures"])
            defaults = config["defaults"]
            self.assertEqual(defaults["starting_capital_inr"], 100000.0)
            self.assertEqual(defaults["max_position_inr"], 25000.0)
            self.assertEqual(defaults["risk_per_entry_inr"], 1000.0)
            self.assertEqual(defaults["daily_loss_inr"], 2000.0)
            self.assertEqual(defaults["max_entries_per_day"], 5)
            self.assertEqual(defaults["max_concurrent_positions"], 2)
            for name in STRATEGIES:
                portfolio = config["portfolios"][name]
                self.assertEqual(portfolio["strategy"], name)
                self.assertEqual(portfolio["starting_capital_inr"], 100000.0)
                self.assertEqual(portfolio["max_entries_per_day"], 5)
                self.assertEqual(portfolio["max_concurrent_positions"], 2)
                self.assertEqual(portfolio["source"], "independent_default")

            # Empty journal reads are explicit and never fabricate data.
            empty_paths = {
                "/api/strategy-research/status": None,
                "/api/strategy-research/portfolios": "portfolios",
                "/api/strategy-research/metrics": "metrics",
                "/api/strategy-research/comparison": "comparison_status",
                "/api/strategy-research/equity-history": "portfolios",
                "/api/strategy-research/trades": "trades",
                "/api/strategy-research/signals": "signals",
                "/api/strategy-research/rejections": "rejections",
                "/api/strategy-research/sessions": "sessions",
                "/api/strategy-research/market-data": "symbols",
                "/api/strategy-research/reports": "exports",
            }
            for path, key in empty_paths.items():
                response = client.get(path, headers=DASH)
                self.assertEqual(response.status_code, 200, (path, response.text))
                self.assertEqual(response.headers.get("cache-control"), "no-store")
                body = response.json()
                if path.endswith("/status"):
                    self.assertEqual(body["state"], "idle")
                    self.assertFalse(body["live"])
                    self.assertEqual(body["evaluation_mode"], "shared")
                    self.assertEqual(len(body["portfolios"]), 3)
                    self.assertEqual(
                        {item["source"] for item in body["portfolios"]},
                        {"configuration"},
                    )
                elif path.endswith("/portfolios"):
                    self.assertEqual(body["count"], 0)
                    self.assertEqual(body["portfolios"], [])
                elif path.endswith("/metrics"):
                    self.assertEqual(body["metrics"], {})
                    self.assertIsNone(body["session_id"])
                    self.assertEqual(body["accounting"], "decimal_paise")
                elif path.endswith("/comparison"):
                    self.assertEqual(body["comparison_status"], "no_portfolios")
                    self.assertEqual(body["ranking"], [])
                    self.assertTrue(body["ranking_withheld"])
                elif path.endswith("/equity-history"):
                    self.assertEqual(body["portfolios"], {})
                elif path.endswith("/rejections"):
                    self.assertEqual(body["total"], 0)
                    self.assertEqual(body["by_category"], {})
                elif path.endswith("/market-data"):
                    self.assertEqual(body["counts"]["symbols"], 0)
                    self.assertEqual(body["counts"]["with_bars"], 0)
                    self.assertFalse(body["counts"]["holdout_touched"])
                else:
                    self.assertIn(key, body)
                    if isinstance(body[key], list):
                        self.assertEqual(body[key], [])

            for path in (
                "/api/strategy-research/sessions/missing",
                "/api/strategy-research/portfolios/opening_range",
                "/api/strategy-research/portfolios?session_id=missing",
                "/api/strategy-research/metrics?session_id=missing",
                "/api/strategy-research/comparison?session_id=missing",
                "/api/strategy-research/equity-history?session_id=missing",
                "/api/strategy-research/trades/missing/explain",
                "/api/strategy-research/reports/missing",
                "/api/strategy-research/reports/missing/download/json",
            ):
                response = client.get(path, headers=DASH)
                self.assertEqual(response.status_code, 404, (path, response.text))

            # Query constraints are validated by FastAPI.
            for path in (
                "/api/strategy-research/trades?limit=0",
                "/api/strategy-research/trades?limit=5001",
                "/api/strategy-research/signals?limit=0",
                "/api/strategy-research/rejections?limit=5001",
                "/api/strategy-research/sessions?limit=0",
                "/api/strategy-research/sessions?limit=1001",
                "/api/strategy-research/trades?session_id=" + ("a" * 161),
            ):
                self.assertEqual(client.get(path, headers=DASH).status_code, 422, path)

            # Unsupported HTTP method and nonexistent broker/order-like routes.
            self.assertEqual(
                client.put("/api/strategy-research/config", headers=DASH).status_code,
                405,
            )
            self.assertEqual(
                client.post(
                    "/api/strategy-research/orders", json={}, headers=JSON_HEADERS
                ).status_code,
                404,
            )

            # Route inventory: GET reads plus the two supervised PAPER POSTs only.
            openapi_paths = app.openapi()["paths"]
            research_routes = {}
            for path, methods in openapi_paths.items():
                if path.startswith("/api/strategy-research"):
                    self.assertNotIn("order", path.lower())
                    self.assertNotIn("broker", path.lower())
                    research_routes[path] = {method.upper() for method in methods}
            self.assertTrue(research_routes)
            self.assertEqual(research_routes["/api/strategy-research/config"], {"GET", "POST"})
            self.assertEqual(
                research_routes["/api/strategy-research/reports/export"], {"POST"}
            )
            post_routes = {
                path for path, methods in research_routes.items() if "POST" in methods
            }
            self.assertEqual(
                post_routes,
                {
                    "/api/strategy-research/config",
                    "/api/strategy-research/reports/export",
                },
            )
            for path, methods in research_routes.items():
                self.assertTrue(methods <= {"GET", "POST"}, (path, methods))

            # The mocked Kotak service is never asked to place or modify orders.
            broker.place_order.assert_not_called()
            broker.modify_order.assert_not_called()
            broker.cancel_order.assert_not_called()

    # ----------------------------------------------------------- config
    def test_config_validation_updates_and_shared_mode_compatibility(self):
        with self.client() as (client, _paper, _broker):
            # Updating before a paper setup is saved conflicts.
            response = client.post(
                "/api/strategy-research/config", json={"enabled": True}, headers=DASH
            )
            self.assertEqual(response.status_code, 409, response.text)

            # Origin and header enforcement for the POST route.
            self.assertEqual(
                client.post(
                    "/api/strategy-research/config",
                    json={"enabled": True},
                    headers=dict(DASH, Origin="http://evil.example"),
                ).status_code,
                403,
            )
            self.assertEqual(
                client.post(
                    "/api/strategy-research/config",
                    json={"enabled": True},
                    headers={"X-Night-Trader-Dashboard": "1"},
                ).status_code,
                403,
            )

            # Malformed or unsupported payloads.
            valid = {"enabled": True, "evaluation_mode": "independent"}
            for payload in (
                {"unknown_field": 1},
                {"enabled": True, "evaluation_mode": "live"},
                {"enabled": True, "portfolios": {"opening_range": {"starting_capital_inr": True}}},
                {"enabled": True, "portfolios": {"opening_range": {"starting_capital_inr": -100}}},
                {"enabled": True, "portfolios": {"opening_range": {"max_entries_per_day": 0}}},
                {"enabled": True, "portfolios": {"opening_range": {"unknown": 1}}},
            ):
                response = client.post(
                    "/api/strategy-research/config", json=payload, headers=JSON_HEADERS
                )
                self.assertEqual(response.status_code, 422, (payload, response.text))

            response = client.post(
                "/api/strategy-research/config", content=b"x", headers=DASH
            )
            self.assertEqual(response.status_code, 415, response.text)
            response = client.post(
                "/api/strategy-research/config",
                content="{not-json",
                headers=JSON_HEADERS,
            )
            self.assertEqual(response.status_code, 422, response.text)
            oversized = json.dumps({"enabled": True, "pad": "x" * 70000})
            response = client.post(
                "/api/strategy-research/config",
                content=oversized,
                headers=JSON_HEADERS,
            )
            self.assertEqual(response.status_code, 413, response.text)
            self.assertEqual(
                client.post(
                    "/api/strategy-research/config",
                    json=["not", "an", "object"],
                    headers=JSON_HEADERS,
                ).status_code,
                422,
            )

            # Shared mode remains the default and can still be saved here.
            shared = strategy_config(strategies=STRATEGIES)
            shared["strategy"]["evaluation_mode"] = "shared"
            self.save_setup(client, shared)
            config = client.get("/api/strategy-research/config", headers=DASH).json()
            self.assertTrue(config["saved"])
            self.assertEqual(config["source"], "dashboard_setup")
            self.assertEqual(config["evaluation_mode"], "shared")
            self.assertFalse(config["portfolios_active"])
            self.assertEqual(config["portfolio_overrides"], {})
            self.assertEqual(config["portfolios"]["momentum"]["starting_capital_inr"], 100000.0)

            # Save an independent setup through the existing dashboard PAPER route.
            self.save_setup(client, self.independent_config())
            config = client.get("/api/strategy-research/config", headers=DASH).json()
            self.assertEqual(config["evaluation_mode"], "independent")
            self.assertTrue(config["portfolios_active"])
            self.assertEqual(set(config["portfolios"]), set(STRATEGIES))

            # Update only strategy configuration via the research endpoint.
            update = {
                "enabled": True,
                "strategies": list(STRATEGIES),
                "evaluation_mode": "independent",
                "signal_mode": "historical",
                "portfolios": {
                    "momentum": {"starting_capital_inr": 120000},
                    "vwap": {"max_entries_per_day": 3, "risk_per_entry_inr": 500},
                },
            }
            response = client.post(
                "/api/strategy-research/config", json=update, headers=DASH
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers.get("cache-control"), "no-store")
            updated = response.json()
            self.assertEqual(updated["portfolios"]["momentum"]["starting_capital_inr"], 120000.0)
            self.assertEqual(
                updated["portfolios"]["momentum"]["max_entries_per_day"], 5
            )
            self.assertEqual(updated["portfolios"]["vwap"]["max_entries_per_day"], 3)
            self.assertEqual(updated["portfolios"]["vwap"]["risk_per_entry_inr"], 500.0)
            self.assertEqual(
                updated["portfolios"]["opening_range"]["starting_capital_inr"], 100000.0
            )
            self.assertEqual(set(updated["portfolio_overrides"]), {"momentum", "vwap"})
            self.assertTrue(updated["portfolios_active"])

            # Invalid updates leave the saved configuration untouched.
            self.assertEqual(
                client.post(
                    "/api/strategy-research/config",
                    json={
                        "enabled": True,
                        "portfolios": {"unknown_strategy": {"starting_capital_inr": 100}},
                    },
                    headers=DASH,
                ).status_code,
                422,
            )
            config = client.get("/api/strategy-research/config", headers=DASH).json()
            self.assertEqual(config["portfolios"]["momentum"]["starting_capital_inr"], 120000.0)

            # Switching back to shared mode drops independent overrides and
            # never retroactively applies portfolio pooling/overrides.
            response = client.post(
                "/api/strategy-research/config",
                json={
                    "evaluation_mode": "shared",
                    "portfolios": {"momentum": {"starting_capital_inr": 120000}},
                },
                headers=DASH,
            )
            self.assertEqual(response.status_code, 200, response.text)
            shared_again = response.json()
            self.assertEqual(shared_again["evaluation_mode"], "shared")
            self.assertFalse(shared_again["portfolios_active"])
            self.assertEqual(shared_again["portfolio_overrides"], {})
            self.assertEqual(
                shared_again["portfolios"]["momentum"]["starting_capital_inr"], 100000.0
            )

    # ----------------------------------------------------------- lifecycle
    def test_independent_session_lifecycle_reads_exports_and_restart(self):
        with self.client() as (client, paper, broker):
            self.save_setup(client, self.independent_config())
            update = {
                "enabled": True,
                "strategies": list(STRATEGIES),
                "evaluation_mode": "independent",
                "portfolios": {"momentum": {"starting_capital_inr": 120000}},
            }
            response = client.post(
                "/api/strategy-research/config", json=update, headers=DASH
            )
            self.assertEqual(response.status_code, 200, response.text)

            # Session start requires local control headers/origin.
            self.assertEqual(client.post("/api/session/start").status_code, 403)
            self.assertEqual(
                client.post(
                    "/api/session/start",
                    headers=dict(CONTROL, Origin="http://evil.example"),
                ).status_code,
                403,
            )
            response = client.post("/api/session/start", headers=CONTROL)
            self.assertEqual(response.status_code, 200, response.text)

            # Config cannot change while the session is running.
            self.assertEqual(
                client.post(
                    "/api/strategy-research/config",
                    json={"enabled": True},
                    headers=DASH,
                ).status_code,
                409,
            )
            status = client.get("/api/strategy-research/status", headers=DASH)
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json()["state"], "running")
            self.assertTrue(status.json()["live"])
            self.assertEqual(status.json()["evaluation_mode"], "independent")
            self.assertEqual(len(status.json()["portfolios"]), 3)

            def report_now():
                return read_report(paper.controller.report) or {}

            wait_for(lambda: bool(report_now().get("fills")), message="no fills recorded")
            time.sleep(0.2)
            self.clock.set(datetime(2026, 12, 15, 15, 5, 10, tzinfo=IST))
            wait_for(
                lambda: any(f.get("side") == "SELL" for f in report_now().get("fills", [])),
                message="no sells recorded",
            )
            self.clock.set(datetime(2026, 12, 15, 15, 6, 0, tzinfo=IST))
            wait_for(
                lambda: paper.controller.status()["state"] == "complete",
                message="session did not complete",
            )
            time.sleep(0.2)

            status = client.get("/api/strategy-research/status", headers=DASH)
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json()["state"], "complete")

            # Sessions list, detail, filters.
            sessions_response = client.get("/api/strategy-research/sessions", headers=DASH)
            self.assertEqual(sessions_response.status_code, 200, sessions_response.text)
            sessions = sessions_response.json()
            self.assertEqual(sessions["count"], 1)
            session = sessions["sessions"][0]
            sid = session["session_id"]
            self.assertEqual(session["classification"], "synthetic_paper")
            self.assertEqual(session["evaluation_mode"], "independent")
            self.assertEqual(session["signal_mode"], "historical")
            self.assertEqual(session["session_date"], "2026-12-15")
            self.assertEqual(session["completion_status"], "complete")
            self.assertTrue(session["is_complete"])
            self.assertFalse(session["is_incomplete"])
            self.assertTrue(session["is_synthetic"])
            self.assertFalse(session["is_live_paper"])
            self.assertEqual(session["strategies"], list(STRATEGIES))
            self.assertNotIn("report", session)

            detail = client.get(
                f"/api/strategy-research/sessions/{sid}?include_report=true", headers=DASH
            )
            self.assertEqual(detail.status_code, 200, detail.text)
            detail_body = detail.json()
            self.assertEqual(detail_body["session_id"], sid)
            self.assertEqual(detail_body["report"]["mode"], "PAPER ONLY")
            self.assertIsInstance(detail_body["report"]["state"]["last_health"], str)
            self.assertEqual(len(detail_body["report"]["strategy"]["portfolios"]), 3)
            self.assertEqual(len(detail_body["portfolios"]), 3)
            self.assertIn("equity", detail_body)
            self.assertIn("market_data", detail_body)
            self.assertIn("rejections_summary", detail_body)
            self.assertEqual(detail_body["market_data"]["counts"]["holdout_touched"], False)

            expectations = [
                ("classification=synthetic_paper", 1),
                ("classification=live_paper", 0),
                ("completion_status=complete", 1),
                ("completion_status=incomplete", 0),
                ("is_live_paper=false", 1),
                ("is_live_paper=true", 0),
                ("limit=1", 1),
            ]
            for query, expected in expectations:
                result = client.get(
                    f"/api/strategy-research/sessions?{query}", headers=DASH
                )
                self.assertEqual(result.status_code, 200, (query, result.text))
                self.assertEqual(result.json()["count"], expected, query)

            # Isolated portfolios.
            portfolios_response = client.get(
                "/api/strategy-research/portfolios", headers=DASH
            )
            self.assertEqual(portfolios_response.status_code, 200, portfolios_response.text)
            portfolios = portfolios_response.json()
            self.assertEqual(portfolios["session_id"], sid)
            self.assertEqual(portfolios["count"], 3)
            self.assertEqual(
                {item["strategy"] for item in portfolios["portfolios"]},
                set(STRATEGIES),
            )
            for item in portfolios["portfolios"]:
                self.assertEqual(item["portfolio"], item["strategy"])
                self.assertIn("metrics", item)
                self.assertGreaterEqual(item["starting_capital_paise"], 10000000)
                self.assertIn("unavailable_metrics", item["metrics"])
            momentum = next(
                item
                for item in portfolios["portfolios"]
                if item["strategy"] == "momentum"
            )
            self.assertEqual(momentum["starting_capital_paise"], 12000000)

            detail_portfolio = client.get(
                f"/api/strategy-research/portfolios/opening_range?session_id={sid}",
                headers=DASH,
            )
            self.assertEqual(detail_portfolio.status_code, 200, detail_portfolio.text)
            detail_portfolio_body = detail_portfolio.json()
            self.assertEqual(detail_portfolio_body["session_id"], sid)
            self.assertEqual(detail_portfolio_body["portfolio"]["strategy"], "opening_range")
            self.assertEqual(detail_portfolio_body["comparison_row"]["strategy"], "opening_range")
            self.assertIn("trades", detail_portfolio_body)
            self.assertIn("fills", detail_portfolio_body)
            self.assertIn("equity", detail_portfolio_body)
            self.assertTrue(detail_portfolio_body["disclosures"])
            self.assertEqual(
                client.get(
                    "/api/strategy-research/portfolios/unknown", headers=DASH
                ).status_code,
                404,
            )

            # Analytics and comparison without auto-promotion.
            metrics_response = client.get("/api/strategy-research/metrics", headers=DASH)
            self.assertEqual(metrics_response.status_code, 200, metrics_response.text)
            metrics_body = metrics_response.json()
            self.assertEqual(metrics_body["session_id"], sid)
            self.assertEqual(set(metrics_body["metrics"]), set(STRATEGIES))
            self.assertEqual(metrics_body["accounting"], "decimal_paise")
            self.assertTrue(metrics_body["notes"])
            for name, metrics in metrics_body["metrics"].items():
                self.assertIn("total_trades", metrics)
                self.assertIn("formulas", metrics)
                self.assertIn("unavailable_metrics", metrics)
                if metrics["total_trades"] == 0:
                    self.assertTrue(metrics["insufficient_evidence"])
                    self.assertIsNone(metrics["win_rate"])
                    self.assertIn("win_rate", metrics["unavailable_metrics"])
                else:
                    self.assertIn("net_pnl_paise", metrics)

            comparison_response = client.get(
                "/api/strategy-research/comparison", headers=DASH
            )
            self.assertEqual(comparison_response.status_code, 200, comparison_response.text)
            comparison = comparison_response.json()
            self.assertEqual(comparison["session_id"], sid)
            self.assertIn(
                comparison["comparison_status"],
                {
                    "sufficient_evidence",
                    "partial_insufficient_evidence",
                    "insufficient_evidence",
                },
            )
            self.assertEqual(
                {row["strategy"] for row in comparison["portfolios"]}, set(STRATEGIES)
            )
            self.assertFalse(comparison["auto_promoted"])
            self.assertEqual(comparison["promotion"], "research_only_not_promoted")
            self.assertIsInstance(comparison["ranking"], list)
            self.assertIsInstance(comparison["ranking_withheld"], bool)

            equity_response = client.get(
                "/api/strategy-research/equity-history", headers=DASH
            )
            self.assertEqual(equity_response.status_code, 200, equity_response.text)
            equity = equity_response.json()
            self.assertEqual(equity["session_id"], sid)
            self.assertEqual(set(equity["portfolios"]), set(STRATEGIES))
            for name, points in equity["portfolios"].items():
                self.assertTrue(points, name)
                for point in points:
                    self.assertIn("equity_paise", point)
                    self.assertIn("equity_inr", point)

            # Trades, filters and explanation transparency.
            trades_response = client.get(
                "/api/strategy-research/trades?limit=500", headers=DASH
            )
            self.assertEqual(trades_response.status_code, 200, trades_response.text)
            trades_body = trades_response.json()
            self.assertEqual(trades_body["session_id"], sid)
            self.assertGreaterEqual(trades_body["count"], 1)
            trade = trades_body["trades"][0]
            self.assertTrue(trade["trade_key"])
            self.assertIn("portfolio", trade)

            filtered = client.get(
                f"/api/strategy-research/trades?strategy={trade['strategy']}&symbol={trade['symbol']}",
                headers=DASH,
            ).json()
            self.assertGreaterEqual(filtered["count"], 1)
            self.assertTrue(all(row["strategy"] == trade["strategy"] for row in filtered["trades"]))
            self.assertTrue(all(row["symbol"] == trade["symbol"] for row in filtered["trades"]))
            by_reason = client.get(
                f"/api/strategy-research/trades?exit_reason={trade['exit_reason']}",
                headers=DASH,
            ).json()
            self.assertGreaterEqual(by_reason["count"], 1)
            self.assertTrue(
                all(row["exit_reason"] == trade["exit_reason"] for row in by_reason["trades"])
            )
            self.assertEqual(
                client.get(
                    "/api/strategy-research/trades?strategy=unknown", headers=DASH
                ).json()["count"],
                0,
            )
            self.assertEqual(
                client.get(
                    "/api/strategy-research/trades?limit=1", headers=DASH
                ).json()["count"],
                1,
            )

            explain_path = (
                f"/api/strategy-research/trades/{trade['trade_key']}/explain"
                f"?session_id={sid}"
            )
            explain_response = client.get(explain_path, headers=DASH)
            self.assertEqual(explain_response.status_code, 200, explain_response.text)
            explain = explain_response.json()
            self.assertEqual(explain["session_id"], sid)
            self.assertEqual(explain["trade_key"], trade["trade_key"])
            self.assertEqual(explain["trade"]["trade_key"], trade["trade_key"])
            self.assertEqual(explain["portfolio"]["strategy"], trade["strategy"])
            self.assertFalse(explain["investment_advice"])
            self.assertTrue(
                any("not investment advice" in item.lower() for item in explain["disclosures"])
            )
            accounting = explain["accounting"]
            trade_row = explain["trade"]
            self.assertEqual(
                accounting["gross_pnl_paise"],
                (trade_row["exit_price_paise"] - trade_row["entry_price_paise"])
                * trade_row["quantity"],
            )
            self.assertEqual(
                accounting["entry_price_inr"], round(trade_row["entry_price_paise"] / 100.0, 2)
            )
            self.assertEqual(
                accounting["exit_price_inr"], round(trade_row["exit_price_paise"] / 100.0, 2)
            )
            self.assertEqual(
                accounting["net_pnl_paise"],
                accounting["gross_pnl_paise"]
                - accounting["entry_fee_paise"]
                - accounting["exit_fee_paise"],
            )
            self.assertEqual(
                accounting["total_fees_paise"],
                accounting["entry_fee_paise"] + accounting["exit_fee_paise"],
            )
            self.assertFalse(accounting["slippage_double_counted"])
            self.assertTrue(accounting["charges_estimated"])
            provenance = explain["provenance"]
            self.assertTrue(provenance["paper_only"])
            self.assertFalse(provenance["live_auto_enabled"])
            self.assertEqual(provenance["real_orders_submitted"], 0)
            self.assertEqual(provenance["classification"], "synthetic_paper")
            self.assertEqual(provenance["evaluation_mode"], "independent")
            self.assertTrue(explain["entry_explanation"])
            self.assertTrue(explain["exit_explanation"])
            self.assertIn("metrics_snapshot", explain)
            self.assertIn("signals", explain)
            self.assertIn("fills", explain)
            self.assertIn("related_rejections", explain)
            self.assertEqual(
                client.get(
                    "/api/strategy-research/trades/unknown/explain", headers=DASH
                ).status_code,
                404,
            )

            # Signals and rejection analysis.
            signals_response = client.get(
                "/api/strategy-research/signals?limit=2000", headers=DASH
            )
            self.assertEqual(signals_response.status_code, 200, signals_response.text)
            signals_body = signals_response.json()
            self.assertGreaterEqual(signals_body["count"], 1)
            for item in signals_body["signals"]:
                self.assertIn(item["side"], ("BUY", "SELL", "HOLD"))
                self.assertIn("strategy", item)
            buys = client.get(
                "/api/strategy-research/signals?side=BUY&limit=2000", headers=DASH
            ).json()
            self.assertTrue(all(item["side"] == "BUY" for item in buys["signals"]))
            self.assertEqual(
                client.get(
                    "/api/strategy-research/signals?strategy=unknown", headers=DASH
                ).json()["count"],
                0,
            )
            self.assertLessEqual(
                client.get(
                    "/api/strategy-research/signals?limit=1", headers=DASH
                ).json()["count"],
                1,
            )

            rejections_response = client.get(
                "/api/strategy-research/rejections?limit=1000", headers=DASH
            )
            self.assertEqual(rejections_response.status_code, 200, rejections_response.text)
            rejections = rejections_response.json()
            self.assertEqual(rejections["session_id"], sid)
            self.assertEqual(
                sum(rejections["by_category"].values()), rejections["total"]
            )
            self.assertIsInstance(rejections["top_reasons"], list)
            self.assertTrue(rejections["disclosures"])
            if rejections["total"]:
                category = next(iter(rejections["by_category"]))
                filtered_rejections = client.get(
                    f"/api/strategy-research/rejections?category={category}",
                    headers=DASH,
                )
                self.assertEqual(filtered_rejections.status_code, 200)
                self.assertEqual(
                    filtered_rejections.json()["total"], rejections["by_category"][category]
                )

            # Market data health is explicit for the session.
            market_response = client.get(
                f"/api/strategy-research/market-data?session_id={sid}", headers=DASH
            )
            self.assertEqual(market_response.status_code, 200, market_response.text)
            market = market_response.json()
            self.assertEqual(market["session_id"], sid)
            self.assertGreaterEqual(len(market["symbols"]), 1)
            self.assertEqual(market["counts"]["symbols"], len(market["symbols"]))
            self.assertGreaterEqual(market["counts"]["with_bars"], 1)
            self.assertFalse(market["counts"]["holdout_touched"])
            self.assertFalse(market["counts"]["cache_written"])
            for symbol in market["symbols"]:
                self.assertFalse(symbol["holdout_touched"])
                self.assertFalse(symbol["cache_written"])
                self.assertIn("source", symbol)
                self.assertIn("bar_count", symbol)
            self.assertTrue(market["disclosures"])

            # Export reports: validation, non-overwriting files and downloads.
            export_missing = client.post(
                "/api/strategy-research/reports/export",
                json={"session_id": "missing"},
                headers=DASH,
            )
            self.assertEqual(export_missing.status_code, 404, export_missing.text)
            for payload in (
                {"session_id": sid, "unknown": 1},
                {"session_id": ""},
                {"session_id": sid, "include_report": "maybe"},
            ):
                response = client.post(
                    "/api/strategy-research/reports/export", json=payload, headers=DASH
                )
                self.assertEqual(response.status_code, 422, (payload, response.text))
            self.assertEqual(
                client.post(
                    "/api/strategy-research/reports/export", content=b"x", headers=DASH
                ).status_code,
                415,
            )
            self.assertEqual(
                client.post(
                    "/api/strategy-research/reports/export",
                    json={"session_id": sid},
                    headers=dict(DASH, Origin="http://evil.example"),
                ).status_code,
                403,
            )

            first_export = client.post(
                "/api/strategy-research/reports/export",
                json={"session_id": sid},
                headers=DASH,
            )
            self.assertEqual(first_export.status_code, 200, first_export.text)
            self.assertEqual(first_export.headers.get("cache-control"), "no-store")
            first_body = first_export.json()
            self.assertEqual(first_body["section_count"], 15)
            self.assertEqual(len(first_body["sections"]), 15)
            identifiers = [item["section_id"] for item in first_body["sections"]]
            self.assertTrue(all(isinstance(item, str) and item for item in identifiers))
            self.assertEqual(len(set(identifiers)), 15)
            self.assertEqual(
                [item["order"] for item in first_body["sections"]],
                list(range(1, 16)),
            )
            self.assertNotIn("morning_report", first_body)
            first_record = first_body["export"]
            export_id = first_record["export_id"]
            self.assertEqual(first_record["session_id"], sid)
            self.assertEqual(first_record["sections"], 15)
            self.assertEqual(first_record["formats"], "json,csv,html")
            self.assertEqual(len(first_record["report_sha256"]), 64)
            self.assertEqual(
                set(first_body["downloads"]), {"json", "csv", "html"}
            )
            self.assertEqual(
                first_body["downloads"]["json"],
                f"/api/strategy-research/reports/{export_id}/download/json",
            )

            exports_list = client.get(
                f"/api/strategy-research/reports?session_id={sid}", headers=DASH
            )
            self.assertEqual(exports_list.status_code, 200, exports_list.text)
            self.assertEqual(exports_list.json()["count"], 1)
            self.assertEqual(
                client.get(
                    "/api/strategy-research/reports?session_id=missing", headers=DASH
                ).json()["count"],
                0,
            )
            record_response = client.get(
                f"/api/strategy-research/reports/{export_id}", headers=DASH
            )
            self.assertEqual(record_response.status_code, 200, record_response.text)
            self.assertEqual(record_response.json()["export"]["export_id"], export_id)
            self.assertEqual(
                record_response.json()["downloads"]["csv"],
                f"/api/strategy-research/reports/{export_id}/download/csv",
            )

            first_bytes = {}
            for fmt, media_type in (
                ("json", "application/json"),
                ("csv", "text/csv"),
                ("html", "text/html"),
            ):
                download = client.get(
                    f"/api/strategy-research/reports/{export_id}/download/{fmt}",
                    headers=DASH,
                )
                self.assertEqual(download.status_code, 200, (fmt, download.text))
                self.assertIn(media_type, download.headers["content-type"])
                self.assertEqual(download.headers.get("cache-control"), "no-store")
                disposition = download.headers.get("content-disposition", "")
                self.assertTrue(disposition.startswith("attachment;"))
                self.assertIn(export_id, disposition)
                self.assertIn(sid, disposition)
                self.assertTrue(disposition.endswith(f'.{fmt}"'))
                first_bytes[fmt] = download.content
            self.assertEqual(
                client.get(
                    f"/api/strategy-research/reports/{export_id}/download/pdf",
                    headers=DASH,
                ).status_code,
                404,
            )

            payload_json = json.loads(first_bytes["json"].decode("utf-8"))
            self.assertEqual(payload_json["section_count"], 15)
            self.assertEqual(len(payload_json["sections"]), 15)
            self.assertTrue(payload_json["paper_only"])
            self.assertFalse(payload_json["live_auto_enabled"])
            self.assertEqual(payload_json["real_orders_submitted"], 0)
            self.assertEqual(payload_json["investment_recommendations"], [])
            self.assertTrue(payload_json["no_investment_recommendations"])
            self.assertEqual(payload_json["classification"], "synthetic_paper")
            self.assertEqual(payload_json["completion_status"], "complete")
            self.assertFalse(payload_json["is_incomplete"])

            csv_rows = list(csv.reader(io.StringIO(first_bytes["csv"].decode("utf-8"))))
            self.assertEqual(len(csv_rows), 16)
            self.assertEqual(csv_rows[0][0], "order")
            self.assertNotIn(b"\r\r\n", first_bytes["csv"])
            html_text = first_bytes["html"].decode("utf-8")
            self.assertEqual(html_text.count('class="report-section"'), 15)
            self.assertIn("PAPER only", html_text)
            self.assertIn("No investment recommendations.", html_text)
            self.assertIn("Estimated charges", html_text)

            # Cross-format reconciliation: JSON, CSV and HTML agree with each
            # other and with the rows persisted in the research SQLite journal.
            sections_by_id = {item["id"]: item for item in payload_json["sections"]}
            persisted_session = self.journal.get_session(sid, include_report=False)
            self.assertIsNotNone(persisted_session)
            for field in (
                "session_id", "classification", "completion_status", "data_label",
                "evaluation_mode", "signal_mode", "session_date",
            ):
                self.assertEqual(payload_json[field], persisted_session[field], field)
            self.assertEqual(payload_json["strategies"], persisted_session["strategies"])

            csv_sections = csv_rows[1:]
            self.assertEqual(len(csv_sections), 15)
            for row, section in zip(csv_sections, payload_json["sections"]):
                self.assertEqual(row[0], str(section["order"]))
                self.assertEqual(row[1], section["id"])
                self.assertEqual(row[3], section["status"])
                self.assertEqual(row[4], sid)
                self.assertEqual(json.loads(row[8]), section["data"], section["id"])

            html_sections = html_text.split('<section class="report-section" ')[1:]
            self.assertEqual(len(html_sections), 15)
            for block, section in zip(html_sections, payload_json["sections"]):
                self.assertIn(f'data-section="{section["id"]}"', block)
                pre = block.split("<pre>", 1)[1].split("</pre>", 1)[0]
                self.assertEqual(
                    json.loads(html.unescape(pre)), section["data"], section["id"]
                )

            def paise(value):
                return None if value is None else int(round(value * 100))

            exported_trades = sections_by_id["closed_trades"]["data"]["closed_trades"]
            stored_trades = self.journal.list_trades(sid)
            self.assertEqual(len(exported_trades), len(stored_trades))
            stored_trades_by_key = {}
            for stored in stored_trades:
                key = (
                    stored["portfolio"], stored["strategy"], stored["symbol"],
                    stored["side"], stored["quantity"], stored["entry_price_paise"],
                    stored["exit_price_paise"], stored["entry_date"],
                    stored["exit_date"], stored["exit_reason"],
                )
                stored_trades_by_key[key] = stored
            self.assertEqual(len(stored_trades_by_key), len(stored_trades))
            for row in exported_trades:
                key = (
                    row["portfolio"], row["strategy"], row["symbol"], row["side"],
                    row["quantity"], paise(row["entry_price_inr"]),
                    paise(row["exit_price_inr"]), row["entry_date"],
                    row["exit_date"], row["exit_reason"],
                )
                stored = stored_trades_by_key.pop(key)
                self.assertEqual(paise(row["gross_pnl_inr"]), stored["gross_pnl_paise"])
                self.assertEqual(paise(row["net_pnl_inr"]), stored["net_pnl_paise"])
                self.assertEqual(paise(row["entry_fee_inr"]), stored["entry_fee_paise"])
                self.assertEqual(paise(row["exit_fee_inr"]), stored["exit_fee_paise"])
                self.assertEqual(
                    paise(row["fees_inr"]),
                    stored["entry_fee_paise"] + stored["exit_fee_paise"],
                )
                self.assertEqual(row["signal_confidence"], stored["signal_confidence"])
            self.assertEqual(stored_trades_by_key, {})

            exported_fills = sections_by_id["simulated_fills"]["data"]["fills"]
            stored_fills = self.journal.list_fills(sid)
            self.assertEqual(len(exported_fills), len(stored_fills))

            def fill_tuple(portfolio, strategy, symbol, side, qty, price, fee, pnl,
                           at, reason, exit_reason):
                return (
                    portfolio, strategy, symbol, side, int(qty), price, fee, pnl,
                    at, reason or "", exit_reason or None,
                )

            self.assertEqual(
                sorted(
                    fill_tuple(
                        row["portfolio"], row["strategy"], row["symbol"], row["side"],
                        row["quantity"], row["price_paise"], row["fee_paise"],
                        row["pnl_paise"], row["at"], row["reason"], row["exit_reason"],
                    )
                    for row in stored_fills
                ),
                sorted(
                    fill_tuple(
                        row["portfolio"], row["strategy"], row["symbol"], row["side"],
                        row["qty"], paise(row["price_inr"]), paise(row["fee_inr"]),
                        paise(row["pnl_inr"]), row["at"], row["reason"],
                        row["exit_reason"],
                    )
                    for row in exported_fills
                ),
            )

            exported_signals = sections_by_id["observed_signals"]["data"]["signals"]
            stored_signals = self.journal.list_signals(sid)
            self.assertEqual(len(exported_signals), len(stored_signals))

            def signal_tuple(strategy, symbol, side, confidence, entry, stop, target,
                             reason, as_of):
                return (
                    strategy, symbol, side, round(float(confidence or 0.0), 6),
                    -1 if entry is None else entry, -1 if stop is None else stop,
                    -1 if target is None else target, reason or "", as_of or "",
                )

            self.assertEqual(
                sorted(
                    signal_tuple(
                        row["strategy"], row["symbol"], row["side"], row["confidence"],
                        row["entry_paise"], row["stop_paise"], row["target_paise"],
                        row["reason"], row["as_of"],
                    )
                    for row in stored_signals
                ),
                sorted(
                    signal_tuple(
                        row["strategy"], row["symbol"], row["side"], row["confidence"],
                        paise(row["entry_inr"]), paise(row["stop_inr"]),
                        paise(row["target_inr"]), row["reason"], row["as_of"],
                    )
                    for row in exported_signals
                ),
            )

            exported_rejections = sections_by_id["rejection_analysis"]["data"]
            stored_rejections = [
                row for row in self.journal.list_rejections(sid)
                if row["category"] != "market_data"
            ]
            self.assertEqual(exported_rejections["total"], len(exported_rejections["rejections"]))
            self.assertEqual(
                sorted(
                    (row["category"], row["strategy"] or None, row["symbol"] or None, row["reason"])
                    for row in stored_rejections
                ),
                sorted(
                    (row["category"], row["strategy"], row["symbol"], row["reason"])
                    for row in exported_rejections["rejections"]
                ),
            )

            exported_equity = {
                row["portfolio"]: row
                for row in sections_by_id["equity_and_drawdown"]["data"]["portfolios"]
            }
            persisted_equity = self.journal.equity_history(sid)["portfolios"]
            self.assertEqual(set(exported_equity), set(persisted_equity))
            persisted_portfolios = {
                row["strategy"]: row for row in self.journal.list_portfolios(sid)
            }
            exported_metrics = sections_by_id["performance_metrics"]["data"]["metrics_by_portfolio"]
            self.assertEqual(set(exported_metrics), set(persisted_portfolios))
            for name, stored in persisted_portfolios.items():
                self.assertEqual(exported_metrics[name], stored["analytics"], name)
                self.assertEqual(payload_json["portfolios"][name]["metrics"], stored["analytics"], name)
                self.assertEqual(
                    len(payload_json["portfolios"][name]["closed_trades"]),
                    stored["closed_trades"],
                )
                self.assertEqual(
                    len(payload_json["portfolios"][name]["open_positions"]),
                    stored["open_positions"],
                )
                points = exported_equity[name]["points"]
                self.assertEqual(
                    sorted((point["at"], point["value_paise"]) for point in points),
                    sorted(
                        (point["at"], point["equity_paise"])
                        for point in persisted_equity[name]
                    ),
                    name,
                )
                self.assertEqual(exported_equity[name]["observations"], len(points))
                self.assertEqual(
                    exported_equity[name]["starting_capital_inr"],
                    stored["starting_capital_inr"],
                )
                self.assertEqual(
                    exported_equity[name]["ending_equity_inr"], stored["equity_inr"]
                )
                self.assertEqual(
                    exported_equity[name]["peak_equity_paise"], stored["peak_equity_paise"]
                )
                self.assertEqual(
                    exported_equity[name]["max_drawdown_paise"], stored["max_drawdown_paise"]
                )
                self.assertEqual(
                    sections_by_id["portfolio_configuration"]["data"]["portfolios"][name]["starting_capital_inr"],
                    stored["starting_capital_inr"],
                )

            stored_market = self.journal.market_data_health(sid)
            exported_market = sections_by_id["market_data_health"]["data"]
            for key in ("symbols", "with_bars", "with_errors", "cache_written", "holdout_touched"):
                self.assertEqual(exported_market["counts"][key], stored_market["counts"][key], key)
            self.assertEqual(
                [
                    (
                        row["symbol"], row["source"], row["bar_count"],
                        bool(row["cache_written"]), bool(row["holdout_touched"]),
                        row["rejection_reason"], row["error"],
                    )
                    for row in exported_market["symbols"]
                ],
                [
                    (
                        row["symbol"], row["source"], row["bar_count"],
                        row["cache_written"], row["holdout_touched"],
                        row["rejection_reason"], row["error"],
                    )
                    for row in stored_market["symbols"]
                ],
            )

            stored_first = self.journal.get_export(export_id)
            first_paths = {
                fmt: Path(stored_first[f"{fmt}_path"]) for fmt in ("json", "csv", "html")
            }
            for fmt, path in first_paths.items():
                self.assertTrue(path.is_file(), path)
                self.assertEqual(path.read_bytes(), first_bytes[fmt])
                self.assertTrue(path.resolve().is_relative_to(self.root.resolve()))
            first_dir = first_paths["json"].parent

            # A second export is a new file set; the first is untouched.
            second_response = client.post(
                "/api/strategy-research/reports/export",
                json={"session_id": sid, "include_report": True},
                headers=DASH,
            )
            self.assertEqual(second_response.status_code, 200, second_response.text)
            second_body = second_response.json()
            second_id = second_body["export"]["export_id"]
            self.assertNotEqual(second_id, export_id)
            self.assertEqual(len(second_body["morning_report"]["sections"]), 15)
            self.assertEqual(second_body["section_count"], 15)
            second_paths = {
                fmt: Path(second_body["export"][f"{fmt}_path"])
                for fmt in ("json", "csv", "html")
            }
            self.assertNotEqual(second_paths["json"].parent, first_dir)
            for fmt, path in first_paths.items():
                self.assertEqual(path.read_bytes(), first_bytes[fmt], fmt)
                self.assertEqual(second_paths[fmt].read_bytes() != b"", True)
            self.assertEqual(
                client.get(
                    f"/api/strategy-research/reports?session_id={sid}", headers=DASH
                ).json()["count"],
                2,
            )
            # Re-reading the first export still returns its original bytes.
            again = client.get(
                f"/api/strategy-research/reports/{export_id}/download/json",
                headers=DASH,
            )
            self.assertEqual(again.status_code, 200)
            self.assertEqual(again.content, first_bytes["json"])
            self.assertEqual(
                client.get("/api/strategy-research/reports/missing", headers=DASH).status_code,
                404,
            )

            # No real broker calls were made.
            broker.place_order.assert_not_called()
            broker.modify_order.assert_not_called()
            broker.cancel_order.assert_not_called()

        # Restart with new journal/paper instances against the same disk state.
        restarted_journal = ResearchJournal(self.journal_path)
        restarted_paper = self.make_paper(journal=restarted_journal)
        with self.client(paper=restarted_paper, journal=restarted_journal) as (
            client,
            _paper,
            broker,
        ):
            sessions = client.get("/api/strategy-research/sessions", headers=DASH).json()
            self.assertEqual(sessions["count"], 1)
            self.assertEqual(sessions["sessions"][0]["session_id"], sid)
            detail = client.get(
                f"/api/strategy-research/sessions/{sid}?include_report=true", headers=DASH
            ).json()
            self.assertEqual(detail["report"]["mode"], "PAPER ONLY")
            self.assertEqual(detail["report"]["data_label"], "synthetic")
            self.assertIn("portfolios", detail["report"]["strategy"])
            exported = client.get(
                f"/api/strategy-research/reports/{export_id}/download/json",
                headers=DASH,
            )
            self.assertEqual(exported.status_code, 200)
            self.assertEqual(len(json.loads(exported.content)["sections"]), 15)
            exports = client.get(
                f"/api/strategy-research/reports?session_id={sid}", headers=DASH
            ).json()
            self.assertEqual(exports["count"], 2)
            download = client.get(
                f"/api/strategy-research/reports/{export_id}/download/json",
                headers=DASH,
            )
            self.assertEqual(download.status_code, 200)
            self.assertEqual(download.content, first_bytes["json"])
            # Persisted setup overrides are restored after restart.
            config = client.get("/api/strategy-research/config", headers=DASH).json()
            self.assertTrue(config["saved"])
            self.assertEqual(config["evaluation_mode"], "independent")
            self.assertEqual(
                config["portfolios"]["momentum"]["starting_capital_inr"], 120000.0
            )
            # A third export after restart never overwrites the prior two.
            third = client.post(
                "/api/strategy-research/reports/export",
                json={"session_id": sid},
                headers=DASH,
            )
            self.assertEqual(third.status_code, 200, third.text)
            self.assertNotIn(third.json()["export"]["export_id"], {export_id, second_id})
            self.assertEqual(
                len(list(self.root.glob("research/reports/**/morning_report.json"))),
                3,
            )
            broker.place_order.assert_not_called()

    # ----------------------------------------------------------- errors
    def test_service_failures_map_to_explicit_http_errors(self):
        with self.client() as (client, _paper, _broker):
            with patch.object(
                ResearchService,
                "sessions",
                side_effect=sqlite3.OperationalError("locked"),
            ):
                response = client.get("/api/strategy-research/sessions", headers=DASH)
            self.assertEqual(response.status_code, 503)
            self.assertIn("temporarily unavailable", response.json()["detail"].lower())

            with patch.object(
                ResearchService, "sessions", side_effect=ValueError("bad query value")
            ):
                response = client.get("/api/strategy-research/sessions", headers=DASH)
            self.assertEqual(response.status_code, 422)
            self.assertIn("bad query value", response.json()["detail"])

            with patch.object(
                ResearchService, "sessions", side_effect=RuntimeError("boom")
            ), self.assertLogs("backend.api.routes.strategy_research", level="ERROR"):
                response = client.get("/api/strategy-research/sessions", headers=DASH)
            self.assertEqual(response.status_code, 503)
            self.assertIn("could not be completed", response.json()["detail"].lower())


if __name__ == "__main__":
    unittest.main()
