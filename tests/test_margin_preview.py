"""Broker margin evidence and crossed-book handling through the dashboard endpoint."""
import threading
import unittest
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from kotak_live import KotakGateway, LiveCheckError
from live_execution import IST
from report_api import app


class MarginPreviewTests(unittest.TestCase):
    def setUp(self):
        self.sdk = Mock()
        self.sdk.search_scrip.return_value = [
            dict(pTrdSymbol="TEST-EQ", pExchSeg="nse_cm", pGroup="EQ", pSymbol=123,
                 pISIN="INE123A01015", lLotSize=1, lPrecision=2, dTickSize=1)]
        now = datetime(2026, 12, 11, 10, tzinfo=IST)
        self.sdk.quotes.return_value = [
            dict(exchange_token="123", exchange="nse_cm", lstup_time=int(now.timestamp()),
                 depth={"buy": [dict(price="39.99", quantity=2)], "sell": [dict(price="40.00", quantity=1)]})]
        self.rms = dict(avlCash="150.05", ordMrgn="8.20", insufFund="0.000000", rmsVldtd="OK",
                        stat="Ok", stCode=200, private="credential-must-not-leak")
        self.sdk.margin_required.return_value = {"data": self.rms}
        self.gateway = KotakGateway(self.sdk)
        self.engine = Mock(broker=self.gateway)
        self.engine.policy = SimpleNamespace(fee_reserve=Decimal("1"))
        self.engine.funds.return_value = dict(cash="0", collateral="150.05", net="150.05",
                                               pay_in="0", pay_out="0", margin_used="0")
        self.service = SimpleNamespace(_lock=threading.Lock(), now=lambda: now, _policy=lambda: None,
                                       _execution=lambda policy: self.engine)
        self.client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40000))
        self.addCleanup(self.client.close)
        self.headers = {"X-Night-Trader-Dashboard":"1", "Origin":"http://localhost"}

    def post(self, **extra):
        with patch.object(app.state, "dashboard_kotak", self.service, create=True):
            return self.client.post("/api/dashboard/mis-margin", headers=self.headers,
                                    json={"symbol":"TEST-EQ", "budget":"100", **extra})

    def test_returns_rms_when_buying_power_is_all_collateral(self):
        resp = self.post()
        self.assertEqual(resp.status_code,200,resp.text)
        p = resp.json()
        self.assertTrue(p["rms_passed"])
        self.assertEqual(tuple(p[k] for k in ("stat","stCode","rmsVldtd","insufFund","avlCash","ordMrgn")),
                         ("Ok","200","OK","0.000000","150.05","8.20"))
        self.assertEqual(p["verified_cash"],"0")
        self.assertFalse(p["funded"])
        self.assertNotIn("private", p)
        self.assertEqual(self.sdk.search_scrip.call_count,1)
        self.sdk.place_order.assert_not_called()

    def test_crossed_quote_identifies_stage_without_margin(self):
        self.sdk.quotes.return_value[0]["depth"]["buy"][0]["price"] = "40.01"
        resp = self.post()
        self.assertEqual(resp.status_code,409)
        self.assertIn("Quote bid exceeds ask", resp.text)
        self.sdk.margin_required.assert_not_called()

    def test_hypothetical_uses_supplied_price_after_crossed_quote(self):
        self.sdk.quotes.return_value[0]["depth"]["buy"][0]["price"] = "40.01"
        result = self.post(limit="39.50").json()
        self.assertEqual(result["price_source"],"hypothetical_limit")
        self.assertEqual(result["quote_error"],"Quote bid exceeds ask.")
        self.assertIsNone(result["ask"])
        self.assertEqual(self.sdk.margin_required.call_args.kwargs["price"],"39.50")
        self.assertTrue(result["rms_passed"])
        self.assertFalse(result["funded"])
        self.assertNotIn("challenge",result)

    def test_rejected_rms_exposed_but_cannot_pass_real_margin_guard(self):
        self.rms.update(insufFund="41",rmsVldtd="FAIL")
        self.engine.funds.return_value["cash"] = "100"
        result = self.post().json()
        self.assertEqual(result["insufFund"],"41")
        self.assertFalse(result["rms_passed"])
        self.assertFalse(result["funded"])
        with self.assertRaisesRegex(LiveCheckError,"margin check"):
            self.gateway.margin("123","B",Decimal("40"),product="MIS")

    def test_no_raw_exceptions_and_preserve_rms_on_funds_error(self):
        self.engine.funds.side_effect=RuntimeError("unsafe-private-server-string")
        result = self.post()
        self.assertNotIn("unsafe-private",result.text)
        self.assertTrue(result.json()["rms_passed"])
        self.assertFalse(result.json()["funded"])
        self.assertIsNone(result.json()["verified_cash"])

    def test_missing_rms_field_fails_closed(self):
        del self.rms["avlCash"]
        result = self.post().json()
        self.assertIsNone(result["avlCash"])
        self.assertFalse(result["rms_passed"])
        self.assertFalse(result["funded"])

    def test_stale_quote_is_explicit(self):
        self.sdk.quotes.return_value[0]["lstup_time"] -= 31
        result = self.post()
        self.assertEqual(result.status_code,409)
        self.assertIn("stale",result.text)
        self.sdk.margin_required.assert_not_called()

    def test_off_tick_limit_does_not_request_margin(self):
        self.sdk.search_scrip.return_value[0]["dTickSize"] = 5
        result = self.post(limit="40.01")
        self.assertEqual(result.status_code,409)
        self.assertIn("tick",result.text)
        self.sdk.margin_required.assert_not_called()
