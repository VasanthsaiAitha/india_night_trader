import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from dashboard_backend import DashboardKotak, DashboardPaper
from kotak_live import KotakGateway, LiveCheckError
from live_execution import IST, Journal
from report_api import app


ROOT = Path(__file__).resolve().parents[1]
OK = {"stat": "Ok", "stCode": 200, "data": []}


class DashboardBackendTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.journal = Journal(self.root / "live" / "journal.sqlite3")
        self.policy = self.root / "policy.json"
        config = json.loads((ROOT / "config.live-test.example.json").read_bytes())
        config.update(symbol="TST-EQ", instrument_token="123", whitelisted_ipv4="8.8.8.8",
                      fee_reserve_inr="1", tick_size_inr="0.05", lower_circuit_inr="10",
                      upper_circuit_inr="30", session_date="2026-12-08")
        self.policy.write_text(json.dumps(config), encoding="utf-8")
        self.sdk = Mock()
        self.sdk.api_client.rest_client.session.event_hooks = {"response": []}
        self.sdk.whatsmyip.return_value = {"status": "success", "stCode": 1000, "data": [{"ip": "8.8.8.8"}]}
        self.sdk.limits.return_value = {
            "stat": "Ok", "stCode": 200, "NotionalCash": "0", "Net": "1200", "CollateralValue": "600",
            "RmsPayInAmt": "600", "RmsPayOutAmt": "0", "MarginUsed": "0",
        }
        for method in ("order_report", "trade_report", "positions", "holdings"):
            getattr(self.sdk, method).return_value = OK
        self.auth = Mock(return_value=(KotakGateway(self.sdk), "FAKE-ACCOUNT"))
        self.service = DashboardKotak(self.journal, self.policy, login=self.auth,
                                     now=lambda: datetime(2026, 12, 8, 10, tzinfo=IST))
        self.addCleanup(self.service.close)

    def test_dashboard_login_refresh_and_budget_reuse_one_broker_session(self):
        result = self.service.sign_in("123456")
        self.assertEqual(result["available_cash"], "600")
        self.assertEqual(self.service.refresh()["net_funds"], "1200")
        self.assertEqual(self.service.set_budget("500")["capital"]["allocated"], "500")
        with self.assertRaisesRegex(LiveCheckError, "Budget exceeds"):
            self.service.set_budget("1000")
        self.auth.assert_called_once_with(totp="123456")
        self.sdk.place_order.assert_not_called()
        self.service.close()
        self.assertEqual(self.service.status()["capital"]["allocated"], "500")
        self.assertNotIn("123456", self.journal.path.read_bytes().decode(errors="ignore"))

    def test_expired_dashboard_session_requires_new_code_and_never_auto_authenticates(self):
        self.service.sign_in("123456")
        self.sdk.limits.return_value = {"stat": "Not_Ok", "stCode": 1003}
        with self.assertRaisesRegex(LiveCheckError, "New orders are paused"):
            self.service.refresh()
        with self.assertRaisesRegex(LiveCheckError, "Sign in"):
            self.service.refresh()
        self.auth.assert_called_once()
        self.assertEqual(self.service.status()["session"]["state"], "EXPIRED")

    def test_dashboard_refuses_foreign_origin_and_never_returns_submitted_code(self):
        with patch("report_api.CONTROL_ROOT", self.root / "paper"), \
                patch("report_api.DashboardKotak", return_value=self.service), \
                TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40000)) as client:
            url = "/api/dashboard/kotak/signin"
            header = {"X-Night-Trader-Dashboard": "1"}
            self.assertEqual(client.post(url, json={"totp": "123456"}, headers=header).status_code, 403)
            self.assertEqual(client.post(url, json={"totp": "123456"},
                                        headers={**header, "Origin": "http://localhost:9000"}).status_code, 403)
            invalid = client.post(url, json={"totp": "private-invalid-input"},
                                  headers={**header, "Origin": "http://localhost"})
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn("private-invalid-input", invalid.text)
            self.auth.assert_not_called()
            signed_in = client.post(url, json={"totp": "123456"},
                                    headers={**header, "Origin": "http://localhost"})
            self.assertEqual(signed_in.status_code, 200)
            self.assertEqual(signed_in.headers["cache-control"], "no-store")
            self.assertNotIn("123456", signed_in.text)
            self.assertNotIn("FAKE-ACCOUNT", signed_in.text)

    def test_paper_settings_reload_and_cannot_save_broker_mode(self):
        root = self.root / "paper"
        settings = Journal(root / "settings.sqlite3")
        quotes = Mock()
        paper = DashboardPaper(root, settings, quotes)
        config = json.loads((ROOT / "config.example.json").read_bytes())
        config["starting_cash_inr"] = 100
        paper.save(config)
        restored = DashboardPaper(root, settings, quotes)
        self.assertEqual(restored.config, config)
        self.assertTrue(restored.controller.config.is_file())
        with self.assertRaisesRegex(ValueError, "Only paper mode"):
            restored.save(dict(config, mode="live"))
        quotes.assert_not_called()

    def test_paper_quote_batch_uses_the_sign_in_without_prompting_again(self):
        self.service.sign_in("123456")
        self.sdk.search_scrip.return_value = [
            {"pGroup": "EQ", "pExchSeg": "nse_cm", "pSymbol": 123, "pTrdSymbol": "TST-EQ"},
        ]
        self.sdk.quotes.return_value = [{
            "exchange_token": "123", "lstup_time": 1796700000,
            "depth": {"buy": [{"price": "19.95", "quantity": "2"}],
                      "sell": [{"price": "20", "quantity": "3"}]},
        }]
        self.assertEqual(self.service.paper_quotes(("TST",))[0]["ask"], "20")
        self.assertEqual(self.service.paper_quotes(("TST",))[0]["symbol"], "TST")
        self.auth.assert_called_once()
        self.sdk.search_scrip.assert_called_once()
        self.sdk.place_order.assert_not_called()

    def test_browser_paper_watcher_keeps_running_between_requests(self):
        root = self.root / "browser"
        settings = Journal(root / "settings.sqlite3")
        paper = DashboardPaper(root, settings, Mock())
        config = json.loads((ROOT / "config.example.json").read_bytes())
        today = datetime.now(IST).date().isoformat()
        config["sessions"] = {today: {"open": "00:00", "entries_until": "23:56",
                                    "exit_after": "23:57", "close": "23:58"}}
        config["starting_cash_inr"] = 100
        with patch("report_api.DashboardPaper", return_value=paper), \
                patch("report_api.DashboardKotak", return_value=self.service), \
                TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40000)) as client:
            self.assertEqual(client.post("/api/dashboard/paper", json=config, headers={
                "X-Night-Trader-Dashboard": "1", "Origin": "http://localhost",
            }).status_code, 200)
            headers = {"X-Paper-Control": "1", "Origin": "http://localhost"}
            self.assertEqual(client.post("/api/session/start", headers=headers).json()["state"], "running")
            self.assertEqual(client.post("/api/session/pause", headers=headers).json()["paused"], True)
            deadline = time.monotonic() + 6
            while not paper.controller.report.is_file() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(paper.controller.report.is_file())
            self.assertEqual(client.get("/api/session").json()["capital"]["allocated"], 10000)
            self.assertEqual(client.post("/api/session/stop", headers=headers).json()["state"], "stopping")
        self.assertEqual(paper.controller.status()["state"], "stopped")
        self.auth.assert_not_called()
