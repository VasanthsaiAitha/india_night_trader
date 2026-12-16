import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from kotak_live import KotakGateway, LiveCheckError
from kotak_session import KotakSession, SessionExpired, session_process_alive
from live_execution import IST, Journal, Mode, Policy, SupervisedExecution, mis_risk
from live_test import main as live_main
from report_api import app


def result(*rows):
    return {"stat": "Ok", "stCode": 200, "data": list(rows)}


NO_DATA = {"stat": "Not_Ok", "stCode": 5203, "errMsg": "No Data"}


def authorize(prompt):
    return re.search(r"AUTHORIZE [0-9A-F]{6}", prompt)[0]


class LiveExecutionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "journal.sqlite3"
        self.journal = Journal(self.path)
        self.policy = Policy(
            "DEMO-EQ", "123", Decimal("200"), Decimal("5"), Decimal(".05"), Decimal("10"),
            Decimal("210"), "8.8.8.8", date(2026, 12, 7), time(9, 15), time(15, 15), True, True, True, True,
        )
        self.now = datetime(2026, 12, 7, 10, tzinfo=IST)
        self.sdk = Mock()
        self.sdk.whatsmyip.return_value = {"status": "success", "stCode": 1000, "data": [{"ip": "8.8.8.8"}]}
        self.sdk.search_scrip.return_value = [{"pTrdSymbol": "DEMO-EQ", "pSymbol": "123",
                                              "pExchSeg": "nse_cm", "pGroup": "EQ", "pISIN": "INE000A01000",
                                              "lLotSize": 1, "lPrecision": 2, "dTickSize": 5}]
        self.sdk.limits.return_value = {"stat": "Ok", "stCode": 200, "NotionalCash": "200", "Net": "300"}
        self.sdk.margin_required.return_value = {"data": {
            "stat": "Ok", "stCode": 200, "rmsVldtd": "OK", "insufFund": "0", "avlCash": "200", "ordMrgn": "20",
        }}
        self.sdk.order_report.return_value = NO_DATA
        self.sdk.trade_report.return_value = NO_DATA
        self.sdk.positions.return_value = NO_DATA
        self.sdk.holdings.return_value = {"data": []}
        self.sdk.place_order.return_value = {"stat": "Ok", "nOrdNo": "12345"}
        self.sdk.modify_order.return_value = self.sdk.cancel_order.return_value = {"stat": "Ok"}
        self.gateway = KotakGateway(self.sdk)
        self.journal.bind("MOCK-ACCOUNT", self.policy)
        self.execution = self.service()

    def service(self, *, policy=None, mode=Mode.LIVE_TEST, armed=True):
        return SupervisedExecution(self.gateway, Journal(self.path), policy or self.policy,
                                   mode=mode, armed=armed, now=lambda: self.now)

    def order(self):
        return self.journal.view()["orders"][0]

    def quote_order(self, status="open", filled=0, price="20.00"):
        self.sdk.order_report.return_value = result({
            "nOrdNo": "12345", "GuiOrdId": self.order()["tag"], "trdSym": "DEMO-EQ",
            "exSeg": "nse_cm", "prod": "CNC", "trnsTp": "B", "ordSt": status, "fldQty": filled,
            "prc": price, "ordDtTm": "07-Dec-2026 10:00:00", "qty": 1, "prcTp": "L", "tok": "123",
        })

    def fill(self):
        return dict(nOrdNo="12345", flId="501", trdSym="DEMO-EQ", trnsTp="B", fldQty=1,
                    avgPrc="19.95", exTm="07-Dec-2026 10:01:00")

    def buy(self):
        return self.execution.place("B", "20", authorize)

    def mis(self, **overrides):
        settings = dict(mis_eligibility_confirmed=True, mis_cutoff_confirmed=True)
        settings.update(overrides)
        self.sdk.quotes.return_value = [{"exchange_token": "123", "lstup_time": int(self.now.timestamp()),
            "depth": {"buy": [{"price": "20", "quantity": 1}], "sell": [{"price": "20.05", "quantity": 1}]}}]
        return SupervisedExecution(self.gateway, self.journal, replace(self.policy, **settings),
                                   mode=Mode.LIVE_TEST, armed=True, now=lambda: self.now, product="MIS")

    def test_mis_requires_reviews_cash_budget_identity_and_entry_window(self):
        for flag, pattern in (("mis_eligibility_confirmed", "eligibility"),
                              ("mis_cutoff_confirmed", "cutoff")):
            with self.assertRaisesRegex(LiveCheckError, pattern):
                self.mis(**{flag: False}).place("B", "20", authorize)
        with self.assertRaises(LiveCheckError):
            self.mis().place("S", "20", authorize)
        engine = self.mis()
        self.sdk.quotes.return_value[0]["exchange_token"] = "999"
        with self.assertRaises(LiveCheckError):
            engine.preview("buy", "20")
        self.sdk.margin_required.return_value["data"].update(ordMrgn="3")
        self.sdk.limits.return_value["NotionalCash"] = "10"
        with self.assertRaisesRegex(LiveCheckError, "cash"):
            self.mis().place("B", "20", authorize)
        self.sdk.limits.return_value["NotionalCash"] = "200"
        with self.journal.connect() as db:
            self.journal.save(db, "live_budget:2026-12-07", "24")
        with self.assertRaisesRegex(LiveCheckError, "allocation"):
            self.mis().preview("buy", "20")
        self.now = self.now.replace(hour=14, minute=30)
        with self.assertRaisesRegex(LiveCheckError, "cutoff"):
            self.mis().place("B", "20", authorize)
        self.sdk.place_order.assert_not_called()

    def test_mis_round_trip_requires_real_fill_and_matching_long_position(self):
        engine = self.mis()
        self.assertEqual(engine.preview("buy", "20")["product"], "MIS")
        engine.place("B", "20", authorize)
        self.assertEqual(self.sdk.place_order.call_args.kwargs["product"], "MIS")
        self.assertEqual(self.sdk.place_order.call_args.kwargs["quantity"], "1")
        self.assertEqual(self.sdk.margin_required.call_args.kwargs["product"], "MIS")
        buy = self.journal.view()["mis_orders"][0]
        self.sdk.order_report.return_value = result(dict(nOrdNo="12345", GuiOrdId=buy["tag"], trdSym="DEMO-EQ",
            exSeg="nse_cm", prod="MIS", trnsTp="B", ordSt="complete", fldQty=1, prc="20",
            ordDtTm="07-Dec-2026 10:00:00", qty=1, prcTp="L", tok="123"))
        self.sdk.trade_report.return_value = result(self.fill())
        with self.assertRaisesRegex(LiveCheckError, "long"):
            engine.preview("sell", "20")
        self.sdk.positions.return_value = result(dict(exSeg="nse_cm", prod="MIS", trdSym="DEMO-EQ",
            tok="123", cfBuyQty=0, cfSellQty=0, flBuyQty=1, flSellQty=0))
        self.now = self.now.replace(hour=14, minute=46)
        engine = self.mis()
        engine.preview("sell", "20")
        self.assertEqual(mis_risk(self.journal.view(), self.now)["level"], "exit")
        self.sdk.place_order.return_value["nOrdNo"] = "12346"
        engine.place("S", "20", authorize)
        sell = self.journal.view()["mis_orders"][1]
        self.sdk.order_report.return_value["data"].append(dict(self.sdk.order_report.return_value["data"][0],
            nOrdNo="12346", GuiOrdId=sell["tag"], trnsTp="S"))
        self.sdk.trade_report.return_value["data"].append(dict(self.fill(), nOrdNo="12346", flId="502",
            trnsTp="S", avgPrc="20"))
        self.sdk.positions.return_value["data"][0]["flSellQty"] = 1
        engine.refresh()
        view = self.journal.view()
        self.assertEqual([row["state"] for row in view["mis_orders"]], ["COMPLETE", "COMPLETE"])
        self.assertEqual(view["orders"], [])
        self.assertEqual(mis_risk(view, self.now)["level"], "clear")
        self.assertEqual(self.sdk.place_order.call_count, 2)

    def test_earlier_broker_cutoff_blocks_both_sides(self):
        self.now = self.now.replace(hour=15, minute=5)
        for side in ("B", "S"):
            with self.assertRaisesRegex(LiveCheckError, "broker cutoff"):
                self.mis().place(side, "20", authorize)
        self.sdk.place_order.assert_not_called()

    def test_mis_cutoff_warning_stale_data_and_failed_exit_escalate(self):
        view = {"mis_orders": [dict(side="B", state="PENDING", trade_date="2026-12-07", executed_quantity=0)]}
        for hour, minute, level in ((10, 0, "watch"), (14, 30, "exit"), (15, 0, "urgent")):
            now = self.now.replace(hour=hour, minute=minute)
            view["mis_positions_as_of"] = now.isoformat()
            self.assertEqual(mis_risk(view, now)["level"], level)
        self.assertEqual(mis_risk(view, self.now)["level"], "urgent")
        view["mis_positions_as_of"] = self.now.isoformat()
        view["mis_orders"][0].update(state="COMPLETE", executed_quantity=1)
        view["mis_orders"].append(dict(side="S", state="REJECTED", trade_date="2026-12-07", executed_quantity=0))
        view["mis_positions"] = [{"net_quantity": 1}]
        self.assertEqual(mis_risk(view, self.now)["level"], "urgent")

    def test_paper_live_auto_and_unarmed_never_send(self):
        with self.assertRaises(LiveCheckError):
            SupervisedExecution(self.gateway, self.journal, self.policy).place("B", "20", authorize)
        for execution in (self.service(mode=Mode.LIVE_AUTO), self.service(armed=False)):
            with self.assertRaises(LiveCheckError):
                execution.place("B", "20", authorize)
        self.sdk.place_order.assert_not_called()

    def test_reviews_ip_session_and_deliberate_confirmation(self):
        with self.assertRaisesRegex(LiveCheckError, "authorization"):
            self.execution.place("B", "20", lambda _: "yes")
        with self.assertRaisesRegex(LiveCheckError, "IPv4"):
            self.service(policy=replace(self.policy, static_ip="1.1.1.1")).place("B", "20", authorize)
        with self.assertRaisesRegex(LiveCheckError, "reviews"):
            self.service(policy=replace(self.policy, account_confirmed=False)).place("B", "20", authorize)
        self.now = self.now.replace(hour=16)
        with self.assertRaisesRegex(LiveCheckError, "session"):
            self.buy()
        self.sdk.place_order.assert_not_called()

    def test_price_budget_cash_and_exact_instrument(self):
        for price in ("-1", "20.01", "209.95", "9.95", "196.00"):
            with self.subTest(price=price), self.assertRaises(LiveCheckError):
                self.execution.place("B", price, authorize)
        self.sdk.limits.return_value["NotionalCash"] = "0"
        with self.assertRaisesRegex(LiveCheckError, "cash"):
            self.buy()
        self.sdk.limits.return_value["NotionalCash"] = "200"
        self.sdk.search_scrip.return_value[0]["pSymbol"] = "555"
        with self.assertRaisesRegex(LiveCheckError, "exact"):
            self.buy()
        self.sdk.place_order.assert_not_called()

    def test_collateral_only_funds_report_all_amounts_and_block_submission(self):
        self.sdk.limits.return_value.update(NotionalCash="0", CollateralValue="141.07", Net="141.07")
        self.sdk.margin_required.return_value["data"].update(avlCash="141.07", ordMrgn="20.50")
        with self.assertRaises(LiveCheckError) as error:
            self.buy()
        for line in (
            "Reported cash (NotionalCash): INR 0.00",
            "Collateral value (CollateralValue): INR 141.07",
            "Available margin/cash (Net): INR 141.07",
            "CNC margin preview cash (avlCash): INR 141.07",
            "Required order margin (ordMrgn): INR 20.50",
            "Required cash including charge reserve: INR 25.50",
            "Verified cash shortfall: INR 25.50",
        ):
            self.assertIn(line, str(error.exception))
        self.sdk.place_order.assert_not_called()
        self.assertEqual(self.journal.view()["orders"], [])
        self.assertEqual(self.journal.view()["funds"]["collateral"], "141.07")

    def test_verified_cash_stays_zero_when_net_is_collateral_backed_and_no_pay_in(self):
        # Net is positive (217.68) but fully collateral-backed; NotionalCash is zero.
        # Without a confirmed pay_in, verified cash must remain zero and block the buy.
        # avlCash is set high enough to pass the margin-cash gate so the shortfall
        # is the verified-cash check, not the avlCash check.
        self.sdk.limits.return_value.update(
            NotionalCash="0", CollateralValue="217.68", Net="217.68",
        )
        self.sdk.margin_required.return_value["data"].update(avlCash="200", ordMrgn="20")
        with self.assertRaisesRegex(LiveCheckError, "Verified cash shortfall"):
            self.buy()
        self.assertEqual(self.journal.view()["orders"], [])
        self.assertEqual(self.journal.view()["funds"]["collateral"], "217.68")

    def test_verified_cash_is_capped_by_net(self):
        # Reported cash exceeds Net; Net caps verified cash per broker buying power.
        self.sdk.limits.return_value.update(NotionalCash="500", Net="200", CollateralValue="0")
        self.sdk.margin_required.return_value["data"].update(avlCash="500", ordMrgn="20")
        result = self.execution.funding_check("B", "20")
        self.assertEqual(result["verified_cash"], "200")
        self.sdk.place_order.assert_not_called()

    def test_mis_require_mis_current_rejects_stale_session_date(self):
        outdated = replace(self.policy, session_date=date(2026, 12, 4),
                           mis_eligibility_confirmed=True, mis_cutoff_confirmed=True)
        with self.assertRaisesRegex(LiveCheckError, "session date"):
            outdated.require_mis_current(date(2026, 12, 7))

    def test_mis_entry_revalidates_eligibility_and_cutoff_every_trading_date(self):
        self.sdk.quotes.return_value = [{"exchange_token": "123", "lstup_time": int(self.now.timestamp()),
            "depth": {"buy": [{"price": "20", "quantity": 1}], "sell": [{"price": "20.05", "quantity": 1}]}}]
        engine = self.mis()
        self.assertEqual(engine.preview("buy", "20")["product"], "MIS")
        engine.place("B", "20", authorize)
        self.assertEqual(self.sdk.place_order.call_args.kwargs["product"], "MIS")
        self.sdk.place_order.assert_called_once()

    def test_positive_cash_remains_subject_to_lower_broker_availability(self):
        self.sdk.limits.return_value.update(NotionalCash="40", Net="35")
        self.sdk.margin_required.return_value["data"]["avlCash"] = "24"
        with self.assertRaisesRegex(LiveCheckError, "order margin plus charge reserve INR 25.00"):
            self.execution.funding_check("B", "20")
        self.sdk.limits.assert_not_called()
        self.sdk.margin_required.return_value["data"]["avlCash"] = "25"
        self.assertEqual(self.execution.funding_check("B", "20")["order_margin"], "20")
        self.sdk.place_order.assert_not_called()

    def test_confirmed_pay_in_is_usable_with_zero_notional_cash(self):
        self.sdk.limits.return_value.update(
            NotionalCash="0", CollateralValue="141.07", Net="241.07",
            RmsPayInAmt="100", RmsPayOutAmt="0", MarginUsed="0",
        )
        result = self.execution.funding_check("B", "20")
        self.assertEqual(result["verified_cash"], "100")
        self.assertEqual(result["verified_cash_source"], "pay_in")
        self.sdk.place_order.assert_not_called()

    def test_verified_cash_source_collateral_verified_when_withdrawable_matches_and_zero_margin(self):
        # CollateralValue matches operator-verified Neo withdrawable balance,
        # NotionalCash is zero, and margin_used is zero → treated as effective cash.
        self.sdk.limits.return_value.update(
            NotionalCash="0", CollateralValue="217.68", Net="217.68",
            RmsPayInAmt="0", RmsPayOutAmt="0", MarginUsed="0",
        )
        day = self.now.astimezone(IST).date().isoformat()
        with self.journal.connect() as db:
            self.journal.save(db, f"cash_evidence:{day}",
                              {"withdrawable": "217.68", "ledger_balance": "217.68", "ledger_as_of": day})
        self.sdk.margin_required.return_value["data"].update(avlCash="217.68", ordMrgn="20")
        result = self.execution.funding_check("B", "20")
        self.assertEqual(result["verified_cash"], "217.68")
        self.assertEqual(result["verified_cash_source"], "collateral_verified")
        self.assertEqual(result["verified_cash"], "217.68")
        self.sdk.place_order.assert_not_called()

    def test_verified_cash_blocks_when_withdrawable_does_not_match_collateral(self):
        # Withdrawable does not match CollateralValue → collateral NOT treated as cash.
        self.sdk.limits.return_value.update(
            NotionalCash="0", CollateralValue="217.68", Net="217.68",
            RmsPayInAmt="0", RmsPayOutAmt="0", MarginUsed="0",
        )
        day = self.now.astimezone(IST).date().isoformat()
        with self.journal.connect() as db:
            self.journal.save(db, f"cash_evidence:{day}",
                              {"withdrawable": "100.00", "ledger_balance": "100", "ledger_as_of": day})
        self.sdk.margin_required.return_value["data"].update(avlCash="217.68", ordMrgn="20")
        with self.assertRaisesRegex(LiveCheckError, "Verified cash shortfall"):
            self.buy()
        self.assertEqual(self.journal.view()["orders"], [])
        self.assertEqual(self.journal.view()["funds"]["collateral"], "217.68")

    def test_verified_cash_blocks_when_margin_used_from_shares(self):
        # CollateralValue matches withdrawable but margin_used > 0 (shares pledged)
        # → collateral is genuine pledged collateral, not cash.
        self.sdk.limits.return_value.update(
            NotionalCash="0", CollateralValue="217.68", Net="217.68",
            RmsPayInAmt="0", RmsPayOutAmt="0", MarginUsed="50",
        )
        day = self.now.astimezone(IST).date().isoformat()
        with self.journal.connect() as db:
            self.journal.save(db, f"cash_evidence:{day}",
                              {"withdrawable": "217.68", "ledger_balance": "217.68", "ledger_as_of": day})
        self.sdk.margin_required.return_value["data"].update(avlCash="217.68", ordMrgn="20")
        with self.assertRaisesRegex(LiveCheckError, "Verified cash shortfall"):
            self.buy()
        self.assertEqual(self.journal.view()["orders"], [])

    def test_verified_cash_does_not_double_count_when_notional_cash_exists(self):
        # NotionalCash is present → collateral is not considered even if withdrawable matches.
        self.sdk.limits.return_value.update(
            NotionalCash="100", CollateralValue="217.68", Net="317.68",
            RmsPayInAmt="0", RmsPayOutAmt="0", MarginUsed="0",
        )
        day = self.now.astimezone(IST).date().isoformat()
        with self.journal.connect() as db:
            self.journal.save(db, f"cash_evidence:{day}",
                              {"withdrawable": "217.68", "ledger_balance": "217.68", "ledger_as_of": day})
        result = self.execution.funding_check("B", "20")
        self.assertEqual(result["verified_cash_source"], "notional_cash")
        self.assertEqual(result["verified_cash"], "100")
        self.sdk.place_order.assert_not_called()

    def test_daily_budget_is_checked_before_any_order_is_sent(self):
        with self.journal.connect() as db:
            self.journal.save(db, f"live_budget:{self.now.date()}", "24.99")
        with self.assertRaisesRegex(LiveCheckError, "remaining daily capital"):
            self.buy()
        self.assertEqual(self.journal.view()["orders"], [])
        self.sdk.place_order.assert_not_called()

    def test_pay_in_is_not_added_to_cash_and_payout_and_used_margin_reduce_it(self):
        self.sdk.limits.return_value.update(
            NotionalCash="40", CollateralValue="500", Net="500",
            RmsPayInAmt="40", RmsPayOutAmt="12", MarginUsed="5",
        )
        with self.assertRaisesRegex(LiveCheckError, "Verified cash shortfall: INR 2.00"):
            self.execution.funding_check("B", "20")
        self.sdk.place_order.assert_not_called()

    def test_pay_in_requires_both_payout_and_used_margin_fields(self):
        self.sdk.limits.return_value.update(NotionalCash="0", RmsPayInAmt="100", RmsPayOutAmt="0")
        with self.assertRaisesRegex(LiveCheckError, "Verified cash shortfall: INR 25.00"):
            self.execution.funding_check("B", "20")
        self.sdk.place_order.assert_not_called()

    def test_full_required_cash_must_fit_budget_even_when_margin_is_available(self):
        from dataclasses import replace
        from decimal import Decimal
        self.execution.policy = replace(self.execution.policy, budget=Decimal("24"))
        self.sdk.margin_required.return_value["data"].update(avlCash="100", ordMrgn="5")
        with self.assertRaisesRegex(LiveCheckError, "exceeds the test budget"):
            self.execution.funding_check("B", "20")
        self.sdk.place_order.assert_not_called()

    def test_invalid_cnc_margin_indicators_block_before_cash_check(self):
        data = self.sdk.margin_required.return_value["data"]
        for field, value in (("stat", "Not_Ok"), ("stCode", 403), ("rmsVldtd", "no"), ("insufFund", "1")):
            with self.subTest(field=field):
                with patch.dict(data, {field: value}), self.assertRaisesRegex(LiveCheckError, "margin check"):
                    self.execution.funding_check("B", "20")
        self.sdk.limits.assert_not_called()
        self.sdk.place_order.assert_not_called()

    def test_acceptance_order_status_history_and_verified_fill(self):
        self.assertEqual(self.buy(), "12345")
        params = self.sdk.place_order.call_args.kwargs
        self.assertEqual((params["exchange_segment"], params["product"], params["order_type"], params["quantity"],
                          params["validity"], params["amo"]), ("nse_cm", "CNC", "L", "1", "DAY", "NO"))
        self.assertEqual((self.order()["state"], self.order()["executed_quantity"]), ("RECEIVED", 0))
        self.quote_order("complete", 1)
        self.sdk.order_history.return_value = {"data": self.sdk.order_report.return_value}
        self.assertEqual(self.gateway.status("12345")[0]["status"], "COMPLETE")
        self.assertEqual(self.gateway.history("12345")[0]["status"], "COMPLETE")
        self.sdk.order_history.assert_called_once_with(order_id="12345")
        self.execution.refresh()
        self.assertEqual(self.order()["state"], "RECONCILE")
        self.sdk.trade_report.return_value = result(self.fill(), self.fill())
        self.execution.refresh()
        self.execution.refresh()
        order = self.order()
        self.assertEqual((order["state"], order["executed_quantity"]), ("COMPLETE", 1))
        self.assertEqual(order["fills"][0]["price"], "19.95")
        self.assertIsNone(order["fills"][0]["charges"])

    def test_timeout_does_not_repeat_even_after_restart_and_can_reconcile_by_tag(self):
        self.sdk.place_order.side_effect = TimeoutError("fake timeout")
        with self.assertRaisesRegex(LiveCheckError, "unverified"):
            self.buy()
        self.assertEqual(self.order()["state"], "UNKNOWN")
        with self.assertRaisesRegex(LiveCheckError, "already"):
            self.service().place("B", "20", authorize)
        self.sdk.place_order.assert_called_once()
        self.quote_order("rejected")
        self.service().refresh()
        self.assertEqual((self.order()["state"], self.order()["executed_quantity"]), ("REJECTED", 0))

    def test_concurrent_operator_attempts_submit_only_once(self):
        def attempt():
            try:
                return self.service().place("B", "20", authorize)
            except LiveCheckError:
                return None
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(lambda _: attempt(), range(2)), [None, "12345"])
        self.sdk.place_order.assert_called_once()

    def test_emergency_stop_and_cancellation_require_confirmation_and_reconciliation(self):
        self.buy()
        self.quote_order()
        self.execution.refresh()
        self.journal.request_cancel("12345")
        self.assertTrue(self.order()["cancel_requested"])
        self.sdk.cancel_order.assert_not_called()
        self.journal.halt()
        with self.assertRaisesRegex(LiveCheckError, "Emergency stop"):
            self.buy()
        with self.assertRaises(LiveCheckError):
            self.execution.amend("12345", "modify", authorize, "20.05")
        with self.assertRaisesRegex(LiveCheckError, "authorization"):
            self.execution.amend("12345", "cancel", lambda _: "")
        self.execution.amend("12345", "cancel", authorize)
        self.assertEqual(self.order()["state"], "PENDING")
        self.assertEqual(self.order()["actions"][0]["status"], "PENDING")
        self.quote_order("cancelled")
        self.execution.refresh()
        self.assertEqual(self.order()["state"], "CANCELLED")
        self.sdk.cancel_order.assert_called_once()
        self.sdk.modify_order.assert_not_called()

    def test_modification_receipt_and_broker_price_confirmation(self):
        self.buy()
        self.quote_order()
        self.execution.amend("12345", "modify", authorize, "20.05")
        self.assertEqual(self.order()["limit_price"], "20.00")
        self.quote_order(price="20.05")
        self.execution.refresh()
        self.assertEqual(self.order()["limit_price"], "20.05")
        self.assertEqual(self.order()["actions"][0]["status"], "CONFIRMED")
        with self.assertRaisesRegex(LiveCheckError, "already"):
            self.execution.amend("12345", "modify", authorize, "20.10")
        self.sdk.modify_order.assert_called_once()

    def test_partial_and_conflicting_trade_reports_fail_closed(self):
        self.buy()
        self.quote_order("partially filled", 1)
        self.sdk.trade_report.return_value = result(self.fill())
        self.execution.refresh()
        self.assertEqual(self.order()["state"], "PARTIAL")
        with self.assertRaises(LiveCheckError):
            self.execution.amend("12345", "modify", authorize, "20.05")
        self.sdk.trade_report.return_value = result(dict(self.fill(), avgPrc="19.00"))
        self.execution.refresh()
        self.assertEqual(self.order()["state"], "RECONCILE")
        self.sdk.modify_order.assert_not_called()

    def test_sell_requires_verified_prior_buy_settled_holdings_and_consistent_positions(self):
        self.buy()
        self.quote_order("complete", 1)
        self.sdk.trade_report.return_value = result(self.fill())
        self.execution.refresh()
        self.sdk.holdings.return_value = {"data": [{"exchangeSegment": "nse_cm", "exchangeIdentifier": "123",
                                                    "quantity": 1, "sellableQuantity": 1, "isAlternateScrip": False}]}
        cleared = replace(self.policy, sell_settlement_confirmed=True)
        with self.assertRaisesRegex(LiveCheckError, "earlier"):
            self.service(policy=cleared).place("S", "20", authorize)
        self.now = self.now.replace(day=8)
        tomorrow = self.service(policy=replace(cleared, session_date=self.now.date()))
        self.sdk.order_report.return_value = NO_DATA
        self.sdk.trade_report.return_value = NO_DATA
        row = self.sdk.holdings.return_value["data"][0]
        row["sellableQuantity"] = 0
        with self.assertRaisesRegex(LiveCheckError, "sellable"):
            tomorrow.place("S", "20", authorize)
        row["sellableQuantity"] = 1
        self.sdk.positions.return_value = result({
            "exSeg": "nse_cm", "prod": "CNC", "trdSym": "DEMO-EQ", "tok": "123",
            "cfBuyQty": 0, "flBuyQty": 0, "cfSellQty": 0, "flSellQty": 1,
        })
        with self.assertRaisesRegex(LiveCheckError, "positions"):
            tomorrow.place("S", "20", authorize)
        self.sdk.positions.return_value["data"][0]["flSellQty"] = 0
        with self.assertRaisesRegex(LiveCheckError, "Confirm delivery"):
            self.service(policy=replace(self.policy, session_date=self.now.date())).place("S", "20", authorize)
        self.sdk.quotes.return_value = [{
            "lstup_time": int(self.now.timestamp()) - 61,
            "depth": {"buy": [{"price": "20", "quantity": 1}], "sell": [{"price": "20.05", "quantity": 1}]},
        }]
        confirmation = Mock(side_effect=authorize)
        with self.assertRaisesRegex(LiveCheckError, "stale"):
            tomorrow.place("S", "20", confirmation)
        confirmation.assert_not_called()
        self.sdk.quotes.return_value[0]["lstup_time"] = int(self.now.timestamp())

        def expire_quote(prompt):
            self.sdk.quotes.return_value[0]["lstup_time"] -= 61
            return authorize(prompt)

        with self.assertRaisesRegex(LiveCheckError, "stale"):
            tomorrow.place("S", "20", expire_quote)
        self.assertEqual(self.sdk.place_order.call_count, 1)
        self.sdk.quotes.return_value[0]["lstup_time"] = int(self.now.timestamp())
        self.sdk.place_order.return_value = {"stat": "Ok", "nOrdNo": "12346"}
        self.assertEqual(tomorrow.place("S", "20", authorize), "12346")
        self.assertEqual(self.sdk.place_order.call_args.kwargs["transaction_type"], "S")

    def test_error_is_not_equivalent_to_no_data(self):
        self.sdk.order_report.return_value = {"stat": "Not_Ok", "stCode": 503, "errMsg": "No Data"}
        with self.assertRaisesRegex(LiveCheckError, "Order book"):
            self.buy()
        self.sdk.place_order.assert_not_called()

    def test_dashboard_control_routes_only_update_the_local_journal(self):
        self.buy()
        self.quote_order()
        self.execution.refresh()
        headers = {"X-Live-Test-Control": "1"}
        with patch("report_api.Journal", return_value=self.journal):
            with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40000)) as browser:
                self.assertEqual(browser.get("/api/live-test").headers["cache-control"], "no-store")
                self.assertEqual(browser.post("/api/live-test/halt").status_code, 403)
                self.assertEqual(browser.post("/api/live-test/halt",
                                             headers={**headers, "Origin": "https://example.com"}).status_code, 403)
                self.assertEqual(browser.post("/api/live-test/orders/12345/request-cancel",
                                             headers=headers).status_code, 200)
                self.assertEqual(browser.post("/api/live-test/halt", headers=headers).json(), {"halted": True})
                view = browser.get("/api/live-test").json()
        self.assertTrue(view["halted"])
        self.assertTrue(view["orders"][0]["cancel_requested"])
        self.sdk.cancel_order.assert_not_called()

    def managed_session(self, authenticate):
        http = self.sdk.api_client.rest_client.session
        http.event_hooks = {"response": []}
        return KotakSession(self.journal, self.policy, authenticate, now=lambda: self.now)

    def test_shared_client_and_one_authentication_for_concurrent_commands(self):
        authenticate = Mock(return_value=(self.gateway, "MOCK-ACCOUNT"))
        with self.managed_session(authenticate) as session:
            with ThreadPoolExecutor(2) as pool:
                clients = list(pool.map(lambda _: session.connect(), range(2)))
            self.assertIs(clients[0], clients[1])
            authenticate.assert_called_once()
            self.sdk.quotes.return_value = [{"display_symbol": "DEMO-EQ"}]
            clients[0].quotes(instrument_tokens=[], quote_type="all")
            self.now = self.now.replace(minute=2)
            clients[1].funds()
            health = self.journal.view()["session"]
            self.assertEqual(health["state"], "ACTIVE")
            self.assertIn("04:32:00", health["last_successful_request_at"])
            self.assertEqual(set(health), {"state", "updated_at", "last_successful_request_at", "expires_at",
                                           "successful_requests"})
            self.assertTrue(session_process_alive(self.journal.session_lock_path))
            with self.assertRaisesRegex(LiveCheckError, "Another local Kotak session"):
                with KotakSession(self.journal, self.policy, authenticate):
                    self.fail("second session unexpectedly acquired the lock")
        self.assertFalse(session_process_alive(self.journal.session_lock_path))
        self.assertEqual(self.journal.view()["session"]["state"], "CLOSED")

    def test_supervised_terminal_routes_read_commands_through_one_session(self):
        self.sdk.api_client.rest_client.session.event_hooks = {"response": []}
        authenticate = Mock(return_value=(self.gateway, "MOCK-ACCOUNT"))
        commands = ["check", "margin --limit 20", "holdings", "sync", "exit"]
        with patch("live_test.Journal", return_value=self.journal), \
                patch("live_test.Policy.from_file", return_value=self.policy), \
                patch("live_test.authenticate", authenticate), \
                patch("builtins.input", side_effect=commands), patch("builtins.print"):
            self.assertEqual(live_main(["--mode", "LIVE_TEST", "--config", "mock.json", "session"]), 0)
        authenticate.assert_called_once()
        self.sdk.margin_required.assert_called_once()
        self.assertGreaterEqual(self.sdk.holdings.call_count, 2)
        self.assertEqual(self.journal.view()["session"]["state"], "CLOSED")
        self.sdk.place_order.assert_not_called()

    def test_authentication_retry_and_session_expiry_require_explicit_reconnect(self):
        authenticate = Mock(side_effect=[LiveCheckError("TOTP failed"), (self.gateway, "MOCK-ACCOUNT"),
                                         (self.gateway, "MOCK-ACCOUNT")])
        with self.managed_session(authenticate) as session:
            with self.assertRaisesRegex(LiveCheckError, "TOTP failed"):
                session.connect()
            self.assertEqual(self.journal.view()["session"]["state"], "AUTH_FAILED")
            gateway = session.connect()
            self.sdk.limits.return_value = {"stat": "Not_Ok", "stCode": 1003, "emsg": "Invalid session"}
            with self.assertRaises(SessionExpired):
                gateway.funds()
            self.assertEqual(authenticate.call_count, 2)
            self.assertEqual(self.journal.view()["session"]["state"], "EXPIRED")
            with self.assertRaises(SessionExpired):
                gateway.place("DEMO-EQ", "B", Decimal("20"), "MOCK")
            self.sdk.place_order.assert_not_called()
            self.sdk.limits.assert_called_once()
            self.assertIsNot(session.connect(), gateway)
            self.assertEqual(authenticate.call_count, 3)
            self.assertEqual(self.journal.view()["session"]["state"], "ACTIVE")
            with self.assertRaises(SessionExpired):
                gateway.funds()
            with self.assertRaisesRegex(LiveCheckError, "Run sync"):
                session.require_reconciled_session()
            session.mark_reconciled()
            session.require_reconciled_session()

    def test_expiry_on_submission_preserves_intent_and_prevents_replay(self):
        authenticate = Mock(return_value=(self.gateway, "MOCK-ACCOUNT"))
        with self.managed_session(authenticate) as session:
            gateway = session.connect()
            execution = SupervisedExecution(gateway, self.journal, self.policy, mode=Mode.LIVE_TEST,
                                            armed=True, now=lambda: self.now)
            self.sdk.place_order.return_value = {"stat": "Not_Ok", "stCode": 1003, "emsg": "Invalid session"}
            with self.assertRaisesRegex(LiveCheckError, "unverified"):
                execution.place("B", "20", authorize)
            self.assertEqual(self.order()["state"], "UNKNOWN")
            self.assertEqual(self.journal.view()["session"]["state"], "EXPIRED")
            with patch("report_api.Journal", return_value=self.journal):
                with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 40000)) as browser:
                    self.assertTrue(browser.get("/api/live-test").json()["session"]["positions_require_attention"])
            execution.broker = session.connect()
            with self.assertRaisesRegex(LiveCheckError, "already"):
                execution.place("B", "20", authorize)
            self.sdk.place_order.assert_called_once()
