"""Offline unit tests for Decimal strategy research analytics.

Pure data tests: no network, no broker connection, no filesystem writes.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from backend.analytics.strategy_research import (
    compare_portfolios,
    compute_metrics,
    normalize_trades,
)
from backend.core.market_time import IST
from backend.execution.paper.strategy_bridge import ClosedPaperTrade
from tests.test_paper_strategy_bridge import SYMBOL, make_engine, make_signal


def trade(
    *,
    symbol: str = "TEST-EQ",
    token: str = "12345",
    strategy: str = "opening_range",
    quantity: int = 10,
    entry: int = 10000,
    exit_: int = 10500,
    entry_fee: int = 50,
    exit_fee: int = 60,
    gross: int | None = None,
    exit_reason: str = "target",
    confidence: float = 0.7,
    entry_date: str = "2026-12-15",
    exit_date: str = "2026-12-15",
) -> dict:
    if gross is None:
        gross = (exit_ - entry) * quantity
    return {
        "symbol": symbol,
        "token": token,
        "strategy": strategy,
        "side": "BUY",
        "quantity": quantity,
        "entry_price_paise": entry,
        "exit_price_paise": exit_,
        "entry_date": entry_date,
        "exit_date": exit_date,
        "entry_fee_paise": entry_fee,
        "exit_fee_paise": exit_fee,
        "gross_pnl_paise": gross,
        "net_pnl_paise": gross - entry_fee - exit_fee,
        "exit_reason": exit_reason,
        "signal_confidence": confidence,
    }


class ComputeMetricsTests(unittest.TestCase):
    def test_independent_decimal_reference_for_win_loss_and_drawdown(self):
        start, peak, trough = map(Decimal, ("100000", "105000", "94500"))
        buy = Decimal("100") * 10
        win_proceeds, loss_proceeds = Decimal("105") * 10, Decimal("95") * 10
        fees = Decimal("1.10")
        win = trade()
        loss = trade(symbol="LOSS-EQ", exit_=9500, exit_reason="stop")
        metrics = compute_metrics(
            [win, loss], starting_capital_paise=int(start * 100),
            equity_curve_paise=[int(value * 100) for value in (start, peak, trough)],
        )
        self.assertEqual(win_proceeds - buy, Decimal("50"))
        self.assertEqual(loss_proceeds - buy, Decimal("-50"))
        self.assertEqual(Decimal(str(metrics["average_win_inr"])), win_proceeds - buy - fees)
        self.assertEqual(Decimal(str(metrics["average_loss_inr"])), loss_proceeds - buy - fees)
        self.assertEqual(Decimal(str(metrics["net_pnl_inr"])), -2 * fees)
        self.assertEqual(Decimal(str(metrics["max_drawdown_pct"])), (peak - trough) * 100 / peak)

    def test_ordered_streaks_holding_time_and_r_with_decimal_references(self):
        start = datetime(2026, 12, 15, 10, tzinfo=IST)
        trades = []
        for index, outcome in enumerate((50, 50, 0, -25, -25), 1):
            row = trade(symbol=f"TEST{index}-EQ", gross=outcome * 100, entry_fee=0, exit_fee=0)
            row.update(entry_at=start.isoformat(), exit_at=(start + timedelta(minutes=index)).isoformat(),
                       planned_risk_paise=2500)
            trades.append(row)
        result = compute_metrics(
            list(reversed(trades)), starting_capital_paise=10_000_000,
            deployed_paise=2_500_000, daily_realized_paise=-30_000, daily_loss_limit_paise=20_000,
        )
        self.assertEqual(result["max_consecutive_wins"], 2)
        self.assertEqual(result["max_consecutive_losses"], 2)
        self.assertEqual(result["average_holding_seconds"], 180)
        self.assertEqual(result["average_realized_r"], 0.4)
        self.assertEqual(result["capital_utilization_pct"], 25)
        self.assertEqual(result["daily_loss_limit_utilization_pct"], 150)
        trades[-2] = dict(trades[-2], planned_risk_paise=None, exit_at=None)
        result = compute_metrics(trades, starting_capital_paise=10_000_000)
        for key in ("average_realized_r", "average_holding_seconds", "max_consecutive_wins"):
            self.assertIsNone(result[key])
            self.assertIn(key, result["unavailable_metrics"])

    def test_engine_fill_cash_fees_equity_and_recorded_risk_against_decimal_ledger(self):
        def fees(turnover, *, sell):
            # Independent oracle using the documented modeled MIS levy rates.
            levy = Decimal("0.00025") if sell else Decimal("0.00003")
            return (turnover * (Decimal("0.0000317") * Decimal("1.18") + levy)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

        engine = make_engine()
        now = datetime(2026, 12, 15, 10, tzinfo=IST)
        signal = make_signal(side="BUY", entry_inr=100, stop_inr=95, target_inr=105)
        proposal = engine.process_signal(signal, now=now)
        position = engine.execute_proposal(replace(proposal, quantity=10))
        buy, sell = Decimal("100.05") * 10, Decimal("104.95") * 10
        buy_fee, sell_fee = fees(buy, sell=False), fees(sell, sell=True)
        cash = Decimal("10000") - buy - buy_fee
        stop_turnover = Decimal("950")
        risk = buy - stop_turnover + buy_fee + fees(stop_turnover, sell=True)
        self.assertEqual(position.entry_price_paise, 10005)
        self.assertEqual(position.cost_basis_paise, int((buy + buy_fee) * 100))
        self.assertEqual(engine.cash_paise, int(cash * 100))
        self.assertEqual(position.planned_risk_paise, int(risk * 100))
        marked = cash + sell - sell_fee
        self.assertEqual(engine.marked_equity_paise({SYMBOL: 10500}), int(marked * 100))
        self.assertEqual(engine.unrealized_pnl_paise({SYMBOL: 10500}), int((marked - 10000) * 100))
        closed, = engine.check_exits({SYMBOL: 10500}, now + timedelta(seconds=90))
        gross, net = sell - buy, sell - buy - buy_fee - sell_fee
        self.assertEqual(closed.exit_price_paise, 10495)
        self.assertEqual(closed.gross_pnl_paise, int(gross * 100))
        self.assertEqual(closed.net_pnl_paise, int(net * 100))
        self.assertEqual(closed.planned_risk_paise, int(risk * 100))
        self.assertEqual(engine.cash_paise, int(marked * 100))
        self.assertEqual(engine.fees_paid_paise, int((buy_fee + sell_fee) * 100))
        self.assertEqual(engine.daily_reserved_paise[now.date()], 0)
        result = compute_metrics([closed], starting_capital_paise=1_000_000)
        self.assertEqual(result["average_holding_seconds"], 90)
        self.assertEqual(Decimal(str(result["average_realized_r"])),
                         (net / risk).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))
        self.assertEqual(engine.check_exits({SYMBOL: 10500}, now + timedelta(seconds=91)), [])
        self.assertEqual(engine.cash_paise, int(marked * 100))

    def test_exact_decimal_accounting_counts_fees_once_without_double_slippage(self):
        win = trade(
            quantity=10, entry=10000, exit_=10500, entry_fee=50, exit_fee=60,
            exit_reason="target",
        )
        loss = trade(
            symbol="LOSS-EQ", quantity=5, entry=20000, exit_=19000,
            entry_fee=40, exit_fee=45, exit_reason="stop",
        )
        win.update(entry_at="2026-12-15T10:00:00+05:30",
                   exit_at="2026-12-15T10:01:00+05:30", planned_risk_paise=2500)
        loss.update(entry_at="2026-12-15T10:01:00+05:30",
                    exit_at="2026-12-15T10:03:00+05:30", planned_risk_paise=2500)
        metrics = compute_metrics(
            [win, loss],
            starting_capital_paise=1_000_000,
            equity_curve_paise=[1_000_000, 1_020_000, 900_000, 980_000],
            deployed_paise=0,
            daily_realized_paise=-195,
            daily_loss_limit_paise=50000,
            open_positions=0,
        )
        self.assertEqual(metrics["total_trades"], 2)
        self.assertEqual(metrics["winning_trades"], 1)
        self.assertEqual(metrics["losing_trades"], 1)
        self.assertEqual(metrics["breakeven_trades"], 0)
        self.assertEqual(metrics["win_rate"], 0.5)
        self.assertEqual(metrics["gross_pnl_paise"], 0)
        self.assertEqual(metrics["fees_paise"], 195)
        self.assertEqual(metrics["net_pnl_paise"], -195)
        self.assertEqual(metrics["gross_pnl_inr"], 0.0)
        self.assertEqual(metrics["fees_inr"], 1.95)
        self.assertEqual(metrics["net_pnl_inr"], -1.95)
        self.assertEqual(metrics["average_win_inr"], 48.9)
        self.assertEqual(metrics["average_loss_inr"], -50.85)
        self.assertEqual(metrics["profit_factor"], 0.9617)
        self.assertEqual(metrics["expectancy_inr"], -0.98)
        self.assertEqual(metrics["return_pct"], -0.02)
        self.assertEqual(metrics["max_drawdown_inr"], 1200.0)
        self.assertEqual(metrics["max_drawdown_pct"], 11.76)
        self.assertEqual(metrics["exit_reasons"], {"stop": 1, "target": 1})
        self.assertEqual(metrics["evidence_level"], "sufficient")
        self.assertFalse(metrics["insufficient_evidence"])
        self.assertEqual(metrics["unavailable_metrics"], {})
        self.assertEqual(metrics["accounting"], "decimal_paise")
        self.assertEqual(metrics["starting_capital_inr"], 10000.0)
        self.assertIn("fees_inr", metrics["formulas"])
        self.assertIn("net_pnl_inr", metrics["formulas"])
        # Gross minus fees exactly equals net: fees are never counted twice and
        # modeled slippage (already inside fill prices) is never deducted again.
        self.assertEqual(
            metrics["gross_pnl_paise"] - metrics["fees_paise"],
            metrics["net_pnl_paise"],
        )
        self.assertIn("slippage is already embedded", metrics["formulas"]["net_pnl_inr"])

    def test_fee_paid_and_unrealized_overrides_are_reported_separately(self):
        metrics = compute_metrics(
            [trade()],
            starting_capital_paise=1_000_000,
            equity_curve_paise=[1_000_000, 1_004_000],
            open_positions=1,
            unrealized_pnl_paise=250,
            fees_paid_paise=500,
            realized_pnl_paise=4890,
        )
        self.assertEqual(metrics["fees_inr"], 1.1)  # closed round-trip fees only
        self.assertEqual(metrics["fees_paid_inr"], 5.0)  # includes open entry fee
        self.assertEqual(metrics["realized_pnl_inr"], 48.9)
        self.assertEqual(metrics["unrealized_pnl_inr"], 2.5)
        self.assertEqual(metrics["open_positions"], 1)

    def test_zero_trades_returns_explicit_unavailable_metrics(self):
        metrics = compute_metrics(
            [],
            starting_capital_paise=1_000_000,
            equity_curve_paise=[],
            open_positions=0,
            fees_paid_paise=0,
            realized_pnl_paise=0,
        )
        self.assertEqual(metrics["total_trades"], 0)
        for field in (
            "win_rate", "average_win_inr", "average_loss_inr", "profit_factor",
            "expectancy_inr", "return_pct", "max_drawdown_inr", "max_drawdown_pct",
            "unrealized_pnl_inr",
        ):
            self.assertIsNone(metrics[field], field)
        self.assertEqual(metrics["fees_inr"], 0.0)
        self.assertEqual(metrics["net_pnl_inr"], 0.0)
        self.assertEqual(metrics["fees_paid_inr"], 0.0)
        self.assertEqual(metrics["realized_pnl_inr"], 0.0)
        self.assertEqual(metrics["evidence_level"], "none")
        self.assertTrue(metrics["insufficient_evidence"])
        for field in (
            "win_rate", "average_win_inr", "average_loss_inr", "profit_factor",
            "expectancy_inr", "return_pct", "max_drawdown_inr", "max_drawdown_pct",
        ):
            self.assertIn(field, metrics["unavailable_metrics"])

    def test_all_wins_leaves_profit_factor_and_average_loss_unavailable(self):
        metrics = compute_metrics(
            [trade()],
            starting_capital_paise=1_000_000,
            equity_curve_paise=(),
        )
        self.assertEqual(metrics["win_rate"], 1.0)
        self.assertEqual(metrics["winning_trades"], 1)
        self.assertEqual(metrics["average_win_inr"], 48.9)
        self.assertIsNone(metrics["average_loss_inr"])
        self.assertIsNone(metrics["profit_factor"])
        self.assertIsNone(metrics["max_drawdown_inr"])
        self.assertIsNone(metrics["max_drawdown_pct"])
        self.assertIn("average_loss_inr", metrics["unavailable_metrics"])
        self.assertIn("profit_factor", metrics["unavailable_metrics"])
        self.assertIn("max_drawdown_inr", metrics["unavailable_metrics"])
        self.assertEqual(metrics["evidence_level"], "limited")
        self.assertFalse(metrics["insufficient_evidence"])

    def test_all_losses_has_zero_profit_factor_and_unavailable_average_win(self):
        metrics = compute_metrics(
            [trade(entry=10500, exit_=10000, exit_reason="stop")],
            starting_capital_paise=1_000_000,
            equity_curve_paise=[1_000_000, 900_000],
        )
        self.assertEqual(metrics["winning_trades"], 0)
        self.assertEqual(metrics["losing_trades"], 1)
        self.assertEqual(metrics["win_rate"], 0.0)
        self.assertIsNone(metrics["average_win_inr"])
        self.assertEqual(metrics["average_loss_inr"], -51.1)
        self.assertEqual(metrics["profit_factor"], 0.0)
        self.assertIn("average_win_inr", metrics["unavailable_metrics"])
        self.assertNotIn("profit_factor", metrics["unavailable_metrics"])
        self.assertEqual(metrics["max_drawdown_inr"], 1000.0)
        self.assertEqual(metrics["max_drawdown_pct"], 10.0)

    def test_breakeven_trade_is_neither_win_nor_loss(self):
        flat = trade(
            quantity=1, entry=10000, exit_=10005, entry_fee=2, exit_fee=3,
            exit_reason="strategy_exit",
        )
        metrics = compute_metrics(
            [flat], starting_capital_paise=100_000, equity_curve_paise=[100_000, 100_000]
        )
        self.assertEqual(metrics["total_trades"], 1)
        self.assertEqual(metrics["breakeven_trades"], 1)
        self.assertEqual(metrics["winning_trades"], 0)
        self.assertEqual(metrics["losing_trades"], 0)
        self.assertEqual(metrics["win_rate"], 0.0)
        self.assertEqual(metrics["net_pnl_paise"], 0)
        self.assertEqual(metrics["fees_paise"], 5)
        self.assertIsNone(metrics["profit_factor"])
        self.assertIsNone(metrics["average_win_inr"])
        self.assertIsNone(metrics["average_loss_inr"])

    def test_drawdown_includes_starting_capital_as_initial_peak(self):
        metrics = compute_metrics(
            [trade(exit_reason="target")],
            starting_capital_paise=100_000,
            equity_curve_paise=[95_000, 90_000, 110_000, 105_000],
        )
        self.assertEqual(metrics["max_drawdown_inr"], 100.0)
        self.assertEqual(metrics["max_drawdown_pct"], 10.0)

    def test_single_point_curve_marks_drawdown_unavailable(self):
        metrics = compute_metrics(
            [trade()],
            starting_capital_paise=100_000,
            equity_curve_paise=[100_000],
        )
        self.assertIsNone(metrics["max_drawdown_inr"])
        self.assertIsNone(metrics["max_drawdown_pct"])
        self.assertIn("max_drawdown_inr", metrics["unavailable_metrics"])
        self.assertEqual(metrics["evidence_level"], "limited")

    def test_zero_starting_capital_leaves_return_pct_unavailable(self):
        metrics = compute_metrics(
            [trade()],
            starting_capital_paise=0,
            equity_curve_paise=[0, 0],
        )
        self.assertIsNone(metrics["return_pct"])
        self.assertIn("return_pct", metrics["unavailable_metrics"])
        self.assertIn("max_drawdown_pct", metrics["unavailable_metrics"])

    def test_unknown_exit_reason_is_grouped_explicitly(self):
        metrics = compute_metrics(
            [trade(exit_reason="")], starting_capital_paise=100_000
        )
        self.assertEqual(metrics["exit_reasons"], {"unknown": 1})

    def test_closed_trade_objects_normalize_identically_to_mappings(self):
        from datetime import date

        closed = ClosedPaperTrade(
            symbol="TEST-EQ", token="12345", strategy="momentum", side="BUY",
            quantity=10, entry_price_paise=10000, exit_price_paise=10500,
            entry_date=date(2026, 12, 3), exit_date=date(2026, 12, 15),
            entry_fee_paise=50, exit_fee_paise=60, gross_pnl_paise=5000,
            exit_reason="target", signal_confidence=0.7,
        )
        rows = normalize_trades([closed])
        self.assertEqual(rows[0]["net_pnl_paise"], 4890)
        self.assertEqual(rows[0]["total_fees_paise"], 110)
        self.assertEqual(rows[0]["entry_date"], "2026-12-03")
        from_object = compute_metrics([closed], starting_capital_paise=1_000_000)
        from_mapping = compute_metrics(
            [trade(exit_date="2026-12-15")], starting_capital_paise=1_000_000
        )
        for field in (
            "total_trades", "gross_pnl_paise", "fees_paise", "net_pnl_paise",
            "win_rate", "profit_factor", "return_pct",
        ):
            self.assertEqual(from_object[field], from_mapping[field], field)

    def test_invalid_trade_fields_raise_instead_of_fabricating_values(self):
        with self.assertRaises((TypeError, ValueError)):
            compute_metrics(
                [{"symbol": "X", "entry_price_paise": "not-a-number"}],
                starting_capital_paise=100_000,
            )
        with self.assertRaises(ValueError):
            compute_metrics([], starting_capital_paise=Decimal("NaN"))


class ComparePortfoliosTests(unittest.TestCase):
    @staticmethod
    def metrics(trades: int, net_pnl: float = 0.0, return_pct: float | None = None) -> dict:
        return {
            "total_trades": trades,
            "winning_trades": trades,
            "losing_trades": 0,
            "win_rate": 1.0 if trades else None,
            "gross_pnl_inr": net_pnl,
            "fees_inr": 0.0,
            "net_pnl_inr": net_pnl,
            "profit_factor": None,
            "expectancy_inr": None,
            "return_pct": return_pct,
            "max_drawdown_inr": None,
            "open_positions": 0,
            "insufficient_evidence": trades == 0,
        }

    def test_empty_comparison_is_explicit(self):
        payload = compare_portfolios({})
        self.assertEqual(payload["comparison_status"], "no_portfolios")
        self.assertEqual(payload["portfolios"], [])
        self.assertEqual(payload["ranking"], [])
        self.assertTrue(payload["ranking_withheld"])
        self.assertFalse(payload["auto_promoted"])
        self.assertEqual(payload["promotion"], "research_only_not_promoted")

    def test_all_portfolios_without_trades_withhold_ranking(self):
        payload = compare_portfolios({
            "opening_range": {"metrics": self.metrics(0)},
            "momentum": {"metrics": self.metrics(0)},
        })
        self.assertEqual(payload["comparison_status"], "insufficient_evidence")
        self.assertEqual(payload["insufficient_portfolios"], ["momentum", "opening_range"])
        self.assertEqual(payload["ranking"], [])
        self.assertTrue(payload["ranking_withheld"])
        self.assertTrue(all(row["insufficient_evidence"] for row in payload["portfolios"]))
        self.assertTrue(all(not row["eligible"] for row in payload["portfolios"]))
        self.assertTrue(all("No closed trades." in row["evidence_reasons"]
                            for row in payload["portfolios"]))

    def test_partial_insufficient_evidence_withholds_ranking(self):
        payload = compare_portfolios({
            "vwap": {"metrics": self.metrics(0)},
            "opening_range": {"metrics": self.metrics(2, 150.0, 1.5)},
        })
        self.assertEqual(payload["comparison_status"], "partial_insufficient_evidence")
        self.assertEqual(payload["insufficient_portfolios"], ["vwap"])
        self.assertEqual(payload["ranking"], [])
        self.assertTrue(payload["ranking_withheld"])
        self.assertIn("vwap", payload["comparison_note"])
        rows = {row["strategy"]: row for row in payload["portfolios"]}
        self.assertFalse(rows["opening_range"]["insufficient_evidence"])
        self.assertTrue(rows["opening_range"]["eligible"])
        self.assertTrue(rows["vwap"]["insufficient_evidence"])
        self.assertEqual(rows["opening_range"]["net_pnl_inr"], 150.0)
        self.assertEqual(rows["opening_range"]["return_pct"], 1.5)
        self.assertFalse(payload["auto_promoted"])

    def test_available_comparison_ranks_without_pooling_or_promotion(self):
        payload = compare_portfolios({
            "opening_range": {"metrics": self.metrics(2, 100.0, 1.0)},
            "momentum": {"metrics": self.metrics(4, 250.0, 2.0)},
            "vwap": {"metrics": self.metrics(1, 100.0, 5.0)},
        })
        self.assertEqual(payload["comparison_status"], "available")
        self.assertEqual(payload["insufficient_portfolios"], [])
        self.assertEqual(payload["ranking"], ["momentum", "vwap", "opening_range"])
        self.assertFalse(payload["ranking_withheld"])
        self.assertFalse(payload["auto_promoted"])
        self.assertEqual(payload["promotion"], "research_only_not_promoted")
        self.assertEqual(len(payload["portfolios"]), 3)
        self.assertTrue(any("never combined" in line for line in payload["disclosures"]))
        self.assertTrue(any("automatically promoted" in line.lower()
                            for line in payload["disclosures"]))

    def test_minimum_trade_threshold_marks_low_evidence_as_insufficient(self):
        payload = compare_portfolios(
            {
                "opening_range": {"metrics": self.metrics(2, 100.0)},
                "momentum": {"metrics": self.metrics(3, 200.0)},
            },
            min_trades_for_evidence=3,
        )
        self.assertEqual(payload["comparison_status"], "partial_insufficient_evidence")
        self.assertEqual(payload["insufficient_portfolios"], ["opening_range"])
        self.assertEqual(payload["min_trades_for_evidence"], 3)
        row = next(item for item in payload["portfolios"]
                   if item["strategy"] == "opening_range")
        self.assertIn("Only 2 closed trade(s); at least 3 required", row["evidence_reasons"][0])
        self.assertEqual(payload["ranking"], [])

    def test_portfolio_metrics_can_be_supplied_directly(self):
        payload = compare_portfolios({
            "momentum": self.metrics(1, 10.0, 0.5),
            "vwap": self.metrics(1, 5.0, 0.2),
        })
        self.assertEqual(payload["comparison_status"], "available")
        self.assertEqual(payload["ranking"], ["momentum", "vwap"])


if __name__ == "__main__":
    unittest.main()
