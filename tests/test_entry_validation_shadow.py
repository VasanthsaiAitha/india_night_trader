"""Synthetic prospective entry-shadow regressions. All prices are fixtures."""

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from backend.analytics.entry_validation_shadow import EntryValidationShadow, summarize
from backend.core.market_time import IST
from backend.execution.paper.checkpoint import PaperCheckpoint, restore_books, save_books
from backend.execution.paper.controller import StrategyPaperSessionController
from backend.persistence.research_journal import ResearchJournal
from backend.research.service import ResearchService
from tests.test_independent_portfolios import crafted_candidate, make_independent
from tests.test_paper_strategy_bridge import FakeCache, instruments_fixture
from tests.test_paper_strategy_session import MutableClock, read_report, strategy_config, wait_for


def scan(symbol, at, stop, target, *, seconds=2, strategies=("vwap",)):
    candidate = crafted_candidate(symbol, "12345", strategies, stop=stop, target=target)
    candidate["provenance"] = {
        "source_candle_closed_at": (at - timedelta(seconds=100)).isoformat(),
    }
    return {
        "shadow_observed_at": (at - timedelta(seconds=seconds)).isoformat(),
        "candidates": [candidate],
    }


def quote(at, bid, ask):
    return {"timestamp": at.isoformat(), "bid_paise": bid, "ask_paise": ask}


def tick(session, shadow, current_scan, symbol, at, bid, ask):
    quotes = {symbol: quote(at, bid, ask)}
    result = session.process_quotes(quotes, at)
    if shadow is not None:
        shadow.consume(result["fills"], session.books_view(), quotes, current_scan,
                       max_quote_age_seconds=60, quote_source="synthetic_fixture")
    return result


