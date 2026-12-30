"""Isolated independent PAPER strategy portfolios and shared quote snapshots.

All tests use in-memory candles, validated quote mappings and a mocked clock.
No broker SDK or network call is opened and no real order exists.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

from backend.execution.paper.controller import StrategyPaperSessionController
from backend.execution.paper.independent import (
    DEFAULT_EVALUATION_MODE,
    EVALUATION_MODES,
    INDEPENDENT_PORTFOLIO_DEFAULTS,
    PortfolioSettings,
    resolve_portfolio_settings,
    resolve_portfolios,
    validate_portfolio_overrides,
)
from backend.execution.paper.independent_session import (
    IndependentPaperSession,
    _freeze_quotes,
)
from backend.execution.paper.strategy_bridge import (
    PaperStrategySession,
    validate_strategy_config,
)
from backend.persistence.research_journal import ResearchJournal
from live_execution import IST
from tests.test_paper_strategy_bridge import (
    FakeCache,
    SIGNAL_DATE,
    SESSION_DATE,
    SYMBOL,
    TOKEN,
    instruments_fixture,
    make_candle,
    minute_candles,
    daily_candles,
)
from tests.test_paper_strategy_session import (
    MutableClock,
    read_report,
    strategy_config,
    wait_for,
)

SYMBOL2 = "TEST2-EQ"
TOKEN2 = "67890"
SYMBOL3 = "TEST3-EQ"
TOKEN3 = "11223"
NOW = datetime(2026, 12, 15, 10, 0, tzinfo=IST)


def crafted_candidate(symbol: str, token: str, strategies, *,
                      side: str = "BUY", entry: float = 10.0,
                      stop: float = 9.5, target: float = 11.0) -> dict:
    return {
        "symbol": symbol,
        "token": token,
        "signals": [
            {
                "strategy": name,
                "side": side,
                "confidence": 0.8,
                "entry_inr": entry,
                "stop_inr": stop,
                "target_inr": target,
                "reason": f"crafted {side} for {name}",
                "as_of": SIGNAL_DATE.isoformat(),
            }
            for name in strategies
        ],
    }


def quote_row(bid: int, ask: int) -> dict:
    return {
        "bid_paise": bid,
        "ask_paise": ask,
        "bid": bid / 100,
        "ask": ask / 100,
        "timestamp": NOW.isoformat(),
    }


def make_independent(strategies=("opening_range", "momentum", "vwap"),
                     settings=None) -> IndependentPaperSession:
    return IndependentPaperSession(
        FakeCache(),
        instruments_fixture(),
        as_of=SIGNAL_DATE,
        session_date=SESSION_DATE,
        strategies=strategies,
        portfolio_settings=settings,
        slippage_bps=5,
    )


class IndependentConfigTests(unittest.TestCase):
    def test_default_config_preserves_shared_mode_and_has_no_portfolios_key(self):
        self.assertEqual(DEFAULT_EVALUATION_MODE, "shared")
        self.assertEqual(EVALUATION_MODES, ("shared", "independent"))
        config = validate_strategy_config(None)
        self.assertEqual(config, {
            "enabled": False,
            "strategies": ["opening_range", "momentum", "vwap"],
            "max_concurrent_positions": 1,
            "signal_mode": "historical",
            "evaluation_mode": "shared",
        })
        self.assertNotIn("portfolios", config)

    def test_independent_default_portfolio_settings_are_isolated_objects(self):
        self.assertEqual(INDEPENDENT_PORTFOLIO_DEFAULTS, {
            "starting_capital_inr": Decimal("100000.00"),
            "max_position_inr": Decimal("25000.00"),
            "risk_per_entry_inr": Decimal("1000.00"),
            "daily_loss_inr": Decimal("2000.00"),
            "max_entries_per_day": 5,
            "max_concurrent_positions": 2,
        })
        resolved = resolve_portfolios(("opening_range", "momentum", "vwap"))
        self.assertEqual(set(resolved), {"opening_range", "momentum", "vwap"})
        for name, item in resolved.items():
            self.assertIsInstance(item, PortfolioSettings)
            self.assertEqual(item.strategy, name)
            self.assertEqual(item.starting_capital_inr, Decimal("100000.00"))
            self.assertEqual(item.max_position_inr, Decimal("25000.00"))
            self.assertEqual(item.risk_per_entry_inr, Decimal("1000.00"))
            self.assertEqual(item.daily_loss_inr, Decimal("2000.00"))
            self.assertEqual(item.max_entries_per_day, 5)
            self.assertEqual(item.max_concurrent_positions, 2)
            self.assertEqual(item.source, "independent_default")
            self.assertEqual(item.starting_capital_paise(), 10_000_000)
        self.assertIsNot(resolved["opening_range"], resolved["momentum"])

        overridden = resolve_portfolios(
            ("opening_range", "momentum"),
            {"momentum": {"starting_capital_inr": 120000, "max_entries_per_day": 3}},
        )
        self.assertEqual(overridden["momentum"].starting_capital_inr, Decimal("120000"))
        self.assertEqual(overridden["momentum"].max_entries_per_day, 3)
        self.assertEqual(overridden["momentum"].source, "configured")
        self.assertEqual(overridden["opening_range"].starting_capital_inr, Decimal("100000"))
        self.assertEqual(overridden["opening_range"].source, "independent_default")

    def test_independent_mode_validates_optional_portfolio_overrides(self):
        config = validate_strategy_config({
            "enabled": True,
            "strategies": ["opening_range", "momentum"],
            "evaluation_mode": "independent",
            "portfolios": {
                "opening_range": {
                    "starting_capital_inr": 150000,
                    "max_position_inr": 30000,
                    "risk_per_entry_inr": 1200,
                    "daily_loss_inr": 2500,
                    "max_entries_per_day": 4,
                    "max_concurrent_positions": 2,
                },
                "momentum": {"starting_capital_inr": 80000},
            },
        })
        self.assertEqual(config["evaluation_mode"], "independent")
        self.assertEqual(config["portfolios"]["opening_range"]["starting_capital_inr"], 150000.0)
        self.assertEqual(config["portfolios"]["opening_range"]["max_entries_per_day"], 4)
        self.assertEqual(config["portfolios"]["momentum"], {"starting_capital_inr": 80000.0})

        without_overrides = validate_strategy_config({
            "enabled": True,
            "strategies": ["vwap"],
            "evaluation_mode": "independent",
        })
        self.assertNotIn("portfolios", without_overrides)

    def test_shared_mode_rejects_portfolio_overrides(self):
        with self.assertRaisesRegex(ValueError, "only valid when evaluation_mode is independent"):
            validate_strategy_config({
                "enabled": True,
                "strategies": ["opening_range"],
                "evaluation_mode": "shared",
                "portfolios": {"opening_range": {"starting_capital_inr": 1000}},
            })
        with self.assertRaisesRegex(ValueError, "only valid when evaluation_mode is independent"):
            validate_portfolio_overrides(
                {"opening_range": {"starting_capital_inr": 1000}},
                ["opening_range"],
                "shared",
            )

    def test_portfolio_override_validation_rejects_bad_shapes_and_values(self):
        invalid = [
            "not-a-mapping",
            {"unknown_strategy": {"starting_capital_inr": 1000}},
            {"opening_range": "not-a-mapping"},
            {"opening_range": {"unknown_field": 1}},
            {"opening_range": {"starting_capital_inr": True}},
            {"opening_range": {"starting_capital_inr": 0}},
            {"opening_range": {"starting_capital_inr": -5}},
            {"opening_range": {"starting_capital_inr": "NaN"}},
            {"opening_range": {"max_position_inr": "Infinity"}},
            {"opening_range": {"risk_per_entry_inr": 0}},
            {"opening_range": {"daily_loss_inr": -1}},
            {"opening_range": {"max_entries_per_day": True}},
            {"opening_range": {"max_entries_per_day": 0}},
            {"opening_range": {"max_entries_per_day": 101}},
            {"opening_range": {"max_entries_per_day": 2.5}},
            {"opening_range": {"max_concurrent_positions": 0}},
            {"opening_range": {"max_concurrent_positions": 101}},
        ]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_portfolio_overrides(value, ["opening_range", "momentum"], "independent")
        self.assertEqual(validate_portfolio_overrides(None, ["opening_range"], "independent"), {})

    def test_resolved_portfolio_rejects_nonpositive_money(self):
        with self.assertRaises(ValueError):
            resolve_portfolio_settings("momentum", {"starting_capital_inr": 0})
        with self.assertRaises(ValueError):
            resolve_portfolio_settings("momentum", {"max_entries_per_day": 0})
        valid = resolve_portfolio_settings(
            "momentum", {"starting_capital_inr": "50000.25", "max_concurrent_positions": 2}
        )
        self.assertEqual(valid.starting_capital_paise(), 5_000_025)


class IndependentSessionTests(unittest.TestCase):
    def test_scan_runs_once_and_books_share_the_same_signal_feed(self):
        session = make_independent()
        self.assertEqual(session.evaluation_mode, "independent")
        self.assertEqual(list(session.books), ["opening_range", "momentum", "vwap"])
        for engine in session.books.values():
            self.assertIs(engine.signal_feed, session.signal_feed)
        with patch.object(
            session.signal_feed, "scan", wraps=session.signal_feed.scan
        ) as scan:
            result = session.run_scan()
            scan.assert_called_once()
        self.assertIs(session.last_scan, result)
        self.assertIn("candidates", result)
        self.assertEqual(session.status()["evaluation_mode"], "independent")

    def test_frozen_snapshot_is_immutable_and_isolated_from_caller_mutation(self):
        raw = {SYMBOL: dict(quote_row(1000, 1005))}
        snapshot = _freeze_quotes(raw)
        with self.assertRaises(TypeError):
            snapshot[SYMBOL] = quote_row(1, 2)  # type: ignore[index]
        with self.assertRaises(TypeError):
            snapshot[SYMBOL]["bid_paise"] = 1  # type: ignore[index]
        self.assertEqual(snapshot[SYMBOL]["bid_paise"], 1000)

        session = make_independent()
        quotes = {SYMBOL: quote_row(1000, 1005)}
        session.last_scan = {"candidates": [
            crafted_candidate(SYMBOL, TOKEN, ["opening_range"]),
        ]}
        session.process_quotes(quotes, NOW)
        quotes[SYMBOL]["bid_paise"] = 1
        quotes[SYMBOL]["ask_paise"] = 2
        self.assertEqual(session.last_quotes[SYMBOL]["bid_paise"], 1000)
        self.assertEqual(session.last_quotes[SYMBOL]["ask_paise"], 1005)
        with self.assertRaises(TypeError):
            session.last_quotes[SYMBOL]["bid_paise"] = 9  # type: ignore[index]

    def test_same_symbol_is_held_independently_with_isolated_cash_and_sizing(self):
        settings = {
            "opening_range": resolve_portfolio_settings("opening_range"),
            "momentum": resolve_portfolio_settings("momentum", {
                "starting_capital_inr": 50000,
                "max_position_inr": 5000,
                "risk_per_entry_inr": 500,
                "daily_loss_inr": 1000,
                "max_entries_per_day": 1,
                "max_concurrent_positions": 1,
            }),
            "vwap": resolve_portfolio_settings("vwap", {"starting_capital_inr": 10000}),
        }
        session = make_independent(
            strategies=("opening_range", "momentum", "vwap"), settings=settings
        )
        session.last_scan = {"candidates": [
            crafted_candidate(SYMBOL, TOKEN, ["opening_range", "momentum", "vwap"]),
        ]}
        result = session.process_quotes({SYMBOL: quote_row(1000, 1005)}, NOW)

        self.assertEqual(result["evaluation_mode"], "independent")
        self.assertEqual(result["rejections"], [])
        self.assertEqual(len(result["fills"]), 3)
        self.assertEqual(sorted(fill["portfolio"] for fill in result["fills"]),
                         ["momentum", "opening_range", "vwap"])
        for name, engine in session.books.items():
            self.assertIn(SYMBOL, engine.open_positions)
            position = engine.open_positions[SYMBOL]
            self.assertEqual(position.strategy, name)
            self.assertEqual(engine.daily_entries.get(SESSION_DATE), 1)
            self.assertEqual(engine.fees_paid_paise, position.entry_fee_paise)
            self.assertEqual(
                engine.cash_paise,
                engine.starting_capital_paise
                - position.quantity * position.entry_price_paise
                - position.entry_fee_paise,
            )
        quantities = {
            name: session.books[name].open_positions[SYMBOL].quantity
            for name in session.books
        }
        self.assertTrue(all(qty > 0 for qty in quantities.values()))
        # Momentum is capped by its smaller 5000 INR position limit; vwap is
        # capped by its smaller 10000 INR cash; opening_range uses its own larger
        # portfolio budgets. None of these limits consumes another book.
        self.assertGreater(quantities["opening_range"], quantities["vwap"])
        self.assertGreater(quantities["vwap"], quantities["momentum"])
        momentum_pos = session.books["momentum"].open_positions[SYMBOL]
        self.assertLessEqual(
            momentum_pos.quantity * momentum_pos.entry_price_paise, 500_000
        )
        vwap_engine = session.books["vwap"]
        vwap_pos = vwap_engine.open_positions[SYMBOL]
        self.assertLessEqual(
            vwap_pos.quantity * vwap_pos.entry_price_paise
            + vwap_pos.entry_fee_paise,
            1_000_000,
        )
        # Cash and equity are reported per book; the aggregate is display-only.
        self.assertEqual(session.open_positions_count(), 3)
        self.assertEqual(len(session.open_positions_by_portfolio()), 3)
        self.assertEqual(
            session.equity_paise(),
            sum(session.portfolio_equities().values()),
        )
        snapshots = session.portfolio_snapshots()
        self.assertEqual(set(snapshots), {"opening_range", "momentum", "vwap"})
        self.assertEqual(snapshots["momentum"]["settings"]["starting_capital_inr"], 50000.0)
        self.assertEqual(snapshots["opening_range"]["performance"]["total_trades"], 0)
        self.assertEqual(snapshots["opening_range"]["performance"]["net_pnl_inr"], 0.0)

    def test_concurrency_daily_entry_and_exit_counters_are_per_portfolio(self):
        settings = {
            "opening_range": resolve_portfolio_settings("opening_range"),
            "momentum": resolve_portfolio_settings("momentum", {
                "starting_capital_inr": 50000,
                "max_position_inr": 5000,
                "risk_per_entry_inr": 500,
                "daily_loss_inr": 1000,
                "max_entries_per_day": 1,
                "max_concurrent_positions": 1,
            }),
            "vwap": resolve_portfolio_settings("vwap", {
                "starting_capital_inr": 20000,
                "max_position_inr": 5000,
            }),
        }
        session = make_independent(settings=settings)

        # First update: all three books buy TEST-EQ in the same shared snapshot.
        session.last_scan = {"candidates": [
            crafted_candidate(SYMBOL, TOKEN, ["opening_range", "momentum", "vwap"]),
        ]}
        session.process_quotes({SYMBOL: quote_row(1000, 1005)}, NOW)

        # Second update: all three see a BUY on TEST2-EQ. Momentum already holds
        # its single allowed concurrent position, so only its book rejects.
        session.last_scan = {"candidates": [
            crafted_candidate(SYMBOL2, TOKEN2, ["opening_range", "momentum", "vwap"]),
        ]}
        result = session.process_quotes({SYMBOL2: quote_row(1000, 1005)}, NOW + timedelta(minutes=1))
        self.assertEqual(len(result["fills"]), 2)
        self.assertEqual(sorted(fill["portfolio"] for fill in result["fills"]),
                         ["opening_range", "vwap"])
        self.assertEqual(len(result["rejections"]), 1)
        self.assertIn("TEST2-EQ momentum BUY: Max concurrent positions (1) reached.",
                      result["rejections"][0])
        self.assertEqual(len(session.books["opening_range"].open_positions), 2)
        self.assertEqual(len(session.books["momentum"].open_positions), 1)
        self.assertEqual(len(session.books["vwap"].open_positions), 2)
        self.assertEqual(session.books["momentum"].daily_entries[SESSION_DATE], 1)
        self.assertEqual(session.books["opening_range"].daily_entries[SESSION_DATE], 2)

        # Third update: bids collapse through every stop. Each engine closes only
        # its own positions using the same shared bids.
        result = session.process_quotes(
            {
                SYMBOL: quote_row(900, 905),
                SYMBOL2: quote_row(900, 905),
            },
            NOW + timedelta(minutes=2),
        )
        self.assertEqual(len(result["fills"]), 5)
        self.assertTrue(all(fill["side"] == "SELL" for fill in result["fills"]))
        self.assertEqual(len(session.books["opening_range"].closed_trades), 2)
        self.assertEqual(len(session.books["momentum"].closed_trades), 1)
        self.assertEqual(len(session.books["vwap"].closed_trades), 2)
        for name, engine in session.books.items():
            self.assertEqual(engine.open_positions, {})
            self.assertEqual(
                engine.realized_pnl_paise,
                sum(trade.net_pnl_paise for trade in engine.closed_trades),
            )
            self.assertTrue(all(
                trade.strategy == name and trade.exit_reason == "stop"
                for trade in engine.closed_trades
            ))
        realized = {
            name: engine.realized_pnl_paise for name, engine in session.books.items()
        }
        self.assertTrue(all(value < 0 for value in realized.values()))

        # Fourth update: a fresh symbol. The opening_range book lost more than
        # its own 2000 INR daily loss limit on the two stops, momentum already
        # used its single daily entry, and only vwap may still enter. Neither
        # halted book prevents vwap from trading.
        session.last_scan = {"candidates": [
            crafted_candidate(SYMBOL3, TOKEN3, ["opening_range", "momentum", "vwap"]),
        ]}
        result = session.process_quotes(
            {SYMBOL3: quote_row(1000, 1005)}, NOW + timedelta(minutes=3)
        )
        self.assertEqual([fill["portfolio"] for fill in result["fills"]], ["vwap"])
        self.assertEqual(
            result["rejections"],
            [
                "TEST3-EQ opening_range BUY: Daily loss limit (2000.00 INR) reached.",
                "TEST3-EQ momentum BUY: Max daily entries (1) reached.",
            ],
        )
        self.assertTrue(session.books["opening_range"].daily_halted.get(SESSION_DATE, False))
        self.assertFalse(session.books["momentum"].daily_halted.get(SESSION_DATE, False))
        self.assertFalse(session.books["vwap"].daily_halted.get(SESSION_DATE, False))
        self.assertEqual(session.books["momentum"].daily_entries[SESSION_DATE], 1)
        self.assertEqual(session.books["opening_range"].daily_entries[SESSION_DATE], 2)
        self.assertEqual(session.books["vwap"].daily_entries[SESSION_DATE], 3)
        self.assertNotIn(SYMBOL3, session.books["momentum"].open_positions)
        self.assertNotIn(SYMBOL3, session.books["opening_range"].open_positions)
        self.assertIn(SYMBOL3, session.books["vwap"].open_positions)

    def test_vwap_loss_halt_blocks_only_its_entries_and_still_allows_exits(self):
        names = ("opening_range", "momentum", "vwap")
        settings = {name: resolve_portfolio_settings(name) for name in names}
        settings["vwap"] = resolve_portfolio_settings("vwap", {"daily_loss_inr": 1})
        session = make_independent(settings=settings)

        session.last_scan = {"candidates": [crafted_candidate(SYMBOL, TOKEN, names)]}
        session.process_quotes({SYMBOL: quote_row(1000, 1005)}, NOW)
        session.last_scan = {"candidates": [crafted_candidate(SYMBOL2, TOKEN2, ("vwap",))]}
        session.process_quotes({SYMBOL2: quote_row(1000, 1005)}, NOW + timedelta(minutes=1))
        self.assertEqual(set(session.books["vwap"].open_positions), {SYMBOL, SYMBOL2})

        session.last_scan = None
        session.process_quotes({SYMBOL: quote_row(940, 945)}, NOW + timedelta(minutes=2))
        self.assertTrue(session.books["vwap"].daily_halted[SESSION_DATE])
        self.assertEqual(set(session.books["vwap"].open_positions), {SYMBOL2})

        session.last_scan = {"candidates": [crafted_candidate(SYMBOL3, TOKEN3, names)]}
        result = session.process_quotes({SYMBOL2: quote_row(1200, 1205), SYMBOL3: quote_row(1000, 1005)},
                                        NOW + timedelta(minutes=3))
        self.assertEqual({(row["portfolio"], row["side"]) for row in result["fills"]},
                         {("vwap", "SELL"), ("opening_range", "BUY"), ("momentum", "BUY")})
        self.assertTrue(any("vwap BUY: Daily loss limit" in message for message in result["rejections"]))
        self.assertEqual(session.books["vwap"].open_positions, {})

    def test_cutoff_multiple_books_close_only_quoted_symbols_once(self):
        session = make_independent()
        for engine in session.books.values():
            engine.advance_exit_start = NOW.replace(hour=15, minute=4, second=30).time()
            engine.exit_after = NOW.replace(hour=15, minute=5).time()
        session.accept_scan({"candidates": [
            crafted_candidate(SYMBOL, TOKEN, ["opening_range", "momentum"]),
            crafted_candidate(SYMBOL2, TOKEN2, ["vwap"]),
        ]})
        quotes = {symbol: quote_row(1000, 1005) for symbol in (SYMBOL, SYMBOL2)}
        self.assertEqual(len(session.process_quotes(quotes, NOW)["fills"]), 3)
        early = NOW.replace(hour=15, minute=4, second=30)
        exits = session.process_quotes({SYMBOL: quotes[SYMBOL]}, early)["fills"]
        self.assertEqual({f["portfolio"] for f in exits}, {"opening_range", "momentum"})
        self.assertEqual(session.open_positions_count(), 1)
        recovered = early.replace(second=48)
        exits = session.process_quotes(quotes, recovered)["fills"]
        self.assertEqual([(f["portfolio"], f["at"]) for f in exits], [("vwap", recovered.isoformat())])
        self.assertFalse(session.process_quotes(quotes, early)["fills"])
        self.assertEqual(session.open_positions_count(), 0)

    def test_missing_quote_does_not_fabricate_a_fill(self):
        session = make_independent()
        session.last_scan = {"candidates": [
            crafted_candidate(SYMBOL, TOKEN, ["opening_range", "momentum", "vwap"]),
        ]}
        result = session.process_quotes({}, NOW)
        self.assertEqual(result["fills"], [])
        self.assertEqual(session.open_positions_count(), 0)
        for engine in session.books.values():
            self.assertEqual(engine.open_positions, {})
            self.assertEqual(engine.cash_paise, engine.starting_capital_paise)
        self.assertEqual(session.last_quotes, {})
        self.assertIsNone(session.last_price_for(SYMBOL))

    def test_stale_entry_block_blocks_buys_and_preserves_strategy_sell_exit(self):
        names = ("opening_range", "momentum")
        stale_block = "Stale live minute candles: new PAPER entries blocked."
        session = make_independent(strategies=names)
        stale = crafted_candidate(SYMBOL, TOKEN, names)
        stale["entry_blocked_reason"] = stale_block
        session.accept_scan({"candidates": [stale]})
        blocked = session.process_quotes({SYMBOL: quote_row(1000, 1005)}, NOW)
        self.assertEqual(blocked["fills"], [])
        self.assertEqual(session.open_positions_count(), 0)
        self.assertEqual(len(blocked["rejections"]), 2)
        self.assertTrue(all(stale_block in item for item in blocked["rejections"]))
        for engine in session.books.values():
            self.assertEqual(engine.open_positions, {})
            self.assertEqual(engine.cash_paise, engine.starting_capital_paise)

        session.accept_scan({"candidates": [
            crafted_candidate(SYMBOL, TOKEN, names),
        ]})
        entered = session.process_quotes(
            {SYMBOL: quote_row(1000, 1005)}, NOW + timedelta(minutes=1)
        )
        self.assertEqual(len(entered["fills"]), 2)
        self.assertEqual(session.open_positions_count(), 2)

        sell = crafted_candidate(
            SYMBOL, TOKEN, names, side="SELL",
            entry=10.60, stop=10.80, target=10.20,
        )
        sell["entry_blocked_reason"] = stale_block
        session.accept_scan({"candidates": [sell]})
        sold = session.process_quotes(
            {SYMBOL: quote_row(1060, 1061)}, NOW + timedelta(minutes=2)
        )
        self.assertEqual(len(sold["fills"]), 2)
        self.assertEqual({fill["side"] for fill in sold["fills"]}, {"SELL"})
        self.assertEqual(
            {fill["exit_reason"] for fill in sold["fills"]}, {"strategy_exit"}
        )
        self.assertEqual(session.open_positions_count(), 0)

    def test_malformed_quotes_are_skipped_without_error_fills_or_pricing(self):
        bad_quotes = [
            None,
            {},
            {SYMBOL: {}},
            {SYMBOL: {"bid_paise": None, "ask_paise": 1005}},
            {SYMBOL: {"bid_paise": 1000, "ask_paise": None}},
            {SYMBOL: {"bid_paise": "abc", "ask_paise": "xyz"}},
            {SYMBOL: {"bid_paise": True, "ask_paise": True}},
            {SYMBOL: {"bid_paise": 0, "ask_paise": 0}},
            {SYMBOL: {"bid_paise": -1, "ask_paise": -2}},
            {SYMBOL: {"bid_paise": 1000.5, "ask_paise": 1005}},
            {SYMBOL: {"bid_paise": 1005, "ask_paise": 1000}},
            {SYMBOL: {"bid_paise": {"value": 1000}, "ask_paise": [1005]}},
            {SYMBOL: "not-a-quote"},
            {SYMBOL: None},
        ]
        session = make_independent()
        session.last_scan = {"candidates": [
            crafted_candidate(SYMBOL, TOKEN, ["opening_range", "momentum", "vwap"]),
        ]}
        for quotes in bad_quotes:
            with self.subTest(quotes=quotes):
                result = session.process_quotes(quotes, NOW)
                self.assertEqual(result["fills"], [])
                self.assertEqual(result["open_positions"], 0)
                for engine in session.books.values():
                    self.assertEqual(engine.open_positions, {})
                    self.assertEqual(engine.cash_paise, engine.starting_capital_paise)
                self.assertIsNone(session.last_price_for(SYMBOL))

        # Malformed updates did not consume the actionable signal for any book.
        entered = session.process_quotes({SYMBOL: quote_row(1000, 1005)}, NOW)
        self.assertEqual(len(entered["fills"]), 3)
        self.assertEqual(entered["open_positions"], 3)

        # Open positions are held and not marked from malformed quotes.
        for quotes in bad_quotes:
            with self.subTest(open_position_quotes=quotes):
                result = session.process_quotes(quotes, NOW + timedelta(minutes=1))
                self.assertEqual(result["fills"], [])
                self.assertEqual(result["open_positions"], 3)
                self.assertIsNone(session.last_price_for(SYMBOL))
                equities = session.portfolio_equities()
                for name, engine in session.books.items():
                    self.assertEqual(
                        equities[name], engine.marked_equity_paise({})
                    )

        # Valid quotes still exit every book after the malformed sequence.
        exited = session.process_quotes(
            {SYMBOL: quote_row(900, 905)}, NOW + timedelta(minutes=2)
        )
        self.assertEqual(len(exited["fills"]), 3)
        self.assertTrue(all(fill["side"] == "SELL" for fill in exited["fills"]))
        self.assertEqual(exited["open_positions"], 0)

    def test_unpriced_position_is_carried_at_cost_not_fabricated_mark(self):
        engine = make_independent().books["opening_range"]
        session = make_independent()
        # Directly seed one open position through the engine's own execution path.
        from backend.execution.paper.strategy_bridge import SignalProposal

        proposal = SignalProposal(
            symbol=SYMBOL, token=TOKEN, side="BUY", strategy="opening_range",
            confidence=0.8, entry_paise=1006, stop_paise=950, target_paise=1100,
            quantity=10, risk_per_share_paise=56,
            estimated_entry_fee_paise=10, estimated_exit_fee_paise=10,
            reason="test", as_of=date(2026, 12, 15), timestamp=NOW,
            signal_date=SIGNAL_DATE,
        )
        position = engine.execute_proposal(proposal)
        self.assertIsNotNone(position)
        self.assertIn(SYMBOL, engine.unpriced_symbols({}))
        self.assertEqual(engine.marked_equity_paise({}), engine.cash_paise + position.cost_basis_paise)
        self.assertEqual(engine.unrealized_pnl_paise({}), 0)
        observed = engine.observe_equity(engine.marked_equity_paise({}))
        self.assertEqual(observed["drawdown_paise"], 0)


class IndependentControllerTests(unittest.TestCase):
    def make_controller(self, root: Path, config: dict, clock: MutableClock,
                        *, broker_quotes=None, **kwargs):
        root.mkdir(parents=True, exist_ok=True)
        config_path = root / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        return StrategyPaperSessionController(
            config_path,
            root / "quotes.json",
            root / "out",
            cache_factory=lambda: FakeCache(),
            instruments=instruments_fixture(),
            broker_quotes=broker_quotes or Mock(),
            now_fn=clock,
            poll_seconds=0.05,
            **kwargs,
        )

    def test_independent_controller_persists_report_and_isolated_portfolios(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            config = strategy_config(
                strategies=("opening_range", "momentum", "vwap"),
                sessions={"2026-12-15": {
                    "open": "09:15", "entries_until": "14:30",
                    "exit_after": "15:00", "close": "15:06",
                }},
            )
            config["strategy"]["evaluation_mode"] = "independent"
            config["strategy"]["portfolios"] = {
                "momentum": {"max_position_inr": 5000, "max_entries_per_day": 1},
            }
            journal = ResearchJournal(root / "research" / "research.sqlite3")
            controller = self.make_controller(
                root, config, clock, research_journal=journal
            )
            try:
                started = controller.start()
                self.assertEqual(started["state"], "running")
                self.assertEqual(started["strategy"]["evaluation_mode"], "independent")
                # 3 portfolios x 100000 INR default starting capital.
                self.assertEqual(started["capital"]["allocated"], 30_000_000)
                self.assertEqual(set(started["strategy"]["portfolio_settings"]),
                                 {"opening_range", "momentum", "vwap"})
                self.assertEqual(
                    started["strategy"]["portfolio_settings"]["momentum"]["max_position_inr"],
                    5000.0,
                )
                self.assertEqual(
                    started["strategy"]["portfolio_settings"]["opening_range"]["starting_capital_inr"],
                    100000.0,
                )

                def has_buy():
                    report = read_report(controller.report)
                    return report if report and any(
                        fill["side"] == "BUY" for fill in report["fills"]
                    ) else None

                report = wait_for(has_buy)
                self.assertEqual(report["state"]["positions"] and True, True)
                self.assertTrue(all(":" in key for key in report["state"]["positions"]))
                self.assertIn("accounting_note", report["strategy"])
                self.assertIsNone(report["strategy"]["performance"])
                self.assertEqual(set(report["strategy"]["portfolios"]),
                                 {"opening_range", "momentum", "vwap"})
                for name, bundle in report["strategy"]["portfolios"].items():
                    self.assertEqual(bundle["strategy"], name)
                    self.assertIn("analytics", bundle)
                    self.assertIn("equity_curve", bundle)
                fills = report["fills"]
                self.assertTrue(all(fill.get("portfolio") in
                                    {"opening_range", "momentum", "vwap"}
                                    for fill in fills))
                controller.broker_quotes.assert_not_called()

                clock.set(datetime(2026, 12, 15, 15, 5, 10, tzinfo=IST))
                wait_for(
                    lambda: any(
                        fill["side"] == "SELL"
                        for fill in (read_report(controller.report) or {}).get("fills", [])
                    ),
                    message="MIS cutoff exit was not recorded for independent books",
                )
                clock.set(datetime(2026, 12, 15, 15, 6, 0, tzinfo=IST))
                wait_for(lambda: controller.status()["state"] == "complete",
                         message="Independent controller did not complete at close")
                final = read_report(controller.report)
                self.assertEqual(final["state"]["session_outcome"]["status"], "complete")
                self.assertEqual(final["state"]["positions"], {})
                self.assertEqual(final["state"]["cash"], sum(
                    bundle["cash_paise"] for bundle in final["strategy"]["portfolios"].values()
                ))
                for name, bundle in final["strategy"]["portfolios"].items():
                    analytics = bundle["analytics"]
                    self.assertGreaterEqual(analytics["total_trades"], 0)
                    if bundle["closed_trades"]:
                        self.assertEqual(analytics["fees_paise"], sum(
                            trade["entry_fee_paise"] + trade["exit_fee_paise"]
                            for trade in bundle["closed_trades"]
                        ))
                status = controller.status()
                self.assertEqual(status["state"], "complete")
                self.assertEqual(status["strategy"]["evaluation_mode"], "independent")
                self.assertEqual(set(status["strategy"]["portfolios"]),
                                 {"opening_range", "momentum", "vwap"})
            finally:
                controller.stop()
                controller.close()

            # Journal has one deduplicated session with isolated portfolios and
            # the recorded independent report payload.
            sessions = journal.list_sessions()
            self.assertEqual(len(sessions), 1)
            session_row = sessions[0]
            self.assertEqual(session_row["classification"], "synthetic_paper")
            self.assertEqual(session_row["evaluation_mode"], "independent")
            self.assertEqual(session_row["completion_status"], "complete")
            self.assertEqual(set(session_row["strategies"]),
                             {"opening_range", "momentum", "vwap"})
            portfolios = journal.list_portfolios(session_row["session_id"])
            self.assertEqual({row["strategy"] for row in portfolios},
                             {"opening_range", "momentum", "vwap"})
            stored = journal.get_report(session_row["session_id"])
            expected_trades = sum(
                len(bundle["closed_trades"])
                for bundle in stored["strategy"]["portfolios"].values()
            )
            stored_trades = journal.list_trades(session_row["session_id"], limit=1000)
            self.assertEqual(len(stored_trades), expected_trades)
            self.assertTrue(all(trade["portfolio"] == trade["strategy"]
                                for trade in stored_trades))
            for trade in stored_trades:
                self.assertIsNotNone(trade["entry_at"])
                self.assertIsNotNone(trade["exit_at"])
                self.assertLessEqual(
                    datetime.fromisoformat(trade["entry_at"]),
                    datetime.fromisoformat(trade["exit_at"]),
                )
            # Re-recording the identical report deduplicates without new rows.
            duplicate = journal.record_report(
                stored, session_id=session_row["session_id"], source="test_repeat"
            )
            self.assertTrue(duplicate["deduplicated"])
            self.assertEqual(len(journal.list_trades(session_row["session_id"], limit=1000)),
                             expected_trades)

    def test_all_rejected_quote_batch_clears_stale_marks_in_report(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            config = strategy_config(
                data_label="external",
                strategies=("opening_range", "momentum", "vwap"),
            )
            config["strategy"]["evaluation_mode"] = "independent"
            fresh_calls = []

            def quotes(symbols):
                fresh = not fresh_calls
                fresh_calls.append(tuple(symbols))
                stamp = clock() if fresh else clock() - timedelta(seconds=120)
                return [{
                    "symbol": symbol,
                    "timestamp": stamp.isoformat(),
                    "bid": "10.49", "ask": "10.50",
                    "bid_size": 100, "ask_size": 100,
                } for symbol in symbols]

            controller = self.make_controller(
                root, config, clock, broker_quotes=quotes
            )
            try:
                controller.start()
                report = wait_for(
                    lambda: (r := read_report(controller.report)) and
                    r["state"]["positions"] and any(
                        "Quote rejected: Quote is stale" in event["detail"]
                        for event in r.get("events", [])
                    ) and r,
                    message="Stale quote batch after entry was not recorded",
                )
                self.assertEqual(report["state"]["quotes"], {})
                books = report["strategy"]["portfolios"]
                self.assertEqual(
                    report["equity"],
                    sum(bundle["equity_paise"] for bundle in books.values()),
                )
                for name, bundle in books.items():
                    cost = sum(
                        position["cost"]
                        for position in bundle["open_positions"].values()
                    )
                    self.assertEqual(bundle["unrealized_pnl_paise"], 0, name)
                    self.assertEqual(
                        bundle["equity_paise"],
                        bundle["cash_paise"] + cost,
                        name,
                    )
            finally:
                controller.stop()
                controller.close()

    def test_shared_controller_report_retains_legacy_strategy_performance(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clock = MutableClock(datetime(2026, 12, 15, 10, 0, tzinfo=IST))
            config = strategy_config()
            journal = ResearchJournal(root / "research" / "research.sqlite3")
            controller = self.make_controller(root, config, clock, research_journal=journal)
            try:
                started = controller.start()
                self.assertEqual(started["strategy"]["evaluation_mode"], "shared")
                report = wait_for(lambda: read_report(controller.report))
                self.assertEqual(report["strategy"]["evaluation_mode"], "shared")
                self.assertIsInstance(report["strategy"]["performance"], dict)
                self.assertIn("shared", report["strategy"]["portfolios"])
                self.assertEqual(report["state"]["positions"].keys() <= {"TEST-EQ"}, True)
                sessions = wait_for(lambda: journal.list_sessions() or None)
                self.assertEqual(len(sessions), 1)
                self.assertEqual(sessions[0]["evaluation_mode"], "shared")
            finally:
                controller.stop()
                controller.close()


if __name__ == "__main__":
    unittest.main()
