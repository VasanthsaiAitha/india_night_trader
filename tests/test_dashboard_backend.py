import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor

import dashboard_orders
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

    def prepare_orders(self):
        config = json.loads(self.policy.read_bytes())
        config.update(account_eligibility_confirmed=True, static_ip_whitelist_confirmed=True,
                      sandbox_reviewed=True, instrument_and_session_verified=True)
        self.policy.write_text(json.dumps(config), encoding="utf-8")
        self.sdk.search_scrip.return_value = [{"pTrdSymbol": "TST-EQ", "pSymbol": "123",
            "pExchSeg": "nse_cm", "pGroup": "EQ", "pISIN": "INE000A01000",
            "lLotSize": 1, "lPrecision": 2, "dTickSize": 5}]
        self.sdk.margin_required.return_value = {"data": {
            "stat": "Ok", "stCode": 200, "rmsVldtd": "OK", "insufFund": "0",
            "avlCash": "200", "ordMrgn": "20"}}
        self.sdk.quotes.return_value = [{"exchange_token": "123", "exchange_segment": "nse_cm",
            "lstup_time": int(self.service.now().timestamp()),
            "depth": {"buy": [{"price": "20", "quantity": 1}], "sell": [{"price": "20.05", "quantity": 1}]}}]
        self.sdk.place_order.return_value = {"stat": "Ok", "nOrdNo": "98765"}
        self.service.sign_in("123456")
        return {"product": "CNC", "action": "buy", "limit": "20.00"}

    @staticmethod
    def approval(review):
        return {"preview_id": review["preview_id"], "confirmation": review["challenge"]}

    def test_alternate_mis_preview_binds_reviewed_symbol_without_nested_transaction(self):
        self.prepare_orders()
        path = self.root / "mis" / "ALT-EQ.json"
        path.parent.mkdir()
        config = json.loads(self.policy.read_bytes())
        config.update(symbol="ALT-EQ", instrument_token="456")
        path.write_text(json.dumps(config), encoding="utf-8")
        self.sdk.search_scrip.return_value = [
            dict(self.sdk.search_scrip.return_value[0], pTrdSymbol="ALT-EQ", pSymbol="456")
        ]
        self.sdk.quotes.return_value[0]["exchange_token"] = "456"
        with patch.dict(os.environ, NIGHT_TRADER_ENABLE_LIVE_TEST="YES"):
            review = dashboard_orders.preview(self.service, dict(product="MIS", action="buy",
                                                                 symbol="ALT-EQ", limit="20.00"))
        self.assertEqual(review["details"]["symbol"], "ALT-EQ")
        with self.journal.connect(read_only=True) as db:
            self.assertEqual(self.journal.setting(db, "mis_tokens"), {"ALT-EQ": "456"})
        self.sdk.place_order.assert_not_called()

    def test_dashboard_order_routes_default_lock_origin_and_one_use(self):
        order = self.prepare_orders()
        headers = {"X-Night-Trader-Dashboard": "1", "Origin": "http://localhost"}
        url = "/api/dashboard/orders/"
        with patch("report_api.CONTROL_ROOT", self.root / "paper"), \
                patch("report_api.DashboardKotak", return_value=self.service), \
                patch.dict(os.environ, NIGHT_TRADER_ENABLE_LIVE_TEST=""), \
                TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40000)) as client:
            self.assertEqual(client.post(url+"preview", json=order, headers=headers).status_code, 409)
            os.environ["NIGHT_TRADER_ENABLE_LIVE_TEST"] = "YES"
            foreign = dict(headers, Origin="http://localhost:9999")
            self.assertEqual(client.post(url+"preview", json=order, headers=foreign).status_code, 403)
            response = client.post(url+"preview", json=order, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            review = response.json()
            self.assertIn("estimated_charges", review["details"])
            self.sdk.place_order.assert_not_called()
            payload = self.approval(review)
            self.assertEqual(client.post(url+"confirm", json=payload, headers=foreign).status_code, 403)
            result = client.post(url+"confirm", json=payload, headers=headers)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(client.post(url+"confirm", json=payload, headers=headers).status_code, 409)
            self.sdk.place_order.assert_called_once()
            self.auth.assert_called_once()

    @patch.dict(os.environ, NIGHT_TRADER_ENABLE_LIVE_TEST="YES")
    def test_dashboard_rejects_tampering_expiry_budget_change_and_disconnect(self):
        order = self.prepare_orders()
        def review():
            return self.approval(dashboard_orders.preview(self.service, order))
        for changes in ({"confirmation": "wrong"}, {"limit": "21"}, {"preview_id": "wrong"}):
            with self.assertRaises(LiveCheckError):
                dashboard_orders.confirm(self.service, dict(review(), **changes))
        approval = review()
        with patch.object(self.service, "now", return_value=self.service.now()+timedelta(seconds=46)):
            with self.assertRaises(LiveCheckError):
                dashboard_orders.confirm(self.service, approval)
        approval = review()
        self.service.set_budget("100")
        with self.assertRaises(LiveCheckError):
            dashboard_orders.confirm(self.service, approval)
        approval = review()
        self.service.close()
        with self.assertRaises(LiveCheckError):
            dashboard_orders.confirm(self.service, approval)
        self.sdk.place_order.assert_not_called()

    @patch.dict(os.environ, NIGHT_TRADER_ENABLE_LIVE_TEST="YES")
    def test_dashboard_concurrent_confirmation_and_timeout_never_retry(self):
        order = self.prepare_orders()
        approval = self.approval(dashboard_orders.preview(self.service, order))
        self.sdk.place_order.side_effect = TimeoutError()
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(dashboard_orders.confirm, self.service, approval) for _ in range(2)]
            self.assertTrue(all(isinstance(call.exception(), LiveCheckError) for call in calls))
        self.sdk.place_order.assert_called_once()
        self.assertEqual(self.journal.view()["orders"][0]["state"], "UNKNOWN")

    @patch.dict(os.environ, NIGHT_TRADER_ENABLE_LIVE_TEST="YES")
    def test_dashboard_halt_between_preview_and_confirmation(self):
        order = self.prepare_orders()
        approval = self.approval(dashboard_orders.preview(self.service, order))
        self.journal.halt()
        with self.assertRaises(LiveCheckError):
            dashboard_orders.confirm(self.service, approval)
        self.sdk.place_order.assert_not_called()

    @patch.dict(os.environ, NIGHT_TRADER_ENABLE_LIVE_TEST="YES")
    def test_dashboard_modification_and_cancellation_reuse_authenticated_session(self):
        order = self.prepare_orders()
        def approve(payload):
            return dashboard_orders.confirm(self.service, self.approval(dashboard_orders.preview(self.service, payload)))
        approve(order)
        placed = self.journal.view()["orders"][0]
        self.sdk.order_report.return_value = dict(OK, data=[dict(nOrdNo="98765", GuiOrdId=placed["tag"],
            trdSym="TST-EQ", exSeg="nse_cm", prod="CNC", trnsTp="B", ordSt="open", fldQty=0,
            prc="20", ordDtTm="08-Dec-2026 10:00:00", qty=1, prcTp="L", tok="123")])
        self.sdk.modify_order.return_value = self.sdk.cancel_order.return_value = {"stat": "Ok"}
        approve(dict(product="CNC", action="modify", order_id="98765", limit="19.95"))
        self.sdk.order_report.return_value["data"][0]["prc"] = "19.95"
        self.service.monitor()
        self.assertEqual(self.journal.view()["orders"][0]["limit_price"], "19.95")
        self.journal.halt()
        approve(dict(product="CNC", action="cancel", order_id="98765"))
        self.sdk.modify_order.assert_called_once()
        self.sdk.cancel_order.assert_called_once()
        self.auth.assert_called_once()

    def test_monitor_escalates_on_failed_refresh_and_recovers_without_sending(self):
        self.prepare_orders()
        self.sdk.positions.return_value = dict(OK, data=[dict(exSeg="nse_cm", prod="MIS",
            trdSym="TST-EQ", tok="123", cfBuyQty=0, cfSellQty=0, flBuyQty=1, flSellQty=0)])
        with self.assertLogs("dashboard_backend", level="ERROR"):
            self.service.monitor()
        self.sdk.positions.side_effect = TimeoutError()
        with self.assertLogs("dashboard_backend", level="ERROR"):
            self.service.monitor()
        self.assertTrue(self.service.sync_failed)
        self.sdk.positions.side_effect = None
        self.sdk.positions.return_value = OK
        self.service.monitor()
        self.assertFalse(self.service.sync_failed)
        self.sdk.place_order.assert_not_called()
        self.sdk.cancel_order.assert_not_called()

    def test_dashboard_quote_reuses_login_and_rejects_stale_depth(self):
        self.prepare_orders()
        self.assertEqual(self.service.quote()["bid"], "20")
        self.sdk.quotes.return_value[0]["lstup_time"] -= 61
        with self.assertRaisesRegex(LiveCheckError, "stale"):
            self.service.quote()
        self.auth.assert_called_once()
        self.sdk.place_order.assert_not_called()

    def test_dashboard_login_refresh_and_budget_reuse_one_broker_session(self):
        result = self.service.sign_in("123456")
        self.assertEqual(result["available_cash"], "600")
        self.assertEqual(result["available_cash_source"], "pay_in")
        self.assertEqual(self.service.refresh()["net_funds"], "1200")
        self.assertEqual(self.service.set_budget("500")["capital"]["allocated"], "500")
        self.sdk.limits.return_value.update(RmsPayInAmt="0", CollateralValue="1200", Collateral="0")
        # Record operator-verified Neo withdrawable balance matching CollateralValue.
        self.service.record_cash_evidence({
            "withdrawable": "1200.00", "ledger_balance": "1200", "ledger_as_of": "2026-12-08",
        })
        status = self.service.set_budget("1000")
        self.assertEqual(status["capital"]["allocated"], "1000")
        self.assertEqual(status["available_cash"], "1200")
        self.assertEqual(status["available_cash_source"], "collateral_verified")
        # The broker explicitly reports zero pledged-share collateral.
        self.assertEqual(status["reported_collateral"], "0")
        self.sdk.limits.return_value.update(Net="900")
        with self.assertRaisesRegex(LiveCheckError, "Budget exceeds broker buying power"):
            self.service.set_budget("1000")
        self.auth.assert_called_once_with(totp="123456")
        self.sdk.place_order.assert_not_called()
        self.service.close()
        self.assertEqual(self.service.status()["capital"]["allocated"], "1000")
        self.assertNotIn("123456", self.journal.path.read_bytes().decode(errors="ignore"))

    def test_withdrawable_and_ledger_are_evidence_only(self):
        self.service.sign_in("123456")
        self.sdk.limits.return_value.update(NotionalCash="0", RmsPayInAmt="0", CollateralValue="130", Net="130", Collateral="0")
        self.assertEqual(self.service.record_cash_evidence({"withdrawable": "130.00"})["cash_reconciliation"]["status"], "awaiting_ledger")
        day = self.service.now().date().isoformat()
        evidence = {"withdrawable": "130.00", "ledger_balance": "130", "ledger_as_of": day}
        status = self.service.record_cash_evidence(evidence)
        # CollateralValue matches verified Neo withdrawable balance with zero margin from shares,
        # so CollateralValue is treated as effective available cash.
        self.assertEqual(status["available_cash"], "130")
        self.assertEqual(status["available_cash_source"], "collateral_verified")
        self.assertEqual(status["cash_reconciliation"]["status"], "amounts_match")
        self.assertEqual(status["cash_reconciliation"]["ledger_difference"], "0.00")
        self.sdk.limits.return_value.update(Net="125.00")
        status = self.service.refresh()
        self.assertEqual(status["cash_reconciliation"]["net_difference"], "-5.00")
        self.assertEqual(status["cash_reconciliation"]["status"], "review_difference")
        self.sdk.place_order.assert_not_called()

    def test_cash_comparison_staleness_and_input(self):
        from dashboard_backend import compare_cash_evidence
        self.service.sign_in("123456")
        for payload in ({"withdrawable": "NaN"}, {"withdrawable": "-20"},
                        {"withdrawable": "1", "ledger_as_of": "2026-12-08"},
                        {"withdrawable": "1", "ledger_balance": "1", "ledger_as_of": "2099-01-01"},
                        {"withdrawable": "1", "override": True}):
            with self.assertRaises(LiveCheckError):
                self.service.record_cash_evidence(payload)
        record = {"withdrawable": "1", "ledger_balance": "-1", "ledger_as_of": "2026-12-07"}
        self.assertEqual(compare_cash_evidence("1", record, "2026-12-08")["status"], "ledger_outdated")
        self.assertEqual(compare_cash_evidence("1", record, "2026-12-07")["status"], "review_difference")
        self.assertEqual(compare_cash_evidence(None, record, "2026-12-07"), {"status": "unavailable"})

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

    def test_set_budget_survives_cash_evidence_read_failure(self):
        self.prepare_orders()
        original_connect = self.journal.connect
        calls = {"read_only": 0}

        @contextmanager
        def flaky_connect(read_only=False, *args, **kwargs):
            if read_only:
                calls["read_only"] += 1
                if calls["read_only"] == 1:
                    raise sqlite3.OperationalError("database is locked")
            with original_connect(read_only=read_only, *args, **kwargs) as db:
                yield db

        with patch.object(self.journal, "connect", side_effect=flaky_connect):
            status = self.service.set_budget("100")
        self.assertEqual(status["capital"]["allocated"], "100")
        self.assertGreaterEqual(calls["read_only"], 1)
        self.sdk.place_order.assert_not_called()

    def test_dashboard_trading_date_accepts_verified_2027_and_fails_closed(self):
        with self.journal.connect():
            pass
        for day in ("2026-12-31", "2027-01-01", "2027-01-04"):
            with self.subTest(day=day):
                self.service.set_trading_date(day)
                self.assertEqual(json.loads(self.policy.read_bytes())["session_date"], day)
                self.assertEqual(self.service.get_trading_date()["policy_session_date"], day)
        for day in ("2026-01-15", "2027-01-26", "2027-01-30", "2027-10-29"):
            with self.subTest(rejected=day), self.assertRaisesRegex(
                    LiveCheckError, "not an NSE cash trading day"):
                self.service.set_trading_date(day)
        with self.assertRaisesRegex(LiveCheckError, "not verified"):
            self.service.set_trading_date("2028-01-03")
        self.service.now = lambda: datetime(2028, 1, 3, 10, tzinfo=IST)
        for call in (self.service.get_trading_date, self.service.get_mis_policy,
                     self.service.status):
            with self.subTest(call=call.__name__), self.assertRaisesRegex(
                    LiveCheckError, "not verified"):
                call()
        self.sdk.place_order.assert_not_called()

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

    def test_paper_quotes_requires_sign_in_and_complete_depth_snapshot(self):
        with self.assertRaisesRegex(LiveCheckError, "Sign in to Kotak"):
            self.service.paper_quotes(("TST",))
        self.prepare_orders()
        self.sdk.quotes.return_value = []
        with self.assertRaisesRegex(LiveCheckError, "incomplete paper watchlist snapshot"):
            self.service.paper_quotes(("TST",))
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