class EntryValidationShadowTests(unittest.TestCase):
    def test_cross_session_stale_reentries_and_cooldown_tradeoff(self):
        fixtures = (
            ("ICICIBANK", datetime(2026, 12, 30, 9, 44, 18, 684908, tzinfo=IST),
             112.345, 1651.90, 1652.26, 165180, 165200, 165283, 165000, 165020),
            ("BHARTIARTL", datetime(2027, 1, 1, 13, 45, 27, 720000, tzinfo=IST),
             246.642, 1969.95, 1970.93, 196990, 197020, 197119, 196900, 196920),
            ("WINNER", datetime(2027, 1, 1, 14, 0, tzinfo=IST),
             2, 1969.95, 1970.93, 196990, 197020, 197119, 201000, 201020),
        )
        for symbol, at, age, initial_stop, stop, bid, ask, fill, exit_bid, exit_ask in fixtures:
            with self.subTest(symbol=symbol):
                snapshots = []
                for enabled in (False, True):
                    session = make_independent(("vwap",))
                    shadow = EntryValidationShadow() if enabled else None
                    initial = scan(symbol, at - timedelta(minutes=5), initial_stop, stop + 25)
                    session.accept_scan(initial)
                    first_at = at - timedelta(minutes=5)
                    tick(session, shadow, initial, symbol, first_at, ask + 140, ask + 160)

                    pending = scan(symbol, at, stop, stop + 25, seconds=age)
                    session.accept_scan(pending)
                    held_at = at - timedelta(seconds=age - 1)
                    held = tick(session, shadow, pending, symbol, held_at, ask + 140, ask + 160)
                    self.assertEqual(held["fills"], [])
                    reentry = tick(session, shadow, pending, symbol, at, bid, ask)
                    self.assertEqual([row["side"] for row in reentry["fills"]], ["SELL", "BUY"])
                    self.assertEqual(reentry["fills"][1]["price"], fill)

                    tick(session, shadow, pending, symbol, at + timedelta(seconds=15),
                         exit_bid, exit_ask)
                    snapshots.append(save_books(session))
                    if not enabled:
                        continue
                    first, second = shadow.snapshot(session.books_view())["entries"]
                    self.assertEqual(first["scan_age_seconds"], 2)
                    self.assertEqual(first["candle_age_seconds"], 100)
                    self.assertFalse(any(first["rules"].values()))
                    self.assertAlmostEqual(second["scan_age_seconds"], age)
                    self.assertEqual(second["quote_age_seconds"], 0)
                    self.assertEqual(second["rules"]["scan_age_over_60s"], age > 60)
                    self.assertEqual(second["rules"]["scan_age_over_120s"], age > 120)
                    self.assertEqual(second["rules"]["scan_age_over_180s"], age > 180)
                    for rule in ("stop_at_or_above_bid", "stop_at_or_above_ask",
                                 "strategy_stop_exit_within_5m", "portfolio_any_exit_within_30m",
                                 "strategy_one_stop_per_day", "portfolio_one_stop_per_day"):
                        self.assertTrue(second["rules"][rule], rule)
                    self.assertFalse(second["rules"]["stop_at_or_above_fill"])
                    self.assertEqual(second["prior_exit_ages_seconds"]["portfolio_stop_exit"], 0)
                    summary = summarize([first, second], [])
                    cooldown = next(row for row in summary["independent"]
                                    if row["rules"] == ("strategy_stop_exit_within_5m",))
                    self.assertEqual(cooldown["losing_trades_avoided"], int(exit_bid < bid))
                    self.assertEqual(cooldown["profitable_trades_missed"], int(exit_bid > bid))
                    self.assertEqual(cooldown["net_pnl_paise"], first["net_pnl_paise"])
                    self.assertTrue(summary["overlaps"])
                self.assertEqual(*snapshots)

    def test_evidence_costs_and_policy_scopes(self):
        symbol = "ICICIBANK"
        at = datetime(2026, 12, 30, 10, 0, tzinfo=IST)
        session = make_independent(("vwap",))
        setup = scan(symbol, at, 1649.00, 1675.00)
        session.accept_scan(setup)
        tick(session, None, setup, symbol, at, 165180, 165200)
        engine = session.books["vwap"]
        position = engine.open_positions[symbol]
        shadow = EntryValidationShadow()
        shadow._note_exit(symbol, "momentum", at - timedelta(minutes=5), "stop")
        shadow._note_exit(symbol, "vwap", at - timedelta(minutes=2), "target")
        kwargs = dict(scan_at=at - timedelta(seconds=60), candle_at=None,
                      max_quote_age_seconds=60, quote_source="synthetic_fixture",
                      slippage=engine._apply_slippage, fees=engine._estimate_fees)
        evidence = shadow.evaluate(position, "vwap", at, quote(at, 165180, 165200), **kwargs)
        rules = evidence["rules"]
        self.assertFalse(rules["scan_age_over_60s"])
        self.assertTrue(rules["scan_age_over_30s"])
        self.assertTrue(rules["strategy_any_exit_within_5m"])
        self.assertFalse(rules["strategy_stop_exit_within_15m"])
        self.assertFalse(rules["portfolio_stop_exit_within_5m"])
        self.assertTrue(rules["portfolio_stop_exit_within_15m"])
        self.assertFalse(rules["strategy_one_stop_per_day"])
        self.assertTrue(rules["portfolio_one_stop_per_day"])
        self.assertIn("source_candle_close_time", evidence["missing_evidence"])
        invalid = replace(position, stop_paise=position.entry_price_paise, target_paise=165180)
        invalid_row = shadow.evaluate(invalid, "vwap", at, quote(at, 165180, 165200), **kwargs)
        for rule in ("stop_at_or_above_fill", "target_reached_at_bid", "invalid_geometry"):
            self.assertTrue(invalid_row["rules"][rule])
        for unavailable in ({}, quote(at - timedelta(seconds=61), 160000, 160020)):
            row = shadow.evaluate(position, "vwap", at, unavailable, **kwargs)
            self.assertIsNone(row["rules"]["stop_at_or_above_bid"])
            self.assertIsNone(row["rules"]["stop_at_or_above_ask"])
            self.assertIsNone(row["costs"]["spread_paise_per_share"])
            self.assertIsNone(row["bid_paise"])
            self.assertIsNotNone(row["costs"]["expected_net_reward_paise"])

        costs = evidence["costs"]
        qty, fill = position.quantity, position.entry_price_paise
        self.assertEqual(costs["entry_slippage_paise_per_share"], fill - 165200)
        self.assertEqual(costs["spread_paise_per_share"], 20)
        for price, metric, sign in ((position.target_paise, "expected_net_reward_paise", 1),
                                    (position.stop_paise, "planned_loss_paise", -1)):
            modeled = engine._apply_slippage(price, "SELL")
            net = (modeled - fill) * qty - position.entry_fee_paise - engine._estimate_fees(
                symbol, "SELL", modeled, qty)
            self.assertEqual(costs[metric], sign * net)
        for bid, profitable in ((costs["break_even_bid_paise"], True),
                                (costs["break_even_bid_paise"] - 1, False)):
            modeled = engine._apply_slippage(bid, "SELL")
            proceeds = modeled * qty - engine._estimate_fees(symbol, "SELL", modeled, qty)
            self.assertEqual(proceeds >= position.cost_basis_paise, profitable)

    def test_checkpoint_restores_exit_history_and_duplicate_entries(self):
        symbol = "ICICIBANK"
        at = datetime(2026, 12, 30, 10, 0, tzinfo=IST)
        session = make_independent(("vwap",))
        shadow = EntryValidationShadow()
        first = scan(symbol, at, 1649, 1675)
        session.accept_scan(first)
        tick(session, shadow, first, symbol, at, 165180, 165200)
        tick(session, shadow, first, symbol, at, 164800, 164820)
        with tempfile.TemporaryDirectory() as folder:
            checkpoint = PaperCheckpoint(Path(folder))
            checkpoint.write({"books": save_books(session), "shadow": shadow.entries})
            saved = checkpoint.read()
        restarted = make_independent(("vwap",))
        restore_books(restarted, saved["books"])
        observer = EntryValidationShadow(saved["shadow"])
        observer.restore_exits(restarted.books_view())

        new = scan(symbol, at, 1649, 1675)
        restarted.accept_scan(new)
        result = tick(restarted, observer, new, symbol, at, 165180, 165200)
        observer.consume(result["fills"], restarted.books_view(), {}, {},
                         max_quote_age_seconds=60, quote_source="synthetic_fixture")
        first_row, second_row = observer.snapshot(restarted.books_view())["entries"]
        self.assertIsNotNone(first_row["net_pnl_paise"])
        self.assertIsNone(second_row["net_pnl_paise"])
        self.assertTrue(second_row["rules"]["strategy_one_stop_per_day"])
        self.assertEqual(second_row["quote_age_seconds"], 0)

    def test_controller_report_recovery_journal_and_baseline_equivalence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            journal = ResearchJournal(root / "research.sqlite3")
            results = []
            for enabled in (False, True):
                work = root / str(enabled)
                work.mkdir()
                config_path = work / "config.json"
                config_path.write_text(json.dumps(strategy_config()), encoding="utf-8")
                clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))

                def controller():
                    return StrategyPaperSessionController(
                        config_path, work / "quotes.json", work / "out",
                        cache_factory=FakeCache, instruments=instruments_fixture(),
                        now_fn=clock, poll_seconds=0.05, research_journal=journal,
                        entry_validation_shadow=enabled,
                    )

                first = controller()
                try:
                    first.start()
                    initial = wait_for(lambda: (row := read_report(first.report)) and row["fills"] and row)
                finally:
                    first.close()
                restarted = controller()
                try:
                    restarted.start()
                    clock.set(datetime(2026, 12, 15, 15, 5, 10, tzinfo=IST))
                    final = wait_for(lambda: (row := read_report(restarted.report))
                                     and len(row["fills"]) == 2 and row)
                finally:
                    restarted.close()
                strategy = final["strategy"]
                results.append((final["fills"], final["equity"], strategy["performance"]))
                if enabled:
                    captured = strategy["entry_validation_shadow"]["entries"]
                    self.assertEqual(len(captured), 1)
                    self.assertEqual(captured[0]["entry_id"], initial["strategy"]["entry_validation_shadow"]["entries"][0]["entry_id"])
                    self.assertEqual(captured[0]["net_pnl_paise"], final["fills"][1]["pnl"])
                    result = ResearchService(journal=journal).entry_validation_shadow(strategy["session_id"])
                    self.assertTrue(result["capture_available"])
                    self.assertEqual(result["cumulative"]["baseline"]["sample_size"], 1)
                    self.assertEqual(result["daily"]["2026-12-15"]["baseline"]["net_pnl_paise"], final["fills"][1]["pnl"])
                else:
                    self.assertNotIn("entry_validation_shadow", strategy)
            self.assertEqual(*results)


if __name__ == "__main__":
    unittest.main()
